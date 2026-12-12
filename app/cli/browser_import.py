"""Explicit file list -> loopback app. No browser/credential discovery."""
import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import Field

from app.domain import browser_import as domain
from app.domain.path_safety import is_reparse_point


class LocalFile(domain.Strict):
    item_id: domain.Identifier
    path: str = Field(min_length=1, max_length=1000)


class Manifest(domain.Strict):
    schema_version: str = Field(pattern="^BROWSER_IMPORT_MANIFEST_V1$")
    topic_id: domain.Identifier
    request: domain.Create
    files: list[LocalFile] = Field(min_length=1, max_length=10)


def validate(manifest_path: Path, root: Path) -> tuple[Manifest, dict[str, bytes]]:
    root = root.absolute()
    if any(is_reparse_point(p) for p in (*root.parents, root)):
        raise ValueError("browser_import_unsafe_root")
    if manifest_path.stat().st_size > 1_000_000:
        raise ValueError("browser_import_manifest_too_large")
    manifest = Manifest.model_validate_json(manifest_path.read_bytes())
    expected = {i.item_id: i for i in manifest.request.items}
    if len({f.item_id for f in manifest.files}) != len(manifest.files) or {f.item_id for f in manifest.files} != set(expected):
        raise ValueError("browser_import_file_mapping_invalid")
    blobs = {}
    for file in manifest.files:
        relative = PurePosixPath(file.path)
        if (relative.is_absolute() or ".." in relative.parts or "\\" in file.path or ":" in file.path
                or relative.suffix.lower() != ".pdf"):
            raise ValueError("browser_import_unsafe_file")
        path = root.joinpath(*relative.parts)
        if (not path.resolve().is_relative_to(root.resolve())
                or any(is_reparse_point(p) for p in (*path.parents, path))):
            raise ValueError("browser_import_unsafe_file")
        before = path.stat()
        if before.st_nlink != 1 or not path.is_file() or before.st_size != expected[file.item_id].bytes:
            raise ValueError("browser_import_file_changed")
        with path.open("rb") as reader:
            raw = reader.read(domain.MAX_PDF_BYTES + 1)
        after = path.stat()
        if ((before.st_ino, before.st_mtime_ns, before.st_size) != (after.st_ino, after.st_mtime_ns, after.st_size)
                or hashlib.sha256(raw).hexdigest() != expected[file.item_id].sha256
                or len(raw) != before.st_size):
            raise ValueError("browser_import_file_changed")
        blobs[file.item_id] = raw
    return manifest, blobs


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: object, code: int, msg: str, headers: object, newurl: str) -> None:
        raise ValueError("browser_import_redirect_rejected")


def transport(base_url: str) -> Callable[[str, str, bytes | None, str], object]:
    url = urlsplit(base_url)
    if (url.scheme != "http" or url.hostname != "127.0.0.1" or url.port is None
            or url.username or url.password or url.query or url.fragment or url.path not in {"", "/"}):
        raise ValueError("browser_import_loopback_required")
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def send(method: str, path: str, body: bytes | None, content_type: str = "application/json") -> object:
        request = Request(base_url.rstrip("/") + path, data=body, method=method, headers={"Content-Type": content_type})
        try:
            with opener.open(request, timeout=30) as response:
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise ValueError("browser_import_response_too_large")
                return json.loads(raw)
        except HTTPError as exc:
            # No cookie/header/body echo. OIDC deployments are not bypassed;
            # this CLI targets the approved local AUTH_MODE=disabled instance.
            raise ValueError(f"browser_import_http_{exc.code}") from None

    return send


def stage(manifest: Manifest, blobs: dict[str, bytes], send: Callable[[str, str, bytes | None, str], object]) -> dict[str, object]:
    root = "/api/topics/" + quote(manifest.topic_id, safe="") + "/browser-imports"
    result = send("POST", root, manifest.request.model_dump_json().encode(), "application/json")
    if (not isinstance(result, dict) or not isinstance(result.get("batch_id"), str)
            or result.get("topic_id") != manifest.topic_id or result.get("request") != manifest.request.model_dump()):
        raise ValueError("browser_import_response_invalid")
    batch_id = result["batch_id"]
    if not re.fullmatch(r"bi_[a-f0-9]{64}", batch_id):
        raise ValueError("browser_import_response_invalid")
    # A validation failure belongs to one item; an operator can repair and
    # explicitly restage that immutable batch. Never retry HTTP implicitly.
    failures = []
    for item in manifest.request.items:
        try:
            send("PUT", root + "/" + quote(batch_id, safe="") + "/items/" + quote(item.item_id, safe="") + "/pdf",
                blobs[item.item_id], "application/pdf")
        except ValueError:
            failures.append(item.item_id)
    return {"batch": send("GET", root + "/" + quote(batch_id, safe=""), None, "application/json"), "failed_item_ids": failures}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["validate", "stage", "status", "confirm"])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--base-url")
    parser.add_argument("--batch-id")
    parser.add_argument("--preview-digest")
    parser.add_argument("--item-id", action="append", default=[])
    parser.add_argument("--confirm-selected-papers", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action in {"validate", "stage"}:
            if args.root is None:
                raise ValueError("browser_import_root_required")
            manifest, blobs = validate(args.manifest, args.root)
        else:
            if args.manifest.stat().st_size > 1_000_000:
                raise ValueError("browser_import_manifest_too_large")
            manifest = Manifest.model_validate_json(args.manifest.read_bytes())
            blobs = {}
        result: object = {"status": "LOCAL_BYTES_MATCH_MANIFEST_NOT_IMPORTED", "items": len(blobs)}
        if args.action != "validate":
            if not args.base_url:
                raise ValueError("browser_import_base_url_required")
            send = transport(args.base_url)
            if args.action == "stage":
                result = stage(manifest, blobs, send)
            else:
                if not args.batch_id or not re.fullmatch(r"bi_[a-f0-9]{64}", args.batch_id):
                    raise ValueError("browser_import_batch_required")
                route = "/api/topics/" + quote(manifest.topic_id, safe="") + "/browser-imports/" + quote(args.batch_id, safe="")
                if args.action == "confirm":
                    confirmation = domain.Confirm(preview_digest=args.preview_digest, item_ids=args.item_id,
                        identity_confirmed=args.confirm_selected_papers)
                    result = send("POST", route + "/confirm", confirmation.model_dump_json().encode(), "application/json")
                else:
                    result = send("GET", route, None, "application/json")
        print(json.dumps(result, ensure_ascii=False))
        return 2 if isinstance(result, dict) and result.get("failed_item_ids") else 0
    except (ValueError, OSError):
        print(json.dumps({"status": "REJECTED", "reason": "browser_import_command_failed"}))
        return 1
