import { act, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import WorkflowPanel, { mergeWorkflowEvent } from "./WorkflowPanel";
import { api, watchWorkflow } from "../../services/api";

vi.mock("../../services/api", () => ({api: {workflow: vi.fn()}, watchWorkflow: vi.fn()}));
const state = {review_id: "run-1", status: "Running", mode: "code", started_at: 100, updated_at: 101, finished_at: null, last_event_id: 1, error: null, metrics: {scanners: {ruff: true, semgrep: false}}, stages: [{key: "review", label: "Generating AI review using Groq", status: "Running", started_at: 100, duration_ms: null, detail: ""}]};
let snapshot, event, connection, stop;
beforeEach(() => {
  vi.resetAllMocks();
  stop = vi.fn();
  api.workflow.mockResolvedValue(state);
  watchWorkflow.mockImplementation((id, onSnapshot, onEvent, onConnection) => { snapshot = onSnapshot; event = onEvent; connection = onConnection; return stop; });
});

describe("Live workflow", () => {
  it("records fallback token usage separately and shows the actual provider", () => {
    const updated = mergeWorkflowEvent({...state, metrics: {tokens: {total_tokens: 10}, provider_tokens: {Groq: {total_tokens: 10}}}}, {review_id: "run-1", timestamp: 102, metrics: {ai_provider: "Gemini", fallback_used: true, usage_provider: "Gemini", token_delta: {total_tokens: 18}}}, 2);
    expect(updated.metrics.tokens.total_tokens).toBe(28);
    expect(updated.metrics.provider_tokens).toEqual({Groq: {total_tokens: 10}, Gemini: {total_tokens: 18}});
    render(<WorkflowPanel reviewId="run-1" initial={updated} />);
    expect(screen.getByText("Gemini", {selector: "strong"})).toBeInTheDocument();
    expect(screen.getByText(/Provider-reported tokens/)).toBeInTheDocument();
    expect(screen.queryByText(/Groq-reported tokens/)).not.toBeInTheDocument();
  });
  it("uses SSE replay transport and closes it without resubmitting work", async () => {
    const actual = await vi.importActual("../../services/api");
    const read = vi.spyOn(actual.api, "workflow").mockResolvedValue(state);
    const streams = [];
    class FakeSource {
      constructor(url) { this.url = url; this.listeners = {}; this.close = vi.fn(); streams.push(this); }
      addEventListener(name, fn) { this.listeners[name] = fn; }
    }
    vi.stubGlobal("EventSource", FakeSource);
    const receive = vi.fn(), update = vi.fn(), status = vi.fn();
    try {
      const disconnect = actual.watchWorkflow("run-1", receive, update, status);
      expect(streams[0].url).toContain("/api/reviews/run-1/events");
      expect(streams[0].url).not.toMatch(/token|key=/i);
      streams[0].onopen();
      await waitFor(() => expect(read).toHaveBeenCalledTimes(1));
      streams[0].listeners.workflow({data: JSON.stringify({review_id: "run-1", timestamp: 102}), lastEventId: "8"});
      expect(update).toHaveBeenCalledWith({review_id: "run-1", timestamp: 102}, 8);
      streams[0].onerror();
      expect(status).toHaveBeenLastCalledWith("Reconnecting — saved progress will resume.");
      disconnect();
      expect(streams[0].close).toHaveBeenCalledTimes(1);
    } finally { read.mockRestore(); vi.unstubAllGlobals(); }
  });
  it("applies ordered events and ignores duplicate IDs and other runs", () => {
    const update = {review_id: "run-1", timestamp: 102, stage: {key: "review", status: "Completed", duration_ms: 2000}, metrics: {issues_detected: 2}};
    const next = mergeWorkflowEvent(state, update, 2);
    expect(next.stages[0].status).toBe("Completed");
    expect(next.metrics.issues_detected).toBe(2);
    expect(mergeWorkflowEvent(next, update, 2)).toBe(next);
    expect(mergeWorkflowEvent(next, {...update, review_id: "another"}, 3)).toBe(next);
  });
  it("updates running/skipped stages, real metrics and context without fake cost", async () => {
    const {unmount} = render(<WorkflowPanel reviewId="run-1" initial={state} />);
    await waitFor(() => expect(watchWorkflow).toHaveBeenCalled());
    act(() => {
      connection("Connected");
      event({review_id: "run-1", timestamp: 102, stage: {key: "tests", label: "Checking repository test availability", status: "Skipped", detail: "Repository test execution is disabled."}, metrics: {files_analyzed: 2, issues_detected: 3, context_sources: ["rules.md@0"], tests: [{name: "Existing tests", status: "skipped", detail: "Repository test execution is disabled."}]}}, 2);
    });
    expect(screen.getByText("Skipped", {selector: ".stage-status"})).toBeInTheDocument();
    expect(screen.getAllByText("Repository test execution is disabled.").length).toBeGreaterThan(0);
    expect(screen.getByText("rules.md@0")).toBeInTheDocument();
    expect(screen.getByText("Unavailable", {selector: ".workflow-metrics strong"})).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\$|estimated cost/i);
    unmount();
    expect(stop).toHaveBeenCalled();
  });
  it("reports completion only after the server event and handles replay once", async () => {
    const complete = vi.fn();
    render(<WorkflowPanel reviewId="run-1" initial={state} onComplete={complete} />);
    await waitFor(() => expect(watchWorkflow).toHaveBeenCalled());
    expect(complete).not.toHaveBeenCalled();
    act(() => { event({review_id: "run-1", timestamp: 103, metrics: {review_status: "Completed", review_saved: true}}, 2); });
    await waitFor(() => expect(complete).toHaveBeenCalledWith("run-1"));
    act(() => { snapshot({...state, status: "Completed", last_event_id: 2}); });
    expect(complete).toHaveBeenCalledTimes(1);
  });
  it("shows errors and reconnect state without marking failed work successful", async () => {
    const failed = vi.fn();
    render(<WorkflowPanel reviewId="run-1" initial={state} onFailure={failed} />);
    await waitFor(() => expect(watchWorkflow).toHaveBeenCalled());
    act(() => {
      connection("Reconnecting — saved progress will resume.");
      event({review_id: "run-1", timestamp: 104, stage: {key: "review", label: "Generating AI review using Groq", status: "Failed", detail: "Provider unavailable", duration_ms: 4000}, metrics: {review_status: "Failed", error: "Provider unavailable"}}, 2);
    });
    await waitFor(() => expect(failed).toHaveBeenCalledWith("Provider unavailable"));
    expect(screen.getByText("Failed", {selector: ".stage-status"})).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Provider unavailable");
    expect(screen.getByText(/Reconnecting/)).toBeInTheDocument();
  });
  it("does not fabricate progress for an old review without events", async () => {
    api.workflow.mockResolvedValue(null);
    const {container} = render(<WorkflowPanel reviewId="legacy" />);
    await waitFor(() => expect(api.workflow).toHaveBeenCalledWith("legacy"));
    expect(container).toBeEmptyDOMElement();
    expect(watchWorkflow).not.toHaveBeenCalled();
  });
});
