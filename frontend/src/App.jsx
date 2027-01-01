import { useMemo, useState } from "react";
import { canonicalUrlIdentity } from "./urlIdentity";
import { providerResponseToCards, replaceProviderSearchSources } from "./sourceState";
import { groupSourcesByCanonicalUrl } from "./sourceGroups";
import { formatFreshness, formatOriginalDate } from "./sourceMetadata.js";
import { apiUrl } from "./api.js";
import { selectPassagesForAnalysis } from "./passageSelection.js";

const emptySource = () => ({
  id: crypto.randomUUID(),
  title: "",
  url: "",
  snippet: "",
  published_at: "",
  published_at_original: "",
  fetch_status: "not_attempted",
  extraction_status: "success",
  provenance: "manual",
  passage: "",
  locator: "",
  passage_id: "",
  segment_index: null,
});

const statusLabel = {
  supported: "Supported · lexical match",
  "partially supported": "Partially supported",
  unsupported: "Unsupported by supplied text",
  "insufficient evidence": "Insufficient evidence",
  "conflicting evidence": "Conflicting evidence detected",
};

function Icon({ name }) {
  const common = { width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true };
  if (name === "search") return <svg {...common}><circle cx="10.8" cy="10.8" r="6.8" /><path d="m16 16 4.5 4.5" /></svg>;
  if (name === "plus") return <svg {...common}><path d="M12 5v14M5 12h14" /></svg>;
  if (name === "arrow") return <svg {...common}><path d="M5 12h14M13 6l6 6-6 6" /></svg>;
  if (name === "link") return <svg {...common}><path d="M10 13a5 5 0 0 0 7.1 0l2-2A5 5 0 0 0 12 4l-1.1 1.1" /><path d="M14 11a5 5 0 0 0-7.1 0l-2 2A5 5 0 0 0 12 20l1.1-1.1" /></svg>;
  return <svg {...common}><path d="M12 3 21 19H3L12 3Z" /><path d="M12 9v4m0 3h.01" /></svg>;
}

function safeHost(url) {
  try { return new URL(url).hostname; } catch { return url || "Source URL"; }
}

function SourceCard({ source, groupedSources, index, onChange, onRemove, originalDocuments }) {
  const update = (key) => (event) => onChange(source.id, { ...source, [key]: event.target.value });
  const passages = groupedSources.filter((item) => item.passage.trim());
  return (
    <article className="source-card">
      <div className="source-card-head">
        <div className="source-number">{String(index + 1).padStart(2, "0")}</div>
        <div><strong>Source input</strong><span>{source.provenance === "external_json" ? "Externally supplied JSON · not independently verified" : source.provenance === "provider" ? `${source.provider_name || "Search provider"} result · review before analysis` : "Paste a search result and its extracted passage"}</span></div>
        <button className="text-button remove-button" type="button" onClick={() => onRemove(groupedSources.map((item) => item.id))} aria-label={`Remove source ${index + 1}`}>Remove</button>
      </div>
      <div className="source-fields">
        <label className="field"><span>Page title</span><input value={source.title} onChange={update("title")} placeholder="Article or page title" /></label>
        <label className="field"><span>Source URL</span><input type="url" value={source.url} onChange={update("url")} placeholder="https://example.org/page" /></label>
        <label className="field"><span>Publication date <em>optional</em></span><input type="text" value={source.published_at || ""} onChange={update("published_at")} placeholder="As supplied, e.g. YYYY-MM-DD" /></label>
        <label className="field"><span>Fetch status</span><select value={source.fetch_status} onChange={update("fetch_status")}><option value="not_attempted">Not attempted</option><option value="success">Success</option><option value="error">Error</option></select></label>
        <label className="field"><span>Extraction status</span><select value={source.extraction_status} onChange={update("extraction_status")}><option value="success">Success</option><option value="partial">Partial</option><option value="failed">Failed</option><option value="not_attempted">Not attempted</option></select></label>
        <label className="field field-wide"><span>Search result snippet <em>optional</em></span><textarea rows="2" value={source.snippet} onChange={update("snippet")} placeholder="Short result context, if available" /></label>
        {passages.length ? <div className="field field-wide grouped-passages"><span>Evidence passages ({passages.length})</span>{passages.map((passage, passageIndex) => <section className="grouped-passage" key={passage.id}>
          <header><strong>{passage.locator || `Passage ${passage.segment_index || passageIndex + 1}`}</strong><small>{passage.provenance} · extraction {passage.extraction_status}</small></header>
          <textarea aria-label={`Evidence passage ${passageIndex + 1}`} rows="5" value={passage.passage} onChange={(event) => onChange(passage.id, { ...passage, passage: event.target.value })} />
        </section>)}</div> : <>
          <label className="field field-wide"><span>Extracted passage</span><textarea rows="4" value={source.passage} onChange={update("passage")} placeholder="Paste the relevant passage from this source" /></label>
          <label className="field field-wide"><span>Passage location <em>optional</em></span><input value={source.locator} onChange={update("locator")} placeholder="Section heading, page number, or paragraph" /></label>
        </>}
      </div>
      {groupedSources.length > 1 && <details className="source-record-details"><summary>{groupedSources.length} records grouped by canonical URL</summary>{groupedSources.map((item) => <p key={item.id}><a href={item.url} target="_blank" rel="noreferrer">{item.url}</a><br />{item.provenance} · published {item.published_at || "unknown"} · fetch {item.fetch_status} · extraction {item.extraction_status}</p>)}</details>}
      {originalDocuments.map((document, documentIndex) => <details className="original-document" key={`${document.provenance}-${documentIndex}`}><summary>View original provider content · {document.provenance}</summary><pre>{document.raw_content}</pre></details>)}
    </article>
  );
}

function SourceLink({ source }) {
  const host = safeHost(source.url);
  return <a className="source-link" href={source.url} target="_blank" rel="noreferrer"><Icon name="link" /><span>{source.title || host}</span><small>{host}</small></a>;
}

function App() {
  const [query, setQuery] = useState("");
  const [claim, setClaim] = useState("");
  const [sources, setSources] = useState([]);
  const [sourceDocuments, setSourceDocuments] = useState([]);
  const [rawJson, setRawJson] = useState("");
  const [importMessage, setImportMessage] = useState("");
  const [importWarnings, setImportWarnings] = useState([]);
  const [importError, setImportError] = useState("");
  const [importing, setImporting] = useState(false);
  const [result, setResult] = useState(null);
  const [analysisSelection, setAnalysisSelection] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [searchSummary, setSearchSummary] = useState(null);
  const [produckSearching, setProduckSearching] = useState(false);
  const [produckError, setProduckError] = useState("");
  const [produckNotice, setProduckNotice] = useState(null);

  const passages = useMemo(() => sources.filter((source) => source.url.trim() && source.passage.trim()), [sources]);
  const updateSource = (id, next) => setSources((items) => items.map((item) => item.id === id ? next : item));
  const removeSource = (ids) => {
    const removedIds = new Set(Array.isArray(ids) ? ids : [ids]);
    const removed = sources.filter((item) => removedIds.has(item.id));
    setSources((items) => items.filter((item) => !removedIds.has(item.id)));
    setSourceDocuments((documents) => documents.filter((document) => !removed.some((item) =>
      item.provenance === document.provenance && canonicalUrlIdentity(item.url) === canonicalUrlIdentity(document.source_url))));
  };

  async function searchWeb() {
    const searchQuery = query.trim();
    if (!searchQuery) {
      setSearchError("Enter a query to search the web.");
      return;
    }

    setSearching(true);
    setSearchError("");
    setProduckError("");
    setSearchSummary(null);
    setProduckNotice(null);
    try {
      const response = await fetch(apiUrl("/api/search"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: searchQuery }),
      });
      const body = await response.json();
      if (!response.ok) {
        const detail = typeof body.detail === "string" ? body.detail : body.detail?.[0]?.msg;
        throw new Error(detail || "Web search failed.");
      }

      const cards = providerResponseToCards(body, "Tavily");
      const uniqueResultCount = new Set((body.search_results || []).map((source) => canonicalUrlIdentity(source.url))).size;

      setSources((current) => replaceProviderSearchSources(current, cards));
      setSourceDocuments((current) => [
        ...current.filter((document) => document.provenance !== "provider"),
        ...(body.documents || []),
      ]);
      setSearchSummary({
        query: body.query || searchQuery,
        resultCount: uniqueResultCount,
        passageCount: (body.passages || []).length,
        warnings: body.warnings || [],
      });
    } catch (err) {
      setSearchError(err.message || "Could not reach the ProofSeek backend.");
    } finally {
      setSearching(false);
    }
  }

  async function searchWithProduck() {
    const searchQuery = query.trim();
    if (!searchQuery) {
      setProduckError("Enter a query to search with Produck.");
      return;
    }
    setProduckSearching(true);
    setProduckError("");
    setSearchError("");
    setProduckNotice(null);
    setSearchSummary(null);
    try {
      const response = await fetch(apiUrl("/api/produck/research"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: searchQuery }),
      });
      const body = await response.json();
      if (!response.ok) {
        const detail = typeof body.detail === "string" ? body.detail : body.detail?.[0]?.msg;
        throw new Error(detail || "Produck research failed.");
      }

      if (body.status === "connection_required") {
        setProduckNotice({ ...body, routeCount: body.discovered_routes?.length || 0 });
        return;
      }
      if (body.status === "no_usable_route") {
        setProduckNotice({ ...body, routeCount: body.discovered_routes?.length || 0 });
        return;
      }

      const cards = providerResponseToCards(body, body.provider || "Produck");
      setSources((current) => replaceProviderSearchSources(current, cards));
      setSourceDocuments((current) => [
        ...current.filter((document) => document.provenance !== "provider"),
        ...(body.documents || []),
      ]);
      setProduckNotice({ ...body, routeCount: body.discovered_routes?.length || 0 });
    } catch (err) {
      setProduckError(err.message || "Could not reach Produck through the ProofSeek backend.");
    } finally {
      setProduckSearching(false);
    }
  }

  async function importJsonResults() {
    setImportError("");
    setImportMessage("");
    setImportWarnings([]);
    let parsed;
    try {
      parsed = JSON.parse(rawJson);
    } catch (err) {
      setImportError(`JSON syntax error: ${err.message}`);
      return;
    }
    const resultList = Array.isArray(parsed) ? parsed : parsed?.results ?? parsed?.search_results;
    if (!Array.isArray(resultList)) {
      setImportError("Use a JSON array of result objects or an object containing a ‘results’ array.");
      return;
    }

    setImporting(true);
    try {
      const response = await fetch(apiUrl("/api/import"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ raw_json: rawJson }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || "The JSON could not be imported.");

      const passagesByUrl = new Map();
      for (const passage of body.passages) {
        const identity = canonicalUrlIdentity(passage.source_url);
        const group = passagesByUrl.get(identity) || [];
        group.push(passage);
        passagesByUrl.set(identity, group);
      }
      const importedCards = body.search_results.flatMap((source) => {
        const matchingPassages = passagesByUrl.get(canonicalUrlIdentity(source.url)) || [];
        const makeCard = (passage) => ({
          id: crypto.randomUUID(),
          title: source.title || "",
          url: source.url,
          snippet: source.snippet || "",
          published_at: source.published_at || "",
          published_at_original: source.published_at_original ?? source.published_at ?? "",
          fetch_status: source.fetch_status,
          extraction_status: passage?.extraction_status || source.extraction_status,
          provenance: "external_json",
          passage: passage?.text || "",
          locator: passage?.locator || "",
          passage_id: passage?.id || "",
          segment_index: passage?.segment_index ?? null,
        });
        return matchingPassages.length ? matchingPassages.map(makeCard) : [makeCard(null)];
      });
      setSources((current) => [...current, ...importedCards]);
      setSourceDocuments((current) => [...current, ...(body.documents || [])]);
      setImportWarnings(body.warnings || []);
      setImportMessage(`Added ${body.search_results.length} source${body.search_results.length === 1 ? "" : "s"} and ${body.passages.length} passage${body.passages.length === 1 ? "" : "s"}. Review the imported fields and statuses before analysis.`);
    } catch (err) {
      setImportError(err.message || "Could not import these search results.");
    } finally {
      setImporting(false);
    }
  }

  async function submit(event) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setResult(null);
    setAnalysisSelection(null);
    try {
      const usable = sources.filter((source) => source.url.trim());
      const uniqueResults = new Map();
      for (const source of usable) {
        const identity = canonicalUrlIdentity(source.url);
        if (!uniqueResults.has(identity)) {
          uniqueResults.set(identity, {
            id: source.id,
            title: source.title.trim() || null,
            url: source.url,
            snippet: source.snippet.trim() || null,
            published_at: source.published_at || null,
            published_at_original: source.published_at_original ?? source.published_at ?? null,
            fetch_status: source.fetch_status,
            extraction_status: source.extraction_status,
            provenance: source.provenance || "manual",
            provider_name: source.provider_name || null,
          });
        }
      }
      const availablePassages = usable.filter((source) => source.passage.trim()).map((source, index) => ({
        id: source.passage_id || `passage-${index + 1}`, segment_index: source.segment_index ?? null,
        source_url: source.url, text: source.passage.trim(),
        locator: source.locator.trim() || null, extraction_status: source.extraction_status,
        provenance: source.provenance || "manual",
      }));
      const selection = selectPassagesForAnalysis(availablePassages, claim.trim());
      const payload = {
        query: query.trim() || null,
        claim: claim.trim(),
        search_results: [...uniqueResults.values()],
        documents: sourceDocuments.filter((document) => usable.some((source) =>
          canonicalUrlIdentity(source.url) === canonicalUrlIdentity(document.source_url))),
        passages: selection.passages,
      };
      const response = await fetch(apiUrl("/api/analyze"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail?.[0]?.msg || "Analysis request failed.");
      setAnalysisSelection(selection);
      setResult(body);
    } catch (err) {
      setError(err.message || "Could not reach the ProofSeek backend.");
    } finally {
      setLoading(false);
    }
  }

  const assessment = result?.claim_assessments?.[0];
  const documentsForGroup = (group) => {
    const identity = group.identity;
    return sourceDocuments.filter((item) => canonicalUrlIdentity(item.source_url) === identity);
  };
  const sourceGroups = groupSourcesByCanonicalUrl(sources);
  return (
    <div className="app-shell">
      <header className="topbar">
        <a className="brand" href="#top" aria-label="ProofSeek home"><span className="brand-mark"><Icon name="search" /></span><span className="brand-wordmark">Proof<span>Seek</span><small>Evidence research</small></span></a>
        <div className="topbar-right"><span className="theme-pill"><span className="status-dot" />RESEARCH WORKSPACE</span><span className="theme-text">Evidence in view. Confidence with context.</span></div>
      </header>
      <main id="top" className="page-wrap">
        <section className="hero">
          <div className="hero-copy"><div className="eyebrow"><span className="eyebrow-line" /> EVIDENCE-FIRST DISCOVERY</div><h1>Search with<br /><span>proof attached.</span></h1><p>Give agents the right page, the relevant passage, and a clear view of what the evidence actually supports.</p></div>
          <div className="hero-note"><div className="note-kicker">BUILT FOR AGENTS</div><p>Every source keeps its URL, extraction status, and passage context close to the claim.</p><div className="note-rule" /><span>01&nbsp; Find&nbsp;&nbsp; 02&nbsp; Extract&nbsp;&nbsp; 03&nbsp; Assess</span></div>
        </section>

        <section className="workspace-card" id="workspace">
          <div className="section-heading"><div><div className="eyebrow">01 / ANALYSIS INPUT</div><h2>What should the evidence answer?</h2></div><span className="input-badge">Tavily web search</span></div>
          <div className="provider-note"><Icon name="info" /><p>Search the web through the ProofSeek backend, then review the returned sources and passages before analysis. Provider credentials stay on the server.</p></div>
          <section className="json-import-panel" aria-labelledby="json-import-title">
            <div className="json-import-head"><div><div className="eyebrow">OPTIONAL · JSON IMPORT</div><h3 id="json-import-title">Bring in search results</h3><p>Paste a JSON array of results, or an object with a <code>results</code> array. Imported page content is untrusted and not independently verified.</p></div><span className="external-pill">EXTERNAL DATA</span></div>
            <label className="field" htmlFor="search-json"><span>Search result JSON</span><textarea id="search-json" rows="7" value={rawJson} onChange={(event) => setRawJson(event.target.value)} placeholder={'{\n  "results": [\n    {\n      "title": "…",\n      "url": "https://…",\n      "snippet": "…",\n      "fetch_status": "not_attempted",\n      "extraction_status": "not_attempted",\n      "passages": [{ "text": "…", "locator": "…" }]\n    }\n  ]\n}'} /></label>
            <div className="json-import-actions"><button className="button button-secondary" type="button" onClick={importJsonResults} disabled={importing || !rawJson.trim()}><Icon name="arrow" />{importing ? "Validating…" : "Validate and add sources"}</button><button className="text-button" type="button" onClick={() => { setRawJson(""); setImportError(""); setImportMessage(""); setImportWarnings([]); }}>Clear JSON</button></div>
            {importMessage && <div className="import-success" role="status"><strong>Import ready for review.</strong><span>{importMessage}</span><span>Statuses are preserved only when supplied. Review every source before analysis.</span></div>}
            {importError && <div className="error-banner import-error" role="alert"><Icon name="info" />{importError}</div>}
            {importWarnings.length > 0 && <ul className="import-warnings">{importWarnings.map((warning, index) => <li key={`${index}-${warning}`}>{warning}</li>)}</ul>}
            <details className="json-format-help"><summary>Show a format template</summary><p>Template only — replace it with actual result data. This example is not a search result.</p><pre>{`{
  "results": [
    {
      "title": "Page title",
      "url": "https://site.example/article",
      "snippet": "Search result summary",
      "published_at": "2025-01-31",
      "fetch_status": "not_attempted",
      "extraction_status": "not_attempted",
      "passages": [
        { "text": "Paste an extracted passage here", "locator": "Section heading" }
      ]
    }
  ]
}`}</pre></details>
          </section>
          <form onSubmit={submit}>
            <div className="web-search-field query-field">
              <label className="field" htmlFor="web-search-query"><span>Search the web</span><div className="input-with-icon"><Icon name="search" /><input id="web-search-query" value={query} onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); searchWeb(); } }} placeholder="What are you researching?" /></div></label>
              <div className="search-actions">
                <button className="button button-secondary" type="button" onClick={searchWeb} disabled={searching || produckSearching || !query.trim()}><Icon name="search" />{searching ? "Searching…" : "Search with Tavily"}</button>
                <button className="button button-primary" type="button" onClick={searchWithProduck} disabled={searching || produckSearching || !query.trim()}>{produckSearching ? "Finding routes…" : "Research with Produck"}<Icon name="arrow" /></button>
              </div>
            </div>
            {searchError && <div className="error-banner search-error" role="alert"><Icon name="info" />{searchError}</div>}
            {produckError && <div className="error-banner search-error" role="alert"><Icon name="info" />{produckError}</div>}
            {produckNotice && <div className="search-summary produck-summary" role="status">
              <strong>{produckNotice.status === "connection_required" ? "Produck provider connection required" : produckNotice.status === "success" ? "Produck research complete" : produckNotice.status === "no_results" ? "Produck search returned no sources" : "Produck route discovery"}</strong>
              {produckNotice.provider && produckNotice.route && (produckNotice.status === "connection_required" ? <span>Found {produckNotice.provider} · {produckNotice.route.method} {produckNotice.route.path} ({produckNotice.route.auth_status}). No provider request was made.</span> : <span>Ran {produckNotice.provider} · {produckNotice.route.method} {produckNotice.route.path} ({produckNotice.route.auth_status}). Returned {(produckNotice.search_results || []).length} source{(produckNotice.search_results || []).length === 1 ? "" : "s"} and {(produckNotice.passages || []).length} passage{(produckNotice.passages || []).length === 1 ? "" : "s"}.</span>)}
              {!produckNotice.provider && <span>Discovered {produckNotice.routeCount} routes. No provider call was made.</span>}
              {produckNotice.connect_url && <a href={produckNotice.connect_url} target="_blank" rel="noreferrer">Connect this provider in Produck</a>}
              {(produckNotice.warnings || []).map((warning, index) => <span className="search-warning" key={`${index}-${warning}`}>{warning}</span>)}
              {produckNotice.discovered_routes?.length > 0 && <details className="produck-routes"><summary>Discovered routes ({produckNotice.discovered_routes.length})</summary>{produckNotice.discovered_routes.slice(0, 12).map((route) => <span key={`${route.provider_id}-${route.route_id}`}>{route.provider_name} · {route.method} {route.path} · {route.auth_status}{route.required_params?.length ? ` · required: ${route.required_params.map((param) => param.name || param).join(", ")}` : " · no required parameters"}{route.connect_url ? <> · <a href={route.connect_url} target="_blank" rel="noreferrer">connect</a></> : null}</span>)}</details>}
            </div>}
            {searchSummary && <div className="search-summary" role="status"><strong>Search complete</strong><span>“{searchSummary.query}” returned {searchSummary.resultCount} source{searchSummary.resultCount === 1 ? "" : "s"} and {searchSummary.passageCount} extracted passage{searchSummary.passageCount === 1 ? "" : "s"}. Review the cards below, then analyze your claim.</span>{searchSummary.warnings.map((warning, index) => <span className="search-warning" key={`${index}-${warning}`}>{warning}</span>)}</div>}
            <label className="field claim-field"><span>Claim to assess</span><textarea required minLength="3" rows="3" value={claim} onChange={(event) => setClaim(event.target.value)} placeholder="Enter one factual claim to compare with the supplied passages" /></label>
            <div className="sources-heading"><div><div className="eyebrow">02 / SOURCE MATERIAL</div><h2>Results and passages</h2><p>Add real source metadata and extracted text. Empty input stays empty.</p></div><button className="button button-secondary" type="button" onClick={() => setSources((items) => [...items, emptySource()])}><Icon name="plus" /> Add source</button></div>
            <div className="source-list">{sources.length === 0 ? <div className="empty-sources"><span className="empty-icon"><Icon name="link" /></span><strong>No sources added yet</strong><p>Paste a search result URL and the passage you want to assess.</p></div> : sourceGroups.map((group, index) => <SourceCard key={group.identity} source={group.sources[0]} groupedSources={group.sources} index={index} onChange={updateSource} onRemove={removeSource} originalDocuments={documentsForGroup(group)} />)}</div>
            <div className="form-footer"><span>{passages.length} passage{passages.length === 1 ? "" : "s"} ready for lexical comparison</span><button className="button button-primary" type="submit" disabled={loading || !claim.trim()}>{loading ? "Analyzing…" : "Analyze evidence"}<Icon name="arrow" /></button></div>
          </form>
          {error && <div className="error-banner" role="alert"><Icon name="info" /> {error}</div>}
        </section>

        {result && <section className="results-section" aria-live="polite">
          <div className="results-title"><div><div className="eyebrow">03 / EVIDENCE REVIEW</div><h2>What the supplied text shows</h2></div><span className="not-verified">Not a verification</span></div>
          {result.assessment_notice && <p className="assessment-notice">{result.assessment_notice}</p>}
          {result.external_data_notice && <p className="external-result-notice">Includes externally supplied JSON. It has not been independently verified.</p>}
          {analysisSelection && <p className="analysis-selection-summary" role="status">Analysis used {analysisSelection.selectedCount} of {analysisSelection.availableCount} available passages.{analysisSelection.selectedCount < analysisSelection.availableCount ? ` ${analysisSelection.availableCount - analysisSelection.selectedCount} were not included; selection prioritized lexical overlap and spread passages across canonical source URLs.` : " All available passages were included."}</p>}
          {assessment && <article className={`assessment-card status-${assessment.status.replaceAll(" ", "-")}`}><div className="assessment-top"><div><span className="eyebrow">CLAIM SUPPORT TRIAGE</span><h3>{assessment.claim}</h3></div><span className="status-pill">{statusLabel[assessment.status] || assessment.status}</span></div><p className="assessment-rationale">{assessment.rationale}</p>{assessment.numeric_consistency?.status === "conflicting" && <div className="numeric-warning" role="alert"><strong>Conflicting evidence detected</strong>{assessment.numeric_consistency.conflicts.map((conflict, index) => <p key={`${conflict.passage_id}-${index}`}>Claim value: <b>{conflict.claim_value}</b>; evidence value: <b>{conflict.evidence_value}</b>. <a href={`#evidence-${encodeURIComponent(conflict.passage_id)}`}>View relevant passage{conflict.locator ? ` (${conflict.locator})` : ""}</a></p>)}</div>}{assessment.numeric_consistency?.status === "not_established" && <p className="numeric-note" role="status">{assessment.numeric_consistency.message}</p>}{assessment.numeric_consistency?.status === "consistent" && <p className="numeric-note" role="status">{assessment.numeric_consistency.message}</p>}<div className="score-track"><span style={{ width: `${Math.round((assessment.match_ratio || 0) * 100)}%` }} /></div><div className="score-caption"><span>Lexical term coverage</span><strong>{Math.round((assessment.match_ratio || 0) * 100)}%</strong></div>{assessment.evidence?.length > 0 ? <div className="matched-evidence"><h4>Passages with matching terms</h4>{assessment.evidence.map((item) => <blockquote id={`evidence-${encodeURIComponent(item.passage_id)}`} key={item.passage_id}><p>“{item.excerpt}”</p><SourceLink source={{ url: item.source_url, title: sources.find((source) => source.url === item.source_url)?.title }} /><small>{item.locator || "Location not supplied"} · {Math.round(item.match_ratio * 100)}% lexical match</small></blockquote>)}</div> : <div className="no-evidence"><Icon name="info" /> No matching passage was returned for this assessment.</div>}</article>}
          <div className="warning-grid"><article className="warning-card"><div className="warning-heading"><span className="warning-icon"><Icon name="info" /></span><div><span className="eyebrow">CONTENT SAFETY</span><h3>Prompt-injection signals</h3></div></div>{result.prompt_injection_warnings?.length ? result.prompt_injection_warnings.map((warning) => <div className="warning-item" key={warning.passage_id}><strong>{warning.indicators.join(" · ")}</strong><p>{warning.message}</p><SourceLink source={{ url: warning.source_url, title: sources.find((source) => source.url === warning.source_url)?.title }} /></div>) : <p className="quiet-state">No configured heuristic matched the supplied passages. This is not a security guarantee.</p>}</article>
            <article className="warning-card"><div className="warning-heading"><span className="fresh-icon"><Icon name="search" /></span><div><span className="eyebrow">SOURCE CONTEXT</span><h3>Freshness & extraction</h3></div></div>{result.sources?.length ? result.sources.map((source) => <div className="source-status-row" key={source.url}>
              <SourceLink source={source} />
              <div className="source-status-pills">
                <span className={`mini-pill ${source.fetch_status}`}>Fetch: {source.fetch_status.replaceAll("_", " ")}</span>
                <span className={`mini-pill ${source.extraction_status}`}>Extract: {source.extraction_status.replaceAll("_", " ")}</span>
                <span className={`mini-pill freshness-${source.freshness.status}`}>Date: {formatFreshness(source.freshness)}</span>
              </div>
              <div className="source-metadata">
                <span>Provenance: <strong>{source.provenance.replaceAll("_", " ")}</strong></span>
                <span>Published date supplied: <code>{formatOriginalDate(source.published_at_original)}</code></span>
                {source.published_at && source.published_at !== source.published_at_original && <span>Normalized date: <code>{source.published_at}</code></span>}
              </div>
              {source.freshness.warning && <p className="freshness-warning">{source.freshness.warning}</p>}
            </div>) : <p className="quiet-state">No source metadata was supplied.</p>}</article></div>
        </section>}
        <footer className="page-footer"><span>ProofSeek</span><span>Evidence in view. Confidence with context.</span></footer>
      </main>
    </div>
  );
}

export default App;
