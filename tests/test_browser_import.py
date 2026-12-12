"""Synthetic browser observations, with real bounded PDF validation."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json

import pytest

from app.auth.resource_access import ResourceActor, local_resource_actor
from app.domain import browser_import as domain
from app.repositories import browser_import as repository
from app.services import browser_import as service, paper_bank


def observation(index=0, raw=b"fixture", **changes):
    value = dict(item_id=f"paper-{index}", title=f"Synthetic AR paper {index}", authors=["Fixture Author"],
        source_url=f"https://www.dbpia.co.kr/journal/articleDetail?nodeId=NODE{index:08d}", provider="dbpia",
        native_id=f"NODE{index:08d}", observed_at="2026-12-03T12:00:00+09:00", published="2020-05",
        sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
    value.update(changes)
    return domain.Observation(**value)


@pytest.fixture
def imported(tmp_path, monkeypatch):
    from app.services import topic_profiles
    from app.repositories.files import write_json
    from tests.conftest import _patch_storage_roots
    from tests.helpers.m2_paper_bank_fixture import _profile
    _patch_storage_roots(monkeypatch, tmp_path / "import", set_env=True)
    topic = "synthetic-import-topic"
    write_json(topic_profiles.PROFILE_LIBRARY_PATH, [_profile(topic, "Synthetic browser import")])
    fitz = pytest.importorskip("fitz", reason="Locked optional fulltext dependency not installed")
    with fitz.open() as doc:
        doc.new_page().insert_textbox((50, 50, 540, 700), "Synthetic AR study. Local fixture, not research evidence. " * 20)
        raw = doc.tobytes()
    actor = local_resource_actor()
    request = domain.Create(request_id="batch-one", items=[observation(i, raw) for i in range(3)])
    batch = service.create(topic, request, actor)
    return dict(topic=topic, actor=actor, request=request, batch=batch, raw=raw, root=tmp_path)


def stage(f):
    value = f["batch"]
    for item in f["request"].items:
        value = service.upload(f["topic"], value["batch_id"], item.item_id, f["raw"], f["actor"])
    return value


def confirm(f, batch, ids=None):
    return service.confirm(f["topic"], batch["batch_id"], domain.Confirm(preview_digest=batch["preview_digest"],
        item_ids=ids or [i.item_id for i in f["request"].items], identity_confirmed=True), f["actor"])


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def test_three_pdfs_require_one_explicit_confirmation_then_extract(imported):
    from app.domain import review_pdf_extraction
    from app.services import review_pdf_extraction as extraction
    f = imported
    staged = stage(f)
    assert paper_bank._load_catalog(f["topic"], actor=f["actor"])[0] == []
    assert all(i["saved"] is None for i in staged["items"])
    saved = confirm(f, staged)
    assert len({i["saved"]["paper_version_id"] for i in saved["items"]}) == 3
    assert all(i["error"] is None for i in saved["items"])
    first = saved["items"][0]["saved"]
    inventory = extraction.inventory(f["topic"], first["paper_version_id"], f["actor"])
    pdf = next(p for p in inventory["pdfs"] if p.get("attachment_id") == first["attachment_id"])
    response = extraction.extract(f["topic"], first["paper_version_id"], review_pdf_extraction.Extract(
        run_id=pdf["run_id"], paper_id=pdf["paper_id"], expected_pdf_sha256=staged["items"][0]["pdf"]["sha256"],
        attachment_id=first["attachment_id"]), f["actor"])
    assert response["extraction"]["pdf"]["attachment_id"] == first["attachment_id"]
    assert response["extraction"]["execution"]["started"] is False


def test_resubmit_response_loss_restart_and_cross_batch_same_identity(imported):
    f = imported
    staged = stage(f)
    first = confirm(f, staged)
    assert confirm(f, staged) == first
    assert service.detail(f["topic"], first["batch_id"], f["actor"]) == first
    request = f["request"].model_copy(update={"request_id": "second-batch"})
    second = service.create(f["topic"], request, f["actor"])
    second_fixture = {**f, "request": request, "batch": second}
    second = confirm(second_fixture, stage(second_fixture))
    assert [i["saved"] for i in second["items"]] == [i["saved"] for i in first["items"]]
    assert len(paper_bank._load_catalog(f["topic"], actor=f["actor"])[0]) == 3


def test_parallel_confirmation_has_one_attachment_per_item(imported):
    staged = stage(imported)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: confirm(imported, staged), range(3)))
    assert all(result == results[0] for result in results)


def test_stale_preview_and_changed_bytes_never_save(imported):
    f = imported
    staged = stage(f)
    with pytest.raises(ValueError, match="preview_conflict"):
        confirm(f, f["batch"])
    p = repository.path(staged["batch_id"], staged["items"][0]["pdf"]["sha256"] + ".pdf")
    p.write_bytes(f["raw"] + b"changed")
    with pytest.raises(ValueError, match="pdf_changed"):
        confirm(f, staged)
    assert paper_bank._load_catalog(f["topic"], actor=f["actor"])[0] == []


def test_known_association_problem_is_held_and_others_can_save(imported):
    f = imported
    items = [observation(0, f["raw"], association_issue="mismatch"), observation(1, f["raw"])]
    request = domain.Create(request_id="held-batch", items=items)
    g = {**f, "request": request, "batch": service.create(f["topic"], request, f["actor"])}
    staged = stage(g)
    with pytest.raises(ValueError, match="on_hold"):
        confirm(g, staged)
    result = confirm(g, staged, ["paper-1"])
    assert result["items"][0]["saved"] is None
    assert result["items"][1]["saved"] is not None


def test_partial_failure_preserves_success_and_explicit_reconcile(imported, monkeypatch):
    f = imported
    staged = stage(f)
    original = service._save
    def fail_second(batch, item, actor):
        if item.observation.item_id == "paper-1":
            raise OSError("synthetic storage fault")
        return original(batch, item, actor)
    monkeypatch.setattr(service, "_save", fail_second)
    result = confirm(f, staged)
    assert [i["saved"] is not None for i in result["items"]] == [True, False, True]
    assert result["items"][1]["error"] == "browser_import_item_save_failed"
    monkeypatch.setattr(service, "_save", original)
    recovered = confirm(f, staged, ["paper-1"])
    assert all(i["saved"] is not None for i in recovered["items"])


def test_reads_do_not_initialize_or_modify_files(imported):
    f = imported
    before = snapshot(f["root"])
    service.listing(f["topic"], f["actor"])
    service.detail(f["topic"], f["batch"]["batch_id"], f["actor"])
    assert snapshot(f["root"]) == before


def test_completed_confirmation_does_not_rewrite_or_resave(imported, monkeypatch):
    staged = stage(imported)
    saved = confirm(imported, staged)
    monkeypatch.setattr(service, "_save", lambda *args: pytest.fail("completed item was saved again"))
    assert confirm(imported, staged) == saved


def test_index_failure_after_attachment_recovers_exact_id(imported, monkeypatch):
    import sqlite3
    from app.services import review_pdf_extraction
    staged = stage(imported)
    original = service.metadata_index.index_run
    monkeypatch.setattr(service.metadata_index, "index_run", lambda *args: (_ for _ in ()).throw(sqlite3.OperationalError("injected index failure")))
    failed = confirm(imported, staged, ["paper-0"])
    assert failed["items"][0]["saved"] is None and failed["items"][0]["error"]
    catalog = paper_bank._load_catalog(imported["topic"], actor=imported["actor"])[0]
    assert len(catalog) == 1
    inventory = review_pdf_extraction.inventory(imported["topic"], catalog[0]["paperVersionId"], imported["actor"])
    assert len(inventory["pdfs"]) == 1
    monkeypatch.setattr(service.metadata_index, "index_run", original)
    saved = confirm(imported, staged, ["paper-0"])
    assert saved["items"][0]["saved"]["attachment_id"] == inventory["pdfs"][0]["attachment_id"]
    assert len(paper_bank._load_catalog(imported["topic"], actor=imported["actor"])[0]) == 1


def test_same_doi_different_bytes_keep_unknown_versions_separate(imported):
    f = imported
    first_request = domain.Create(request_id="doi-one", items=[observation(0, f["raw"], doi="10.1234/example")])
    first_fixture = {**f, "request": first_request, "batch": service.create(f["topic"], first_request, f["actor"])}
    first = confirm(first_fixture, stage(first_fixture))
    import fitz
    with fitz.open(stream=f["raw"], filetype="pdf") as doc:
        doc.new_page().insert_text((50, 50), "Different synthetic version")
        other_raw = doc.tobytes()
    second_request = domain.Create(request_id="doi-two", items=[observation(0, other_raw, doi="10.1234/example")])
    second_fixture = {**f, "raw": other_raw, "request": second_request, "batch": service.create(f["topic"], second_request, f["actor"])}
    second = confirm(second_fixture, stage(second_fixture))
    assert first["items"][0]["observation"]["version"] is None
    assert second["items"][0]["observation"]["version"] is None
    assert first["items"][0]["saved"]["paper_version_id"] != second["items"][0]["saved"]["paper_version_id"]
    assert len(paper_bank._load_catalog(f["topic"], actor=f["actor"])[0]) == 2


def test_encrypted_pdf_is_held(imported):
    import fitz
    f = imported
    with fitz.open(stream=f["raw"], filetype="pdf") as doc:
        raw = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="fixture-owner", user_pw="fixture-user")
    request = domain.Create(request_id="encrypted", items=[observation(0, raw)])
    batch = service.create(f["topic"], request, f["actor"])
    with pytest.raises(ValueError):
        service.upload(f["topic"], batch["batch_id"], "paper-0", raw, f["actor"])


def test_foreign_actor_topic_and_revoked_access_are_denied(imported, monkeypatch):
    f = imported
    with pytest.raises(KeyError):
        service.detail(f["topic"], f["batch"]["batch_id"], ResourceActor.oidc_user("different-user"))
    with pytest.raises(KeyError):
        service.detail("other-topic", f["batch"]["batch_id"], f["actor"])
    staged = stage(f)
    monkeypatch.setattr(service, "_topic", lambda *args: (_ for _ in ()).throw(FileNotFoundError()))
    with pytest.raises(FileNotFoundError):
        confirm(f, staged)


@pytest.mark.parametrize("raw", [b"<html>login required</html>", b"%PDF-1.7\n%%EOF", b"%PDF-truncated", b"garbage"])
def test_invalid_pdf_is_not_accepted(imported, raw):
    f = imported
    request = domain.Create(request_id="invalid", items=[observation(0, raw)])
    batch = service.create(f["topic"], request, f["actor"])
    with pytest.raises(ValueError):
        service.upload(f["topic"], batch["batch_id"], "paper-0", raw, f["actor"])
    assert not list(repository.path(batch["batch_id"]).parent.glob("*.pdf"))


@pytest.mark.parametrize("change", [
    {"source_url": "https://site.invalid/paper?token=secret"},
    {"source_url": "https://user:password@site.invalid/paper"},
    {"source_url": "file:///C:/private"}, {"source_url": "http://site.invalid/paper"},
    {"source_url": "https://site.invalid/paper#access_token=secret"},
    {"title": " "}, {"observed_at": "2026-12-03"}, {"published": "2026-13"},
    {"provider": "arxiv", "native_id": "2601.12345"}, {"bytes": 0}, {"doi": "not-a-doi"},
])
def test_observation_contract_rejects_unsafe_or_ambiguous_input(change):
    with pytest.raises(ValueError):
        observation(**change)


def test_api_origin_stream_limits_redaction_and_confirmation(imported):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.browser_import import router
    from app.auth.security import require_product_user
    f = imported
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_product_user] = lambda: None
    root = f'/api/topics/{f["topic"]}/browser-imports'
    with TestClient(app, base_url="http://127.0.0.1") as http:
        assert http.get(root, headers={"Host": "remote.invalid"}).status_code == 403
        assert http.post(root, json=f["request"].model_dump(), headers={"Origin": "https://publisher.invalid"}).status_code == 403
        assert http.post(root, content=b"private-credential", headers={"Content-Type": "application/json"}).json() == {"detail": "browser_import_invalid_request"}
        assert http.post(root, content=b"x" * 1_000_001, headers={"Content-Type": "application/json"}).status_code == 413
        batch = http.post(root, json=f["request"].model_dump()).json()
        url = root + "/" + batch["batch_id"]
        for item in f["request"].items:
            response = http.put(url + "/items/" + item.item_id + "/pdf", content=f["raw"], headers={"Content-Type": "application/pdf"})
            assert response.status_code == 200, response.text
        staged = http.get(url).json()
        request = dict(preview_digest=staged["preview_digest"], item_ids=["paper-0"], identity_confirmed=True)
        assert http.post(url + "/confirm", json={**request, "identity_confirmed": 1}).status_code == 422
        saved = http.post(url + "/confirm", json=request)
        assert saved.status_code == 200, saved.text
        assert saved.json()["items"][0]["saved"] is not None
        assert saved.json()["items"][1]["saved"] is None
        assert "owner_user_id" not in json.dumps(saved.json())
