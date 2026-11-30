import { useEffect, useRef, useState } from "react";
import { Activity, Check, Circle, LoaderCircle, AlertCircle } from "lucide-react";
import { api, watchWorkflow } from "../../services/api";

export function mergeWorkflowEvent(state, event, id) {
  if (!state || event.review_id !== state.review_id || id <= state.last_event_id) return state;
  const stages = [...state.stages];
  if (event.stage) {
    const index = stages.findIndex((s) => s.key === event.stage.key);
    if (index < 0) stages.push(event.stage);
    else stages[index] = { ...stages[index], ...event.stage };
  }
  const status = event.metrics?.review_status || state.status;
  const metrics = { ...state.metrics, ...event.metrics };
  if (event.metrics?.token_delta) {
    metrics.tokens = Object.fromEntries(Object.entries(event.metrics.token_delta).map(([key, count]) => [key, (state.metrics.tokens?.[key] || 0) + count]));
    const provider = event.metrics.usage_provider || "Groq";
    metrics.provider_tokens = {...state.metrics.provider_tokens, [provider]: {...state.metrics.provider_tokens?.[provider]}};
    for (const [key, count] of Object.entries(event.metrics.token_delta)) metrics.provider_tokens[provider][key] = (metrics.provider_tokens[provider][key] || 0) + count;
    delete metrics.token_delta;
    delete metrics.usage_provider;
  }
  return { ...state, stages, metrics, status,
    error: event.metrics?.error ?? state.error,
    finished_at: status !== "Running" ? state.finished_at || event.timestamp : null,
    updated_at: event.timestamp, last_event_id: id };
}

const seconds = (ms) => `${(ms / 1000).toFixed(1)}s`;

export default function WorkflowPanel({ reviewId, initial = null, onComplete, onFailure }) {
  const [state, setState] = useState(initial);
  const [connection, setConnection] = useState("Connecting…");
  const [clock, setClock] = useState(Date.now());
  const delivered = useRef(false);
  useEffect(() => {
    let live = true, stop;
    const accept = (value) => setState((old) => !old || value.last_event_id >= old.last_event_id ? value : old);
    async function connect() {
      try {
        const value = initial || await api.workflow(reviewId);
        if (!live || !value) return;
        accept(value);
        stop = watchWorkflow(reviewId, accept, (event, id) => setState((old) => mergeWorkflowEvent(old, event, id)), setConnection);
      } catch { if (live) setConnection("Progress connection unavailable. Reopen this review to reconnect."); }
    }
    connect();
    return () => { live = false; stop?.(); };
  }, [reviewId]);
  const running = state?.stages.some((s) => s.status === "Running");
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setClock(Date.now()), 250);
    return () => clearInterval(timer);
  }, [running]);
  useEffect(() => {
    if (!state || delivered.current) return;
    if (state.status === "Completed") { delivered.current = true; onComplete?.(state.review_id); }
    if (state.status === "Failed") { delivered.current = true; onFailure?.(state.error || "Review execution failed. Inspect the failed stage."); }
  }, [state, onComplete, onFailure]);
  if (!state) return null;
  const current = [...state.stages].reverse().find((s) => s.status === "Running") || [...state.stages].reverse().find((s) => s.status === "Awaiting approval");
  const end = running ? Math.max(clock / 1000, state.updated_at) : state.updated_at;
  const metrics = state.metrics || {};
  return (
    <section className="workflow-panel" aria-label="Live agent workflow">
      <div className="workspace-heading"><div><h2><Activity size={18} /> Agent Workflow</h2><p role="status">{current?.label || (state.status === "Running" ? "Waiting for the next execution stage" : state.status === "Failed" ? "Review failed" : "Review analysis finished")}</p></div>
        <div className="workflow-time"><strong>{seconds(Math.max(0, end - state.started_at) * 1000)}</strong><span>elapsed since start</span></div></div>
      <p className="field-hint">{connection} · Review <code>{state.review_id}</code></p>
      <ol className="workflow-stages">
        {state.stages.map((stage) => {
          const Icon = stage.status === "Running" ? LoaderCircle : stage.status === "Completed" ? Check : stage.status === "Failed" ? AlertCircle : Circle;
          const duration = stage.status === "Running" && stage.started_at ? Math.max(0, clock - stage.started_at * 1000) : stage.duration_ms;
          return <li key={stage.key} className={"stage-" + stage.status.toLowerCase().replaceAll(" ", "-")}>
            <Icon size={16} className={stage.status === "Running" ? "workflow-spin" : ""} />
            <div><span>{stage.label}</span>{stage.detail && <p>{stage.detail}</p>}</div>
            <span className="stage-status">{stage.status}</span><time>{duration != null ? seconds(duration) : "—"}</time>
          </li>;
        })}
      </ol>
      <div className="workflow-metrics">
        <span>Files analyzed: <strong>{metrics.files_analyzed ?? "Not yet recorded"}</strong></span>
        <span>Issues detected: <strong>{metrics.issues_detected ?? "Not yet recorded"}</strong></span>
        {Object.entries(metrics.scanners || {}).map(([tool, available]) => <span key={tool}>{tool}: <strong>{available ? "Available" : "Unavailable"}</strong></span>)}
        {metrics.docker_available != null && <span>Docker: <strong>{metrics.docker_available ? "Available" : "Unavailable"}</strong></span>}
        {metrics.ai_provider && <span>AI provider: <strong>{metrics.ai_provider}</strong>{metrics.fallback_used ? " (fallback used)" : ""}</span>}
        {metrics.tokens?.total_tokens != null && <span>Provider-reported tokens: <strong>{metrics.tokens.total_tokens}</strong></span>}
      </div>
      {metrics.scanner_warnings?.length > 0 && <details><summary>Scanner coverage warnings</summary><ul>{metrics.scanner_warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></details>}
      {!!metrics.context_sources?.length && <details><summary>Retrieved context sources</summary><ul>{metrics.context_sources.map((source, i) => <li key={i}>{source}</li>)}</ul></details>}
      {!!metrics.tests?.length && <details><summary>Actual test results</summary>{metrics.tests.map((test, i) => <div key={i}><strong>{test.name}: {test.status}</strong><pre>{test.detail}</pre></div>)}</details>}
      {state.error && <p role="alert" className="error">{state.error}</p>}
    </section>
  );
}
