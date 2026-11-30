import axios from "axios";
import { resolveApiBaseUrl } from "./api-url";
const client = axios.create({
  baseURL: resolveApiBaseUrl(import.meta.env.VITE_API_BASE_URL, window.location),
  timeout: 240000,
  withCredentials: true,
});
let csrfToken = null;
client.interceptors.request.use((config) => {
  if (csrfToken && !["get", "head", "options"].includes(config.method)) config.headers["X-CSRF-Token"] = csrfToken;
  return config;
});
client.interceptors.response.use(
  (r) => r,
  (e) => {
    if (e.response?.status === 401 && e.response?.data?.code === "github_session_expired") {
      csrfToken = null;
      window.dispatchEvent(new Event("github-session-expired"));
    }
    const detail = e.response?.data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((v) => v.msg).join("; ")
          : "Can't connect to the review service. Please try again.";
    return Promise.reject(new Error(displayMessage(message)));
  },
);
const data = (request) => request.then((r) => r.data);
export const api = {
  authSession: () => data(client.get("/api/auth/session")).then((state) => { csrfToken = state.csrf_token || null; return state; }),
  connectGitHub: (token) => data(client.post("/api/auth/token", {token})).then((state) => { csrfToken = state.csrf_token || null; return state; }),
  logout: () => data(client.post("/api/auth/logout")).then((result) => { csrfToken = null; return result; }),
  stats: () => data(client.get("/api/dashboard/stats")),
  activity: () => data(client.get("/api/dashboard/activity")),
  reviews: (params = {}) => data(client.get("/api/reviews", { params })),
  review: (id) => data(client.get(`/api/reviews/${id}`)),
  deleteReview: (id) => data(client.delete(`/api/reviews/${id}`)),
  reviewCode: (body) => data(client.post("/api/review/code", body)),
  reviewPR: (body) => data(client.post("/api/review/github", body)),
  startCodeReview: (body) => data(client.post("/api/review/code/jobs", body)),
  startPRReview: (body) => data(client.post("/api/review/github/jobs", body)),
  workflow: (id) => data(client.get(`/api/reviews/${id}/workflow`)),
  reviewFiles: (id) => data(client.get(`/api/reviews/${id}/files`)),
  chat: (body) => data(client.post("/api/assistant/chat", body)),
  tests: (body) => data(client.post("/api/assistant/generate-tests", body)),
  status: () => data(client.get("/api/settings/status")),
  startFix: (reviewId) => data(client.post(`/api/reviews/${reviewId}/fix`)),
  fixForReview: (reviewId) => data(client.get(`/api/reviews/${reviewId}/fix`)),
  fix: (id) => data(client.get(`/api/fixes/${id}`)),
  decideFix: (id, body) => data(client.post(`/api/fixes/${id}/decision`, body)),
  mergePreview: (id) => data(client.get(`/api/fixes/${id}/merge-preview`)),
  retryFix: (id) => data(client.post(`/api/fixes/${id}/retry`)),
  selectFixes: (id, body) => data(client.post(`/api/fixes/${id}/selection`, body)),
  githubReview: (id) => data(client.get(`/api/reviews/${id}/github-review`)),
  previewGitHubReview: (id) => data(client.post(`/api/reviews/${id}/github-review/preview`)),
  publishGitHubReview: (id, body) => data(client.post(`/api/reviews/${id}/github-review/publish`, body)),
  reconcileGitHubReview: (id) => data(client.post(`/api/reviews/${id}/github-review/reconcile`)),
};

// EventSource reconnects with Last-Event-ID; the server replays saved events.
// Polling is a read-only fallback, never another review submission.
export function watchWorkflow(id, onSnapshot, onEvent, onConnection) {
  let closed = false, stream, timer;
  const refresh = async () => {
    try {
      const state = await api.workflow(id);
      if (!closed && state) { onSnapshot(state); onConnection("Connected"); }
    } catch { if (!closed) onConnection("Reconnecting — saved progress will resume."); }
  };
  const fallback = () => { if (!timer) timer = setInterval(refresh, 3000); };
  if (typeof EventSource !== "undefined") {
    const url = new URL(`/api/reviews/${id}/events`, client.defaults.baseURL);
    stream = new EventSource(url.toString(), {withCredentials: true});
    stream.addEventListener("snapshot", (e) => {
      try { if (!closed) onSnapshot(JSON.parse(e.data)); } catch { fallback(); }
    });
    stream.addEventListener("workflow", (e) => {
      try { if (!closed) onEvent(JSON.parse(e.data), Number(e.lastEventId)); } catch { fallback(); }
    });
    stream.onopen = () => {
      if (closed) return;
      onConnection("Connected");
      clearInterval(timer); timer = null;
      refresh();
    };
    stream.onerror = () => {
      if (!closed) { onConnection("Reconnecting — saved progress will resume."); fallback(); }
    };
  } else fallback();
  return () => { closed = true; stream?.close(); clearInterval(timer); };
}

// Translate service diagnostics for people using the app. API responses stay intact.
export function displayMessage(message) {
  if (!message || typeof message !== "string")
    return "Something went wrong. Please try again.";
  if (/GitHub review (request timed out|network request failed)|unconfirmed publication/i.test(message))
    return "GitHub hasn't confirmed whether the review was posted. Check publishing status before taking further action.";
  if (/rate limit|too many requests/i.test(message))
    return "Too many requests. Wait a moment and try again.";
  if (/timed? out|timeout/i.test(message))
    return "This took too long. Try again with less code.";
  if (/too large|exceeds|input.size|account limits/i.test(message))
    return "This request is too large. Try less code or a smaller pull request.";
  if (
    /GROQ_API_KEY|GROQ_MODEL|invalid.*key|rejected.*key|not configured/i.test(
      message,
    )
  )
    return "The review service needs attention. Check Connection Status in Settings.";
  if (/invalid.*review|invalid.*output|empty or truncated/i.test(message))
    return "The review was incomplete. Please try again.";
  if (/Groq|Gemini|FastAPI|provider|model access/i.test(message))
    return "The review service couldn't complete this request. Please try again or check Settings.";
  return message;
}

export function reviewNotices(warnings = []) {
  const notices = warnings.flatMap((message) => {
    const omittedFile = message.match(/^(.+?): (.+); omitted\.$/);
    if (omittedFile) {
      const reason = /unsupported encoding/i.test(omittedFile[2])
        ? "its size or format isn't supported"
        : /too large|budget/i.test(omittedFile[2])
          ? "it exceeds the review size limit"
          : "its contents couldn't be read";
      return [omittedFile[1] + " wasn't reviewed because " + reason + "."];
    }
    if (/^RAG skipped/i.test(message)) return [];
    if (/RAG/i.test(message))
      return ["Some supporting context wasn't available for this review."];
    if (
      /unavailable.*scan|no configured static scanner|failed or timed out|parse or scan errors/i.test(
        message,
      )
    )
      return [
        "Some automated checks weren't available. This review may be incomplete.",
      ];
    if (/bundled rule set/i.test(message))
      return [
        "Automated checks cover common issues, not every possible problem.",
      ];
    if (/unknown file|out-of-range/i.test(message))
      return ["Some issue locations couldn't be confirmed."];
    return [displayMessage(message)];
  });
  return [...new Set(notices)];
}
export function downloadReview(review) {
  const lines = [
    `# ${review.title}`,
    review.created_at,
    "",
    review.summary,
    "",
    ...review.findings.flatMap((f) => [
      `## ${f.severity.toUpperCase()}: ${f.title}`,
      `${f.file || "Code"}${f.line ? `:${f.line}` : ""}`,
      f.description,
      `Suggested fix: ${f.suggestion}`,
      "",
    ]),
    "## Improved code",
    "```" + review.language,
    review.improved_code || "",
    "```",
    "## Warnings",
    ...reviewNotices(review.warnings),
  ];
  const url = URL.createObjectURL(
    new Blob([lines.join("\n")], { type: "text/markdown" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = `review-${review.id}.md`;
  a.click();
  URL.revokeObjectURL(url);
}
