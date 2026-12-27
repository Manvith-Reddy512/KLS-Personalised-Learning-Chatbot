import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { Button } from "./ui";

const links = [
  { to: "/", label: "Dashboard", end: true },
  { to: "/documents", label: "Documents" },
  { to: "/chat", label: "Chat" },
  { to: "/history", label: "History" },
  { to: "/preferences", label: "Learning preferences" },
];

export default function Layout() {
  const { user, logout } = useAuth();
  return (
    <div className="flex h-screen flex-col">
      <header className="shrink-0 border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-2.5">
          <span className="text-lg font-semibold text-indigo-600">📚 KLS</span>
          <nav className="flex flex-1 gap-1">
            {links.map((l) => (
              <NavLink key={l.to} to={l.to} end={l.end}
                className={({ isActive }) => `rounded-lg px-3 py-1.5 text-sm font-medium ${isActive ? "bg-indigo-50 text-indigo-700" : "text-slate-600 hover:bg-slate-100"}`}>
                {l.label}
              </NavLink>
            ))}
          </nav>
          <span className="hidden text-sm text-slate-500 sm:inline">{user?.full_name}</span>
          <Button variant="secondary" onClick={logout}>Sign out</Button>
        </div>
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto"><Outlet /></main>
    </div>
  );
}
