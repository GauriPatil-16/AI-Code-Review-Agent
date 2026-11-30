import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Code2, Github } from "lucide-react";
import ReviewForm from "../components/review/ReviewForm";
import ReviewResults from "../components/review/ReviewResults";
import ErrorMessage from "../components/common/ErrorMessage";
import LoadingSpinner from "../components/common/LoadingSpinner";
import { api } from "../services/api";
import WorkflowPanel from "../components/review/WorkflowPanel";
export default function CodeReview() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "github" ? "github" : "code";
  const [review, setReview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [run, setRun] = useState(null);
  const submitting = useRef(false);
  const restoredId = params.get("run");
  useEffect(() => {
    if (!restoredId || run?.review_id === restoredId) return;
    let live = true;
    setBusy(true); submitting.current = true;
    api.workflow(restoredId).then((saved) => {
      if (!live) return;
      if (!saved) throw new Error("Saved workflow was not found. Start a new review.");
      setReview(null); setRun(saved);
      setBusy(saved.status === "Running"); submitting.current = saved.status === "Running";
    }).catch((e) => { if (live) { setError(e.message); setBusy(false); submitting.current = false; } });
    return () => { live = false; };
  }, [restoredId]);
  const finished = useCallback(async (id) => {
    try { setReview(await api.review(id)); }
    catch (e) { setError(e.message); }
    finally { setBusy(false); submitting.current = false; }
  }, []);
  const failed = useCallback((message) => { setError(message); setBusy(false); submitting.current = false; }, []);
  async function submit(body) {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    setReview(null);
    setRun(null);
    setParams(tab === "github" ? {tab} : {});
    try {
      const started = await (tab === "github" ? api.startPRReview(body) : api.startCodeReview(body));
      setRun(started);
      setParams({... (tab === "github" ? {tab} : {}), run: started.review_id});
    } catch (e) {
      setError(e.message);
      setBusy(false);
      submitting.current = false;
    }
  }
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Code Review</h1>
          <p>Paste code or review a GitHub pull request.</p>
        </div>
      </div>
      <div className="tabs" role="tablist" aria-label="Review source">
        {[
          ["code", Code2, "Paste Code"],
          ["github", Github, "GitHub Pull Request"],
        ].map(([id, Icon, title]) => (
          <button
            role="tab"
            aria-selected={tab === id}
            className={tab === id ? "selected" : ""}
            key={id}
            onClick={() => {
              setParams(id === "github" ? { tab: id } : {});
              setReview(null);
              setError("");
              setRun(null);
            }}
            disabled={busy}
          >
            <Icon size={18} />
            {title}
          </button>
        ))}
      </div>
      <ReviewForm tab={tab} busy={busy} onSubmit={submit} />
      <ErrorMessage message={error} />
      {busy && !run && (
        <LoadingSpinner label="Reviewing your code. This may take a moment..." />
      )}
      {run && <WorkflowPanel key={"workflow-" + run.review_id} reviewId={run.review_id} initial={run} onComplete={finished} onFailure={failed} />}
      {review && <ReviewResults key={review.id} review={review} showWorkflow={false} />}
    </>
  );
}
