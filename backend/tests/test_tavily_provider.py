import json
import os
import unittest
from unittest.mock import patch

import httpx

from app.providers.base import ProviderNotConfiguredError
from app.providers.tavily import ProviderRequestError, TavilyProvider


class TavilyProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_sends_expected_request_and_maps_fields(self):
        def respond(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/search")
            self.assertEqual(request.headers["Authorization"], "Bearer test-key")
            self.assertEqual(json.loads(request.read()), {
                "query": "claim query", "search_depth": "basic", "max_results": 10,
                "include_published_date": True,
            })
            return httpx.Response(200, json={"results": [{
                "id": "t-1", "title": "Guide", "url": "https://example.org/guide",
                "content": "Search snippet", "published_date": "2025-02-01", "score": 0.9,
            }]})

        provider = TavilyProvider("test-key", transport=httpx.MockTransport(respond))
        results = await provider.search("claim query")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].url, "https://example.org/guide")
        self.assertEqual(results[0].snippet, "Search snippet")
        self.assertEqual(results[0].published_at, "2025-02-01")
        self.assertEqual(results[0].provenance, "provider")

    async def test_search_deduplicates_canonical_url_variants(self):
        def respond(request):
            return httpx.Response(200, json={"results": [
                {"url": "https://owasp.org/llmrisk/llm01?utm_source=one#intro", "title": "OWASP"},
                {"url": "HTTPS://OWASP.ORG:443/llmrisk/llm01", "title": "OWASP duplicate"},
                {"url": "https://owasp.org/llmrisk/llm01?lang=fr", "title": "Different query"},
                {"url": "https://owasp.org/llmrisk/llm01/", "title": "Different path"},
            ]})

        provider = TavilyProvider("test-key", transport=httpx.MockTransport(respond))
        results = await provider.search("OWASP")
        self.assertEqual([result.url for result in results], [
            "https://owasp.org/llmrisk/llm01?utm_source=one#intro",
            "https://owasp.org/llmrisk/llm01?lang=fr",
            "https://owasp.org/llmrisk/llm01/",
        ])

    async def test_extract_pairs_content_by_url_across_batches(self):
        requested_batches = []

        def respond(request):
            batch = request.read().decode()
            requested_batches.append(batch)
            if len(requested_batches) == 1:
                return httpx.Response(200, json={"results": [
                    {"url": "https://example.org/2", "raw_content": "two"},
                    {"url": "https://example.org/1", "raw_content": "one"},
                ]})
            return httpx.Response(200, json={"results": [
                {"url": "https://example.org/21", "raw_content": "twenty-one"},
            ]})

        urls = [f"https://example.org/{i}" for i in range(1, 22)]
        provider = TavilyProvider("test-key", transport=httpx.MockTransport(respond))
        documents = await provider.extract(urls)
        self.assertEqual(len(requested_batches), 2)
        self.assertEqual(len(documents), 21)
        available = {document.source_url: document.raw_content for document in documents if document.extraction_status == "success"}
        self.assertEqual(available, {
            "https://example.org/1": "one",
            "https://example.org/2": "two",
            "https://example.org/21": "twenty-one",
        })
        self.assertTrue(all(document.extraction_status == "failed" for document in documents if document.source_url not in available))
        self.assertEqual({passage.source_url: passage.text for document in documents for passage in document.passages}, {
            "https://example.org/1": "one",
            "https://example.org/2": "two",
            "https://example.org/21": "twenty-one",
        })

    async def test_extract_pairs_canonical_url_variant_and_preserves_requested_url(self):
        requested_url = "https://example.org/guide?lang=en"
        returned_url = "HTTPS://EXAMPLE.ORG:443/guide?lang=en&utm_source=tavily#section"
        provider = TavilyProvider("test-key", transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
            "results": [{"url": returned_url, "raw_content": "Original page passage."}],
        })))
        documents = await provider.extract([requested_url, "https://example.org/guide?lang=en#other"])

        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0].source_url, requested_url)
        self.assertEqual(documents[0].raw_content, "Original page passage.")
        self.assertEqual(documents[0].passages[0].source_url, requested_url)
        self.assertEqual(documents[0].passages[0].provenance, "provider")

    async def test_extract_marks_missing_result_and_http_failure_without_losing_other_batches(self):
        batches = 0

        def respond(request):
            nonlocal batches
            batches += 1
            if batches == 2:
                return httpx.Response(503, json={"error": "private provider response details"})
            requested = json.loads(request.read())["urls"]
            return httpx.Response(200, json={"results": [
                {"url": requested[0], "raw_content": "Available content."},
            ]})

        urls = [f"https://example.org/page-{index}" for index in range(21)]
        provider = TavilyProvider("test-key", transport=httpx.MockTransport(respond))
        documents = await provider.extract(urls)
        by_url = {document.source_url: document for document in documents}

        self.assertEqual(len(documents), 21)
        self.assertEqual(by_url[urls[0]].extraction_status, "success")
        self.assertEqual(by_url[urls[1]].extraction_status, "failed")
        self.assertEqual(by_url[urls[19]].extraction_status, "failed")
        self.assertEqual(by_url[urls[20]].extraction_status, "failed")
        self.assertEqual(by_url[urls[20]].raw_content, "")

    async def test_extract_timeout_marks_only_timed_out_batch_failed(self):
        batches = 0

        def respond(request):
            nonlocal batches
            batches += 1
            if batches == 2:
                raise httpx.ReadTimeout("timeout with private data", request=request)
            requested = json.loads(request.read())["urls"]
            return httpx.Response(200, json={"results": [
                {"url": requested[0], "raw_content": "Available content."},
            ]})

        urls = [f"https://example.org/timeout-{index}" for index in range(21)]
        provider = TavilyProvider("test-key", transport=httpx.MockTransport(respond))
        documents = await provider.extract(urls)
        by_url = {document.source_url: document for document in documents}
        self.assertEqual(by_url[urls[0]].extraction_status, "success")
        self.assertEqual(by_url[urls[20]].extraction_status, "failed")

    async def test_extract_segments_full_content_without_truncation(self):
        raw_content = "# OWASP\n\n" + " ".join(f"Paragraph sentence {index} preserves every word." for index in range(900))
        provider = TavilyProvider("test-key", transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
            "results": [{"url": "https://example.org/owasp", "raw_content": raw_content}],
        })))
        documents = await provider.extract(["https://example.org/owasp"])
        self.assertEqual(len(documents), 1)
        document = documents[0]
        self.assertEqual(document.raw_content, raw_content)
        self.assertGreater(len(document.passages), 1)
        self.assertTrue(all(passage.source_url == document.source_url for passage in document.passages))
        self.assertTrue(all(passage.provenance == "provider" and passage.extraction_status == "success" for passage in document.passages))
        body_content = raw_content.split("\n\n", 1)[1]
        self.assertEqual("".join("".join(passage.text.split()) for passage in document.passages), "".join(body_content.split()))
        self.assertTrue(all(passage.locator == "OWASP" for passage in document.passages))
        self.assertEqual([passage.segment_index for passage in document.passages], list(range(1, len(document.passages) + 1)))

    async def test_search_http_error_and_timeout_are_safe(self):
        failed = TavilyProvider("test-key", transport=httpx.MockTransport(lambda request: httpx.Response(429)))
        with self.assertRaisesRegex(ProviderRequestError, "HTTP 429"):
            await failed.search("query")

        def timeout(request):
            raise httpx.ReadTimeout("timed out", request=request)

        timed_out = TavilyProvider("test-key", transport=httpx.MockTransport(timeout))
        with self.assertRaisesRegex(ProviderRequestError, "timed out"):
            await timed_out.search("query")

    async def test_authentication_errors_do_not_include_key_or_response_body(self):
        api_key = "private-test-key"
        provider = TavilyProvider(api_key, transport=httpx.MockTransport(lambda request: httpx.Response(
            401, json={"error": f"invalid credential {api_key}"},
        )))
        with self.assertRaises(ProviderRequestError) as caught:
            await provider.search("query")
        self.assertEqual(str(caught.exception), "Tavily search request failed with HTTP 401.")
        self.assertNotIn(api_key, str(caught.exception))

    async def test_missing_key_is_not_configured_and_invalid_environment_is_ignored(self):
        with patch.dict(os.environ, {"TAVILY_API_KEY": "  "}):
            self.assertIsNone(TavilyProvider.from_env())
        with self.assertRaises(ProviderNotConfiguredError):
            TavilyProvider("")


if __name__ == "__main__":
    unittest.main()
