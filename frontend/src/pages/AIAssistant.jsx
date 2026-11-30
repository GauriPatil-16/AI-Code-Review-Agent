import { useState } from "react";
import { useLocation } from "react-router-dom";
import { Sparkles, Trash2, Code2 } from "lucide-react";
import ChatWindow from "../components/assistant/ChatWindow";
import ChatInput from "../components/assistant/ChatInput";
import ErrorMessage from "../components/common/ErrorMessage";
import LoadingSpinner from "../components/common/LoadingSpinner";
import { api } from "../services/api";

// Friendly UI labels map to the existing API contract.
const actions = [
  ["Explain Code", "Explain Code"],
  ["Find Bugs", "Find Bugs"],
  ["Fix Code", "Fix Code"],
  ["Improve Code", "Optimize Code"],
  ["Generate Tests", "Generate Unit Tests"],
  ["Check Security", "Security Review"],
];

export default function AIAssistant() {
  const location = useLocation();
  const [messages, setMessages] = useState(() => {
    try {
      return JSON.parse(sessionStorage.getItem("assistant") || "[]");
    } catch {
      return [];
    }
  });
  const [input, setInput] = useState(location.state?.code || "");
  const [action, setAction] = useState(
    location.state?.action || "Explain Code",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  function save(next) {
    setMessages(next);
    try {
      sessionStorage.setItem("assistant", JSON.stringify(next));
    } catch {
      /* Keep the conversation available if browser storage is full. */
    }
  }
  async function send() {
    if (busy || !input.trim()) return;
    const next = [...messages, { role: "user", content: input }].slice(-20);
    setBusy(true);
    setError("");
    try {
      const response = await api.chat({ messages: next, action });
      save(
        [...next, { role: "assistant", content: response.content }].slice(-20),
      );
      setInput("");
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>AI Assistant</h1>
          <p>Ask a question or get help with your code.</p>
        </div>
        <button
          className="button secondary small"
          disabled={busy}
          onClick={() => {
            save([]);
            setError("");
          }}
        >
          <Trash2 size={16} />
          Clear Chat
        </button>
      </div>
      <div className="card assistant-card">
        {messages.length === 0 && (
          <div className="assistant-welcome">
            <div className="assistant-symbol">
              <Sparkles size={30} />
            </div>
            <h2>How can I help?</h2>
            <p>Choose an action, or ask your own question below.</p>
          </div>
        )}
        <div className="prompt-actions" role="group" aria-label="Quick actions">
          {actions.map(([label, value]) => (
            <button
              key={value}
              className={
                "prompt-button " + (action === value ? "selected" : "")
              }
              onClick={() => setAction(value)}
              aria-pressed={action === value}
              disabled={busy}
            >
              <Code2 size={15} />
              {label}
            </button>
          ))}
        </div>
        <ChatWindow messages={messages} />
        {busy && <LoadingSpinner label="Thinking..." />}
        <ErrorMessage message={error} />
        <ChatInput
          value={input}
          setValue={setInput}
          onSend={send}
          busy={busy}
        />
      </div>
      <p className="quiet-note">Check suggested changes before using them.</p>
    </>
  );
}
