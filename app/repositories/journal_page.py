"""Bound memory while detaching large JSON columns from a single SQLite snapshot."""
from contextlib import ExitStack, closing
from dataclasses import dataclass
import hashlib
import sqlite3
import sys
from tempfile import TemporaryFile
from typing import Protocol

from app.db.bootstrap import connect_metadata_index

# A page may contain 100 jobs with images in both inputs and checkpoints.
# Keep ordinary pages in RAM. Release temporary storage at the end of the read.
_MEMORY_LIMIT = 64 * 1024 * 1024
_COLUMNS = frozenset({"inputs_json", "output_json", "payload_json"})


class _BinaryStore(Protocol):
    # Windows TemporaryFile returns a wrapper, POSIX returns a file handle.
    def seek(self, offset: int, whence: int = 0, /) -> int: ...
    def read(self, count: int, /) -> bytes: ...
    def write(self, data: bytes, /) -> int: ...


@dataclass(frozen=True)
class _Segment:
    file: _BinaryStore
    position: int
    size: int
    digest: bytes


def text(value: str | _Segment) -> str:
    if not isinstance(value, _Segment):
        return value
    value.file.seek(value.position)
    data = value.file.read(value.size)
    if len(data) != value.size or hashlib.sha256(data).digest() != value.digest:
        raise ValueError("synthesis_integrity_invalid")
    return data.decode("utf-8")


class Page(ExitStack):
    """Keep the transient file alive only until validation completes."""

    def __init__(self) -> None:
        super().__init__()
        self._remaining = _MEMORY_LIMIT
        self._file: _BinaryStore | None = None

    def reader(self) -> closing[sqlite3.Connection]:
        c = connect_metadata_index(read_only=True)
        c.row_factory = self._row
        return closing(c)

    def _row(self, cursor: sqlite3.Cursor, values: tuple[object, ...]) -> sqlite3.Row:
        fields = list(values)
        for i, value in enumerate(values):
            if not isinstance(value, str) or cursor.description[i][0] not in _COLUMNS:
                continue
            size = sys.getsizeof(value)
            if size <= self._remaining:
                self._remaining -= size
                continue
            if self._file is None:
                self._file = self.enter_context(TemporaryFile(mode="w+b"))
            data = value.encode("utf-8")
            position = self._file.seek(0, 2)
            self._file.write(data)
            fields[i] = _Segment(self._file, position, len(data), hashlib.sha256(data).digest())
        return sqlite3.Row(cursor, tuple(fields))
