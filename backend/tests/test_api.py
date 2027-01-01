import json
import unittest
import httpx

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None


@unittest.skipIf(TestClient is None, "FastAPI and httpx are required for HTTP endpoint tests")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.main import app

        cls.client = TestClient(app)

    def test_health_endpoint_reports_provider_not_configured(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertEqual(response.json()["provider"], "not_configured")

    def test_cors_uses_only_configured_render_origin_when_deployed(self):
        from app.main import _allowed_origins
        from unittest.mock import patch

        with patch.dict("os.environ", {"FRONTEND_ORIGINS": "https://proofseek-ui.onrender.com/"}):
            self.assertEqual(_allowed_origins(), [
                "https://proofseek-ui.onrender.com",
            ])

    def test_cors_defaults_to_local_frontend_origins_when_not_configured(self):
        from app.main import _allowed_origins
        from unittest.mock import patch

        with patch.dict("os.environ", {"FRONTEND_ORIGINS": ""}):
            self.assertEqual(_allowed_origins(), [
                "http://localhost:5173",
                "http://127.0.0.1:5173",
            ])

    def test_search_endpoint_returns_503_without_api_key(self):
        from app.main import app
        from app.providers.base import UnconfiguredProvider

        original = app.state.provider_adapter
        app.state.provider_adapter = UnconfiguredProvider()
        try:
            response = self.client.post("/api/search", json={"query": "example"})
        finally:
            app.state.provider_adapter = original
        self.assertEqual(response.status_code, 503)
        self.assertIn("No search provider is configured", response.json()["detail"])

    def test_lifespan_configures_tavily_from_environment(self):
        import os
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app.main import app
        from app.providers.tavily import TavilyProvider

        original = app.state.provider_adapter
        try:
            with patch.dict(os.environ, {"TAVILY_API_KEY": "startup-test-key"}):
                with TestClient(app) as client:
                    self.assertEqual(client.get("/api/health").json()["provider"], "tavily")
                    self.assertIsInstance(app.state.provider_adapter, TavilyProvider)
        finally:
            app.state.provider_adapter = original

    def test_search_endpoint_returns_paired_normalized_results_and_passages(self):
        from app.main import app
        from app.providers.tavily import TavilyProvider

        def respond(request):
            if request.url.path == "/search":
                return httpx.Response(200, json={"results": [
                    {"id": "a", "title": "First", "url": "https://example.org/one", "content": "Snippet one", "published_date": "2025-01-02"},
                    {"id": "b", "title": "Second", "url": "https://example.org/two", "content": "Snippet two"},
                ]})
            self.assertEqual(request.url.path, "/extract")
            self.assertIn("https://example.org/one", json.loads(request.read())["urls"])
            return httpx.Response(200, json={"results": [
                {"url": "https://example.org/two", "raw_content": "Full passage two"},
                {"url": "https://example.org/one", "raw_content": "Full passage one"},
            ], "failed_results": []})

        original = app.state.provider_adapter
        app.state.provider_adapter = TavilyProvider("test-key", transport=httpx.MockTransport(respond))
        try:
            response = self.client.post("/api/search", json={"query": "example"})
        finally:
            app.state.provider_adapter = original

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["search_results"][0]["url"], "https://example.org/one")
        self.assertEqual(payload["search_results"][0]["published_at"], "2025-01-02")
        self.assertEqual(payload["search_results"][0]["extraction_status"], "success")
        self.assertEqual({doc["source_url"]: doc["raw_content"] for doc in payload["documents"]}, {
            "https://example.org/one": "Full passage one",
            "https://example.org/two": "Full passage two",
        })
        self.assertEqual({p["source_url"]: p["text"] for p in payload["passages"]}, {
            "https://example.org/one": "Full passage one",
            "https://example.org/two": "Full passage two",
        })
        self.assertEqual(payload["warnings"], [])

    def test_search_endpoint_reports_individual_extraction_failure(self):
        from app.main import app
        from app.providers.tavily import TavilyProvider

        def respond(request):
            if request.url.path == "/search":
                return httpx.Response(200, json={"results": [
                    {"url": "https://example.org/ok", "title": "OK"},
                    {"url": "https://example.org/fail", "title": "Fail"},
                ]})
            return httpx.Response(200, json={
                "results": [{"url": "https://example.org/ok", "raw_content": "Readable text"}],
                "failed_results": [{"url": "https://example.org/fail", "error": "blocked"}],
            })

        original = app.state.provider_adapter
        app.state.provider_adapter = TavilyProvider("test-key", transport=httpx.MockTransport(respond))
        try:
            response = self.client.post("/api/search", json={"query": "example"})
        finally:
            app.state.provider_adapter = original

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([item["extraction_status"] for item in payload["search_results"]], ["success", "failed"])
        self.assertEqual(len(payload["passages"]), 1)
        self.assertEqual(len(payload["warnings"]), 1)

    def test_search_endpoint_keeps_search_result_when_extract_batch_fails(self):
        from app.main import app
        from app.providers.tavily import TavilyProvider

        def respond(request):
            if request.url.path == "/search":
                return httpx.Response(200, json={"results": [{
                    "url": "https://example.org/retained",
                    "title": "Search result",
                    "published_date": "2025-01-01",
                }]})
            return httpx.Response(503, json={"error": "private provider diagnostic"})

        original = app.state.provider_adapter
        app.state.provider_adapter = TavilyProvider("test-key", transport=httpx.MockTransport(respond))
        try:
            response = self.client.post("/api/search", json={"query": "example"})
        finally:
            app.state.provider_adapter = original

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["search_results"][0]["url"], "https://example.org/retained")
        self.assertEqual(payload["search_results"][0]["published_at"], "2025-01-01")
        self.assertEqual(payload["search_results"][0]["extraction_status"], "failed")
        self.assertEqual(payload["documents"][0]["source_url"], "https://example.org/retained")
        self.assertEqual(payload["documents"][0]["provenance"], "provider")
        self.assertEqual(payload["documents"][0]["raw_content"], "")
        self.assertEqual(payload["warnings"], ["Could not extract page content from https://example.org/retained."])
        self.assertNotIn("private provider diagnostic", response.text)

    def test_produck_endpoint_returns_503_when_backend_key_is_missing(self):
        from app.main import app

        original = app.state.produck_provider
        app.state.produck_provider = None
        try:
            response = self.client.post("/api/produck/research", json={"query": "web research"})
        finally:
            app.state.produck_provider = original
        self.assertEqual(response.status_code, 503)
        self.assertIn("PRODUCK_API_KEY", response.json()["detail"])

    def test_produck_endpoint_returns_dynamic_provider_result(self):
        from app.main import app

        class FakeProduckProvider:
            async def research(self, query):
                return {"status": "success", "query": query, "provider": "Discovered provider", "search_results": [], "passages": [], "documents": [], "warnings": [], "independently_verified": False}

        original = app.state.produck_provider
        app.state.produck_provider = FakeProduckProvider()
        try:
            response = self.client.post("/api/produck/research", json={"query": "web research"})
        finally:
            app.state.produck_provider = original
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["provider"], "Discovered provider")
        self.assertFalse(response.json()["independently_verified"])

    def test_analyze_endpoint_keeps_claim_unverified(self):
        response = self.client.post("/api/analyze", json={
            "claim": "Applications should validate tool arguments.",
            "search_results": [{
                "title": "Security guide",
                "url": "https://example.org/security",
                "fetch_status": "success",
                "extraction_status": "success",
            }],
            "passages": [{
                "id": "p1",
                "source_url": "https://example.org/security",
                "text": "Validate tool arguments before calling an external tool.",
                "extraction_status": "success",
            }],
        })
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["claim_verified"])
        self.assertEqual(payload["claim_assessments"][0]["status"], "supported")
        self.assertEqual(payload["sources"][0]["url"], "https://example.org/security")

    def test_import_rejects_malformed_json_with_location(self):
        response = self.client.post("/api/import", json={"raw_json": '{"results": [}'})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Malformed JSON at line 1, column", response.json()["detail"])

    def test_import_rejects_missing_url(self):
        response = self.client.post("/api/import", json={"raw_json": '[{"title":"No URL"}]'})
        self.assertEqual(response.status_code, 422)
        self.assertIn("Result 1 is missing a valid URL", response.json()["detail"])

    def test_import_skips_empty_passage_without_inventing_success_status(self):
        response = self.client.post("/api/import", json={
            "raw_json": '[{"title":"Empty page","url":"https://example.org/empty","passages":["   "]}]'
        })
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["search_results"]), 1)
        self.assertEqual(payload["passages"], [])
        self.assertEqual(payload["search_results"][0]["fetch_status"], "not_attempted")
        self.assertEqual(payload["search_results"][0]["extraction_status"], "not_attempted")
        self.assertTrue(any("was empty" in warning for warning in payload["warnings"]))
        self.assertFalse(payload["independently_verified"])

    def test_import_preserves_multiple_sources_and_passage_metadata(self):
        response = self.client.post("/api/import", json={"raw_json": '''[
          {"title":"First original title","url":"https://example.org/one?ref=raw","published_at":"2024-03-02",
           "snippet":"Search snippet one","fetch_status":"success","extraction_status":"partial",
           "passages":[{"text":"First extracted passage.","location":"Section 2"}]},
          {"title":"Second title","url":"https://example.net/two","snippet":"Second snippet",
           "fetch_status":"error","extraction_status":"failed","passages":[{"text":"Second passage.","page":4}]}
        ]'''})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["search_results"]), 2)
        self.assertEqual(len(payload["passages"]), 2)
        first, second = payload["search_results"]
        self.assertEqual(first["title"], "First original title")
        self.assertEqual(first["url"], "https://example.org/one?ref=raw")
        self.assertEqual(first["published_at"], "2024-03-02")
        self.assertEqual(first["snippet"], "Search snippet one")
        self.assertEqual(first["fetch_status"], "success")
        self.assertEqual(first["extraction_status"], "partial")
        self.assertEqual(second["fetch_status"], "error")
        self.assertEqual(second["extraction_status"], "failed")
        self.assertEqual(payload["passages"][0]["text"], "First extracted passage.")
        self.assertEqual(payload["passages"][0]["locator"], "Section 2")
        self.assertEqual(payload["passages"][1]["locator"], "4")
        self.assertTrue(all(item["provenance"] == "external_json" for item in payload["search_results"] + payload["passages"]))
        self.assertFalse(payload["independently_verified"])

    def test_external_import_remains_unverified_after_analysis(self):
        imported = self.client.post("/api/import", json={
            "raw_json": '[{"url":"https://example.org/evidence","fetch_status":"success","extraction_status":"success","passages":[{"text":"Applications validate external tool arguments."}]}]'
        }).json()
        response = self.client.post("/api/analyze", json={
            "claim": "Applications validate external tool arguments.",
            "search_results": imported["search_results"],
            "passages": imported["passages"],
        })
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["claim_verified"])
        self.assertTrue(payload["external_data_notice"])
        self.assertEqual(payload["sources"][0]["provenance"], "external_json")


if __name__ == "__main__":
    unittest.main()
