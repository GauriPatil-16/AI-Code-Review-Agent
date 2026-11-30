import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ThemeProvider } from "./context/ThemeContext";
import ThemeToggle from "./components/common/ThemeToggle";
import ReviewForm from "./components/review/ReviewForm";
import AIAssistant from "./pages/AIAssistant";
import ReviewResults from "./components/review/ReviewResults";
import ChatWindow from "./components/assistant/ChatWindow";
import MarkdownContent from "./components/common/MarkdownContent";
import FixPanel from "./components/review/FixPanel";
import GitHubReviewPanel from "./components/review/GitHubReviewPanel";
import App from "./App";
import { api, displayMessage, reviewNotices } from "./services/api";

vi.mock("./components/review/CodeEditor", () => ({
  CodeComparison: ({ original, corrected }) => <div aria-label="Original and corrected code comparison"><pre>{original}</pre><pre>{corrected}</pre></div>,
  default: ({ value, onChange, readOnly }) => (
    <textarea
      aria-label="Source editor"
      value={value}
      readOnly={readOnly}
      onChange={(e) => onChange?.(e.target.value)}
    />
  ),
}));
vi.mock("./components/dashboard/ReviewChart", () => ({
  default: () => <div>Review activity chart</div>,
}));
vi.mock("./services/api", async (importOriginal) => ({
  ...(await importOriginal()),
  api: {
    authSession: vi.fn(),
    logout: vi.fn(),
    reviewCode: vi.fn(),
    reviewPR: vi.fn(),
    startCodeReview: vi.fn(),
    startPRReview: vi.fn(),
    workflow: vi.fn(),
    reviewFiles: vi.fn(),
    selectFixes: vi.fn(),
    chat: vi.fn(),
    stats: vi.fn(),
    activity: vi.fn(),
    reviews: vi.fn(),
    review: vi.fn(),
    deleteReview: vi.fn(),
    status: vi.fn(),
    tests: vi.fn(),
    startFix: vi.fn(),
    fixForReview: vi.fn(),
    fix: vi.fn(),
    decideFix: vi.fn(),
    retryFix: vi.fn(),
    githubReview: vi.fn(),
    previewGitHubReview: vi.fn(),
    publishGitHubReview: vi.fn(),
    reconcileGitHubReview: vi.fn(),
  },
  downloadReview: vi.fn(),
}));

const sample = {
  id: "test-review",
  title: "Python code review",
  language: "python",
  created_at: "2026-11-23T12:00:00Z",
  summary: "The empty list needs a guard.",
  original_code: "def mean(xs): return sum(xs)/len(xs)",
  improved_code: "def mean(xs): return sum(xs)/len(xs) if xs else 0",
  findings: [
    {
      title: "Empty input",
      severity: "medium",
      category: "bug",
      source: "groq",
      file: "snippet",
      line: 1,
      description: "Empty input causes division by zero.",
      suggestion: "Check for an empty list first.",
    },
  ],
  warnings: [
    "RAG skipped: no repository context provided.",
    "Semgrep unavailable; security scan skipped. On Windows use Docker or WSL.",
  ],
  context_sources: ["guidelines.md@0"],
};
const wrap = (ui, path = "/") =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <ThemeProvider>{ui}</ThemeProvider>
    </MemoryRouter>,
  );
beforeEach(() => {
  vi.resetAllMocks();
  api.authSession.mockResolvedValue({required: false, authenticated: false, user: null});
  window.matchMedia = vi.fn(() => ({ matches: false }));
  api.stats.mockResolvedValue({
    total_reviews: 0,
    bugs: 0,
    security: 0,
    improvements: 0,
    severity: { critical: 0, high: 0, medium: 0, low: 0 },
  });
  api.activity.mockResolvedValue([]);
  api.reviews.mockResolvedValue([]);
  api.fixForReview.mockResolvedValue(null);
  api.githubReview.mockResolvedValue(null);
  api.workflow.mockResolvedValue(null);
  api.reviewFiles.mockResolvedValue([]);
  const completed = async (result) => {
    const review = await result;
    api.review.mockResolvedValue(review);
    return {review_id: review.id, mode: review.review_type || "code", status: "Completed", started_at: 1, finished_at: 2, updated_at: 2, last_event_id: 1, stages: [], metrics: {review_saved: true}, error: null};
  };
  api.startCodeReview.mockImplementation((body) => completed(api.reviewCode(body)));
  api.startPRReview.mockImplementation((body) => completed(api.reviewPR(body)));
  api.status.mockResolvedValue({
    groq_connected: true,
    groq_status: "Connected (model accessible)",
    model: "internal-model",
    github_configured: false,
  });
});

describe("GitHub review publishing", () => {
  const review = { ...sample, review_type: "github", source_reference: "https://github.com/acme/base/pull/12" };
  const publication = {
    review_id: sample.id, status: "Preview", proposal_hash: "a".repeat(64), github_url: null, error: null,
    proposal: {
      pr_url: review.source_reference, commit_id: "b".repeat(40), base_sha: "c".repeat(40),
      body: "## Review summary\nTotal issues detected: **1**\nTests skipped.",
      comments: [{ path: "main.py", line: 2, side: "RIGHT", body: "### [High] Empty input\n\nAdd an empty-list guard." }],
      summary_only_count: 0,
    },
  };
  async function showPreview() {
    api.previewGitHubReview.mockResolvedValue(publication);
    wrap(<GitHubReviewPanel review={review} />);
    const button = await screen.findByRole("button", { name: "Preview GitHub Comments" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    await screen.findByRole("button", { name: "Post Review to GitHub" });
  }
  it("previews the exact summary and inline comments without publishing", async () => {
    await showPreview();
    expect(screen.getByText("main.py · Line 2 · RIGHT")).toBeInTheDocument();
    expect(screen.getByText("Tests skipped.", { exact: false })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /View reviewed GitHub pull request/ })).toHaveAttribute("href", review.source_reference);
    expect(api.publishGitHubReview).not.toHaveBeenCalled();
  });
  it("requires confirmation and submits only approval plus the displayed hash", async () => {
    await showPreview();
    api.publishGitHubReview.mockResolvedValue({ ...publication, status: "Published", github_url: review.source_reference + "#pullrequestreview-81" });
    fireEvent.click(screen.getByRole("button", { name: "Post Review to GitHub" }));
    expect(screen.getByRole("dialog")).toHaveTextContent(publication.proposal.commit_id);
    expect(api.publishGitHubReview).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm & Post Review" }));
    await screen.findByText("Review posted to GitHub successfully.");
    expect(api.publishGitHubReview).toHaveBeenCalledWith(review.id, { approved: true, proposal_hash: publication.proposal_hash });
    expect(screen.getByRole("link", { name: /View posted review/ })).toHaveAttribute("href", review.source_reference + "#pullrequestreview-81");
    expect(screen.queryByRole("button", { name: "Post Review to GitHub" })).not.toBeInTheDocument();
  });
  it("cancels without sending an approval", async () => {
    await showPreview();
    fireEvent.click(screen.getByRole("button", { name: "Post Review to GitHub" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.publishGitHubReview).not.toHaveBeenCalled();
  });
  it("disables duplicate submissions while publishing", async () => {
    await showPreview();
    api.publishGitHubReview.mockImplementation(() => new Promise(() => {}));
    fireEvent.click(screen.getByRole("button", { name: "Post Review to GitHub" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm & Post Review" }));
    expect(screen.getByRole("button", { name: "Posting review..." })).toBeDisabled();
    expect(api.publishGitHubReview).toHaveBeenCalledTimes(1);
  });
  it("reloads uncertain failure status and offers reconciliation instead of reposting", async () => {
    await showPreview();
    api.publishGitHubReview.mockRejectedValue(new Error("GitHub review request timed out."));
    api.githubReview.mockResolvedValue({ ...publication, status: "Uncertain" });
    api.reconcileGitHubReview.mockResolvedValue({ ...publication, status: "Published", github_url: review.source_reference + "#pullrequestreview-81" });
    fireEvent.click(screen.getByRole("button", { name: "Post Review to GitHub" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm & Post Review" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Check publishing status");
    const check = await screen.findByRole("button", { name: "Check publishing status" });
    expect(screen.queryByRole("button", { name: "Post Review to GitHub" })).not.toBeInTheDocument();
    fireEvent.click(check);
    await screen.findByText("Review posted to GitHub successfully.");
    expect(api.reconcileGitHubReview).toHaveBeenCalledWith(review.id);
    expect(api.publishGitHubReview).toHaveBeenCalledTimes(1);
  });
  it("shows actionable permission failures and lets the user confirm a retry", async () => {
    await showPreview();
    api.publishGitHubReview.mockRejectedValue(new Error("GitHub permission denied."));
    api.githubReview.mockResolvedValue({ ...publication, status: "Failed", error: "GitHub permission denied." });
    fireEvent.click(screen.getByRole("button", { name: "Post Review to GitHub" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm & Post Review" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("GitHub permission denied");
    await waitFor(() => expect(screen.getByRole("button", { name: "Post Review to GitHub" })).toBeEnabled());
  });
  it("loads existing published state after a page refresh", async () => {
    api.githubReview.mockResolvedValue({ ...publication, status: "Published", github_url: review.source_reference + "#pullrequestreview-81" });
    wrap(<GitHubReviewPanel review={review} />);
    await screen.findByText("Review posted to GitHub successfully.");
    expect(api.previewGitHubReview).not.toHaveBeenCalled();
    expect(api.publishGitHubReview).not.toHaveBeenCalled();
  });
});

describe("Theme", () => {
  it("switches without reload and persists", () => {
    wrap(<ThemeToggle />);
    fireEvent.click(
      screen.getByRole("button", { name: "Switch to dark mode" }),
    );
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("theme")).toBe("dark");
  });
  it("restores saved preference", () => {
    localStorage.setItem("theme", "dark");
    wrap(<ThemeToggle />);
    expect(
      screen.getByRole("button", { name: "Switch to light mode" }),
    ).toBeInTheDocument();
  });
  it("uses system theme on first visit", () => {
    window.matchMedia = vi.fn(() => ({ matches: true }));
    wrap(<ThemeToggle />);
    expect(document.documentElement.dataset.theme).toBe("dark");
  });
});

describe("Review forms and results", () => {
  it("requires code and preserves language and instructions in the API payload", () => {
    const submit = vi.fn();
    wrap(<ReviewForm tab="code" onSubmit={submit} />);
    expect(screen.getByRole("button", { name: "Review Code" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Source editor"), {
      target: { value: "print(1)" },
    });
    fireEvent.change(screen.getByLabelText("Language"), {
      target: { value: "javascript" },
    });
    fireEvent.change(screen.getByLabelText(/Review focus/), {
      target: { value: "check bugs" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Review Code" }));
    expect(submit).toHaveBeenCalledWith({
      code: "print(1)",
      language: "javascript",
      instructions: "check bugs",
    });
  });
  it("submits the PR URL through the existing route", async () => {
    api.reviewPR.mockResolvedValue({
      ...sample,
      review_type: "github",
      improved_code: "",
    });
    wrap(<App />, "/review?tab=github");
    fireEvent.change(await screen.findByLabelText("GitHub pull request URL"), {
      target: { value: "https://github.com/a/b/pull/1" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Review Pull Request" }),
    );
    expect(
      await screen.findByRole("heading", { name: "Review Summary" }),
    ).toBeInTheDocument();
    expect(api.reviewPR).toHaveBeenCalledWith({
      url: "https://github.com/a/b/pull/1",
      instructions: "",
    });
  });
  it("shows readable results and honest coverage warnings without internal labels", async () => {
    api.reviewCode.mockResolvedValue(sample);
    wrap(<App />, "/review");
    fireEvent.change(await screen.findByLabelText("Source editor"), {
      target: { value: sample.original_code },
    });
    fireEvent.click(screen.getByRole("button", { name: "Review Code" }));
    expect(
      await screen.findByRole("heading", { name: "Review Summary" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: /Issues Found/ }),
    ).toHaveTextContent("1");
    expect(screen.getByText("Severity")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Explanation" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Suggested Fix")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Improved Code" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Some automated checks weren't available/),
    ).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(
      /Groq|Semgrep|RAG|guidelines.md@0/,
    );
  });
  it("renders a useful error without leaking configuration details", async () => {
    api.reviewCode.mockRejectedValue(
      new Error("Set GROQ_API_KEY in backend/.env and restart the backend."),
    );
    wrap(<App />, "/review");
    fireEvent.change(await screen.findByLabelText("Source editor"), {
      target: { value: "pass" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Review Code" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Check Connection Status in Settings",
    );
    expect(document.body.textContent).not.toMatch(
      /GROQ_API_KEY|backend\/\.env/,
    );
  });
  it("shows loading and prevents duplicate submissions", async () => {
    let resolveReview;
    api.reviewCode.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveReview = resolve;
        }),
    );
    wrap(<App />, "/review");
    fireEvent.change(await screen.findByLabelText("Source editor"), {
      target: { value: "pass" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Review Code" }));
    expect(screen.getByRole("button", { name: /Reviewing/ })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("Reviewing your code");
    resolveReview(sample);
    await screen.findByRole("heading", { name: "Review Summary" });
    expect(api.reviewCode).toHaveBeenCalledTimes(1);
  });
});

describe("Dashboard and history", () => {
  it("shows zero values and a helpful empty state", async () => {
    wrap(<App />);
    expect(await screen.findByText("No reviews yet")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Start New Review" }),
    ).toHaveAttribute("href", "/review");
    expect(
      screen.getByText("Review code. Find issues. Improve faster."),
    ).toBeInTheDocument();
  });
  it("counts all findings for Issues Found, including security and suggestions", async () => {
    api.stats.mockResolvedValue({
      total_reviews: 2,
      bugs: 1,
      security: 2,
      improvements: 4,
      severity: { critical: 1, high: 1, medium: 1, low: 4 },
    });
    wrap(<App />);
    const label = await screen.findByText("Issues Found", {
      selector: ".stat-top span",
    });
    expect(label.closest(".stat-card")).toHaveTextContent("7");
    expect(
      screen
        .getByText("Suggestions", { selector: ".stat-top span" })
        .closest(".stat-card"),
    ).toHaveTextContent("4");
  });
  it("searches, views and deletes saved reviews", async () => {
    api.reviews.mockResolvedValue([sample]);
    api.review.mockResolvedValue(sample);
    api.deleteReview.mockResolvedValue(undefined);
    vi.spyOn(window, "confirm").mockReturnValue(true);
    wrap(<App />, "/history");
    await screen.findByText("Python code review");
    fireEvent.change(screen.getByRole("textbox", { name: "Search reviews" }), {
      target: { value: "Python" },
    });
    await waitFor(() =>
      expect(api.reviews).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: "Python" }),
      ),
    );
    fireEvent.click(await screen.findByRole("button", { name: "View Review" }));
    await screen.findByRole("heading", { name: "Review Summary" });
    api.reviews.mockResolvedValue([]);
    fireEvent.click(
      screen.getByRole("button", { name: "Delete Python code review" }),
    );
    await waitFor(() =>
      expect(api.deleteReview).toHaveBeenCalledWith("test-review"),
    );
    expect(await screen.findByText("No reviews found")).toBeInTheDocument();
    window.confirm.mockRestore();
  });
});

describe("Assistant", () => {
  it.each([
    ["Explain Code", "Explain Code"],
    ["Find Bugs", "Find Bugs"],
    ["Fix Code", "Fix Code"],
    ["Improve Code", "Optimize Code"],
    ["Generate Tests", "Generate Unit Tests"],
    ["Check Security", "Security Review"],
  ])("maps %s to the existing %s API action", async (label, value) => {
    api.chat.mockResolvedValue({ content: "Check your input." });
    wrap(<AIAssistant />);
    expect(
      within(screen.getByRole("group", { name: "Quick actions" })).getAllByRole(
        "button",
      ),
    ).toHaveLength(6);
    fireEvent.click(screen.getByRole("button", { name: label }));
    fireEvent.change(screen.getByLabelText("Message the coding assistant"), {
      target: { value: "Help me with this code." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Check your input.");
    expect(api.chat).toHaveBeenCalledWith(
      expect.objectContaining({ action: value }),
    );
  });
  it("keeps custom prompts, conversation context, and Clear Chat functional", async () => {
    api.chat.mockResolvedValue({ content: "This function adds numbers." });
    wrap(<AIAssistant />);
    fireEvent.change(screen.getByLabelText("Message the coding assistant"), {
      target: { value: "Write an add function." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("This function adds numbers.");
    fireEvent.change(screen.getByLabelText("Message the coding assistant"), {
      target: { value: "What about negative numbers?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(api.chat).toHaveBeenCalledTimes(2));
    expect(api.chat.mock.calls[1][0].messages).toHaveLength(3);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Clear Chat" })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Clear Chat" }));
    expect(JSON.parse(sessionStorage.getItem("assistant"))).toEqual([]);
    expect(screen.getByText("How can I help?")).toBeInTheDocument();
  });
});

describe("All five pages", () => {
  it.each([
    ["/", "AI Code Review Agent"],
    ["/review", "Code Review"],
    ["/assistant", "AI Assistant"],
    ["/history", "Review History"],
    ["/settings", "Settings"],
  ])("keeps %s simple in both themes", async (path, heading) => {
    wrap(<App />, path);
    await screen.findByRole("heading", { name: heading, level: 1 });
    const navigation = screen.getByRole("navigation", {
      name: "Main navigation",
    });
    expect(
      within(navigation)
        .getAllByRole("link")
        .map((link) => link.textContent),
    ).toEqual([
      "Dashboard",
      "Code Review",
      "AI Assistant",
      "Review History",
      "Settings",
    ]);
    if (path === "/settings") {
      await screen.findByText("Connected");
      for (const title of [
        "Appearance",
        "Connection Status",
        "GitHub Integration",
        "About",
      ])
        expect(
          screen.getByRole("heading", { name: title }),
        ).toBeInTheDocument();
    }
    expect(document.body.textContent).not.toMatch(
      /RiSE|Capstone|Groq|Review Studio|ReviewStudio|FastAPI|LangGraph|SQLite|Chroma|MCP|internal-model|Project No/,
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Switch to dark mode" }),
    );
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("theme")).toBe("dark");
    expect(document.body.textContent).not.toMatch(/Powered by|Built with/);
    fireEvent.click(
      screen.getByRole("button", { name: "Switch to light mode" }),
    );
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});

describe("Plain-language service messages", () => {
  it("distinguishes a skipped file from a failed review request", () => {
    const notices = reviewNotices([
      "docs/release-notes.md: source too large or unsupported encoding; omitted.",
    ]);
    expect(notices).toEqual([
      "docs/release-notes.md wasn't reviewed because its size or format isn't supported.",
    ]);
    expect(notices.join(" ")).not.toContain("This request is too large");
  });
  it("keeps actionable provider errors without advertising implementation", () => {
    for (const message of [
      "Groq rate limit reached",
      "Groq request timed out",
      "Groq rejected this review as too large",
      "Set GROQ_API_KEY",
      "Groq could not complete the request",
    ]) {
      expect(displayMessage(message)).not.toMatch(/Groq|API_KEY|backend/);
    }
    expect(displayMessage("Review not found.")).toBe("Review not found.");
  });
  it("deduplicates incomplete-check warnings without hiding coverage gaps", () => {
    expect(
      reviewNotices([
        "RAG skipped: no repository context provided.",
        "Ruff unavailable; Python lint scan skipped.",
        "Semgrep unavailable; security scan skipped.",
      ]),
    ).toEqual([
      "Some automated checks weren't available. This review may be incomplete.",
    ]);
  });
});

describe("AI response formatting", () => {
  const fixedCode = "def mean(xs):\n    if not xs:\n        return 0\n    return sum(xs) / len(xs)\n";

  it.each(["light", "dark"])("renders structured review fields and copies indented fixes in %s mode", async (theme) => {
    localStorage.setItem("theme", theme);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const { container } = wrap(<ReviewResults review={{
      ...sample,
      summary: "**Check input** before dividing. <svg><text>unwanted icon text</text></svg>",
      findings: [{
        ...sample.findings[0],
        title: "**Empty input** in `mean`",
        severity: "high",
        line: 7,
        description: "An **empty list** fails.\n\n- Validate `xs`\n- Handle empty input",
        suggestion: "Add a guard:\n\n~~~python\n" + fixedCode + "~~~",
      }],
    }} />);
    container.querySelector(".legacy-findings").open = true;
    const renderedIssue = within(container.querySelector(".issue-card"));
    expect(document.documentElement.dataset.theme).toBe(theme);
    expect(screen.getByRole("heading", { name: "Empty input in mean" })).toBeInTheDocument();
    expect(renderedIssue.getByText("high", { selector: ".badge" })).toHaveClass("badge", "high");
    expect(renderedIssue.getByText(/Line 7/)).toBeInTheDocument();
    expect(renderedIssue.getByText("empty list", { selector: "strong" })).toBeInTheDocument();
    expect(renderedIssue.getAllByRole("listitem")).toHaveLength(2);
    expect(document.body.textContent).not.toMatch(/\*\*|~~~|unwanted icon text|<svg/);
    expect(container.querySelector(".markdown-content svg:not(.lucide)")).toBeNull();
    const suggestedCode = screen.getAllByLabelText("Source editor").find((editor) => editor.value === fixedCode);
    expect(suggestedCode).toBeDefined();
    fireEvent.click(within(suggestedCode.closest(".chat-code")).getByRole("button", { name: "Copy Code" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(fixedCode));
    expect(await screen.findByText("Copied", { selector: '[role="status"]' })).toBeInTheDocument();
  });

  it("uses the same Markdown and code renderer in assistant responses while preserving user text", () => {
    const { container } = wrap(<ChatWindow messages={[
      { role: "user", content: "**Keep my source literal**" },
      { role: "assistant", content: "### Fix input\n\nUse **validation** and `xs`.\n\n| Issue | Fix |\n| --- | --- |\n| Empty | Guard |\n\n~~~~python\n" + fixedCode + "# literal ``` in source\n~~~~\n\n<svg><text>decorative text</text></svg>" },
    ]} />);
    expect(screen.getByText("**Keep my source literal**")).toHaveClass("preserve");
    expect(screen.getByRole("heading", { name: "Fix input" })).toBeInTheDocument();
    expect(screen.getByText("validation", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByLabelText("Source editor")).toHaveValue(fixedCode + "# literal ``` in source\n");
    expect(screen.getByRole("button", { name: "Copy Code" })).toBeInTheDocument();
    expect(container.querySelector(".markdown-content svg:not(.lucide)")).toBeNull();
    expect(document.body.textContent).not.toContain("decorative text");
  });

  it("omits raw and escaped SVG in prose, preserves SVG code, and blocks unsafe links", () => {
    const { container } = wrap(<MarkdownContent>{
      'Before <svg><text>raw icon</text></svg> after.\n\n&lt;svg&gt;&lt;text&gt;escaped icon&lt;/text&gt;&lt;/svg&gt;\n\n`<svg>source</svg>`\n\n[unsafe](javascript:alert)\n\n```html\n<svg><text>source example</text></svg>\n```'
    }</MarkdownContent>);
    expect(document.body.textContent).not.toMatch(/raw icon|escaped icon/);
    expect(screen.getByText("<svg>source</svg>", { selector: "code" })).toBeInTheDocument();
    expect(screen.getByLabelText("Source editor")).toHaveValue("<svg><text>source example</text></svg>\n");
    expect(container.querySelector('a[href^="javascript:"]')).toBeNull();
    expect(container.querySelector(".markdown-content svg:not(.lucide)")).toBeNull();
  });

  it("reports a clipboard failure without losing the code", async () => {
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: vi.fn().mockRejectedValue(new Error("denied")) } });
    wrap(<MarkdownContent>{"```python\n" + fixedCode + "```"}</MarkdownContent>);
    fireEvent.click(screen.getByRole("button", { name: "Copy Code" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Clipboard unavailable");
    expect(screen.getByLabelText("Source editor")).toHaveValue(fixedCode);
  });

  it("renders generated tests through the shared code display", async () => {
    api.tests.mockResolvedValue({ content: "```python\n" + fixedCode + "```" });
    wrap(<ReviewResults review={sample} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate Tests" }));
    await screen.findByRole("heading", { name: "Generated tests" });
    expect(screen.getAllByLabelText("Source editor").some((editor) => editor.value === fixedCode)).toBe(true);
    expect(document.body.textContent).not.toContain("```python");
  });
});

describe("Automatic fixes and human approval", () => {
  const workflow = {
    id: "workflow-1", review_id: sample.id, status: "Awaiting Approval",
    proposal_hash: "a".repeat(64), decision: null, branch: null, pr_url: null, error: null,
    proposal: {
      valid: true,
      source: { repository: "acme/repo", branch: "feature", sha: "b".repeat(40) },
      files: [{ path: "main.py", language: "python", original: "return a / b\n",
        corrected: "if b == 0: raise ValueError()\nreturn a / b\n", issue_ids: [0],
        explanation: "**Validate** the divisor before division.", added: 1, removed: 0,
        diff: "--- a/main.py\n+++ b/main.py\n@@ -1 +1,2 @@\n+if b == 0: raise ValueError()\n return a / b\n" }],
      addressed_issues: [{ issue_id: 0, title: "Zero divisor", line: 1 }], remaining_issues: [],
      validation: [{ name: "Python syntax", status: "passed", detail: "Parsed without execution." },
        { name: "Existing tests", status: "skipped", detail: "Docker unavailable; tests were not run." }],
      errors: [], skipped_issues: [],
    },
  };
  it.each(["light", "dark"])("shows original/corrected code, diff, issues and honest validation in %s mode", async (theme) => {
    localStorage.setItem("theme", theme);
    api.fixForReview.mockResolvedValue(workflow);
    wrap(<FixPanel review={sample} />);
    await screen.findByText("Awaiting Approval");
    expect(screen.getByLabelText("Original and corrected code comparison")).toHaveTextContent("return a / b");
    expect(screen.getByText("Git-style diff with line numbers")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Issues addressed" })).toBeInTheDocument();
    expect(screen.getByText("skipped", { selector: ".validation-status" })).toBeInTheDocument();
    expect(screen.getByText("Docker unavailable; tests were not run.")).toBeInTheDocument();
    expect(document.documentElement.dataset.theme).toBe(theme);
    expect(api.decideFix).not.toHaveBeenCalled();
  });
  it("explains missing selection when approval is clicked and offers selection beside approval", async () => {
    api.fixForReview.mockResolvedValue(workflow);
    wrap(<FixPanel review={sample} />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve & Create Pull Request" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Select the fixes you want to publish before approving");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.decideFix).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Select All Proposed Fixes" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText(/1 of 1 proposed file/)).toHaveTextContent("Ready for your final confirmation");
    fireEvent.click(screen.getByRole("button", { name: "Approve & Create Pull Request" }));
    expect(screen.getByRole("dialog", { name: "Confirm pull request creation" })).toBeInTheDocument();
    expect(api.decideFix).not.toHaveBeenCalled();
  });
  it("requires final confirmation and binds approval to the displayed proposal hash", async () => {
    api.fixForReview.mockResolvedValue(workflow);
    api.decideFix.mockResolvedValue({ ...workflow, status: "Approved", decision: "approve" });
    wrap(<FixPanel review={sample} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept All Fixes" }));
    fireEvent.click(await screen.findByRole("button", { name: "Approve & Create Pull Request" }));
    const dialog = screen.getByRole("dialog", { name: "Confirm pull request creation" });
    expect(dialog).toHaveTextContent("feature");
    expect(dialog).toHaveTextContent(workflow.proposal_hash);
    expect(api.decideFix).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm Approval" }));
    await waitFor(() => expect(api.decideFix).toHaveBeenCalledWith("workflow-1", { decision: "approve", proposal_hash: workflow.proposal_hash }));
    expect(api.decideFix).toHaveBeenCalledTimes(1);
  });
  it("lets a user cancel approval without sending a decision", async () => {
    api.fixForReview.mockResolvedValue(workflow);
    wrap(<FixPanel review={sample} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept All Fixes" }));
    fireEvent.click(await screen.findByRole("button", { name: "Approve & Create Pull Request" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.decideFix).not.toHaveBeenCalled();
  });
  it("rejects the exact proposal and shows the discard status", async () => {
    api.fixForReview.mockResolvedValueOnce(workflow).mockResolvedValue({ ...workflow, status: "Rejected", proposal: { discarded: true }, decision: "reject" });
    api.decideFix.mockResolvedValue({ ...workflow, status: "Rejected", proposal: { discarded: true }, decision: "reject" });
    wrap(<FixPanel review={sample} />);
    fireEvent.click(await screen.findByRole("button", { name: "Reject Changes" }));
    expect(await screen.findByText("Rejected", { selector: ".workflow-status" })).toBeInTheDocument();
    expect(api.decideFix).toHaveBeenCalledWith(workflow.id, { decision: "reject", proposal_hash: workflow.proposal_hash });
    expect(screen.queryByRole("button", { name: "Approve & Create Pull Request" })).not.toBeInTheDocument();
  });
  it("disables repeated approval submissions while recording the decision", async () => {
    api.fixForReview.mockResolvedValue(workflow);
    api.decideFix.mockImplementation(() => new Promise(() => {}));
    wrap(<FixPanel review={sample} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept All Fixes" }));
    fireEvent.click(await screen.findByRole("button", { name: "Approve & Create Pull Request" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm Approval" }));
    expect(screen.getByRole("button", { name: "Recording approval..." })).toBeDisabled();
    expect(api.decideFix).toHaveBeenCalledTimes(1);
  });
  it("supports starting a historical fix and shows generation progress", async () => {
    api.fixForReview.mockResolvedValueOnce(null).mockResolvedValue({ ...workflow, status: "Generating Fixes", proposal: {} });
    api.startFix.mockResolvedValue({ ...workflow, status: "Generating Fixes", proposal: {} });
    wrap(<FixPanel review={sample} />);
    const start = await screen.findByRole("button", { name: "Auto Fix Issues" });
    await waitFor(() => expect(start).toBeEnabled());
    fireEvent.click(start);
    expect(await screen.findByText("Generating Fixes", { selector: ".workflow-status" })).toBeInTheDocument();
    expect(api.startFix).toHaveBeenCalledWith(sample.id);
    expect(screen.queryByRole("button", { name: "Approve & Create Pull Request" })).not.toBeInTheDocument();
  });
  it("displays the actual returned PR URL", async () => {
    api.fixForReview.mockResolvedValue({ ...workflow, status: "Pull Request Created", pr_url: "https://github.com/acme/repo/pull/42" });
    wrap(<FixPanel review={sample} />);
    expect(await screen.findByRole("link", { name: "View Pull Request on GitHub" })).toHaveAttribute("href", "https://github.com/acme/repo/pull/42");
  });
  it("blocks PR approval for a pasted snippet without a source branch", async () => {
    api.fixForReview.mockResolvedValue({ ...workflow, proposal: { ...workflow.proposal, source: null } });
    wrap(<FixPanel review={sample} />);
    expect(await screen.findByRole("button", { name: "Approve & Create Pull Request" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Copy Corrected Code" })).toBeEnabled();
  });
  it("shows failed validation without offering approval", async () => {
    api.fixForReview.mockResolvedValue({ ...workflow, status: "Failed", proposal: { ...workflow.proposal, valid: false, errors: ["Corrected code failed syntax validation."] } });
    wrap(<FixPanel review={sample} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Corrected code failed syntax validation");
    expect(screen.queryByRole("button", { name: "Approve & Create Pull Request" })).not.toBeInTheDocument();
  });
});

