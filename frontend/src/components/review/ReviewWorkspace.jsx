import { useEffect, useMemo, useState } from "react";
import { Check, FileCode2, X } from "lucide-react";
import { api } from "../../services/api";
import { CodeComparison } from "./CodeEditor";
import MarkdownContent, { CodeBlock, CopyCodeButton } from "../common/MarkdownContent";
import ErrorMessage from "../common/ErrorMessage";

const sourceLabel = (source) => ({ groq: "AI", gemini: "AI", ruff: "Ruff", semgrep: "Semgrep" })[source] || source;

export default function ReviewWorkspace({ review, proposal = {}, accepted = [], rejected = [], onSelect, disabled = false }) {
  const [files, setFiles] = useState([]);
  const [path, setPath] = useState("");
  const [error, setError] = useState("");
  const [focus, setFocus] = useState(null);
  useEffect(() => {
    let live = true;
    if (review.review_type !== "github") {
      setFiles([{ path: "snippet", code: review.original_code || "", language: review.language }]);
      return;
    }
    api.reviewFiles(review.id).then((value) => { if (live) setFiles(value); })
      .catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [review.id, review.review_type]);
  const available = useMemo(() => {
    const map = new Map(files.map((f) => [f.path, f]));
    for (const f of proposal.files || []) if (!map.has(f.path)) map.set(f.path, { path: f.path, code: f.original, language: f.language });
    return [...map.values()];
  }, [files, proposal.files]);
  const file = available.find((f) => f.path === path) || available.find((f) => f.path === proposal.files?.[0]?.path) || available[0];
  const fix = proposal.files?.find((f) => f.path === file?.path);
  const corrected = fix?.corrected ?? (review.review_type !== "github" ? review.improved_code : null);
  const issues = useMemo(() => review.findings.map((issue, index) => ({ ...issue, issue_id: index }))
    .filter((f) => f.file === file?.path || (file?.path === "snippet" && !f.file)), [review.findings, file?.path]);
  const unlocated = review.findings.filter((f) => !available.some((file) => file.path === f.file) && !(review.review_type !== "github" && !f.file));
  const actionable = proposal.valid && fix && onSelect && !disabled;
  const selected = accepted.includes(file?.path);
  const decision = selected ? "Accepted locally" : rejected.includes(file?.path) ? "Rejected locally" : "Not selected";
  return (
    <div className="review-workspace" aria-label="Interactive code review">
      <div className="workspace-heading"><div><h2>Code Comparison</h2><p>Inspect the source, proposed changes and line-linked findings.</p></div>
        {onSelect && <button className="button secondary small" disabled={disabled || !proposal.valid || !proposal.files?.length} onClick={() => onSelect("all")}><Check size={15} /> Accept All Fixes</button>}
      </div>
      <ErrorMessage message={error} />
      <div className="workspace-files" role="group" aria-label="Review files">
        {available.map((f) => <button key={f.path} className={"workspace-file " + (f.path === file?.path ? "selected" : "")} aria-pressed={f.path === file?.path}
          onClick={() => { setPath(f.path); setFocus(null); }}><FileCode2 size={15} />{f.path}<span>{review.findings.filter((i) => i.file === f.path).length}</span></button>)}
      </div>
      {!file && <p className="field-hint">Loading saved source files. Older multi-file reviews require a fresh review.</p>}
      {file && <>
        <div className="workspace-code-heading"><div><h3>{file.path}</h3><p>{fix ? proposal.valid ? "Validated proposal · inspect partial and skipped checks" : "Unvalidated proposal" : corrected ? "AI suggestion · not yet validated as a fix proposal" : "No corrected code has been generated for this file"}</p></div>
          {corrected != null && <CopyCodeButton code={corrected} label="Copy Corrected Code" />}</div>
        {fix && <div className="workspace-selection"><span>{decision}</span><p>Fixes are selected as a file group{fix.issue_ids?.length ? ` covering ${fix.issue_ids.length} issue(s)` : ""}. Acceptance does not publish code.</p>
          <button className="button secondary small" disabled={!actionable} onClick={() => onSelect("accept", file.path)}><Check size={14} /> Accept Fix</button>
          <button className="button secondary small" disabled={!actionable} onClick={() => onSelect("reject", file.path)}><X size={14} /> Reject Fix</button></div>}
        <div className="comparison-labels"><span>Original code</span><span>{corrected != null ? "Corrected code proposal" : "Original code · no replacement available"}</span></div>
        <CodeComparison key={file.path} original={file.code} corrected={corrected ?? file.code} language={file.language}
          issues={issues} focusedLine={focus} onAccept={actionable ? () => onSelect("accept", file.path) : undefined}
          onReject={actionable ? () => onSelect("reject", file.path) : undefined} />
        {fix?.diff && <details className="fix-diff"><summary>Git-style diff with line numbers</summary><pre>{fix.diff.split("\n").map((line, i) => <span key={i} className={line.startsWith("+") ? "diff-added" : line.startsWith("-") ? "diff-removed" : ""}>{line}{"\n"}</span>)}</pre></details>}
        <div className="workspace-findings" aria-label="Line-linked issue explanations">
          {issues.map((issue) => <details key={issue.issue_id} className="workspace-issue" data-line={issue.line || "unconfirmed"}>
            <summary><span className={"badge " + issue.severity}>{issue.severity}</span><MarkdownContent inline>{issue.title}</MarkdownContent><span>{issue.line ? `Line ${issue.line}` : "Location unconfirmed"}</span></summary>
            <div className="issue-evidence"><span>{issue.category}</span><span>{sourceLabel(issue.source)}</span><span>{file.path}{issue.line ? `:${issue.line}` : ""}</span></div>
            <h4>Problem description</h4><MarkdownContent>{issue.title}</MarkdownContent>
            <h4>Why this is a problem</h4><MarkdownContent language={file.language}>{issue.description}</MarkdownContent>
            <h4>Suggested solution</h4><MarkdownContent language={file.language}>{issue.suggestion}</MarkdownContent>
            {fix?.issue_ids?.includes(issue.issue_id) ? <details><summary>Corrected code for this fix group</summary><CodeBlock code={fix.corrected} language={file.language} /></details> : <p className="field-hint">No validated replacement is attached to this issue.</p>}
            {issue.line && issue.line <= file.code.split("\n").length && <button className="text-link" onClick={() => setFocus(issue.line)}>View Explanation at Line {issue.line}</button>}
          </details>)}
          {!issues.length && <p className="field-hint">No findings are located in this file. This is not a correctness guarantee.</p>}
        </div>
      </>}
      {!!unlocated.length && <details><summary>Findings without a confirmed file location ({unlocated.length})</summary>{unlocated.map((issue, i) => <div key={i}><strong>{issue.severity} · {issue.title}</strong><p>{sourceLabel(issue.source)} · {issue.category}</p><MarkdownContent>{issue.description}</MarkdownContent><MarkdownContent>{issue.suggestion}</MarkdownContent></div>)}</details>}
    </div>
  );
}
