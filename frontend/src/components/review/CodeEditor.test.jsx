import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ThemeProvider } from "../../context/ThemeContext";
import { CodeComparison, mountIssueZones } from "./CodeEditor";

vi.mock("@monaco-editor/react", () => ({
  default: () => null,
  loader: {config: vi.fn()},
  DiffEditor: ({original, modified, language, theme, options}) => <div aria-label="Diff editor" data-language={language} data-theme={theme} data-side-by-side={options.renderSideBySide} data-line-numbers={options.lineNumbers}><pre>{original}</pre><pre>{modified}</pre></div>,
}));
vi.mock("monaco-editor/esm/vs/editor/editor.api", () => ({Range: class {constructor(line) {this.startLineNumber = line;}}}));
vi.mock("monaco-editor/esm/vs/basic-languages/python/python.contribution", () => ({}));
vi.mock("monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution", () => ({}));
vi.mock("monaco-editor/esm/vs/basic-languages/typescript/typescript.contribution", () => ({}));
vi.mock("monaco-editor/esm/vs/basic-languages/java/java.contribution", () => ({}));
vi.mock("monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution", () => ({}));
vi.mock("monaco-editor/esm/vs/editor/editor.worker?worker", () => ({default: class {}}));

beforeEach(() => { window.matchMedia = vi.fn(() => ({matches: false})); });

describe("Monaco review integration", () => {
  it("anchors only confirmed in-range lines and cleans up zones and highlights", () => {
    const nodes = [], clear = vi.fn(), removeZone = vi.fn(), layoutZone = vi.fn();
    const accept = vi.fn(), reject = vi.fn();
    const editor = {
      getModel: () => ({getLineCount: () => 3}),
      changeViewZones: (fn) => fn({addZone: (zone) => {nodes.push(zone); return String(nodes.length);}, removeZone, layoutZone}),
      createDecorationsCollection: vi.fn(() => ({clear})),
    };
    const issue = {line: 2, severity: "high", source: "groq", title: '<img src=x onerror=alert(1)>', category: "bug", description: "The required empty-input guard is absent.", suggestion: "Add a guard."};
    const dispose = mountIssueZones(editor, [issue, {...issue, line: 99}, {...issue, line: null}], accept, reject);
    expect(nodes).toHaveLength(1);
    expect(nodes[0].afterLineNumber).toBe(2);
    expect(nodes[0].domNode.querySelector("img")).toBeNull();
    expect(nodes[0].domNode.textContent).toContain("HIGH · AI");
    const buttons = nodes[0].domNode.querySelectorAll("button");
    fireEvent.click(buttons[0]); fireEvent.click(buttons[1]);
    expect(accept).toHaveBeenCalledTimes(1); expect(reject).toHaveBeenCalledTimes(1);
    const details = nodes[0].domNode.querySelector("details");
    details.open = true; fireEvent(details, new Event("toggle"));
    expect(layoutZone).toHaveBeenCalledWith("1");
    expect(editor.createDecorationsCollection.mock.calls[0][0][0].range.startLineNumber).toBe(2);
    dispose();
    expect(clear).toHaveBeenCalled(); expect(removeZone).toHaveBeenCalledWith("1");
  });
  it.each([["python", "python", "light"], ["javascript", "javascript", "dark"], ["typescript", "typescript", "light"], ["java", "java", "dark"], ["c++", "cpp", "dark"], ["multiple", "plaintext", "light"]])("selects %s highlighting and %s with the %s theme", (language, editorLanguage, theme) => {
    localStorage.setItem("theme", theme);
    render(<ThemeProvider><CodeComparison original="before" corrected="after" language={language} /></ThemeProvider>);
    const editor = screen.getByLabelText("Diff editor");
    expect(editor).toHaveAttribute("data-language", editorLanguage);
    expect(editor).toHaveAttribute("data-theme", theme === "dark" ? "vs-dark" : "light");
    expect(editor).toHaveAttribute("data-line-numbers", "on");
    expect(editor).toHaveAttribute("data-side-by-side", "true");
  });
});
