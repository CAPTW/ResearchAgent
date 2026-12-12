"""Exact JSON and isolation checks for repeated Vision page data."""
import json
import math

import pytest

from app.domain import page_json
from app.domain.journal_review_input import job_read

PAGE = ('aB1+/="\n\\\x00' * 7500)


def reference(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


@pytest.mark.parametrize("item", [
    {"z": [PAGE, PAGE, PAGE + "!"], "a": "×한글", "e\u0301": -0.0, "é": False},
    [1, {"b": PAGE, "a": [True, None, {}, [], 1.5, 0, "\U0001f680"]}],
    {"nested": {"image": PAGE}, "not_ascii": "빛" * 65536, "tuple": (1, 2)},
    {1: PAGE, 2: "invalid for canonical identity but valid for json.dumps"},
    [{"item": PAGE + str(k)} for k in range(12)],
])
def test_page_strings_are_byte_exact(item):
    expected = reference(item).encode()
    with job_read():
        assert page_json.compact_json(item).encode() == expected
        assert page_json.compact_json(item).encode() == expected
    assert page_json.compact_json(item).encode() == expected


def test_mutation_and_exceptions_do_not_escape_or_poison_the_scope(monkeypatch):
    count = 0
    original = page_json._plain

    def count_page(value):
        nonlocal count
        if value == PAGE:
            count += 1
        return original(value)

    monkeypatch.setattr(page_json, "_plain", count_page)
    obj = {"image": PAGE, "details": [1]}
    with pytest.raises(ValueError, match="Out of range"):
        with job_read():
            assert page_json.compact_json(obj) == reference(obj)
            obj["details"][0] = True
            assert page_json.compact_json(obj) == reference(obj)
            assert count == 1
            obj["details"].append(math.nan)
            page_json.compact_json(obj)
    assert page_json._quotes.get() is None
    with job_read():
        assert page_json.compact_json([PAGE]) == reference([PAGE])
        assert count == 2
        with pytest.raises(TypeError):
            page_json.compact_json([PAGE, object()])
        with pytest.raises(TypeError):
            page_json.compact_json({1: PAGE, "a": 0})
