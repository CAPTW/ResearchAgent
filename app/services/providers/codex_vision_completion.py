"""Versioned Vision completion assessment; never launch or silently discard errors.

Only the exact, model-bound startup metadata fallback diagnostic is nonfatal.
The complete capture and derived diagnostics remain in the receipt. The legacy
completion reader and historical V1-V4 receipt readers stay unchanged.
"""
from dataclasses import asdict, dataclass
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.domain import prepared_review
from app.domain.journal_exchange import preserved_json
from app.services.codex_cli_report_draft import CliExecResult
from app.services.providers.base import ProviderError, ProviderOutputError, ProviderResult
from app.services.providers.codex_cli_completion import _event, read_completion
from app.services.providers.codex_journal_plan import MAX_FINAL_BYTES, MAX_STDERR_BYTES, MAX_STREAM_BYTES
from app.services.providers import codex_prepared_review_vision_plan_v4 as plan

SCHEMA = "PREPARED_REVIEW_VISION_CAPTURE_TRANSPORT_V1"
SUMMARY = "PREPARED_REVIEW_VISION_CAPTURE_SUMMARY_V1"
POLICY = "CODEX_VISION_COMPLETION_V1"
Origin = Literal["LIVE_CAPTURE", "PRESERVED_CAPTURE_REASSESSMENT"]
# Only these model-cache schema diagnostics may accompany the exact pre-turn
# fallback. Unknown variants, other stderr and failures still block completion.
_CACHE = re.compile(
    r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ERROR codex_models_manager::cache: "
    r"failed to load models cache: (?:missing field `base_instructions`|unknown variant `audio`, expected `text` or `image`)"
    r" at line \d+ column \d+"
)


class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    last_message: str


@dataclass(frozen=True)
class Completion:
    thread_id: str
    usage: dict[str, int]
    diagnostics: list[dict[str, str]]


def assess(capture: Capture, model: str) -> Completion:
    if capture.timed_out:
        raise ProviderError("paper_codex_process_outcome_unknown")
    if capture.exit_code != 0:
        raise ProviderError("paper_codex_exit_outcome_unknown")
    try:
        for text, maximum in ((capture.stdout, MAX_STREAM_BYTES), (capture.stderr, MAX_STDERR_BYTES),
                              (capture.last_message, MAX_FINAL_BYTES)):
            if len(text.encode("utf-8")) > maximum:
                raise ValueError()
        events = [_event(line) for line in capture.stdout.split("\n") if line.strip(" \t\r")]
        if len(events) < 4 or events[0].get("type") != "thread.started":
            raise ValueError()
        diagnostics: list[dict[str, str]] = []
        generation = events
        expected = f"Model metadata for `{model}` not found. Defaulting to fallback metadata; this can degrade performance and cause issues."
        if events[1].get("type") == "item.completed":
            event, item = events[1], events[1].get("item")
            if (set(event) != {"type", "item"} or not isinstance(item, dict) or set(item) != {"id", "type", "message"}
                    or item["type"] != "error" or item["message"] != expected
                    or not isinstance(item["id"], str) or not 1 <= len(item["id"]) <= 200
                    or events[2].get("type") != "turn.started"
                    or any(isinstance(row.get("item"), dict) and row["item"].get("id") == item["id"] for row in events[2:])):
                raise ValueError()
            diagnostics.append(dict(code="MODEL_METADATA_FALLBACK", severity="WARNING", message=expected,
                                    phase="BEFORE_TURN", item_id=item["id"]))
            # The classified event is retained in the archive and diagnostics.
            # Every remaining event must pass the unchanged generation reader.
            generation = [events[0], *events[2:]]
        stderr_lines = capture.stderr.splitlines()
        if stderr_lines:
            if len(stderr_lines) != 1 or not diagnostics or not _CACHE.fullmatch(stderr_lines[0]):
                raise ValueError()
            diagnostics.append(dict(code="MODEL_CACHE_SCHEMA_INVALID", severity="WARNING",
                                    message=stderr_lines[0], phase="STARTUP_STDERR"))
        messages = [row for row in generation if row.get("type") == "item.completed"
                    and isinstance(row.get("item"), dict) and row["item"].get("type") == "agent_message"]
        if len(messages) > 1:
            raise ValueError()
        thread, usage = read_completion("\n".join(preserved_json(row) for row in generation), capture.last_message,
                                        capture.exit_code, error_prefix="paper_codex")
        return Completion(thread, usage, diagnostics)
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError, RecursionError):
        raise ProviderError("paper_codex_completion_unconfirmed") from None


def transport_record(contract: dict[str, Any], manifest: dict[str, Any], capture: Capture,
                     *, origin: Origin) -> dict[str, Any]:
    if origin not in {"LIVE_CAPTURE", "PRESERVED_CAPTURE_REASSESSMENT"}:
        raise ValueError("paper_codex_capture_origin_invalid")
    _, _, expected = plan.build_plan(contract, runtime_identity=manifest["runtime_identity"],
        reasoning_effort=manifest["reasoning_effort"], timeout_seconds=manifest["timeout_seconds"])
    if preserved_json(expected) != preserved_json(manifest):
        raise ValueError("paper_codex_transport_invalid")
    completion = assess(capture, expected["model"])
    response = ProviderResult("codex_cli", "not_reported", completion.thread_id, json.loads(capture.last_message),
                              usage=completion.usage, raw_text=capture.last_message)
    record = prepared_review.result(contract, response)
    archived = capture.model_dump()
    record["validation"]["execution"] = dict(schema_version=SCHEMA, adapter_id="xrml-codex-prepared-review", adapter_version="4",
        manifest=expected, manifest_sha256=prepared_review.sha(preserved_json(expected)),
        response_sha256=prepared_review.sha(capture.last_message), completion_policy=POLICY, evaluation_origin=origin,
        completion_status="COMPLETED_WITH_WARNINGS" if completion.diagnostics else "COMPLETED",
        diagnostics=completion.diagnostics, capture=archived, capture_sha256=prepared_review.sha(preserved_json(archived)),
        authority="NOT_ESTABLISHED", live_execution="NOT_VERIFIED", actual_model_identity="NOT_INDEPENDENTLY_VERIFIED")
    return record


def from_process(contract: dict[str, Any], manifest: dict[str, Any], result: CliExecResult) -> dict[str, Any]:
    try:
        return transport_record(contract, manifest, Capture.model_validate(asdict(result), strict=True), origin="LIVE_CAPTURE")
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ProviderOutputError("paper_codex_output_invalid") from None


def validate_transport(record: dict[str, Any], packet: dict[str, Any]) -> None:
    try:
        prepared_review.validate_record(record, packet)
        marker = record["validation"]["execution"]
        expected = transport_record(record["validation"]["prepared_execution"]["contract"], marker["manifest"],
            Capture.model_validate(marker["capture"], strict=True), origin=marker["evaluation_origin"])
        # Compare the full domain response as well as the capture marker.
        actual = {key: record[key] for key in expected}
        if preserved_json(actual) != preserved_json(expected):
            raise ValueError()
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, ProviderError):
        raise ValueError("paper_codex_transport_invalid") from None


def summary(marker: dict[str, Any]) -> dict[str, Any]:
    """Journal gets diagnostics/digests, never the CLI stream or unselected text."""
    return {key: value for key, value in marker.items() if key not in {"capture", "schema_version"}} | dict(
        schema_version=SUMMARY, capture_delivery="NOT_FORWARDED_TO_JOURNAL_PROVIDER")
