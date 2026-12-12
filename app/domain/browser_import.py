"""Explicit browser observations and local bytes, never download authority."""
from datetime import date, datetime
import hashlib
import json
import re
from typing import Annotated, Literal, Self
from urllib.parse import parse_qsl, urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.browser_collection import query_contains_credentials
from app.domain.review_pdf_extraction import MAX_PDF_BYTES as MAX_PDF_BYTES

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Observation(Strict):
    item_id: Identifier
    title: str = Field(min_length=1, max_length=1000)
    authors: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=100)
    source_url: str = Field(min_length=8, max_length=2000)
    provider: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,40}$")
    native_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._/-]{1,150}$")
    doi: str | None = Field(default=None, pattern=r"^10\.\d{4,9}/[^\s?#]{1,200}$")
    version: str | None = Field(default=None, max_length=100)
    published: str | None = Field(default=None, pattern=r"^\d{4}(?:-\d{2}(?:-\d{2})?)?$")
    abstract: str = Field(default="", max_length=30000)
    observed_at: str = Field(max_length=40)
    sha256: Digest
    bytes: int = Field(gt=0, le=MAX_PDF_BYTES)
    association_issue: Literal["none_observed", "mismatch", "ambiguous"] = "none_observed"

    @model_validator(mode="after")
    def validate_observation(self) -> Self:
        url = urlsplit(self.source_url)
        # Stable bibliographic query identifiers are allowed (e.g. DBpia nodeId).
        query = parse_qsl(url.query, keep_blank_values=True)
        allowed = {"nodeId", "id", "docId", "control_no", "p_mat_type"}
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.fragment or url.port not in {None, 443}
                or url.hostname in {"localhost", "127.0.0.1", "::1"}
                or len(query) > 5 or any(k not in allowed or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", v) for k, v in query)
                or len({k for k, _ in query}) != len(query)):
            raise ValueError("browser_import_stable_source_required")
        if (not self.title.strip() or any(not author.strip() for author in self.authors)
                or self.version is not None and not self.version.strip()
                or datetime.fromisoformat(self.observed_at).utcoffset() is None):
            raise ValueError("browser_import_observation_invalid")
        if self.published:
            date.fromisoformat(self.published + {4: "-01-01", 7: "-01", 10: ""}[len(self.published)])
        if self.provider == "arxiv" and (self.native_id is None or re.fullmatch(r"\d{4}\.\d{4,5}v[1-9]\d{0,3}", self.native_id) is None):
            raise ValueError("browser_import_exact_arxiv_version_required")
        if any(query_contains_credentials(s) for s in [self.title, self.abstract, self.source_url, *self.authors, self.version or ""]):
            raise ValueError("browser_import_credentials_rejected")
        return self


class Create(Strict):
    request_id: Identifier
    items: list[Observation] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_items(self) -> Self:
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("browser_import_duplicate_item_id")
        return self


class Pdf(Strict):
    sha256: Digest
    bytes: int = Field(gt=0, le=MAX_PDF_BYTES)
    pages: int = Field(gt=0)


class Saved(Strict):
    run_id: str
    paper_version_id: str
    canonical_paper_id: str
    attachment_id: str


class Item(Strict):
    observation: Observation
    pdf: Pdf | None = None
    saved: Saved | None = None
    error: str | None = None


class Batch(Strict):
    schema_version: Literal["BROWSER_IMPORT_V1"] = "BROWSER_IMPORT_V1"
    batch_id: str = Field(pattern=r"^bi_[a-f0-9]{64}$")
    topic_id: str
    owner_user_id: str | None
    creator_auth_mode: str
    request: Create
    created_at: str
    acquisition_mode: Literal["browser_ui_observation"] = "browser_ui_observation"
    external_ai_state: Literal["NOT_SENT"] = "NOT_SENT"
    items: list[Item]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        expected = "bi_" + digest([self.topic_id, self.creator_auth_mode, self.owner_user_id, self.request.request_id])
        if self.batch_id != expected or [i.observation for i in self.items] != self.request.items:
            raise ValueError("browser_import_store_invalid")
        for item in self.items:
            if item.pdf and (item.pdf.sha256 != item.observation.sha256 or item.pdf.bytes != item.observation.bytes):
                raise ValueError("browser_import_store_invalid")
            if item.saved and (item.pdf is None or item.observation.association_issue != "none_observed"):
                raise ValueError("browser_import_store_invalid")
        return self


def preview_digest(batch: Batch) -> str:
    # Saved state/error text is excluded: a lost confirmation response can be
    # reconciled with the same immutable preview, without re-authorizing bytes.
    return digest([batch.batch_id, batch.request.model_dump(), [i.pdf.model_dump() if i.pdf else None for i in batch.items]])


class Confirm(Strict):
    preview_digest: Digest
    item_ids: list[Identifier] = Field(min_length=1, max_length=10)
    identity_confirmed: Literal[True]

    @field_validator("identity_confirmed", mode="before")
    @classmethod
    def exact_confirmation(cls, value: object) -> object:
        if value is not True:
            raise ValueError("browser_import_confirmation_required")
        return value

    @model_validator(mode="after")
    def unique_selection(self) -> Self:
        if len(set(self.item_ids)) != len(self.item_ids):
            raise ValueError("browser_import_duplicate_selection")
        return self
