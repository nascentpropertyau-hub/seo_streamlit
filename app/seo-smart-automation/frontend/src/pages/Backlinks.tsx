import { FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { DemoTag, ErrorBox, Spinner, StatCard, StatusBadge } from "../components/ui";

type Option = { id: string; name: string };
type Row = {
  id: string; client_id: string; client_name: string; site_domain: string | null; target_url: string | null;
  referring_url: string | null; anchor_text: string | null; backlink_type: string | null; status: string;
  assigned_name: string | null; notes: string | null; submitted_at: string | null; verified_at: string | null;
  is_dofollow: boolean | null; found_anchor: string | null; last_http_status: number | null;
  target_http_status: number | null; last_checked_at: string | null; last_outcome: string | null;
  failed_checks: number; is_demo: boolean;
};
type Check = { id: string; checked_at: string; outcome: string; http_status: number | null; target_http_status: number | null; link_found: boolean; is_dofollow: boolean | null; anchor_found: string | null; status_before: string; status_after: string; detail: any };
type Detail = Row & { checks: Check[] };
type Meta = { statuses: string[]; types: string[]; manual_transitions: Record<string, string[]> };
type Dup = { kind: string; message: string; can_override: boolean; domain: string; history: { event: string; at: string; by?: string; client?: string | null; status?: string; kind?: string; via_override?: boolean }[] };

const OUTCOME: Record<string, string> = {
  ok: "Link found", link_removed: "Page loads, link is gone", page_gone: "Page deleted (404/410)", server_error: "Server error",
  inaccessible: "Page unreachable or blocking checks", inconclusive: "Inconclusive (page too large)", no_referring_url: "No page URL to check",
};
const fmt = (d: string | null) => (d ? new Date(d).toLocaleString() : "—");
const label = (s: string) => s.replace(/_/g, " ");
const EMPTY = { client_id: "", site_url: "", target_url: "", submission_url: "", anchor_text: "", backlink_type: "", notes: "", override_reason: "" };

export default function Backlinks() {
  const { user } = useAuth();
  const [meta, setMeta] = useState<Meta | null>(null);
  const [clients, setClients] = useState<Option[]>([]);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [filter, setFilter] = useState({ client_id: "", status: "", q: "" });
  const [form, setForm] = useState(EMPTY);
  const [showForm, setShowForm] = useState(false);
  const [dup, setDup] = useState<Dup | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [refUrl, setRefUrl] = useState("");

  const load = useCallback(() => {
    const p = new URLSearchParams();
    Object.entries(filter).forEach(([k, v]) => v && p.set(k, v));
    return api<{ counts: Record<string, number>; items: Row[] }>(`/backlinks?${p}`)
      .then((r) => { setRows(r.items); setCounts(r.counts); }).catch((e) => setError(e.message));
  }, [filter]);

  useEffect(() => { api<Meta>("/backlinks/meta").then(setMeta); api<Option[]>("/clients").then(setClients); }, []);
  useEffect(() => { load(); }, [load]);

  async function open(id: string) {
    setError("");
    try { const d = await api<Detail>(`/backlinks/${id}`); setDetail(d); setRefUrl(d.referring_url || ""); } catch (e: any) { setError(e.message); }
  }
  async function act(fn: () => Promise<any>, reopen?: string) {
    setBusy(true); setError("");
    try { await fn(); await load(); if (reopen) await open(reopen); } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }

  async function create(e: FormEvent) {
    e.preventDefault(); setBusy(true); setError(""); setDup(null);
    const body: any = { ...form };
    Object.keys(body).forEach((k) => body[k] === "" && delete body[k]);
    try {
      await api("/backlinks", { method: "POST", body: JSON.stringify(body) });
      setForm({ ...EMPTY, client_id: form.client_id }); setShowForm(false); await load();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) setDup(err.detail as Dup);
      else setError((err as Error).message);
    } finally { setBusy(false); }
  }

  const next = detail && meta ? meta.manual_transitions[detail.status] || [] : [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">Backlink Management</h1>
        <div className="flex gap-2">
          {(user?.role === "admin" || user?.role === "manager") && (
            <button className="btn-ghost" disabled={busy} onClick={() => act(async () => {
              const r = await api<any>("/backlinks/verify-due", { method: "POST" });
              setError(""); alert(`Checked ${r.checked}: ${r.became_live} became live, ${r.became_lost} lost, ${r.errors} errors.`);
            })}>Verify all now</button>
          )}
          <button className="btn-primary" onClick={() => { setShowForm(!showForm); setDup(null); }}>{showForm ? "Close" : "+ Log a backlink"}</button>
        </div>
      </div>

      {error && <ErrorBox>{error}</ErrorBox>}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
        {(meta?.statuses || []).map((s) => (
          <button key={s} className="text-left" onClick={() => setFilter({ ...filter, status: filter.status === s ? "" : s })}>
            <StatCard label={label(s)} value={counts[s] ?? 0} tone={s === "live" ? "good" : s === "lost" || s === "failed" ? "bad" : "default"} hint={filter.status === s ? "filtered" : undefined} />
          </button>
        ))}
      </div>

      {showForm && (
        <form onSubmit={create} className="card grid gap-3 sm:grid-cols-2">
          <label className="text-sm">Client
            <select className="input mt-1 w-full" required value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })}>
              <option value="">Select…</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
          <label className="text-sm">Backlink type
            <select className="input mt-1 w-full" value={form.backlink_type} onChange={(e) => setForm({ ...form, backlink_type: e.target.value })}>
              <option value="">—</option>{meta?.types.map((t) => <option key={t} value={t}>{label(t)}</option>)}
            </select>
          </label>
          <label className="text-sm">Directory / site where it is placed
            <input className="input mt-1 w-full" required placeholder="https://example-directory.com" value={form.site_url} onChange={(e) => setForm({ ...form, site_url: e.target.value })} />
          </label>
          <label className="text-sm">Submission page (optional)
            <input className="input mt-1 w-full" placeholder="https://example-directory.com/add-listing" value={form.submission_url} onChange={(e) => setForm({ ...form, submission_url: e.target.value })} />
          </label>
          <label className="text-sm">Client page being linked to
            <input className="input mt-1 w-full" required placeholder="https://client.com/services" value={form.target_url} onChange={(e) => setForm({ ...form, target_url: e.target.value })} />
          </label>
          <label className="text-sm">Anchor text
            <input className="input mt-1 w-full" value={form.anchor_text} onChange={(e) => setForm({ ...form, anchor_text: e.target.value })} />
          </label>
          <label className="text-sm sm:col-span-2">Notes
            <input className="input mt-1 w-full" value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
          </label>

          {dup && (
            <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 sm:col-span-2" role="alert">
              <b>Duplicate blocked:</b> {dup.message} <span className="text-xs">({dup.domain})</span>
              <ul className="mt-2 list-disc pl-5 text-xs">
                {dup.history.map((h, i) => (
                  <li key={i}>{fmt(h.at)} — {h.event}{h.kind ? ` (${label(h.kind)})` : ""}{h.status ? `, ${label(h.status)}` : ""}{h.client ? ` for ${h.client}` : ""}{h.by ? ` by ${h.by}` : ""}{h.via_override ? " [admin override]" : ""}</li>
                ))}
              </ul>
              {dup.can_override ? (
                <div className="mt-3">
                  <label className="text-xs font-semibold">OVERRIDE DUPLICATE RESTRICTION — reason (min. 15 characters, saved with your name and date)
                    <input className="input mt-1 w-full" value={form.override_reason} onChange={(e) => setForm({ ...form, override_reason: e.target.value })} />
                  </label>
                  <p className="mt-1 text-xs">Submit again to apply the override. It is single-use and cannot be edited later.</p>
                </div>
              ) : <p className="mt-2 text-xs">Only an administrator can override this restriction. Ask one, giving the reason.</p>}
            </div>
          )}
          <div className="sm:col-span-2"><button className="btn-primary" disabled={busy}>{busy ? "Saving…" : dup?.can_override && form.override_reason ? "Save with override" : "Save"}</button></div>
        </form>
      )}

      <div className="card flex flex-wrap gap-3">
        <select className="input" value={filter.client_id} onChange={(e) => setFilter({ ...filter, client_id: e.target.value })}>
          <option value="">All clients</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <select className="input" value={filter.status} onChange={(e) => setFilter({ ...filter, status: e.target.value })}>
          <option value="">All statuses</option>{meta?.statuses.map((s) => <option key={s} value={s}>{label(s)}</option>)}
        </select>
        <input className="input min-w-[12rem] flex-1" placeholder="Search domain or URL" value={filter.q} onChange={(e) => setFilter({ ...filter, q: e.target.value })} />
      </div>

      {rows === null ? <Spinner /> : rows.length === 0 ? (
        <div className="card text-sm text-slate-500">No backlinks yet. Use “+ Log a backlink” after you submit one. It is only shown as <b>live</b> once the system has found the link on the page.</div>
      ) : (
        <div className="card overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase text-slate-500 dark:border-slate-800">
              <tr><th className="p-3">Site</th><th>Client</th><th>Target</th><th>Status</th><th>Link</th><th>Last check</th><th>Owner</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="cursor-pointer border-b border-slate-100 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/50" onClick={() => open(r.id)}>
                  <td className="p-3 font-medium">{r.site_domain}{r.is_demo && <DemoTag />}</td>
                  <td>{r.client_name}</td>
                  <td className="max-w-[16rem] truncate" title={r.target_url || ""}>{r.target_url}</td>
                  <td><StatusBadge status={r.status} />{r.failed_checks > 0 && r.status === "live" && <span className="ml-1 text-xs text-amber-600" title="Failed checks in a row">⚠ {r.failed_checks}</span>}</td>
                  <td className="text-xs">{r.is_dofollow === null ? "—" : r.is_dofollow ? "dofollow" : "nofollow"}</td>
                  <td className="text-xs text-slate-500">{r.last_checked_at ? `${fmt(r.last_checked_at)} · ${OUTCOME[r.last_outcome || ""] || r.last_outcome}` : "not checked"}</td>
                  <td className="text-xs">{r.assigned_name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {detail && (
        <div className="fixed inset-0 z-40 flex justify-end bg-black/40" onClick={() => setDetail(null)}>
          <aside className="h-full w-full max-w-xl space-y-4 overflow-auto bg-white p-5 dark:bg-slate-900" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-start justify-between">
              <div><h2 className="text-lg font-semibold">{detail.site_domain}</h2><div className="text-xs text-slate-500">{detail.client_name}</div></div>
              <div className="flex items-center gap-2"><StatusBadge status={detail.status} /><button className="btn-ghost" onClick={() => setDetail(null)}>✕</button></div>
            </div>
            <dl className="grid grid-cols-2 gap-2 text-sm">
              <dt className="text-slate-500">Target page</dt><dd className="break-all">{detail.target_url}</dd>
              <dt className="text-slate-500">Expected anchor</dt><dd>{detail.anchor_text || "—"}</dd>
              <dt className="text-slate-500">Anchor found</dt><dd>{detail.found_anchor || "—"}</dd>
              <dt className="text-slate-500">Link type</dt><dd>{detail.is_dofollow === null ? "not verified" : detail.is_dofollow ? "dofollow" : "nofollow / ugc / sponsored"}</dd>
              <dt className="text-slate-500">Referring page status</dt><dd>{detail.last_http_status ?? "—"}</dd>
              <dt className="text-slate-500">Target page status</dt><dd>{detail.target_http_status ?? "—"}</dd>
              <dt className="text-slate-500">Last verified live</dt><dd>{fmt(detail.verified_at)}</dd>
              <dt className="text-slate-500">Last checked</dt><dd>{fmt(detail.last_checked_at)}</dd>
            </dl>

            <div>
              <label className="text-sm font-medium">Page where the backlink appears (the system checks this page)</label>
              <div className="mt-1 flex gap-2">
                <input className="input flex-1" placeholder="https://directory.com/listing/your-client" value={refUrl} onChange={(e) => setRefUrl(e.target.value)} />
                <button className="btn-ghost" disabled={busy} onClick={() => act(() => api(`/backlinks/${detail.id}`, { method: "PATCH", body: JSON.stringify({ referring_url: refUrl }) }), detail.id)}>Save</button>
              </div>
            </div>

            <div className="flex flex-wrap gap-2">
              {next.map((s) => (
                <button key={s} className="btn-ghost" disabled={busy} onClick={() => act(() => api(`/backlinks/${detail.id}/status`, { method: "POST", body: JSON.stringify({ status: s, referring_url: refUrl || undefined }) }), detail.id)}>
                  Mark {label(s)}
                </button>
              ))}
              {["submitted", "live", "lost"].includes(detail.status) && (
                <button className="btn-primary" disabled={busy || !detail.referring_url} title={detail.referring_url ? "" : "Save the page URL first"}
                  onClick={() => act(() => api(`/backlinks/${detail.id}/verify`, { method: "POST" }), detail.id)}>Verify now</button>
              )}
            </div>
            {detail.status === "submitted" && <p className="text-xs text-slate-500">Submitted is not live. This becomes <b>live</b> only when a check finds the link on the page.</p>}

            <div>
              <h3 className="mb-2 text-sm font-semibold">Verification history</h3>
              {detail.checks.length === 0 ? <p className="text-sm text-slate-500">Not verified yet.</p> : (
                <ul className="space-y-2 text-sm">
                  {detail.checks.map((c) => (
                    <li key={c.id} className="rounded-lg border border-slate-200 p-2 dark:border-slate-700">
                      <div className="flex justify-between"><b>{OUTCOME[c.outcome] || c.outcome}</b><span className="text-xs text-slate-500">{fmt(c.checked_at)}</span></div>
                      <div className="text-xs text-slate-500">
                        HTTP {c.http_status ?? "—"} · target {c.target_http_status ?? "—"} · {c.status_before === c.status_after ? c.status_after : `${c.status_before} → ${c.status_after}`}
                        {c.link_found && ` · ${c.is_dofollow ? "dofollow" : "nofollow"} · “${c.anchor_found}”`}
                      </div>
                      {c.detail?.error && <div className="text-xs text-rose-600">{c.detail.error}</div>}
                      {c.detail?.events?.length > 0 && <div className="text-xs text-amber-700">{c.detail.events.map(label).join(", ")}</div>}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
