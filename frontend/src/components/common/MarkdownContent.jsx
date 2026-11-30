import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Copy, Check } from "lucide-react";
import CodeEditor from "../review/CodeEditor";

// Discard decorative SVG in prose, including its text nodes. Leave source
// examples (inline code and fenced code) untouched.
function omitSvg() {
  return function transform(tree) {
    function visit(parent) {
      if (!parent.children) return;
      let insideSvg = false;
      parent.children = parent.children.filter((node) => {
        if (node.type === "html" || node.type === "text") {
          node.value = node.value.replace(/<svg\b[^>]*\/>|<svg\b[^>]*>[\s\S]*?<\/svg\s*>/gi, "");
          if (/<svg\b/i.test(node.value)) insideSvg = true;
          if (insideSvg) {
            if (/<\/svg\s*>/i.test(node.value)) insideSvg = false;
            return false;
          }
        }
        if (insideSvg) return false;
        visit(node);
        return true;
      });
    }
    visit(tree);
  };
}

const languageAliases = {
  py: "python", js: "javascript", jsx: "javascript", ts: "typescript",
  tsx: "typescript", "c++": "cpp", c: "cpp", sh: "shell", text: "plaintext",
  other: "plaintext", multiple: "plaintext",
};

export function CopyCodeButton({ code, label = "Copy Code" }) {
  const [notice, setNotice] = useState("");
  return (
    <span className="code-copy">
        <button
      type="button"
          className="button secondary small"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(code);
              setNotice("Copied");
            } catch {
              setNotice("Clipboard unavailable. Select and copy the code.");
            }
          }}
        >
          {notice === "Copied" ? <Check size={16} /> : <Copy size={16} />}
          {label}
        </button>
        <span role="status">{notice}</span>
    </span>
  );
}

export function CodeBlock({ code, language = "plaintext" }) {
  const editorLanguage = languageAliases[language.toLowerCase()] || language.toLowerCase();
  return (
    <div className="chat-code">
      <div className="row">
        <span>{language}</span>
        <CopyCodeButton code={code} />
      </div>
      <CodeEditor
        readOnly
        value={code}
        language={editorLanguage}
        height={`${Math.min(460, Math.max(110, code.split("\n").length * 21 + 40))}px`}
      />
    </div>
  );
}

function MarkdownCode({ children, language }) {
  const child = children;
  const code = String(child?.props?.children ?? "");
  const specifiedLanguage = /language-([^\s]+)/.exec(child?.props?.className || "")?.[1];
  return <CodeBlock code={code} language={specifiedLanguage || language} />;
}

export default function MarkdownContent({ children, language = "plaintext", inline = false }) {
  const Wrapper = inline ? "span" : "div";
  return (
    <Wrapper className={inline ? "markdown-inline" : "markdown-content"}>
      <ReactMarkdown
        skipHtml
        remarkPlugins={[remarkGfm, omitSvg]}
        allowedElements={inline ? ["p", "strong", "em", "code", "del", "a", "br"] : undefined}
        unwrapDisallowed
        components={{
          pre: ({ children }) => <MarkdownCode language={language}>{children}</MarkdownCode>,
          ...(inline ? { p: "span" } : {}),
        }}
      >
        {children || ""}
      </ReactMarkdown>
    </Wrapper>
  );
}
