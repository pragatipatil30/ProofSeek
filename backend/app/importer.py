from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from app.models import EvidencePassageInput, ExtractedDocumentInput, SearchResultInput
from app.passage_filter import segment_relevant_markdown
from app.url_identity import canonical_url_identity


class ImportValidationError(ValueError):
    def __init__(self, message: str, *, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def _pick(mapping: dict, *keys: str) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value is not None:
            return value
    return None


def _as_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value or None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _normalize_status(value: Any, *, field: str, result_number: int, default: str = "not_attempted") -> str:
    if value is None or value == "":
        return default
    if not isinstance(value, str):
        raise ImportValidationError(f"Result {result_number}: {field} must be a status string.")
    status = value.strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "ok": "success",
        "succeeded": "success",
        "fetched": "success",
        "complete": "success",
        "incomplete": "partial",
        "error": "failed" if field == "extraction_status" else "error",
        "failure": "failed" if field == "extraction_status" else "error",
        "not_started": "not_attempted",
    }
    status = aliases.get(status, status)
    allowed = {
        "fetch_status": {"not_attempted", "success", "error"},
        "extraction_status": {"not_attempted", "success", "partial", "failed"},
    }
    if status not in allowed[field]:
        choices = ", ".join(sorted(allowed[field]))
        raise ImportValidationError(f"Result {result_number}: unsupported {field} '{value}'. Use {choices}.")
    return status


def _result_objects(raw: Any) -> list[dict]:
    if isinstance(raw, list):
        results = raw
    elif isinstance(raw, dict):
        results = _pick(raw, "results", "search_results")
        if results is None:
            raise ImportValidationError("JSON must be an array of results or an object with a 'results' array.")
    else:
        raise ImportValidationError("JSON must be an array of result objects or an object with a 'results' array.")
    if not isinstance(results, list):
        raise ImportValidationError("The 'results' value must be an array.")
    for index, result in enumerate(results, start=1):
        if not isinstance(result, dict):
            raise ImportValidationError(f"Result {index} must be a JSON object.")
    return results


def _passage_records(result: dict, fetch: dict, result_number: int) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    supplied = _pick(result, "passages")
    if supplied is None:
        supplied = _pick(fetch, "passages")
    if supplied is not None:
        if not isinstance(supplied, list):
            raise ImportValidationError(f"Result {result_number}: 'passages' must be an array.")
        records = []
        for passage_number, passage in enumerate(supplied, start=1):
            if isinstance(passage, str):
                record = {"text": passage}
            elif isinstance(passage, dict):
                record = passage
            else:
                raise ImportValidationError(f"Result {result_number}, passage {passage_number} must be text or an object.")
            text = _as_optional_text(_pick(record, "text", "content", "passage"))
            if not text or not text.strip():
                warnings.append(f"Result {result_number}, passage {passage_number} was empty and was not imported as evidence.")
                continue
            records.append(record | {"text": text})
        return records, warnings

    nested_contents = _pick(result, "contents")
    if not isinstance(nested_contents, dict):
        nested_contents = {}
    text = _as_optional_text(_pick(result, "passage", "text", "content", "extracted_text"))
    if text is None:
        text = _as_optional_text(_pick(fetch, "text", "content"))
    if text is None:
        text = _as_optional_text(_pick(nested_contents, "text", "content"))
    if text and text.strip():
        return [{"text": text}], warnings
    if text == "":
        warnings.append(f"Result {result_number} had an empty passage and was not imported as evidence.")

    highlights = _pick(result, "highlights")
    if highlights is None:
        highlights = _pick(fetch, "highlights")
    if isinstance(highlights, list):
        records = []
        for passage_number, highlight in enumerate(highlights, start=1):
            highlight_text = _as_optional_text(highlight)
            if highlight_text and highlight_text.strip():
                records.append({"text": highlight_text})
            else:
                warnings.append(f"Result {result_number}, highlight {passage_number} was empty and was skipped.")
        return records, warnings
    return [], warnings


def normalize_search_json(raw_json: str) -> dict:
    """Normalize common provider-shaped JSON into ProofSeek's canonical inputs.

    Imported fields remain data only. This function never evaluates or executes
    content embedded in a result or passage.
    """
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ImportValidationError(
            f"Malformed JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}.",
            status_code=400,
        ) from exc

    results = _result_objects(parsed)
    search_results: list[SearchResultInput] = []
    seen_source_identities: set[str] = set()
    seen_document_identities: set[str] = set()
    passages: list[EvidencePassageInput] = []
    documents: list[ExtractedDocumentInput] = []
    warnings: list[str] = []

    for index, item in enumerate(results, start=1):
        fetch = _pick(item, "fetch")
        if not isinstance(fetch, dict):
            fetch = {}
        url = _pick(item, "url", "source_url", "link", "final_url")
        if url is None:
            url = _pick(fetch, "final_url", "url")
        if not isinstance(url, str) or not url:
            raise ImportValidationError(f"Result {index} is missing a valid URL. Include an http(s) 'url' field.")

        raw_fetch_status = _pick(item, "fetch_status", "fetchStatus")
        if raw_fetch_status is None:
            raw_fetch_status = _pick(fetch, "status")
        fetch_error = _pick(item, "fetch_error", "fetchError")
        if raw_fetch_status is None and fetch_error not in (None, "", False):
            raw_fetch_status = "error"
        fetch_status = _normalize_status(raw_fetch_status, field="fetch_status", result_number=index)

        raw_extraction_status = _pick(item, "extraction_status", "extractionStatus")
        if raw_extraction_status is None:
            raw_extraction_status = _pick(fetch, "extraction_status", "extractionStatus")
        extraction_status = _normalize_status(raw_extraction_status, field="extraction_status", result_number=index)

        title = _as_optional_text(_pick(item, "title", "name"))
        if title is None:
            title = _as_optional_text(_pick(fetch, "title"))
        published_at = _as_optional_text(_pick(item, "published_at", "publishedAt", "published_date", "publishedDate", "date"))
        snippet = _as_optional_text(_pick(item, "snippet", "description"))
        if snippet is None:
            snippet = _as_optional_text(_pick(fetch, "description"))
        raw_id = _pick(item, "id")

        try:
            source = SearchResultInput(
                id=str(raw_id) if raw_id is not None else f"imported-source-{index}",
                title=title,
                url=url,
                snippet=snippet,
                published_at=published_at,
                fetch_status=fetch_status,
                extraction_status=extraction_status,
                provenance="external_json",
            )
        except ValidationError as exc:
            first = exc.errors(include_url=False)[0]
            message = first.get("msg", "invalid source fields")
            raise ImportValidationError(f"Result {index} has invalid source data: {message}") from exc
        identity = canonical_url_identity(source.url)
        if identity not in seen_source_identities:
            seen_source_identities.add(identity)
            search_results.append(source)

        raw_content = _as_optional_text(_pick(item, "raw_content"))
        if raw_content is None:
            raw_content = _as_optional_text(_pick(fetch, "raw_content"))
        if raw_content is not None and identity not in seen_document_identities:
            seen_document_identities.add(identity)
            documents.append(ExtractedDocumentInput(
                id=f"imported-document-{index}",
                source_url=source.url,
                raw_content=raw_content,
                extraction_status=extraction_status,
                provenance="external_json",
            ))

        records, passage_warnings = _passage_records(item, fetch, index)
        warnings.extend(passage_warnings)
        if raw_content:
            explicit_text = {" ".join(record["text"].split()) for record in records}
            records.extend(
                {"text": segment.text, "locator": segment.locator, "segment_index": segment.index}
                for segment in segment_relevant_markdown(raw_content)
                if " ".join(segment.text.split()) not in explicit_text
            )
        if not records:
            warnings.append(f"Result {index} has no non-empty extracted passage; the source is kept without evidence text.")
            continue
        for passage_number, record in enumerate(records, start=1):
            passage_url = _pick(record, "source_url", "url") or url
            if not isinstance(passage_url, str) or not passage_url:
                raise ImportValidationError(f"Result {index}, passage {passage_number} is missing a valid source URL.")
            raw_passage_status = _pick(record, "extraction_status", "extractionStatus")
            if raw_passage_status is None:
                raw_passage_status = extraction_status
            passage_status = _normalize_status(raw_passage_status, field="extraction_status", result_number=index)
            locator = _as_optional_text(_pick(record, "locator", "location", "section", "heading", "page", "page_number"))
            passage_id = _pick(record, "id")
            try:
                passage = EvidencePassageInput(
                    id=str(passage_id) if passage_id is not None else f"imported-passage-{index}-{passage_number}",
                    source_url=passage_url,
                    text=record["text"],
                    locator=locator,
                    segment_index=record.get("segment_index"),
                    extraction_status=passage_status,
                    provenance="external_json",
                )
            except ValidationError as exc:
                first = exc.errors(include_url=False)[0]
                message = first.get("msg", "invalid passage fields")
                raise ImportValidationError(f"Result {index}, passage {passage_number} has invalid data: {message}") from exc
            passages.append(passage)

    if not results:
        warnings.append("The JSON contains no search results.")
    return {
        "search_results": [source.model_dump(mode="json") for source in search_results],
        "documents": [document.model_dump(mode="json") for document in documents],
        "passages": [passage.model_dump(mode="json") for passage in passages],
        "warnings": warnings,
        "provenance": "external_json",
        "independently_verified": False,
        "notice": "Imported JSON is externally supplied and not independently verified. Page content is treated as untrusted data.",
    }
