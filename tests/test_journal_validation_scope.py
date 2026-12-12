"""The Journal may share successful rebuilds, never authorization or candidate checks."""
from collections import Counter
from copy import deepcopy

import pytest

from app.domain import journal_review_input, prepared_review, review_vision
from app.domain.review_validation import receipt_read, same_json, validate_in_receipt
from app.repositories import journal_candidates
from tests import test_journal_citation_image as images

seeded, linked, vision_case, saved = images.seeded, images.linked, images.vision_case, images.saved


@pytest.mark.parametrize("left,right", [
    (True, 1), (1, 1.0), (-0.0, 0.0), ("é", "e\u0301"), (["a", "b"], ["b", "a"]),
    ({"value": 1}, {"other": 1}), ([1], (1,)), (None, False), (float("inf"), float("inf")),
])
def test_changed_json_misses_even_when_python_equality_or_normalization_would_match(left, right):
    assert not same_json({"a": [left]}, {"a": [right]})
    assert not same_json({"a": [right]}, {"a": [left]})


def test_exact_snapshot_is_local_to_one_validator_and_one_receipt():
    calls = []

    def verify(value):
        calls.append(value["text"])
        if value["text"] == "bad":
            raise ValueError("rejected")
        return {"items": [value["text"]]}

    def other(value):
        return {"other": value["text"]}

    value = {"value": None, "text": "é"}
    with pytest.raises(ValueError, match="rejected"):
        with receipt_read():
            first = validate_in_receipt(verify, value)
            first["items"].clear()
            assert validate_in_receipt(verify, dict(reversed(list(value.items())))) == {"items": ["é"]}
            assert validate_in_receipt(other, value) == {"other": "é"}
            assert calls == ["é"]
            with receipt_read():
                validate_in_receipt(verify, value)
            validate_in_receipt(verify, value)
            assert calls == ["é", "é"]
            value["text"] = "e\u0301"
            validate_in_receipt(verify, value)
            value["text"] = "bad"
            with pytest.raises(ValueError, match="rejected"):
                validate_in_receipt(verify, value)
            validate_in_receipt(verify, value)
    value["text"] = "e\u0301"
    validate_in_receipt(verify, value)
    assert calls == ["é", "é", "e\u0301", "bad", "bad", "e\u0301"]


def test_job_list_rebuilds_each_receipt_once_and_still_checks_every_row(saved, monkeypatch):
    job, derived, imported, _ = saved
    counts = Counter()

    def observe(module, method):
        original = getattr(module, method)

        def counted(*args, **kwargs):
            counts[method] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(module, method, counted)

    observe(journal_review_input, "validate_frozen")
    observe(prepared_review, "_validate_contract")
    observe(review_vision, "_validate_packet")
    observe(journal_candidates, "_read")
    for i in (1, 2):
        page = journal_candidates.listing(job["topic_id"], job["job_id"])
        assert [v["candidate_id"] for v in page["items"]] == [imported["candidate_id"], derived["candidate_id"]]
        assert counts == {"validate_frozen": i, "_validate_contract": i, "_validate_packet": i, "_read": 2 * i}


def test_altered_packet_contract_and_diagnostics_are_rejected_after_success(saved):
    job, _, _, _ = saved
    frozen = deepcopy(job["inputs"]["papers"][0]["review_input"])
    receipt = frozen["receipt"]
    packet = deepcopy(receipt["packet"])
    contract = deepcopy(receipt["validation"]["prepared_execution"]["contract"])
    with receipt_read():
        scope = review_vision.validate_packet(packet=packet)
        scope.clear()
        assert review_vision.validate_packet(packet) == packet["input_scope"]
        rebuilt = prepared_review.validate_contract(contract=contract)
        rebuilt["provider_request"].clear()
        assert prepared_review.validate_contract(contract) == contract
        contract["provider_request"]["prompt"] += " "
        with pytest.raises(ValueError, match="prepared_review_contract_invalid"):
            prepared_review.validate_contract(contract)
        packet["vision_preparation"]["vision"]["pages"][0]["image_base64"] = "AAAA"
        with pytest.raises(ValueError, match="review_input_scope_invalid"):
            review_vision.validate_packet(packet)
    with journal_review_input.job_read():
        assert journal_review_input.checked_input(frozen) == frozen
        receipt["validation"]["execution"]["diagnostics"].clear()
        with pytest.raises(ValueError, match="synthesis_review_input_invalid"):
            journal_review_input.checked_input(frozen)
