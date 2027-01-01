from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.analyzer import analyze
from app.importer import ImportValidationError, normalize_search_json
from app.models import AnalyzeRequest, ExtractedDocumentInput, JsonImportRequest, ProduckResearchRequest, SearchRequest
from app.providers.base import ProviderNotConfiguredError, UnconfiguredProvider
from app.providers.tavily import ProviderRequestError, TavilyProvider
from app.providers.produck import ProduckError, ProduckProvider
from app.url_identity import canonical_url_identity


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.provider_adapter = TavilyProvider.from_env() or UnconfiguredProvider()
    application.state.produck_provider = ProduckProvider.from_env()
    yield

app = FastAPI(
    title="ProofSeek API",
    description="Evidence-first search analysis for AI agents.",
    version="0.1.0",
    lifespan=lifespan,
)
app.state.provider_adapter = UnconfiguredProvider()
app.state.produck_provider = None


def _allowed_origins() -> list[str]:
    configured = os.getenv("FRONTEND_ORIGINS", "")
    extra_origins = [origin.strip().rstrip("/") for origin in configured.split(",") if origin.strip()]
    local_origins = [] if extra_origins else [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    return list(dict.fromkeys([*local_origins, *extra_origins]))


app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.get("/api/health")
def health() -> dict:
    configured = isinstance(app.state.provider_adapter, TavilyProvider)
    return {"status": "ok", "service": "proofseek-api", "provider": "tavily" if configured else "not_configured"}


@app.post("/api/search")
async def search_web(payload: SearchRequest) -> dict:
    provider = app.state.provider_adapter
    try:
        raw_search_results = list(await provider.search(payload.query.strip()))
        search_results = []
        seen_identities = set()
        for source in raw_search_results:
            identity = canonical_url_identity(source.url)
            if identity not in seen_identities:
                seen_identities.add(identity)
                search_results.append(source)
        extracted_pages = list(await provider.extract([result.url for result in search_results]))
    except ProviderNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ProviderRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    documents = [
        ExtractedDocumentInput(
            source_url=page.source_url,
            raw_content=page.raw_content,
            extraction_status=page.extraction_status,
            provenance="provider",
        )
        for page in extracted_pages
    ]
    passages = [passage for page in extracted_pages for passage in page.passages]
    document_statuses = {canonical_url_identity(page.source_url): page.extraction_status for page in extracted_pages}
    passage_urls = {canonical_url_identity(passage.source_url) for passage in passages}
    normalized_results = []
    warnings = []
    for result in search_results:
        identity = canonical_url_identity(result.url)
        if identity in document_statuses and document_statuses[identity] == "success":
            extraction_status = "success"
            if identity not in passage_urls:
                warnings.append(f"Page content was extracted from {result.url}, but no focused passage could be produced.")
        else:
            extraction_status = "failed"
            warnings.append(f"Could not extract page content from {result.url}.")
        normalized_results.append(result.model_copy(update={"extraction_status": extraction_status}))

    return {
        "query": payload.query.strip(),
        "search_results": [result.model_dump(mode="json") for result in normalized_results],
        "documents": [document.model_dump(mode="json") for document in documents],
        "passages": [passage.model_dump(mode="json") for passage in passages],
        "warnings": warnings,
        "independently_verified": False,
    }


@app.post("/api/produck/research")
async def produck_research(payload: ProduckResearchRequest) -> dict:
    provider = app.state.produck_provider
    if provider is None:
        raise HTTPException(status_code=503, detail="Produck is not configured. Set PRODUCK_API_KEY in the backend environment.")
    try:
        return await provider.research(payload.query.strip())
    except ProduckError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/analyze")
def analyze_evidence(payload: AnalyzeRequest) -> dict:
    return analyze(payload)


@app.post("/api/import")
def import_search_json(payload: JsonImportRequest) -> dict:
    try:
        return normalize_search_json(payload.raw_json)
    except ImportValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
