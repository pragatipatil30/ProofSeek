export function buildApiUrl(path, baseUrl = "") {
  const base = baseUrl.trim().replace(/\/+$/, "");
  const route = path.startsWith("/") ? path : `/${path}`;
  return `${base}${route}`;
}

export function apiUrl(path) {
  return buildApiUrl(path, import.meta.env?.VITE_API_BASE_URL || "");
}
