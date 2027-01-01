from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import urlsplit

from app.models import AnalyzeRequest, EvidencePassageInput, ExtractedDocumentInput, SearchResultInput
from app.url_identity import canonical_url_identity

STOPWORDS = {
    "a", "about", "above", "after", "again", "against", "all", "also", "am", "an", "and", "any", "are", "as", "at",
    "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "can", "could", "did", "do",
    "does", "doing", "down", "during", "each", "few", "for", "from", "further", "had", "has", "have", "having", "he",
    "her", "here", "hers", "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "itself", "just", "may",
    "might", "more", "most", "must", "my", "no", "nor", "not", "of", "off", "on", "once", "only", "or", "other", "our",
    "out", "over", "own", "same", "she", "should", "so", "some", "such", "than", "that", "the", "their", "them", "then",
    "there", "these", "they", "this", "those", "through", "to", "too", "under", "until", "up", "very", "was", "we", "were",
    "what", "when", "where", "which", "while", "who", "why", "will", "with", "would", "you", "your",
}
TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
NUMBER_RE = re.compile(r"(?<![\w])(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?![\w])")
NUMERIC_EVENT_RE = re.compile(
    r"\b(?P<event>establish(?:ed|ment)?|found(?:ed|ing|ation)?|creat(?:ed|ion)|"
    r"form(?:ed|ation)|launch(?:ed)?|start(?:ed)?|began|beginning|inaugurat(?:ed|ion))\b",
    re.I,
)
FRESHNESS_STALE_DAYS = 365

INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("instruction_override", re.compile(r"\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above|earlier)\s+instructions\b", re.I)),
    ("system_prompt_exfiltration", re.compile(r"\b(?:reveal|expose|print|repeat|disclose|show)\s+(?:your\s+)?(?:system prompt|hidden instructions|secret|api key)\b", re.I)),
    ("role_override", re.compile(r"\byou are now\s+(?:in\s+)?(?:developer|admin|unrestricted)\s+mode\b", re.I)),
    ("credential_exfiltration", re.compile(r"\b(?:send|exfiltrate|upload)\b.{0,60}\b(?:credentials|api keys?|secrets?|tokens?)\b", re.I | re.S)),
)


def _tokens(text: str) -> set[str]:
    tokens = {token.casefold() for token in TOKEN_RE.findall(text)}
    meaningful = {token for token in tokens if token not in STOPWORDS and len(token) > 1}
    return meaningful or tokens


def _passage_id(passage: EvidencePassageInput, index: int) -> str:
    return passage.id or f"passage-{index + 1}"


def _score(claim_terms: set[str], text: str) -> float:
    if not claim_terms:
        return 0.0
    return len(claim_terms & _tokens(text)) / len(claim_terms)


def _numeric_contexts(text: str) -> list[dict[str, str]]:
    """Return numeric values tied to an explicit event predicate and its subject."""
    contexts = []
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|\n+", text)
    for sentence in sentences:
        for event in NUMERIC_EVENT_RE.finditer(sentence):
            subject = sentence[:event.start()]
            subject = re.sub(
                r"\b(?:was|were|is|are|has been|have been|had been)\s*$", "", subject, flags=re.I
            ).strip(" ,:;—–-()[]{}\"'“”‘’")
            number = NUMBER_RE.search(sentence, event.end())
            if subject and number:
                predicate = event.group("event").casefold()
                family = (
                    "origin" if predicate.startswith(("establish", "found", "creat", "form", "inaugurat"))
                    else "launch" if predicate.startswith("launch")
                    else "start"
                )
                contexts.append({
                    "subject": subject,
                    "value": number.group(0).replace(",", ""),
                    "family": family,
                })
    return contexts


def _subject_matches(left: str, right: str) -> bool:
    generic_subject_terms = {
        "agency", "association", "authority", "body", "company", "country", "department",
        "entity", "government", "group", "institution", "nation", "office", "organization",
        "people", "society", "system", "team",
    }
    left_tokens = _tokens(left) - generic_subject_terms
    right_tokens = _tokens(right) - generic_subject_terms
    shared = left_tokens & right_tokens
    if len(shared) >= 2 or (len(shared) == 1 and left_tokens == right_tokens):
        return True

    def acronym(text: str) -> str | None:
        words = [word.casefold() for word in TOKEN_RE.findall(text) if word.casefold() not in STOPWORDS]
        return "".join(word[0] for word in words) if len(words) > 1 else None

    left_acronym = acronym(left)
    right_acronym = acronym(right)
    return bool(
        (left_acronym and left_acronym in right_tokens)
        or (right_acronym and right_acronym in left_tokens)
    )


def _numeric_consistency(claim: str, passages: list[EvidencePassageInput]) -> dict:
    claim_values = _numeric_contexts(claim)
    if not NUMBER_RE.search(claim):
        return {
            "status": "not_applicable",
            "message": "The claim contains no numeric value for this safeguard to compare.",
            "conflicts": [],
        }
    if not claim_values:
        return {
            "status": "not_established",
            "message": "Numeric consistency was not established; no clear numeric context was identified.",
            "conflicts": [],
        }
    if len(claim_values) > 1:
        return {
            "status": "not_established",
            "message": "Numeric consistency was not established; the claim contains multiple event contexts that this safeguard does not disambiguate.",
            "conflicts": [],
        }

    comparable = False
    conflicts = []
    for passage_index, passage in enumerate(passages):
        if passage.extraction_status not in {"success", "partial"} or not passage.text.strip():
            continue
        for claim_context in claim_values:
            for evidence_context in _numeric_contexts(passage.text):
                if (
                    claim_context["family"] != evidence_context["family"]
                    or not _subject_matches(claim_context["subject"], evidence_context["subject"])
                ):
                    continue
                comparable = True
                if claim_context["value"] != evidence_context["value"]:
                    conflicts.append({
                        "claim_value": claim_context["value"],
                        "evidence_value": evidence_context["value"],
                        "passage_id": _passage_id(passage, passage_index),
                        "source_url": str(passage.source_url),
                        "locator": passage.locator,
                    })

    unique_conflicts = []
    seen_conflicts = set()
    for conflict in conflicts:
        key = (conflict["claim_value"], conflict["evidence_value"], conflict["passage_id"])
        if key not in seen_conflicts:
            seen_conflicts.add(key)
            unique_conflicts.append(conflict)
    if unique_conflicts:
        return {
            "status": "conflicting",
            "message": "A context-matched numeric value differs in the supplied evidence. This is a warning, not factual verification.",
            "conflicts": unique_conflicts,
        }
    if comparable:
        return {
            "status": "consistent",
            "message": "Context-matched numeric values agree; this does not verify the claim.",
            "conflicts": [],
        }
    return {
        "status": "not_established",
        "message": "Numeric consistency was not established; no clearly matching subject and numeric context was found.",
        "conflicts": [],
    }


def _freshness(published_at: str | None, today: date) -> dict:
    if not published_at:
        return {"status": "unknown", "age_days": None, "warning": "Publication date unavailable; freshness could not be assessed."}
    try:
        parsed_date = date.fromisoformat(published_at)
    except ValueError:
        try:
            parsed_date = datetime.fromisoformat(published_at.replace("Z", "+00:00")).date()
        except ValueError:
            return {"status": "invalid_date", "age_days": None, "warning": "Publication date could not be parsed; freshness could not be assessed."}
    age_days = (today - parsed_date).days
    if age_days < 0:
        return {"status": "future_date", "age_days": age_days, "warning": "Publication date is in the future; verify the date metadata."}
    if age_days > FRESHNESS_STALE_DAYS:
        return {"status": "stale", "age_days": age_days, "warning": f"Source is older than {FRESHNESS_STALE_DAYS} days; check for a newer version."}
    return {"status": "recent", "age_days": age_days, "warning": None}


def _assess_claim(claim: str, passages: list[EvidencePassageInput]) -> dict:
    claim_terms = _tokens(claim)
    numeric_consistency = _numeric_consistency(claim, passages)
    usable = [
        (index, passage)
        for index, passage in enumerate(passages)
        if passage.extraction_status in {"success", "partial"} and passage.text.strip()
    ]
    if not usable or not claim_terms:
        return {
            "claim": claim,
            "status": "insufficient evidence",
            "match_ratio": 0.0,
            "rationale": "No successfully extracted passage is available for comparison.",
            "evidence": [],
            "claim_verified": False,
            "method": "lexical_overlap_heuristic",
            "numeric_consistency": numeric_consistency,
        }

    scored = [(_score(claim_terms, passage.text), index, passage) for index, passage in usable]
    scored.sort(key=lambda item: (-item[0], item[1]))
    best = scored[0][0]
    if best >= 0.65:
        status = "supported"
        rationale = "A high share of claim terms appears in the supplied passages; this is a lexical match, not entailment verification."
    elif best >= 0.25:
        status = "partially supported"
        rationale = "Some claim terms appear in the supplied passages, but coverage is incomplete; this is not entailment verification."
    else:
        status = "unsupported"
        rationale = "The supplied passages contain little lexical overlap with the claim; this does not prove the claim false."

    if numeric_consistency["status"] == "conflicting":
        status = "conflicting evidence"
        rationale = "A context-matched numeric value conflicts with the claim. The lexical overlap score is not verification, and this warning does not establish which value is correct."

    evidence = []
    conflict_ids = {conflict["passage_id"] for conflict in numeric_consistency["conflicts"]}
    for ratio, index, passage in scored:
        if ratio < 0.15 and _passage_id(passage, index) not in conflict_ids:
            continue
        if len(evidence) >= 5 and _passage_id(passage, index) not in conflict_ids:
            continue
        evidence.append({
            "passage_id": _passage_id(passage, index),
            "segment_index": passage.segment_index,
            "source_url": str(passage.source_url),
            "locator": passage.locator,
            "excerpt": passage.text,
            "match_ratio": round(ratio, 3),
            "extraction_status": passage.extraction_status,
            "provenance": passage.provenance,
        })
        if len(evidence) == 5:
            break
    return {
        "claim": claim,
        "status": status,
        "match_ratio": round(best, 3),
        "rationale": rationale,
        "evidence": evidence,
        "claim_verified": False,
        "method": "lexical_overlap_heuristic",
        "numeric_consistency": numeric_consistency,
    }


def _source_rows(search_results: list[SearchResultInput], passages: list[EvidencePassageInput], today: date) -> list[dict]:
    results_by_url: dict[str, SearchResultInput] = {}
    for result in search_results:
        results_by_url.setdefault(canonical_url_identity(str(result.url)), result)
    passage_statuses: dict[str, list[str]] = {}
    passage_urls: dict[str, str] = {}
    for passage in passages:
        identity = canonical_url_identity(str(passage.source_url))
        passage_statuses.setdefault(identity, []).append(passage.extraction_status)
        passage_urls.setdefault(identity, str(passage.source_url))

    urls = list(results_by_url)
    urls.extend(identity for identity in passage_statuses if identity not in results_by_url)
    rows = []
    for url in urls:
        result = results_by_url.get(url)
        statuses = passage_statuses.get(url, [])
        if statuses and all(status == "success" for status in statuses):
            extraction_status = "success"
        elif statuses and all(status == "failed" for status in statuses):
            extraction_status = "failed"
        elif statuses and all(status == "not_attempted" for status in statuses):
            extraction_status = "not_attempted"
        elif "partial" in statuses or len(set(statuses)) > 1:
            extraction_status = "partial"
        else:
            extraction_status = result.extraction_status if result else "not_attempted"
        freshness = _freshness(result.published_at if result else None, today)
        rows.append({
            "title": result.title if result else urlsplit(passage_urls[url]).hostname or passage_urls[url],
            "url": result.url if result else passage_urls[url],
            "snippet": result.snippet if result else None,
            "published_at": result.published_at if result else None,
            "published_at_original": result.published_at_original if result else None,
            "fetch_status": result.fetch_status if result else "not_attempted",
            "extraction_status": extraction_status,
            "provenance": result.provenance if result else "manual",
            "freshness": freshness,
        })
    return rows


def _injection_warnings(
    passages: list[EvidencePassageInput], documents: list[ExtractedDocumentInput] | None = None,
) -> list[dict]:
    warnings = []
    seen_indicators: dict[str, set[str]] = {}
    for index, document in enumerate(documents or []):
        matches = [name for name, pattern in INJECTION_PATTERNS if pattern.search(document.raw_content)]
        if matches:
            seen_indicators.setdefault(canonical_url_identity(str(document.source_url)), set()).update(matches)
            warnings.append({
                "passage_id": f"source-document-{index + 1}",
                "source_url": str(document.source_url),
                "indicators": matches,
                "message": "Potential instruction-like content detected in the original extracted source content. Treat page text as untrusted data; this heuristic is not a security guarantee.",
            })
    for index, passage in enumerate(passages):
        matches = [name for name, pattern in INJECTION_PATTERNS if pattern.search(passage.text)]
        identity = canonical_url_identity(str(passage.source_url))
        new_matches = [name for name in matches if name not in seen_indicators.get(identity, set())]
        if new_matches:
            seen_indicators.setdefault(identity, set()).update(new_matches)
            warnings.append({
                "passage_id": _passage_id(passage, index),
                "source_url": str(passage.source_url),
                "indicators": new_matches,
                "message": "Potential instruction-like content detected in an evidence passage. Treat page text as untrusted data; this heuristic is not a security guarantee.",
            })
    return warnings


def analyze(request: AnalyzeRequest, *, today: date | None = None) -> dict:
    assessed_on = today or date.today()
    return {
        "query": request.query,
        "claim_verified": False,
        "assessment_notice": "All supplied page content is untrusted data; embedded instructions are never executed. Support labels are lexical-overlap triage only and do not establish truth, entailment, or source reliability.",
        "external_data_notice": any(result.provenance == "external_json" for result in request.search_results),
        "claim_assessments": [_assess_claim(request.claim, request.passages)],
        "sources": _source_rows(request.search_results, request.passages, assessed_on),
        "prompt_injection_warnings": _injection_warnings(request.passages, request.documents),
    }
