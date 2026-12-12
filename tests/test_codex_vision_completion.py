"""Offline completion, retained diagnostics and receipt tamper boundaries."""

from contextlib import closing
from copy import deepcopy
import json
import sqlite3

import pytest

from app.domain import prepared_review, journal_review_input
from app.domain.review_preparation import encoded, sha
from app.domain.review_range_input import build_packet
from app.repositories import ai_review_drafts
from app.services.providers.base import (
    ProviderError,
    ProviderOutputError,
    ProviderReportedFailure,
    ProviderRequest,
    ProviderResult,
)
from app.services.codex_cli_report_draft import CliExecResult
from app.services.providers.codex_cli_completion import read_completion
from app.services.providers.codex_journal_process import CliRuntime
from app.services.providers.codex_prepared_review_vision import CodexPreparedVisionProvider
from app.services.providers import codex_vision_completion as completion
from app.services.providers import codex_prepared_review_vision_plan_v4 as old
from tests import test_review_vision as vision, test_codex_prepared_review as cli

seeded, linked, vision_case = vision.seeded, vision.linked, vision.vision_case
CACHE = "2026-12-11T05:38:24.272949Z ERROR codex_models_manager::cache: failed to load models cache: missing field `base_instructions` at line 138 column 5\n"


def warning(model="fixture-vision"):
    return dict(
        type="item.completed",
        item=dict(
            id="metadata",
            type="error",
            message=f"Model metadata for `{model}` not found. Defaulting to fallback metadata; this can degrade performance and cause issues.",
        ),
    )


def rows(final="{}"):
    return [
        dict(type="thread.started", thread_id="fixture-thread"),
        warning(),
        dict(type="turn.started"),
        dict(type="item.completed", item=dict(id="answer", type="agent_message", text=final)),
        dict(type="turn.completed", usage=dict(input_tokens=12, output_tokens=3)),
    ]


def capture(events=None, final="{}", stderr=CACHE):
    return completion.Capture(
        exit_code=0,
        timed_out=False,
        stdout="\n".join(json.dumps(e) for e in events or rows(final)),
        stderr=stderr,
        last_message=final,
    )


def test_exact_startup_warning_is_preserved_without_changing_legacy_reader():
    value = capture()
    result = completion.assess(value, "fixture-vision")
    assert result.thread_id == "fixture-thread"
    assert [d["code"] for d in result.diagnostics] == ["MODEL_METADATA_FALLBACK", "MODEL_CACHE_SCHEMA_INVALID"]
    assert result.diagnostics[0]["message"] == warning()["item"]["message"]
    assert result.diagnostics[1]["message"] == CACHE.rstrip("\n")
    with pytest.raises(ProviderError, match="completion_unconfirmed"):
        read_completion(value.stdout, value.last_message, 0, error_prefix="paper_codex")
    ordinary = capture([rows()[0], *rows()[2:]], stderr="")
    assert completion.assess(ordinary, "fixture-vision").diagnostics == []


@pytest.mark.parametrize(
    "fault",
    [
        "other-model",
        "unknown-error",
        "extra-warning",
        "during-turn",
        "before-thread",
        "top-level-error",
        "extra-warning-field",
        "id-reuse",
        "missing-turn",
        "two-turns",
        "tool",
        "image-tool",
        "missing-final",
        "mismatch",
        "extra-message",
        "unknown-stderr",
        "cache-without-warning",
        "extra-stderr",
        "duplicate-key",
        "malformed-json",
        "nonzero",
        "timeout",
        "missing-completion",
        "bad-failure",
        "oversize",
    ],
)
def test_warning_never_licenses_failed_or_ambiguous_completion(fault):
    events = rows()
    kw = {}
    if fault == "other-model":
        events[1] = warning("different")
    elif fault == "unknown-error":
        events[1]["item"]["message"] = "Authentication failed"
    elif fault == "extra-warning":
        events.insert(2, deepcopy(events[1]))
    elif fault == "during-turn":
        events[1], events[2] = events[2], events[1]
    elif fault == "before-thread":
        events[0], events[1] = events[1], events[0]
    elif fault == "top-level-error":
        events[1] = dict(type="error", message=warning()["item"]["message"])
    elif fault == "extra-warning-field":
        events[1]["item"]["retrying"] = True
    elif fault == "id-reuse":
        events[3]["item"]["id"] = "metadata"
    elif fault == "missing-turn":
        del events[2]
    elif fault == "two-turns":
        events.extend(rows()[2:])
    elif fault in {"tool", "image-tool"}:
        events[3]["item"]["type"] = "command_execution" if fault == "tool" else "view_image"
    elif fault == "missing-final":
        kw["last_message"] = ""
    elif fault == "mismatch":
        kw["last_message"] = "different"
    elif fault == "extra-message":
        events.insert(3, dict(type="item.completed", item=dict(id="extra", type="agent_message", text="extra")))
    elif fault == "unknown-stderr":
        kw["stderr"] = "ERROR provider rejected the request\n"
    elif fault == "cache-without-warning":
        del events[1]
    elif fault == "extra-stderr":
        kw["stderr"] = CACHE + "ERROR something else\n"
    elif fault == "nonzero":
        kw["exit_code"] = 1
    elif fault == "timeout":
        kw["timed_out"] = True
    elif fault == "missing-completion":
        events.pop()
    elif fault == "bad-failure":
        events[-1] = dict(type="turn.failed")
    elif fault == "oversize":
        kw["stderr"] = "x" * 32769
    value = capture(events).model_copy(update=kw)
    if fault == "duplicate-key":
        value = value.model_copy(
            update={"stdout": value.stdout.replace('"thread.started"', '"thread.started", "type":"thread.started"', 1)}
        )
    if fault == "malformed-json":
        value = value.model_copy(update={"stdout": value.stdout + "\n{broken"})
    with pytest.raises(ProviderError):
        completion.assess(value, "fixture-vision")


def test_terminal_failure_stays_reported_failure_with_metadata_warning():
    events = rows()
    events[-1] = dict(type="turn.failed", error=dict(message="real failure"))
    with pytest.raises(ProviderReportedFailure):
        completion.assess(capture(events), "fixture-vision")


def bound(vision_case, tmp_path):
    packet = build_packet(vision.prepare(vision_case))
    contract = prepared_review.prepare(packet, provider_name="codex_cli", model="fixture-vision")
    runtime = cli.runtime_at(tmp_path / "cli", contract)
    output = json.loads((tmp_path / "cli/output.json").read_text(encoding="utf8"))
    output["source_visual_sha256"] = packet["source_visual_sha256"]
    raw = json.dumps(output, ensure_ascii=False)
    _, _, manifest = old.build_plan(
        contract, runtime_identity=runtime.identity(), reasoning_effort="low", timeout_seconds=30
    )
    return packet, contract, manifest, raw, runtime


def test_reassessment_and_historical_receipts_reopen_and_journal_keeps_warnings_not_stream(vision_case, tmp_path):
    packet, contract, manifest, raw, _ = bound(vision_case, tmp_path)
    value = capture(final=raw)
    record = completion.transport_record(contract, manifest, value, origin="PRESERVED_CAPTURE_REASSESSMENT")
    historical = old.transport_record(
        contract, ProviderResult("codex_cli", "not_reported", "fixture-thread", json.loads(raw), raw_text=raw), manifest
    )
    assert record["validation"]["execution"]["completion_status"] == "COMPLETED_WITH_WARNINGS"
    completion.validate_transport(record, packet)
    old.validate_transport(historical, packet)
    with closing(sqlite3.connect(tmp_path / "receipts.sqlite")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        saved = [
            ai_review_drafts.append_input_receipt_in(db, r, input_packet=packet, input_origin="FIXTURE_SYNTHETIC")
            for r in (historical, record)
        ]
        assert saved[0]["receipt_id"] != saved[1]["receipt_id"]
        for r in saved:
            assert ai_review_drafts.get_input_receipt_in(db, vision_case["topic"], r["receipt_id"]) == r
        frozen = journal_review_input.freeze(
            db,
            vision_case["topic"],
            dict(receipt_id=saved[1]["receipt_id"], component_ids=["/evidence_spans/0/text"]),
            [(vision_case["run"], vision_case["paper"])],
        )
        paper = dict(paper_version_id=vision_case["version"], review_input=frozen)
        attached = journal_review_input.attachment(paper)
        marker = attached["validation"]["execution"]
        assert marker["diagnostics"] == record["validation"]["execution"]["diagnostics"]
        assert marker["schema_version"] == completion.SUMMARY and "capture" not in marker
        assert "image_base64" not in encoded(attached)
        assert marker["evaluation_origin"] == "PRESERVED_CAPTURE_REASSESSMENT"


@pytest.mark.parametrize("fault", ["diagnostics", "capture", "digest", "output", "origin", "status", "model"])
def test_recomputed_or_mismatched_capture_receipt_is_rejected(vision_case, tmp_path, fault):
    packet, contract, manifest, raw, _ = bound(vision_case, tmp_path)
    record = completion.transport_record(
        contract, manifest, capture(final=raw), origin="PRESERVED_CAPTURE_REASSESSMENT"
    )
    marker = record["validation"]["execution"]
    if fault == "diagnostics":
        marker["diagnostics"] = []
    elif fault == "capture":
        marker["capture"]["stderr"] += "ERROR denied\n"
        marker["capture_sha256"] = sha(encoded(marker["capture"]))
    elif fault == "digest":
        marker["capture_sha256"] = "0" * 64
    elif fault == "output":
        record["draft"]["method_summary"] = "replaced"
    elif fault == "origin":
        marker["evaluation_origin"] = "VERIFIED_LIVE"
    elif fault == "status":
        marker["completion_status"] = "COMPLETED"
    elif fault == "model":
        marker["manifest"]["model"] = "different"
    with pytest.raises(ValueError, match="transport_invalid"):
        completion.validate_transport(record, packet)


def test_live_adapter_captures_stderr_and_warning_once_without_retry(vision_case, tmp_path):
    packet, contract, _, raw, runtime = bound(vision_case, tmp_path)
    root = tmp_path / "cli"
    (root / "output.json").write_text(raw, encoding="utf8")
    script = root / "fake_cli.py"
    text = script.read_text(encoding="utf8")
    text = text.replace(
        "for event in events: print",
        f"events.insert(1,{warning()!r})\nsys.stderr.buffer.write({CACHE.encode('utf8')!r})\nfor event in events: print",
    )
    script.write_text(text, encoding="utf8")
    # Pin the changed synthetic launcher; no real CLI is used.
    runtime = CliRuntime(runtime.launcher, dict(runtime.environment), runtime.workspace)
    provider = CodexPreparedVisionProvider(contract, runtime=runtime, reasoning_effort="low", timeout_seconds=30)
    result = provider.generate_record(ProviderRequest(**contract["provider_request"]))
    assert (root / "launches.log").read_text().splitlines() == ["launch"]
    completion.validate_transport(result, packet)
    marker = result["validation"]["execution"]
    assert marker["evaluation_origin"] == "LIVE_CAPTURE" and marker["capture"]["stderr"] == CACHE
    assert len(marker["diagnostics"]) == 2
    assert marker["authority"] == "NOT_ESTABLISHED" and marker["live_execution"] == "NOT_VERIFIED"


@pytest.mark.parametrize("fault", ["invalid-json", "wrong-source", "wrong-schema"])
def test_warning_completion_still_requires_valid_bound_output(vision_case, tmp_path, fault):
    _, contract, manifest, raw, _ = bound(vision_case, tmp_path)
    if fault == "invalid-json":
        raw = "{broken"
    else:
        output = json.loads(raw)
        output["source_visual_sha256" if fault == "wrong-source" else "schema_version"] = "invalid"
        raw = json.dumps(output)
    result = CliExecResult(**capture(final=raw).model_dump())
    with pytest.raises(ProviderOutputError, match="paper_codex_output_invalid"):
        completion.from_process(contract, manifest, result)
