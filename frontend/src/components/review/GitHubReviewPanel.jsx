import { useEffect, useRef, useState } from "react";
import { ExternalLink, Github } from "lucide-react";
import { api } from "../../services/api";
import MarkdownContent from "../common/MarkdownContent";
import ErrorMessage from "../common/ErrorMessage";
import LoadingSpinner from "../common/LoadingSpinner";

export default function GitHubReviewPanel({ review }) {
  const [publication, setPublication] = useState(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState(false);
  const dialogRef = useRef(null);
  const triggerRef = useRef(null);
  const submitting = useRef(false);

  useEffect(() => {
    let live = true;
    api.githubReview(review.id)
      .then((value) => { if (live) setPublication(value); })
      .catch((e) => { if (live) setError(e.message); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [review.id]);

  useEffect(() => {
    if (!confirm) return;
    const buttons = dialogRef.current?.querySelectorAll("button:not(:disabled)");
    buttons?.[0]?.focus();
    function keydown(event) {
      if (event.key === "Escape" && !submitting.current) {
        setConfirm(false);
        triggerRef.current?.focus();
      }
      if (event.key === "Tab" && buttons?.length) {
        const first = buttons[0], last = buttons[buttons.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    }
    document.addEventListener("keydown", keydown);
    return () => document.removeEventListener("keydown", keydown);
  }, [confirm]);

  async function perform(action) {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      setPublication(await action());
      setConfirm(false);
    } catch (e) {
      setError(e.message);
      setConfirm(false);
      // A failed HTTP response may follow an accepted GitHub write. Reload
      // persisted status rather than offering an unsafe repeat submission.
      try { setPublication(await api.githubReview(review.id)); } catch { /* Keep the prior preview and error. */ }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  const proposal = publication?.proposal;
  const published = publication?.status === "Published";
  const unresolved = ["Publishing", "Uncertain"].includes(publication?.status);
  const canPost = proposal && ["Preview", "Failed"].includes(publication.status);
  const safePrUrl = /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/pull\/[1-9][0-9]*$/.test(review.source_reference || "") ? review.source_reference : null;

  return (
    <section className="card fix-panel" aria-label="GitHub review publishing">
      <div className="section-heading">
        <div><h2>GitHub Review Comments</h2><p>Preview the summary and inline comments before publishing.</p></div>
        {!publication && <button className="button secondary" disabled={busy || loading}
          onClick={() => perform(() => api.previewGitHubReview(review.id))}>
          <Github size={17} /> Preview GitHub Comments
        </button>}
      </div>
      <ErrorMessage message={error || publication?.error} />
      {(loading || busy) && <LoadingSpinner label={loading ? "Checking review publishing status..." : "Processing GitHub review..."} />}
      {publication && <p role="status">{published ? "Review posted to GitHub successfully." : publication.status}</p>}
      {safePrUrl && <a className="text-link" href={safePrUrl} target="_blank" rel="noopener noreferrer">View reviewed GitHub pull request <ExternalLink size={14} /></a>}
      {proposal && <>
        <p>{proposal.comments.length} inline comment(s); {proposal.summary_only_count} finding(s) included in the summary only.</p>
        <p className="field-hint">Reviewed commit: <code>{proposal.commit_id}</code>. Only verified added lines receive inline comments. The saved preview remains fixed, including its validation evidence.</p>
        <details open><summary>Review summary preview</summary><MarkdownContent>{proposal.body}</MarkdownContent></details>
        {proposal.comments.map((comment, i) => <details key={i} open>
          <summary>{comment.path} · Line {comment.line} · {comment.side}</summary>
          <MarkdownContent>{comment.body}</MarkdownContent>
        </details>)}
      </>}
      {canPost && <button ref={triggerRef} className="button" disabled={busy} onClick={() => setConfirm(true)}>Post Review to GitHub</button>}
      {unresolved && <>
        <p className="field-hint">The result may still be in progress or unconfirmed. Check for the existing review; the app will not automatically post it again.</p>
        <button className="button secondary" disabled={busy} onClick={() => perform(() => api.reconcileGitHubReview(review.id))}>Check publishing status</button>
      </>}
      {published && publication.github_url && <a className="button secondary" href={publication.github_url} target="_blank" rel="noopener noreferrer">View posted review <ExternalLink size={16} /></a>}
      {confirm && <div className="confirmation-backdrop"><div ref={dialogRef} className="card confirmation-dialog" role="dialog" aria-modal="true" aria-labelledby="review-publish-title">
        <h2 id="review-publish-title">Confirm GitHub review publication</h2>
        <p>Publish this exact summary and {proposal.comments.length} inline comment(s) to {proposal.pr_url} at commit <code>{proposal.commit_id}</code>?</p>
        <p>This posts a COMMENT review. It does not approve, request changes, merge, or publish code fixes.</p>
        <p className="field-hint">Approval applies only to the displayed preview. Skipped checks remain unverified.</p>
        <div className="actions">
          <button className="button" disabled={busy} onClick={() => perform(() => api.publishGitHubReview(review.id, {approved: true, proposal_hash: publication.proposal_hash}))}>{busy ? "Posting review..." : "Confirm & Post Review"}</button>
          <button className="button secondary" disabled={busy} onClick={() => { setConfirm(false); triggerRef.current?.focus(); }}>Cancel</button>
        </div>
      </div></div>}
    </section>
  );
}
