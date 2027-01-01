export function replaceProviderSearchSources(currentSources, latestSearchSources) {
  return [...currentSources.filter((source) => source.provenance !== "provider"), ...latestSearchSources];
}
