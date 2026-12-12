"""New file-backed batches; GET never creates directories or databases."""
from pathlib import Path
import re
from typing import Callable, TypeVar

from app.db import bootstrap
from app.domain import browser_import as domain
from app.domain.path_safety import is_reparse_point
from app.repositories import shared_state

T = TypeVar("T")


def root() -> Path:
    return bootstrap.STORAGE_ROOT.parent / "browser_imports"


def checked(path: Path) -> Path:
    if any(is_reparse_point(p) for p in (*reversed(path.parents), path)):
        raise ValueError("browser_import_unsafe_path")
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("browser_import_unsafe_path")
    return path


def path(batch_id: str, filename: str = "batch.json") -> Path:
    if not re.fullmatch(r"bi_[a-f0-9]{64}", batch_id):
        raise KeyError("browser_import_not_found")
    if filename != "batch.json" and not re.fullmatch(r"[a-f0-9]{64}\.pdf", filename):
        raise ValueError("browser_import_unsafe_path")
    return checked(root() / batch_id / filename)


def read(batch_id: str) -> domain.Batch:
    p = path(batch_id)
    if not p.is_file():
        raise KeyError("browser_import_not_found")
    value = domain.Batch.model_validate_json(p.read_bytes())
    if value.batch_id != batch_id:
        raise ValueError("browser_import_store_invalid")
    return value


def mutate(batch_id: str, operation: Callable[[domain.Batch], T], initial: domain.Batch | None = None) -> T:
    target = path(batch_id)
    checked(shared_state.lock_path_for(target))

    def apply(value: object) -> tuple[object, T]:
        if not value and initial is None:
            raise KeyError("browser_import_not_found")
        current = domain.Batch.model_validate(value or initial)
        current = current.model_copy(deep=True)
        if current.batch_id != batch_id:
            raise ValueError("browser_import_store_invalid")
        result = operation(current)
        payload = current.model_dump()
        domain.Batch.model_validate(payload)
        return payload, result

    return shared_state.mutate_json_state(target, state_name="browser_import", expected_type=dict, default=dict, mutate=apply)


def ids() -> list[str]:
    if not root().exists():
        return []
    if is_reparse_point(root()):
        raise ValueError("browser_import_unsafe_path")
    return sorted(p.parent.name for p in root().glob("bi_*/batch.json"))
