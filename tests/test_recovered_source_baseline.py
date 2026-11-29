"""A finite restart must not become a generic missing-history escape hatch."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from tests import history_contract_baseline as hcb, source_tree_context as stc
from tests import test_source_tree_context as fixtures
from tools import public_content_policy as pcp, recovered_source_baseline as recovery

install_pin = fixtures.install_pin


def test_distribution_cli_still_runs_without_an_installed_project(tmp_path):
    scripts = tmp_path / "tools"
    scripts.mkdir()
    source = Path(__file__).resolve().parents[1] / "tools"
    for name in ("package_source_distribution.py", "git_object_source.py",
                 "public_content_policy.py", "recovered_source_baseline.py"):
        shutil.copy2(source / name, scripts / name)
    result = subprocess.run(
        [str(Path(getattr(sys, "_base_executable", sys.executable)).resolve()), "-I", "-B",
         str(scripts / "package_source_distribution.py"), "--help"],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "--check-only" in result.stdout


@pytest.fixture
def recovered(tmp_path, monkeypatch):
    repo = tmp_path / "recovered"
    fixtures.make_tree(repo, public=False, with_git=True)
    revision = fixtures.git(repo, "rev-parse", "HEAD")
    tree = fixtures.git(repo, "rev-parse", "HEAD^{tree}")
    path = "docs/preserved.txt"
    data = b"synthetic preserved bytes\n"
    (repo / path).write_bytes(data)
    pins = {path: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}}
    manifest = {"root_commit": revision, "root_tree": tree, "preserved_untracked": pins}
    raw = json.dumps(manifest, sort_keys=True).encode()
    marker = repo / recovery.MANIFEST_PATH
    marker.parent.mkdir(parents=True)
    marker.write_bytes(raw)
    fixtures.git(repo, "add", recovery.MANIFEST_PATH)
    monkeypatch.setattr(recovery, "ROOT_COMMIT", revision)
    monkeypatch.setattr(recovery, "ROOT_TREE", tree)
    monkeypatch.setattr(recovery, "MANIFEST_SHA256", hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(pcp, "PRESERVED_DOCUMENTS", pins)
    policy = pcp.generate(["README.md", "docs/guide.md", "docs/private.md", path, recovery.MANIFEST_PATH],
                          public_required=frozenset({"README.md", "docs/guide.md"}))
    policy["preserved_untracked_documents"] = pins
    return repo, pcp.load(data=json.dumps(policy).encode()), path, policy


def test_verified_root_uses_frozen_contract_without_becoming_public(recovered, tmp_path, install_pin):
    repo, policy, path, _ = recovered
    origin = tmp_path / "historical"
    fixtures.make_tree(origin, public=False, with_git=True)
    (origin / "earlier.py").write_text("# synthetic historical revision\n", encoding="utf-8")
    revision = fixtures.commit(origin)
    install_pin(fixtures.pin(origin, revision, "README.md"))
    context = stc.inspect_source_tree(repo, policy)
    assert context.recovered_baseline and not context.is_public
    assert path not in context.paths and (repo / path).is_file()
    assert hcb._commit_mode(str(repo), revision) == "fixture"
    assert hcb.source_current_bytes_match(context, revision, "README.md")
    with pytest.raises(pcp.PolicyError, match="outside Git"):
        context.validate_paths([*context.paths, path])
    with pytest.raises(pcp.PolicyError, match="no longer exists"):
        context.validate_paths([p for p in context.paths if p != "README.md"])


@pytest.mark.parametrize("mutation,expected", [
    ("manifest", "checksum"), ("bytes", "bytes differ"), ("missing", "absent"),
    ("retracked", "tracked"), ("untracked_manifest", "manifest is not tracked"),
    ("unrelated_head", "not an ancestor"),
])
def test_recovery_provenance_mutations_fail_closed(recovered, mutation, expected):
    repo, policy, path, _ = recovered
    if mutation == "manifest":
        with (repo / recovery.MANIFEST_PATH).open("ab") as stream:
            stream.write(b" ")
    elif mutation == "bytes":
        (repo / path).write_bytes(b"changed synthetic bytes\n")
    elif mutation == "missing":
        (repo / path).unlink()
    elif mutation == "retracked":
        fixtures.git(repo, "add", path)
    elif mutation == "untracked_manifest":
        fixtures.git(repo, "update-index", "--force-remove", recovery.MANIFEST_PATH)
    else:
        unrelated = fixtures.git(repo, "-c", "user.name=XRML Validation", "-c",
                                 "user.email=xrml-validation@example.invalid", "commit-tree",
                                 recovery.ROOT_TREE, "-m", "unrelated synthetic root")
        fixtures.git(repo, "update-ref", "refs/heads/main", unrelated)
    with pytest.raises(pcp.PolicyError, match=expected):
        stc.inspect_source_tree(repo, policy)


def test_copying_only_the_manifest_does_not_authorize_another_root(recovered, tmp_path):
    repo, _, _, _ = recovered
    public = tmp_path / "public"
    fixtures.make_tree(public, public=True, with_git=True)
    marker = public / recovery.MANIFEST_PATH
    marker.parent.mkdir(parents=True)
    marker.write_bytes((repo / recovery.MANIFEST_PATH).read_bytes())
    with pytest.raises(recovery.RecoveryProvenanceError, match="root is absent"):
        recovery.verify_recovered_baseline(public)


@pytest.mark.parametrize("mutation", ["hash", "extra_path", "public_role", "wrong_type"])
def test_policy_cannot_expand_the_preservation_exception(recovered, mutation):
    _, _, path, raw = recovered
    # Deep copy: mutating a candidate must not mutate the independent pinned map.
    raw = json.loads(json.dumps(raw))
    if mutation == "hash":
        raw["preserved_untracked_documents"][path]["sha256"] = "0" * 64
    elif mutation == "extra_path":
        raw["preserved_untracked_documents"]["README.md"] = raw["preserved_untracked_documents"][path]
    elif mutation == "public_role":
        raw["documents"][path] = "PUBLIC_REQUIRED"
        raw["dispositions"][path] = "public_required_final"
    else:
        raw["preserved_untracked_documents"] = []
    with pytest.raises(pcp.PolicyError, match="unapproved preserved"):
        pcp.load(data=json.dumps(raw).encode())
