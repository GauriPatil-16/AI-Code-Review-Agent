import { useState } from "react";
import { Outlet } from "react-router-dom";
import Sidebar from "./Sidebar";
import Navbar from "./Navbar";

export default function MainLayout() {
  const [open, setOpen] = useState(false);
  return (
    <div className={"app-shell " + (open ? "menu-open" : "")}>
      <Sidebar onNavigate={() => setOpen(false)} />
      {open && (
        <button
          className="nav-backdrop"
          aria-label="Close navigation"
          onClick={() => setOpen(false)}
        />
      )}
      <div className="main-shell">
        <Navbar onMenu={() => setOpen(!open)} />
        <main>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
