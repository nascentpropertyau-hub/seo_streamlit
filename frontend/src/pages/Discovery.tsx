import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ApiError, api } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { ErrorBox, Spinner, StatCard } from "../components/ui";

type Option = { id: string; name: string };
type HistoryItem = { event: string; at: string; by?: string; client?: string | null; status?: string; kind?: string; via_override?: boolean };
type Dup = { kind: string; message: string; can_override: boolean; domain: string; history: HistoryItem[]; site_id?: string };
type Site = { id: string; domain: string; name: string | null; category: string | null; status: string; clients_using: number; live_backlinks: number; used_by_this_client: boolean; is_demo: boolean };
type ImportRow = { input: string; result: "new" | "duplicate" | "invalid"; domain: string | null; error: string | null; duplicate: null | { reason: string; site_status: string; history: HistoryItem[] } };
type ImportResult = { total: number; new: number; duplicate: number; invalid: number; skipped_rows: { row: number; error: string }[]; unknown_categories: string[]; rows: ImportRow[] };
type Suggestion = { id: string; domain: string; name: string | null; category: string | null; times_used: number; reason: string };
type Diversity = { total: number; unique_domains: number; live: number; verified: number; dofollow: number; nofollow: number; by_type: { type: string; count: number; share: number }[]; unused_types: string[]; warnings: { code: string; message: string }[]; by_tld: { tld: string; count: number }[] };
type Override = { id: string; domain: string; scope: string; client_name: string | null; reason: string; admin_name: string; created_at: string };

const TABS = ["Import CSV", "Known Sites Library", "Suggestions", "Diversity", "Overrides"] as const;
const label = (s: string) => s.replace(/_/g, " ");
const fmt = (d: string) => new Date(d).toLocaleString();
const PALETTE = ["#4f46e5", "#0ea5e9", "#10b981", "#f59e0b", "#f43f5e", "#8b5cf6", "#14b8a6", "#ec4899", "#84cc16", "#64748b"];

function HistoryList({ items }: { items: HistoryItem[] }) {
  return (
    <ul className="mt-1 list-disc pl-5 text-xs">
      {items.map((h, i) => (
        <li key={i}>{fmt(h.at)} — {h.event}{h.kind ? ` (${label(h.kind)})` : ""}{h.status ? `, ${label(h.status)}` : ""}{h.client ? ` for ${h.client}` : ""}{h.by ? ` by ${h.by}` : ""}{h.via_override ? " [admin override]" : ""}</li>
      ))}
    </ul>
  );
}

/** Shown when a site cannot be used for a client again. Administrators can override with a reason. */
function DuplicateBox({ dup, clientId, siteId, onDone }: { dup: Dup; clientId: string; siteId: string; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState("");
  async function override() {
    setErr("");
    try {
      await api("/overrides", { method: "POST", body: JSON.stringify({ site_id: siteId, scope: "client", client_id: clientId, reason }) });
      await api(`/sites/${siteId}/reuse`, { method: "POST", body: JSON.stringify({ client_id: clientId }) }).catch(() => {});
      onDone();
    } catch (e: any) { setErr(e.message); }
  }
  return (
    <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900" role="alert">
      <b>Duplicate blocked:</b> {dup.message} <span className="text-xs">({dup.domain})</span>
      <HistoryList items={dup.history} />
      {dup.can_override ? (
        <div className="mt-2">
          <label className="text-xs font-semibold">OVERRIDE DUPLICATE RESTRICTION — reason (min. 15 characters; saved with your name and date)
            <input className="input mt-1 w-full" value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          {err && <div className="mt-1 text-xs text-rose-700">{err}</div>}
          <button className="btn-primary mt-2" disabled={reason.trim().length < 15} onClick={override}>Override and allow one more use</button>
        </div>
      ) : <p className="mt-2 text-xs">Only an administrator can override this. Ask one and give the reason.</p>}
    </div>
  );
}

export default function Discovery() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const canManage = isAdmin || user?.role === "manager";
  const [tab, setTab] = useState<(typeof TABS)[number]>("Import CSV");
  const [clients, setClients] = useState<Option[]>([]);
  const [clientId, setClientId] = useState("");
  const [types, setTypes] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    api<Option[]>("/clients").then((c) => { setClients(c); if (c.length === 1) setClientId(c[0].id); });
    api<{ types: string[] }>("/backlinks/meta").then((m) => setTypes(m.types));
  }, []);

  const tabs = TABS.filter((t) => t !== "Overrides" || isAdmin);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">Discovery &amp; Diversity</h1>
        <label className="text-sm">Client{" "}
          <select className="input ml-1" value={clientId} onChange={(e) => { setClientId(e.target.value); setNotice(""); }}>
            <option value="">All / none</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
      </div>
      <div className="flex flex-wrap gap-1 border-b border-slate-200 dark:border-slate-800" role="tablist">
        {tabs.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => { setTab(t); setError(""); setNotice(""); }}
            className={`rounded-t-lg px-4 py-2 text-sm font-medium ${tab === t ? "bg-brand-50 text-brand-700 dark:bg-slate-800 dark:text-white" : "text-slate-500 hover:text-slate-800"}`}>{t}</button>
        ))}
      </div>
      {error && <ErrorBox>{error}</ErrorBox>}
      {notice && <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800">{notice}</div>}
      {tab === "Import CSV" && <ImportTab clientId={clientId} setError={setError} />}
      {tab === "Known Sites Library" && <LibraryTab clientId={clientId} types={types} canManage={canManage} setError={setError} setNotice={setNotice} />}
      {tab === "Suggestions" && <SuggestionsTab clientId={clientId} setError={setError} setNotice={setNotice} />}
      {tab === "Diversity" && <DiversityTab clientId={clientId} setError={setError} />}
      {tab === "Overrides" && isAdmin && <OverridesTab clients={clients} setError={setError} />}
    </div>
  );
}

// ------------------------------------------------------------------ import
function ImportTab({ clientId, setError }: { clientId: string; setError: (s: string) => void }) {
  const [text, setText] = useState("");
  const [fileName, setFileName] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<ImportResult | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [show, setShow] = useState<"all" | "new" | "duplicate" | "invalid">("all");

  function pick(f?: File) {
    if (!f) return;
    if (f.size > 2_000_000) { setError("That file is larger than 2 MB. Split it into smaller files."); return; }
    setFileName(f.name);
    f.text().then(setText);
  }
  async function run() {
    setBusy(true); setError(""); setRes(null);
    try { setRes(await api<ImportResult>("/discovery/import", { method: "POST", body: JSON.stringify({ csv_text: text, client_id: clientId || undefined }) })); }
    catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }
  const rows = (res?.rows || []).filter((r) => show === "all" || r.result === show);
  return (
    <div className="space-y-4">
      <div className="card space-y-3">
        <p className="text-sm text-slate-500">Upload your own seed list. Columns: <b>url</b> (required), name, category, submission_url, notes. Every site goes through the duplicate check; only genuinely new sites are saved as opportunities.</p>
        <input type="file" accept=".csv,.txt,text/csv" aria-label="CSV file" onChange={(e) => pick(e.target.files?.[0])} />
        {fileName && <div className="text-xs text-slate-500">{fileName}</div>}
        <textarea className="input h-32 w-full font-mono text-xs" placeholder={"url,name,category\nexample-directory.com,Example Directory,business_directory"} value={text} onChange={(e) => setText(e.target.value)} />
        <button className="btn-primary" disabled={busy || !text.trim()} onClick={run}>{busy ? "Checking…" : "Check and import"}</button>
        {clientId === "" && <span className="ml-2 text-xs text-slate-400">No client selected: sites are added to the library only.</span>}
      </div>
      {busy && <Spinner />}
      {res && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatCard label="Rows read" value={res.total} />
            <StatCard label="New sites saved" value={res.new} tone="good" />
            <StatCard label="Duplicates excluded" value={res.duplicate} tone="warn" />
            <StatCard label="Invalid" value={res.invalid + res.skipped_rows.length} tone="bad" />
          </div>
          {res.unknown_categories.length > 0 && <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">Unknown categories (saved as typed, but they won't count towards diversity): {res.unknown_categories.join(", ")}</div>}
          {res.skipped_rows.length > 0 && <div className="rounded-lg border border-slate-300 p-3 text-sm">Skipped: {res.skipped_rows.map((r) => `line ${r.row} (${r.error})`).join("; ")}</div>}
          <div className="flex gap-2 text-sm">
            {(["all", "new", "duplicate", "invalid"] as const).map((k) => <button key={k} className={show === k ? "btn-primary" : "btn-ghost"} onClick={() => setShow(k)}>{k}</button>)}
          </div>
          <div className="card overflow-x-auto p-0">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800"><tr><th className="p-3">Input</th><th>Domain</th><th>Result</th><th>Detail</th></tr></thead>
              <tbody>
                {rows.map((r, i) => (
                  <Fragment key={i}>
                    <tr className={`border-b border-slate-100 dark:border-slate-800 ${r.duplicate ? "cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/50" : ""}`} onClick={() => r.duplicate && setOpen(open === i ? null : i)}>
                      <td className="max-w-[16rem] truncate p-3">{r.input}</td><td>{r.domain || "—"}</td>
                      <td><span className={`rounded-full px-2 py-0.5 text-xs font-medium ${r.result === "new" ? "bg-emerald-100 text-emerald-800" : r.result === "duplicate" ? "bg-amber-100 text-amber-800" : "bg-rose-100 text-rose-800"}`}>{r.result}</span></td>
                      <td className="text-xs text-slate-500">{r.error || (r.duplicate ? `${label(r.duplicate.reason)} · click for history` : "saved")}</td>
                    </tr>
                    {open === i && r.duplicate && <tr><td colSpan={4} className="bg-amber-50 p-3 text-amber-900 dark:bg-slate-800 dark:text-amber-200"><HistoryList items={r.duplicate.history} /></td></tr>}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

// ----------------------------------------------------------------- library
function LibraryTab({ clientId, types, canManage, setError, setNotice }: { clientId: string; types: string[]; canManage: boolean; setError: (s: string) => void; setNotice: (s: string) => void }) {
  const [f, setF] = useState({ q: "", category: "", status: "", unused: false });
  const [data, setData] = useState<{ total: number; items: Site[] } | null>(null);
  const [dup, setDup] = useState<{ dup: Dup; siteId: string } | null>(null);
  const load = useCallback(() => {
    const p = new URLSearchParams({ limit: "100" });
    if (f.q) p.set("q", f.q); if (f.category) p.set("category", f.category); if (f.status) p.set("status", f.status);
    if (clientId) { p.set("client_id", clientId); if (f.unused) p.set("unused_by_client", "true"); }
    api<{ total: number; items: Site[] }>(`/sites?${p}`).then(setData).catch((e) => setError(e.message));
  }, [f, clientId, setError]);
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t); }, [load]);

  async function use(s: Site) {
    setError(""); setNotice(""); setDup(null);
    try {
      await api(`/sites/${s.id}/reuse`, { method: "POST", body: JSON.stringify({ client_id: clientId }) });
      setNotice(`${s.domain} is now assigned to this client. Log the backlink under Backlink Management.`); load();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setDup({ dup: e.detail as Dup, siteId: s.id }); else setError((e as Error).message);
    }
  }
  async function setStatus(s: Site, status: string) {
    try { await api(`/sites/${s.id}`, { method: "PATCH", body: JSON.stringify({ status }) }); load(); } catch (e: any) { setError(e.message); }
  }
  return (
    <div className="space-y-3">
      <div className="card flex flex-wrap items-center gap-3">
        <input className="input min-w-[12rem] flex-1" placeholder="Search domain or name" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        <select className="input" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}><option value="">All categories</option>{types.map((t) => <option key={t} value={t}>{label(t)}</option>)}</select>
        <select className="input" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">All statuses</option>{["new_opportunity", "not_reviewed", "approved", "rejected", "assigned", "submitted", "live", "unavailable", "duplicate"].map((s) => <option key={s} value={s}>{label(s)}</option>)}</select>
        <label className="text-sm"><input type="checkbox" disabled={!clientId} checked={f.unused} onChange={(e) => setF({ ...f, unused: e.target.checked })} /> Not yet used by this client</label>
      </div>
      {dup && clientId && <DuplicateBox dup={dup.dup} clientId={clientId} siteId={dup.siteId} onDone={() => { setDup(null); setNotice("Override recorded and the site assigned."); load(); }} />}
      {data === null ? <Spinner /> : data.items.length === 0 ? (
        <div className="card text-sm text-slate-500">The library is empty. Import a CSV seed list on the first tab. Nothing here is invented: every site comes from your own lists.</div>
      ) : (
        <div className="card overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800"><tr><th className="p-3">Site</th><th>Category</th><th>Status</th><th>Clients using</th><th>Live links</th><th /></tr></thead>
            <tbody>
              {data.items.map((s) => (
                <tr key={s.id} className="border-b border-slate-100 dark:border-slate-800">
                  <td className="p-3 font-medium">{s.domain}{s.name ? <span className="ml-2 text-xs font-normal text-slate-500">{s.name}</span> : null}</td>
                  <td className="text-xs">{s.category ? label(s.category) : "—"}</td>
                  <td>{canManage ? (
                    <select className="input py-1 text-xs" value={s.status} onChange={(e) => setStatus(s, e.target.value)}>{["new_opportunity", "not_reviewed", "approved", "rejected", "assigned", "submitted", "live", "unavailable", "duplicate"].map((x) => <option key={x} value={x}>{label(x)}</option>)}</select>
                  ) : <span className="text-xs">{label(s.status)}</span>}</td>
                  <td>{s.clients_using}</td><td>{s.live_backlinks}</td>
                  <td className="pr-3 text-right">{s.used_by_this_client ? <span className="text-xs text-slate-500">used by this client</span>
                    : <button className="btn-ghost py-1 text-xs" disabled={!clientId} title={clientId ? "" : "Choose a client at the top"} onClick={() => use(s)}>Use for client</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="p-3 text-xs text-slate-500">{data.total} site(s){data.total > data.items.length ? `, showing ${data.items.length}` : ""}</div>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------- suggestions
function SuggestionsTab({ clientId, setError, setNotice }: { clientId: string; setError: (s: string) => void; setNotice: (s: string) => void }) {
  const [data, setData] = useState<{ total_candidates: number; items: Suggestion[]; distribution_total: number } | null>(null);
  const load = useCallback(() => { if (clientId) api<any>(`/clients/${clientId}/suggestions`).then(setData).catch((e) => setError(e.message)); else setData(null); }, [clientId, setError]);
  useEffect(load, [load]);
  if (!clientId) return <div className="card text-sm text-slate-500">Choose a client at the top to see suggestions.</div>;
  if (!data) return <Spinner />;
  async function use(s: Suggestion) {
    setError(""); setNotice("");
    try { await api(`/sites/${s.id}/reuse`, { method: "POST", body: JSON.stringify({ client_id: clientId }) }); setNotice(`${s.domain} assigned. Log the backlink under Backlink Management.`); load(); }
    catch (e: any) { setError(e.message); }
  }
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-500">Sites from your library that this client has not used, ranked so the backlink types it has the least of come first. {data.distribution_total === 0 && "This client has no backlinks yet, so all categories rank equally."}</p>
      {data.items.length === 0 ? <div className="card text-sm text-slate-500">No unused sites left in the library for this client. Import more seed lists.</div> : (
        <div className="card divide-y divide-slate-100 p-0 dark:divide-slate-800">
          {data.items.map((s) => (
            <div key={s.id} className="flex items-center justify-between gap-3 p-3">
              <div><div className="font-medium">{s.domain} <span className="text-xs font-normal text-slate-500">{s.category ? label(s.category) : "no category"}</span></div><div className="text-xs text-slate-500">{s.reason} · used by {s.times_used} client(s)</div></div>
              <button className="btn-ghost py-1 text-xs" onClick={() => use(s)}>Use for client</button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------- diversity
function DiversityTab({ clientId, setError }: { clientId: string; setError: (s: string) => void }) {
  const [d, setD] = useState<Diversity | null>(null);
  useEffect(() => { if (clientId) { setD(null); api<Diversity>(`/clients/${clientId}/diversity`).then(setD).catch((e) => setError(e.message)); } }, [clientId, setError]);
  const chart = useMemo(() => (d?.by_type || []).map((x) => ({ name: label(x.type), count: x.count, pct: Math.round(x.share * 100) })), [d]);
  if (!clientId) return <div className="card text-sm text-slate-500">Choose a client at the top to see its backlink diversity.</div>;
  if (!d) return <Spinner />;
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <StatCard label="Backlinks (active)" value={d.total} hint="failed and rejected excluded" />
        <StatCard label="Unique domains" value={d.unique_domains} />
        <StatCard label="Verified live" value={d.live} tone="good" />
        <StatCard label="Dofollow (verified)" value={d.verified ? `${Math.round((100 * d.dofollow) / d.verified)}%` : null} hint={d.verified ? `${d.dofollow} of ${d.verified}` : "run a verification first"} />
      </div>
      {d.warnings.map((w) => <div key={w.code} className={`rounded-lg border p-3 text-sm ${w.code === "too_few" ? "border-slate-300 bg-slate-50 text-slate-700 dark:bg-slate-900 dark:text-slate-300" : "border-amber-300 bg-amber-50 text-amber-900"}`}>{w.message}</div>)}
      <div className="card">
        <h2 className="mb-2 text-sm font-semibold">Backlinks by type</h2>
        {chart.length === 0 ? <p className="text-sm text-slate-500">No backlinks logged for this client yet.</p> : (
          <div style={{ height: Math.max(180, chart.length * 34) }}><ResponsiveContainer>
            <BarChart data={chart} layout="vertical" margin={{ left: 40 }}><CartesianGrid strokeDasharray="3 3" opacity={0.3} />
              <XAxis type="number" allowDecimals={false} /><YAxis type="category" dataKey="name" width={150} tick={{ fontSize: 12 }} />
              <Tooltip formatter={(v: any, _n: any, p: any) => [`${v} (${p.payload.pct}%)`, "Backlinks"]} />
              <Bar dataKey="count" radius={[0, 4, 4, 0]}>{chart.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}</Bar>
            </BarChart></ResponsiveContainer></div>
        )}
      </div>
      {d.unused_types.length > 0 && (
        <div className="card"><h2 className="mb-2 text-sm font-semibold">Types this client has not used yet</h2>
          <div className="flex flex-wrap gap-2">{d.unused_types.map((t) => <span key={t} className="rounded-full bg-slate-100 px-2 py-0.5 text-xs dark:bg-slate-800">{label(t)}</span>)}</div></div>
      )}
    </div>
  );
}

// --------------------------------------------------------------- overrides
function OverridesTab({ clients, setError }: { clients: Option[]; setError: (s: string) => void }) {
  const [list, setList] = useState<Override[] | null>(null);
  const [form, setForm] = useState({ domain: "", scope: "client", client_id: "", reason: "" });
  const [done, setDone] = useState("");
  const load = useCallback(() => api<Override[]>("/overrides").then(setList).catch((e) => setError(e.message)), [setError]);
  useEffect(() => { load(); }, [load]);
  async function create() {
    setError(""); setDone("");
    try {
      const found = await api<{ items: Site[] }>(`/sites?q=${encodeURIComponent(form.domain.trim().toLowerCase())}&limit=10`);
      const site = found.items.find((s) => s.domain === form.domain.trim().toLowerCase().replace(/^www\./, ""));
      if (!site) { setError("No site with that exact domain is in the library."); return; }
      await api("/overrides", { method: "POST", body: JSON.stringify({ site_id: site.id, scope: form.scope, client_id: form.client_id || undefined, reason: form.reason }) });
      setDone(`Override recorded for ${site.domain}. It allows exactly one more use.`); setForm({ ...form, reason: "" }); load();
    } catch (e: any) { setError(e.message); }
  }
  return (
    <div className="space-y-4">
      <div className="card grid gap-3 sm:grid-cols-2">
        <p className="text-sm text-slate-500 sm:col-span-2">OVERRIDE DUPLICATE RESTRICTION. Each override is single-use, recorded with your name, the date and your reason, and can never be edited or deleted.</p>
        <label className="text-sm">Site domain<input className="input mt-1 w-full" placeholder="example-directory.com" value={form.domain} onChange={(e) => setForm({ ...form, domain: e.target.value })} /></label>
        <label className="text-sm">Scope<select className="input mt-1 w-full" value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })}>
          <option value="client">One more use for a client</option><option value="global">One more company-wide suggestion</option><option value="both">Both</option></select></label>
        <label className="text-sm">Client{form.scope === "global" ? " (optional)" : ""}<select className="input mt-1 w-full" value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })}><option value="">Select…</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label className="text-sm">Reason (min. 15 characters)<input className="input mt-1 w-full" value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></label>
        <div className="sm:col-span-2"><button className="btn-primary" disabled={!form.domain || form.reason.trim().length < 15 || (form.scope !== "global" && !form.client_id)} onClick={create}>Record override</button>{done && <span className="ml-3 text-sm text-emerald-700">{done}</span>}</div>
      </div>
      <div className="card overflow-x-auto p-0">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800"><tr><th className="p-3">Date</th><th>Site</th><th>Scope</th><th>Client</th><th>Admin</th><th>Reason</th></tr></thead>
          <tbody>
            {list === null ? <tr><td colSpan={6}><Spinner /></td></tr> : list.length === 0 ? <tr><td colSpan={6} className="p-3 text-slate-500">No overrides yet.</td></tr> :
              list.map((o) => <tr key={o.id} className="border-b border-slate-100 dark:border-slate-800"><td className="p-3 text-xs">{fmt(o.created_at)}</td><td className="font-medium">{o.domain}</td><td>{o.scope}</td><td>{o.client_name || "—"}</td><td>{o.admin_name}</td><td className="max-w-xs text-xs">{o.reason}</td></tr>)}
          </tbody>
        </table>
      </div>
    </div>
  );
}
