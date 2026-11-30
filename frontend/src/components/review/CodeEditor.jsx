import Editor, { DiffEditor, loader } from "@monaco-editor/react";
import * as monaco from "monaco-editor/esm/vs/editor/editor.api";
import "monaco-editor/esm/vs/basic-languages/python/python.contribution";
import "monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution";
import "monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution";
import "monaco-editor/esm/vs/basic-languages/java/java.contribution";
import "monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution";
import EditorWorker from "monaco-editor/esm/vs/editor/editor.worker?worker";
import { useTheme } from "../../context/ThemeContext";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
globalThis.MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });

function editorLanguage(language) {
  return language === "c++" ? "cpp" : ["other", "multiple"].includes(language) ? "plaintext" : language;
}

// Native DOM nodes use textContent, never HTML from model output.
export function mountIssueZones(editor, issues, onAccept, onReject) {
  const model = editor.getModel();
  if (!model) return () => {};
  const ids = [];
  const valid = issues.filter((issue) => Number.isInteger(issue.line) && issue.line >= 1 && issue.line <= model.getLineCount());
  editor.changeViewZones((accessor) => {
    for (const issue of valid) {
      const root = document.createElement("div");
      root.className = "inline-review-zone";
      root.dataset.line = String(issue.line);
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      const source = ["groq", "gemini"].includes(issue.source) ? "AI" : issue.source;
      summary.textContent = `${issue.severity.toUpperCase()} · ${source} · ${issue.title}`;
      details.append(summary);
      for (const [label, text] of [["Category", issue.category], ["Why this is a problem", issue.description], ["Suggested solution", issue.suggestion]]) {
        const paragraph = document.createElement("p");
        paragraph.textContent = `${label}: ${text}`;
        details.append(paragraph);
      }
      for (const [label, action] of [["Accept Fix", onAccept], ["Reject Fix", onReject]]) {
        if (!action) continue;
        const button = document.createElement("button");
        button.textContent = label; button.className = "button secondary small";
        button.onclick = action; details.append(button);
      }
      root.append(details);
      const zone = { afterLineNumber: issue.line, heightInPx: 42, domNode: root, suppressMouseDown: false };
      const id = accessor.addZone(zone); ids.push(id);
      details.ontoggle = () => {
        zone.heightInPx = details.open ? Math.min(320, Math.max(100, details.scrollHeight + 16)) : 42;
        editor.changeViewZones((zones) => zones.layoutZone(id));
      };
    }
  });
  const decorations = editor.createDecorationsCollection(valid.map((issue) => ({ range: new monaco.Range(issue.line, 1, issue.line, 1), options: { isWholeLine: true, className: "review-line-highlight", glyphMarginClassName: `review-glyph review-glyph-${issue.severity}` } })));
  return () => { decorations.clear(); editor.changeViewZones((accessor) => ids.forEach((id) => accessor.removeZone(id))); };
}

export function CodeComparison({ original, corrected, language, issues = [], focusedLine, onAccept, onReject }) {
  const { theme } = useTheme();
  const editorRef = useRef(null);
  const [mounted, setMounted] = useState(null);
  const actions = useRef({ onAccept, onReject });
  actions.current = { onAccept, onReject };
  const canAccept = !!onAccept, canReject = !!onReject;
  useLayoutEffect(() => {
    if (!mounted) return;
    return mountIssueZones(mounted.getOriginalEditor(), issues, canAccept ? () => actions.current.onAccept?.() : undefined, canReject ? () => actions.current.onReject?.() : undefined);
  }, [mounted, issues, original, canAccept, canReject]);
  useEffect(() => {
    const editor = mounted?.getOriginalEditor();
    if (editor && focusedLine && focusedLine <= (editor.getModel()?.getLineCount() || 0)) {
      editor.revealLineInCenter(focusedLine);
      editor.setPosition({ lineNumber: focusedLine, column: 1 });
      editor.focus();
    }
  }, [mounted, focusedLine]);
  useLayoutEffect(() => () => {
    // Detach before disposing models to avoid errors when a proposal is removed.
    const editor = editorRef.current;
    const models = editor?.getModel();
    editor?.setModel(null);
    models?.original.dispose();
    models?.modified.dispose();
    editorRef.current = null;
  }, []);
  return (
    <div className="editor-shell comparison-editor" aria-label="Original and corrected code comparison">
      <DiffEditor
        onMount={(editor) => { editorRef.current = editor; setMounted(editor); }}
        height={`${Math.min(460, Math.max(320, Math.max(original.split("\n").length, corrected.split("\n").length) * 21 + 60 + issues.length * 42))}px`}
        original={original}
        modified={corrected}
        language={editorLanguage(language)}
        theme={theme === "dark" ? "vs-dark" : "light"}
        options={{ readOnly: true, originalEditable: false, editContext: false, lineNumbers: "on", glyphMargin: true,
          renderSideBySide: true, useInlineViewWhenSpaceIsLimited: true,
          minimap: { enabled: false }, fontSize: 14, automaticLayout: true,
          scrollBeyondLastLine: false, wordWrap: "on", tabSize: 4 }}
        loading={<p className="muted">Loading comparison...</p>}
      />
    </div>
  );
}
export default function CodeEditor({
  value,
  onChange,
  language = "python",
  readOnly = false,
  height = "360px",
}) {
  const { theme } = useTheme();
  return (
    <div className="editor-shell">
      <Editor
        height={height}
        language={editorLanguage(language)}
        value={value}
        onChange={(v) => onChange?.(v || "")}
        theme={theme === "dark" ? "vs-dark" : "light"}
        options={{
          readOnly,
          editContext: false,
          ariaLabel: "Source code editor",
          minimap: { enabled: false },
          fontSize: 14,
          padding: { top: 18 },
          scrollBeyondLastLine: false,
          automaticLayout: true,
          wordWrap: "on",
          tabSize: 4,
        }}
        loading={<p className="muted">Loading editor…</p>}
      />
    </div>
  );
}
