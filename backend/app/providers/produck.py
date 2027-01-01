"""Dynamic Produck MCP adapter for read-only web research workflows."""
from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.models import EvidencePassageInput, ExtractedDocumentInput, SearchResultInput
from app.passage_filter import segment_relevant_markdown
from app.url_identity import canonical_url_identity

PRODUCK_MCP_URL = "https://agentic.tryproduck.com/mcp"
MCP_TIMEOUT_SECONDS = 60.0


class ProduckError(RuntimeError):
    """Sanitized Produck integration failure."""


@asynccontextmanager
async def _open_session(api_key: str) -> AsyncIterator[ClientSession]:
    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=MCP_TIMEOUT_SECONDS,
    ) as http_client:
        async with streamable_http_client(PRODUCK_MCP_URL, http_client=http_client) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                yield session


def _safe_connect_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname:
            return value
    except ValueError:
        pass
    return None


def _schema_for_tool(tool: Any) -> dict[str, Any]:
    schema = getattr(tool, "input_schema", None)
    return schema if isinstance(schema, dict) else {}


def _tool_data(result: Any) -> Any:
    payload = getattr(result, "structured_content", None)
    if payload is None:
        texts = [getattr(item, "text", "") for item in getattr(result, "content", [])]
        text = "\n".join(value for value in texts if value)
        try:
            payload = json.loads(text)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ProduckError("Produck returned an unreadable tool result.") from exc

    if isinstance(payload, dict) and "result" in payload and (
        "error" in payload or "latency_ms" in payload or "logs" in payload
    ):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("code") == "service_not_connected":
            return {"_produck_error": "service_not_connected", "connect_url": _safe_connect_url(error.get("connect_url"))}
        if error:
            raise ProduckError("Produck route discovery or execution failed.")
        payload = payload.get("result")
    if bool(getattr(result, "is_error", False)):
        if isinstance(payload, dict) and payload.get("code") == "service_not_connected":
            return {"_produck_error": "service_not_connected", "connect_url": _safe_connect_url(payload.get("connect_url"))}
        raise ProduckError("Produck returned a tool error.")
    return payload


def _schema_properties(schema: Any) -> tuple[dict[str, Any], set[str]]:
    """Flatten only the documented JSON Schema property containers we inspect."""
    properties: dict[str, Any] = {}
    required: set[str] = set()
    if not isinstance(schema, dict):
        return properties, required
    properties.update(schema.get("properties") or {})
    required.update(value for value in schema.get("required", []) if isinstance(value, str))
    for branch in schema.get("allOf", []) or []:
        branch_properties, branch_required = _schema_properties(branch)
        properties.update(branch_properties)
        required.update(branch_required)
    return properties, required


def _route_call_arguments(route: dict[str, Any], query: str) -> dict[str, Any] | None:
    method = str(route.get("method", "")).upper()
    body_schema = route.get("request_body_schema", route.get("requestBody"))
    properties, required = _schema_properties(body_schema)
    query_name = next((name for name in ("query", "q") if name in properties), None)
    if method == "POST" and query_name:
        if not required.issubset({query_name, "limit"}):
            return None
        body: dict[str, Any] = {query_name: query}
        limit_schema = properties.get("limit")
        if isinstance(limit_schema, dict) and limit_schema.get("type") == "integer":
            body["limit"] = 5
        return {"body": body}

    if method == "GET":
        required_params = route.get("required_params", route.get("requiredParams")) or []
        if not required_params:
            return None
        params: dict[str, Any] = {}
        for parameter in required_params:
            if not isinstance(parameter, dict) or parameter.get("in") != "query":
                return None
            name = parameter.get("name")
            if name not in {"query", "q"}:
                return None
            params[name] = query
        if params:
            return {"query": params}
    return None


def _search_routes(discovery: Any) -> list[dict[str, Any]]:
    routes: list[dict[str, Any]] = []
    if not isinstance(discovery, dict):
        return routes
    for group in discovery.get("routesByProvider", []):
        if not isinstance(group, dict):
            continue
        provider = group.get("provider") or {}
        for candidate in group.get("candidates", []):
            if not isinstance(candidate, dict):
                continue
            routes.append({
                "provider_id": provider.get("id"),
                "provider_name": provider.get("name"),
                "route_id": candidate.get("routeId"),
                "method": candidate.get("method"),
                "path": candidate.get("path"),
                "summary": candidate.get("summary"),
                "auth_status": candidate.get("auth_status", "unknown"),
                "auth_policy": candidate.get("auth_policy"),
                "required_params": candidate.get("requiredParams") or [],
                "request_body_schema": candidate.get("requestBody"),
                "connect_url": _safe_connect_url(candidate.get("connect_url")),
            })
    return routes


def _choose_search_route(routes: list[dict[str, Any]], query: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    blocked = None
    for route in routes:
        if str(route.get("method", "")).upper() not in {"GET", "POST"}:
            continue
        description = f"{route.get('summary') or ''} {route.get('path') or ''}".casefold()
        if "search" not in description:
            continue
        args = _route_call_arguments(route, query)
        if args is None:
            continue
        route["call_arguments"] = args
        if route.get("auth_status") in {"public", "ready", "instant"}:
            return route, None
        if route.get("auth_status") == "connect_required" and blocked is None:
            blocked = route
    return None, blocked


def _provider_call_body(execution: Any) -> tuple[int | None, Any, dict[str, Any] | None]:
    if isinstance(execution, dict) and execution.get("_produck_error") == "service_not_connected":
        return None, None, execution
    if not isinstance(execution, dict):
        return None, execution, None
    route_error = execution.get("error")
    if isinstance(route_error, dict) and route_error.get("code") == "service_not_connected":
        return None, None, {"_produck_error": "service_not_connected", "connect_url": _safe_connect_url(route_error.get("connect_url"))}
    status = execution.get("status")
    return status if isinstance(status, int) else None, execution.get("body"), None


def _entries_from_result(body: Any) -> list[dict[str, Any]]:
    if isinstance(body, list):
        return [item for item in body if isinstance(item, dict)]
    if not isinstance(body, dict):
        return []
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    for container, key in (
        (body, "results"), (body, "web"), (body, "items"), (body, "organic"),
        (body, "sources"), (data, "web"), (data, "results"), (data, "items"),
    ):
        value = container.get(key) if isinstance(container, dict) else None
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _first_text(item: dict[str, Any], *names: str) -> str | None:
    for name in names:
        value = item.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _first_original_text(item: dict[str, Any], *names: str) -> str | None:
    for name in names:
        value = item.get(name)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _normalize_provider_results(
    provider_id: str,
    provider_name: str,
    body: Any,
) -> tuple[list[SearchResultInput], list[EvidencePassageInput], list[ExtractedDocumentInput], list[str]]:
    search_results: list[SearchResultInput] = []
    passages: list[EvidencePassageInput] = []
    documents: list[ExtractedDocumentInput] = []
    warnings: list[str] = []
    seen_urls: set[str] = set()

    for index, item in enumerate(_entries_from_result(body), start=1):
        url = _first_original_text(item, "url", "link", "href", "source_url")
        if not url:
            warnings.append("Produck returned a search item without a source URL; that item was omitted.")
            continue
        identity = canonical_url_identity(url)
        if identity in seen_urls:
            continue
        seen_urls.add(identity)

        title = _first_text(item, "title", "name")
        supplied_text = _first_original_text(item, "raw_content", "markdown", "content", "text", "snippet", "description")
        snippet = _first_text(item, "snippet", "description", "content", "text")
        published = _first_text(item, "published_date", "publishedDate", "published_at", "date")
        source_id = _first_text(item, "id") or f"produck-{provider_id}-{index}"
        extraction_status = "partial" if supplied_text else "not_attempted"

        try:
            source = SearchResultInput(
                id=source_id,
                title=title,
                url=url,
                snippet=snippet[:4000] if snippet else None,
                published_at=published,
                published_at_original=published,
                fetch_status="success",
                extraction_status=extraction_status,
                provenance="provider",
                provider_name=provider_name,
            )
        except Exception:
            warnings.append("Produck returned an item with invalid source metadata; that item was omitted.")
            continue
        search_results.append(source)

        if not supplied_text:
            continue
        documents.append(ExtractedDocumentInput(
            id=f"{source_id}-original",
            source_url=url,
            raw_content=supplied_text,
            extraction_status="partial",
            provenance="provider",
        ))
        for segment in segment_relevant_markdown(supplied_text):
            try:
                passages.append(EvidencePassageInput(
                    id=f"{source_id}-passage-{segment.index}",
                    source_url=url,
                    text=segment.text,
                    locator=segment.locator,
                    segment_index=segment.index,
                    extraction_status="partial",
                    provenance="provider",
                ))
            except Exception:
                warnings.append(f"A returned passage for {url} exceeded ProofSeek's supported format and was omitted.")

    if not search_results:
        warnings.append("Produck completed route execution but returned no usable source URLs.")
    return search_results, passages, documents, warnings


class ProduckProvider:
    def __init__(self, api_key: str, *, session_factory=_open_session):
        self._api_key = api_key
        self._session_factory = session_factory

    @classmethod
    def from_env(cls) -> ProduckProvider | None:
        api_key = os.getenv("PRODUCK_API_KEY", "").strip()
        return cls(api_key) if api_key else None

    async def _call_tool(self, session: ClientSession, name: str, code: str) -> Any:
        listed = await session.list_tools()
        tool = next((item for item in listed.tools if item.name == name), None)
        if tool is None:
            raise ProduckError(f"Produck MCP does not expose the required {name} tool.")
        schema = _schema_for_tool(tool)
        code_schema = (schema.get("properties") or {}).get("code")
        if (
            not isinstance(code_schema, dict)
            or code_schema.get("type") != "string"
            or "code" not in (schema.get("required") or [])
        ):
            raise ProduckError(f"Produck {name} tool schema is not compatible with Code Mode.")
        result = await session.call_tool(name, {"code": code})
        return _tool_data(result)

    @staticmethod
    def _discovery_code(query: str) -> str:
        task = json.dumps(query + " web search webpage extraction research evidence", ensure_ascii=True)
        route_task = json.dumps(query + " web search routes, webpage extraction, page content, evidence sources", ensure_ascii=True)
        return f"""async () => {{
  const providerResult = await produck.search({task}, {{ limit: 10 }});
  const providers = (providerResult.providers || []).filter((provider) =>
    /web|research|extract|reader|page|article|reference/i.test(`${{provider.name || ""}} ${{provider.category || ""}} ${{provider.capability_description || ""}}`)
  ).slice(0, 8);
  const routesByProvider = await Promise.all(providers.map(async (provider) => {{
    const found = await produck.search({route_task}, {{ provider: provider.id, limit: 10 }});
    const candidates = (found.candidates || []).filter((route) =>
      /search|extract|scrape|read|content|research/i.test(`${{route.summary || ""}} ${{route.path || ""}}`)
    ).slice(0, 6);
    const details = await Promise.all(candidates.map(async (route) => {{
      const detail = await produck.getRoute(route.routeId);
      return {{
        routeId: route.routeId, method: route.method, path: route.path,
        summary: route.summary, auth_policy: route.auth_policy,
        auth_status: route.auth_status, connect_url: route.connect_url || detail.connect_url || null,
        requiredParams: detail.card?.requiredParams || [],
        requestBody: detail.card?.requestBody || null
      }};
    }}));
    return {{ provider, candidates: details }};
  }}));
  return {{ providers, routesByProvider }};
}}"""

    @staticmethod
    def _execution_code(route: dict[str, Any]) -> str:
        request: dict[str, Any] = {"route_id": route["route_id"]}
        request.update(route["call_arguments"])
        return "async () => await produck.call(" + json.dumps(request, ensure_ascii=True, separators=(",", ":")) + ")"

    async def research(self, query: str) -> dict[str, Any]:
        try:
            async with self._session_factory(self._api_key) as session:
                discovery = await self._call_tool(session, "search", self._discovery_code(query))
                if not isinstance(discovery, dict):
                    raise ProduckError("Produck returned an invalid route discovery response.")
                routes = _search_routes(discovery)
                selected, blocked = _choose_search_route(routes, query)
                visible_routes = [{key: value for key, value in route.items() if key != "call_arguments"} for route in routes]
                if selected is None:
                    if blocked:
                        return {
                            "status": "connection_required", "query": query,
                            "provider": blocked.get("provider_name"), "provider_id": blocked.get("provider_id"),
                            "route": {key: value for key, value in blocked.items() if key != "call_arguments"},
                            "connect_url": blocked.get("connect_url"), "discovered_routes": visible_routes,
                            "search_results": [], "passages": [], "documents": [],
                            "warnings": ["Produck found a relevant route, but this provider requires connection before it can be called."],
                            "independently_verified": False,
                        }
                    return {
                        "status": "no_usable_route", "query": query, "discovered_routes": visible_routes,
                        "search_results": [], "passages": [], "documents": [],
                        "warnings": ["Produck did not return a callable web search route with a schema-supported query parameter."],
                        "independently_verified": False,
                    }

                execution = await self._call_tool(session, "execute", self._execution_code(selected))
                status, body, connection_error = _provider_call_body(execution)
                if connection_error:
                    return {
                        "status": "connection_required", "query": query,
                        "provider": selected.get("provider_name"), "provider_id": selected.get("provider_id"),
                        "route": {key: value for key, value in selected.items() if key != "call_arguments"},
                        "connect_url": connection_error.get("connect_url"), "discovered_routes": visible_routes,
                        "search_results": [], "passages": [], "documents": [],
                        "warnings": ["Produck reports that this provider needs connection before execution."],
                        "independently_verified": False,
                    }
                if status is not None and not 200 <= status < 300:
                    raise ProduckError(f"Produck provider route failed with HTTP {status}.")
                results, passages, documents, warnings = _normalize_provider_results(
                    str(selected.get("provider_id") or "provider"),
                    str(selected.get("provider_name") or "Search provider"),
                    body,
                )
                return {
                    "status": "success" if results else "no_results", "query": query,
                    "provider": selected.get("provider_name"), "provider_id": selected.get("provider_id"),
                    "route": {key: value for key, value in selected.items() if key != "call_arguments"},
                    "discovered_routes": visible_routes,
                    "search_results": [item.model_dump(mode="json") for item in results],
                    "passages": [item.model_dump(mode="json") for item in passages],
                    "documents": [item.model_dump(mode="json") for item in documents],
                    "warnings": warnings, "independently_verified": False,
                }
        except ProduckError:
            raise
        except Exception as exc:
            raise ProduckError("Produck MCP request failed. Check the server connection and provider configuration.") from None
