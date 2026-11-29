"""Finite provenance for the owner-approved independent development restart.

This is not reconstructed history. Only the pinned root and preserved bytes may
use frozen historical contracts when their original Git objects are absent.
Public source trees have neither this private manifest nor the private root.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

ROOT_COMMIT = "e2620c6136692c4de72d0d2f022950788657a15d"
ROOT_TREE = "1c489dce13481c28f674ee749faf163c34bb272d"
MANIFEST_PATH = "docs/roadmap/recovered-local-baseline.json"
MANIFEST_SHA256 = "2cab2954b703befdd89cd7d46eb30c3ca92f697537ae6500aee648f826be6d0b"
PRESERVED_DOCUMENTS = {
    "data/papers/text/2601.07571v1.txt": {
        "sha256": "5c8b012313e41eaaafddc18326448024db716a3e320ff8266cb0f177a99ce8a1", "size": 41749,
    },
    "data/papers/text/2602.01674v1.txt": {
        "sha256": "e987fa12a026052a4e953f916f6f8b19c240d6d1546a18bd6c8ca1776ddfbcbf", "size": 74940,
    },
}


class RecoveryProvenanceError(ValueError):
    """An explicit recovery marker failed its independent provenance checks."""


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args],
                          check=True, capture_output=True).stdout.strip()


def verify_recovered_baseline(repo: Path) -> bool:
    """Return False for ordinary trees; reject damaged or transplanted markers.

    No environment opt-in, shallow flag or missing-object exception authorizes
    this path. An available but unrelated root also cannot authorize a checkout.
    """
    marker = repo / MANIFEST_PATH
    available = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), "cat-file", "--batch-check"],
        input=f"{ROOT_COMMIT}^{{commit}}\n".encode(), capture_output=True, check=True,
    ).stdout.splitlines()
    if available == [f"{ROOT_COMMIT}^{{commit}} missing".encode()]:
        if marker.exists() or marker.is_symlink():
            raise RecoveryProvenanceError("recovered baseline root is absent")
        return False
    if len(available) != 1 or available[0].split()[:2] != [ROOT_COMMIT.encode(), b"commit"]:
        raise RecoveryProvenanceError("invalid recovered root availability response")
    if (_git(repo, "rev-list", "--parents", "-n", "1", ROOT_COMMIT) != ROOT_COMMIT.encode()
            or _git(repo, "rev-parse", ROOT_COMMIT + "^{tree}") != ROOT_TREE.encode()):
        raise RecoveryProvenanceError("recovered root identity differs")
    ancestor = subprocess.run(["git", "--no-optional-locks", "-C", str(repo),
                              "merge-base", "--is-ancestor", ROOT_COMMIT, "HEAD"], capture_output=True)
    if ancestor.returncode != 0:
        raise RecoveryProvenanceError("recovered root is not an ancestor of HEAD")
    if marker.is_symlink() or not marker.is_file():
        raise RecoveryProvenanceError("recovered preservation manifest is absent")
    raw = marker.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise RecoveryProvenanceError("recovered preservation manifest checksum differs")
    manifest = json.loads(raw)
    if manifest["root_commit"] != ROOT_COMMIT or manifest["root_tree"] != ROOT_TREE:
        raise RecoveryProvenanceError("preservation manifest names another root")
    tracked = set(_git(repo, "ls-files", "--cached", "-z").decode("utf-8").split("\0"))
    if MANIFEST_PATH not in tracked:
        raise RecoveryProvenanceError("preservation manifest is not tracked")
    for path, expected in manifest["preserved_untracked"].items():
        pure = Path(path)
        if pure.is_absolute() or ".." in pure.parts or "\\" in path:
            raise RecoveryProvenanceError("unsafe preserved path")
        candidate = repo / pure
        if (path in tracked or candidate.is_symlink() or not candidate.is_file()
                or not candidate.resolve().is_relative_to(repo.resolve())):
            raise RecoveryProvenanceError(f"preserved file is absent, redirected or tracked: {path}")
        data = candidate.read_bytes()
        if len(data) != expected["size"] or hashlib.sha256(data).hexdigest() != expected["sha256"]:
            raise RecoveryProvenanceError(f"preserved file bytes differ: {path}")
    return True
