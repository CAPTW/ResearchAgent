"""Reuse JSON quoting of large immutable page strings during one job read."""
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import json

_quotes: ContextVar[dict[str, str] | None] = ContextVar("page_json_quotes", default=None)


@contextmanager
def page_strings() -> Iterator[None]:
    quotes: dict[str, str] = {}
    token = _quotes.set(quotes)
    try:
        yield
    finally:
        quotes.clear()
        _quotes.reset(token)


def _plain(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _parts(value: object, quotes: dict[str, str], depth: int) -> list[str] | None:
    # The standard encoder still quotes every string, including each unique
    # page. Only plain JSON containers on paths to a large string are split.
    if type(value) is str and len(value) >= 65536 and value.isascii():
        text = quotes.get(value)
        if text is None:
            text = _plain(value)
            if len(quotes) < 8 and len(text) <= 3 * 1024 * 1024:
                quotes[value] = text
        return [text]
    if depth >= 24:
        return None
    if type(value) is dict and all(type(k) is str for k in value):
        children = {k: _parts(v, quotes, depth + 1) for k, v in value.items()}
        if not any(children.values()):
            return None
        result = ["{"]
        for key in sorted(value):
            result.extend((_plain(key), ":"))
            result.extend(children[key] or [_plain(value[key])])
            result.append(",")
        result[-1] = "}"
        return result
    if type(value) is list:
        items = [_parts(v, quotes, depth + 1) for v in value]
        if not any(items):
            return None
        result = ["["]
        for child, item in zip(items, value, strict=True):
            result.extend(child or [_plain(item)])
            result.append(",")
        result[-1] = "]"
        return result
    return None


def compact_json(value: object) -> str:
    quotes = _quotes.get()
    if quotes is not None:
        parts = _parts(value, quotes, 0)
        if parts:
            return "".join(parts)
    return _plain(value)
