import { ReactNode } from "react";

export function StatCard({ label, value, hint, tone = "default", accent = false }: {
  label: string; value: number | string | null | undefined; hint?: string;
  tone?: "default" | "good" | "bad" | "warn"; accent?: boolean;
}) {
  const color = { default: "", good: "text-emerald-600 dark:text-emerald-400", bad: "text-rose-600 dark:text-rose-400", warn: "text-amber-600 dark:text-amber-400" }[tone];
  const dot = { default: "bg-slate-300", good: "bg-emerald-500", bad: "bg-rose-500", warn: "bg-amber-500" }[tone];
  return (
    <div className={`rounded-3xl p-5 shadow-soft ${accent ? "bg-gradient-to-br from-brand-500 to-orange-400 text-white" : "bg-white dark:bg-slate-900"}`}>
      <div className={`flex items-center gap-2 text-sm ${accent ? "text-white/90" : "text-slate-500"}`}>
        {!accent && <span className={`h-2 w-2 rounded-full ${dot}`} />}{label}
      </div>
      {value === null || value === undefined
        ? <div className={`mt-3 text-sm ${accent ? "text-white/80" : "text-slate-400"}`}>No data yet</div>
        : <div className={`mt-3 font-display text-3xl tracking-tight ${accent ? "" : color}`}>{value}</div>}
      {hint && <div className={`mt-1 text-xs ${accent ? "text-white/80" : "text-slate-400"}`}>{hint}</div>}
    </div>
  );
}

const BADGES: Record<string, string> = {
  live: "bg-emerald-100 text-emerald-800", completed: "bg-emerald-100 text-emerald-800",
  submitted: "bg-sky-100 text-sky-800", in_progress: "bg-sky-100 text-sky-800",
  pending: "bg-slate-200 text-slate-700", lost: "bg-rose-100 text-rose-800",
  failed: "bg-rose-100 text-rose-800", rejected: "bg-rose-100 text-rose-800", overdue: "bg-amber-100 text-amber-800",
};
export function StatusBadge({ status }: { status: string }) {
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${BADGES[status] || "bg-slate-200 text-slate-700"}`}>{status.replace("_", " ")}</span>;
}

export const DemoTag = () => <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">DEMO</span>;

export function Spinner() {
  return <div className="flex justify-center p-10"><div className="h-8 w-8 animate-spin rounded-full border-4 border-slate-300 border-t-brand-500" /></div>;
}

export function ErrorBox({ children }: { children: ReactNode }) {
  return <div role="alert" className="rounded-2xl bg-rose-50 p-3 text-sm text-rose-800 ring-1 ring-rose-200">{children}</div>;
}

const RATING: Record<string, string> = {
  good: "bg-emerald-100 text-emerald-800", needs_improvement: "bg-amber-100 text-amber-800", poor: "bg-rose-100 text-rose-800",
};
export const RATING_LABEL: Record<string, string> = { good: "Good", needs_improvement: "Needs improvement", poor: "Poor" };
export function RatingBadge({ rating }: { rating: string | null | undefined }) {
  if (!rating) return null;
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${RATING[rating]}`}>{RATING_LABEL[rating]}</span>;
}
