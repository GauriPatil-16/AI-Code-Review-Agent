import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ThemeProvider } from "../../context/ThemeContext";
import GitHubAuthGate, { useGitHubAuth } from "./GitHubAuthGate";
import { api } from "../../services/api";

vi.mock("../../services/api", () => ({api: {authSession: vi.fn(), logout: vi.fn(), connectGitHub: vi.fn()}, displayMessage: (s) => s}));
const signedOut = {required: true, configured: true, authenticated: false, user: null, login_url: "http://localhost:8000/api/auth/github/login", callback_url: "http://localhost:8000/api/auth/github/callback", frontend_url: "http://localhost:5173"};
const signedIn = {...signedOut, authenticated: true, user: {login: "workspace-owner", id: 123}, csrf_token: "test-csrf-value"};
function Workspace() {
  const {user, logout} = useGitHubAuth();
  return <><p>PR review workspace</p><span>{user?.login}</span><button onClick={logout}>Sign out</button></>;
}
const wrap = () => render(<ThemeProvider><GitHubAuthGate><Workspace /></GitHubAuthGate></ThemeProvider>);
beforeEach(() => {
  vi.resetAllMocks();
  window.matchMedia = vi.fn(() => ({matches: false}));
  api.authSession.mockResolvedValue(signedOut);
});

describe("Frontend GitHub token connection", () => {
  it.each(["light", "dark"])("requires a masked GitHub token before showing review pages in %s mode", async (theme) => {
    localStorage.setItem("theme", theme);
    wrap();
    const input = await screen.findByLabelText("GitHub personal access token");
    expect(input).toHaveAttribute("type", "password");
    expect(screen.getByRole("button", {name: "Connect GitHub"})).toBeDisabled();
    expect(screen.queryByText("PR review workspace")).not.toBeInTheDocument();
    expect(document.documentElement.dataset.theme).toBe(theme);
    expect(screen.getByText(/You approve each code update or merge/)).toBeInTheDocument();
    expect(localStorage.getItem("token")).toBeNull();
    expect(sessionStorage.length).toBe(0);
  });
  it("permits token connection without OAuth App registration", async () => {
    api.authSession.mockResolvedValue({...signedOut, configured: false});
    wrap();
    expect(await screen.findByLabelText("GitHub personal access token")).toBeEnabled();
    expect(screen.queryByRole("link", {name: "Sign in with GitHub"})).not.toBeInTheDocument();
    expect(screen.queryByText(signedOut.callback_url)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", {name: "Register GitHub OAuth App"})).not.toBeInTheDocument();
    expect(screen.queryByRole("button", {name: "Check Connection"})).not.toBeInTheDocument();
    expect(screen.queryByText("PR review workspace")).not.toBeInTheDocument();
  });
  it("opens the existing workspace only after a verified server session", async () => {
    api.authSession.mockResolvedValue(signedIn);
    wrap();
    expect(await screen.findByText("PR review workspace")).toBeInTheDocument();
    expect(screen.getByText("workspace-owner")).toBeInTheDocument();
    expect(screen.queryByRole("link", {name: "Sign in with GitHub"})).not.toBeInTheDocument();
  });
  it("signs out through the backend and returns to login", async () => {
    api.authSession.mockResolvedValueOnce(signedIn).mockResolvedValue(signedOut);
    api.logout.mockResolvedValue({authenticated: false});
    wrap();
    fireEvent.click(await screen.findByRole("button", {name: "Sign out"}));
    expect(await screen.findByLabelText("GitHub personal access token")).toBeInTheDocument();
    expect(api.logout).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("PR review workspace")).not.toBeInTheDocument();
  });
  it("removes review actions when the backend reports an expired session", async () => {
    api.authSession.mockResolvedValue(signedIn);
    wrap();
    await screen.findByText("PR review workspace");
    act(() => window.dispatchEvent(new Event("github-session-expired")));
    expect(screen.queryByText("PR review workspace")).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("session expired");
    expect(screen.getByLabelText("GitHub personal access token")).toBeInTheDocument();
  });
  it("does not bypass sign-in when the backend is unavailable", async () => {
    api.authSession.mockRejectedValueOnce(new Error("The backend is unavailable.")).mockResolvedValue(signedOut);
    wrap();
    expect(await screen.findByRole("alert")).toHaveTextContent("backend is unavailable");
    expect(screen.queryByText("PR review workspace")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", {name: "Check Connection"}));
    await screen.findByLabelText("GitHub personal access token");
  });
  it("preserves explicit legacy local mode when browser login is disabled", async () => {
    api.authSession.mockResolvedValue({...signedOut, required: false});
    wrap();
    await waitFor(() => expect(screen.getByText("PR review workspace")).toBeInTheDocument());
  });
  it("sends the token once, clears the masked field immediately and opens the verified workspace", async () => {
    let resolve;
    api.connectGitHub.mockImplementation(() => new Promise((done) => { resolve = done; }));
    wrap();
    const input = await screen.findByLabelText("GitHub personal access token");
    const token = "github_pat_frontend_test_credential";
    fireEvent.change(input, {target: {value: token}});
    fireEvent.click(screen.getByRole("button", {name: "Connect GitHub"}));
    expect(api.connectGitHub).toHaveBeenCalledExactlyOnceWith(token);
    expect(input).toHaveValue("");
    expect(screen.getByRole("button", {name: "Connecting..."})).toBeDisabled();
    expect(JSON.stringify({...localStorage, ...sessionStorage})).not.toContain(token);
    await act(async () => resolve(signedIn));
    expect(await screen.findByText("PR review workspace")).toBeInTheDocument();
    expect(screen.getByText("workspace-owner")).toBeInTheDocument();
    expect(screen.queryByLabelText("GitHub personal access token")).not.toBeInTheDocument();
  });
  it("shows validation errors without retaining a rejected token", async () => {
    api.connectGitHub.mockRejectedValue(new Error("GitHub rejected this token."));
    wrap();
    const input = await screen.findByLabelText("GitHub personal access token");
    fireEvent.change(input, {target: {value: "ghp_rejected_test_credential"}});
    fireEvent.submit(screen.getByRole("form", {name: "GitHub token connection"}));
    expect(await screen.findByRole("alert")).toHaveTextContent("GitHub rejected this token.");
    expect(input).toHaveValue("");
    expect(screen.queryByText("PR review workspace")).not.toBeInTheDocument();
  });

});
