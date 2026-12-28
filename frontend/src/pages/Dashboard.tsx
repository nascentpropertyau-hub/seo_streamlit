import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis, Legend } from "recharts";
import { api } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { DemoTag, ErrorBox, Spinner, StatCard, StatusBadge } from "../components/ui";

type Summary = {
  totals: Record<string, number>;
  avg_keyword_ranking: number | null; websites_with_errors: number | null;
  backlink_status: { status: string; count: number }[];
  backlinks_by_month: { month: string; count: number }[];
  task_status: Record<string, number>;
  upcoming_tasks: { id: string; title: string; client: string | null; deadline: string; status: string; demo: boolean }[];
  recent_activities: { type: string; text: string; at: string; demo: boolean }[];
  demo: { exists: boolean; included: boolean };
};
type Option = { id: string; name: string };

const STATUS_COLORS: Record<string, string> = {
  pending: "#94a3b8", in_progress: "#38bdf8", submitted: "#64748b", live: "#10b981",
  failed: "#f43f5e", rejected: "#fb923c", lost: "#be123c",
};

const greeting = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; };

export default function Dashboard() {
  const { user } = useAuth();
  const [clients, setClients] = useState<Option[]>([]);
  const [employees, setEmployees] = useState<Option[]>([]);
  const [f, setF] = useState({ client_id: "", employee_id: "", date_from: "", date_to: "", include_demo: false });
  const [data, setData] = useState<Summary | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api<Option[]>("/clients").then(setClients).catch(() => {});
    if (user?.role !== "employee") api<Option[]>("/users").then(setEmployees).catch(() => {});
  }, [user]);

  useEffect(() => {
    const q = new URLSearchParams();
    Object.entries(f).forEach(([k, v]) => { if (v !== "" && v !== false) q.set(k, String(v)); });
    setLoading(true); setError("");
    api<Summary>(`/dashboard/summary?${q}`).then(setData).catch((e) => setError(e.message)).finally(() => setLoading(false));
  }, [f]);

  const t = data?.totals;
  const taskPie = data ? Object.entries(data.task_status).map(([name, value]) => ({ name, value })).filter((x) => x.value > 0) : [];
  const empty = data && t && Object.values(t).every((v) => v === 0);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-3xl font-normal tracking-tight">{greeting()}, {user?.name.split(" ")[0]}</h1>
          <p className="mt-1 text-sm text-slate-500">Stay on top of your clients, monitor progress, and track status.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <select className="input" value={f.client_id} onChange={(e) => setF({ ...f, client_id: e.target.value })} aria-label="Client">
            <option value="">All clients</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          {user?.role !== "employee" && (
            <select className="input" value={f.employee_id} onChange={(e) => setF({ ...f, employee_id: e.target.value })} aria-label="Employee">
              <option value="">All employees</option>{employees.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          )}
          <input className="input" type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} aria-label="From date" />
          <input className="input" type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} aria-label="To date" />
          {data?.demo.exists && (
            <label className="flex items-center gap-1"><input type="checkbox" checked={f.include_demo} onChange={(e) => setF({ ...f, include_demo: e.target.checked })} /> Show demo data</label>
          )}
        </div>
      </div>

      {f.include_demo && <div className="rounded-2xl bg-amber-50 p-3 text-sm text-amber-900 ring-1 ring-amber-200">Demo data is included in these numbers. Switch it off to see live data only.</div>}
      {error && <ErrorBox>{error}</ErrorBox>}
      {loading && !data && <Spinner />}

      {data && t && (
        <>
          {empty && <div className="card text-sm text-slate-500">No live data yet. Add clients and websites, or load the demo data (see the setup guide) to preview the dashboard.</div>}
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4">
            <StatCard label="Websites managed" value={t.websites} />
            <StatCard label="Backlinks submitted" value={t.backlinks_submitted} hint="Submitted + live + lost" />
            <StatCard label="Live backlinks" value={t.backlinks_live} accent />
            <StatCard label="Lost backlinks" value={t.backlinks_lost} tone="bad" />
            <StatCard label="Failed submissions" value={t.failed_submissions} tone="bad" hint="Failed + rejected" />
            <StatCard label="Pending tasks" value={t.tasks_pending} />
            <StatCard label="Completed tasks" value={t.tasks_completed} tone="good" />
            <StatCard label="Overdue tasks" value={t.tasks_overdue} tone="warn" />
            <StatCard label="Average keyword ranking" value={data.avg_keyword_ranking} hint="Available after Phase 5" />
            <StatCard label="Websites with SEO errors" value={data.websites_with_errors} hint="Needs a completed audit of a saved website" />
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <div className="card lg:col-span-2">
              <h2 className="mb-2 font-medium">Backlinks by status</h2>
              <div className="h-64"><ResponsiveContainer>
                <BarChart data={data.backlink_status}><CartesianGrid strokeDasharray="3 3" opacity={0.3} />
                  <XAxis dataKey="status" tickFormatter={(s) => s.replace("_", " ")} fontSize={12} /><YAxis allowDecimals={false} fontSize={12} /><Tooltip />
                  <Bar dataKey="count" radius={[4, 4, 0, 0]}>{data.backlink_status.map((s) => <Cell key={s.status} fill={STATUS_COLORS[s.status]} />)}</Bar>
                </BarChart></ResponsiveContainer></div>
            </div>
            <div className="card">
              <h2 className="mb-2 font-medium">Tasks</h2>
              {taskPie.length === 0 ? <p className="text-sm text-slate-400">No tasks.</p> : (
                <div className="h-64"><ResponsiveContainer><PieChart>
                  <Pie data={taskPie} dataKey="value" nameKey="name" innerRadius={50} outerRadius={85}>
                    {taskPie.map((s) => <Cell key={s.name} fill={{ pending: "#94a3b8", completed: "#10b981", failed: "#f43f5e", overdue: "#f59e0b" }[s.name]} />)}
                  </Pie><Tooltip /><Legend /></PieChart></ResponsiveContainer></div>
              )}
            </div>
          </div>

          <div className="card">
            <h2 className="mb-2 font-medium">Backlinks created per month</h2>
            {data.backlinks_by_month.length === 0 ? <p className="text-sm text-slate-400">No backlink records in this range.</p> : (
              <div className="h-56"><ResponsiveContainer>
                <LineChart data={data.backlinks_by_month}><CartesianGrid strokeDasharray="3 3" opacity={0.3} /><XAxis dataKey="month" fontSize={12} /><YAxis allowDecimals={false} fontSize={12} /><Tooltip />
                  <Line type="monotone" dataKey="count" stroke="#f4622b" strokeWidth={2} dot /></LineChart></ResponsiveContainer></div>
            )}
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <div className="card">
              <h2 className="mb-2 font-medium">Recent activities</h2>
              {data.recent_activities.length === 0 ? <p className="text-sm text-slate-400">Nothing yet.</p> : (
                <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
                  {data.recent_activities.map((a, i) => (
                    <li key={i} className="flex justify-between gap-3 py-2"><span>{a.text}{a.demo && <DemoTag />}</span>
                      <span className="shrink-0 text-xs text-slate-400">{new Date(a.at).toLocaleDateString()}</span></li>
                  ))}
                </ul>
              )}
            </div>
            <div className="card">
              <h2 className="mb-2 font-medium">Upcoming tasks</h2>
              {data.upcoming_tasks.length === 0 ? <p className="text-sm text-slate-400">No upcoming tasks.</p> : (
                <table className="w-full text-left text-sm"><thead className="text-xs uppercase text-slate-500"><tr><th className="pb-1">Task</th><th>Client</th><th>Due</th><th>Status</th></tr></thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {data.upcoming_tasks.map((x) => (
                      <tr key={x.id}><td className="py-2">{x.title}{x.demo && <DemoTag />}</td><td>{x.client ?? "-"}</td><td className="whitespace-nowrap pr-2">{x.deadline}</td><td className="whitespace-nowrap"><StatusBadge status={x.status} /></td></tr>
                    ))}
                  </tbody></table>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
