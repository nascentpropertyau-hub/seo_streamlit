"""Builds a report snapshot for one client and period.

Rules: only real records (demo data is never included); nothing is estimated; when a module has no data the
section says so plainly instead of showing zeros that look like results. Every section has the same shape:
    {"title", "note", "metrics": [[label, value], ...], "table": {"columns": [...], "rows": [[...], ...]}}
Values are plain strings, numbers or None, so the snapshot is stored as JSON and exports never touch the live database.
"""

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    REPORT_SECTIONS, Audit, BacklinkSite, BacklinkSubmission, Client, Report, Task, TaskEvent, TechFinding, TechScan, User,
    Website,
)
from app.services import tasks as task_service
from app.services.dedup_service import accessible_client_ids
from app.services.keywords.tracker import keyword_table

MAX_DAYS = 366
MAX_ROWS = {"backlinks": 2000, "keywords": 1000, "technical": 500, "audit": 200, "tasks": 1000}

SECTION_TITLES = {"backlinks": "Backlinks", "keywords": "Keyword rankings", "technical": "Technical SEO",
                  "audit": "Website audit", "tasks": "Tasks"}


# --------------------------------------------------------------------------- access
def _staff(user: User) -> bool:
    return user.role in ("admin", "manager")


def check_client(db: Session, user: User, client_id) -> Client:
    client = db.get(Client, client_id)
    visible = accessible_client_ids(db, user)
    if client is None or (visible is not None and client_id not in visible):
        # same message for "missing" and "not yours": employees cannot probe for client ids
        raise PermissionError("You are not assigned to this client")
    return client


def load_report(db: Session, user: User, report_id) -> Report:
    r = db.get(Report, report_id)
    if r is None:
        raise LookupError("Report not found")
    visible = accessible_client_ids(db, user)
    if visible is not None and r.client_id not in visible:
        raise LookupError("Report not found")
    return r


# --------------------------------------------------------------------------- helpers
def _iso(d) -> str | None:
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if d.tzinfo else d.strftime("%Y-%m-%d %H:%M")
    return d.isoformat()


def _day(d: date, end: bool = False) -> datetime:
    return datetime.combine(d + timedelta(days=1) if end else d, time.min, tzinfo=timezone.utc)


def _section(key: str, note: str | None, metrics: list, columns: list, rows: list, total_rows: int | None = None) -> dict:
    cap = MAX_ROWS[key]
    total = len(rows) if total_rows is None else total_rows
    if len(rows) > cap:
        note = (note + " " if note else "") + f"Showing the first {cap} of {total} rows."
        rows = rows[:cap]
    return {"title": SECTION_TITLES[key], "note": note, "metrics": metrics,
            "table": {"columns": columns, "rows": rows, "total": total}}


# --------------------------------------------------------------------------- sections
def _backlinks(db: Session, client: Client, start: date, end: date) -> dict:
    cols = ["Referring site", "Type", "Status", "Submitted", "Last checked", "Dofollow", "Target URL", "Backlink page"]
    base = select(BacklinkSubmission).where(BacklinkSubmission.client_id == client.id, BacklinkSubmission.is_demo.is_(False))
    all_rows = list(db.scalars(base))
    if not all_rows:
        return _section("backlinks", "No backlinks have been recorded for this client yet.", [], cols, [])
    by_status: dict[str, int] = {}
    for s in all_rows:
        by_status[s.status] = by_status.get(s.status, 0) + 1
    lo, hi = _day(start), _day(end, end=True)
    period = [s for s in all_rows if s.submitted_at is not None and lo <= s.submitted_at < hi]
    period.sort(key=lambda s: s.submitted_at)
    site_names = {sid: dom for sid, dom in db.execute(select(BacklinkSite.id, BacklinkSite.normalized_domain))} if period else {}
    rows = [[site_names.get(s.site_id) or None, s.backlink_type, s.status, _iso(s.submitted_at), _iso(s.last_checked_at),
             None if s.is_dofollow is None else ("yes" if s.is_dofollow else "no"), s.target_url, s.referring_url] for s in period]
    metrics = [["Submitted in this period", len(period)],
               ["Live now (all time)", by_status.get("live", 0)], ["Lost now (all time)", by_status.get("lost", 0)],
               ["Failed or rejected (all time)", by_status.get("failed", 0) + by_status.get("rejected", 0)],
               ["Waiting or in progress (all time)", by_status.get("pending", 0) + by_status.get("in_progress", 0) + by_status.get("submitted", 0)],
               ["Total recorded (all time)", len(all_rows)]]
    unverified = sum(1 for s in all_rows if s.status == "submitted")
    note = "Status columns describe today; only the 'Submitted' rows below fall inside the report period."
    if unverified:
        note += f" {unverified} submitted backlink(s) have not been verified yet, so they are not counted as live."
    return _section("backlinks", note, metrics, cols, rows)


def _keywords(db: Session, client: Client) -> dict:
    cols = ["Keyword", "Location", "Device", "Position", "Previous", "Change", "Best", "Search volume", "Ranking URL", "Last checked"]
    t = keyword_table(db, client.id, include_demo=False)
    items = [i for i in t["items"] if i["is_active"]]
    if not items:
        return _section("keywords", "No keywords are being tracked for this client.", [], cols, [])
    sm = t["summary"]
    if sm["checked"] == 0:
        note = "Keywords are tracked but no ranking check has run yet, so there are no positions to report."
    else:
        note = "Position shows where the client's domain was found in the checked depth; blank means not found (never a guess)."
    metrics = [["Keywords tracked", sm["tracked"]], ["Checked at least once", sm["checked"]], ["Found in results", sm["found"]],
               ["Not found", sm["not_found"]], ["In top 3", sm["top3"]], ["In top 10", sm["top10"]],
               ["Average position (found only)", sm["avg_position"]], ["Improved since previous check", sm["improved"]],
               ["Declined since previous check", sm["declined"]]]
    items.sort(key=lambda i: (i["position"] is None, i["position"] or 0, i["keyword"]))
    rows = [[i["keyword"], i["location"], i["device"], i["position"], i["previous_position"], i["change"], i["best_position"],
             i["search_volume"], i["ranking_url"], _iso(i["last_checked_at"])] for i in items]
    return _section("keywords", note, metrics, cols, rows)


def _websites(db: Session, client: Client) -> list[Website]:
    return list(db.scalars(select(Website).where(Website.client_id == client.id, Website.is_demo.is_(False)).order_by(Website.normalized_domain)))


def _technical(db: Session, client: Client, sites: list[Website]) -> dict:
    cols = ["Website", "Severity", "Area", "Problem", "Page", "New in last scan"]
    if not sites:
        return _section("technical", "This client has no websites yet.", [], cols, [])
    rows, scanned, errs, warns, recs, never = [], 0, 0, 0, 0, []
    order = {"error": 0, "warning": 1, "recommendation": 2}
    for w in sites:
        scan = db.scalar(select(TechScan).where(TechScan.website_id == w.id, TechScan.status == "completed")
                         .order_by(TechScan.created_at.desc()).limit(1))
        if scan is None:
            never.append(w.normalized_domain)
            continue
        scanned += 1
        sm = scan.summary or {}
        errs, warns, recs = errs + sm.get("errors", 0), warns + sm.get("warnings", 0), recs + sm.get("recommendations", 0)
        for f in sorted(db.scalars(select(TechFinding).where(TechFinding.scan_id == scan.id)),
                        key=lambda f: (order.get(f.severity, 9), f.area, f.code, f.url or "")):
            rows.append([w.normalized_domain, f.severity, f.area, f.message, f.url, "yes" if f.is_new else "no"])
    if scanned == 0:
        return _section("technical", "No technical scan has completed yet for this client's websites.", [], cols, [])
    note = f"Findings come from the latest completed scan of each website ({scanned} of {len(sites)} scanned)."
    if never:
        note += " Not scanned yet: " + ", ".join(never) + "."
    return _section("technical", note, [["Errors", errs], ["Warnings", warns], ["Recommendations", recs],
                                         ["Websites scanned", scanned]], cols, rows)


def _audit(db: Session, client: Client, sites: list[Website]) -> dict:
    cols = ["Website", "Audited on", "Errors", "Warnings", "Recommendations", "Pages crawled", "Mobile speed score", "Desktop speed score"]
    rows, missing = [], []
    for w in sites:
        a = db.scalar(select(Audit).where(Audit.website_id == w.id, Audit.status == "completed").order_by(Audit.created_at.desc()).limit(1))
        if a is None:
            missing.append(w.normalized_domain)
            continue
        sm = a.summary or {}
        perf = sm.get("performance") or {}
        rows.append([w.normalized_domain, _iso(a.finished_at or a.created_at), sm.get("errors"), sm.get("warnings"),
                     sm.get("recommendations"), sm.get("pages_crawled"),
                     (perf.get("mobile") or {}).get("score"), (perf.get("desktop") or {}).get("score")])
    if not rows:
        return _section("audit", "No website audit has completed yet for this client." if sites else "This client has no websites yet.", [], cols, [])
    note = "Latest completed audit of each website. A blank speed score means PageSpeed was not run or not available."
    if missing:
        note += " Not audited yet: " + ", ".join(missing) + "."
    return _section("audit", note, [["Websites audited", len(rows)], ["Audit errors", sum(r[2] or 0 for r in rows)],
                                     ["Audit warnings", sum(r[3] or 0 for r in rows)]], cols, rows)


def _tasks(db: Session, client: Client, start: date, end: date) -> dict:
    cols = ["Task", "Type", "Priority", "Status", "Assigned to", "Deadline", "Completed"]
    tasks = list(db.scalars(select(Task).where(Task.client_id == client.id, Task.is_demo.is_(False))))
    if not tasks:
        return _section("tasks", "No tasks have been recorded for this client.", [], cols, [])
    lo, hi = _day(start), _day(end, end=True)
    now = task_service.today()
    done = [t for t in tasks if t.status == "completed" and t.completed_at is not None and lo <= t.completed_at < hi]
    failed_ids = {e.task_id for e in db.scalars(select(TaskEvent).where(TaskEvent.created_at >= lo, TaskEvent.created_at < hi,
                                                                       TaskEvent.event == "status",
                                                                       TaskEvent.task_id.in_([t.id for t in tasks])))
                  if (e.detail or {}).get("to") == "failed"}
    failed = [t for t in tasks if t.id in failed_ids and t.status == "failed"]
    open_ = [t for t in tasks if t.status in task_service.OPEN]
    late = [t for t in open_ if task_service.is_overdue(t, now)]
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_({t.assigned_to for t in tasks if t.assigned_to})))}
    shown = {t.id: t for t in done + failed + open_}
    rows = [[t.title, t.task_type, t.priority, "overdue" if t in late else t.status, names.get(t.assigned_to),
             _iso(t.deadline), _iso(t.completed_at)] for t in sorted(shown.values(), key=lambda t: (t.status, t.deadline or date.max))]
    metrics = [["Completed in this period", len(done)], ["Failed in this period", len(failed)],
               ["Open now", len(open_)], ["Overdue now", len(late)]]
    return _section("tasks", "Listed: tasks completed or failed in the period, plus everything still open today.", metrics, cols, rows)


# --------------------------------------------------------------------------- public API
def build_data(db: Session, user: User, client: Client, start: date, end: date, sections: list[str]) -> dict:
    sites = _websites(db, client)
    out = {}
    for key in REPORT_SECTIONS:
        if key not in sections:
            continue
        out[key] = {"backlinks": lambda: _backlinks(db, client, start, end), "keywords": lambda: _keywords(db, client),
                    "technical": lambda: _technical(db, client, sites), "audit": lambda: _audit(db, client, sites),
                    "tasks": lambda: _tasks(db, client, start, end)}[key]()
    return {"client": {"id": str(client.id), "name": client.name}, "period": {"start": start.isoformat(), "end": end.isoformat()},
            "websites": [w.normalized_domain for w in sites], "generated_by": user.name,
            "generated_at": _iso(datetime.now(timezone.utc)), "sections": out}


def create_report(db: Session, user: User, client_id, start: date, end: date, sections: list[str] | None = None,
                  title: str | None = None) -> Report:
    client = check_client(db, user, client_id)
    if end < start:
        raise ValueError("The end date is before the start date")
    if (end - start).days + 1 > MAX_DAYS:
        raise ValueError(f"A report can cover at most {MAX_DAYS} days")
    if end > task_service.today():
        raise ValueError("The period cannot end in the future")
    sections = list(sections) if sections else list(REPORT_SECTIONS)
    bad = [s for s in sections if s not in REPORT_SECTIONS]
    if bad:
        raise ValueError("Unknown section: " + ", ".join(bad))
    sections = [s for s in REPORT_SECTIONS if s in sections]
    title = (title or "").strip() or f"{client.name} SEO report {start.isoformat()} to {end.isoformat()}"
    r = Report(client_id=client.id, title=title[:200], period_start=start, period_end=end, sections=sections,
               data=build_data(db, user, client, start, end, sections), created_by=user.id)
    db.add(r)
    db.commit()
    return r


def report_out(r: Report, names: dict | None = None, *, full: bool = False) -> dict:
    out = {"id": r.id, "client_id": r.client_id, "client_name": (r.data.get("client") or {}).get("name"), "title": r.title,
           "period_start": r.period_start, "period_end": r.period_end, "sections": r.sections, "created_at": r.created_at,
           "created_by": r.created_by, "created_by_name": (names or {}).get(r.created_by) or (r.data or {}).get("generated_by")}
    if full:
        out["data"] = r.data
    return out


def list_reports(db: Session, user: User, client_id=None, limit: int = 100) -> list[dict]:
    visible = accessible_client_ids(db, user)
    q = select(Report).order_by(Report.created_at.desc()).limit(min(limit, 200))
    if client_id is not None:
        if visible is not None and client_id not in visible:
            raise PermissionError("You are not assigned to this client")
        q = q.where(Report.client_id == client_id)
    elif visible is not None:
        q = q.where(Report.client_id.in_(visible))
    rows = list(db.scalars(q))
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_({r.created_by for r in rows if r.created_by})))} if rows else {}
    return [report_out(r, names) for r in rows]


def delete_report(db: Session, user: User, report_id) -> None:
    r = load_report(db, user, report_id)
    if not (_staff(user) or r.created_by == user.id):
        raise PermissionError("Only managers, administrators or the report's author can delete it")
    db.delete(r)
    db.commit()
