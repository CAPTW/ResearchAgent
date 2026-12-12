"""Page/image authority, corruption, replay and fake-CLI checks. No live models."""
import base64
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import sqlite3

import pytest

from app.db import bootstrap
from app.domain import prepared_review, review_vision as domain
from app.domain.review_preparation import encoded, sha
from app.domain.review_range_input import build_packet
from app.repositories import review_preparations, paper_reviews, ai_review_drafts
from app.repositories.files import safe_filename
from app.services import review_vision as service
from app.services.providers.base import ProviderRequest
from app.services.providers.codex_prepared_review_vision import CodexPreparedVisionProvider
from tests import test_review_preparation as previous, test_codex_prepared_review as cli

seeded = previous.seeded
linked = previous.linked


@pytest.fixture
def vision_case(linked, monkeypatch, request):
    fitz = pytest.importorskip("fitz")
    path = bootstrap.STORAGE_ROOT / linked["run"] / "raw" / (safe_filename(linked["paper"]) + ".pdf")
    with fitz.open() as doc:
        for text in ("Healthy body evidence page one.", "Healthy body evidence page two."):
            doc.new_page().insert_text((72, 72), text)
        raw = doc.tobytes()
    path.write_bytes(raw)
    mode = getattr(request, "param", "healthy")
    original = fitz.Page.get_text
    if mode != "healthy":
        def get_text(page, *args, **kwargs):
            return "bad\x01" * 200 if mode == "corrupt" or page.number == 0 else original(page, *args, **kwargs)
        monkeypatch.setattr(fitz.Page, "get_text", get_text)
    body = domain.Prepare(request_id="vision-1", run_id=linked["run"], paper_id=linked["paper"],
        expected_pdf_sha256=hashlib.sha256(raw).hexdigest(), first_page=1, last_page=2)
    return dict(linked, pdf=path, pdf_bytes=raw, body=body)


def prepare(c):
    return service.prepare(c["topic"], c["version"], c["body"], c["actor"])


@pytest.mark.parametrize("vision_case", ["healthy", "mixed", "corrupt"], indirect=True)
def test_preserve_images_and_only_valid_text_with_exact_frozen_replay(vision_case):
    c = vision_case
    old = paper_reviews.get_review(c["topic"], c["run"], c["paper"], read_only=True)
    value = prepare(c)
    pages = value["vision"]["pages"]
    assert [p["page_number"] for p in pages] == [1, 2]
    assert all(hashlib.sha256(base64.b64decode(p["image_base64"])).hexdigest() == p["image_sha256"] for p in pages)
    assert "\x01" not in value["selection"]["text"]
    assert all(p["text"] == "" for p in pages if p["text_status"] != "AVAILABLE")
    assert c["pdf"].read_bytes() == c["pdf_bytes"]
    assert paper_reviews.get_review(c["topic"], c["run"], c["paper"], read_only=True) == old
    assert domain.validate(value, c["body"]) == value
    packet = build_packet(value)
    assert domain.validate_packet(packet)["selected_page_numbers"] == [1, 2]
    assert packet["input_scope"]["full_document_review"] == "NOT_ESTABLISHED"
    assert packet["source_visual_sha256"] == value["vision"]["source_visual_sha256"]
    listing = review_preparations.listing(c["topic"], c["version"], [(c["run"], c["paper"])], 1, 10)
    assert "image_base64" not in encoded(listing) and '"text":' not in encoded(listing)
    c["pdf"].write_bytes(b"changed after preparation")
    assert prepare(c) == value
    with pytest.raises(ValueError, match="request_conflict"):
        service.prepare(c["topic"], c["version"], c["body"].model_copy(update={"last_page": 1}), c["actor"])
    assert review_preparations.detail(c["topic"], c["version"], value["preparation_id"], [(c["run"], c["paper"])]) == value


@pytest.mark.parametrize("field", ["image_sha256", "image_base64", "page_number", "text", "text_status"])
def test_saved_page_tampering_rejected(vision_case, field):
    value = prepare(vision_case)
    changed = deepcopy(value)
    page = changed["vision"]["pages"][0]
    page[field] = {"page_number": 2, "text": "fabricated", "text_status": "EMPTY", "image_sha256": "0" * 64, "image_base64": "YWJj"}[field]
    with pytest.raises(ValueError):
        domain.validate(changed)
    packet = build_packet(value)
    packet["vision_preparation"] = changed
    with pytest.raises(ValueError):
        domain.validate_packet(packet)


def test_page_range_pdf_hash_and_scope_fail_closed(vision_case, monkeypatch):
    c = vision_case
    with pytest.raises(ValueError):
        domain.Prepare(**(c["body"].model_dump() | {"last_page": 5}))
    with pytest.raises(ValueError, match="page_range"):
        service.prepare(c["topic"], c["version"], c["body"].model_copy(update={"last_page": 3}), c["actor"])
    with pytest.raises(ValueError, match="source_changed"):
        service.prepare(c["topic"], c["version"], c["body"].model_copy(update={"expected_pdf_sha256": "0" * 64}), c["actor"])
    with pytest.raises(KeyError):
        service.prepare(c["topic"], c["version"], c["body"].model_copy(update={"paper_id": "not-visible"}), c["actor"])
    assert review_preparations.listing(c["topic"], c["version"], [(c["run"], c["paper"])], 1, 10)["items"] == []


@pytest.mark.parametrize("vision_case", ["healthy", "corrupt"], indirect=True)
def test_fake_cli_receives_image_bytes_and_bound_output_survives_receipt_reload(vision_case, tmp_path, monkeypatch):
    from app.services.providers import codex_journal_process
    from app.services.providers.codex_prepared_review_plan_v2 import build_plan as text_plan
    from app.services.providers.codex_vision_wire import split
    c = vision_case
    value = prepare(c)
    packet = build_packet(value)
    contract = prepared_review.prepare(packet, provider_name="codex_cli", model="fixture-vision")
    for provider in ("anthropic", "openai", "xrml_offline_review"):
        with pytest.raises(ValueError):
            prepared_review.prepare(packet, provider_name=provider, model="fixture-vision")
    runtime = cli.runtime_at(tmp_path / "fake", contract)
    output_path = tmp_path / "fake" / "output.json"
    output = json.loads(output_path.read_text(encoding="utf8"))
    output["source_visual_sha256"] = packet["source_visual_sha256"]
    output_path.write_text(json.dumps(output), encoding="utf8")
    with pytest.raises(ValueError):
        text_plan(contract, runtime_identity=runtime.identity(), reasoning_effort="low", timeout_seconds=30)
    adapter = CodexPreparedVisionProvider(contract, runtime=runtime, reasoning_effort="low", timeout_seconds=30)
    request = ProviderRequest(**contract["provider_request"])
    expected_stdin, pages = split(request)
    original_capture = codex_journal_process.capture
    observed = []
    def capture(command, stdin, cwd, env, timeout):
        paths = [command[i + 1] for i, arg in enumerate(command) if arg == "--image"]
        assert paths == [f"page-{p.page_number}.png" for p in pages]
        for p in pages:
            assert hashlib.sha256((cwd / f"page-{p.page_number}.png").read_bytes()).hexdigest() == p.image_sha256
            assert p.image_base64 not in stdin
        assert stdin == expected_stdin
        wire_packet = json.loads(json.loads(stdin)["prompt"])
        assert "vision_preparation" not in wire_packet
        assert [image["page_number"] for image in wire_packet["page_images"]] == [p.page_number for p in pages]
        observed.append(paths)
        return original_capture(command, stdin, cwd, env, timeout)
    monkeypatch.setattr(codex_journal_process, "capture", capture)
    record = adapter.generate_record(request)
    assert len(observed) == 1
    assert record["draft"]["source_visual_sha256"] == packet["source_visual_sha256"]
    assert record["validation"]["input_modality"] == "PAGE_IMAGES_WITH_OPTIONAL_TEXT"
    assert record["validation"]["execution"]["manifest"]["stdin_sha256"] == sha(expected_stdin)
    with closing(sqlite3.connect(tmp_path / "receipt.sqlite")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        receipt = ai_review_drafts.append_input_receipt_in(db, record, input_packet=packet, input_origin="FIXTURE_SYNTHETIC")
        row = db.execute("SELECT * FROM ai_review_input_history WHERE receipt_id=?", (receipt["receipt_id"],)).fetchone()
        assert ai_review_drafts._row_to_receipt(row) == receipt
        from app.domain import journal_review_input
        frozen = journal_review_input.freeze(db, c["topic"], dict(receipt_id=receipt["receipt_id"],
            component_ids=["/evidence_spans/0/text"]), [(c["run"], c["paper"])])
        assert frozen["schema_version"] == "FROZEN_REVIEW_INPUT_V2"
        paper = dict(paper_version_id=c["version"], canonical_paper_id=c["paper"], title="fixture", source_identity={},
            metadata_digest="a" * 64, review_state="partial", rights={"state": "unknown"}, review_input=frozen)
        reference = journal_review_input.references(paper)[0]
        assert reference["kind"] == "review_input_image"
        assert reference["image"]["image_sha256"] == pages[0].image_sha256
        assert reference["text"] == pages[0].text
        assert "NOT_FORWARDED_TO_JOURNAL_PROVIDER" in reference["image_delivery"]
        assert "image_base64" not in encoded(reference)
        assert journal_review_input.attachment(paper)["review_result"] == record["draft"]
    bad = deepcopy(output)
    bad["source_visual_sha256"] = "0" * 64
    from app.services.providers.base import ProviderResult
    with pytest.raises(ValueError, match="output_invalid"):
        prepared_review.result(contract, ProviderResult("codex_cli", "not_reported", None, bad, raw_text=json.dumps(bad)))


@pytest.mark.parametrize("vision_case", ["corrupt"], indirect=True)
def test_app_preparation_authority_dispatch_restart_and_journal_selection(vision_case, tmp_path):
    from fastapi.testclient import TestClient
    from app.auth.security import require_product_user
    from app.main import create_app
    from app.services import review_execution
    from app.services.review_codex_execution import CodexPaperRuntime
    from tests import test_review_codex_execution as flow
    c = vision_case
    value = prepare(c)
    frozen = prepared_review.prepare(build_packet(value), provider_name="codex_cli", model="fixture-vision")
    fake = tmp_path / "fake-app"
    local = cli.runtime_at(fake, frozen)
    output_path = fake / "output.json"
    output = json.loads(output_path.read_text(encoding="utf8"))
    output["source_visual_sha256"] = frozen["packet"]["source_visual_sha256"]
    output_path.write_text(json.dumps(output), encoding="utf8")
    runtime = CodexPaperRuntime(runtime=local, model="fixture-vision", reasoning_effort="low", timeout_seconds=30,
        trusted_issuers=frozenset({("fixture-paper-issuer", "synthetic-policy-e\u0301")}), input_origin="FIXTURE_SYNTHETIC")
    app = create_app(paper_codex_runtime=runtime)
    app.dependency_overrides[require_product_user] = lambda: None
    root = f"/api/topics/{c['topic']}/paper-bank/{c['version']}/review-preparations"
    with TestClient(app) as http:
        response = http.post(root + "/vision", json=c["body"].model_dump())
        assert response.status_code == 200 and response.json() == value
        assert http.get(root + "/" + value["preparation_id"]).json() == value
        assert http.post(root + "/vision", json=c["body"].model_dump() | {"first_page": 0}).status_code == 422
        assert http.post(root + "/vision", json=c["body"].model_dump() | {"paper_id": "other"}).status_code == 404
        url = root + "/" + value["preparation_id"] + "/transport-executions"
        shown = http.get(url + "/codex-preview")
        assert shown.status_code == 200, shown.text
        preview = shown.json()
        assert preview["enabled"] and not preview["execution_allowed"]
        assert preview["manifest"]["image_delivery"] == "EXPLICIT_CLI_IMAGE_ARGUMENTS"
        assert len(preview["manifest"]["image_attachments"]) == 2
        body = dict(request_id="prepare", expected_preparation_digest=sha(encoded(value)),
            expected_binding_sha256=preview["binding_sha256"], acknowledge_unknown=False)
        ready = http.post(url + "/codex-requests", json=body)
        assert ready.status_code == 200, ready.text
        saved = ready.json()
        scope = review_execution.scope(c["topic"], c["version"], value["preparation_id"], c["actor"])
        case = dict(http=http, runtime=runtime, url=url, scope=scope)
        identity = saved["contract"]["execution_id"]
        status = http.get(url + "/" + identity + "/codex-dispatch").json()
        assert not status["enabled"] and status["reason"] == "paper_codex_authority_missing"
        assert not (fake / "launches.log").exists()
        endpoint, command = flow.approve(case, saved)
        dispatched = http.post(endpoint, json=command)
        assert dispatched.status_code == 200, dispatched.text
        terminal = flow.terminal(case, identity)
        assert terminal["current"]["state"] == "RESULT_SAVED", terminal["current"]
        receipt_id = terminal["current"]["receipt_id"]
        receipt_url = root.replace("review-preparations", "review-inputs") + "/" + receipt_id
        receipt = http.get(receipt_url)
        assert receipt.status_code == 200, receipt.text
        assert receipt.json()["packet"] == frozen["packet"]
        app.state.paper_codex_runtime = None
        assert http.post(endpoint, json=command).json() == dict(terminal, binding_sha256=preview["binding_sha256"])
        assert (fake / "launches.log").read_text().splitlines() == ["launch"]
        # Derive a local Journal candidate from the already-saved visual review.
        # No additional model call and no invented recovered source text.
        from app.repositories import local_synthesis
        from app.services import paper_bank
        from tests.test_synthesis_review_inputs import select
        from app.domain import review_input_journal, journal_exchange
        catalog = paper_bank._load_catalog(c["topic"], actor=c["actor"])[0]
        chosen = [row for row in catalog if row["paperVersionId"] == c["version"]]
        selection = select(chosen)
        selection[0]["review_input"] = dict(receipt_id=receipt_id, component_ids=["/evidence_spans/0/text"])
        job = local_synthesis.create(c["topic"], selection, "vision-journal", c["actor"])[0]
        for index in range(job["total_steps"]):
            job, _ = local_synthesis.advance(c["topic"], job["job_id"], index)
        inputs = review_input_journal.inputs(job)
        assert inputs["inputs"][0]["components"][0]["eligible"]
        packet = journal_exchange.packet(job)
        reference = next(ref for ref in packet["references"] if ref["kind"] == "review_input_image")
        assert job["inputs"]["schema_version"] == "LOCAL_EVIDENCE_SYNTHESIS_V3"
        assert packet["schema_version"] == "FROZEN_JOURNAL_PACKET_V3"
        journal_exchange.validate_packet_binding(packet, job)
        candidate = review_input_journal.assemble(job, review_input_journal.Create(expected_packet_id=packet["packet_id"],
            receipt_id=receipt_id, component_ids=["/contribution_summary"]), c["actor"].subject or c["actor"].actor_type, job["created_at"])
        assert candidate["citations"][0]["kind"] == "review_input_image"
        assert candidate["source"]["receipt"]["packet"] == receipt.json()["packet"]
        assert "image_base64" not in encoded(candidate["packet"])
        assert "image_base64" not in journal_exchange.provider_prompt(candidate["packet"])
        assert reference["text"] == ""
        assert reference["image"]["page_number"] == 1
        assert reference["image"]["image_sha256"] == value["vision"]["pages"][0]["image_sha256"]
    runtime.stop()


def test_current_cli_profile_preserves_legacy_archive_and_rejects_cross_version_marker(vision_case, tmp_path):
    from app.services.providers import codex_prepared_review_vision_plan as legacy
    from app.services.providers import codex_prepared_review_vision_plan_v2 as current
    from app.services.providers.base import ProviderResult
    from app.domain.review_transport_execution import build_manifest
    value = prepare(vision_case)
    packet = build_packet(value)
    contract = prepared_review.prepare(packet, provider_name="codex_cli", model="fixture-vision")
    runtime = cli.runtime_at(tmp_path / "archive", contract)
    options = dict(runtime_identity=runtime.identity(), reasoning_effort="low", timeout_seconds=30)
    old_stdin, old_schema, old = legacy.build_plan(contract, **options)
    new_stdin, new_schema, new = current.build_plan(contract, **options)
    assert old_stdin == new_stdin and old_schema == new_schema
    assert "agents.enabled=false" in old["argv_shape"] and "agents.enabled=false" not in new["argv_shape"]
    for restriction in ("features.multi_agent=false", "features.shell_tool=false", "mcp_servers={}",
                        "model_providers.xrml_openai.request_max_retries=0", "model_providers.xrml_openai.stream_max_retries=0"):
        assert restriction in old["argv_shape"] and restriction in new["argv_shape"]
    assert build_manifest(contract, old) == old and build_manifest(contract, new) == new

    output = json.loads((tmp_path / "archive" / "output.json").read_text(encoding="utf8"))
    output["source_visual_sha256"] = packet["source_visual_sha256"]
    response = ProviderResult("codex_cli", "not_reported", None, output, raw_text=json.dumps(output))
    old_record = legacy.transport_record(contract, response, old)
    new_record = current.transport_record(contract, response, new)
    with closing(sqlite3.connect(tmp_path / "history.sqlite")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        old_receipt = ai_review_drafts.append_input_receipt_in(db, old_record, input_packet=packet, input_origin="FIXTURE_SYNTHETIC")
        new_receipt = ai_review_drafts.append_input_receipt_in(db, new_record, input_packet=packet, input_origin="FIXTURE_SYNTHETIC")
        assert old_receipt["receipt_id"] != new_receipt["receipt_id"]
        for receipt in (old_receipt, new_receipt):
            assert ai_review_drafts.get_input_receipt_in(db, vision_case["topic"], receipt["receipt_id"]) == receipt
        mixed = deepcopy(new_record)
        mixed["validation"]["execution"]["manifest"] = old
        with pytest.raises(ValueError):
            ai_review_drafts.append_input_receipt_in(db, mixed, input_packet=packet, input_origin="FIXTURE_SYNTHETIC")


def test_vision_stdin_sentinel_is_not_an_image_argument(vision_case, tmp_path):
    from app.services.providers import codex_prepared_review_vision_plan_v2 as previous
    from app.services.providers import codex_prepared_review_vision_plan_v3 as current
    from app.domain.review_transport_execution import build_manifest
    contract = prepared_review.prepare(build_packet(prepare(vision_case)), provider_name="codex_cli", model="fixture-vision")
    runtime = cli.runtime_at(tmp_path / "delimited", contract)
    options = dict(runtime_identity=runtime.identity(), reasoning_effort="low", timeout_seconds=30)
    old_stdin, old_schema, old = previous.build_plan(contract, **options)
    new_stdin, new_schema, new = current.build_plan(contract, **options)
    assert old_stdin == new_stdin and old_schema == new_schema
    assert old["argv_shape"][-1:] == ["-"] and "--" not in old["argv_shape"]
    assert new["argv_shape"][-2:] == ["--", "-"]
    assert new["image_attachments"] == old["image_attachments"]
    assert build_manifest(contract, old) == old and build_manifest(contract, new) == new


@pytest.mark.parametrize("historical_version", [1, 2, 3])
def test_v4_strict_config_preserves_historical_receipts(vision_case, tmp_path, historical_version):
    from importlib import import_module
    from app.services.providers.base import ProviderResult
    from app.services.providers import codex_prepared_review_vision_plan_v4 as current
    from app.domain.review_transport_execution import build_manifest
    suffix = "" if historical_version == 1 else f"_v{historical_version}"
    previous = import_module("app.services.providers.codex_prepared_review_vision_plan" + suffix)
    packet = build_packet(prepare(vision_case))
    contract = prepared_review.prepare(packet, provider_name="codex_cli", model="fixture-vision")
    runtime = cli.runtime_at(tmp_path / "strict-archive", contract)
    options = dict(runtime_identity=runtime.identity(), reasoning_effort="low", timeout_seconds=30)
    old_stdin, old_schema, old = previous.build_plan(contract, **options)
    stdin, schema, manifest = current.build_plan(contract, **options)
    assert stdin == old_stdin and schema == old_schema
    assert manifest["image_attachments"] == old["image_attachments"]
    assert "tools.view_image=false" in old["argv_shape"]
    assert "tools.view_image=false" not in manifest["argv_shape"]
    assert manifest["argv_shape"][-2:] == ["--", "-"]
    for restriction in ("--strict-config", "features.image_generation=false", "check_for_update_on_startup=false",
                        "features.multi_agent=false", "features.shell_tool=false", "features.apps=false",
                        "mcp_servers={}", 'web_search="disabled"', "project_doc_max_bytes=0",
                        "model_providers.xrml_openai.request_max_retries=0", "model_providers.xrml_openai.stream_max_retries=0"):
        assert restriction in manifest["argv_shape"]
    assert manifest["builtin_tool_policy"] == "CLI_OWNED_NOT_ISOLATED"
    assert manifest["builtin_tools_disabled"] is False
    assert manifest["remote_call_count_enforced"] is False
    assert build_manifest(contract, old) == old and build_manifest(contract, manifest) == manifest
    output = json.loads((tmp_path / "strict-archive" / "output.json").read_text(encoding="utf8"))
    output["source_visual_sha256"] = packet["source_visual_sha256"]
    response = ProviderResult("codex_cli", "not_reported", None, output, raw_text=json.dumps(output))
    old_record = previous.transport_record(contract, response, old)
    new_record = current.transport_record(contract, response, manifest)
    with closing(sqlite3.connect(tmp_path / "v4-history.sqlite")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        receipts = [ai_review_drafts.append_input_receipt_in(db, record, input_packet=packet,
            input_origin="FIXTURE_SYNTHETIC") for record in (old_record, new_record)]
        assert receipts[0]["receipt_id"] != receipts[1]["receipt_id"]
        for receipt in receipts:
            assert ai_review_drafts.get_input_receipt_in(db, vision_case["topic"], receipt["receipt_id"]) == receipt
        mixed = deepcopy(new_record)
        mixed["validation"]["execution"]["manifest"] = old
        with pytest.raises(ValueError):
            ai_review_drafts.append_input_receipt_in(db, mixed, input_packet=packet, input_origin="FIXTURE_SYNTHETIC")
        false_claim = deepcopy(manifest)
        false_claim["builtin_tools_disabled"] = True
        with pytest.raises(ValueError):
            build_manifest(contract, false_claim)
