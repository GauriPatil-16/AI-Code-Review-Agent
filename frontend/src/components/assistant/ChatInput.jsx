import { Send } from "lucide-react";
export default function ChatInput({ value, setValue, onSend, busy }) {
  return (
    <form
      className="chat-composer"
      onSubmit={(e) => {
        e.preventDefault();
        onSend();
      }}
    >
      <label className="sr-only" htmlFor="chat-message">
        Message the coding assistant
      </label>
      <textarea
        id="chat-message"
        value={value}
        maxLength={20000}
        onChange={(e) => setValue(e.target.value)}
        placeholder="Ask a question or paste your code…"
        rows={3}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            onSend();
          }
        }}
      />
      <div>
        <span className="field-hint">Ctrl + Enter to send</span>
        <button className="button" disabled={busy || !value.trim()}>
          <Send size={17} />
          {busy ? "Thinking…" : "Send"}
        </button>
      </div>
    </form>
  );
}
