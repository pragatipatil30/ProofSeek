from dataclasses import dataclass
from typing import Protocol, Sequence

from app.models import EvidencePassageInput, SearchResultInput


@dataclass(frozen=True)
class PageExtraction:
    source_url: str
    raw_content: str
    passages: Sequence[EvidencePassageInput]
    extraction_status: str = "success"


class ProviderAdapter(Protocol):
    """Replaceable boundary for future search and extraction providers."""

    async def search(self, query: str) -> Sequence[SearchResultInput]:
        """Return provider search results without changing their source URLs."""
        ...

    async def extract(self, urls: Sequence[str]) -> Sequence[PageExtraction]:
        """Return original extracted documents and their focused passages."""
        ...


class ProviderNotConfiguredError(RuntimeError):
    pass


class UnconfiguredProvider:
    """Explicit no-op adapter; never fabricates provider results."""

    async def search(self, query: str) -> Sequence[SearchResultInput]:
        raise ProviderNotConfiguredError("No search provider is configured.")

    async def extract(self, urls: Sequence[str]) -> Sequence[PageExtraction]:
        raise ProviderNotConfiguredError("No extraction provider is configured.")
