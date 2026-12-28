import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, download } from "../api/client";
import { ErrorBox, Spinner } from "../components/ui";

type Option = { id: string; name: string };
type Item = { id: string; client_id: string; client_name: string; title: string; period_start: string; period_end: string; sections: string[]; created_at: string; created_by_name: string | null };
type Section = { title: string; note: string | null; metrics: [string, number | string | null][]; table: { columns: string[]; rows: (string | number | null)[][]; total: number } };
type Full = Item & { data: { websites: string[]; generated_at: string; sections: Record<string, Section> } };

const iso = (d: Date) => d.toISOString().slice(0, 10);
const daysAgo = (n: number) => { const d = new Date(); d.setDate(d.getDate() - n); return iso(d); };
const cell = (v: string | number | null) => (v === null || v === "" ? "—" : String(v));

export default function Reports() {
  const [clients, setClients] = useState<Option[]>([]);
  const [sections, setSections] = useState<{ key: string; title: string }[]>([]);
  const [items, setItems] = useState<Item[] | null>(null);
  const [open, setOpen] = useState<Full | null>(null);
  const [clientId, setClientId] = useState("");
  const [start, setStart] = useState(daysAgo(30));
  const [end, setEnd] = useState(iso(new Date()));
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => api<Item[]>("/reports").then(setItems).catch((e) => setError(e.message)), []);
  useEffect(() => {
    api<Option[]>("/clients").then((c) => { setClients(c); if (c.length) setClientId(c[0].id); }).catch((e) => setError(e.message));
    api<{ sections: { key: string; title: string }[] }>("/reports/meta").then((m) => { setSections(m.sections); setPicked(new Set(m.sections.map((s) => s.key))); });
    load();
  }, [load]);

  async function create(e: FormEvent) {
    e.preventDefault(); setError(""); setBusy(true);
    try {
      const r = await api<Full>("/reports", { method: "POST", body: JSON.stringify({ client_id: clientId, period_start: start, period_end: end, sections: [...picked], title: title || null }) });
      setOpen(r); setTitle(""); load();
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }
  async function view(id: string) { setError(""); try { setOpen(await api<Full>(`/reports/${id}`)); } catch (e: any) { setError(e.message); } }
  async function get(path: string, name: string) { setError(""); try { await download(path, name); } catch (e: any) { setError(e.message); } }
  async function remove(id: string) {
    if (!confirm("Delete this report? The exported files you already downloaded are not affected.")) return;
    try { await api(`/reports/${id}`, { method: "DELETE" }); if (open?.id === id) setOpen(null); load(); } catch (e: any) { setError(e.message); }
  }
  const toggle = (k: string) => setPicked((p) => { const n = new Set(p); n.has(k) ? n.delete(k) : n.add(k); return n; });

  return (
    <div className="space-y-4">
      <div><h1 className="text-xl font-semibold">Reports</h1>
        <p className="text-sm text-slate-500">Client reports built only from recorded data. Each report is a saved snapshot, so the PDF, Excel and CSV files always match what you see here. Sections with no data say so instead of showing zeros.</p></div>
      {error && <ErrorBox>{error}</ErrorBox>}

      <form onSubmit={create} className="card space-y-3">
        <div className="grid gap-3 md:grid-cols-4">
          <label className="text-sm">Client
            <select className="input mt-1 w-full" value={clientId} onChange={(e) => setClientId(e.target.value)} required>
              {clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
          <label className="text-sm">From<input className="input mt-1 w-full" type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} required /></label>
          <label className="text-sm">To<input className="input mt-1 w-full" type="date" value={end} min={start} max={iso(new Date())} onChange={(e) => setEnd(e.target.value)} required /></label>
          <label className="text-sm">Title (optional)<input className="input mt-1 w-full" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Auto-generated" /></label>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <span className="text-slate-500">Include:</span>
          {sections.map((s) => <label key={s.key} className="flex items-center gap-1"><input type="checkbox" checked={picked.has(s.key)} onChange={() => toggle(s.key)} />{s.title}</label>)}
          <button className="btn-primary ml-auto" disabled={busy || !clientId || picked.size === 0}>{busy ? "Building…" : "Generate report"}</button>
        </div>
        {clients.length === 0 && <p className="text-sm text-slate-500">You are not assigned to any client yet.</p>}
      </form>

      {open && (
        <div className="card space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div><h2 className="text-lg font-semibold">{open.title}</h2>
              <p className="text-xs text-slate-500">{open.period_start} to {open.period_end} · {open.data.websites.join(", ") || "no websites"} · generated {open.data.generated_at}</p></div>
            <div className="flex flex-wrap gap-2">
              <button className="btn-primary" onClick={() => get(`/reports/${open.id}/export?format=pdf`, "report.pdf")}>PDF</button>
              <button className="btn-ghost" onClick={() => get(`/reports/${open.id}/export?format=xlsx`, "report.xlsx")}>Excel</button>
              <button className="btn-ghost" onClick={() => get(`/reports/${open.id}/export?format=csv`, "report_csv.zip")}>CSV (all, zip)</button>
              <button className="btn-ghost" onClick={() => setOpen(null)}>Close</button>
            </div>
          </div>
          {Object.entries(open.data.sections).map(([key, s]) => (
            <section key={key} className="space-y-2 border-t border-slate-200 pt-3 dark:border-slate-800">
              <div className="flex items-center justify-between"><h3 className="font-semibold">{s.title}</h3>
                {s.table.rows.length > 0 && <button className="text-xs text-brand-600" onClick={() => get(`/reports/${open.id}/export?format=csv&section=${key}`, `${key}.csv`)}>Download CSV</button>}</div>
              {s.note && <p className="text-xs text-slate-500">{s.note}</p>}
              {s.metrics.length > 0 && <div className="grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
                {s.metrics.map(([l, v]) => <div key={l} className="rounded-lg bg-slate-50 p-2 dark:bg-slate-800"><div className="text-lg font-semibold">{v === null ? "n/a" : v}</div><div className="text-[11px] text-slate-500">{l}</div></div>)}</div>}
              {s.table.rows.length > 0 && (
                <div className="max-h-80 overflow-auto rounded-lg border border-slate-200 dark:border-slate-800">
                  <table className="w-full text-left text-xs"><thead className="sticky top-0 bg-slate-100 dark:bg-slate-800"><tr>{s.table.columns.map((c) => <th key={c} className="px-2 py-1.5 font-medium">{c}</th>)}</tr></thead>
                    <tbody>{s.table.rows.map((r, i) => <tr key={i} className="border-t border-slate-100 dark:border-slate-800">{r.map((v, j) => <td key={j} className="max-w-xs truncate px-2 py-1" title={cell(v)}>{cell(v)}</td>)}</tr>)}</tbody></table>
                </div>)}
            </section>))}
        </div>
      )}

      <div className="card">
        <h2 className="mb-2 font-semibold">Saved reports</h2>
        {items === null ? <Spinner /> : items.length === 0 ? <p className="text-sm text-slate-500">No reports yet. Generate the first one above.</p> : (
          <table className="w-full text-left text-sm"><thead className="text-xs uppercase text-slate-500"><tr><th className="py-1">Report</th><th>Period</th><th>Created</th><th></th></tr></thead>
            <tbody>{items.map((r) => (
              <tr key={r.id} className="border-t border-slate-100 dark:border-slate-800">
                <td className="py-2"><button className="text-left font-medium text-brand-600" onClick={() => view(r.id)}>{r.title}</button><div className="text-xs text-slate-500">{r.client_name}</div></td>
                <td>{r.period_start} → {r.period_end}</td>
                <td className="text-xs text-slate-500">{new Date(r.created_at).toLocaleString()}<br />{r.created_by_name}</td>
                <td className="space-x-2 text-right text-xs">
                  <button className="text-brand-600" onClick={() => get(`/reports/${r.id}/export?format=pdf`, "report.pdf")}>PDF</button>
                  <button className="text-brand-600" onClick={() => get(`/reports/${r.id}/export?format=xlsx`, "report.xlsx")}>Excel</button>
                  <button className="text-rose-600" onClick={() => remove(r.id)}>Delete</button>
                </td></tr>))}</tbody></table>)}
      </div>
    </div>
  );
}
