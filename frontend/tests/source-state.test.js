import test from "node:test";
import assert from "node:assert/strict";

import { replaceProviderSearchSources } from "../src/sourceState.js";
import { canonicalUrlIdentity } from "../src/urlIdentity.js";
import { groupSourcesByCanonicalUrl } from "../src/sourceGroups.js";
import { formatFreshness, formatOriginalDate } from "../src/sourceMetadata.js";
import { buildApiUrl } from "../src/api.js";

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
