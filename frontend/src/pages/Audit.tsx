import { FormEvent, useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { ErrorBox, RatingBadge, Spinner, StatusBadge } from "../components/ui";

type Option = { id: string; name: string };
type Website = { id: string; client_id: string; url: string; domain: string };
type AuditRow = {
  id: string; client_id: string; url: string; status: string; created_at: string; error: string | null;
  summary: { errors?: number; warnings?: number; recommendations?: number } | null;
};
type Issue = { id: string; category: string; severity: "error" | "warning" | "recommendation"; code: string; message: string; page_url: string | null };
type Metric = { value: number; rating: string; source: string; lab_value?: number };
type Perf = { strategy: string; score: number | null; rating: string | null; metrics: Record<string, Metric> | null; recommendations: { id: string; title: string; detail: string | null; savings_ms: number }[] | null; error: string | null };
type Detail = AuditRow & {
  issues: Issue[]; performance: Perf[];
  pages: { url: string; status_code: number | null; title: string | null; h1_count: number | null; images_missing_alt: number | null; internal_links: number | null; external_links: number | null }[];
  summary: { health?: any; pages_crawled?: number; links_checked?: number; skipped_by_robots?: number; errors?: number; warnings?: number; recommendations?: number } | null;
};

const METRIC_NAMES: Record<string, string> = { lcp_ms: "Largest Contentful Paint (LCP)", inp_ms: "Interaction to Next Paint (INP)", cls: "Cumulative Layout Shift (CLS)", fcp_ms: "First Contentful Paint (FCP)", ttfb_ms: "Time to First Byte (TTFB)" };
const SEV_TABS = [
  { key: "error", label: "Errors", color: "text-rose-600" },
  { key: "warning", label: "Warnings", color: "text-amber-600" },
  { key: "recommendation", label: "Recommendations", color: "text-sky-600" },
] as const;
const CAT_LABEL: Record<string, string> = { health: "Health", onpage: "On-page", performance: "Performance" };

export default function Audit() {
  const { user } = useAuth();
  const [newClient, setNewClient] = useState<string | null>(null);
  const [clients, setClients] = useState<Option[]>([]);
  const [websites, setWebsites] = useState<Website[]>([]);
  const [audits, setAudits] = useState<AuditRow[]>([]);
  const [form, setForm] = useState({ client_id: "", website_id: "", url: "", max_pages: 25, run_pagespeed: true });
  const [newSite, setNewSite] = useState({ url: "", niche: "", country: "" });
  const [showAdd, setShowAdd] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [tab, setTab] = useState<"error" | "warning" | "recommendation">("error");

  const loadAudits = useCallback(() => api<AuditRow[]>("/audits").then(setAudits).catch((e) => setError(e.message)), []);
  const loadWebsites = useCallback((cid: string) => cid ? api<Website[]>(`/websites?client_id=${cid}`).then(setWebsites) : setWebsites([]), []);

  useEffect(() => { api<Option[]>("/clients").then((c) => { setClients(c); if (c.length === 1) setForm((f) => ({ ...f, client_id: c[0].id })); }); loadAudits(); }, [loadAudits]);
  useEffect(() => { loadWebsites(form.client_id); }, [form.client_id, loadWebsites]);

  // Poll while something is queued/running.
  const busyAudit = audits.some((a) => a.status === "queued" || a.status === "running") || detail?.status === "queued" || detail?.status === "running";
  useEffect(() => {
    if (!busyAudit) return;
    const t = setInterval(() => { loadAudits(); if (selected) api<Detail>(`/audits/${selected}`).then(setDetail).catch(() => {}); }, 3000);
    return () => clearInterval(t);
  }, [busyAudit, selected, loadAudits]);

  async function open(id: string) {
    setSelected(id); setDetail(null); setTab("error");
    try { setDetail(await api<Detail>(`/audits/${id}`)); } catch (e: any) { setError(e.message); }
  }

  async function start(e: FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    try {
      const body: any = { client_id: form.client_id, max_pages: form.max_pages, run_pagespeed: form.run_pagespeed };
      if (form.website_id) body.website_id = form.website_id; else body.url = form.url;
      const a = await api<AuditRow>("/audits", { method: "POST", body: JSON.stringify(body) });
      await loadAudits(); await open(a.id);
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function createClient(e: FormEvent) {
    e.preventDefault(); setError("");
    try {
      const c = await api<Option>("/clients", { method: "POST", body: JSON.stringify({ name: newClient }) });
      setClients(await api<Option[]>("/clients")); setForm((f) => ({ ...f, client_id: c.id, website_id: "" })); setNewClient(null);
    } catch (err: any) { setError(err.message); }
  }

  async function addWebsite(e: FormEvent) {
    e.preventDefault(); setError("");
    try {
      const w = await api<Website>("/websites", { method: "POST", body: JSON.stringify({ client_id: form.client_id, ...newSite, niche: newSite.niche || null, country: newSite.country || null }) });
      await loadWebsites(form.client_id); setForm({ ...form, website_id: w.id }); setNewSite({ url: "", niche: "", country: "" }); setShowAdd(false);
    } catch (err: any) { setError(err.message); }
  }

  const clientName = (id: string) => clients.find((c) => c.id === id)?.name ?? "";

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Website Audit</h1>
      {error && <ErrorBox>{error}</ErrorBox>}

      <form onSubmit={start} className="card space-y-3">
        <h2 className="font-medium">Run a new audit</h2>
        <div className="grid gap-3 md:grid-cols-3">
          <label className="text-sm">Client
            <select className="input mt-1 w-full" required value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value, website_id: "" })}>
              <option value="">Select a client…</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
          <label className="text-sm">Website
            <select className="input mt-1 w-full" value={form.website_id} onChange={(e) => setForm({ ...form, website_id: e.target.value })} disabled={!form.client_id}>
              <option value="">Enter a URL instead…</option>{websites.map((w) => <option key={w.id} value={w.id}>{w.domain}</option>)}
            </select>
          </label>
          <label className="text-sm">URL
            <input className="input mt-1 w-full" placeholder="https://example.com" value={form.website_id ? websites.find((w) => w.id === form.website_id)?.url ?? "" : form.url}
              disabled={!!form.website_id} onChange={(e) => setForm({ ...form, url: e.target.value })} required={!form.website_id} />
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <label>Pages to crawl <input className="input ml-1 w-20" type="number" min={1} max={50} value={form.max_pages} onChange={(e) => setForm({ ...form, max_pages: Number(e.target.value) })} /></label>
          <label className="flex items-center gap-1"><input type="checkbox" checked={form.run_pagespeed} onChange={(e) => setForm({ ...form, run_pagespeed: e.target.checked })} /> Include PageSpeed analysis</label>
          <button className="btn-primary" disabled={busy || !form.client_id}>{busy ? "Starting…" : "Run audit"}</button>
          <button type="button" className="btn-ghost" disabled={!form.client_id} onClick={() => setShowAdd(!showAdd)}>+ Add website to client</button>
          {user?.role !== "employee" && <button type="button" className="btn-ghost" onClick={() => setNewClient(newClient === null ? "" : null)}>+ New client</button>}
        </div>
        {newClient !== null && (
          <div className="flex flex-wrap items-end gap-2 rounded-lg border border-dashed border-slate-300 p-3 text-sm dark:border-slate-700">
            <label>Client name <input className="input ml-1" value={newClient} onChange={(e) => setNewClient(e.target.value)} placeholder="Acme Dental" /></label>
            <button type="button" className="btn-primary" disabled={!newClient.trim()} onClick={createClient as any}>Save client</button>
          </div>
        )}
        {showAdd && (
          <div className="flex flex-wrap items-end gap-2 rounded-lg border border-dashed border-slate-300 p-3 text-sm dark:border-slate-700">
            <label>URL <input className="input ml-1" required value={newSite.url} onChange={(e) => setNewSite({ ...newSite, url: e.target.value })} placeholder="example.com" /></label>
            <label>Niche <input className="input ml-1 w-36" value={newSite.niche} onChange={(e) => setNewSite({ ...newSite, niche: e.target.value })} /></label>
            <label>Country <input className="input ml-1 w-28" value={newSite.country} onChange={(e) => setNewSite({ ...newSite, country: e.target.value })} /></label>
            <button type="button" className="btn-primary" onClick={addWebsite as any}>Save website</button>
          </div>
        )}
      </form>

      <div className="card">
        <h2 className="mb-2 font-medium">Audit history</h2>
        {audits.length === 0 ? <p className="text-sm text-slate-400">No audits yet.</p> : (
          <div className="overflow-x-auto"><table className="w-full text-left text-sm">
            <thead className="text-xs uppercase text-slate-500"><tr><th className="pb-1">Website</th><th>Client</th><th>Status</th><th>Errors</th><th>Warnings</th><th>Tips</th><th>Date</th></tr></thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {audits.map((a) => (
                <tr key={a.id} onClick={() => open(a.id)} className={`cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800 ${selected === a.id ? "bg-brand-50 dark:bg-slate-800" : ""}`}>
                  <td className="py-2 pr-2">{a.url}</td><td>{clientName(a.client_id)}</td><td><StatusBadge status={a.status} /></td>
                  <td className="text-rose-600">{a.summary?.errors ?? "-"}</td><td className="text-amber-600">{a.summary?.warnings ?? "-"}</td><td>{a.summary?.recommendations ?? "-"}</td>
                  <td className="whitespace-nowrap">{new Date(a.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody></table></div>
        )}
      </div>

      {selected && !detail && <Spinner />}
      {detail && <AuditDetail d={detail} tab={tab} setTab={setTab} />}
    </div>
  );
}

function AuditDetail({ d, tab, setTab }: { d: Detail; tab: "error" | "warning" | "recommendation"; setTab: (t: any) => void }) {
  const h = d.summary?.health;
  const inProgress = d.status === "queued" || d.status === "running";
  const shown = d.issues.filter((i) => i.severity === tab);
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3"><h2 className="text-lg font-semibold">Results for {d.url}</h2><StatusBadge status={d.status} /></div>
      {inProgress && <div className="card flex items-center gap-3 text-sm"><div className="h-5 w-5 animate-spin rounded-full border-2 border-slate-300 border-t-brand-500" />Audit in progress. This page updates automatically.</div>}
      {d.status === "failed" && <ErrorBox>The audit failed: {d.error}</ErrorBox>}

      {h && (
        <div className="card">
          <h3 className="mb-2 font-medium">Website health</h3>
          <dl className="grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
            <div><dt className="text-xs text-slate-500">Availability</dt><dd>{h.available ? "Online" : "Not reachable"}</dd></div>
            <div><dt className="text-xs text-slate-500">HTTP status</dt><dd>{h.status_code ?? h.error ?? "-"}</dd></div>
            <div><dt className="text-xs text-slate-500">Response time</dt><dd>{h.response_ms != null ? `${h.response_ms} ms` : "-"}</dd></div>
            <div><dt className="text-xs text-slate-500">SSL certificate</dt><dd>{h.ssl ? (h.ssl.valid ? `Valid, ${h.ssl.days_left} days left` : "Problem") : "No HTTPS"}</dd></div>
            <div className="col-span-2"><dt className="text-xs text-slate-500">Final URL</dt><dd className="break-all">{h.final_url ?? "-"}</dd></div>
            <div><dt className="text-xs text-slate-500">Server</dt><dd>{h.server ?? "-"}</dd></div>
            <div><dt className="text-xs text-slate-500">Redirects</dt><dd>{h.redirect_chain?.length ?? 0}</dd></div>
          </dl>
          {h.redirect_chain?.length > 0 && <ol className="mt-2 list-decimal pl-5 text-xs text-slate-500">{h.redirect_chain.map((r: any, i: number) => <li key={i}>{r.status}: {r.from} → {r.to}</li>)}</ol>}
        </div>
      )}

      {d.performance.length > 0 && (
        <div className="grid gap-4 md:grid-cols-2">
          {d.performance.map((p) => (
            <div key={p.strategy} className="card">
              <div className="flex items-center justify-between"><h3 className="font-medium capitalize">{p.strategy} performance</h3><RatingBadge rating={p.rating} /></div>
              {p.error && <p className="mt-2 text-sm text-slate-500">{p.error}</p>}
              {p.score != null && <div className="mt-1 text-3xl font-semibold">{p.score}<span className="text-base text-slate-400">/100</span></div>}
              {p.metrics && Object.keys(p.metrics).length > 0 && (
                <table className="mt-3 w-full text-sm"><tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {Object.entries(p.metrics).map(([k, m]) => (
                    <tr key={k}><td className="py-1.5">{METRIC_NAMES[k]}</td>
                      <td className="whitespace-nowrap text-right">{m.value}{k === "cls" ? "" : " ms"} <span className="text-[10px] uppercase text-slate-400">{m.source}</span></td>
                      <td className="pl-2 text-right"><RatingBadge rating={m.rating} /></td></tr>
                  ))}</tbody></table>
              )}
              {p.recommendations && p.recommendations.length > 0 && (
                <div className="mt-3"><div className="text-xs font-medium uppercase text-slate-500">How to improve</div>
                  <ul className="mt-1 list-disc space-y-1 pl-5 text-sm">{p.recommendations.map((r) => <li key={r.id}>{r.title}{r.savings_ms > 0 && <span className="text-slate-500"> (up to {r.savings_ms} ms)</span>}</li>)}</ul></div>
              )}
            </div>
          ))}
        </div>
      )}

      {d.status === "completed" && (
        <div className="card">
          <div className="mb-3 flex flex-wrap gap-2 border-b border-slate-200 dark:border-slate-800">
            {SEV_TABS.map((t) => (
              <button key={t.key} onClick={() => setTab(t.key)} className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium ${tab === t.key ? "border-brand-500" : "border-transparent text-slate-500"}`}>
                <span className={t.color}>{d.issues.filter((i) => i.severity === t.key).length}</span> {t.label}
              </button>
            ))}
          </div>
          {shown.length === 0 ? <p className="text-sm text-slate-400">Nothing to report here.</p> : (
            <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
              {shown.map((i) => (
                <li key={i.id} className="py-2"><span className="mr-2 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] dark:bg-slate-800">{CAT_LABEL[i.category]}</span>{i.message}
                  {i.page_url && <div className="break-all text-xs text-slate-400">{i.page_url}</div>}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {d.pages.length > 0 && (
        <div className="card">
          <h3 className="mb-1 font-medium">Crawled pages ({d.summary?.pages_crawled})</h3>
          <p className="mb-2 text-xs text-slate-500">{d.summary?.links_checked ?? 0} extra internal links verified{d.summary?.skipped_by_robots ? `; ${d.summary.skipped_by_robots} skipped because robots.txt disallows them` : ""}.</p>
          <div className="overflow-x-auto"><table className="w-full text-left text-sm">
            <thead className="text-xs uppercase text-slate-500"><tr><th className="pb-1">URL</th><th>Status</th><th>Title</th><th>H1</th><th>No alt</th><th>Int/Ext links</th></tr></thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {d.pages.map((p) => (
                <tr key={p.url}><td className="max-w-xs break-all py-1.5 pr-2">{p.url}</td><td>{p.status_code}</td><td className="max-w-xs truncate">{p.title ?? "-"}</td>
                  <td>{p.h1_count ?? "-"}</td><td>{p.images_missing_alt ?? "-"}</td><td>{p.internal_links ?? "-"} / {p.external_links ?? "-"}</td></tr>
              ))}</tbody></table></div>
        </div>
      )}
    </div>
  );
}
