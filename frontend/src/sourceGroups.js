import { canonicalUrlIdentity } from "./urlIdentity.js";

export function groupSourcesByCanonicalUrl(sources) {
  const groups = new Map();
  for (const source of sources) {
    const identity = canonicalUrlIdentity(source.url);
    const group = groups.get(identity) || { identity, sources: [] };
    group.sources.push(source);
    groups.set(identity, group);
  }
  return [...groups.values()];
}
