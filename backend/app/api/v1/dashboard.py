"""Dashboard summary: every number is computed from the database.
Filters: client, website, employee, date range, and whether demo data is included.
Employees only ever see their assigned clients."""
import uuid
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.models import Audit, BacklinkSubmission, Client, Task, User, Website
from app.db.session import get_db
from app.services import tasks as task_service
from app.services.dedup_service import accessible_client_ids

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


@router.get("/summary")
def summary(
    client_id: uuid.UUID | None = None,
    website_id: uuid.UUID | None = None,
    employee_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_demo: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    visible = accessible_client_ids(db, user)  # None = all clients
    if client_id and visible is not None and client_id not in visible:
        raise HTTPException(403, "You are not assigned to this client")
    if user.role == "employee":
        employee_id = user.id  # employees only see their own work

    def scope(model, has_demo=True):
        conds = []
        if visible is not None:
            conds.append(model.client_id.in_(visible))
        if client_id:
            conds.append(model.client_id == client_id)
        if has_demo and not include_demo:
            conds.append(model.is_demo.is_(False))
        if date_from:
            conds.append(model.created_at >= _day_start(date_from))
        if date_to:
            conds.append(model.created_at < _day_start(date_to + timedelta(days=1)))
        return conds

    # ---- websites
    wconds = scope(Website)
    if website_id:
        wconds.append(Website.id == website_id)
    websites_total = db.scalar(select(func.count()).select_from(Website).where(*wconds)) or 0

    # websites whose most recent completed audit contains at least one error
    latest = (select(Audit.website_id, Audit.summary,
                     func.row_number().over(partition_by=Audit.website_id, order_by=Audit.created_at.desc()).label("rn"))
              .where(Audit.status == "completed", Audit.website_id.is_not(None)).subquery())
    error_sites = db.scalar(
        select(func.count()).select_from(Website).join(latest, latest.c.website_id == Website.id)
        .where(latest.c.rn == 1, latest.c.summary["errors"].as_integer() > 0, *wconds)) or 0
    has_audits = db.scalar(
        select(func.count()).select_from(Website).join(latest, latest.c.website_id == Website.id)
        .where(latest.c.rn == 1, *wconds)) or 0

    # ---- backlinks
    bconds = scope(BacklinkSubmission)
    if website_id:
        bconds.append(BacklinkSubmission.website_id == website_id)
    if employee_id:
        bconds.append(BacklinkSubmission.assigned_to == employee_id)
    status_rows = db.execute(
        select(BacklinkSubmission.status, func.count()).where(*bconds).group_by(BacklinkSubmission.status)
    ).all()
    by_status = {s: n for s, n in status_rows}
    submitted_total = sum(by_status.get(s, 0) for s in ("submitted", "live", "lost"))

    if db.get_bind().dialect.name == "sqlite":
        month = func.strftime("%Y-%m", BacklinkSubmission.created_at)
    else:
        month = func.to_char(func.date_trunc("month", BacklinkSubmission.created_at), "YYYY-MM")
    by_month = db.execute(
        select(month, func.count()).where(*bconds).group_by(month).order_by(month)
    ).all()

    # ---- tasks (Overdue = status overdue, OR open task whose deadline has passed)
    tconds = scope(Task)
    if employee_id:
        tconds.append(Task.assigned_to == employee_id)
    today = task_service.today()
    is_overdue = or_(Task.status == "overdue",
                     and_(Task.status.in_(("pending", "in_progress")), Task.deadline < today))
    t = db.execute(select(
        func.count().filter(Task.status == "pending"),
        func.count().filter(Task.status == "completed"),
        func.count().filter(Task.status == "failed"),
        func.count().filter(is_overdue),
    ).where(*tconds)).one()
    task_counts = {"pending": t[0], "completed": t[1], "failed": t[2], "overdue": t[3]}

    upcoming = db.execute(
        select(Task, Client.name).outerjoin(Client, Client.id == Task.client_id)
        .where(*tconds, Task.status.in_(("pending", "in_progress")), Task.deadline >= today)
        .order_by(Task.deadline).limit(8)
    ).all()

    # ---- recent activity (latest backlink records and tasks)
    recent = []
    for b, cname in db.execute(
        select(BacklinkSubmission, Client.name).join(Client, Client.id == BacklinkSubmission.client_id)
        .where(*bconds).order_by(BacklinkSubmission.created_at.desc()).limit(8)
    ):
        recent.append({"type": "backlink", "text": f"Backlink {b.status.replace('_', ' ')} for {cname}",
                       "at": b.created_at, "demo": b.is_demo})
    for tk, cname in db.execute(
        select(Task, Client.name).outerjoin(Client, Client.id == Task.client_id)
        .where(*tconds).order_by(Task.created_at.desc()).limit(8)
    ):
        recent.append({"type": "task", "text": f"Task '{tk.title}' is {tk.status.replace('_', ' ')}",
                       "at": tk.created_at, "demo": tk.is_demo})
    recent = sorted(recent, key=lambda r: r["at"], reverse=True)[:10]

    has_demo = bool(db.scalar(select(func.count()).select_from(Client).where(Client.is_demo.is_(True))))
    return {
        "totals": {
            "websites": websites_total,
            "backlinks_submitted": submitted_total,
            "backlinks_live": by_status.get("live", 0),
            "backlinks_lost": by_status.get("lost", 0),
            "failed_submissions": by_status.get("failed", 0) + by_status.get("rejected", 0),
            "tasks_pending": task_counts["pending"],
            "tasks_completed": task_counts["completed"],
            "tasks_overdue": task_counts["overdue"],
        },
        # null (not 0) means "no data collected yet" (no website has a completed audit).
        "avg_keyword_ranking": None,
        "websites_with_errors": error_sites if has_audits else None,
        "backlink_status": [{"status": s, "count": by_status.get(s, 0)} for s in
                            ("pending", "in_progress", "submitted", "live", "failed", "rejected", "lost")],
        "backlinks_by_month": [{"month": m, "count": n} for m, n in by_month],
        "task_status": task_counts,
        "upcoming_tasks": [{"id": str(tk.id), "title": tk.title, "client": cname,
                            "deadline": tk.deadline, "status": tk.status, "demo": tk.is_demo}
                           for tk, cname in upcoming],
        "recent_activities": recent,
        "demo": {"exists": has_demo, "included": include_demo},
    }
