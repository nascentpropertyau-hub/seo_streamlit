import { useCallback, useEffect, useRef, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import { ErrorBox, Spinner, StatCard } from "../components/ui";

type Option = { id: string; name: string };
type Areas = Record<string, string>;
type Overview = { website_id: string; client_id: string; domain: string; url: string; is_demo: boolean; scanning: boolean; last_scan_at: string | null; errors: number | null; warnings: number | null; recommendations: number | null; new_errors: number | null; areas: Areas | null };
type Finding = { id: string; area: string; severity: string; code: string; message: string; url: string | null; detail: any; is_new: boolean };
type Scan = { id: string; status: string; created_at: string; finished_at: string | null; error: string | null; summary: null | { errors: number; warnings: number; recommendations: number; new: number; new_errors: number; fixed: number; not_rechecked?: number; first_scan: boolean; areas: Areas; facts: Record<string, number> } };
type View = { website: { id: string; url: string; domain: string }; active_scan: Scan | null; latest: Scan | null; last_failed: Scan | null; findings: Finding[]; resolved: Finding[]; history: { id: string; at: string; errors: number; warnings: number; recommendations: number }[] };

const AREA_LABEL: Record<string, string> = { site: "Website reachable", robots: "robots.txt", sitemap: "Sitemap", redirects: "Redirects", canonical: "Canonical & indexing" };
const AREA_ORDER = ["site", "robots", "sitemap", "redirects", "canonical"];
const SEV: Record<string, { label: string; cls: string }> = {
  error: { label: "Error", cls: "bg-rose-100 text-rose-800" },
  warning: { label: "Warning", cls: "bg-amber-100 text-amber-800" },
  recommendation: { label: "Recommendation", cls: "bg-sky-100 text-sky-800" },
};
const AREA_STYLE: Record<string, string> = {
  ok: "border-emerald-300 bg-emerald-50 text-emerald-800", notice: "border-sky-300 bg-sky-50 text-sky-800",
  warning: "border-amber-300 bg-amber-50 text-amber-800", error: "border-rose-300 bg-rose-50 text-rose-800", skipped: "border-slate-200 bg-slate-50 text-slate-500",
};
const AREA_TEXT: Record<string, string> = { ok: "No issues", notice: "Recommendations", warning: "Warnings", error: "Errors", skipped: "Not checked" };
const fmt = (d: string | null) => (d ? new Date(d).toLocaleString() : "—");

function Badge({ sev }: { sev: string }) {
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${SEV[sev]?.cls}`}>{SEV[sev]?.label ?? sev}</span>;
}

export default function Technical() {
  const [clients, setClients] = useState<Option[]>([]);
  const [overview, setOverview] = useState<Overview[] | null>(null);
  const [siteId, setSiteId] = useState("");
  const [view, setView] = useState<View | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [sevFilter, setSevFilter] = useState("all");
  const [areaFilter, setAreaFilter] = useState("all");
  const [showFixed, setShowFixed] = useState(false);
  const timer = useRef<number | undefined>(undefined);

  const loadOverview = useCallback(() => api<Overview[]>("/technical/overview").then(setOverview).catch((e) => setError(e.message)), []);
  const loadView = useCallback((id: string) => api<View>(`/websites/${id}/technical`).then((v) => { setView(v); return v; }), []);

  useEffect(() => { api<Option[]>("/clients").then(setClients); loadOverview(); }, [loadOverview]);

  const stopPolling = () => window.clearInterval(timer.current);
  const poll = useCallback((id: string) => {
    stopPolling();
    timer.current = window.setInterval(async () => {
      try {
        const v = await loadView(id);
        if (!v.active_scan) { stopPolling(); loadOverview(); }
      } catch (e: any) { stopPolling(); setError(e.message); }
    }, 2000);
  }, [loadView, loadOverview]);

  useEffect(() => {
    stopPolling(); setView(null); setError(""); setSevFilter("all"); setAreaFilter("all"); setShowFixed(false);
    if (!siteId) return;
    loadView(siteId).then((v) => { if (v.active_scan) poll(siteId); }).catch((e) => setError(e.message));
    return stopPolling;
  }, [siteId, loadView, poll]);

  async function scan() {
    setBusy(true); setError("");
    try { await api(`/websites/${siteId}/technical/scans`, { method: "POST" }); await loadView(siteId); poll(siteId); } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }

  const clientName = (id: string) => clients.find((c) => c.id === id)?.name ?? "";
  const scanning = !!view?.active_scan;
  const sm = view?.latest?.summary;
  const shown = (view?.findings ?? []).filter((f) => (sevFilter === "all" || f.severity === sevFilter) && (areaFilter === "all" || f.area === areaFilter));

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Technical SEO</h1>
        <p className="text-sm text-slate-500">Checks robots.txt, the sitemap, redirects and canonical tags on each client website. Nothing is changed on the site; scans only read public pages, politely and a few dozen requests at a time.</p>
      </div>
      {error && <ErrorBox>{error}</ErrorBox>}

      {!siteId && (overview === null ? <Spinner /> : overview.length === 0 ? (
        <div className="card text-sm text-slate-500">No websites yet. Add a client website on the Website Audit page first.</div>
      ) : (
        <div className="card overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="text-xs uppercase text-slate-500"><tr><th className="p-2">Website</th><th className="p-2">Client</th><th className="p-2">Errors</th><th className="p-2">Warnings</th><th className="p-2">Tips</th><th className="p-2">New errors</th><th className="p-2">Last scan</th></tr></thead>
            <tbody>{overview.map((o) => (
              <tr key={o.website_id} className="cursor-pointer border-t border-slate-100 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/50" onClick={() => setSiteId(o.website_id)}>
                <td className="p-2"><button className="font-medium text-brand-600 hover:underline">{o.domain}</button>{o.is_demo && <span className="ml-2 text-xs text-amber-700">DEMO</span>}</td>
                <td className="p-2">{clientName(o.client_id)}</td>
                {o.last_scan_at === null ? <td className="p-2 text-slate-400" colSpan={4}>{o.scanning ? "Scanning…" : "Never scanned"}</td> : <>
                  <td className="p-2 font-medium text-rose-600">{o.errors}</td><td className="p-2 text-amber-600">{o.warnings}</td><td className="p-2 text-sky-600">{o.recommendations}</td>
                  <td className="p-2">{o.new_errors ? <b className="text-rose-600">{o.new_errors}</b> : "—"}</td></>}
                <td className="p-2 text-xs text-slate-500">{fmt(o.last_scan_at)}</td>
              </tr>))}</tbody>
          </table>
        </div>
      ))}

      {siteId && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-3">
              <button className="text-sm text-slate-500 hover:underline" onClick={() => { setSiteId(""); loadOverview(); }}>← All websites</button>
              <div><div className="font-medium">{view?.website.domain ?? ""}</div><div className="text-xs text-slate-400">{view?.website.url}</div></div>
            </div>
            <button className="btn-primary" disabled={busy || scanning || !view} onClick={scan}>{scanning ? "Scanning…" : "Scan now"}</button>
          </div>
          {!view ? <Spinner /> : (
            <>
              {scanning && <div className="card text-sm" data-testid="scan-box">Scan in progress. This usually takes under a minute; the page updates by itself.</div>}
              {view.last_failed && !scanning && <ErrorBox>The last scan failed: {view.last_failed.error}</ErrorBox>}
              {!view.latest ? (
                !scanning && <div className="card text-sm text-slate-500">This website has not been scanned yet. Press “Scan now”.</div>
              ) : sm && (
                <>
                  <div className="text-xs text-slate-500">Last scan {fmt(view.latest.finished_at)} · {sm.facts.requests} requests{sm.facts.sitemap_urls !== undefined ? ` · ${sm.facts.sitemap_urls.toLocaleString()} sitemap URLs (${sm.facts.sitemap_urls_checked ?? 0} status-checked, ${sm.facts.pages_inspected ?? 0} pages read)` : ""}</div>
                  <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
                    {AREA_ORDER.filter((a) => a !== "site" || sm.areas.site !== "skipped").map((a) => (
                      <button key={a} onClick={() => setAreaFilter(areaFilter === a ? "all" : a)} aria-label={`Filter ${AREA_LABEL[a]}`}
                        className={`rounded-lg border p-3 text-left ${AREA_STYLE[sm.areas[a]]} ${areaFilter === a ? "ring-2 ring-brand-500" : ""}`}>
                        <div className="text-xs font-medium uppercase tracking-wide">{AREA_LABEL[a]}</div>
                        <div className="mt-1 text-sm font-semibold">{AREA_TEXT[sm.areas[a]]}</div>
                      </button>))}
                  </div>
                  <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
                    <StatCard label="Errors" value={sm.errors} tone={sm.errors ? "bad" : "good"} />
                    <StatCard label="Warnings" value={sm.warnings} tone={sm.warnings ? "warn" : "good"} />
                    <StatCard label="Recommendations" value={sm.recommendations} />
                    <StatCard label="New since last scan" value={sm.first_scan ? null : sm.new} hint={sm.first_scan ? "First scan: nothing to compare" : `${sm.new_errors} of them errors`} tone={sm.new_errors ? "bad" : "default"} />
                    <StatCard label="Fixed since last scan" value={sm.first_scan ? null : sm.fixed} tone={sm.fixed ? "good" : "default"} />
                  </div>
                  {!!sm.not_rechecked && (
                    <div role="note" className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
                      {sm.not_rechecked} problem(s) from the previous scan could not be checked again this time (for example because the sitemap could not be read, so those pages were not tested). They are not counted as fixed.
                    </div>)}
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <span className="text-slate-500">Show:</span>
                    {["all", "error", "warning", "recommendation"].map((s) => (
                      <button key={s} onClick={() => setSevFilter(s)} className={`rounded-full border px-3 py-1 text-xs ${sevFilter === s ? "border-brand-500 bg-brand-50 font-medium" : "border-slate-300"}`}>{s === "all" ? "All" : SEV[s].label + "s"}</button>))}
                    {areaFilter !== "all" && <button className="text-xs text-slate-500 underline" onClick={() => setAreaFilter("all")}>Clear area filter ({AREA_LABEL[areaFilter]})</button>}
                  </div>
                  {shown.length === 0 ? (
                    <div className="card text-sm text-emerald-700">{view.findings.length === 0 ? "No problems found." : "No findings match this filter."}</div>
                  ) : (
                    <div className="card divide-y divide-slate-100 p-0 dark:divide-slate-800" data-testid="findings">
                      {shown.map((f) => (
                        <div key={f.id} className="flex flex-wrap items-start gap-3 p-3">
                          <Badge sev={f.severity} />
                          <div className="min-w-0 flex-1">
                            <div className="text-sm">{f.message}{f.is_new && <span className="ml-2 rounded bg-rose-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">NEW</span>}</div>
                            <div className="mt-0.5 break-all text-xs text-slate-400">{AREA_LABEL[f.area]}{f.url ? <> · {f.url}</> : null}</div>
                            {f.detail?.examples && <div className="mt-0.5 break-all text-xs text-slate-400">e.g. {f.detail.examples.join(", ")}</div>}
                            {f.detail?.finals && <div className="mt-0.5 break-all text-xs text-slate-400">{Object.entries<string>(f.detail.finals).map(([a, b]) => `${a} → ${b}`).join("  ·  ")}</div>}
                          </div>
                        </div>))}
                    </div>
                  )}
                  {view.resolved.length > 0 && (
                    <div>
                      <button className="text-sm text-emerald-700 underline" onClick={() => setShowFixed(!showFixed)}>{showFixed ? "Hide" : "Show"} {view.resolved.length} problem(s) fixed since the previous scan</button>
                      {showFixed && <ul className="card mt-2 space-y-1 text-sm text-slate-600">{view.resolved.map((f) => <li key={f.id}>✓ {f.message}{f.url ? <span className="text-xs text-slate-400"> · {f.url}</span> : null}</li>)}</ul>}
                    </div>
                  )}
                  {view.history.length > 1 && (
                    <div className="card">
                      <div className="mb-2 text-sm font-medium">History</div>
                      <div className="h-48"><ResponsiveContainer><LineChart data={view.history.map((h) => ({ ...h, date: new Date(h.at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) }))}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#cbd5e1" /><XAxis dataKey="date" fontSize={11} /><YAxis allowDecimals={false} fontSize={11} /><Tooltip /><Legend />
                        <Line type="monotone" dataKey="errors" stroke="#e11d48" strokeWidth={2} /><Line type="monotone" dataKey="warnings" stroke="#d97706" strokeWidth={2} />
                      </LineChart></ResponsiveContainer></div>
                    </div>
                  )}
                </>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
