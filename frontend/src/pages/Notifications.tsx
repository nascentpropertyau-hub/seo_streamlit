import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { ErrorBox, Spinner } from "../components/ui";
import { ICON, routeFor } from "../components/NotificationBell";

type Note = { id: string; kind: string; title: string; message: string; submission_id: string | null; is_read: boolean; created_at: string };
type Page = { total: number; unread: number; kinds: string[]; items: Note[] };
type Prefs = { email_digest: boolean; email: string; email_available: boolean };
const PAGE = 25;

export default function Notifications() {
  const { user } = useAuth();
  const [data, setData] = useState<Page | null>(null);
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [kind, setKind] = useState("");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");

  const load = useCallback(() => {
    const q = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (kind) q.set("kind", kind);
    if (unreadOnly) q.set("unread_only", "true");
    api<Page>(`/notifications/history?${q}`).then(setData).catch((e) => setError(e.message));
  }, [kind, unreadOnly, offset]);
  useEffect(load, [load]);
  useEffect(() => { api<Prefs>("/notifications/preferences").then(setPrefs).catch((e) => setError(e.message)); }, []);

  async function markRead(ids?: string[]) {
    await api("/notifications/read", { method: "POST", body: JSON.stringify(ids ? { ids } : {}) });
    window.dispatchEvent(new Event("notifications-changed"));
    load();
  }
  async function setEmail(on: boolean) {
    setError(""); setMsg("");
    try { setPrefs(await api<Prefs>("/notifications/preferences", { method: "PUT", body: JSON.stringify({ email_digest: on }) })); setMsg(on ? "E-mail notifications are on." : "E-mail notifications are off."); }
    catch (e: any) { setError(e.message); }
  }
  async function runDigest() {
    setError(""); setMsg("");
    try { const r = await api("/notifications/digest/run", { method: "POST" }); setMsg(r.skipped ? `Skipped: ${r.skipped}` : `Digest run: ${r.sent} sent, ${r.failed} failed.`); }
    catch (e: any) { setError(e.message); }
  }

  return (
    <div className="space-y-4">
      <div><h1 className="text-xl font-semibold">Notifications</h1>
        <p className="text-sm text-slate-500">Every alert addressed to you: lost backlinks, ranking changes, technical problems and task deadlines.</p></div>
      {error && <ErrorBox>{error}</ErrorBox>}
      {msg && <p className="text-sm text-emerald-700">{msg}</p>}

      {prefs && (
        <div className="card flex flex-wrap items-center justify-between gap-3 text-sm">
          <div><b>E-mail notifications</b>
            <p className="text-xs text-slate-500">{prefs.email_available
              ? `Unread alerts are e-mailed to ${prefs.email} in one digest (never one e-mail per alert).`
              : "E-mail is not set up on this server. An administrator can enable it with the SMTP settings; in-app alerts work regardless."}</p></div>
          <div className="flex gap-2">
            <label className="flex items-center gap-2"><input type="checkbox" disabled={!prefs.email_available && !prefs.email_digest} checked={prefs.email_digest} onChange={(e) => setEmail(e.target.checked)} />Send me e-mail</label>
            {user?.role === "admin" && <button className="btn-ghost" onClick={runDigest}>Send digests now</button>}
          </div>
        </div>)}

      <div className="card space-y-3">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <select className="input" value={kind} onChange={(e) => { setKind(e.target.value); setOffset(0); }}>
            <option value="">All types</option>{data?.kinds.map((k) => <option key={k} value={k}>{k.replace(/_/g, " ")}</option>)}</select>
          <label className="flex items-center gap-1"><input type="checkbox" checked={unreadOnly} onChange={(e) => { setUnreadOnly(e.target.checked); setOffset(0); }} />Unread only</label>
          <span className="text-slate-500">{data ? `${data.total} shown · ${data.unread} unread` : ""}</span>
          {data && data.unread > 0 && <button className="btn-ghost ml-auto" onClick={() => markRead()}>Mark all read</button>}
        </div>
        {data === null ? <Spinner /> : data.items.length === 0 ? <p className="text-sm text-slate-500">Nothing here.</p> : (
          <ul className="divide-y divide-slate-100 dark:divide-slate-800">
            {data.items.map((n) => (
              <li key={n.id} className={`flex items-start gap-3 py-2 text-sm ${n.is_read ? "opacity-60" : ""}`}>
                <span className="mt-0.5">{ICON[n.kind] || "•"}</span>
                <div className="flex-1"><div className="font-medium">{n.title}</div><div className="text-xs text-slate-500">{n.message}</div>
                  <div className="mt-0.5 text-[10px] text-slate-400">{new Date(n.created_at).toLocaleString()}</div></div>
                <Link className="text-xs text-brand-600" to={routeFor(n.kind)} onClick={() => !n.is_read && markRead([n.id])}>Open</Link>
                {!n.is_read && <button className="text-xs text-slate-500" onClick={() => markRead([n.id])}>Mark read</button>}
              </li>))}
          </ul>)}
        {data && data.total > PAGE && (
          <div className="flex items-center justify-between text-sm">
            <button className="btn-ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Newer</button>
            <span className="text-slate-500">{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span>
            <button className="btn-ghost" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Older</button>
          </div>)}
      </div>
    </div>
  );
}
