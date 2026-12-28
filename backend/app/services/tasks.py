"""Task management: creation and assignment, status rules, comments, overdue detection and alerts,
employee and team dashboards. Every number is computed from the database."""
import logging
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import (
    Audit, BacklinkSubmission, Client, Notification, RankRun, Task, TaskEvent, TechScan, User, TASK_PRIORITIES,
)
from app.services.dedup_service import accessible_client_ids

log = logging.getLogger(__name__)
TASK_TYPES = ("general", "backlink", "audit", "keyword", "technical", "content", "reporting", "other")
OPEN = ("pending", "in_progress", "overdue")
STATUSES_SETTABLE = ("pending", "in_progress", "completed", "failed")     # "overdue" can never be set by hand
TRANSITIONS = {
    "pending": {"in_progress", "completed", "failed"},
    "in_progress": {"pending", "completed", "failed"},
    "overdue": {"pending", "in_progress", "completed", "failed"},       # legacy stored value
    "completed": {"in_progress", "pending"},                            # reopen
    "failed": {"in_progress", "pending"},                               # retry
}
MIN_TITLE = 3
SOON_DAYS = 3        # "due soon" on the dashboards
_tz_warned = False


# --------------------------------------------------------------------------- time
def app_tz():
    global _tz_warned
    try:
        return ZoneInfo(get_settings().app_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        if not _tz_warned:
            log.warning("Unknown APP_TIMEZONE %r, using UTC", get_settings().app_timezone)
            _tz_warned = True
        return timezone.utc


def today() -> date:
    return datetime.now(app_tz()).date()


def local_date(dt: datetime | None) -> date | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(app_tz()).date()


def is_overdue(t: Task, now: date | None = None) -> bool:
    now = now or today()
    return t.status == "overdue" or (t.status in OPEN and t.deadline is not None and t.deadline < now)


# --------------------------------------------------------------------------- permissions
def _is_staff(user: User) -> bool:
    return user.role in ("admin", "manager")


def _can_view(user: User, t: Task) -> bool:
    return _is_staff(user) or user.id in (t.assigned_to, t.created_by)


def _load(db: Session, user: User, task_id, *, need: str = "view") -> Task:
    t = db.get(Task, task_id)
    if t is None or not _can_view(user, t):          # an employee cannot even learn that other people's tasks exist
        raise LookupError("Task not found")
    if need == "status" and not (_is_staff(user) or user.id == t.assigned_to):
        raise PermissionError("Only the assigned person, a manager or an admin can change the status")
    if need == "edit" and not (_is_staff(user) or user.id == t.created_by):
        raise PermissionError("Only the creator, a manager or an admin can edit this task")
    return t


def _check_client(db: Session, user: User, client_id) -> None:
    if client_id is None:
        return
    if db.get(Client, client_id) is None:
        raise ValueError("Client not found")
    visible = accessible_client_ids(db, user)
    if visible is not None and client_id not in visible:
        raise PermissionError("You are not assigned to this client")


def _assignee_sees_client(db: Session, a: User, client_id) -> None:
    if client_id is not None:
        visible = accessible_client_ids(db, a)
        if visible is not None and client_id not in visible:
            raise ValueError(f"{a.name} is not assigned to that client")


def _check_assignee(db: Session, actor: User, assignee_id, client_id) -> User | None:
    if assignee_id is None:
        return None
    if not _is_staff(actor) and assignee_id != actor.id:
        raise PermissionError("You can only assign tasks to yourself")
    a = db.get(User, assignee_id)
    if a is None or not a.is_active:
        raise ValueError("The assigned user does not exist or is deactivated")
    _assignee_sees_client(db, a, client_id)
    return a


def _clean_fields(data: dict) -> dict:
    out = {}
    if "title" in data:
        title = " ".join((data["title"] or "").split())
        if len(title) < MIN_TITLE or len(title) > 300:
            raise ValueError(f"The title must be {MIN_TITLE} to 300 characters")
        out["title"] = title
    if "description" in data:
        d = (data["description"] or "").strip()
        if len(d) > 5000:
            raise ValueError("The description is limited to 5000 characters")
        out["description"] = d or None
    if "task_type" in data:
        if data["task_type"] not in TASK_TYPES:
            raise ValueError(f"Task type must be one of: {', '.join(TASK_TYPES)}")
        out["task_type"] = data["task_type"]
    if "priority" in data:
        if data["priority"] not in TASK_PRIORITIES:
            raise ValueError(f"Priority must be one of: {', '.join(TASK_PRIORITIES)}")
        out["priority"] = data["priority"]
    return out


def _event(db: Session, t: Task, user: User | None, event: str, detail: dict | None = None) -> TaskEvent:
    """created_at is set here (not by the database) so events written in one transaction keep their order."""
    now = datetime.now(timezone.utc)
    e = TaskEvent(task_id=t.id, user_id=user.id if user else None, event=event, detail=detail, created_at=now)
    db.add(e)
    t.updated_at = now
    return e


def _notify(db: Session, user_ids, kind: str, title: str, message: str, exclude=None) -> None:
    for uid in dict.fromkeys(u for u in user_ids if u and u != exclude):
        u = db.get(User, uid)
        if u is not None and u.is_active:
            db.add(Notification(user_id=u.id, kind=kind, title=title[:200], message=message))


def _when(d: date | None) -> str:
    return d.strftime("%d %b %Y") if d else "no deadline"


# --------------------------------------------------------------------------- create / edit / status
def create_task(db: Session, user: User, data: dict) -> Task:
    f = _clean_fields({"title": data.get("title"), "description": data.get("description"),
                       "task_type": data.get("task_type") or "general", "priority": data.get("priority") or "normal"})
    client_id, deadline = data.get("client_id"), data.get("deadline")
    _check_client(db, user, client_id)
    assignee_id = data.get("assigned_to") or (None if _is_staff(user) and "assigned_to" in data else user.id)
    assignee = _check_assignee(db, user, assignee_id, client_id)
    if deadline is not None and deadline < today():
        raise ValueError("The deadline cannot be in the past")
    t = Task(**f, client_id=client_id, assigned_to=assignee.id if assignee else None, created_by=user.id,
             deadline=deadline, status="pending")
    db.add(t)
    db.flush()
    _event(db, t, user, "created", {"assigned_to": assignee.name if assignee else None})
    if assignee and assignee.id != user.id:
        _notify(db, [assignee.id], "task_assigned", f"New task: {t.title}",
                f"{user.name} assigned you a task. Due: {_when(deadline)}. Priority: {t.priority}.")
    db.commit()
    return t


def update_task(db: Session, user: User, task_id, changes: dict) -> Task:
    t = _load(db, user, task_id, need="edit")
    f = _clean_fields({k: v for k, v in changes.items() if k in ("title", "description", "task_type", "priority")})
    edited = {k: v for k, v in f.items() if getattr(t, k) != v}
    for k, v in edited.items():
        setattr(t, k, v)
    if edited:
        _event(db, t, user, "edited", {"fields": sorted(edited)})
    client_id = changes["client_id"] if "client_id" in changes else t.client_id
    if "client_id" in changes and client_id != t.client_id:
        _check_client(db, user, client_id)
        current = db.get(User, t.assigned_to) if t.assigned_to else None
        if current is not None:
            _assignee_sees_client(db, current, client_id)
        t.client_id = client_id
        _event(db, t, user, "edited", {"fields": ["client_id"]})
    if "assigned_to" in changes and changes["assigned_to"] != t.assigned_to:
        if not _is_staff(user):
            raise PermissionError("Only a manager or an admin can reassign a task")
        new = _check_assignee(db, user, changes["assigned_to"], t.client_id)
        old = db.get(User, t.assigned_to) if t.assigned_to else None
        t.assigned_to = new.id if new else None
        _event(db, t, user, "assigned", {"from": old.name if old else None, "to": new.name if new else None})
        if new:
            _notify(db, [new.id], "task_assigned", f"Task assigned to you: {t.title}",
                    f"{user.name} assigned you this task. Due: {_when(t.deadline)}.", exclude=user.id)
    if "deadline" in changes and changes["deadline"] != t.deadline:
        new_dl = changes["deadline"]
        if new_dl is not None and new_dl < today():
            raise ValueError("The deadline cannot be moved into the past")
        _event(db, t, user, "deadline", {"from": t.deadline.isoformat() if t.deadline else None,
                                         "to": new_dl.isoformat() if new_dl else None})
        old_dl, t.deadline = t.deadline, new_dl
        _notify(db, [t.assigned_to], "task_update", f"Deadline changed: {t.title}",
                f"{user.name} moved the deadline from {_when(old_dl)} to {_when(new_dl)}.", exclude=user.id)
    db.commit()
    return t


def set_status(db: Session, user: User, task_id, status: str, note: str | None = None) -> Task:
    t = _load(db, user, task_id, need="status")
    if status == "overdue":
        raise ValueError("Overdue is set automatically when a deadline passes; it cannot be chosen")
    if status not in STATUSES_SETTABLE:
        raise ValueError(f"Status must be one of: {', '.join(STATUSES_SETTABLE)}")
    if status == t.status:
        raise ValueError(f"The task is already {status.replace('_', ' ')}")
    if status not in TRANSITIONS[t.status]:
        raise ValueError(f"A {t.status.replace('_', ' ')} task cannot go straight to {status.replace('_', ' ')}")
    note = (note or "").strip() or None
    if status == "failed" and (note is None or len(note) < 5):
        raise ValueError("Please explain why the task failed (at least 5 characters)")
    if note and len(note) > 1000:
        raise ValueError("The note is limited to 1000 characters")
    before = t.status
    t.status = status
    t.completed_at = datetime.now(timezone.utc) if status == "completed" else None
    detail = {"from": before, "to": status, "note": note}
    if status == "completed":
        detail["on_time"] = t.deadline is None or local_date(t.completed_at) <= t.deadline
    _event(db, t, user, "status", detail)
    if status in ("completed", "failed"):
        verb = "completed" if status == "completed" else "marked as failed"
        _notify(db, [t.created_by], "task_update", f"Task {verb}: {t.title}",
                f"{user.name} {verb} this task." + (f" Note: {note}" if note else ""), exclude=user.id)
    elif user.id != t.assigned_to:
        _notify(db, [t.assigned_to], "task_update", f"Task updated: {t.title}",
                f"{user.name} set it to {status.replace('_', ' ')}.", exclude=user.id)
    db.commit()
    return t


def add_comment(db: Session, user: User, task_id, text: str) -> TaskEvent:
    t = _load(db, user, task_id)
    text = (text or "").strip()
    if not text:
        raise ValueError("The comment is empty")
    if len(text) > 2000:
        raise ValueError("Comments are limited to 2000 characters")
    e = _event(db, t, user, "comment", {"text": text})
    _notify(db, [t.assigned_to, t.created_by], "task_update", f"New comment on: {t.title}", f"{user.name}: {text[:200]}", exclude=user.id)
    db.commit()
    return e


def delete_task(db: Session, user: User, task_id) -> None:
    t = _load(db, user, task_id)
    if not (_is_staff(user) or (user.id == t.created_by and t.status == "pending")):
        raise PermissionError("Only a manager or an admin can delete this task")
    db.delete(t)
    db.commit()


# --------------------------------------------------------------------------- reading
def _names(db: Session, ids) -> dict:
    ids = {i for i in ids if i}
    return {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


def _task_out(t: Task, users: dict, clients: dict, now: date) -> dict:
    late = is_overdue(t, now)
    return {"id": t.id, "title": t.title, "description": t.description, "task_type": t.task_type, "priority": t.priority,
            "status": t.status if t.status != "overdue" else "pending", "is_overdue": late,
            "days_late": (now - t.deadline).days if late and t.deadline else None,
            "days_left": (t.deadline - now).days if t.deadline and t.status in OPEN and not late else None,
            "deadline": t.deadline, "client_id": t.client_id, "client_name": clients.get(t.client_id),
            "assigned_to": t.assigned_to, "assignee_name": users.get(t.assigned_to),
            "created_by": t.created_by, "creator_name": users.get(t.created_by),
            "completed_at": t.completed_at, "created_at": t.created_at, "updated_at": t.updated_at, "is_demo": t.is_demo}


def _out_many(db: Session, tasks: list[Task]) -> list[dict]:
    users = _names(db, [x for t in tasks for x in (t.assigned_to, t.created_by)])
    cids = {t.client_id for t in tasks if t.client_id}
    clients = {c.id: c.name for c in db.scalars(select(Client).where(Client.id.in_(cids)))} if cids else {}
    now = today()
    return [_task_out(t, users, clients, now) for t in tasks]


def _visible(user: User):
    return [] if _is_staff(user) else [or_(Task.assigned_to == user.id, Task.created_by == user.id)]


def list_tasks(db: Session, user: User, *, status=None, assignee=None, client_id=None, task_type=None, q=None,
               overdue=None, due=None, include_demo=False, limit=200, offset=0) -> dict:
    base = _visible(user)
    if not include_demo:
        base.append(Task.is_demo.is_(False))
    if assignee:
        base.append(Task.assigned_to == assignee)
    if client_id:
        base.append(Task.client_id == client_id)
    if task_type:
        base.append(Task.task_type == task_type)
    if q:
        base.append(func.lower(Task.title).contains(q.strip()[:80].lower(), autoescape=True))
    now = today()
    late = (Task.status == "overdue") | (Task.status.in_(("pending", "in_progress")) & (Task.deadline < now))
    c = db.execute(select(
        func.count(), func.count().filter(Task.status.in_(OPEN)), func.count().filter(Task.status == "in_progress"),
        func.count().filter(Task.status.in_(("pending", "overdue"))), func.count().filter(Task.status == "completed"),
        func.count().filter(Task.status == "failed"), func.count().filter(late),
        func.count().filter(Task.status.in_(OPEN) & (Task.deadline == now)),
    ).where(*base)).one()
    counts = dict(zip(("all", "open", "in_progress", "pending", "completed", "failed", "overdue", "due_today"), c))
    conds = list(base)
    if status in ("pending", "in_progress", "completed", "failed"):
        conds.append(Task.status.in_(("pending", "overdue")) if status == "pending" else (Task.status == status))
    elif status == "open":
        conds.append(Task.status.in_(OPEN))
    if overdue is True or status == "overdue":
        conds.append(late)
    if due == "today":
        conds += [Task.status.in_(OPEN), Task.deadline == now]
    elif due == "week":
        conds += [Task.status.in_(OPEN), Task.deadline >= now, Task.deadline <= now + timedelta(days=7)]
    rows = list(db.scalars(select(Task).where(*conds)
                           .order_by((Task.status.in_(OPEN)).desc(), Task.deadline.is_(None), Task.deadline, Task.created_at.desc())
                           .limit(min(max(limit, 1), 500)).offset(max(offset, 0))))
    return {"counts": counts, "items": _out_many(db, rows)}


def get_task(db: Session, user: User, task_id) -> dict:
    t = _load(db, user, task_id)
    out = _out_many(db, [t])[0]
    events = list(db.scalars(select(TaskEvent).where(TaskEvent.task_id == t.id).order_by(TaskEvent.created_at)))
    names = _names(db, [e.user_id for e in events])
    out["events"] = [{"id": e.id, "event": e.event, "by": names.get(e.user_id) if e.user_id else "System", "detail": e.detail,
                      "at": e.created_at} for e in events]
    out["can_edit"] = _is_staff(user) or user.id == t.created_by
    out["can_change_status"] = _is_staff(user) or user.id == t.assigned_to
    out["can_reassign"] = _is_staff(user)
    out["can_delete"] = _is_staff(user) or (user.id == t.created_by and t.status == "pending")
    return out


def meta(db: Session, user: User) -> dict:
    if _is_staff(user):
        people = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.name))
    else:
        people = [user]
    visible = accessible_client_ids(db, user)
    cq = select(Client).order_by(Client.name)
    if visible is not None:
        cq = cq.where(Client.id.in_(visible))
    return {"types": list(TASK_TYPES), "priorities": list(TASK_PRIORITIES), "statuses": list(STATUSES_SETTABLE),
            "transitions": {k: sorted(v) for k, v in TRANSITIONS.items() if k != "overdue"},
            "assignees": [{"id": u.id, "name": u.name, "role": u.role} for u in people],
            "clients": [{"id": c.id, "name": c.name} for c in db.scalars(cq) if not c.is_demo or _is_staff(user)],
            "can_assign_others": _is_staff(user), "today": today()}


# --------------------------------------------------------------------------- overdue detection
def _alert_targets(db: Session, t: Task) -> list:
    ids = [t.assigned_to, t.created_by]
    live = [i for i in dict.fromkeys(ids) if i and (u := db.get(User, i)) is not None and u.is_active]
    return live or [u.id for u in db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True)))]


def run_overdue_check(db: Session) -> dict:
    """Scheduler entry. One 'overdue' alert per task per deadline, one 'due soon' reminder per task per deadline.
    Moving a deadline re-arms both. Demo tasks never alert."""
    s = get_settings()
    now = today()
    out = {"overdue": 0, "due_soon": 0}
    late = db.scalars(select(Task).where(Task.is_demo.is_(False), Task.status.in_(OPEN), Task.deadline.is_not(None), Task.deadline < now)
                      .where(or_(Task.overdue_notified_for.is_(None), Task.overdue_notified_for != Task.deadline)))
    for t in list(late):
        days = (now - t.deadline).days
        client = db.get(Client, t.client_id).name if t.client_id else None
        _notify(db, _alert_targets(db, t), "task_overdue", f"Task overdue: {t.title}",
                f"Due {_when(t.deadline)}, now {days} day{'s' if days != 1 else ''} late." + (f" Client: {client}." if client else ""))
        t.overdue_notified_for = t.deadline
        _event(db, t, None, "overdue", {"deadline": t.deadline.isoformat(), "days_late": days})
        out["overdue"] += 1
    soon = db.scalars(select(Task).where(Task.is_demo.is_(False), Task.status.in_(OPEN), Task.deadline.is_not(None),
                                         Task.deadline >= now, Task.deadline <= now + timedelta(days=max(s.task_remind_days, 0)))
                      .where(or_(Task.due_soon_notified_for.is_(None), Task.due_soon_notified_for != Task.deadline)))
    for t in list(soon):
        when = "today" if t.deadline == now else "tomorrow" if (t.deadline - now).days == 1 else f"on {_when(t.deadline)}"
        _notify(db, [t.assigned_to] if t.assigned_to else _alert_targets(db, t), "task_due_soon", f"Task due {when}: {t.title}",
                f"Deadline {_when(t.deadline)}. Priority: {t.priority}.")
        t.due_soon_notified_for = t.deadline
        out["due_soon"] += 1
    db.commit()
    return out


# --------------------------------------------------------------------------- dashboards
def _since(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def _work_output(db: Session, user_ids: list, days: int) -> dict:
    """What each person produced in the other modules (real records only), keyed by user id."""
    since = _since(days)
    out = {uid: {"backlinks_submitted": 0, "backlinks_live": 0, "backlinks_lost": 0, "audits_run": 0, "rank_checks": 0, "tech_scans": 0}
           for uid in user_ids}
    for uid, n in db.execute(select(BacklinkSubmission.assigned_to, func.count()).where(
            BacklinkSubmission.assigned_to.in_(user_ids), BacklinkSubmission.is_demo.is_(False),
            BacklinkSubmission.submitted_at >= since).group_by(BacklinkSubmission.assigned_to)):
        out[uid]["backlinks_submitted"] = n
    for uid, st, n in db.execute(select(BacklinkSubmission.assigned_to, BacklinkSubmission.status, func.count()).where(
            BacklinkSubmission.assigned_to.in_(user_ids), BacklinkSubmission.is_demo.is_(False),
            BacklinkSubmission.status.in_(("live", "lost"))).group_by(BacklinkSubmission.assigned_to, BacklinkSubmission.status)):
        out[uid]["backlinks_live" if st == "live" else "backlinks_lost"] = n
    for model, col, key in ((Audit, Audit.requested_by, "audits_run"), (RankRun, RankRun.started_by, "rank_checks"),
                            (TechScan, TechScan.started_by, "tech_scans")):
        for uid, n in db.execute(select(col, func.count()).where(col.in_(user_ids), model.created_at >= since).group_by(col)):
            out[uid][key] = n
    return out


def _task_stats(db: Session, user_ids: list, days: int) -> dict:
    now, since = today(), _since(days)
    stats = {uid: {"open": 0, "in_progress": 0, "overdue": 0, "due_today": 0, "due_soon": 0, "completed": 0, "failed": 0,
                   "on_time": 0, "late": 0} for uid in user_ids}
    for t in db.scalars(select(Task).where(Task.assigned_to.in_(user_ids), Task.is_demo.is_(False))
                        .where(or_(Task.status.in_(OPEN), Task.completed_at >= since))):
        st = stats[t.assigned_to]
        if t.status in OPEN:
            st["open"] += 1
            st["in_progress"] += t.status == "in_progress"
            if is_overdue(t, now):
                st["overdue"] += 1
            elif t.deadline == now:
                st["due_today"] += 1
            elif t.deadline is not None and now < t.deadline <= now + timedelta(days=SOON_DAYS):
                st["due_soon"] += 1
        elif t.status == "completed" and t.completed_at is not None and t.completed_at >= since:
            st["completed"] += 1
            if t.deadline is not None:
                st["on_time" if local_date(t.completed_at) <= t.deadline else "late"] += 1
    failed_ids = {e.task_id for e in db.scalars(select(TaskEvent).where(TaskEvent.event == "status", TaskEvent.created_at >= since))
                  if (e.detail or {}).get("to") == "failed"}
    if failed_ids:
        for t in db.scalars(select(Task).where(Task.id.in_(failed_ids), Task.status == "failed", Task.assigned_to.in_(user_ids),
                                               Task.is_demo.is_(False))):
            stats[t.assigned_to]["failed"] += 1
    for st in stats.values():
        judged = st["on_time"] + st["late"]
        st["on_time_pct"] = round(100 * st["on_time"] / judged) if judged else None     # None = nothing to judge yet
    return stats


def team_overview(db: Session, user: User, days: int = 30) -> dict:
    if not _is_staff(user):
        raise PermissionError("Only managers and admins can see the team overview")
    days = min(max(days, 1), 365)
    people = list(db.scalars(select(User).where(User.is_active.is_(True), User.role == "employee").order_by(User.name)))
    ids = [p.id for p in people]
    if not ids:
        return {"days": days, "members": [], "unassigned_open": 0}
    stats, work = _task_stats(db, ids, days), _work_output(db, ids, days)
    unassigned = db.scalar(select(func.count()).select_from(Task).where(Task.assigned_to.is_(None), Task.status.in_(OPEN), Task.is_demo.is_(False)))
    return {"days": days, "unassigned_open": unassigned,
            "members": [{"id": p.id, "name": p.name, **stats[p.id], **work[p.id]} for p in people]}


def employee_dashboard(db: Session, user: User, employee_id=None, days: int = 30) -> dict:
    target = user
    if employee_id and employee_id != user.id:
        if not _is_staff(user):
            raise PermissionError("You can only see your own dashboard")
        target = db.get(User, employee_id)
        if target is None:
            raise LookupError("User not found")
    days = min(max(days, 1), 365)
    now = today()
    st = _task_stats(db, [target.id], days)[target.id]
    work = _work_output(db, [target.id], days)[target.id]
    opens = list(db.scalars(select(Task).where(Task.assigned_to == target.id, Task.status.in_(OPEN), Task.is_demo.is_(False))
                            .order_by(Task.deadline.is_(None), Task.deadline)))
    late = [t for t in opens if is_overdue(t, now)]
    soon = [t for t in opens if t not in late and t.deadline is not None and t.deadline <= now + timedelta(days=7)]
    done = list(db.scalars(select(Task).where(Task.assigned_to == target.id, Task.status == "completed", Task.is_demo.is_(False),
                                              Task.completed_at >= _since(14)).order_by(Task.completed_at.desc())))
    trend = {(now - timedelta(days=i)): 0 for i in range(13, -1, -1)}
    for t in done:
        d = local_date(t.completed_at)
        if d in trend:
            trend[d] += 1
    recent_done = done[:5]
    return {"employee": {"id": target.id, "name": target.name, "role": target.role}, "days": days, "stats": st, "work": work,
            "overdue": _out_many(db, late[:10]), "upcoming": _out_many(db, soon[:10]),
            "no_deadline": sum(1 for t in opens if t.deadline is None), "recent_completed": _out_many(db, recent_done),
            "trend": [{"date": d, "completed": n} for d, n in trend.items()]}
