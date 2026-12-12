"""Deterministic text/image split. Never forward base64 as if it were vision."""
from copy import deepcopy
from dataclasses import asdict
import json

from pydantic import JsonValue

from app.domain import review_vision
from app.domain.review_preparation import encoded
from app.services.providers.base import ProviderRequest
from app.services.providers.codex_cli_profile_v2 import argv as text_argv

PROFILE = "CODEX_PAPER_VISION_CLI_V1"
PROFILE_V2 = "CODEX_PAPER_VISION_CLI_V2"
PROFILE_V3 = "CODEX_PAPER_VISION_CLI_V3"
PROFILE_V4 = "CODEX_PAPER_VISION_CLI_V4"


def split(request: ProviderRequest) -> tuple[str, list[review_vision.Page]]:
    if request.schema_name != "PREPARED_PAPER_REVIEW_DRAFT_V4":
        raise ValueError("paper_codex_vision_request_invalid")
    packet = json.loads(request.prompt)
    review_vision.validate_packet(packet)
    record = review_vision.Record.model_validate(packet["vision_preparation"], strict=True)
    wire = deepcopy(packet)
    # Archive identity remains in the contract, but actor/request bookkeeping
    # and duplicate text/image encodings are not part of the provider wire.
    wire.pop("vision_preparation")
    wire["page_images"] = attachments(record.vision.pages)
    data = asdict(request)
    data["prompt"] = encoded(wire)
    return encoded(data), record.vision.pages


def attachments(pages: list[review_vision.Page]) -> list[dict[str, JsonValue]]:
    return [dict(filename=f"page-{p.page_number}.png", page_number=p.page_number,
        sha256=p.image_sha256, bytes=p.image_bytes, mime_type=p.mime_type, width=p.width, height=p.height) for p in pages]


def argv(prefix: tuple[str, ...], cwd: str, model: str, effort: str, pages: list[review_vision.Page]) -> list[str]:
    result = text_argv(prefix, cwd, model, effort)
    for page in pages:
        # capture's cwd is the private attempt directory. Relative names keep
        # immutable manifests readable across Windows and Linux.
        result[-1:-1] = ["--image", f"page-{page.page_number}.png"]
    return result


def argv_v2(prefix: tuple[str, ...], cwd: str, model: str, effort: str, pages: list[review_vision.Page]) -> list[str]:
    result = argv(prefix, cwd, model, effort, pages)
    # agents is a map of role definitions, not a feature-toggle namespace.
    # features.multi_agent=false remains the explicit subagent restriction.
    index = result.index("agents.enabled=false")
    if result[index - 1] != "-c":
        raise ValueError("paper_codex_configuration_invalid")
    del result[index - 1:index + 1]
    return result


def argv_v3(prefix: tuple[str, ...], cwd: str, model: str, effort: str, pages: list[review_vision.Page]) -> list[str]:
    result = argv_v2(prefix, cwd, model, effort, pages)
    # --image accepts multiple values. End options before the stdin sentinel;
    # otherwise the CLI treats '-' as another local image path.
    result[-1:-1] = ["--"]
    return result


def argv_v4(prefix: tuple[str, ...], cwd: str, model: str, effort: str, pages: list[review_vision.Page]) -> list[str]:
    result = argv_v3(prefix, cwd, model, effort, pages)
    # CLI 0.144.6 rejects this obsolete key under --strict-config. Its built-in
    # view_image tool remains CLI-owned; removing the key is NOT tool isolation.
    index = result.index("tools.view_image=false")
    if result[index - 1] != "-c":
        raise ValueError("paper_codex_configuration_invalid")
    del result[index - 1:index + 1]
    result[-2:-2] = ["-c", "features.image_generation=false", "-c", "check_for_update_on_startup=false"]
    return result
