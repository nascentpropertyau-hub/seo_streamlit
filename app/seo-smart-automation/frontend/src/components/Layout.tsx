import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import NotificationBell from "./NotificationBell";

// The 8 modules from the specification.
export const MODULES = [
  { path: "/", label: "Dashboard", short: "Overview", icon: "▦" },
  { path: "/audit", label: "Website Audit", short: "Audit", icon: "✔" },
  { path: "/backlinks", label: "Backlink Management", short: "Backlinks", icon: "🔗" },
  { path: "/discovery", label: "Discovery & Diversity", short: "Discovery", icon: "🧭" },
  { path: "/keywords", label: "Keyword Tracking", short: "Keywords", icon: "📈" },
  { path: "/technical", label: "Technical SEO", short: "Technical", icon: "⚙" },
  { path: "/tasks", label: "Task Management", short: "Tasks", icon: "☑" },
  { path: "/reports", label: "Reports", short: "Reports", icon: "📄" },
];

export default function Layout() {
  const { user, logout } = useAuth();
  const [dark, setDark] = useState(() => localStorage.getItem("theme") === "dark");

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("theme", dark ? "dark" : "light");
  }, [dark]);

  const initials = (user?.name || "?").split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  const link = ({ isActive }: { isActive: boolean }) =>
    `flex shrink-0 items-center gap-3 rounded-full px-4 py-2.5 text-sm font-medium transition ${isActive ? "bg-ink text-white dark:bg-brand-500" : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"}`;

  return (
    <div className="p-2 sm:p-5">
      <div className="mx-auto max-w-[1600px] rounded-4xl bg-surface p-3 shadow-soft dark:bg-slate-950 sm:p-5">
        {/* top bar: brand | theme switch, notifications, account */}
        <header className="flex items-center gap-3">
          <div className="pill flex items-center gap-2 py-1.5 pl-1.5 pr-4">
            <span className="flex h-9 w-9 items-center justify-center rounded-full bg-brand-500 font-display text-lg text-white">S</span>
            <span className="hidden font-display text-base md:inline">SEO Smart Automation</span>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <div role="group" aria-label="Theme" className="pill flex p-1">
              <button onClick={() => setDark(false)} aria-pressed={!dark} aria-label="Light mode" className={`rounded-full px-3 py-1.5 text-sm ${!dark ? "bg-ink text-white" : "text-slate-500"}`}>☀<span className="hidden sm:inline"> Light</span></button>
              <button onClick={() => setDark(true)} aria-pressed={dark} aria-label="Dark mode" className={`rounded-full px-3 py-1.5 text-sm ${dark ? "bg-brand-500 text-white" : "text-slate-500"}`}>☾<span className="hidden sm:inline"> Dark</span></button>
            </div>
            <div className="pill flex items-center gap-1 p-1.5">
              <NotificationBell />
              <div className="ml-1 flex items-center gap-2 rounded-full bg-slate-50 py-1 pl-1 pr-3 dark:bg-slate-800">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-brand-100 text-xs font-bold text-brand-700">{initials}</span>
                <span className="hidden leading-tight sm:block"><span className="block text-xs font-semibold">{user?.name}</span><span className="block text-[10px] capitalize text-slate-500">{user?.role}</span></span>
              </div>
              <button className="flex h-9 w-9 items-center justify-center rounded-full text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800" onClick={logout} aria-label="Log out" title="Log out">↪</button>
            </div>
          </div>
        </header>

        <div className="mt-5 flex flex-col gap-4 lg:flex-row lg:gap-5">
          {/* all features on the left */}
          <nav aria-label="Modules" className="flex shrink-0 gap-1 self-start overflow-x-auto rounded-3xl bg-white p-2 shadow-soft dark:bg-slate-900 max-lg:w-full lg:w-60 lg:flex-col lg:p-3">
            {MODULES.map((m) => (
              <NavLink key={m.path} to={m.path} end={m.path === "/"} className={link}>
                <span className="w-5 text-center text-base">{m.icon}</span><span className="whitespace-nowrap">{m.label}</span>
              </NavLink>
            ))}
            <div className="hidden border-t border-slate-100 pt-2 dark:border-slate-800 lg:mt-2 lg:block" />
            <NavLink to="/notifications" className={link}><span className="w-5 text-center text-base">✉</span><span className="whitespace-nowrap">Notifications</span></NavLink>
          </nav>
          <main className="min-w-0 flex-1"><Outlet /></main>
        </div>
      </div>
    </div>
  );
}
