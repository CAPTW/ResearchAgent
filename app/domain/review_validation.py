"""Reuse pure packet and contract checks only while decoding one Journal receipt."""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import math
from typing import TypeVar, cast


def same_json(left: object, right: object) -> bool:
    """Compare JSON snapshots without re-encoding the large page images.

    Normal Python equality merges True, 1 and 1.0, and loses the sign of zero.
    Reject unfamiliar types and let the original validator make the decision.
    """
    if type(left) is not type(right):
        return False
    if type(left) is dict and type(right) is dict:
        return (len(left) == len(right) and all(type(k) is str for k in right)
                and all(type(k) is str and k in right and same_json(v, right[k]) for k, v in left.items()))
    if type(left) is list and type(right) is list:
        return len(left) == len(right) and all(same_json(a, b) for a, b in zip(left, right, strict=True))
    if type(left) is float and type(right) is float:
        return math.isfinite(left) and left.hex() == right.hex()
    return (left is None or type(left) in (str, int, bool)) and left == right


_checks: ContextVar[dict[object, tuple[object, object]] | None] = ContextVar("receipt_checks", default=None)
_Input = TypeVar("_Input")
_Result = TypeVar("_Result")


@contextmanager
def receipt_read() -> Iterator[None]:
    """One slot per validator, discarded even when a later binding check fails."""
    slots: dict[object, tuple[object, object]] = {}
    token = _checks.set(slots)
    try:
        yield
    finally:
        slots.clear()
        _checks.reset(token)


def validate_in_receipt(validate: Callable[[_Input], _Result], value: _Input) -> _Result:
    """Remember successful rebuilds only. Never share mutable outputs with callers."""
    slots = _checks.get()
    if slots is None:
        return validate(value)
    previous = slots.get(validate)
    if previous is not None and same_json(previous[0], value):
        # The key is the actual validator, so its slot contains its own result.
        return deepcopy(cast(_Result, previous[1]))
    result = validate(value)
    slots[validate] = (deepcopy(value), deepcopy(result))
    return result
