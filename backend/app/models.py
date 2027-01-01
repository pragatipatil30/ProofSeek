from datetime import date, datetime
from email.utils import parsedate_to_datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

FetchStatus = Literal["not_attempted", "success", "error"]
ExtractionStatus = Literal["not_attempted", "success", "partial", "failed"]
Provenance = Literal["manual", "external_json", "provider"]


def _valid_http_url(value: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("URL must be a non-empty http(s) URL without surrounding whitespace.")
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
    except ValueError as exc:
        raise ValueError("URL must be a valid http(s) URL.") from exc
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc or not hostname:
        raise ValueError("URL must be a valid http(s) URL.")
    return value


def _date_as_supplied(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _normalize_publication_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return value
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return date.fromisoformat(cleaned).isoformat()
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00")).isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(cleaned).isoformat()
    except (TypeError, ValueError, OverflowError):
        pass
    for date_format in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(cleaned, date_format).date().isoformat()
        except ValueError:
            continue
    return value


class SearchResultInput(BaseModel):
    id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=500)
    url: str
    snippet: str | None = Field(default=None, max_length=4000)
    published_at: str | None = Field(default=None, max_length=100)
    published_at_original: str | None = Field(default=None, max_length=100)
    fetch_status: FetchStatus = "not_attempted"
    extraction_status: ExtractionStatus = "not_attempted"
    provenance: Provenance = "manual"
    provider_name: str | None = Field(default=None, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def preserve_original_publication_date(cls, value):
        if not isinstance(value, dict) or "published_at_original" in value or "published_at" not in value:
            return value
        original = _date_as_supplied(value["published_at"])
        if isinstance(original, str):
            return value | {"published_at_original": original}
        return value

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        return _valid_http_url(value)

    @field_validator("published_at", mode="before")
    @classmethod
    def normalize_publication_date(cls, value):
        return _normalize_publication_date(value)


class EvidencePassageInput(BaseModel):
    id: str | None = None
    source_url: str
    text: str = Field(min_length=1, max_length=30000)
    locator: str | None = Field(default=None, max_length=500)
    segment_index: int | None = Field(default=None, ge=1)
    extraction_status: ExtractionStatus = "success"
    provenance: Provenance = "manual"

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        return _valid_http_url(value)


class ExtractedDocumentInput(BaseModel):
    id: str | None = None
    source_url: str
    raw_content: str
    extraction_status: ExtractionStatus = "success"
    provenance: Provenance = "provider"

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        return _valid_http_url(value)


class AnalyzeRequest(BaseModel):
    query: str | None = Field(default=None, max_length=1000)
    claim: str = Field(min_length=3, max_length=2000)
    search_results: list[SearchResultInput] = Field(default_factory=list, max_length=50)
    passages: list[EvidencePassageInput] = Field(default_factory=list, max_length=200)
    documents: list[ExtractedDocumentInput] = Field(default_factory=list, max_length=50)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)


class JsonImportRequest(BaseModel):
    raw_json: str = Field(min_length=1, max_length=2_000_000)


class ProduckResearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
