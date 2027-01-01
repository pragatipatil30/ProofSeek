import { canonicalUrlIdentity } from "./urlIdentity.js";

export function replaceProviderSearchSources(currentSources, latestSearchSources) {
  return [...currentSources.filter((source) => source.provenance !== "provider"), ...latestSearchSources];
}


export function providerResponseToCards(body, providerName) {
  const passagesByUrl = new Map();
  for (const passage of body.passages || []) {
    const identity = canonicalUrlIdentity(passage.source_url);
    const group = passagesByUrl.get(identity) || [];
    group.push(passage);
    passagesByUrl.set(identity, group);
  }

  const uniqueResults = new Map();
  for (const source of body.search_results || []) {
    const identity = canonicalUrlIdentity(source.url);
    if (!uniqueResults.has(identity)) uniqueResults.set(identity, source);
  }

  return [...uniqueResults.values()].flatMap((source, sourceIndex) => {
    const sourcePassages = passagesByUrl.get(canonicalUrlIdentity(source.url)) || [];
    const makeCard = (passage, passageIndex = 0) => ({
      id: `${providerName || "provider"}-${source.id || sourceIndex}-${passage?.id || passageIndex}`,
      title: source.title || "",
      url: source.url,
      snippet: source.snippet || "",
      published_at: source.published_at || "",
      published_at_original: source.published_at_original ?? source.published_at ?? "",
      fetch_status: source.fetch_status || "not_attempted",
      extraction_status: passage?.extraction_status || source.extraction_status || "not_attempted",
      provenance: source.provenance || "provider",
      provider_name: source.provider_name || providerName || "Search provider",
      passage: passage?.text || "",
      locator: passage?.locator || "",
      passage_id: passage?.id || "",
      segment_index: passage?.segment_index ?? null,
    });
    return sourcePassages.length ? sourcePassages.map(makeCard) : [makeCard(null)];
  });
}
