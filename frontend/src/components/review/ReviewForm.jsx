import { useState } from "react";
import { Github, ScanLine, ShieldCheck } from "lucide-react";
import CodeEditor from "./CodeEditor";
export const languages = [
  "python",
  "javascript",
  "typescript",
  "java",
  "c++",
  "other",
];
export default function ReviewForm({ tab, busy, onSubmit }) {
  const [code, setCode] = useState("");
  const [language, setLanguage] = useState("python");
  const [instructions, setInstructions] = useState("");
  const [url, setUrl] = useState("");
  function submit(e) {
    e.preventDefault();
    onSubmit(
      tab === "github"
        ? { url, instructions }
        : { code, language, instructions },
    );
  }
  return (
    <form className="card review-form" onSubmit={submit}>
      {tab === "github" ? (
        <>
          <div className="form-heading">
            <Github size={22} />
            <div>
              <h2>GitHub Pull Request</h2>
              <p>Paste a pull request link to review its changes.</p>
            </div>
          </div>
          <label htmlFor="pr-url">GitHub pull request URL</label>
          <input
            required
            id="pr-url"
            type="url"
            placeholder="https://github.com/owner/repository/pull/123"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
          <p className="field-hint">
            Public repositories are supported. Private repositories need access
            configured in Settings.
          </p>
        </>
      ) : (
        <>
          <div className="card-header">
            <div>
              <h2>Paste Code</h2>
              <p>Select a language, then paste or write your code.</p>
            </div>
            <div>
              <label htmlFor="language">Language</label>
              <select
                id="language"
                value={language}
                onChange={(e) => setLanguage(e.target.value)}
              >
                {languages.map((l) => (
                  <option key={l} value={l}>
                    {l === "c++"
                      ? "C++"
                      : l.charAt(0).toUpperCase() + l.slice(1)}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <label className="editor-label">
            Your code <span>Up to 60,000 characters</span>
          </label>
          <CodeEditor value={code} onChange={setCode} language={language} />
        </>
      )}
      <label htmlFor="instructions">
        Review focus <span className="muted">(optional)</span>
      </label>
      <textarea
        id="instructions"
        rows={2}
        maxLength={2000}
        placeholder="Anything specific to check?"
        value={instructions}
        onChange={(e) => setInstructions(e.target.value)}
      />
      <div className="form-footer">
        <span className="row muted">
          <ShieldCheck size={16} />
          Your code is reviewed, never run.
        </span>
        <button
          className="button"
          disabled={busy || (tab === "github" ? !url.trim() : !code.trim())}
        >
          {tab === "github" ? <Github size={18} /> : <ScanLine size={18} />}{" "}
          {busy
            ? "Reviewing…"
            : tab === "github"
              ? "Review Pull Request"
              : "Review Code"}
        </button>
      </div>
    </form>
  );
}
