"""Prepare bounded local PDF page images; no downloads, OCR or provider calls."""
import base64
import hashlib
import importlib
from pathlib import Path
from types import TracebackType
from typing import Protocol, cast

from pydantic import JsonValue

from app.auth.resource_access import ResourceActor
from app.domain import review_preparation as prep, review_vision as domain
from app.domain.review_context import capture
from app.domain.review_pdf_extraction import MAX_DOCUMENT_PAGES, MAX_PDF_BYTES
from app.repositories import review_preparations
from app.repositories.files import iso_now_utc
from app.services import review_input_history, review_pdf_extraction
from app.services.extracted_text_quality import ExtractedTextQualityError, validate_extracted_text


class Rect(Protocol):
    width: float
    height: float
    is_empty: bool
    is_infinite: bool


class Pixmap(Protocol):
    width: int
    height: int
    def tobytes(self, format: str) -> bytes: ...


class PdfPage(Protocol):
    rect: Rect
    def get_pixmap(self, *, matrix: object, colorspace: object, alpha: bool, annots: bool) -> Pixmap: ...
    def get_text(self, option: str) -> str: ...


class Document(Protocol):
    needs_pass: bool
    page_count: int
    def load_page(self, index: int) -> PdfPage: ...
    def __enter__(self) -> "Document": ...
    def __exit__(self, typ: type[BaseException] | None, value: BaseException | None, traceback: TracebackType | None) -> None: ...


class PdfEngine(Protocol):
    VersionBind: str
    csRGB: object
    def open(self, *, stream: bytes, filetype: str) -> Document: ...
    def Matrix(self, x: float, y: float) -> object: ...


def render(path: Path, body: domain.Prepare) -> domain.Vision:
    body = domain.Prepare.model_validate(body.model_dump(), strict=True)
    try:
        # The optional locked PyMuPDF distribution has no stubs. Keep its
        # consumed surface explicit at this one dynamic-library boundary.
        fitz = cast(PdfEngine, importlib.import_module("fitz"))
    except ImportError:
        raise ValueError("review_pdf_engine_unavailable") from None
    before = review_pdf_extraction._guard(path, MAX_PDF_BYTES)
    with path.open("rb") as stream:
        raw = stream.read(MAX_PDF_BYTES + 1)
    if len(raw) != before[0] or hashlib.sha256(raw).hexdigest() != body.expected_pdf_sha256:
        raise ValueError("review_pdf_source_changed")
    pages: list[domain.Page] = []
    try:
        with fitz.open(stream=raw, filetype="pdf") as document:
            if document.needs_pass:
                raise ValueError("review_pdf_encrypted")
            total = document.page_count
            if not 1 <= total <= MAX_DOCUMENT_PAGES or body.last_page > total:
                raise ValueError("review_vision_page_range_invalid")
            for number in range(body.first_page, body.last_page + 1):
                page = document.load_page(number - 1)
                rect = page.rect
                if rect.is_empty or rect.is_infinite or rect.width <= 0 or rect.height <= 0:
                    raise ValueError("review_pdf_source_invalid")
                scale = min(2.0, (domain.MAX_SIDE - 1) / max(rect.width, rect.height))
                pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False, annots=False)
                image = pixmap.tobytes("png")
                if len(image) > domain.MAX_IMAGE_BYTES:
                    raise ValueError("review_vision_size_limit")
                text = ""
                status: domain.TextStatus
                try:
                    extracted = page.get_text("text")
                    if not isinstance(extracted, str):
                        raise ValueError()
                    validate_extracted_text(extracted)  # Before normalization can erase corruption.
                    text = " ".join(extracted.split())
                    status = "AVAILABLE" if text else "EMPTY"
                    if len(text) + sum(len(p.text) for p in pages) > domain.MAX_TEXT_CHARS:
                        text, status = "", "TEXT_LIMIT_EXCEEDED"
                except ExtractedTextQualityError:
                    text, status = "", "INVALID_CHARACTERS"
                except (ValueError, RuntimeError, UnicodeError):
                    text, status = "", "EXTRACTION_FAILED"
                pages.append(domain.Page(page_number=number, mime_type="image/png", width=pixmap.width,
                    height=pixmap.height, image_bytes=len(image), image_sha256=hashlib.sha256(image).hexdigest(),
                    image_base64=base64.b64encode(image).decode("ascii"), text=text,
                    text_sha256=prep.sha(text), text_status=status))
            vision = domain.Vision(policy=domain.POLICY, document_page_count=total,
                renderer=f"PyMuPDF {fitz.VersionBind}; RGB; annotations excluded; max side {domain.MAX_SIDE}",
                pages=pages, source_visual_sha256="0" * 64)
    except (ValueError, RuntimeError) as exc:
        if str(exc).startswith(("review_pdf_", "review_vision_")):
            raise
        raise ValueError("review_pdf_extraction_failed") from None
    if review_pdf_extraction._guard(path, MAX_PDF_BYTES) != before:
        raise ValueError("review_pdf_source_changed")
    vision.source_visual_sha256 = domain.visual_digest(body.expected_pdf_sha256, vision)
    return vision


def prepare(topic: str, version: str, body: domain.Prepare, actor: ResourceActor) -> dict[str, JsonValue]:
    body = domain.Prepare.model_validate(body.model_dump(), strict=True)
    profile, paper = review_input_history.visible_paper(topic, version, actor)
    occurrences = list(paper["_reviewOccurrenceKeys"])
    if (body.run_id, body.paper_id) not in occurrences:
        raise KeyError("review_preparation_not_found")
    actor_id = actor.subject or actor.actor_type
    # Replays return frozen bytes even if the original PDF is no longer online.
    old = review_preparations.vision_replay(topic, version, actor_id, body, occurrences)
    if old is not None:
        return old
    if body.attachment_id:
        from app.repositories import review_pdf_attachments
        from app.services import review_pdf_attachment
        attachment = review_pdf_attachments.detail(topic, version, body.attachment_id, occurrences)
        if (attachment["run_id"], attachment["paper_id"]) != (body.run_id, body.paper_id):
            raise KeyError("review_preparation_not_found")
        path, pdf = review_pdf_attachment.observe(attachment)
    else:
        path, pdf = review_pdf_extraction._pdf(body.run_id, body.paper_id)
    if pdf["sha256"] != body.expected_pdf_sha256:
        raise ValueError("review_pdf_source_changed")
    vision = render(path, body)
    text = " ".join(page.text for page in vision.pages if page.text)
    source = dict(run_id=body.run_id, paper_id=body.paper_id, source_kind="pdf_pages", source_chars=len(text),
        artifact_sha256=pdf["sha256"], artifact_bytes=pdf["bytes"], artifact_ref=pdf["artifact_ref"],
        extraction_truncation="UNKNOWN", source_digest=prep.sha(prep.encoded(dict(policy=domain.POLICY,
            pdf=pdf["sha256"], visual=vision.source_visual_sha256))))
    value = domain.validate(dict(schema_version=domain.SCHEMA, preparation_id=prep.identity(topic, version, actor_id, body.request_id),
        topic_id=topic, paper_version_id=version, actor_id=actor_id, created_at=iso_now_utc(), state="PREPARED_NOT_EXECUTED",
        source=source, selection=dict(start=0, end=len(text), chars=len(text), text=text, sha256=prep.sha(text)),
        execution=dict(started=False, full_document_review="NOT_ESTABLISHED"), context=capture(profile, paper),
        specification=body.model_dump(), vision=vision.model_dump()), body)
    return review_preparations.save_vision(topic, version, actor_id, body, occurrences, value)
