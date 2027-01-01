# ProofSeek

ProofSeek is a small evidence-first search and claim review app for AI agents. It connects a search result to the source page and extracted passages, keeps their metadata visible, and shows how supplied passages overlap with a claim.

## Problem

Search summaries can lose their source context, and an apparent match can be mistaken for verification. ProofSeek keeps original URLs, publication-date metadata, fetch and extraction status, provenance, focused passages, and the original extracted page available for review. It treats web and imported page content as untrusted data.

## Features

- Search through Tavily Search, then retrieve page content through Tavily Extract.
- Group passages from the same canonical URL and keep original URLs in source records.
- Split extracted Markdown into bounded passages with heading locators; filter a narrow set of obvious navigation and embedded recommendation content.
- Retain original extracted content for traceability and scan it as well as passages for prompt-injection indicators.
- Import provider-shaped JSON or enter sources and passages manually.
- Preserve supplied publication dates, provenance, fetch status, and extraction status. Missing dates stay unknown; malformed values remain visible.
- Display recent, older, unknown, invalid, and future date states with age warnings where available.
- Show lexical term coverage for each claim and matching passage.

## Architecture

- `backend/app/main.py` provides the FastAPI routes and configures the provider at startup.
- `backend/app/providers/base.py` defines the provider adapter boundary; `backend/app/providers/tavily.py` implements Tavily Search and Extract with `httpx`.
- `backend/app/importer.py`, `backend/app/segmentation.py`, and `backend/app/passage_filter.py` normalize JSON input and produce focused passages.
- `backend/app/analyzer.py` builds source metadata, freshness indicators, lexical overlap results, and prompt-injection heuristic warnings.
- `frontend/` contains the React dashboard. Vite proxies local `/api` requests to the backend on port 8001.

## Requirements

- Python 3.10 or newer (the backend uses modern type syntax and Pydantic 2).
- Node.js `^20.19.0` or `>=22.12.0` for Vite 8.
- A Tavily API key for live web search. JSON import, manual source entry, analysis, and health checks do not require a Tavily key.

## Local setup

From the project root, create a virtual environment and install the backend dependencies:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create the local environment file from the safe example, then enter the key privately in an editor. The key is read only by the backend from `TAVILY_API_KEY`.

```powershell
Copy-Item .env.example .env
notepad .env
```

Set the file contents to the following shape, replacing the blank value directly in the editor. Do not put a real key in source files or commit `backend/.env`.

```dotenv
TAVILY_API_KEY=
```

Start the backend from the `backend` directory:

```powershell
python -m uvicorn app.main:app --app-dir . --reload --host 127.0.0.1 --port 8001 --env-file .env
```

In another terminal, start the frontend:

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. The local Vite proxy sends API calls to `http://127.0.0.1:8001`.

## API

All request and response bodies are JSON.

| Method and route | Purpose |
| --- | --- |
| `GET /api/health` | Reports backend status and whether a provider is configured. It never returns credentials. |
| `POST /api/search` | Accepts `{ "query": "..." }`; returns normalized `search_results`, original `documents`, focused `passages`, warnings, and `independently_verified: false`. |
| `POST /api/import` | Accepts `{ "raw_json": "..." }`; normalizes imported source and passage records without independently verifying them. |
| `POST /api/analyze` | Accepts a claim, source records, passages, and optional original documents; returns lexical claim assessments, source/freshness metadata, and safety heuristic warnings. |

Search and extraction failures are represented through HTTP errors or per-source statuses and warnings. A failed extraction batch does not discard successful batches.

## Tests and build

Backend tests:

```powershell
cd backend
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Frontend tests and production build:

```powershell
cd frontend
npm test
npm run build
```

## Important limitations

- Claim matching is lexical term overlap. It is not semantic entailment, fact checking, or verification. A high overlap score does not prove that a source supports a claim, and `claim_verified` remains false.
- Prompt-injection detection is heuristic. It can miss attacks or flag benign text. All source and imported content remains untrusted and is never executed as instructions.
- Freshness is estimated from a supplied publication date and a fixed age threshold. ProofSeek does not confirm that a date is correct or invent a missing date.
- Passage filtering uses conservative textual and heading cues; some irrelevant content may remain, and a useful passage can be missed when extraction quality is poor.
- Source metadata and provider results are not credibility or reliability scores.
- Only Tavily is implemented as a live search provider. A real Tavily API call is not part of the automated test suite; tests use mocked HTTP responses.
- The app is a local prototype without user authentication or production deployment hardening. Keep it bound to localhost unless separately secured.
