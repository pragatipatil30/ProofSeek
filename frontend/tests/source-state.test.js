import test from "node:test";
import assert from "node:assert/strict";

import { providerResponseToCards, replaceProviderSearchSources } from "../src/sourceState.js";
import { canonicalUrlIdentity } from "../src/urlIdentity.js";
import { groupSourcesByCanonicalUrl } from "../src/sourceGroups.js";
import { formatFreshness, formatOriginalDate } from "../src/sourceMetadata.js";
import { buildApiUrl } from "../src/api.js";
import { selectPassagesForAnalysis } from "../src/passageSelection.js";

test("a fresh provider search replaces only prior provider cards", () => {
  const manual = { id: "manual", provenance: "manual" };
  const imported = { id: "imported", provenance: "external_json" };
  const previousProvider = { id: "old-search", provenance: "provider" };
  const freshProvider = { id: "new-search", provenance: "provider" };
  assert.deepEqual(
    replaceProviderSearchSources([manual, previousProvider, imported], [freshProvider]),
    [manual, imported, freshProvider],
  );
});

test("canonical identity removes fragments and allowlisted tracking only", () => {
  assert.equal(
    canonicalUrlIdentity("HTTPS://OWASP.ORG:443/llmrisk/llm01?utm_source=search&lang=en#section"),
    canonicalUrlIdentity("https://owasp.org/llmrisk/llm01?lang=en&utm_campaign=copy"),
  );
  assert.notEqual(
    canonicalUrlIdentity("https://owasp.org/llmrisk/llm01?lang=en"),
    canonicalUrlIdentity("https://owasp.org/llmrisk/llm01?lang=fr"),
  );
  assert.notEqual(
    canonicalUrlIdentity("https://owasp.org/llmrisk/llm01"),
    canonicalUrlIdentity("https://owasp.org/llmrisk/llm01/"),
  );
  assert.notEqual(
    canonicalUrlIdentity("https://owasp.org/llmrisk/llm01"),
    canonicalUrlIdentity("https://owasp.org/llmrisk/llm02"),
  );
});

test("passages sharing a canonical URL are grouped into one source card with original records kept", () => {
  const first = { id: "one", url: "https://mend.io/owasp?utm_source=search#risk", provenance: "provider", passage: "Risk details" };
  const second = { id: "two", url: "https://MEND.IO/owasp", provenance: "provider", passage: "Mitigation details" };
  const third = { id: "three", url: "https://mend.io/other", provenance: "provider", passage: "Other page" };
  const groups = groupSourcesByCanonicalUrl([first, second, third]);

  assert.equal(groups.length, 2);
  assert.deepEqual(groups[0].sources, [first, second]);
  assert.deepEqual(groups[1].sources, [third]);
  assert.equal(groups[0].sources[0].url, first.url);
  assert.equal(groups[0].sources[1].url, second.url);
});

test("freshness labels distinguish recent, older, unknown, invalid, and future dates", () => {
  assert.equal(formatFreshness({ status: "recent", age_days: 1 }), "Recent · 1 day");
  assert.equal(formatFreshness({ status: "stale", age_days: 366 }), "Older · 366 days");
  assert.equal(formatFreshness({ status: "unknown", age_days: null }), "Unknown date");
  assert.equal(formatFreshness({ status: "invalid_date", age_days: null }), "Invalid date");
  assert.equal(formatFreshness({ status: "future_date", age_days: -2 }), "Future date");
});

test("original publication metadata distinguishes missing, blank, and supplied values", () => {
  assert.equal(formatOriginalDate(null), "Not supplied");
  assert.equal(formatOriginalDate("   "), "Blank value supplied");
  assert.equal(formatOriginalDate("sometime in spring"), "sometime in spring");
});

test("API URLs use the configured production backend and stay relative for the Vite proxy", () => {
  assert.equal(buildApiUrl("/api/search"), "/api/search");
  assert.equal(buildApiUrl("api/analyze", "https://proofseek-api.onrender.com/"), "https://proofseek-api.onrender.com/api/analyze");
});

test("analysis selection leaves exactly 200 passages intact", () => {
  const passages = Array.from({ length: 200 }, (_, index) => ({
    id: `passage-${index}`,
    source_url: `https://example.org/source-${index % 10}`,
    text: index === 199 ? "The claim's distinctive evidence." : `Evidence passage ${index}`,
    locator: `Section ${index}`,
  }));
  const selection = selectPassagesForAnalysis(passages, "distinctive evidence");

  assert.equal(selection.availableCount, 200);
  assert.equal(selection.selectedCount, 200);
  assert.deepEqual(selection.passages, passages);
});

test("analysis selection caps 201 passages and retains a distinct canonical source", () => {
  const repeated = Array.from({ length: 200 }, (_, index) => ({
    id: `repeat-${index}`,
    source_url: `https://example.org/shared?utm_source=${index}#section-${index}`,
    text: `General passage ${index}`,
    locator: `Shared section ${index}`,
  }));
  const distinct = {
    id: "distinct-source",
    source_url: "https://other.example.org/unique",
    text: "Distinctive claim evidence.",
    locator: "Unique section",
  };
  const selection = selectPassagesForAnalysis([...repeated, distinct], "distinctive claim evidence");

  assert.equal(selection.availableCount, 201);
  assert.equal(selection.selectedCount, 200);
  assert.ok(selection.passages.some((passage) => passage.id === "distinct-source"));
  assert.equal(selection.passages.filter((passage) => passage.source_url.includes("shared")).length, 199);
  assert.equal(selection.passages.find((passage) => passage.id === "distinct-source").locator, "Unique section");
});

test("analysis selection caps 365 passages and distributes selections across duplicate URL groups", () => {
  const passages = Array.from({ length: 365 }, (_, index) => {
    const source = index % 10;
    return {
      id: `passage-${index}`,
      source_url: `https://example.org/source-${source}?utm_source=${index}#section-${index}`,
      text: index % 17 === 0 ? "Claim-specific relevant evidence." : `General evidence passage ${index}`,
      locator: `Section ${index}`,
    };
  });
  const selection = selectPassagesForAnalysis(passages, "claim-specific relevant evidence");
  const perSource = new Map();
  const originalById = new Map(passages.map((passage) => [passage.id, passage]));

  for (const passage of selection.passages) {
    const canonicalSource = passage.source_url.split("?")[0];
    perSource.set(canonicalSource, (perSource.get(canonicalSource) || 0) + 1);
    assert.deepEqual(passage, originalById.get(passage.id));
  }
  assert.equal(selection.availableCount, 365);
  assert.equal(selection.selectedCount, 200);
  assert.equal(perSource.size, 10);
  assert.ok([...perSource.values()].every((count) => count === 20));
});


test("Produck search responses become provider source cards with original URLs and passage metadata", () => {
  const originalUrl = "https://example.org/research?ref=produck#section";
  const cards = providerResponseToCards({
    search_results: [{
      id: "provider-item-1",
      title: "Research source",
      url: originalUrl,
      published_at: "2025-03-04",
      published_at_original: "Mar 4, 2025",
      fetch_status: "success",
      extraction_status: "partial",
      provenance: "provider",
      provider_name: "Tavily",
    }],
    passages: [{
      id: "provider-item-1-passage-1",
      source_url: originalUrl,
      text: "Returned provider passage.",
      locator: "Evidence section",
      segment_index: 1,
      extraction_status: "partial",
      provenance: "provider",
    }],
  }, "Tavily");

  assert.equal(cards.length, 1);
  assert.equal(cards[0].url, originalUrl);
  assert.equal(cards[0].provider_name, "Tavily");
  assert.equal(cards[0].passage_id, "provider-item-1-passage-1");
  assert.equal(cards[0].locator, "Evidence section");
  assert.equal(cards[0].published_at_original, "Mar 4, 2025");
  assert.equal(cards[0].extraction_status, "partial");
});
