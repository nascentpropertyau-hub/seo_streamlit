import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { ErrorBox, Spinner, StatCard } from "../components/ui";

type Option = { id: string; name: string };
type Status = { configured: boolean; monthly_budget_usd: number; month_spend_usd: number; remaining_usd: number; default_depth: number; auto_check_days: number };
type Row = {
  id: string; keyword: string; location: string; device: string; target_domain: string; is_active: boolean;
  search_volume: number | null; position: number | null; depth: number | null; previous_position: number | null;
  change: number | null; status: string; best_position: number | null; ranking_url: string | null;
  last_checked_at: string | null; is_demo: boolean;
};
type Summary = { tracked: number; checked: number; top3: number; top10: number; found: number; not_found: number; avg_position: number | null; improved: number; declined: number };
type Run = { id: string; status: string; total: number; done: number; failed: number; cost_usd: number; error: string | null };
type Estimate = { keywords: number; depth: number; estimated_cost_usd: number; remaining_usd: number; configured: boolean };
type Comp = { id: string; domain: string; name: string | null; keywords_compared: number; found: number; avg_position: number | null; ahead_of_client: number; behind_client: number };
type Sugg = { domain: string; keywords: number; avg_position: number };
type Hist = { keyword: string; location: string; device: string; target_domain: string; competitors: string[]; points: { checked_at: string; position: number | null; depth: number; url: string | null; competitors: Record<string, number | null> }[] };
type Loc = { code: number; name: string; country?: string; type?: string };
type Usage = Status & { recent: { at: string; endpoint: string; cost: number; ok: boolean; detail: string | null }[] };

const TABS = ["Rankings", "Competitors", "Add keywords", "Usage"] as const;
const COLORS = ["#6366f1", "#e11d48", "#0d9488", "#d97706", "#7c3aed", "#0284c7"];
const fmt = (d: string | null) => (d ? new Date(d).toLocaleString() : "—");
const usd = (n: number) => "$" + n.toFixed(n < 1 ? 3 : 2);
const STATUS_TEXT: Record<string, string> = { found: "", not_found: "Not in top", entered: "Entered", dropped_out: "Dropped out", never_checked: "Not checked yet" };

function Change({ r }: { r: Row }) {
  if (r.status === "entered") return <span className="text-emerald-600">▲ new</span>;
  if (r.status === "dropped_out") return <span className="text-rose-600">▼ out</span>;
  if (r.change === null || r.change === 0) return <span className="text-slate-400">–</span>;
  return r.change > 0 ? <span className="text-emerald-600">▲ {r.change}</span> : <span className="text-rose-600">▼ {-r.change}</span>;
}

export default function Keywords() {
  const { user } = useAuth();
  const canSeeUsage = user?.role === "admin" || user?.role === "manager";
  const [status, setStatus] = useState<Status | null>(null);
  const [clients, setClients] = useState<Option[]>([]);
  const [clientId, setClientId] = useState("");
  const [tab, setTab] = useState<(typeof TABS)[number]>("Rankings");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [run, setRun] = useState<Run | null>(null);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [hist, setHist] = useState<Hist | null>(null);
  const [busy, setBusy] = useState(false);
  const poll = useRef<number | undefined>(undefined);

  const loadStatus = useCallback(() => api<Status>("/keywords/status").then(setStatus).catch((e) => setError(e.message)), []);
  const loadRows = useCallback((id: string) =>
    api<{ summary: Summary; items: Row[] }>(`/clients/${id}/keywords`).then((r) => { setRows(r.items); setSummary(r.summary); }).catch((e) => setError(e.message)), []);

  useEffect(() => {
    loadStatus();
    api<Option[]>("/clients").then((c) => { setClients(c); if (c.length) setClientId(c[0].id); });
  }, [loadStatus]);

  const watch = useCallback((id: string, runId: string) => {
    window.clearInterval(poll.current);
    const tick = async () => {
      try {
        const r = await api<Run>(`/rank-runs/${runId}`);
        setRun(r);
        if (r.status !== "queued" && r.status !== "running") {
          window.clearInterval(poll.current);
          loadRows(id); loadStatus();
        }
      } catch (e: any) { window.clearInterval(poll.current); setError(e.message); }
    };
    tick();
    poll.current = window.setInterval(tick, 2000);
  }, [loadRows, loadStatus]);

  useEffect(() => {
    if (!clientId) return;
    setRows(null); setRun(null); setSelected(new Set()); setError(""); setNotice(""); setEstimate(null);
    loadRows(clientId);
    api<Run | null>(`/clients/${clientId}/rank-runs/latest`).then((r) => {
      setRun(r); if (r && (r.status === "queued" || r.status === "running")) watch(clientId, r.id);
    }).catch(() => undefined);
    return () => window.clearInterval(poll.current);
  }, [clientId, loadRows, watch]);

  const running = run?.status === "queued" || run?.status === "running";

  async function askEstimate() {
    setError(""); setNotice("");
    try {
      setEstimate(await api<Estimate>(`/clients/${clientId}/keywords/check`, { method: "POST", body: JSON.stringify({ dry_run: true, keyword_ids: selected.size ? [...selected] : null }) }));
    } catch (e: any) { setError(e.message); }
  }
  async function startCheck() {
    setBusy(true); setError("");
    try {
      const r = await api<Run>(`/clients/${clientId}/keywords/check`, { method: "POST", body: JSON.stringify({ keyword_ids: selected.size ? [...selected] : null }) });
      setEstimate(null); setRun(r); watch(clientId, r.id);
    } catch (e: any) { setError(e.message); setEstimate(null); } finally { setBusy(false); }
  }
  async function refreshVolumes() {
    setBusy(true); setError(""); setNotice("");
    try {
      const r = await api<{ updated: number; no_data: number; cost_usd: number }>(`/clients/${clientId}/keywords/volumes`, { method: "POST" });
      setNotice(`Search volume updated for ${r.updated} keyword(s); ${r.no_data} had no data. Cost ${usd(r.cost_usd)}.`);
      loadRows(clientId); loadStatus();
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }
  async function toggle(r: Row) {
    try { await api(`/keywords/${r.id}`, { method: "PATCH", body: JSON.stringify({ is_active: !r.is_active }) }); loadRows(clientId); } catch (e: any) { setError(e.message); }
  }
  async function remove(r: Row) {
    if (!window.confirm(`Delete "${r.keyword}" and all of its ranking history?`)) return;
    try { await api(`/keywords/${r.id}`, { method: "DELETE" }); loadRows(clientId); } catch (e: any) { setError(e.message); }
  }
  async function openHistory(r: Row) {
    setError("");
    try { setHist(await api<Hist>(`/keywords/${r.id}/history`)); } catch (e: any) { setError(e.message); }
  }

  const pct = status ? Math.min(100, (status.month_spend_usd / Math.max(status.monthly_budget_usd, 0.0001)) * 100) : 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Keyword Tracking</h1>
          <p className="text-sm text-slate-500">Real Google positions from DataForSEO. A keyword that is not found in the checked depth is shown as “not found”, never guessed.</p>
        </div>
        <select aria-label="Client" className="input w-56" value={clientId} onChange={(e) => setClientId(e.target.value)}>
          {clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      </div>

      {status && !status.configured && (
        <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          DataForSEO is not connected, so ranking checks are switched off. Ask an admin to set <code>DATAFORSEO_LOGIN</code> and <code>DATAFORSEO_PASSWORD</code> on the server (the API password from your DataForSEO dashboard, not your account password). You can still add keywords and see cost estimates.
        </div>
      )}
      {status && (
        <div className="card">
          <div className="flex justify-between text-xs text-slate-500"><span>DataForSEO spend this month</span><span>{usd(status.month_spend_usd)} of {usd(status.monthly_budget_usd)} budget</span></div>
          <div className="mt-2 h-2 rounded bg-slate-200 dark:bg-slate-700"><div className={`h-2 rounded ${pct > 85 ? "bg-rose-500" : pct > 60 ? "bg-amber-500" : "bg-emerald-500"}`} style={{ width: `${pct}%` }} /></div>
          <div className="mt-1 text-xs text-slate-400">Checks stop automatically at the budget. {status.auto_check_days > 0 ? `Automatic checks run every ${status.auto_check_days} day(s).` : "Automatic checks are off; use “Check rankings”."}</div>
        </div>
      )}
      {error && <ErrorBox>{error}</ErrorBox>}
      {notice && <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800">{notice}</div>}
      {run && (
        <div className="card text-sm" data-testid="run-box">
          {running
            ? <>Checking rankings… {run.done + run.failed} of {run.total} done <div className="mt-2 h-2 rounded bg-slate-200"><div className="h-2 rounded bg-brand-500" style={{ width: `${run.total ? ((run.done + run.failed) / run.total) * 100 : 0}%` }} /></div></>
            : <>Last check: <b>{run.status}</b> — {run.done} checked{run.failed ? `, ${run.failed} failed or skipped` : ""}, cost {usd(run.cost_usd)}.{run.error && <span className="text-rose-600"> {run.error}</span>}</>}
        </div>
      )}

      <div className="flex gap-1 border-b border-slate-200 dark:border-slate-800">
        {TABS.filter((t) => t !== "Usage" || canSeeUsage).map((t) => (
          <button key={t} onClick={() => { setTab(t); setNotice(""); setError(""); }}
            className={`px-3 py-2 text-sm ${tab === t ? "border-b-2 border-brand-500 font-medium" : "text-slate-500"}`}>{t}</button>
        ))}
      </div>

      {tab === "Rankings" && (
        <>
          {summary && (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
              <StatCard label="Tracked" value={summary.tracked} hint={`${summary.checked} checked`} />
              <StatCard label="Top 3" value={summary.top3} tone="good" />
              <StatCard label="Top 10" value={summary.top10} tone="good" />
              <StatCard label="Avg position" value={summary.avg_position} hint={`${summary.not_found} not found`} />
              <StatCard label="Improved / declined" value={`${summary.improved} / ${summary.declined}`} />
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn-primary" disabled={busy || running || !rows?.length} onClick={askEstimate}>
              {selected.size ? `Check ${selected.size} selected` : "Check rankings"}
            </button>
            <button className="btn-ghost" disabled={busy || !rows?.length || !status?.configured} onClick={refreshVolumes}>Refresh search volume</button>
            <span className="text-xs text-slate-400">You will see the cost before anything is charged.</span>
          </div>
          {estimate && (
            <div role="dialog" aria-label="Confirm check" className="card border-brand-500">
              <div className="text-sm">Checking <b>{estimate.keywords}</b> keyword(s) to the top <b>{estimate.depth}</b> will cost about <b>{usd(estimate.estimated_cost_usd)}</b> (estimate; the real cost is recorded from DataForSEO). Budget left this month: {usd(estimate.remaining_usd)}.</div>
              <div className="mt-2 flex gap-2">
                <button className="btn-primary" disabled={busy || !estimate.configured} onClick={startCheck}>Confirm and check</button>
                <button className="btn-ghost" onClick={() => setEstimate(null)}>Cancel</button>
              </div>
              {!estimate.configured && <div className="mt-2 text-xs text-amber-700">DataForSEO is not connected, so this cannot run yet.</div>}
            </div>
          )}
          {rows === null ? <Spinner /> : rows.length === 0 ? (
            <div className="card text-sm text-slate-500">No keywords tracked for this client yet. Use the “Add keywords” tab.</div>
          ) : (
            <div className="card overflow-x-auto p-0">
              <table className="w-full text-left text-sm">
                <thead className="text-xs uppercase text-slate-500"><tr>
                  <th className="p-2"><input type="checkbox" aria-label="Select all" checked={selected.size === rows.length} onChange={(e) => setSelected(e.target.checked ? new Set(rows.map((r) => r.id)) : new Set())} /></th>
                  <th className="p-2">Keyword</th><th className="p-2">Position</th><th className="p-2">Change</th><th className="p-2">Best</th>
                  <th className="p-2">Volume</th><th className="p-2">Checked</th><th className="p-2" />
                </tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className={`border-t border-slate-100 dark:border-slate-800 ${r.is_active ? "" : "opacity-50"}`}>
                      <td className="p-2"><input type="checkbox" aria-label={`Select ${r.keyword}`} checked={selected.has(r.id)} onChange={(e) => { const s = new Set(selected); e.target.checked ? s.add(r.id) : s.delete(r.id); setSelected(s); }} /></td>
                      <td className="p-2"><button className="font-medium text-brand-600 hover:underline" onClick={() => openHistory(r)}>{r.keyword}</button>
                        <div className="text-xs text-slate-400">{r.location} · {r.device} · {r.target_domain}{!r.is_active && " · paused"}{r.is_demo && " · DEMO"}</div></td>
                      <td className="p-2">{r.position !== null ? <b>{r.position}</b> : <span className="text-slate-400">{STATUS_TEXT[r.status] ? `${STATUS_TEXT[r.status]}${r.status === "not_found" && r.depth ? " " + r.depth : ""}` : "—"}</span>}</td>
                      <td className="p-2"><Change r={r} /></td>
                      <td className="p-2">{r.best_position ?? "—"}</td>
                      <td className="p-2">{r.search_volume ?? "—"}</td>
                      <td className="p-2 text-xs text-slate-500">{fmt(r.last_checked_at)}</td>
                      <td className="whitespace-nowrap p-2 text-xs">
                        <button className="mr-2 text-slate-500 hover:underline" onClick={() => toggle(r)}>{r.is_active ? "Pause" : "Resume"}</button>
                        <button className="text-rose-600 hover:underline" onClick={() => remove(r)}>Delete</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {hist && <HistoryPanel hist={hist} onClose={() => setHist(null)} />}
        </>
      )}
      {tab === "Competitors" && clientId && <Competitors clientId={clientId} hasChecks={!!rows?.some((r) => r.status !== "never_checked")} />}
      {tab === "Add keywords" && clientId && <AddKeywords clientId={clientId} onAdded={(m) => { setNotice(m); setTab("Rankings"); loadRows(clientId); }} />}
      {tab === "Usage" && canSeeUsage && <UsageTab />}
    </div>
  );
}

function HistoryPanel({ hist, onClose }: { hist: Hist; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { ref.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" }); }, [hist]);
  const data = hist.points.map((p) => ({ date: new Date(p.checked_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }), you: p.position, ...p.competitors }));
  return (
    <div className="card" role="region" aria-label="Ranking history" ref={ref}>
      <div className="flex justify-between">
        <div><div className="font-medium">{hist.keyword}</div><div className="text-xs text-slate-500">{hist.location} · {hist.device} · {hist.target_domain}</div></div>
        <button className="text-sm text-slate-500" onClick={onClose}>Close</button>
      </div>
      {hist.points.length === 0 ? <p className="mt-3 text-sm text-slate-500">No checks yet.</p> : (
        <>
          <div className="mt-3 h-64">
            <ResponsiveContainer>
              <LineChart data={data}>
                <CartesianGrid strokeDasharray="3 3" stroke="#cbd5e1" />
                <XAxis dataKey="date" fontSize={11} />
                <YAxis reversed allowDecimals={false} domain={[1, "dataMax"]} fontSize={11} />
                <Tooltip />
                <Legend />
                <Line type="monotone" dataKey="you" name={hist.target_domain} stroke={COLORS[0]} strokeWidth={2} connectNulls={false} />
                {hist.competitors.map((c, i) => <Line key={c} type="monotone" dataKey={c} stroke={COLORS[(i + 1) % COLORS.length]} strokeDasharray="4 3" connectNulls={false} />)}
              </LineChart>
            </ResponsiveContainer>
          </div>
          <p className="mt-1 text-xs text-slate-400">Position 1 is the top. A gap in a line means “not found” in the checked depth at that time.</p>
        </>
      )}
    </div>
  );
}

function Competitors({ clientId, hasChecks }: { clientId: string; hasChecks: boolean }) {
  const [list, setList] = useState<Comp[] | null>(null);
  const [sugg, setSugg] = useState<Sugg[]>([]);
  const [domain, setDomain] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<Comp[]>(`/clients/${clientId}/competitors`).then(setList).catch((e) => setError(e.message));
    api<Sugg[]>(`/clients/${clientId}/competitors/suggestions`).then(setSugg).catch(() => undefined);
  }, [clientId]);
  useEffect(() => { load(); }, [load]);
  async function add(d: string) {
    setError("");
    try { await api(`/clients/${clientId}/competitors`, { method: "POST", body: JSON.stringify({ domain: d }) }); setDomain(""); load(); } catch (e: any) { setError(e.message); }
  }
  async function del(c: Comp) {
    try { await api(`/competitors/${c.id}`, { method: "DELETE" }); load(); } catch (e: any) { setError(e.message); }
  }
  return (
    <div className="space-y-4">
      {error && <ErrorBox>{error}</ErrorBox>}
      <form className="flex gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); if (domain.trim()) add(domain.trim()); }}>
        <input className="input flex-1" placeholder="competitor.com" aria-label="Competitor domain" value={domain} onChange={(e) => setDomain(e.target.value)} />
        <button className="btn-primary" type="submit">Add competitor</button>
      </form>
      <p className="text-xs text-slate-400">Competitors cost nothing extra: they are read from the same search results already fetched for the client’s keywords.</p>
      {list === null ? <Spinner /> : list.length === 0 ? <div className="card text-sm text-slate-500">No competitors added yet.</div> : (
        <div className="card overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="text-xs uppercase text-slate-500"><tr><th className="p-2">Competitor</th><th className="p-2">Keywords found</th><th className="p-2">Avg position</th><th className="p-2">Ahead of client</th><th className="p-2">Behind client</th><th className="p-2" /></tr></thead>
            <tbody>{list.map((c) => (
              <tr key={c.id} className="border-t border-slate-100 dark:border-slate-800">
                <td className="p-2 font-medium">{c.domain}</td>{c.keywords_compared === 0
                  ? <td className="p-2 text-xs text-slate-500" colSpan={4}>Not compared yet. Positions are recorded for this competitor from the next ranking check.</td>
                  : <><td className="p-2">{c.found} / {c.keywords_compared}</td>
                <td className="p-2">{c.avg_position ?? "—"}</td><td className="p-2 text-rose-600">{c.ahead_of_client}</td><td className="p-2 text-emerald-600">{c.behind_client}</td></>}
                <td className="p-2 text-xs"><button className="text-rose-600 hover:underline" onClick={() => del(c)}>Remove</button></td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
      <div>
        <h2 className="mb-2 text-sm font-semibold">Suggested competitors</h2>
        {!hasChecks ? <p className="text-sm text-slate-500">Run a ranking check first; suggestions come from the real top-10 results.</p>
          : sugg.length === 0 ? <p className="text-sm text-slate-500">No new domains to suggest.</p> : (
          <div className="flex flex-wrap gap-2">{sugg.slice(0, 12).map((s) => (
            <button key={s.domain} className="rounded-full border border-slate-300 px-3 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800" onClick={() => add(s.domain)}>
              + {s.domain} <span className="text-slate-400">({s.keywords} kw, avg {s.avg_position})</span></button>))}</div>)}
      </div>
    </div>
  );
}

function AddKeywords({ clientId, onAdded }: { clientId: string; onAdded: (msg: string) => void }) {
  const [text, setText] = useState("");
  const [device, setDevice] = useState("desktop");
  const [lang, setLang] = useState("en");
  const [loc, setLoc] = useState<Loc>({ code: 2840, name: "United States" });
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Loc[]>([]);
  const [manual, setManual] = useState(false);
  const [target, setTarget] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (q.trim().length < 2) { setHits([]); return; }
    const t = window.setTimeout(() => api<{ configured: boolean; items: Loc[] }>(`/keywords/locations?q=${encodeURIComponent(q.trim())}`)
      .then((r) => { setHits(r.items); if (!r.configured) setManual(true); }).catch(() => setManual(true)), 300);
    return () => window.clearTimeout(t);
  }, [q]);

  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    try {
      const r = await api<{ created: string[]; duplicates: string[]; invalid: { keyword: string; reason: string }[] }>(`/clients/${clientId}/keywords`, {
        method: "POST",
        body: JSON.stringify({ keywords: text, location_code: loc.code, location_name: loc.name, language_code: lang, device, target_domain: target.trim() || null }),
      });
      if (r.invalid.length) setError(`${r.invalid.length} not added: ${r.invalid.slice(0, 3).map((i) => `“${i.keyword.slice(0, 30)}” (${i.reason})`).join("; ")}`);
      if (r.created.length || !r.invalid.length) {
        onAdded(`Added ${r.created.length} keyword(s)${r.duplicates.length ? `, skipped ${r.duplicates.length} already tracked` : ""}${r.invalid.length ? `, ${r.invalid.length} invalid` : ""}.`);
      }
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }

  return (
    <form className="card space-y-3" onSubmit={submit}>
      {error && <ErrorBox>{error}</ErrorBox>}
      <label className="block text-sm font-medium">Keywords <span className="font-normal text-slate-400">(one per line, up to 80 characters and 10 words each)</span>
        <textarea className="input mt-1 h-32 w-full" value={text} onChange={(e) => setText(e.target.value)} placeholder={"emergency plumber london\nboiler repair cost"} required />
      </label>
      <div className="grid gap-3 md:grid-cols-3">
        <div className="text-sm font-medium">Location
          <div className="mt-1 rounded border border-slate-300 p-2 text-sm dark:border-slate-700">{loc.name} <span className="text-slate-400">(code {loc.code})</span></div>
          {!manual && <input className="input mt-1 w-full" placeholder="Search a country or city…" aria-label="Search location" value={q} onChange={(e) => setQ(e.target.value)} />}
          {hits.length > 0 && <ul className="mt-1 max-h-40 overflow-auto rounded border border-slate-200 text-sm dark:border-slate-700">
            {hits.map((h) => <li key={h.code}><button type="button" className="block w-full px-2 py-1 text-left hover:bg-slate-100 dark:hover:bg-slate-800" onClick={() => { setLoc(h); setQ(""); setHits([]); }}>{h.name}{h.type ? <span className="text-xs text-slate-400"> · {h.type}</span> : null}</button></li>)}
          </ul>}
          {manual && <div className="mt-1 space-y-1">
            <input className="input w-full" type="number" aria-label="Location code" placeholder="Location code" value={loc.code} onChange={(e) => setLoc({ ...loc, code: Number(e.target.value) })} />
            <input className="input w-full" aria-label="Location name" placeholder="Location name" value={loc.name} onChange={(e) => setLoc({ ...loc, name: e.target.value })} />
            <p className="text-xs text-slate-400">Location search needs DataForSEO to be connected, so enter the code and name by hand.</p></div>}
          {!manual && <button type="button" className="mt-1 text-xs text-slate-500 underline" onClick={() => setManual(true)}>Enter a code manually</button>}
        </div>
        <label className="block text-sm font-medium">Device
          <select className="input mt-1 w-full" value={device} onChange={(e) => setDevice(e.target.value)}><option value="desktop">Desktop</option><option value="mobile">Mobile</option></select>
          <span className="mt-3 block">Language code</span>
          <input className="input mt-1 w-full" value={lang} maxLength={10} onChange={(e) => setLang(e.target.value)} />
        </label>
        <label className="block text-sm font-medium">Domain to track <span className="font-normal text-slate-400">(optional)</span>
          <input className="input mt-1 w-full" placeholder="Defaults to the client’s website" value={target} onChange={(e) => setTarget(e.target.value)} />
          <span className="mt-1 block text-xs font-normal text-slate-400">Needed only if the client has more than one website.</span>
        </label>
      </div>
      <button className="btn-primary" disabled={busy || !text.trim()}>Add keywords</button>
    </form>
  );
}

function UsageTab() {
  const [u, setU] = useState<Usage | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<Usage>("/keywords/usage").then(setU).catch((e) => setError(e.message)); }, []);
  if (error) return <ErrorBox>{error}</ErrorBox>;
  if (!u) return <Spinner />;
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-3 gap-3">
        <StatCard label="Spent this month" value={usd(u.month_spend_usd)} />
        <StatCard label="Budget" value={usd(u.monthly_budget_usd)} />
        <StatCard label="Remaining" value={usd(u.remaining_usd)} />
      </div>
      <div className="card overflow-x-auto p-0">
        <table className="w-full text-left text-sm">
          <thead className="text-xs uppercase text-slate-500"><tr><th className="p-2">When</th><th className="p-2">Call</th><th className="p-2">Cost</th><th className="p-2">Result</th></tr></thead>
          <tbody>{u.recent.length === 0 ? <tr><td className="p-3 text-slate-500" colSpan={4}>No paid calls yet.</td></tr> : u.recent.map((r, i) => (
            <tr key={i} className="border-t border-slate-100 dark:border-slate-800"><td className="p-2 text-xs">{fmt(r.at)}</td><td className="p-2 text-xs">{r.endpoint}</td>
              <td className="p-2">{usd(r.cost)}</td><td className="p-2 text-xs">{r.ok ? "OK" : <span className="text-rose-600">{r.detail || "Failed"}</span>}</td></tr>))}</tbody>
        </table>
      </div>
    </div>
  );
}
