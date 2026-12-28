import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";

type Note = { id: string; kind: string; title: string; message: string; submission_id: string | null; is_read: boolean; created_at: string };
export const ICON: Record<string, string> = { lost: "🔴", recovered: "🟢", live: "✅", changed: "🟠", broken_destination: "⚠️", tech_issue: "🛠️", task_assigned: "📝", task_due_soon: "⏰", task_overdue: "⏳", task_update: "🔄", rank_drop: "📉", rank_up: "📈" };

export const routeFor = (kind: string) =>
  kind.startsWith("task_") ? "/tasks" : kind === "tech_issue" ? "/technical" : kind.startsWith("rank_") ? "/keywords" : "/backlinks";

export default function NotificationBell() {
  const [data, setData] = useState<{ unread: number; items: Note[] }>({ unread: 0, items: [] });
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const load = useCallback(() => api("/notifications").then(setData).catch(() => {}), []);

  useEffect(() => {
    load(); const t = setInterval(load, 60000);
    window.addEventListener("notifications-changed", load);
    return () => { clearInterval(t); window.removeEventListener("notifications-changed", load); };
  }, [load]);
  useEffect(() => {
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  async function readAll() { await api("/notifications/read", { method: "POST", body: JSON.stringify({}) }); load(); }

  return (
    <div className="relative" ref={box}>
      <button className="relative flex h-10 w-10 items-center justify-center rounded-full hover:bg-slate-100 dark:hover:bg-slate-800" aria-label={`Notifications, ${data.unread} unread`} onClick={() => setOpen(!open)}>
        🔔{data.unread > 0 && <span className="absolute -right-1 -top-1 rounded-full bg-rose-600 px-1.5 text-[10px] font-bold text-white">{data.unread}</span>}
      </button>
      {open && (
        <div className="absolute right-0 z-40 mt-2 w-80 rounded-3xl bg-white p-3 shadow-xl ring-1 ring-slate-100 dark:bg-slate-900 dark:ring-slate-800">
          <div className="flex items-center justify-between px-2 py-1 text-xs font-semibold uppercase text-slate-500">
            Notifications {data.unread > 0 && <button className="normal-case text-brand-600" onClick={readAll}>Mark all read</button>}
          </div>
          <div className="max-h-96 overflow-auto">
            {data.items.length === 0 && <p className="p-3 text-sm text-slate-500">Nothing yet. Alerts appear here when a backlink goes live, is lost, or changes.</p>}
            {data.items.map((n) => (
              <Link key={n.id} to={routeFor(n.kind)} onClick={() => setOpen(false)}
                className={`block rounded-lg px-2 py-2 text-sm hover:bg-slate-100 dark:hover:bg-slate-800 ${n.is_read ? "opacity-60" : ""}`}>
                <div className="font-medium">{ICON[n.kind] || "•"} {n.title}</div>
                <div className="text-xs text-slate-500">{n.message}</div>
                <div className="mt-0.5 text-[10px] text-slate-400">{new Date(n.created_at).toLocaleString()}</div>
              </Link>
            ))}
          </div>
          <Link to="/notifications" onClick={() => setOpen(false)} className="mt-1 block border-t border-slate-100 px-2 pt-2 text-center text-xs text-brand-600 dark:border-slate-800">View all and e-mail settings</Link>
        </div>
      )}
    </div>
  );
}
