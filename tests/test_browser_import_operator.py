"""The operator reads exactly the manifest's files, without a browser profile."""
import hashlib
import json
import os

import pytest

from app.cli.browser_import import Manifest, transport, validate
from tests.test_browser_import import observation


@pytest.fixture
def local_manifest(tmp_path):
    root = tmp_path / "downloads"
    root.mkdir()
    raw = b"bounded fixture"
    (root / "one.pdf").write_bytes(raw)
    value = dict(schema_version="BROWSER_IMPORT_MANIFEST_V1", topic_id="synthetic-topic",
        request=dict(request_id="batch", items=[observation(0, raw).model_dump()]), files=[dict(item_id="paper-0", path="one.pdf")])
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(value), encoding="utf8")
    return root, manifest, value


def test_exact_file_list_and_hash(local_manifest):
    root, path, _ = local_manifest
    (root / "unrelated.pdf").write_bytes(b"not part of the batch")
    manifest, blobs = validate(path, root)
    assert isinstance(manifest, Manifest) and list(blobs) == ["paper-0"]
    assert hashlib.sha256(blobs["paper-0"]).hexdigest() == manifest.request.items[0].sha256


@pytest.mark.parametrize("filename", ["../one.pdf", "/one.pdf", "C:/one.pdf", "one.pdf:stream", "sub\\one.pdf", "one.crdownload"])
def test_path_escape_partial_and_alternate_stream_rejected(local_manifest, filename):
    root, path, value = local_manifest
    value["files"][0]["path"] = filename
    path.write_text(json.dumps(value), encoding="utf8")
    with pytest.raises(ValueError):
        validate(path, root)


def test_changed_bytes_and_hardlink_rejected(local_manifest):
    root, path, _ = local_manifest
    os.link(root / "one.pdf", root / "linked.pdf")
    with pytest.raises(ValueError):
        validate(path, root)


@pytest.mark.parametrize("base", ["https://127.0.0.1:8002", "http://localhost:8002", "http://example.invalid:8002", "http://user:secret@127.0.0.1:8002", "http://127.0.0.1:8002/path", "http://127.0.0.1:8002?token=secret"])
def test_transport_never_inherits_remote_or_credential_urls(base):
    with pytest.raises(ValueError, match="loopback_required"):
        transport(base)


def test_status_does_not_need_downloaded_files(local_manifest, monkeypatch, capsys):
    from app.cli import browser_import
    root, manifest, _ = local_manifest
    (root / "one.pdf").unlink()
    requests = []
    def send(*args):
        requests.append(args)
        return {"state": "preserved"}
    monkeypatch.setattr(browser_import, "transport", lambda _: send)
    assert browser_import.main(["status", "--manifest", str(manifest), "--base-url", "http://127.0.0.1:8002", "--batch-id", "bi_" + "a" * 64]) == 0
    assert len(requests) == 1 and requests[0][0] == "GET"
    assert json.loads(capsys.readouterr().out) == {"state": "preserved"}
