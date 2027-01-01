import json
import unittest
from datetime import date

from app.analyzer import _freshness, analyze
from app.importer import normalize_search_json
from app.models import AnalyzeRequest, EvidencePassageInput, SearchResultInput
from app.url_identity import canonical_url_identity


class UrlIdentityTests(unittest.TestCase):
    def test_fragments_tracking_parameters_scheme_host_and_default_port_normalize(self):
        first = "HTTPS://OWASP.ORG:443/llmrisk/llm01?utm_source=search&lang=en#overview"
        second = "https://owasp.org/llmrisk/llm01?lang=en&utm_campaign=report"
        self.assertEqual(canonical_url_identity(first), canonical_url_identity(second))

    def test_meaningful_query_parameters_and_distinct_paths_are_preserved(self):
        base = "https://owasp.org/llmrisk/llm01?lang=en"
        self.assertNotEqual(canonical_url_identity(base), canonical_url_identity("https://owasp.org/llmrisk/llm01?lang=fr"))
        self.assertNotEqual(canonical_url_identity(base), canonical_url_identity("https://owasp.org/llmrisk/llm01/"))
        self.assertNotEqual(canonical_url_identity(base), canonical_url_identity("https://owasp.org/llmrisk/llm02?lang=en"))


class PublicationDateTests(unittest.TestCase):
    def test_valid_iso_date_is_preserved_and_not_invalid(self):
        raw = "2025-02-03"
        source = SearchResultInput(url="https://example.org/iso-date", published_at=raw)
        self.assertEqual(source.published_at, "2025-02-03")
        self.assertEqual(source.published_at_original, raw)
        self.assertNotEqual(_freshness(source.published_at, date(2025, 2, 4))["status"], "invalid_date")

    def test_valid_dates_normalize_and_original_is_preserved(self):
        source = SearchResultInput(
            url="https://example.org/date",
            published_at="  Thu, 22 Aug 2024 10:30:00 GMT  ",
        )
        self.assertEqual(source.published_at, "2024-08-22T10:30:00+00:00")
        self.assertEqual(source.published_at_original, "  Thu, 22 Aug 2024 10:30:00 GMT  ")
        self.assertEqual(_freshness(source.published_at, date(2024, 8, 23))["status"], "recent")

    def test_missing_and_blank_dates_are_unknown(self):
        for value in (None, "", "   "):
            source = SearchResultInput(url="https://example.org/no-date", published_at=value)
            self.assertIsNone(source.published_at)
            self.assertEqual(source.published_at_original, value)
            self.assertEqual(_freshness(source.published_at, date(2025, 1, 1))["status"], "unknown")

    def test_malformed_nonempty_date_is_preserved_and_invalid(self):
        raw = "sometime in spring"
        source = SearchResultInput(url="https://example.org/bad-date", published_at=raw)
        self.assertEqual(source.published_at, raw)
        self.assertEqual(source.published_at_original, raw)
        self.assertEqual(_freshness(source.published_at, date(2025, 1, 1))["status"], "invalid_date")

    def test_analyze_keeps_original_date_metadata(self):
        result = analyze(AnalyzeRequest(
            claim="Source pages have publication dates.",
            search_results=[SearchResultInput(url="https://example.org/date", published_at="Aug 22, 2024")],
        ), today=date(2024, 8, 23))
        row = result["sources"][0]
        self.assertEqual(row["published_at"], "2024-08-22")
        self.assertEqual(row["published_at_original"], "Aug 22, 2024")


class CanonicalDeduplicationTests(unittest.TestCase):
    def test_import_deduplicates_canonical_sources_and_keeps_original_passage_urls(self):
        payload = normalize_search_json('''[
          {"url":"HTTPS://OWASP.ORG:443/llmrisk/llm01?utm_source=one#top","title":"OWASP","passage":"First passage"},
          {"url":"https://owasp.org/llmrisk/llm01","title":"OWASP copy","passage":"Second passage"}
        ]''')
        self.assertEqual(len(payload["search_results"]), 1)
        self.assertEqual(len(payload["passages"]), 2)
        self.assertEqual(payload["search_results"][0]["url"], "HTTPS://OWASP.ORG:443/llmrisk/llm01?utm_source=one#top")
        self.assertEqual(payload["passages"][1]["source_url"], "https://owasp.org/llmrisk/llm01")

    def test_analysis_deduplicates_source_rows_but_keeps_provenance_and_status(self):
        first_url = "https://owasp.org/llmrisk/llm01?utm_source=one#top"
        second_url = "HTTPS://OWASP.ORG:443/llmrisk/llm01"
        result = analyze(AnalyzeRequest(
            claim="Prompt injection is a risk.",
            search_results=[
                SearchResultInput(url=first_url, title="OWASP original", provenance="provider", extraction_status="success"),
                SearchResultInput(url=second_url, title="OWASP duplicate", provenance="provider", extraction_status="failed"),
            ],
            passages=[EvidencePassageInput(source_url=second_url, text="Prompt injection is a risk.", provenance="provider")],
        ), today=date(2025, 1, 1))
        self.assertEqual(len(result["sources"]), 1)
        self.assertEqual(result["sources"][0]["url"], first_url)
        self.assertEqual(result["sources"][0]["provenance"], "provider")
        self.assertEqual(result["sources"][0]["extraction_status"], "success")

    def test_raw_content_import_is_retained_and_segmented(self):
        raw_content = "# Safety\n\nFirst full paragraph.\n\nSecond full paragraph."
        payload = normalize_search_json(json.dumps([{
            "url": "https://example.org/safety",
            "extraction_status": "success",
            "raw_content": raw_content,
        }]))
        self.assertEqual(len(payload["documents"]), 1)
        self.assertEqual(payload["documents"][0]["raw_content"], raw_content)
        self.assertEqual(len(payload["passages"]), 1)
        self.assertEqual(payload["passages"][0]["text"], "First full paragraph.\n\nSecond full paragraph.")
        self.assertEqual(payload["passages"][0]["locator"], "Safety")
        self.assertEqual(payload["passages"][0]["segment_index"], 1)

    def test_explicit_passage_is_unchanged_and_original_document_is_also_segmented(self):
        raw_content = "# Full source\n\nThe entire original document."
        payload = normalize_search_json(json.dumps([{
            "url": "https://example.org/safety",
            "passages": [{"text": "Hand-selected evidence.", "locator": "Chosen section"}],
            "raw_content": raw_content,
        }]))
        self.assertEqual(len(payload["passages"]), 2)
        self.assertEqual(payload["passages"][0]["text"], "Hand-selected evidence.")
        self.assertEqual(payload["passages"][0]["locator"], "Chosen section")
        self.assertEqual(payload["passages"][1]["text"], "The entire original document.")
        self.assertEqual(payload["passages"][1]["locator"], "Full source")
        self.assertEqual(payload["documents"][0]["raw_content"], raw_content)


if __name__ == "__main__":
    unittest.main()
