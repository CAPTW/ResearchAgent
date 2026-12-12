"""Synthetic regressions only: no downloaded paper contents belong in fixtures."""
import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from app.db import bootstrap
from app.services import pdf_acquisition, paper_review
from tests import test_review_pdf_extraction as fixtures

linked = fixtures.linked
seeded = fixtures.seeded
pdf_only = fixtures.pdf_only


def tree(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("bad", ["\x00", "\x01", "\x1c", "\x7f", "\x80", "\x9f", "\ud800"])
def test_long_corrupt_extraction_never_publishes_artifacts(tmp_path, monkeypatch, bad):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF synthetic identity")
    before = source.read_bytes()
    monkeypatch.setattr(pdf_acquisition, "_extract_pdf_pages", lambda *_args, **_kwargs: [
        {"page_number": 1, "text": "Valid long page. " * 100},
        {"page_number": 2, "text": "Corrupt glyph " + bad + " body. " * 100},
    ])
    result = pdf_acquisition.extract_pdf_to_text_artifacts(pdf_path=source, paper_id="fixture", output_dir=tmp_path / "out")
    assert result["status"] == "failed"
    assert result["reason"] == result["quality"]["reason"] == "invalid_extracted_text"
    assert result["quality"]["status"] == "failed"
    assert result["text_path"] is result["pages_path"] is None
    assert not (tmp_path / "out").exists()
    assert source.read_bytes() == before


def test_normal_multilingual_math_and_layout_text_is_retained(tmp_path, monkeypatch):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF synthetic identity")
    text = ("한글 日本語 العربية e\u0301 👩\u200d🔬 x² ∑ ∫ ≤ ∞ \ue001 \u200c\u200e\u202a \t\n\v\f\r\u0085 " * 10)
    monkeypatch.setattr(pdf_acquisition, "_extract_pdf_pages", lambda *_args, **_kwargs: [{"page": 1, "text": text}])
    result = pdf_acquisition.extract_pdf_to_text_artifacts(pdf_path=source, paper_id="fixture", output_dir=tmp_path / "out")
    assert result["status"] == "extracted" and result["quality"]["status"] == "ok"
    assert (tmp_path / "out/fixture.txt").read_text(encoding="utf8") == pdf_acquisition._normalize_text(text)


@pytest.mark.parametrize("engine", ["fitz", "pdftotext"])
def test_engines_reject_controls_before_normalization_and_truncation(tmp_path, monkeypatch, engine):
    from app.services.extracted_text_quality import ExtractedTextQualityError
    raw = "Valid text " * 100 + "\x00"
    if engine == "fitz":
        class Document:
            page_count = 1
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return None
            def load_page(self, _):
                return SimpleNamespace(get_text=lambda _: raw)
        monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda _: Document()))
        extract = pdf_acquisition._extract_pdf_pages_with_fitz
    else:
        monkeypatch.setattr(pdf_acquisition.shutil, "which", lambda _: "pdftotext")
        monkeypatch.setattr(pdf_acquisition.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=raw))
        extract = pdf_acquisition._extract_pdf_pages_with_pdftotext
    with pytest.raises(ExtractedTextQualityError, match="invalid_extracted_text"):
        extract(tmp_path / "fixture.pdf", max_text_chars=120)


def test_corrupt_text_is_terminal_without_engine_fallback(tmp_path, monkeypatch):
    from app.services.extracted_text_quality import ExtractedTextQualityError
    def damaged(*_args, **_kwargs):
        raise ExtractedTextQualityError()
    monkeypatch.setattr(pdf_acquisition, "_extract_pdf_pages_with_fitz", damaged)
    monkeypatch.setattr(pdf_acquisition, "_extract_pdf_pages_with_pdftotext", lambda *_args, **_kwargs: pytest.fail("no retry after corrupted text"))
    with pytest.raises(ExtractedTextQualityError):
        pdf_acquisition._extract_pdf_pages(tmp_path / "fixture.pdf")


def test_legacy_pdf_reader_rejects_corruption_and_closes_document(tmp_path, monkeypatch):
    from app.services.extracted_text_quality import ExtractedTextQualityError
    closed = []
    class Document:
        page_count = 1
        def load_page(self, _):
            return SimpleNamespace(get_text=lambda _: "bad \x00 text " * 100)
        def close(self):
            closed.append(True)
    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda **_: Document()))
    source = tmp_path / "fixture.pdf"
    source.write_bytes(b"%PDF synthetic identity")
    with pytest.raises(ExtractedTextQualityError):
        paper_review._extract_existing_pdf(source, 120)
    assert closed == [True]


def test_quality_summary_rejects_long_control_text():
    text = "long corrupt text \x03 " * 100
    result = pdf_acquisition._quality_summary(joined_text=text, pages=[{"text": text}], extraction_method="fixture")
    assert result["status"] == "failed" and result["reason"] == "invalid_extracted_text"


def test_api_corrupt_extraction_returns_terminal_422_without_record(pdf_only, monkeypatch):
    from tests.test_review_preparation_api import client
    from app.services import ai_provider
    _, repository, _ = fixtures.modules()
    pdf_only["pages"][2] = "broken \x03 glyph " * 100
    monkeypatch.setattr(ai_provider, "run_ai_review_provider", lambda *_args, **_kwargs: pytest.fail("no Provider"))
    monkeypatch.setattr(pdf_acquisition, "_extract_pdf_pages_with_pdftotext", lambda *_args, **_kwargs: pytest.fail("no retry"))
    # Keep the scheduler's independent index updates outside this request's DB check.
    monkeypatch.setenv("TOPIC_SCHEDULER_ENABLED", "0")
    before_db = bootstrap.metadata_index_path().read_bytes()
    before_files = tree(bootstrap.STORAGE_ROOT)
    root = f'/api/topics/{pdf_only["topic"]}/paper-bank/{pdf_only["version"]}/review-preparations/pdf-extractions'
    with client() as http:
        assert http.app.state.runtime_bootstrap_ok
        worker = http.app.state.topic_schedule_worker
        assert not worker.enabled and worker._thread is None
        response = http.post(root, json=fixtures.body(pdf_only).model_dump())
    assert response.status_code == 422 and response.json()["detail"] == "review_pdf_text_quality_failed"
    assert repository.listing(pdf_only["topic"], pdf_only["version"], [(pdf_only["run"], pdf_only["paper"])]) == []
    assert bootstrap.metadata_index_path().read_bytes() == before_db
    assert tree(bootstrap.STORAGE_ROOT) == before_files


def test_historical_corrupt_record_cannot_be_reused_and_stays_immutable(pdf_only, monkeypatch):
    from app.services import extracted_text_quality, review_preparation
    from app.domain.review_preparation import Preview, Prepare
    _, repository, service = fixtures.modules()
    pdf_only["pages"][2] = "Legacy corrupt \x03 body " * 100
    # Recreate the previous length-only acceptance solely to seed legacy data.
    with monkeypatch.context() as old_gate:
        old_gate.setattr(extracted_text_quality, "has_invalid_text_characters", lambda _: False)
        old_gate.setattr(pdf_acquisition, "has_invalid_text_characters", lambda _: False)
        record = fixtures.extract(pdf_only)["extraction"]
    before_db = bootstrap.metadata_index_path().read_bytes()
    before_files = tree(bootstrap.STORAGE_ROOT)
    selection = dict(run_id=pdf_only["run"], paper_id=pdf_only["paper"], expected_source_digest=record["source"]["source_digest"], start=0)
    calls = [lambda: service.read_text(record), lambda: fixtures.extract(pdf_only),
             lambda: review_preparation.preview(pdf_only["topic"], pdf_only["version"], Preview(**selection, length=50), pdf_only["actor"]),
             lambda: review_preparation.prepare(pdf_only["topic"], pdf_only["version"], Prepare(**selection, end=50, request_id="blocked"), pdf_only["actor"])]
    for call in calls:
        with pytest.raises(ValueError, match="review_pdf_text_quality_failed"):
            call()
    sources = review_preparation.sources(pdf_only["topic"], pdf_only["version"], pdf_only["actor"])
    assert sources["sources"] == []
    assert any(row["reason"] == "review_pdf_text_quality_failed" and row.get("extraction_id") == record["extraction_id"] for row in sources["unavailable_sources"])
    assert repository.listing(pdf_only["topic"], pdf_only["version"], [(pdf_only["run"], pdf_only["paper"])]) == [record]
    assert bootstrap.metadata_index_path().read_bytes() == before_db
    assert tree(bootstrap.STORAGE_ROOT) == before_files


@pytest.mark.parametrize("kind", ["text", "pages"])
def test_legacy_link_cannot_hide_controls_in_normalization(linked, kind):
    from app.services import review_preparation
    from app.repositories import paper_reviews
    from app.services.extracted_text_quality import ExtractedTextQualityError
    raw_text = "Legacy source \x00 \x1c text " * 20
    path = linked["path"] if kind == "text" else linked["path"].with_suffix(".pages.json")
    path.write_text(raw_text if kind == "text" else json.dumps({"pages": [{"text": raw_text}]}), encoding="utf8")
    review = paper_reviews.get_review(linked["topic"], linked["run"], linked["paper"], read_only=True)
    paper_reviews.upsert_review({**review, "full_text_artifact_path": str(path), "extraction_provenance": None})
    before_db = bootstrap.metadata_index_path().read_bytes()
    before_files = tree(bootstrap.STORAGE_ROOT)
    with pytest.raises(ValueError, match="review_pdf_text_quality_failed"):
        review_preparation._observe(linked["topic"], linked["run"], linked["paper"])
    reader = paper_review._read_text_file if kind == "text" else paper_review._read_pages_file
    with pytest.raises(ExtractedTextQualityError):
        reader(path, 120)
    assert bootstrap.metadata_index_path().read_bytes() == before_db
    assert tree(bootstrap.STORAGE_ROOT) == before_files
