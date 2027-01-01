import asyncio
import os
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

from app.providers.produck import ProduckError, ProduckProvider


TOOL_SCHEMA = {
    "type": "object",
    "properties": {"code": {"type": "string", "minLength": 1}},
    "required": ["code"],
    "additionalProperties": False,
}


class FakeTool:
    def __init__(self, name):
        self.name = name
        self.input_schema = TOOL_SCHEMA


class FakeSession:
    def __init__(self, discovery=None, execution=None, failing_tool=None):
        self.discovery = discovery or {}
        self.execution = execution or {}
        self.failing_tool = failing_tool
        self.calls = []
        self.list_count = 0

    async def list_tools(self):
        self.list_count += 1
        return SimpleNamespace(tools=[FakeTool("search"), FakeTool("execute")])

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == self.failing_tool:
            return SimpleNamespace(is_error=True, structured_content={
                "result": None,
                "error": {"message": "credential diagnostic must not escape"},
            }, content=[])
        value = self.discovery if name == "search" else self.execution
        return SimpleNamespace(is_error=False, structured_content={
            "result": value,
            "error": None,
            "logs": [],
            "latency_ms": 1,
        }, content=[])


class ProduckProviderTests(unittest.IsolatedAsyncioTestCase):
    def make_discovery(self, auth_status="instant", connect_url=None):
        provider = {"id": "sample-search", "name": "Sample Search", "category": "Web search"}
        candidate = {
            "routeId": "discovered:post:/search-route",
            "method": "POST",
            "path": "/search-route",
            "summary": "Search pages",
            "auth_policy": "instant",
            "auth_status": auth_status,
            "requiredParams": [],
            "requestBody": {
                "type": "object",
                "required": ["query"],
                "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
            },
            "connect_url": connect_url,
        }
        return {"providers": [provider], "routesByProvider": [{"provider": provider, "candidates": [candidate]}]}

    def make_provider(self, session, key="test-key"):
        @asynccontextmanager
        async def session_factory(received_key):
            self.assertEqual(received_key, key)
            yield session
        return ProduckProvider(key, session_factory=session_factory)

    async def test_success_discovers_live_schema_executes_selected_route_and_normalizes_results(self):
        source_url = "https://research.example/article?ref=original#section"
        session = FakeSession(
            discovery=self.make_discovery(),
            execution={"route_id": "discovered:post:/search-route", "status": 200, "body": {
                "results": [{
                    "id": "result-1",
                    "url": source_url,
                    "title": "Research result",
                    "published_date": "2025-03-04",
                    "content": "# Evidence section\n\nRelevant evidence returned by the provider.",
                }],
            }},
        )
        provider = self.make_provider(session)

        result = await provider.research("research query")

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["provider"], "Sample Search")
        self.assertEqual(result["route"]["route_id"], "discovered:post:/search-route")
        self.assertEqual(result["search_results"][0]["url"], source_url)
        self.assertEqual(result["search_results"][0]["provider_name"], "Sample Search")
        self.assertEqual(result["search_results"][0]["published_at"], "2025-03-04")
        self.assertEqual(result["passages"][0]["locator"], "Evidence section")
        self.assertEqual(result["passages"][0]["extraction_status"], "partial")
        self.assertEqual(result["documents"][0]["raw_content"], "# Evidence section\n\nRelevant evidence returned by the provider.")
        self.assertEqual([call[0] for call in session.calls], ["search", "execute"])
        self.assertEqual(session.list_count, 2)
        self.assertTrue(session.calls[0][1]["code"].startswith("async () =>"))
        self.assertIn("discovered:post:/search-route", session.calls[1][1]["code"])
        self.assertIn('"query":"research query"', session.calls[1][1]["code"])

    async def test_connection_required_route_is_reported_without_execute_call(self):
        connect_url = "https://agentic.tryproduck.com/dashboard/connections/sample-search"
        session = FakeSession(discovery=self.make_discovery("connect_required", connect_url))
        result = await self.make_provider(session).research("search query")

        self.assertEqual(result["status"], "connection_required")
        self.assertEqual(result["connect_url"], connect_url)
        self.assertEqual([call[0] for call in session.calls], ["search"])
        self.assertEqual(result["search_results"], [])

    async def test_missing_environment_key_disables_provider(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(ProduckProvider.from_env())

    async def test_tool_errors_are_sanitized(self):
        session = FakeSession(discovery=self.make_discovery(), failing_tool="search")
        with self.assertRaises(ProduckError) as raised:
            await self.make_provider(session).research("search query")
        self.assertNotIn("credential diagnostic", str(raised.exception))
        self.assertEqual(str(raised.exception), "Produck route discovery or execution failed.")


if __name__ == "__main__":
    unittest.main()
