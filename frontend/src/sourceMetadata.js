export function formatFreshness(freshness = {}) {
  const { status, age_days: ageDays } = freshness;
  if (status === "recent") return ageDays == null ? "Recent" : `Recent · ${ageDays} day${ageDays === 1 ? "" : "s"}`;
  if (status === "stale") return ageDays == null ? "Older" : `Older · ${ageDays} days`;
  if (status === "unknown") return "Unknown date";
  if (status === "invalid_date") return "Invalid date";
  if (status === "future_date") return "Future date";
  return status || "Unknown date";
}

export function formatOriginalDate(value) {
  if (value == null) return "Not supplied";
  if (!value.trim()) return "Blank value supplied";
  return value;
}
