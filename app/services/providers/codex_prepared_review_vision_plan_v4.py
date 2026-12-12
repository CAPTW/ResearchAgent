"""Vision V4 removes an unsupported strict-config key; built-in tools remain CLI-owned."""
from typing import Any

from app.domain import prepared_review
from app.domain.journal_exchange import preserved_json
from app.services.providers.base import ProviderRequest, ProviderResult
from app.services.providers import codex_prepared_review_vision_plan_v3 as previous
from app.services.providers.codex_vision_wire import PROFILE_V4, argv_v4, split

MANIFEST_SCHEMA = "CODEX_PREPARED_REVIEW_VISION_CLI_V4"
TRANSPORT_SCHEMA = "PREPARED_REVIEW_VISION_TRANSPORT_V4"


def build_plan(contract: dict[str, Any], *, runtime_identity: dict[str, Any], reasoning_effort: str,
               timeout_seconds: float) -> tuple[str, str, dict[str, Any]]:
    stdin, schema, manifest = previous.build_plan(contract, runtime_identity=runtime_identity,
        reasoning_effort=reasoning_effort, timeout_seconds=timeout_seconds)
    _, pages = split(ProviderRequest(**contract["provider_request"]))
    manifest.update(builtin_tool_policy="CLI_OWNED_NOT_ISOLATED", builtin_tools_disabled=False,
        image_generation="DISABLED_BY_CONFIG", startup_update_check=False, schema_version=MANIFEST_SCHEMA, adapter_version="4", runtime_profile=PROFILE_V4,
        argv_shape=argv_v4(("{explicit_launcher}",), "{attempt_dir}", manifest["model"], reasoning_effort, pages))
    return stdin, schema, manifest


def _marker(contract: dict[str, Any], raw: str, manifest: dict[str, Any]) -> dict[str, Any]:
    _, _, expected = build_plan(contract, runtime_identity=manifest["runtime_identity"],
        reasoning_effort=manifest["reasoning_effort"], timeout_seconds=manifest["timeout_seconds"])
    if preserved_json(manifest) != preserved_json(expected):
        raise ValueError("paper_codex_transport_invalid")
    return dict(schema_version=TRANSPORT_SCHEMA, adapter_id="xrml-codex-prepared-review", adapter_version="4", manifest=expected,
        manifest_sha256=prepared_review.sha(preserved_json(expected)), response_sha256=prepared_review.sha(raw),
        authority="NOT_ESTABLISHED", live_execution="NOT_VERIFIED")


def transport_record(contract: dict[str, Any], response: ProviderResult, manifest: dict[str, Any]) -> dict[str, Any]:
    record = prepared_review.result(contract, response)
    raw = record["validation"]["prepared_execution"]["response"]["raw_text"]
    record["validation"]["execution"] = _marker(contract, raw, manifest)
    return record


def validate_transport(record: dict[str, Any], packet: dict[str, Any]) -> None:
    try:
        prepared_review.validate_record(record, packet)
        proof, marker = record["validation"]["prepared_execution"], record["validation"]["execution"]
        expected = _marker(proof["contract"], proof["response"]["raw_text"], marker["manifest"])
        if preserved_json(marker) != preserved_json(expected):
            raise ValueError()
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValueError("paper_codex_transport_invalid") from None
