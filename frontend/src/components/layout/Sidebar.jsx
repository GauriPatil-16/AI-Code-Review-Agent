import { NavLink } from "react-router-dom";
import {
  LayoutDashboard,
  ScanLine,
  MessagesSquare,
  History,
  Settings,
} from "lucide-react";
import logo from "../../assets/logo.svg";

const links = [
  ["/", LayoutDashboard, "Dashboard"],
  ["/review", ScanLine, "Code Review"],
  ["/assistant", MessagesSquare, "AI Assistant"],
  ["/history", History, "Review History"],
  ["/settings", Settings, "Settings"],
];

export default function Sidebar({ onNavigate }) {
  return (
    <aside className="sidebar">
      <NavLink className="brand" to="/" onClick={onNavigate}>
        <img src={logo} alt="" />
        <span>
          AI Code{" "}
          <br />
          Review Agent
        </span>
      </NavLink>
      <nav aria-label="Main navigation">
        {links.map(([to, Icon, label]) => (
          <NavLink
            key={to}
            end={to === "/"}
            to={to}
            onClick={onNavigate}
            className={({ isActive }) =>
              "nav-link " + (isActive ? "active" : "")
            }
          >
            <Icon size={20} />
            {label}
          </NavLink>
        ))}
      </nav>
    </aside>
  );
}
