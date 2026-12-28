import { FormEvent, useCallback, useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { ErrorBox, Spinner, StatCard } from "../components/ui";

type Person = { id: string; name: string; role: string };
type Meta = { types: string[]; priorities: string[]; statuses: string[]; transitions: Record<string, string[]>; assignees: Person[]; clients: { id: string; name: string }[]; can_assign_others: boolean; today: string };
type Task = {
  id: string; title: string; description: string | null; task_type: string; priority: string; status: string; is_overdue: boolean;
  days_late: number | null; days_left: number | null; deadline: string | null; client_id: string | null; client_name: string | null;
  assigned_to: string | null; assignee_name: string | null; creator_name: string | null; completed_at: string | null; is_demo: boolean;
};
type Ev = { id: string; event: string; by: string; detail: any; at: string };
type Detail = Task & { events: Ev[]; can_edit: boolean; can_change_status: boolean; can_reassign: boolean; can_delete: boolean };
type Counts = Record<string, number>;
type Stats = { open: number; in_progress: number; overdue: number; due_today: number; due_soon: number; completed: number; failed: number; on_time: number; late: number; on_time_pct: number | null };
type Work = { backlinks_submitted: number; backlinks_live: number; backlinks_lost: number; audits_run: number; rank_checks: number; tech_scans: number };
type Dash = { employee: Person; days: number; stats: Stats; work: Work; overdue: Task[]; upcoming: Task[]; no_deadline: number; recent_completed: Task[]; trend: { date: string; completed: number }[] };
type Member = { id: string; name: string } & Stats & Work;

const TABS = ["My dashboard", "Tasks", "Team"] as const;
const PRIORITY: Record<string, string> = { low: "bg-slate-100 text-slate-600", normal: "bg-slate-200 text-slate-700", high: "bg-amber-100 text-amber-800", urgent: "bg-rose-100 text-rose-800" };
const STATUS: Record<string, string> = { pending: "bg-slate-200 text-slate-700", in_progress: "bg-sky-100 text-sky-800", completed: "bg-emerald-100 text-emerald-800", failed: "bg-rose-100 text-rose-800" };
const label = (s: string) => s.replace(/_/g, " ");
const fmtDate = (d: string | null) => (d ? new Date(d + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "No deadline");
const fmtTime = (d: string) => new Date(d).toLocaleString();
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

function When({ t }: { t: Task }) {
  if (t.status === "completed") return <span className="text-slate-500">Done {t.completed_at ? new Date(t.completed_at).toLocaleDateString() : ""}</span>;
  if (t.status === "failed") return <span className="text-slate-500">Failed</span>;
  if (t.is_overdue) return <span className="font-medium text-rose-600">{plural(t.days_late ?? 0, "day")} late</span>;
  if (!t.deadline) return <span className="text-slate-400">No deadline</span>;
  if (t.days_left === 0) return <span className="font-medium text-amber-600">Due today</span>;
  return <span className={t.days_left !== null && t.days_left <= 2 ? "text-amber-600" : "text-slate-600"}>{t.days_left === 1 ? "Tomorrow" : `In ${t.days_left} days`}</span>;
}
const Pill = ({ cls, children }: { cls: string; children: string }) => <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${cls}`}>{children}</span>;

export default function Tasks() {
  const { user } = useAuth();
  const staff = user?.role === "admin" || user?.role === "manager";
  const [meta, setMeta] = useState<Meta | null>(null);
  const [tab, setTab] = useState<(typeof TABS)[number]>("My dashboard");
  const [openId, setOpenId] = useState<string | null>(null);
  const [viewEmployee, setViewEmployee] = useState("");
  const [error, setError] = useState("");

  useEffect(() => { api<Meta>("/tasks/meta").then(setMeta).catch((e) => setError(e.message)); }, []);
  const openTask = (id: string) => { setOpenId(id); setTab("Tasks"); };

  return (
    <div className="space-y-4">
      <div><h1 className="text-xl font-semibold">Task Management</h1>
        <p className="text-sm text-slate-500">Tasks, deadlines and workload. A task is overdue when it is still open after its deadline day; the people involved are alerted once.</p></div>
      {error && <ErrorBox>{error}</ErrorBox>}
      <div className="flex gap-1 border-b border-slate-200 dark:border-slate-800">
        {TABS.filter((t) => t !== "Team" || staff).map((t) => (
          <button key={t} onClick={() => setTab(t)} className={`px-3 py-2 text-sm ${tab === t ? "border-b-2 border-brand-500 font-medium" : "text-slate-500"}`}>{t}</button>))}
      </div>
      {!meta ? <Spinner /> : <>
        {tab === "My dashboard" && <Dashboard meta={meta} staff={staff} employeeId={viewEmployee} setEmployeeId={setViewEmployee} onOpen={openTask} />}
        {tab === "Tasks" && <TaskBoard meta={meta} staff={staff} openId={openId} setOpenId={setOpenId} />}
        {tab === "Team" && staff && <Team onPick={(id) => { setViewEmployee(id); setTab("My dashboard"); }} isAdmin={user?.role === "admin"} />}
      </>}
    </div>
  );
}

// ------------------------------------------------------------------ dashboard
function Dashboard({ meta, staff, employeeId, setEmployeeId, onOpen }: { meta: Meta; staff: boolean; employeeId: string; setEmployeeId: (s: string) => void; onOpen: (id: string) => void }) {
  const [d, setD] = useState<Dash | null>(null);
  const [days, setDays] = useState(30);
  const [error, setError] = useState("");
  useEffect(() => {
    setD(null); setError("");
    api<Dash>(`/tasks/dashboard?days=${days}${employeeId ? `&employee_id=${employeeId}` : ""}`).then(setD).catch((e) => setError(e.message));
  }, [employeeId, days]);
  const s = d?.stats, w = d?.work;
  const row = (t: Task) => (
    <button key={t.id} onClick={() => onOpen(t.id)} className="flex w-full items-center justify-between gap-3 border-t border-slate-100 p-2 text-left text-sm hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/50">
      <span className="min-w-0"><span className="block truncate font-medium">{t.title}</span><span className="text-xs text-slate-400">{t.client_name ?? "No client"} · {fmtDate(t.deadline)}</span></span>
      <When t={t} />
    </button>);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        {staff && <label>Employee <select className="input ml-1" value={employeeId} onChange={(e) => setEmployeeId(e.target.value)} aria-label="Employee">
          <option value="">Me</option>{meta.assignees.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>}
        <label>Period <select className="input ml-1" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Period">
          {[7, 30, 90].map((n) => <option key={n} value={n}>Last {n} days</option>)}</select></label>
        {d && <span className="text-slate-500">Showing <b>{d.employee.name}</b></span>}
      </div>
      {error && <ErrorBox>{error}</ErrorBox>}
      {!d || !s || !w ? !error && <Spinner /> : <>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <StatCard label="Open tasks" value={s.open} hint={`${s.in_progress} in progress`} />
          <StatCard label="Due today" value={s.due_today} tone={s.due_today ? "warn" : "default"} hint={`${s.due_soon} more in the next 3 days`} />
          <StatCard label="Overdue" value={s.overdue} tone={s.overdue ? "bad" : "good"} />
          <StatCard label={`Completed (${d.days}d)`} value={s.completed} tone="good" hint={s.failed ? `${s.failed} failed` : undefined} />
          <StatCard label="Finished on time" value={s.on_time_pct === null ? null : `${s.on_time_pct}%`} hint={s.on_time_pct === null ? "Needs finished tasks with a deadline" : `${s.on_time} of ${s.on_time + s.late}`} />
        </div>
        <div className="card">
          <div className="mb-2 text-sm font-medium">Work recorded in the other modules ({d.days} days unless noted)</div>
          <div className="grid grid-cols-2 gap-3 text-sm md:grid-cols-6">
            {([["Backlinks submitted", w.backlinks_submitted], ["Backlinks live (now)", w.backlinks_live], ["Backlinks lost (now)", w.backlinks_lost], ["Audits run", w.audits_run], ["Rank checks", w.rank_checks], ["Technical scans", w.tech_scans]] as [string, number][]).map(([k, v]) => (
              <div key={k}><div className="text-xl font-semibold">{v}</div><div className="text-xs text-slate-500">{k}</div></div>))}
          </div>
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="card p-0"><div className="p-3 text-sm font-medium text-rose-700">Overdue</div>
            {d.overdue.length === 0 ? <div className="p-3 pt-0 text-sm text-slate-500">Nothing overdue.</div> : d.overdue.map(row)}</div>
          <div className="card p-0"><div className="p-3 text-sm font-medium">Due in the next 7 days</div>
            {d.upcoming.length === 0 ? <div className="p-3 pt-0 text-sm text-slate-500">Nothing due this week.</div> : d.upcoming.map(row)}
            {d.no_deadline > 0 && <div className="border-t border-slate-100 p-2 text-xs text-slate-400 dark:border-slate-800">{plural(d.no_deadline, "open task")} without a deadline</div>}</div>
        </div>
        <div className="card"><div className="mb-2 text-sm font-medium">Tasks completed per day (last 14 days)</div>
          <div className="h-44"><ResponsiveContainer><BarChart data={d.trend.map((x) => ({ ...x, day: new Date(x.date + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" }) }))}>
            <CartesianGrid strokeDasharray="3 3" stroke="#cbd5e1" /><XAxis dataKey="day" fontSize={11} /><YAxis allowDecimals={false} fontSize={11} /><Tooltip /><Bar dataKey="completed" name="Completed" fill="#10b981" /></BarChart></ResponsiveContainer></div></div>
      </>}
    </div>
  );
}

// ------------------------------------------------------------------ task list and detail
const BLANK = { title: "", description: "", task_type: "general", priority: "normal", client_id: "", assigned_to: "me", deadline: "" };

function TaskBoard({ meta, staff, openId, setOpenId }: { meta: Meta; staff: boolean; openId: string | null; setOpenId: (s: string | null) => void }) {
  const { user } = useAuth();
  const [data, setData] = useState<{ counts: Counts; items: Task[] } | null>(null);
  const [f, setF] = useState({ status: "open", client_id: "", assignee: "", task_type: "", q: "" });
  const [form, setForm] = useState<typeof BLANK | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    const p = new URLSearchParams();
    const { status, ...rest } = f;
    if (status === "due_today") p.set("due", "today"); else if (status !== "all") p.set("status", status);
    Object.entries(rest).forEach(([k, v]) => v && p.set(k, v));
    return api<{ counts: Counts; items: Task[] }>(`/tasks?${p}`).then(setData).catch((e) => setError(e.message));
  }, [f]);
  useEffect(() => { load(); }, [load]);

  async function create(e: FormEvent) {
    e.preventDefault(); if (!form) return;
    setBusy(true); setError("");
    try {
      const body: any = { title: form.title, description: form.description || null, task_type: form.task_type, priority: form.priority, client_id: form.client_id || null, deadline: form.deadline || null };
      if (form.assigned_to !== "me") body.assigned_to = form.assigned_to === "none" ? null : form.assigned_to;
      const t = await api<Detail>("/tasks", { method: "POST", body: JSON.stringify(body) });
      setForm(null); setF({ ...f, status: "open" }); await load(); setOpenId(t.id);
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  const chips: [string, string][] = [["open", "Open"], ["overdue", "Overdue"], ["due_today", "Due today"], ["in_progress", "In progress"], ["pending", "Pending"], ["completed", "Completed"], ["failed", "Failed"], ["all", "All"]];
  const c = data?.counts;
  return (
    <div className="space-y-3">
      {error && <ErrorBox>{error}</ErrorBox>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1" role="tablist" aria-label="Status filter">
          {chips.map(([k, l]) => (
            <button key={k} role="tab" aria-selected={f.status === k} onClick={() => setF({ ...f, status: k })}
              className={`rounded-full border px-3 py-1 text-xs ${f.status === k ? "border-brand-500 bg-brand-50 font-medium text-brand-700" : "border-slate-300"} ${k === "overdue" && c?.overdue ? "text-rose-700" : ""}`}>
              {l}{c ? ` ${k === "open" ? c.open : k === "all" ? c.all : c[k] ?? 0}` : ""}</button>))}
        </div>
        <button className="btn-primary" onClick={() => setForm(form ? null : { ...BLANK })}>{form ? "Cancel" : "New task"}</button>
      </div>
      {form && (
        <form className="card space-y-3" onSubmit={create} aria-label="New task">
          <input className="input w-full" placeholder="What needs to be done?" aria-label="Title" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required minLength={3} maxLength={300} />
          <textarea className="input h-20 w-full" placeholder="Details (optional)" aria-label="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <div className="grid gap-3 md:grid-cols-5 text-sm">
            <label>Type<select className="input mt-1 w-full" value={form.task_type} onChange={(e) => setForm({ ...form, task_type: e.target.value })}>{meta.types.map((t) => <option key={t}>{t}</option>)}</select></label>
            <label>Priority<select className="input mt-1 w-full" value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>{meta.priorities.map((t) => <option key={t}>{t}</option>)}</select></label>
            <label>Client<select className="input mt-1 w-full" value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })}><option value="">None</option>{meta.clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
            <label>Assign to<select className="input mt-1 w-full" value={form.assigned_to} onChange={(e) => setForm({ ...form, assigned_to: e.target.value })} disabled={!meta.can_assign_others}>
              <option value="me">Me</option>{meta.can_assign_others && <option value="none">Unassigned</option>}{meta.assignees.filter((p) => p.id !== user?.id).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
            <label>Deadline<input className="input mt-1 w-full" type="date" min={meta.today} value={form.deadline} onChange={(e) => setForm({ ...form, deadline: e.target.value })} /></label>
          </div>
          <button className="btn-primary" disabled={busy || form.title.trim().length < 3}>Create task</button>
        </form>)}
      <div className="flex flex-wrap gap-2 text-sm">
        <input className="input" placeholder="Search title…" aria-label="Search" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        <select className="input" aria-label="Client filter" value={f.client_id} onChange={(e) => setF({ ...f, client_id: e.target.value })}><option value="">All clients</option>{meta.clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
        {staff && <select className="input" aria-label="Assignee filter" value={f.assignee} onChange={(e) => setF({ ...f, assignee: e.target.value })}><option value="">Everyone</option>{meta.assignees.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>}
        <select className="input" aria-label="Type filter" value={f.task_type} onChange={(e) => setF({ ...f, task_type: e.target.value })}><option value="">All types</option>{meta.types.map((t) => <option key={t}>{t}</option>)}</select>
      </div>
      <div className="grid gap-4 lg:grid-cols-5">
        <div className={openId ? "lg:col-span-3" : "lg:col-span-5"}>
          {data === null ? <Spinner /> : data.items.length === 0 ? <div className="card text-sm text-slate-500">No tasks match. {f.status !== "all" && "Try the “All” filter."}</div> : (
            <div className="card overflow-x-auto p-0">
              <table className="w-full text-left text-sm" data-testid="task-table">
                <thead className="text-xs uppercase text-slate-500"><tr><th className="p-2">Task</th><th className="p-2">Assignee</th><th className="p-2">Priority</th><th className="p-2">Deadline</th><th className="p-2">Status</th></tr></thead>
                <tbody>{data.items.map((t) => (
                  <tr key={t.id} onClick={() => setOpenId(t.id)} className={`cursor-pointer border-t border-slate-100 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/50 ${openId === t.id ? "bg-brand-50 dark:bg-slate-800" : ""}`}>
                    <td className="p-2"><div className="font-medium">{t.title}{t.is_demo && <span className="ml-2 text-xs text-amber-700">DEMO</span>}</div><div className="text-xs text-slate-400">{t.client_name ?? "No client"} · {t.task_type}</div></td>
                    <td className="p-2 text-xs">{t.assignee_name ?? <span className="text-slate-400">Unassigned</span>}</td>
                    <td className="p-2"><Pill cls={PRIORITY[t.priority]}>{t.priority}</Pill></td>
                    <td className="p-2 text-xs"><div>{fmtDate(t.deadline)}</div><When t={t} /></td>
                    <td className="p-2"><Pill cls={STATUS[t.status]}>{label(t.status)}</Pill></td>
                  </tr>))}</tbody>
              </table>
            </div>)}
        </div>
        {openId && <div className="lg:col-span-2"><TaskDetail key={openId} id={openId} meta={meta} onClose={() => setOpenId(null)} onChanged={load} /></div>}
      </div>
    </div>
  );
}

function TaskDetail({ id, meta, onClose, onChanged }: { id: string; meta: Meta; onClose: () => void; onChanged: () => void }) {
  const [t, setT] = useState<Detail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [failNote, setFailNote] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const [edit, setEdit] = useState<null | { title: string; description: string; priority: string; deadline: string; assigned_to: string }>(null);

  useEffect(() => { api<Detail>(`/tasks/${id}`).then(setT).catch((e) => setError(e.message)); }, [id]);
  async function run(fn: () => Promise<Detail | void>) {
    setBusy(true); setError("");
    try { const r = await fn(); if (r) setT(r as Detail); onChanged(); return true; } catch (e: any) { setError(e.message); return false; } finally { setBusy(false); }
  }
  const setStatus = (status: string, note?: string) => run(() => api<Detail>(`/tasks/${id}/status`, { method: "POST", body: JSON.stringify({ status, note }) }));
  if (!t) return <div className="card">{error ? <ErrorBox>{error}</ErrorBox> : <Spinner />}</div>;
  const next = meta.transitions[t.status] ?? [];
  const ACTION: Record<string, string> = { in_progress: t.status === "pending" ? "Start" : "Reopen", completed: "Mark complete", failed: "Mark failed", pending: "Back to pending" };

  async function saveEdit(e: FormEvent) {
    e.preventDefault(); if (!edit || !t) return;
    const body: any = { title: edit.title, description: edit.description, priority: edit.priority, deadline: edit.deadline || null };
    if (t.can_reassign) body.assigned_to = edit.assigned_to || null;
    if (await run(() => api<Detail>(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) }))) setEdit(null);
  }
  async function remove() {
    if (!window.confirm("Delete this task and its history?")) return;
    if (await run(() => api(`/tasks/${id}`, { method: "DELETE" }))) onClose();
  }
  const describe = (e: Ev) => {
    const d = e.detail || {};
    switch (e.event) {
      case "created": return `created the task${d.assigned_to ? ` for ${d.assigned_to}` : ""}`;
      case "assigned": return `reassigned it from ${d.from ?? "nobody"} to ${d.to ?? "nobody"}`;
      case "status": return `changed the status from ${label(d.from)} to ${label(d.to)}${d.to === "completed" ? (d.on_time ? " (on time)" : " (after the deadline)") : ""}${d.note ? `: “${d.note}”` : ""}`;
      case "deadline": return `moved the deadline from ${fmtDate(d.from)} to ${fmtDate(d.to)}`;
      case "edited": return `edited ${(d.fields || []).map((x: string) => label(x)).join(", ")}`;
      case "comment": return `commented: ${d.text}`;
      case "overdue": return `alert sent: ${plural(d.days_late, "day")} past the deadline of ${fmtDate(d.deadline)}`;
      default: return e.event;
    }
  };
  return (
    <div className="card space-y-3" role="region" aria-label="Task details">
      <div className="flex items-start justify-between gap-2">
        <h2 className="text-base font-semibold">{t.title}</h2>
        <button className="text-sm text-slate-500" onClick={onClose}>Close</button>
      </div>
      {error && <ErrorBox>{error}</ErrorBox>}
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Pill cls={STATUS[t.status]}>{label(t.status)}</Pill><Pill cls={PRIORITY[t.priority]}>{t.priority}</Pill>
        {t.is_overdue && <Pill cls="bg-rose-600 text-white">overdue</Pill>}<span className="text-slate-500">{t.task_type}</span>
      </div>
      {t.description && <p className="whitespace-pre-wrap text-sm text-slate-700 dark:text-slate-300">{t.description}</p>}
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-sm">
        <dt className="text-slate-500">Client</dt><dd>{t.client_name ?? "—"}</dd>
        <dt className="text-slate-500">Assigned to</dt><dd>{t.assignee_name ?? "Unassigned"}</dd>
        <dt className="text-slate-500">Created by</dt><dd>{t.creator_name ?? "—"}</dd>
        <dt className="text-slate-500">Deadline</dt><dd>{fmtDate(t.deadline)} · <When t={t} /></dd>
      </dl>
      {t.can_change_status && !edit && (
        <div className="flex flex-wrap gap-2">
          {next.map((s) => s === "failed"
            ? <button key={s} className="btn-ghost" disabled={busy} onClick={() => setFailNote(failNote === null ? "" : null)}>{ACTION[s]}</button>
            : <button key={s} className={s === "completed" ? "btn-primary" : "btn-ghost"} disabled={busy} onClick={() => setStatus(s)}>{ACTION[s]}</button>)}
        </div>)}
      {failNote !== null && (
        <div className="space-y-2"><textarea className="input w-full" aria-label="Why did it fail?" placeholder="Why did it fail? (required)" value={failNote} onChange={(e) => setFailNote(e.target.value)} />
          <button className="btn-primary" disabled={busy || failNote.trim().length < 5} onClick={async () => { if (await setStatus("failed", failNote)) setFailNote(null); }}>Confirm failed</button></div>)}
      {(t.can_edit || t.can_delete) && !edit && (
        <div className="flex gap-3 text-xs">
          {t.can_edit && <button className="text-brand-600 hover:underline" onClick={() => setEdit({ title: t.title, description: t.description ?? "", priority: t.priority, deadline: t.deadline ?? "", assigned_to: t.assigned_to ?? "" })}>Edit</button>}
          {t.can_delete && <button className="text-rose-600 hover:underline" onClick={remove}>Delete</button>}
        </div>)}
      {edit && (
        <form className="space-y-2 text-sm" onSubmit={saveEdit} aria-label="Edit task">
          <input className="input w-full" aria-label="Edit title" value={edit.title} onChange={(e) => setEdit({ ...edit, title: e.target.value })} required />
          <textarea className="input h-20 w-full" aria-label="Edit description" value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} />
          <div className="grid grid-cols-2 gap-2">
            <select className="input" aria-label="Edit priority" value={edit.priority} onChange={(e) => setEdit({ ...edit, priority: e.target.value })}>{meta.priorities.map((p) => <option key={p}>{p}</option>)}</select>
            <input className="input" type="date" aria-label="Edit deadline" value={edit.deadline} onChange={(e) => setEdit({ ...edit, deadline: e.target.value })} />
            {t.can_reassign && <select className="input col-span-2" aria-label="Edit assignee" value={edit.assigned_to} onChange={(e) => setEdit({ ...edit, assigned_to: e.target.value })}><option value="">Unassigned</option>{meta.assignees.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>}
          </div>
          <div className="flex gap-2"><button className="btn-primary" disabled={busy}>Save</button><button type="button" className="btn-ghost" onClick={() => setEdit(null)}>Cancel</button></div>
        </form>)}
      <div>
        <div className="mb-1 text-sm font-medium">Activity</div>
        <ul className="max-h-64 space-y-2 overflow-auto text-sm" data-testid="timeline">
          {t.events.map((e) => (
            <li key={e.id} className="border-l-2 border-slate-200 pl-2 dark:border-slate-700"><span className="font-medium">{e.by}</span> {describe(e)}<div className="text-xs text-slate-400">{fmtTime(e.at)}</div></li>))}
        </ul>
        <form className="mt-2 flex gap-2" onSubmit={async (e) => { e.preventDefault(); if (comment.trim() && await run(() => api<Detail>(`/tasks/${id}/comments`, { method: "POST", body: JSON.stringify({ text: comment }) }))) setComment(""); }}>
          <input className="input flex-1 text-sm" placeholder="Add a comment…" aria-label="Comment" value={comment} onChange={(e) => setComment(e.target.value)} maxLength={2000} />
          <button className="btn-ghost" disabled={busy || !comment.trim()}>Post</button>
        </form>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ team
function Team({ onPick, isAdmin }: { onPick: (id: string) => void; isAdmin: boolean }) {
  const [d, setD] = useState<{ days: number; unassigned_open: number; members: Member[] } | null>(null);
  const [days, setDays] = useState(30);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => { setD(null); api<typeof d>(`/tasks/team?days=${days}`).then(setD).catch((e) => setError(e.message)); }, [days]);
  async function check() {
    setError(""); setNotice("");
    try { const r = await api<{ overdue: number; due_soon: number }>("/tasks/check-overdue", { method: "POST" }); setNotice(`Deadline check done: ${r.overdue} overdue alert(s) and ${r.due_soon} reminder(s) sent.`); }
    catch (e: any) { setError(e.message); }
  }
  return (
    <div className="space-y-3">
      {error && <ErrorBox>{error}</ErrorBox>}{notice && <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800">{notice}</div>}
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <label>Period <select className="input ml-1" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Team period">{[7, 30, 90].map((n) => <option key={n} value={n}>Last {n} days</option>)}</select></label>
        {isAdmin && <button className="btn-ghost" onClick={check}>Run deadline check now</button>}
        {d && d.unassigned_open > 0 && <span className="text-amber-700">{plural(d.unassigned_open, "open task")} not assigned to anyone</span>}
      </div>
      {!d ? !error && <Spinner /> : d.members.length === 0 ? <div className="card text-sm text-slate-500">No active employees yet.</div> : (
        <div className="card overflow-x-auto p-0">
          <table className="w-full text-left text-sm" data-testid="team-table">
            <thead className="text-xs uppercase text-slate-500"><tr>
              <th className="p-2">Employee</th><th className="p-2">Open</th><th className="p-2">Overdue</th><th className="p-2">Due today / soon</th><th className="p-2">Completed</th><th className="p-2">On time</th><th className="p-2">Failed</th>
              <th className="p-2">Backlinks sub. / live / lost</th><th className="p-2">Audits</th><th className="p-2">Rank checks</th></tr></thead>
            <tbody>{d.members.map((m) => (
              <tr key={m.id} className="border-t border-slate-100 dark:border-slate-800">
                <td className="p-2"><button className="font-medium text-brand-600 hover:underline" onClick={() => onPick(m.id)}>{m.name}</button></td>
                <td className="p-2">{m.open}</td><td className={`p-2 ${m.overdue ? "font-semibold text-rose-600" : ""}`}>{m.overdue}</td>
                <td className="p-2">{m.due_today} / {m.due_soon}</td><td className="p-2">{m.completed}</td>
                <td className="p-2">{m.on_time_pct === null ? <span className="text-slate-400">—</span> : `${m.on_time_pct}%`}</td><td className="p-2">{m.failed}</td>
                <td className="p-2">{m.backlinks_submitted} / {m.backlinks_live} / {m.backlinks_lost}</td><td className="p-2">{m.audits_run}</td><td className="p-2">{m.rank_checks}</td>
              </tr>))}</tbody>
          </table>
        </div>)}
      <p className="text-xs text-slate-400">“On time” counts finished tasks that had a deadline; “—” means there is nothing to judge yet. Backlinks submitted covers the chosen period; live and lost are their current totals.</p>
    </div>
  );
}
