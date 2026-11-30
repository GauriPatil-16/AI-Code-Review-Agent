import { useEffect, useRef, useState } from "react";
import { Check, ExternalLink, WandSparkles, X } from "lucide-react";
import { api } from "../../services/api";
import MarkdownContent from "../common/MarkdownContent";
import ReviewWorkspace from "./ReviewWorkspace";
import LoadingSpinner from "../common/LoadingSpinner";
import ErrorMessage from "../common/ErrorMessage";

const terminal = new Set(["Pull Request Created", "GitHub Updated", "Pull Request Merged", "Rejected", "Failed"]);

export default function FixPanel({ review }) {
  const [workflow, setWorkflow] = useState(null);
  const [error, setError] = useState("");
  const [approvalError, setApprovalError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [confirm, setConfirm] = useState(false);
  const [confirmMode, setConfirmMode] = useState("fix_pr");
  const [mergePreview, setMergePreview] = useState(null);
  const [selection, setSelection] = useState({ hash: null, accepted: [], rejected: [] });
  const mutating = useRef(false);
  const approvalTrigger = useRef(null);
  useEffect(() => { setConfirm(false); setApprovalError(""); setMergePreview(null); }, [workflow?.proposal_hash]);
  useEffect(() => {
    if (!confirm) return;
    const dialog = document.querySelector('[aria-labelledby="fix-confirm-title"]');
    const buttons = dialog?.querySelectorAll("button:not(:disabled)");
    buttons?.[0]?.focus();
    function keydown(event) {
      if (event.key === "Escape" && !busy) { setConfirm(false); approvalTrigger.current?.focus(); }
      if (event.key === "Tab" && buttons?.length) {
        const first = buttons[0], last = buttons[buttons.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    }
    document.addEventListener("keydown", keydown);
    return () => document.removeEventListener("keydown", keydown);
  }, [confirm, busy]);
  useEffect(() => {
    let live = true, timer;
    async function poll() {
      try {
        const result = await api.fixForReview(review.id);
        if (!live) return;
        if (!mutating.current) setWorkflow(result);
        if (result && !terminal.has(result.status)) timer = setTimeout(poll, 1500);
      } catch (e) {
        if (live) setError(e.message);
      } finally {
        if (live) setLoading(false);
      }
    }
    poll();
    return () => { live = false; clearTimeout(timer); };
  }, [review.id, refresh]);

  async function perform(action, selectionApplied = false) {
    if (mutating.current) return;
    mutating.current = true;
    setBusy(true);
    setError("");
    setApprovalError("");
    try {
      const result = await action();
      setWorkflow(result);
      if (selectionApplied && result.proposal_hash !== workflow?.proposal_hash && result.proposal?.valid) {
        setSelection({ hash: result.proposal_hash, accepted: result.proposal.files.map((f) => f.path), rejected: [] });
      }
      setConfirm(false);
      setRefresh((n) => n + 1);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
      mutating.current = false;
    }
  }
  const proposal = workflow?.proposal || {};
  const files = proposal.files || [];
  const accepted = selection.hash === workflow?.proposal_hash ? selection.accepted : [];
  const rejected = selection.hash === workflow?.proposal_hash ? selection.rejected : [];
  function select(action, path) {
    setApprovalError("");
    const current = selection.hash === workflow.proposal_hash ? selection : { hash: workflow.proposal_hash, accepted: [], rejected: [] };
    if (action === "all") setSelection({ hash: workflow.proposal_hash, accepted: files.map((f) => f.path), rejected: [] });
    else setSelection({ hash: workflow.proposal_hash,
      accepted: action === "accept" ? [...new Set([...current.accepted, path])] : current.accepted.filter((p) => p !== path),
      rejected: action === "reject" ? [...new Set([...current.rejected, path])] : current.rejected.filter((p) => p !== path) });
  }
  const awaiting = workflow?.status === "Awaiting Approval";
  const fallback = workflow?.status === "Failed" && workflow.decision === "approve" && workflow.publish_mode === "update_branch";
  const working = workflow && !terminal.has(workflow.status) && !awaiting;
  const source = proposal.source;
  const selectionReady = accepted.length > 0 && accepted.length === files.length;
  const canApprove = (awaiting || fallback) && proposal.valid && !!source;
  const directAllowed = canApprove && review.review_type === "github" && !fallback && !["main", "master"].includes(source?.branch?.toLowerCase());
  async function requestApproval(mode = "fix_pr") {
    if (!selectionReady) {
      setApprovalError(accepted.length
        ? "Validate the selected fixes before approving. Use Validate Selected Fixes below."
        : "Select the fixes you want to publish before approving. Use Select All Proposed Fixes below or Accept Fix beside a file.");
      return;
    }
    if (mutating.current) return;
    setApprovalError("");
    if (mode === "update_and_merge") {
      mutating.current = true;
      setBusy(true);
      try {
        const preview = await api.mergePreview(workflow.id);
        if (preview.proposal_hash !== workflow.proposal_hash || !preview.target) throw new Error("The proposal changed. Refresh and review the fixes again.");
        setMergePreview(preview);
      } catch (e) {
        setApprovalError(e.message);
        return;
      } finally { mutating.current = false; setBusy(false); }
    }
    setConfirmMode(mode);
    setConfirm(true);
  }
  return (
    <section className="card fix-panel" aria-label="Automatic code fixes">
      <div className="section-heading">
        <div><h2>Automatic Code Fixes</h2><p>Review validated changes before updating GitHub or creating a separate fix pull request.</p></div>
        {!workflow && <button className="button secondary" disabled={busy || loading}
          onClick={() => perform(() => api.startFix(review.id))}>
          <WandSparkles size={17} /> Auto Fix Issues
        </button>}
      </div>
      <ErrorMessage message={error} />
      {workflow && <p className="workflow-status" role="status">{workflow.status}</p>}
      {working && <LoadingSpinner label={workflow.status + "..."} />}
      {workflow?.error && <ErrorMessage message={workflow.error} />}
      {source && <p className="fix-source">{source.repository} · {source.branch} · <code>{source.sha}</code></p>}
      <ReviewWorkspace review={review} proposal={proposal} accepted={accepted} rejected={rejected} onSelect={awaiting ? select : undefined} disabled={busy || !awaiting} />
      {files.length > 0 && <>
        <div className="fix-issues">
          <div><h3>{proposal.valid ? "Issues addressed" : "Proposed issue fixes"}</h3><ul>
            {(proposal.addressed_issues || []).map((issue) => <li key={issue.issue_id}>#{issue.issue_id + 1} <MarkdownContent inline>{issue.title}</MarkdownContent>{issue.line ? ` · Line ${issue.line}` : ""}</li>)}
          </ul></div>
          <div><h3>Remaining issues</h3><ul>
            {(proposal.remaining_issues || []).map((issue, i) => <li key={issue.issue_id ?? i}><MarkdownContent inline>{issue.title}</MarkdownContent></li>)}
          </ul>{!proposal.remaining_issues?.length && <p>No additional reviewed issues remain in this proposal. This is not a guarantee that the code is free of bugs.</p>}</div>
        </div>
        {(proposal.skipped_issues || []).map((issue) => <p className="field-hint" key={issue.issue_id}>Issue #{issue.issue_id + 1} skipped: {issue.reason}</p>)}
      </>}
      {proposal.validation?.length > 0 && <div className="fix-validation"><h3>Validation results</h3>
        <p className="field-hint">Skipped checks were not executed. AI verification does not prove functional correctness.</p>
        {proposal.validation.map((check, i) => <details key={i}><summary><span>{check.name}</span><span className={"validation-status " + check.status}>{check.status}</span></summary><pre>{check.detail}</pre></details>)}
      </div>}
      {proposal.errors?.map((message, i) => <ErrorMessage key={i} message={message} />)}
      {(awaiting || fallback) && <div className="fix-approval">
        <p>{fallback ? "The direct GitHub update failed or could not be verified. You can retry it, or separately approve a fix PR. The backend checks that the original branch is unchanged before allowing the alternative." : "Review and select the proposed fixes, then explicitly approve updating the existing pull request or creating a separate fix PR."}</p>
        <ErrorMessage message={approvalError} />
        {!source && <p className="field-hint">{review.review_type === "github" ? "The reviewed source branch is inaccessible. Run a new review of an accessible branch. No other branch will be used." : "Pasted code has no GitHub source branch. Copy the corrected code; pull request creation is available for GitHub reviews."}</p>}
        {canApprove && <>
          <p className="field-hint" role="status">{accepted.length} of {files.length} proposed file(s) selected. {selectionReady ? "Ready for your final confirmation." : accepted.length ? "Validate this selection before approving." : "Select fixes before approving. Selection alone does not publish changes."}</p>
          {!selectionReady && <div className="actions">
            <button className="button secondary" disabled={busy} onClick={() => { select("all"); setError(""); }}>Select All Proposed Fixes</button>
            {accepted.length > 0 && <button className="button secondary" disabled={busy} onClick={() => perform(() => api.selectFixes(workflow.id, {proposal_hash: workflow.proposal_hash, paths: accepted}), true)}>Validate Selected Fixes</button>}
          </div>}
        </>}
        <div className="actions">
          {awaiting && <button className="button" disabled={busy || !directAllowed} onClick={() => requestApproval("update_and_merge")}><Check size={17} /> Update &amp; Merge Pull Request</button>}
          {awaiting && <button className="button secondary" disabled={busy || !directAllowed} onClick={() => requestApproval("update_branch")}><Check size={17} /> Approve &amp; Update GitHub</button>}
          <button ref={approvalTrigger} className="button secondary" title="Create Fix Pull Request" disabled={busy || !canApprove} onClick={() => requestApproval("fix_pr")}><Check size={17} /> Approve &amp; Create Pull Request</button>
          {awaiting && <button className="button secondary" disabled={busy} onClick={() => perform(() => api.decideFix(workflow.id, {decision: "reject", proposal_hash: workflow.proposal_hash}))}><X size={17} /> Reject Changes</button>}
        </div>
        {awaiting && source && ["main", "master"].includes(source.branch?.toLowerCase()) && <p className="field-hint">Direct updates to main or master are forbidden. Use a separate fix pull request.</p>}
      </div>}
      {workflow?.status === "Rejected" && <p>The proposed changes were discarded. No GitHub write was requested.</p>}
      {workflow?.status === "Failed" && workflow.decision === "approve" && <button className="button secondary" disabled={busy}
        onClick={() => perform(() => api.retryFix(workflow.id))}>{workflow.publish_mode === "update_and_merge" ? "Retry / Check Approved Merge" : workflow.publish_mode === "update_branch" ? "Retry / Verify Approved GitHub Update" : "Retry Approved Pull Request"}</button>}
      {workflow?.status === "Failed" && workflow.publish_mode === "update_and_merge" && workflow.commit_sha && <p className="field-hint">Fix commit created: <code>{workflow.commit_sha}</code>. The merge is not confirmed. Inspect GitHub before taking further action.</p>}
      {workflow?.status === "Pull Request Created" && workflow.pr_url && <div className="fix-success" role="status"><p>Pull request created successfully.</p><a className="button secondary" href={workflow.pr_url} target="_blank" rel="noopener noreferrer"><ExternalLink size={17} /> View Pull Request on GitHub</a></div>}
      {workflow?.status === "GitHub Updated" && <div className="fix-success" role="status">
        <p>Approved fixes committed to the existing pull request source branch.</p>
        <p>Updated commit: <code>{workflow.commit_sha}</code></p>
        <a className="button secondary" href={workflow.pr_url} target="_blank" rel="noopener noreferrer"><ExternalLink size={17} /> View Updated Pull Request</a>
        <a className="button secondary" href={`https://github.com/${source.repository}/commit/${workflow.commit_sha}`} target="_blank" rel="noopener noreferrer"><ExternalLink size={17} /> View Commit on GitHub</a>
      </div>}
      {workflow?.status === "Pull Request Merged" && <div className="fix-success" role="status">
        <p>Approved fixes committed and the existing pull request merged into <strong>{workflow.merge_target.repository}:{workflow.merge_target.branch}</strong>.</p>
        <p>Merge commit: <code>{workflow.merge_commit_sha}</code></p>
        <a className="button secondary" href={workflow.pr_url} target="_blank" rel="noopener noreferrer"><ExternalLink size={17} /> View Merged Pull Request</a>
        <a className="button secondary" href={`https://github.com/${workflow.merge_target.repository}/commit/${workflow.merge_commit_sha}`} target="_blank" rel="noopener noreferrer"><ExternalLink size={17} /> View Merge Commit</a>
      </div>}
      {confirm && <div className="confirmation-backdrop"><div className="card confirmation-dialog" role="dialog" aria-modal="true" aria-labelledby="fix-confirm-title">
        <h2 id="fix-confirm-title">{confirmMode === "update_and_merge" ? "Confirm update and merge" : confirmMode === "update_branch" ? "Confirm GitHub branch update" : "Confirm pull request creation"}</h2>
        <p>Approve {files.length} changed file(s) for {source.repository}, targeting branch <strong>{source.branch}</strong> at commit <code>{source.sha}</code>?</p>
        <ul>{files.map((file) => <li key={file.path}><code>{file.path}</code></li>)}</ul>
        {confirmMode === "update_and_merge" ? <>
          <p>This commits the accepted fixes to the existing source branch, then merges the entire pull request, including its other changes, into <strong>{mergePreview.target.repository}:{mergePreview.target.branch}</strong>.</p>
          <p>Target commit: <code>{mergePreview.target.sha}</code>. This changes the target branch through GitHub's PR merge API. It creates no new branch or PR. Required checks, reviews and permissions must allow merging.</p>
        </> : <p>{confirmMode === "update_branch" ? "This commits the exact approved files to the existing pull request source branch. The branch must still match the reviewed commit. It does not create another pull request or merge changes." : "This creates a new branch and separate pull request. It will not merge the changes."}</p>}
        <p>Skipped validation checks remain unverified.</p>
        <p className="field-hint">Proposal: {workflow.proposal_hash}</p>
        <div className="actions"><button className="button" disabled={busy} onClick={() => perform(() => api.decideFix(workflow.id, {decision: "approve", proposal_hash: workflow.proposal_hash, ...(confirmMode === "update_and_merge" ? {publish_mode: confirmMode, merge_target: mergePreview.target} : confirmMode === "update_branch" ? {publish_mode: "update_branch"} : {})}))}>{busy ? "Recording approval..." : confirmMode === "update_and_merge" ? "Confirm Update & Merge" : "Confirm Approval"}</button>
          <button className="button secondary" disabled={busy} onClick={() => setConfirm(false)}>Cancel</button></div>
      </div></div>}
    </section>
  );
}
