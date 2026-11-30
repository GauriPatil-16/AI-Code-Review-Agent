import { Bot, User } from "lucide-react";
import MarkdownContent from "../common/MarkdownContent";
export default function ChatWindow({ messages }) {
  return (
    <div className="chat-messages" aria-live="polite">
      {messages.map((m, i) => (
        <article className={`chat-message ${m.role}`} key={i}>
          <div className="message-avatar">
            {m.role === "assistant" ? <Bot size={20} /> : <User size={20} />}
          </div>
          <div className="message-content">
            <strong>{m.role === "assistant" ? "AI Assistant" : "You"}</strong>
            {m.role === "assistant" ? (
              <MarkdownContent>{m.content}</MarkdownContent>
            ) : (
              <div className="preserve">{m.content}</div>
            )}
          </div>
        </article>
      ))}
    </div>
  );
}
