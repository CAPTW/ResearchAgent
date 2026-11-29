"""Type repairs retain validation of untrusted settings and stored ownership."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.auth.config import AuthSettings
from app.services.ownership_migration import _run_summary


@pytest.mark.parametrize("key,value,field", [
    ("AUTH_MODE", "unknown", "auth_mode"),
    ("AUTH_MODE", "false", "auth_mode"),
    ("COOKIE_SAMESITE", "unknown", "cookie_samesite"),
    ("COOKIE_SAMESITE", "false", "cookie_samesite"),
])
def test_untrusted_auth_enums_still_require_model_validation(monkeypatch, key, value, field):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("COOKIE_SAMESITE", "lax")
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError) as caught:
        AuthSettings.from_environment()
    assert any(error["loc"] == (field,) for error in caught.value.errors())


def test_stored_ownership_source_is_not_trusted_as_an_enum():
    run = {"run_id": "synthetic-owner-run", "ownership_source": "unrecognized"}
    with pytest.raises(ValidationError) as caught:
        _run_summary(run, {run["run_id"]: run})
    assert any(error["loc"] == ("ownership_source",) for error in caught.value.errors())


@pytest.mark.parametrize("field", ["planned_count", "downloaded_count", "extracted_count"])
@pytest.mark.parametrize("value", [[1], {"count": 1}])
def test_acquisition_summary_rejects_structured_counts(field, value):
    from app.services.recommendations import _acquisition_count

    with pytest.raises(TypeError, match="must be numeric"):
        _acquisition_count({field: value}, field)


@pytest.mark.parametrize("field", ["items", "rejected"])
@pytest.mark.parametrize("value", [{"paper_id": "x"}, [None], ["x"]])
def test_acquisition_summary_rejects_malformed_item_collections(field, value):
    from app.services.recommendations import _acquisition_items

    with pytest.raises(TypeError, match="must be a list of objects"):
        _acquisition_items({field: value}, field)
