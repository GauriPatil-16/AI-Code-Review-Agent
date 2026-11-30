import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ThemeProvider } from "../../context/ThemeContext";
import ReviewWorkspace from "./ReviewWorkspace";
import FixPanel from "./FixPanel";
import { api } from "../../services/api";

vi.mock("./CodeEditor", () => ({
  default: ({ value }) => <pre>{value}</pre>,
  CodeComparison: ({ original, corrected, language, focusedLine }) => <div aria-label="Original and corrected code comparison" data-language={language} data-focus={focusedLine}><pre>{original}</pre><pre>{corrected}</pre></div>,
}));
vi.mock("../../services/api", () => ({ api: { reviewFiles: vi.fn(), fixForReview: vi.fn(), selectFixes: vi.fn(), decideFix: vi.fn(), retryFix: vi.fn(), mergePreview: vi.fn() }, displayMessage: (s) => s }));

const files = [{path: "a.py", code: "def mean(xs):\n    return sum(xs)/len(xs)", language: "python"}, {path: "b.js", code: "const answer = 1;", language: "javascript"}];
const review = {id: "review-a", review_type: "github", findings: [{file: "a.py", line: 2, title: "Empty input", severity: "high", category: "bug", source: "groq", description: "Empty input divides by zero.", suggestion: "Add a guard."}, {file: "b.js", line: 1, title: "Unused value", severity: "low", category: "quality", source: "ruff", description: "Example fixture description.", suggestion: "Remove it."}]};
const proposal = {valid: true, source: {repository: "acme/repo", branch: "feature", sha: "a".repeat(40)}, files: files.map((f, i) => ({path: f.path, original: f.code, corrected: i ? "export const answer = 1;" : "def mean(xs):\n    return sum(xs)/len(xs) if xs else 0", language: f.language, issue_ids: [i], explanation: "Correct the issue.", diff: "@@ -1 +1 @@\n-old\n+new"})), validation: [], errors: []};
const workflow = {id: "fix-a", status: "Awaiting Approval", proposal_hash: "a".repeat(64), proposal};
const wrap = (view) => render(<ThemeProvider>{view}</ThemeProvider>);
beforeEach(() => {
  vi.resetAllMocks();
  window.matchMedia = vi.fn(() => ({matches: false}));
  api.reviewFiles.mockResolvedValue(files);
  api.fixForReview.mockResolvedValue(workflow);
});

describe("Interactive review workspace", () => {
  it("previews the target and confirms updating and merging the whole PR explicitly", async () => {
    const target = {repository: "acme/repo", branch: "main", sha: "f".repeat(40)};
    api.mergePreview.mockResolvedValue({proposal_hash: workflow.proposal_hash, target, pr_url: "https://github.com/acme/repo/pull/1"});
    api.decideFix.mockResolvedValue({...workflow, status: "Approved", publish_mode: "update_and_merge", merge_target: target});
    wrap(<FixPanel review={review} />);
    fireEvent.click(await screen.findByRole("button", {name: "Select All Proposed Fixes"}));
    fireEvent.click(screen.getByRole("button", {name: "Update & Merge Pull Request"}));
    const dialog = await screen.findByRole("dialog", {name: "Confirm update and merge"});
    expect(dialog).toHaveTextContent("acme/repo:main");
    expect(dialog).toHaveTextContent("entire pull request, including its other changes");
    expect(dialog).toHaveTextContent(target.sha);
    expect(api.decideFix).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", {name: "Confirm Update & Merge"}));
    await waitFor(() => expect(api.decideFix).toHaveBeenCalledExactlyOnceWith("fix-a", {decision: "approve", proposal_hash: workflow.proposal_hash, publish_mode: "update_and_merge", merge_target: target}));
  });
  it("cancels a merge preview without recording approval", async () => {
    api.mergePreview.mockResolvedValue({proposal_hash: workflow.proposal_hash, target: {repository: "acme/repo", branch: "main", sha: "f".repeat(40)}});
    wrap(<FixPanel review={review} />);
    fireEvent.click(await screen.findByRole("button", {name: "Select All Proposed Fixes"}));
    fireEvent.click(screen.getByRole("button", {name: "Update & Merge Pull Request"}));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", {name: "Cancel"}));
    expect(api.decideFix).not.toHaveBeenCalled();
  });
  it("shows merge permission errors before confirmation without publishing", async () => {
    api.mergePreview.mockRejectedValue(new Error("The GitHub account cannot merge into the target repository."));
    wrap(<FixPanel review={review} />);
    fireEvent.click(await screen.findByRole("button", {name: "Select All Proposed Fixes"}));
    fireEvent.click(screen.getByRole("button", {name: "Update & Merge Pull Request"}));
    expect(await screen.findByRole("alert")).toHaveTextContent("cannot merge");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.decideFix).not.toHaveBeenCalled();
  });
  it("shows only a verified merge receipt as merged", async () => {
    api.fixForReview.mockResolvedValue({...workflow, status: "Pull Request Merged", merge_target: {repository: "acme/repo", branch: "main"}, merge_commit_sha: "9".repeat(40), pr_url: "https://github.com/acme/repo/pull/1"});
    wrap(<FixPanel review={review} />);
    expect(await screen.findByRole("link", {name: "View Merged Pull Request"})).toHaveAttribute("href", "https://github.com/acme/repo/pull/1");
    expect(screen.getByRole("link", {name: "View Merge Commit"})).toHaveAttribute("href", "https://github.com/acme/repo/commit/" + "9".repeat(40));
    expect(screen.queryByRole("link", {name: "View Updated Pull Request"})).not.toBeInTheDocument();
  });
  it("confirms the repository, source branch and all files before approving a direct update", async () => {
    api.decideFix.mockResolvedValue({...workflow, status: "Approved", publish_mode: "update_branch", decision: "approve"});
    wrap(<FixPanel review={review} />);
    fireEvent.click(await screen.findByRole("button", {name: "Select All Proposed Fixes"}));
    fireEvent.click(screen.getByRole("button", {name: "Approve & Update GitHub"}));
    const dialog = screen.getByRole("dialog", {name: "Confirm GitHub branch update"});
    for (const value of ["acme/repo", "feature", "a.py", "b.js", workflow.proposal_hash]) expect(dialog).toHaveTextContent(value);
    expect(api.decideFix).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", {name: "Confirm Approval"}));
    await waitFor(() => expect(api.decideFix).toHaveBeenCalledExactlyOnceWith("fix-a", {decision: "approve", proposal_hash: workflow.proposal_hash, publish_mode: "update_branch"}));
  });
  it("cancels direct update confirmation without publishing", async () => {
    wrap(<FixPanel review={review} />);
    fireEvent.click(await screen.findByRole("button", {name: "Select All Proposed Fixes"}));
    fireEvent.click(screen.getByRole("button", {name: "Approve & Update GitHub"}));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", {name: "Cancel"}));
    expect(api.decideFix).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  it("shows only a verified update's SHA and existing PR and commit links", async () => {
    api.fixForReview.mockResolvedValue({...workflow, status: "GitHub Updated", publish_mode: "update_branch", commit_sha: "c".repeat(40), pr_url: "https://github.com/acme/repo/pull/1"});
    wrap(<FixPanel review={review} />);
    expect(await screen.findByRole("link", {name: "View Updated Pull Request"})).toHaveAttribute("href", "https://github.com/acme/repo/pull/1");
    expect(screen.getByRole("link", {name: "View Commit on GitHub"})).toHaveAttribute("href", "https://github.com/acme/repo/commit/" + "c".repeat(40));
    expect(screen.getByText("c".repeat(40))).toBeInTheDocument();
    expect(screen.queryByText("Pull request created successfully.")).not.toBeInTheDocument();
  });
  it("shows actual update progress without claiming success", async () => {
    api.fixForReview.mockResolvedValue({...workflow, status: "Updating GitHub", publish_mode: "update_branch"});
    wrap(<FixPanel review={review} />);
    expect(await screen.findByText("Updating GitHub...")).toBeInTheDocument();
    expect(screen.queryByRole("link", {name: "View Updated Pull Request"})).not.toBeInTheDocument();
  });
  it("keeps a failed direct update's separate fix PR behind fresh confirmation", async () => {
    api.fixForReview.mockResolvedValue({...workflow, status: "Failed", decision: "approve", publish_mode: "update_branch", error: "The source branch is protected."});
    api.decideFix.mockResolvedValue({...workflow, status: "Approved", publish_mode: "fix_pr"});
    wrap(<FixPanel review={review} />);
    fireEvent.click(await screen.findByRole("button", {name: "Select All Proposed Fixes"}));
    fireEvent.click(screen.getByRole("button", {name: "Approve & Create Pull Request"}));
    expect(screen.getByRole("dialog", {name: "Confirm pull request creation"})).toBeInTheDocument();
    expect(api.decideFix).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", {name: "Confirm Approval"}));
    await waitFor(() => expect(api.decideFix).toHaveBeenCalledExactlyOnceWith("fix-a", {decision: "approve", proposal_hash: workflow.proposal_hash}));
  });
  it.each(["main", "master"])("disables direct publication for %s", async (branch) => {
    api.fixForReview.mockResolvedValue({...workflow, proposal: {...proposal, source: {...proposal.source, branch}}});
    wrap(<FixPanel review={review} />);
    expect(await screen.findByRole("button", {name: "Approve & Update GitHub"})).toBeDisabled();
    expect(screen.getByRole("button", {name: "Approve & Create Pull Request"})).toBeEnabled();
  });
  it.each(["light", "dark"])("shows original/replacement and file navigation in %s mode", async (theme) => {
    localStorage.setItem("theme", theme);
    wrap(<ReviewWorkspace review={review} proposal={proposal} />);
    await screen.findByRole("button", {name: /b.js/});
    const comparison = screen.getByLabelText("Original and corrected code comparison");
    expect(comparison).toHaveAttribute("data-language", "python");
    expect(comparison.querySelectorAll("pre")[1].textContent).toBe(proposal.files[0].corrected);
    fireEvent.click(screen.getByRole("button", {name: /b.js/}));
    expect(screen.getByLabelText("Original and corrected code comparison")).toHaveAttribute("data-language", "javascript");
    expect(screen.getByLabelText("Original and corrected code comparison")).toHaveTextContent("export const answer = 1;");
    expect(document.documentElement.dataset.theme).toBe(theme);
  });
  it("expands issue evidence and focuses a confirmed original line", async () => {
    wrap(<ReviewWorkspace review={review} proposal={proposal} />);
    const summary = await screen.findByText("Empty input", {selector: ".workspace-issue summary .markdown-inline span"});
    fireEvent.click(summary);
    const issue = summary.closest("details");
    // jsdom's native details toggle is explicitly set for role queries.
    issue.open = true;
    expect(within(issue).getByText("AI")).toBeInTheDocument();
    expect(within(issue).getByText("bug")).toBeInTheDocument();
    expect(within(issue).getByText("Empty input divides by zero.")).toBeInTheDocument();
    fireEvent.click(within(issue).getByRole("button", {name: "View Explanation at Line 2"}));
    expect(screen.getByLabelText("Original and corrected code comparison")).toHaveAttribute("data-focus", "2");
  });
  it("accepts/rejects file groups locally without approving or publishing", async () => {
    const select = vi.fn();
    wrap(<ReviewWorkspace review={review} proposal={proposal} onSelect={select} />);
    fireEvent.click(await screen.findByRole("button", {name: "Accept Fix"}));
    expect(select).toHaveBeenLastCalledWith("accept", "a.py");
    fireEvent.click(screen.getByRole("button", {name: "Reject Fix"}));
    expect(select).toHaveBeenLastCalledWith("reject", "a.py");
    fireEvent.click(screen.getByRole("button", {name: "Accept All Fixes"}));
    expect(select).toHaveBeenLastCalledWith("all");
    expect(api.decideFix).not.toHaveBeenCalled();
  });
  it("copies corrected code without changing indentation", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {configurable: true, value: {writeText}});
    wrap(<ReviewWorkspace review={review} proposal={proposal} />);
    fireEvent.click(await screen.findByRole("button", {name: "Copy Corrected Code"}));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(proposal.files[0].corrected));
  });
  it("does not invent line locations or enable acceptance for unvalidated changes", async () => {
    wrap(<ReviewWorkspace review={{...review, findings: [{...review.findings[0], line: 999}]}} proposal={{...proposal, valid: false}} onSelect={vi.fn()} />);
    await screen.findByRole("button", {name: /a.py/});
    expect(screen.getByRole("button", {name: "Accept Fix"})).toBeDisabled();
    expect(screen.queryByRole("button", {name: "View Explanation at Line 999"})).not.toBeInTheDocument();
  });
  it("revalidates a reduced selection and waits for a new explicit confirmation", async () => {
    const selected = {...workflow, proposal_hash: "b".repeat(64), proposal: {...proposal, files: [proposal.files[1]]}};
    api.fixForReview.mockResolvedValue(workflow);
    api.selectFixes.mockImplementation(async () => {
      api.fixForReview.mockResolvedValue(selected);
      return selected;
    });
    wrap(<FixPanel review={review} />);
    const all = await screen.findByRole("button", {name: "Accept All Fixes"});
    fireEvent.click(all);
    fireEvent.click(screen.getByRole("button", {name: "Reject Fix"}));
    fireEvent.click(screen.getByRole("button", {name: "Approve & Create Pull Request"}));
    expect(screen.getByRole("alert")).toHaveTextContent("Validate the selected fixes before approving");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.decideFix).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", {name: "Validate Selected Fixes"}));
    await waitFor(() => expect(api.selectFixes).toHaveBeenCalledWith("fix-a", {proposal_hash: workflow.proposal_hash, paths: ["b.js"]}));
    await screen.findByText(/Ready for your final confirmation/);
    expect(api.decideFix).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", {name: "Approve & Create Pull Request"}));
    expect(screen.getByRole("dialog")).toHaveTextContent(selected.proposal_hash);
    expect(api.decideFix).not.toHaveBeenCalled();
  });
});
