import { useState } from "react";
import {
  Download,
  FlaskConical,
  MessageSquare,
  Zap,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { api, downloadReview, reviewNotices } from "../../services/api";
import IssueCard from "./IssueCard";
import MarkdownContent, { CodeBlock } from "../common/MarkdownContent";
import ErrorMessage from "../common/ErrorMessage";
import LoadingSpinner from "../common/LoadingSpinner";
import FixPanel from "./FixPanel";
import GitHubReviewPanel from "./GitHubReviewPanel";
import WorkflowPanel from "./WorkflowPanel";
import ReviewWorkspace from "./ReviewWorkspace";
export default function ReviewResults({ review, showWorkflow = true }) {
  const [tests, setTests] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const navigate = useNavigate();
  const code = review.improved_code || review.original_code || "";
  async function generate() {
    setBusy(true);
    setError("");
    try {
      const r = await api.tests({ code, language: review.language });
      setTests(r.content);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="results">
      {showWorkflow && <WorkflowPanel reviewId={review.id} />}
      <div className="section-heading">
        <div>
          <h2>{review.title}</h2>
        </div>
        <button
          className="button secondary small"
          onClick={() => downloadReview(review)}
        >
          <Download size={16} />
          Export
        </button>
      </div>
      <div className="card summary-card">
        <span className="subtle-tag">{review.language}</span>
        <h3>Review Summary</h3>
        <MarkdownContent language={review.language}>{review.summary}</MarkdownContent>
        {reviewNotices(review.warnings).map((w, i) => (
          <div className="warning" key={i}>
            {w}
          </div>
        ))}
      </div>
      <div className="section-heading">
        <h2>
          Issues Found{" "}
          <span className="issue-count">{review.findings.length}</span>
        </h2>
      </div>
      {review.findings.length === 0 && (
        <div className="card empty">
          <h3>No issues found</h3>
          <p>
            No issues were reported in the reviewed code. Check the summary and
            any review limitations above.
          </p>
        </div>
      )}
      <details className="legacy-findings"><summary>Full findings list</summary><div className="issue-grid">
        {review.findings.map((f, i) => (
          <IssueCard key={i} issue={f} language={review.language} />
        ))}
      </div></details>
      {review.findings.length > 0 && <FixPanel key={review.id} review={review} />}
      {!review.findings.length && <ReviewWorkspace review={review} />}
      {review.review_type === "github" && <GitHubReviewPanel key={"publish-" + review.id} review={review} />}
      <div className="card">
        <div className="card-header">
          <div>
            <h2>{review.improved_code ? "Improved Code" : "Reviewed Code"}</h2>
            <p>Review changes before using them in your project.</p>
          </div>
        </div>
        <CodeBlock code={code} language={review.language} />
        <div className="actions">
          <button
            className="button secondary"
            disabled={busy || !code}
            onClick={generate}
          >
            <FlaskConical size={17} />
            Generate Tests
          </button>
          {[
            ["Explain Code", "Explain Code"],
            ["Improve Code", "Optimize Code"],
          ].map(([label, action], i) => (
            <button
              className="button secondary"
              key={action}
              onClick={() =>
                navigate("/assistant", { state: { code, action } })
              }
            >
              {i ? <Zap size={17} /> : <MessageSquare size={17} />} {label}
            </button>
          ))}
        </div>
        <ErrorMessage message={error} />
        {busy && <LoadingSpinner label="Generating tests…" />}
        {tests && (
          <>
            <h3>Generated tests</h3>
            <p className="field-hint">
              Review these tests before running them. They have not been run.
            </p>
            {/^\s*(`{3,}|~{3,})/.test(tests) ? (
              <MarkdownContent language={review.language}>{tests}</MarkdownContent>
            ) : (
              <CodeBlock code={tests} language={review.language} />
            )}
          </>
        )}
      </div>
    </section>
  );
}
