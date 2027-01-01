const trackingParameters = new Set([
  "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
  "gclid", "dclid", "fbclid", "msclkid", "mc_cid", "mc_eid",
]);

export function canonicalUrlIdentity(value) {
  try {
    const url = new URL(value);
    url.hash = "";
    const keptParameters = [...url.searchParams].filter(([key]) => !trackingParameters.has(key.toLowerCase()));
    url.search = new URLSearchParams(keptParameters).toString();
    return url.toString();
  } catch {
    return value;
  }
}
