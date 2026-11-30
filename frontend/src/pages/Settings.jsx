import { useEffect, useState } from "react";
import {
  Moon,
  Sun,
  CheckCircle2,
  Github,
  Info,
  Palette,
  RefreshCw,
} from "lucide-react";
import { useTheme } from "../context/ThemeContext";
import { api } from "../services/api";
import ErrorMessage from "../components/common/ErrorMessage";
import LoadingSpinner from "../components/common/LoadingSpinner";

export default function Settings() {
  const { theme, setTheme } = useTheme();
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function load() {
    setBusy(true);
    setError("");
    try {
      setStatus(await api.status());
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    load();
  }, []);
  const connected = status?.groq_connected;
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Settings</h1>
          <p>Manage your appearance and connections.</p>
        </div>
        <button
          className="button secondary small"
          onClick={load}
          disabled={busy}
        >
          <RefreshCw size={16} />
          Refresh Status
        </button>
      </div>
      <ErrorMessage message={error} />
      <div className="settings-grid">
        <section className="card settings-card">
          <h2>
            <Palette size={20} />
            Appearance
          </h2>
          <p>Choose a theme. Your preference is saved automatically.</p>
          <div className="theme-options">
            {[
              ["light", Sun, "Light Mode"],
              ["dark", Moon, "Dark Mode"],
            ].map(([id, Icon, label]) => (
              <button
                key={id}
                onClick={() => setTheme(id)}
                aria-pressed={theme === id}
                className={"theme-option " + (theme === id ? "chosen" : "")}
              >
                <div className={"theme-preview preview-" + id}>
                  <div />
                  <div>
                    <i />
                    <i />
                    <i />
                  </div>
                </div>
                <span>
                  <Icon size={16} />
                  {label}
                </span>
              </button>
            ))}
          </div>
        </section>
        <section className="card settings-card">
          <h2>
            <CheckCircle2 size={20} />
            Connection Status
          </h2>
          <p>Availability of code reviews and the assistant.</p>
          {busy ? (
            <LoadingSpinner label="Checking connection..." />
          ) : (
            status && (
              <>
                <div className="connection-state">
                  <span className={"badge " + (connected ? "low" : "medium")}>
                    {connected ? "Connected" : "Needs Attention"}
                  </span>
                </div>
                <p className="field-hint">
                  {connected
                    ? "Ready to review code and answer questions."
                    : "The review service isn't ready. Contact the person managing this app to check the connection."}
                </p>
              </>
            )
          )}
        </section>
        <section className="card settings-card">
          <h2>
            <Github size={20} />
            GitHub Integration
          </h2>
          <p>Review pull requests from public repositories.</p>
          {status && (
            <div className="connection-state">
              <span className="subtle-tag">
                {status.github_configured
                  ? "Private access configured"
                  : "Public repositories available"}
              </span>
            </div>
          )}
          <p className="field-hint">
            {status?.github_configured
              ? "Private repository access depends on your configured permissions."
              : "Private repositories need additional access from the person managing this app."}{" "}
            Reviews never post comments automatically.
          </p>
        </section>
        <section className="card settings-card">
          <h2>
            <Info size={20} />
            About
          </h2>
          <h3>AI Code Review Agent</h3>
          <p>Review code. Find issues. Improve faster.</p>
          <p className="field-hint">Version 1.0.0</p>
        </section>
      </div>
    </>
  );
}
