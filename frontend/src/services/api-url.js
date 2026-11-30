// Cookies are site-bound: localhost and 127.0.0.1 must not be mixed.
// Preserve remote API deployments and only align local development hosts.
export function resolveApiBaseUrl(configured, location) {
  const url = new URL(configured || "http://localhost:8000", location.origin);
  const loopback = new Set(["localhost", "127.0.0.1", "[::1]"]);
  if (loopback.has(url.hostname) && loopback.has(location.hostname)) {
    url.hostname = location.hostname;
  }
  return url.toString().replace(/\/$/, "");
}
