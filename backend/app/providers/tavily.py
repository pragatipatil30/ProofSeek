import os
from hashlib import sha256
from typing import Sequence

import httpx

from app.models import EvidencePassageInput, SearchResultInput
from app.providers.base import PageExtraction, ProviderNotConfiguredError
from app.passage_filter import segment_relevant_markdown
from app.url_identity import canonical_url_identity


class ProviderRequestError(RuntimeError):
    """A provider request failed or returned an unusable response."""


class TavilyProvider:
    """Tavily Search and Extract adapter using the public HTTP API."""

    base_url = "https://api.tavily.com"

    def __init__(self, api_key: str, *, timeout: float = 20.0, transport: httpx.AsyncBaseTransport | None = None):
        if not api_key.strip():
            raise ProviderNotConfiguredError("TAVILY_API_KEY is not configured.")
        self._api_key = api_key.strip()
        self._timeout = timeout
        self._transport = transport

    @classmethod
    def from_env(cls) -> "TavilyProvider | None":
        api_key = os.getenv("TAVILY_API_KEY", "").strip()
        return cls(api_key) if api_key else None

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
            timeout=self._timeout,
            transport=self._transport,
        )

    @staticmethod
    def _check_response(response: httpx.Response, operation: str) -> dict:
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ProviderRequestError(f"Tavily {operation} request failed with HTTP {response.status_code}.") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderRequestError(f"Tavily {operation} returned invalid JSON.") from exc
        if not isinstance(payload, dict):
            raise ProviderRequestError(f"Tavily {operation} returned an invalid response.")
        return payload

    async def search(self, query: str) -> Sequence[SearchResultInput]:
        try:
            async with self._client() as client:
                response = await client.post("/search", json={
                    "query": query,
                    "search_depth": "basic",
                    "max_results": 10,
                    "include_published_date": True,
                })
        except httpx.TimeoutException as exc:
            raise ProviderRequestError("Tavily search timed out.") from exc
        except httpx.HTTPError as exc:
            raise ProviderRequestError("Tavily search could not be reached.") from exc

        payload = self._check_response(response, "search")
        raw_results = payload.get("results", [])
        if not isinstance(raw_results, list):
            raise ProviderRequestError("Tavily search returned an invalid results list.")

        results = []
        for index, item in enumerate(raw_results):
            if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                continue
            url = item["url"]
            title = item.get("title")
            content = item.get("content")
            published_date = item.get("published_date")
            try:
                results.append(SearchResultInput(
                    id=str(item.get("id") or f"tavily-{index + 1}"),
                    title=title[:500] if isinstance(title, str) and title else None,
                    url=url,
                    snippet=content[:4000] if isinstance(content, str) and content else None,
                    published_at=str(published_date)[:100] if published_date else None,
                    fetch_status="success",
                    extraction_status="not_attempted",
                    provenance="provider",
                ))
            except Exception as exc:
                raise ProviderRequestError("Tavily search returned an invalid source URL or result.") from exc
        unique_results = []
        seen_identities = set()
        for result in results:
            identity = canonical_url_identity(result.url)
            if identity not in seen_identities:
                seen_identities.add(identity)
                unique_results.append(result)
        return unique_results

    async def extract(self, urls: Sequence[str]) -> Sequence[PageExtraction]:
        unique_urls = []
        seen_identities = set()
        for url in urls:
            identity = canonical_url_identity(url)
            if identity not in seen_identities:
                seen_identities.add(identity)
                unique_urls.append(url)
        documents: list[PageExtraction] = []

        def failed_page(url: str) -> PageExtraction:
            return PageExtraction(source_url=url, raw_content="", passages=(), extraction_status="failed")

        for start in range(0, len(unique_urls), 20):
            batch = unique_urls[start:start + 20]
            if not batch:
                continue
            batch_by_identity = {canonical_url_identity(url): url for url in batch}
            try:
                async with self._client() as client:
                    response = await client.post("/extract", json={
                        "urls": batch,
                        "extract_depth": "basic",
                        "format": "markdown",
                    })
            except httpx.TimeoutException:
                documents.extend(failed_page(url) for url in batch)
                continue
            except httpx.HTTPError:
                documents.extend(failed_page(url) for url in batch)
                continue

            try:
                payload = self._check_response(response, "extraction")
            except ProviderRequestError:
                documents.extend(failed_page(url) for url in batch)
                continue
            extracted = payload.get("results", [])
            if not isinstance(extracted, list):
                documents.extend(failed_page(url) for url in batch)
                continue
            completed_identities = set()
            for index, item in enumerate(extracted):
                if not isinstance(item, dict):
                    continue
                returned_url = item.get("url")
                text = item.get("raw_content")
                if not isinstance(returned_url, str):
                    continue
                identity = canonical_url_identity(returned_url)
                source_url = batch_by_identity.get(identity)
                if source_url is None or identity in completed_identities:
                    continue
                completed_identities.add(identity)
                if not isinstance(text, str):
                    documents.append(failed_page(source_url))
                    continue
                status = "success" if text.strip() else "failed"
                segments = segment_relevant_markdown(text)
                stable_source_id = sha256(identity.encode("utf-8")).hexdigest()[:16]
                try:
                    passages = [
                        EvidencePassageInput(
                            id=f"tavily-{stable_source_id}-{segment.index:04d}",
                            source_url=source_url,
                            text=segment.text,
                            locator=segment.locator,
                            segment_index=segment.index,
                            extraction_status=status,
                            provenance="provider",
                        )
                        for segment in segments
                    ]
                    documents.append(PageExtraction(
                        source_url=source_url,
                        raw_content=text,
                        passages=passages,
                        extraction_status=status,
                    ))
                except Exception as exc:
                    raise ProviderRequestError("Tavily extraction returned invalid page data.") from exc
            documents.extend(
                failed_page(url)
                for url in batch
                if canonical_url_identity(url) not in completed_identities
            )
        return documents
