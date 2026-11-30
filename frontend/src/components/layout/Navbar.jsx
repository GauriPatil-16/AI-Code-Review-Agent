import { useLocation } from "react-router-dom";
import { Menu } from "lucide-react";
import ThemeToggle from "../common/ThemeToggle";
import { useGitHubAuth } from "../common/GitHubAuthGate";

const titles = {
  "/": "Dashboard",
  "/review": "Code Review",
  "/assistant": "AI Assistant",
  "/history": "Review History",
  "/settings": "Settings",
};

export default function Navbar({ onMenu }) {
  const { pathname } = useLocation();
  const {user, logout, busy} = useGitHubAuth();
  return (
    <header className="navbar">
      <div className="row">
        <button
          className="icon-button mobile-menu"
          aria-label="Toggle navigation"
          onClick={onMenu}
        >
          <Menu size={21} />
        </button>
        <span className="navbar-title">{titles[pathname] || "Page"}</span>
      </div>
      <div className="row auth-account">{user && <><span>{user.login}</span><button className="button secondary small" disabled={busy} onClick={logout}>Disconnect</button></>}<ThemeToggle /></div>
    </header>
  );
}
