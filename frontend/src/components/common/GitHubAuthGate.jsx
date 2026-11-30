import { createContext, useContext, useEffect, useState } from "react";
import { Github, RefreshCw } from "lucide-react";
import { api } from "../../services/api";
import ThemeToggle from "./ThemeToggle";
import ErrorMessage from "./ErrorMessage";
import LoadingSpinner from "./LoadingSpinner";

const AuthContext = createContext({user: null, logout: async () => {}});
export const useGitHubAuth = () => useContext(AuthContext);

export default function GitHubAuthGate({children}) {
  const [session, setSession] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [token, setToken] = useState("");
  async function refresh() {
    setBusy(true);
    setError("");
    try { setSession(await api.authSession()); }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    let live = true;
    api.authSession().then((value) => { if (live) setSession(value); })
      .catch((e) => { if (live) setError(e.message); });
    function expired() {
      setSession((old) => old ? {...old, authenticated: false, user: null, csrf_token: null} : old);
      setError("Your GitHub session expired. Connect again to continue.");
    }
    window.addEventListener("github-session-expired", expired);
    return () => { live = false; window.removeEventListener("github-session-expired", expired); };
  }, []);
  async function logout() {
    setBusy(true);
    setError("");
    try { await api.logout(); setSession(await api.authSession()); }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  async function connect(event) {
    event.preventDefault();
    if (busy || !token.trim()) return;
    const credential = token.trim();
    setToken("");
    setBusy(true);
    setError("");
    try { setSession(await api.connectGitHub(credential)); }
    catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  if (session && (!session.required || session.authenticated)) return <AuthContext.Provider value={{user: session.user, logout, busy}}>
    {error && <div className="auth-session-error"><ErrorMessage message={error} /></div>}{children}
  </AuthContext.Provider>;
  const reason = new URLSearchParams(window.location.search).get("github_login");
  const loginError = {failed: "GitHub sign-in could not be completed. Try again and approve repository access.", cancelled: "GitHub sign-in was cancelled. No code changes were made.", account: "This local workspace belongs to another GitHub account. Sign in as its owner."}[reason];
  return <main className="auth-page">
    <div className="auth-theme"><ThemeToggle /></div>
    <section className="card auth-card" aria-label="Connect GitHub">
      <Github size={32} aria-hidden="true" />
      <h1>AI Code Review Agent</h1>
      <p>Connect GitHub to review a pull request and approve code changes.</p>
      <ErrorMessage message={error || loginError} />
      {!session && !error && <LoadingSpinner label="Checking your GitHub connection..." />}
      {session && <>
        <form className="auth-token-form" onSubmit={connect} aria-label="GitHub token connection">
          <label htmlFor="github-token">GitHub personal access token</label>
          <input id="github-token" name="github-token" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={255} required disabled={busy} aria-describedby="github-token-help" placeholder="Paste your GitHub token" />
          <p id="github-token-help" className="field-hint">Your token is masked, sent to the backend and stored encrypted. It is not saved in browser storage.</p>
          <a className="text-link" href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener noreferrer">Create a GitHub token</a>
          <p className="field-hint">Select your repository and allow Contents and Pull requests read and write access.</p>
          <button className="button" type="submit" disabled={busy || !token.trim()}><Github size={18} /> {busy ? "Connecting..." : "Connect GitHub"}</button>
        </form>
        <p className="field-hint">You approve each code update or merge before it is published.</p>
      </>}
      {error && <button className="button secondary" onClick={refresh} disabled={busy}><RefreshCw size={16} /> Check Connection</button>}
    </section>
  </main>;
}
