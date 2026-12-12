"""Frozen original page images with optional validated text; no OCR or live proof."""
import base64
from copy import deepcopy
from datetime import datetime
import hashlib
import struct
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from app.domain import review_preparation as preparation
from app.domain.review_validation import validate_in_receipt
from app.domain.review_pdf_extraction import Extract, MAX_DOCUMENT_PAGES, MAX_PDF_BYTES
from app.services.extracted_text_quality import validate_extracted_text

SCHEMA = "PAPER_REVIEW_PREPARATION_V4"
PACKET_VERSION = "ai-review-packet-v6"
BINDING = "REVIEW_PREPARATION_BINDING_V4"
SCOPE = "AI_REVIEW_INPUT_SCOPE_V3"
POLICY: Literal["PDF_PAGE_IMAGES_WITH_OPTIONAL_TEXT_V1"] = "PDF_PAGE_IMAGES_WITH_OPTIONAL_TEXT_V1"
MAX_PAGES = 4
MAX_SIDE = 2048
MAX_IMAGE_BYTES = 2_000_000
MAX_TOTAL_IMAGE_BYTES = 6_000_000
MAX_TEXT_CHARS = 48_000
HASH = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
TextStatus = Literal["AVAILABLE", "INVALID_CHARACTERS", "EMPTY", "EXTRACTION_FAILED", "TEXT_LIMIT_EXCEEDED"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Prepare(Extract):
    request_id: str = Field(min_length=1, max_length=100, pattern=r"\S")
    first_page: int = Field(ge=1, le=MAX_DOCUMENT_PAGES)
    last_page: int = Field(ge=1, le=MAX_DOCUMENT_PAGES)

    @model_validator(mode="after")
    def bounds(self) -> "Prepare":
        preparation.Prepare.valid_text(self.request_id)
        if not 1 <= self.last_page - self.first_page + 1 <= MAX_PAGES:
            raise ValueError("review_vision_page_range_invalid")
        return self


class Page(Strict):
    page_number: int = Field(ge=1, le=MAX_DOCUMENT_PAGES)
    mime_type: Literal["image/png"]
    width: int = Field(ge=1, le=MAX_SIDE)
    height: int = Field(ge=1, le=MAX_SIDE)
    image_bytes: int = Field(ge=1, le=MAX_IMAGE_BYTES)
    image_sha256: HASH
    image_base64: str = Field(max_length=4 * ((MAX_IMAGE_BYTES + 2) // 3))
    text: str = Field(max_length=MAX_TEXT_CHARS)
    text_sha256: HASH
    text_status: TextStatus

    @model_validator(mode="after")
    def integrity(self) -> "Page":
        raw = base64.b64decode(self.image_base64, validate=True)
        if (base64.b64encode(raw).decode("ascii") != self.image_base64
                or len(raw) != self.image_bytes or hashlib.sha256(raw).hexdigest() != self.image_sha256
                or len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR"
                or struct.unpack(">II", raw[16:24]) != (self.width, self.height)
                or self.text_sha256 != preparation.sha(self.text)
                or (self.text_status == "AVAILABLE") != bool(self.text)
                or self.text != " ".join(self.text.split())):
            raise ValueError("review_vision_integrity_invalid")
        validate_extracted_text(self.text)
        return self


class Vision(Strict):
    policy: Literal["PDF_PAGE_IMAGES_WITH_OPTIONAL_TEXT_V1"]
    document_page_count: int = Field(ge=1, le=MAX_DOCUMENT_PAGES)
    renderer: str = Field(min_length=1, max_length=200)
    pages: list[Page] = Field(min_length=1, max_length=MAX_PAGES)
    source_visual_sha256: HASH

    @model_validator(mode="after")
    def limits(self) -> "Vision":
        numbers = [page.page_number for page in self.pages]
        if (numbers != list(range(numbers[0], numbers[-1] + 1)) or numbers[-1] > self.document_page_count
                or sum(page.image_bytes for page in self.pages) > MAX_TOTAL_IMAGE_BYTES
                or sum(len(page.text) for page in self.pages) > MAX_TEXT_CHARS):
            raise ValueError("review_vision_size_limit")
        return self


class Source(Strict):
    run_id: str
    paper_id: str
    source_digest: HASH
    source_chars: int = Field(ge=0, le=MAX_TEXT_CHARS + MAX_PAGES)
    source_kind: Literal["pdf_pages"]
    artifact_sha256: HASH
    artifact_bytes: int = Field(ge=1, le=MAX_PDF_BYTES)
    artifact_ref: str = Field(pattern=r"^run:")
    extraction_truncation: Literal["UNKNOWN"]


class Selection(Strict):
    start: Literal[0]
    end: int = Field(ge=0)
    chars: int = Field(ge=0)
    text: str
    sha256: HASH


class Execution(Strict):
    started: Literal[False]
    full_document_review: Literal["NOT_ESTABLISHED"]


class Record(Strict):
    schema_version: Literal["PAPER_REVIEW_PREPARATION_V4"]
    preparation_id: str = Field(pattern=r"^rprep_[a-f0-9]{64}$")
    topic_id: str
    paper_version_id: str
    actor_id: str
    created_at: str
    state: Literal["PREPARED_NOT_EXECUTED"]
    source: Source
    selection: Selection
    execution: Execution
    context: dict[str, JsonValue]
    specification: Prepare
    vision: Vision

    @model_validator(mode="after")
    def integrity(self) -> "Record":
        from app.domain.review_context import validate
        validate(self.context)
        for item in (self.topic_id, self.paper_version_id, self.actor_id):
            preparation.Prepare.valid_text(item)
        if datetime.fromisoformat(self.created_at).utcoffset() is None:
            raise ValueError("review_vision_integrity_invalid")
        body, source = self.specification, self.source
        text = " ".join(page.text for page in self.vision.pages if page.text)
        expected_visual = visual_digest(source.artifact_sha256, self.vision)
        if (self.preparation_id != preparation.identity(self.topic_id, self.paper_version_id, self.actor_id, body.request_id)
                or (source.run_id, source.paper_id) != (body.run_id, body.paper_id)
                or source.artifact_sha256 != body.expected_pdf_sha256
                or source.source_chars != len(text)
                or self.selection.model_dump() != dict(start=0, end=len(text), chars=len(text), text=text, sha256=preparation.sha(text))
                or [p.page_number for p in self.vision.pages] != list(range(body.first_page, body.last_page + 1))
                or self.vision.source_visual_sha256 != expected_visual
                or source.source_digest != preparation.sha(preparation.encoded(dict(policy=POLICY, pdf=source.artifact_sha256,
                                                                                     visual=expected_visual)))):
            raise ValueError("review_vision_integrity_invalid")
        if ".." in source.artifact_ref.split("/") or "\\" in source.artifact_ref:
            raise ValueError("review_vision_integrity_invalid")
        return self


def visual_digest(pdf_sha256: str, vision: Vision) -> str:
    return preparation.sha(preparation.encoded(dict(policy=POLICY, pdf_sha256=pdf_sha256,
        document_page_count=vision.document_page_count, renderer=vision.renderer,
        pages=[page.model_dump(exclude={"image_base64"}) for page in vision.pages])))


def validate(value: object, body: Prepare | None = None) -> dict[str, JsonValue]:
    try:
        record = Record.model_validate(value, strict=True)
        if body is not None and record.specification != body:
            raise ValueError()
        return record.model_dump()
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("review_vision_integrity_invalid") from None


def build_packet(value: object) -> dict[str, JsonValue]:
    record = Record.model_validate(value, strict=True)
    source = record.source.model_dump()
    selection = record.selection.model_dump(exclude={"text"})
    binding = dict(schema_version=BINDING, preparation_id=record.preparation_id,
        preparation_sha256=preparation.sha(preparation.encoded(record.model_dump())),
        topic_id=record.topic_id, paper_version_id=record.paper_version_id, source=source, selection=selection,
        normalization=preparation.NORMALIZATION, decoding="PDF_PAGE_IMAGES_WITH_OPTIONAL_TEXT",
        context=record.context, vision=record.vision.model_dump(exclude={"pages"}))
    pages = record.vision.pages
    spans = [dict(span_id=f"pdf-page-{page.page_number}", label=f"Original PDF page {page.page_number}",
        text=page.text, source_path=source["artifact_ref"], page_number=page.page_number,
        char_start=None, char_end=None, image_sha256=page.image_sha256, text_status=page.text_status)
        for page in pages]
    packet = dict(packet_version=PACKET_VERSION, topic_id=record.topic_id, topic_name=record.context["topic_name"],
        paper_id=source["paper_id"], title=record.context["paper_title"], authors=record.context["authors"],
        published_at=record.context["published_at"], abstract=None, relevance_score=None, existing_review={},
        full_text_status="prepared_page_images", review_level="full_text_grounded",
        source_text_sha256=record.selection.sha256, source_visual_sha256=record.vision.source_visual_sha256,
        selected_text_excerpts=[], evidence_spans=spans, source_preparation=binding,
        # Retains the original immutable bytes for replay. Only the transport's
        # explicit splitter may replace image bytes with --image attachments.
        vision_preparation=record.model_dump(),
        extraction_quality=dict(review_source_type=POLICY, text_char_count=record.selection.chars,
            evidence_span_count=len(spans), omitted_text_pages=[p.page_number for p in pages if not p.text],
            text_readability="NOT_ESTABLISHED", image_readability="NOT_ESTABLISHED"),
        citation_metadata=dict(full_text_artifact_path=source["artifact_ref"], pdf_sha256=source["artifact_sha256"]))
    components = [dict(json_pointer=f"/evidence_spans/{index}/text", text_sha256=page.text_sha256,
        chars=len(page.text), source_start=None, source_end=None, mapping="page_image", page_number=page.page_number,
        image_sha256=page.image_sha256) for index, page in enumerate(pages)]
    packet["input_scope"] = dict(schema_version=SCOPE,
        source=dict(run_id=source["run_id"], paper_id=source["paper_id"], recorded_source_sha256=record.selection.sha256,
            preserved_text_sha256=record.selection.sha256, preserved_text_chars=record.selection.chars,
            document_chars=None, coordinate_space="ORIGINAL_PDF_PAGES"), components=components,
        covered_stored_chars=sum(len(page.text) for page in pages), document_coverage="UNKNOWN",
        selected_page_numbers=[page.page_number for page in pages], document_page_count=record.vision.document_page_count,
        source_visual_sha256=record.vision.source_visual_sha256, full_document_review="NOT_ESTABLISHED",
        packet_payload_sha256=preparation.sha(preparation.encoded(packet)))
    return packet


def validate_packet(packet: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return validate_in_receipt(_validate_packet, packet)


def _validate_packet(packet: dict[str, JsonValue]) -> dict[str, JsonValue]:
    try:
        expected = build_packet(packet["vision_preparation"])
        if preparation.encoded(packet) != preparation.encoded(expected):
            raise ValueError()
        scope = expected["input_scope"]
        if not isinstance(scope, dict):
            raise ValueError()
        return deepcopy(scope)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("review_input_scope_invalid") from None
