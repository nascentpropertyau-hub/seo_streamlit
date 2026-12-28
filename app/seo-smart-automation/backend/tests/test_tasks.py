"""Task management: permissions, status rules, timeline, overdue detection and alerts, dashboards."""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.models import Audit, BacklinkSubmission, Client, ClientAssignment, Notification, Task, TaskEvent, User
from app.main import app
from app.services import tasks as svc
from tests.conftest import make_user

api = TestClient(app)
PW = "correct-horse-battery"
TODAY = datetime.now(timezone.utc).date()      # the real 'today' (app time zone is UTC in tests): completed_at uses the real clock


def fmt(d):
    return d.strftime("%d %b %Y")


def hdr(email):
    return {"Authorization": "Bearer " + api.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]}


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(svc, "today", lambda: TODAY)


def mk(db, title, assignee=None, creator=None, *args, **kw):
    """Insert a task row directly. After the creator, a Client, a status string and a deadline date may follow in any order."""
    client, status, deadline = None, "pending", None
    for a in args:
        if isinstance(a, Client):
            client = a
        elif isinstance(a, str):
            status = a
        elif isinstance(a, date):
            deadline = a
    deadline = kw.pop("deadline", deadline)
    status = kw.pop("status", status)
    t = Task(title=title, assigned_to=assignee.id if assignee else None, created_by=creator.id if creator else None,
             client_id=client.id if client else None, status=status, deadline=deadline, **kw)
    db.add(t)
    db.commit()
    return t


def notes(db, user, kind=None):
    db.expire_all()
    q = db.query(Notification).filter(Notification.user_id == user.id)
    return list(q.filter(Notification.kind == kind) if kind else q)


def events(db, task, kind=None):
    db.expire_all()
    q = db.query(TaskEvent).filter(TaskEvent.task_id == task.id).order_by(TaskEvent.created_at)
    return [e for e in q if kind in (None, e.event)]


# ------------------------------------------------------------------ create and permissions
def test_employee_creates_own_task_by_default(db, emp1, client_a):
    t = svc.create_task(db, emp1, {"title": "  Fix   footer links ", "client_id": client_a.id, "deadline": TODAY + timedelta(days=3)})
    assert (t.title, t.assigned_to, t.created_by, t.status, t.priority, t.task_type) == ("Fix footer links", emp1.id, emp1.id, "pending", "normal", "general")
    assert [e.event for e in events(db, t)] == ["created"] and notes(db, emp1) == []


def test_employee_cannot_assign_to_others_or_use_foreign_clients(db, emp1, emp2, client_a, client_b):
    with pytest.raises(PermissionError, match="only assign tasks to yourself"):
        svc.create_task(db, emp1, {"title": "Hello there", "assigned_to": emp2.id})
    with pytest.raises(PermissionError, match="not assigned to this client"):
        svc.create_task(db, emp1, {"title": "Hello there", "client_id": client_b.id})
    assert db.query(Task).count() == 0


def test_manager_assigns_with_notification_and_client_rules(db, manager, emp1, emp2, client_a):
    t = svc.create_task(db, manager, {"title": "Audit the site", "assigned_to": emp1.id, "client_id": client_a.id,
                                      "priority": "high", "task_type": "audit", "deadline": TODAY + timedelta(days=5)})
    n = notes(db, emp1, "task_assigned")
    assert len(n) == 1 and "Audit the site" in n[0].title and fmt(TODAY + timedelta(days=5)) in n[0].message and "high" in n[0].message
    assert notes(db, manager) == []
    with pytest.raises(ValueError, match="not assigned to that client"):
        svc.create_task(db, manager, {"title": "Wrong person", "assigned_to": emp2.id, "client_id": client_a.id})
    emp2.is_active = False
    db.commit()
    with pytest.raises(ValueError, match="deactivated"):
        svc.create_task(db, manager, {"title": "Gone person", "assigned_to": emp2.id})
    unassigned = svc.create_task(db, manager, {"title": "Nobody yet", "assigned_to": None})
    assert unassigned.assigned_to is None
    assert svc.create_task(db, manager, {"title": "For myself"}).assigned_to == manager.id


@pytest.mark.parametrize("data,msg", [
    ({"title": "ab"}, "title must be"),
    ({"title": "x" * 301}, "title must be"),
    ({"title": "Valid title", "task_type": "nonsense"}, "Task type"),
    ({"title": "Valid title", "priority": "asap"}, "Priority"),
    ({"title": "Valid title", "deadline": TODAY - timedelta(days=1)}, "in the past"),
    ({"title": "Valid title", "description": "d" * 5001}, "5000"),
])
def test_create_validation(db, manager, data, msg):
    with pytest.raises(ValueError, match=msg):
        svc.create_task(db, manager, data)


def test_deadline_today_is_allowed(db, manager):
    assert svc.create_task(db, manager, {"title": "Due today", "deadline": TODAY}).deadline == TODAY


def test_visibility(db, manager, emp1, emp2, client_a):
    mine = mk(db, "mine", emp1, manager)
    theirs = mk(db, "theirs", emp2, manager)
    made = mk(db, "made by emp1 for emp2", emp2, emp1)
    assert {t["title"] for t in svc.list_tasks(db, emp1)["items"]} == {"mine", "made by emp1 for emp2"}
    assert {t["title"] for t in svc.list_tasks(db, manager)["items"]} == {"mine", "theirs", "made by emp1 for emp2"}
    with pytest.raises(LookupError):
        svc.get_task(db, emp1, theirs.id)                    # not even "forbidden": it simply is not there for them
    assert svc.get_task(db, emp1, made.id)["can_edit"] is True and svc.get_task(db, emp1, made.id)["can_change_status"] is False
    assert svc.get_task(db, emp1, mine.id)["can_edit"] is False and svc.get_task(db, emp1, mine.id)["can_change_status"] is True


# ------------------------------------------------------------------ editing
def test_edit_rules_and_timeline(db, manager, emp1, emp2, client_a):
    t = mk(db, "Original title", emp1, manager, client_a, deadline=TODAY + timedelta(days=4))
    with pytest.raises(PermissionError, match="creator, a manager"):
        svc.update_task(db, emp1, t.id, {"title": "Hijacked"})                   # assignee but not creator
    svc.update_task(db, manager, t.id, {"title": "New title", "priority": "urgent", "description": " details "})
    db.refresh(t)
    assert (t.title, t.priority, t.description) == ("New title", "urgent", "details")
    assert events(db, t, "edited")[0].detail == {"fields": ["description", "priority", "title"]}
    svc.update_task(db, manager, t.id, {"title": "New title"})                    # no real change: no new event
    assert len(events(db, t, "edited")) == 1
    own = mk(db, "Own", emp1, emp1)
    svc.update_task(db, emp1, own.id, {"title": "Own edited"})                    # creator may edit
    with pytest.raises(PermissionError, match="Only a manager or an admin can reassign"):
        svc.update_task(db, emp1, own.id, {"assigned_to": emp2.id})


def test_reassign_and_deadline_change_notify(db, manager, admin, emp1, emp2, client_a):
    db.add(ClientAssignment(user_id=emp2.id, client_id=client_a.id))
    db.commit()
    t = mk(db, "Move me", emp1, manager, client_a, deadline=TODAY + timedelta(days=2))
    svc.update_task(db, manager, t.id, {"assigned_to": emp2.id})
    assert events(db, t, "assigned")[0].detail == {"from": "Ravi", "to": "Sana"} and len(notes(db, emp2, "task_assigned")) == 1
    svc.update_task(db, admin, t.id, {"deadline": TODAY + timedelta(days=9)})
    n = notes(db, emp2, "task_update")
    assert len(n) == 1 and fmt(TODAY + timedelta(days=2)) in n[0].message and fmt(TODAY + timedelta(days=9)) in n[0].message
    with pytest.raises(ValueError, match="into the past"):
        svc.update_task(db, manager, t.id, {"deadline": TODAY - timedelta(days=1)})
    with pytest.raises(ValueError, match="not assigned to that client"):
        svc.update_task(db, manager, t.id, {"assigned_to": make_user(db, "e3@x.com").id})


def test_changing_client_checks_the_current_assignee(db, manager, emp1, client_a, client_b):
    t = mk(db, "Has client", emp1, manager, client_a)
    with pytest.raises(ValueError, match="not assigned to that client"):
        svc.update_task(db, manager, t.id, {"client_id": client_b.id})
    svc.update_task(db, manager, t.id, {"client_id": None})
    db.refresh(t)
    assert t.client_id is None


# ------------------------------------------------------------------ status rules
def test_status_flow_complete_and_reopen(db, manager, emp1):
    t = mk(db, "Flow", emp1, manager, deadline=TODAY + timedelta(days=1))
    svc.set_status(db, emp1, t.id, "in_progress")
    svc.set_status(db, emp1, t.id, "completed", "Done and checked")
    db.refresh(t)
    assert t.status == "completed" and t.completed_at is not None
    ev = events(db, t, "status")
    assert [e.detail["to"] for e in ev] == ["in_progress", "completed"] and ev[1].detail["on_time"] is True and ev[1].detail["note"] == "Done and checked"
    n = notes(db, manager, "task_update")
    assert len(n) == 1 and "completed" in n[0].title and "Done and checked" in n[0].message and notes(db, emp1, "task_update") == []
    svc.set_status(db, emp1, t.id, "in_progress")                                  # reopen
    db.refresh(t)
    assert t.status == "in_progress" and t.completed_at is None


def test_late_completion_is_recorded_as_late(db, emp1):
    t = mk(db, "Late one", emp1, emp1, deadline=TODAY - timedelta(days=2))
    svc.set_status(db, emp1, t.id, "completed")
    assert events(db, t, "status")[0].detail["on_time"] is False


def test_invalid_transitions_and_failure_needs_a_reason(db, manager, emp1, emp2):
    t = mk(db, "Rules", emp1, manager)
    for bad, msg in [("overdue", "set automatically"), ("done", "Status must be"), ("pending", "already pending")]:
        with pytest.raises(ValueError, match=msg):
            svc.set_status(db, emp1, t.id, bad)
    for note in (None, "", "no"):
        with pytest.raises(ValueError, match="why the task failed"):
            svc.set_status(db, emp1, t.id, "failed", note)
    svc.set_status(db, emp1, t.id, "failed", "Client withdrew the request")
    db.refresh(t)
    assert t.status == "failed" and "withdrew" in notes(db, manager, "task_update")[0].message
    with pytest.raises(ValueError, match="cannot go straight"):
        svc.set_status(db, emp1, t.id, "completed")
    svc.set_status(db, emp1, t.id, "in_progress")                                  # retry
    with pytest.raises(LookupError):
        svc.set_status(db, emp2, t.id, "completed")


def test_only_assignee_or_staff_can_change_status(db, manager, emp1):
    t = mk(db, "Mine to do", assignee=manager, creator=emp1)
    with pytest.raises(PermissionError, match="assigned person"):
        svc.set_status(db, emp1, t.id, "in_progress")                              # creator, not assignee
    svc.set_status(db, manager, t.id, "in_progress")
    t2 = mk(db, "Staff overrides", emp1, emp1)
    svc.set_status(db, manager, t2.id, "in_progress")
    assert len(notes(db, emp1, "task_update")) == 1                                # assignee is told a manager changed it


def test_legacy_overdue_status_is_open_and_late(db, emp1):
    t = mk(db, "Old demo", emp1, emp1, status="overdue", deadline=TODAY - timedelta(days=1))
    out = svc.get_task(db, emp1, t.id)
    assert out["status"] == "pending" and out["is_overdue"] is True and out["days_late"] == 1
    svc.set_status(db, emp1, t.id, "in_progress")
    assert svc.get_task(db, emp1, t.id)["status"] == "in_progress"


def test_overdue_is_derived_and_survives_resuming_work(db, emp1):
    t = mk(db, "Late", emp1, emp1, status="in_progress", deadline=TODAY - timedelta(days=3))
    out = svc.get_task(db, emp1, t.id)
    assert out["is_overdue"] and out["days_late"] == 3 and out["days_left"] is None and out["status"] == "in_progress"
    done = mk(db, "Done late", emp1, emp1, status="completed", deadline=TODAY - timedelta(days=3))
    assert svc.get_task(db, emp1, done.id)["is_overdue"] is False                 # finished work is never "overdue"
    ok = mk(db, "Fine", emp1, emp1, deadline=TODAY + timedelta(days=2))
    assert svc.get_task(db, emp1, ok.id)["days_left"] == 2 and svc.get_task(db, emp1, ok.id)["is_overdue"] is False
    assert svc.get_task(db, emp1, mk(db, "Due today", emp1, emp1, deadline=TODAY).id)["is_overdue"] is False


# ------------------------------------------------------------------ comments and delete
def test_comments(db, manager, emp1):
    t = mk(db, "Talk", emp1, manager)
    svc.add_comment(db, emp1, t.id, "  Started, waiting on login details ")
    svc.add_comment(db, manager, t.id, "Sent them over")
    tl = svc.get_task(db, emp1, t.id)["events"]
    assert [(e["event"], e["by"]) for e in tl][-2:] == [("comment", "Ravi"), ("comment", "Mona Manager")]
    assert tl[-2]["detail"]["text"] == "Started, waiting on login details"
    assert len(notes(db, manager, "task_update")) == 1 and len(notes(db, emp1, "task_update")) == 1
    for bad, msg in (("   ", "empty"), ("x" * 2001, "2000")):
        with pytest.raises(ValueError, match=msg):
            svc.add_comment(db, emp1, t.id, bad)


def test_timeline_keeps_order_inside_one_transaction(db, manager, emp1):
    t = svc.create_task(db, manager, {"title": "Ordered", "assigned_to": emp1.id})
    svc.set_status(db, emp1, t.id, "in_progress")
    svc.set_status(db, emp1, t.id, "completed")
    assert [e["event"] for e in svc.get_task(db, manager, t.id)["events"]] == ["created", "status", "status"]


def test_delete_rules(db, manager, emp1, emp2):
    own = mk(db, "Own pending", emp1, emp1)
    svc.delete_task(db, emp1, own.id)
    assert db.get(Task, own.id) is None
    started = mk(db, "Started", emp1, emp1, status="in_progress")
    with pytest.raises(PermissionError):
        svc.delete_task(db, emp1, started.id)
    assigned = mk(db, "From boss", emp1, manager)
    with pytest.raises(PermissionError):
        svc.delete_task(db, emp1, assigned.id)
    svc.delete_task(db, manager, assigned.id)
    with pytest.raises(LookupError):
        svc.delete_task(db, emp2, started.id)
    assert db.query(TaskEvent).filter_by(task_id=assigned.id).count() == 0            # timeline goes with the task


# ------------------------------------------------------------------ listing
def test_list_counts_filters_and_order(db, manager, emp1, emp2, client_a):
    db.add(ClientAssignment(user_id=emp2.id, client_id=client_a.id))
    db.commit()
    mk(db, "late", emp1, manager, client_a, "in_progress", TODAY - timedelta(days=2), task_type="audit")
    mk(db, "today", emp1, manager, client_a, "pending", TODAY, priority="high")
    mk(db, "week", emp1, manager, None, "pending", TODAY + timedelta(days=5))
    mk(db, "far", emp1, manager, None, "pending", TODAY + timedelta(days=30))
    mk(db, "nodate", emp1, manager, None, "pending", None)
    mk(db, "done", emp1, manager, None, "completed", TODAY - timedelta(days=9))
    mk(db, "failed", emp1, manager, None, "failed", None)
    mk(db, "100% sure_thing", emp2, manager, client_a)
    mk(db, "demo", emp1, manager, None, "pending", TODAY - timedelta(days=1), is_demo=True)
    r = svc.list_tasks(db, manager)
    assert r["counts"] == {"all": 8, "open": 6, "in_progress": 1, "pending": 5, "completed": 1, "failed": 1, "overdue": 1, "due_today": 1}
    order = [t["title"] for t in r["items"]]
    assert order.index("late") < order.index("today") < order.index("week") < order.index("far") and order.index("nodate") > order.index("far")
    assert order.index("done") > order.index("nodate") and "demo" not in order
    names = lambda **kw: sorted(t["title"] for t in svc.list_tasks(db, manager, **kw)["items"])   # noqa: E731
    assert names(status="overdue") == ["late"] and names(overdue=True) == ["late"]
    assert names(status="in_progress") == ["late"] and "late" not in names(status="pending") and "today" in names(status="pending")
    assert names(status="open") == sorted(["late", "today", "week", "far", "nodate", "100% sure_thing"])
    assert names(status="completed") == ["done"] and names(status="failed") == ["failed"]
    assert names(due="today") == ["today"] and names(due="week") == ["today", "week"]
    assert names(assignee=emp2.id) == ["100% sure_thing"] and names(client_id=client_a.id) == sorted(["late", "today", "100% sure_thing"])
    assert names(task_type="audit") == ["late"] and names(q="100%") == ["100% sure_thing"] and names(q="SURE_") == ["100% sure_thing"]
    assert names(q="%") == ["100% sure_thing"]                                      # wildcards are matched literally
    assert "demo" in names(include_demo=True)
    assert len(svc.list_tasks(db, manager, limit=3)["items"]) == 3 and len(svc.list_tasks(db, manager, limit=3, offset=6)["items"]) == 2
    assert svc.list_tasks(db, emp2)["counts"]["all"] == 1                           # counts follow visibility


# ------------------------------------------------------------------ overdue detection
def test_overdue_alert_once_per_deadline_to_assignee_and_creator(db, manager, admin, emp1, monkeypatch):
    t = mk(db, "Late work", emp1, manager, status="in_progress", deadline=TODAY - timedelta(days=2))
    assert svc.run_overdue_check(db) == {"overdue": 1, "due_soon": 0}
    for u in (emp1, manager):
        n = notes(db, u, "task_overdue")
        assert len(n) == 1 and "Late work" in n[0].title and "2 days late" in n[0].message
    assert notes(db, admin, "task_overdue") == []
    assert [e.user_id for e in events(db, t, "overdue")] == [None]                              # written by the system
    assert svc.get_task(db, manager, t.id)["events"][-1]["by"] == "System"
    assert svc.run_overdue_check(db) == {"overdue": 0, "due_soon": 0}                 # nothing repeats
    svc.update_task(db, manager, t.id, {"deadline": TODAY + timedelta(days=1)})        # moved: re-armed
    db.expire_all()
    assert svc.run_overdue_check(db)["overdue"] == 0                                   # not late any more
    monkeypatch.setattr(svc, "today", lambda: TODAY + timedelta(days=3))                # three days later it is late again
    assert svc.run_overdue_check(db)["overdue"] == 1 and len(notes(db, emp1, "task_overdue")) == 2


def test_overdue_skips_finished_demo_and_future_tasks(db, manager, emp1):
    mk(db, "done", emp1, manager, status="completed", deadline=TODAY - timedelta(days=5))
    mk(db, "failed", emp1, manager, status="failed", deadline=TODAY - timedelta(days=5))
    mk(db, "demo", emp1, manager, deadline=TODAY - timedelta(days=5), is_demo=True)
    mk(db, "future", emp1, manager, deadline=TODAY + timedelta(days=9))
    mk(db, "nodate", emp1, manager)
    assert svc.run_overdue_check(db) == {"overdue": 0, "due_soon": 0} and db.query(Notification).count() == 0


def test_overdue_for_unassigned_and_orphaned_tasks_goes_to_admins(db, admin, manager, emp1):
    mk(db, "Nobody's", None, None, deadline=TODAY - timedelta(days=1))
    emp1.is_active = False
    mk(db, "Left the company", emp1, None, deadline=TODAY - timedelta(days=1))
    db.commit()
    assert svc.run_overdue_check(db)["overdue"] == 2
    assert len(notes(db, admin, "task_overdue")) == 2 and notes(db, manager) == []


def test_due_soon_reminders(db, manager, emp1, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "task_remind_days", 1)
    mk(db, "due today", emp1, manager, deadline=TODAY)
    mk(db, "due tomorrow", emp1, manager, deadline=TODAY + timedelta(days=1))
    mk(db, "in three days", emp1, manager, deadline=TODAY + timedelta(days=3))
    assert svc.run_overdue_check(db) == {"overdue": 0, "due_soon": 2}
    msgs = sorted(n.title for n in notes(db, emp1, "task_due_soon"))
    assert msgs == ["Task due today: due today", "Task due tomorrow: due tomorrow"] and notes(db, manager, "task_due_soon") == []
    assert svc.run_overdue_check(db)["due_soon"] == 0
    monkeypatch.setattr(s, "task_remind_days", 0)
    mk(db, "another tomorrow", emp1, manager, deadline=TODAY + timedelta(days=1))
    assert svc.run_overdue_check(db)["due_soon"] == 0


def test_due_soon_then_overdue_when_ignored(db, manager, emp1, monkeypatch):
    monkeypatch.setattr(get_settings(), "task_remind_days", 1)
    mk(db, "Ignored", emp1, manager, deadline=TODAY + timedelta(days=1))
    svc.run_overdue_check(db)
    monkeypatch.setattr(svc, "today", lambda: TODAY + timedelta(days=2))
    assert svc.run_overdue_check(db) == {"overdue": 1, "due_soon": 0}
    assert len(notes(db, emp1, "task_due_soon")) == 1 and len(notes(db, emp1, "task_overdue")) == 1


# ------------------------------------------------------------------ time zone
def test_timezone_decides_what_today_means(monkeypatch):
    monkeypatch.undo()
    s = get_settings()
    monkeypatch.setattr(s, "app_timezone", "Asia/Kolkata")
    late_evening_utc = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)           # already 15 Dec 01:30 in India
    assert svc.local_date(late_evening_utc) == date(2026, 12, 15)
    monkeypatch.setattr(s, "app_timezone", "UTC")
    assert svc.local_date(late_evening_utc) == date(2026, 12, 14)
    monkeypatch.setattr(s, "app_timezone", "Not/AZone")
    assert svc.local_date(late_evening_utc) == date(2026, 12, 14) and isinstance(svc.today(), date)
    assert svc.local_date(None) is None and svc.local_date(datetime(2026, 1, 1)) == date(2026, 1, 1)


def test_on_time_uses_the_local_date(db, emp1, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_timezone", "Asia/Kolkata")
    t = mk(db, "Evening finish", emp1, emp1, "completed", date(2026, 12, 14),
           completed_at=datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc))          # 15 Dec in India: one day late
    monkeypatch.setattr(svc, "_since", lambda d: datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert svc._task_stats(db, [emp1.id], 30)[emp1.id]["late"] == 1


# ------------------------------------------------------------------ dashboards
def _now_utc():
    return datetime.now(timezone.utc)


def test_employee_dashboard_numbers(db, manager, emp1, emp2, client_a):
    mk(db, "late", emp1, manager, status="in_progress", deadline=TODAY - timedelta(days=4))
    mk(db, "today", emp1, manager, deadline=TODAY)
    mk(db, "soon", emp1, manager, deadline=TODAY + timedelta(days=2))
    mk(db, "week", emp1, manager, deadline=TODAY + timedelta(days=6))
    mk(db, "far", emp1, manager, deadline=TODAY + timedelta(days=40))
    mk(db, "nodate", emp1, manager)
    mk(db, "demo", emp1, manager, deadline=TODAY - timedelta(days=1), is_demo=True)
    mk(db, "someone else's", emp2, manager, deadline=TODAY - timedelta(days=1))
    mk(db, "ontime1", emp1, manager, "completed", deadline=_now_utc().date() + timedelta(days=1), completed_at=_now_utc() - timedelta(hours=2))
    mk(db, "ontime2", emp1, manager, "completed", deadline=_now_utc().date(), completed_at=_now_utc() - timedelta(hours=3))
    mk(db, "toolate", emp1, manager, "completed", deadline=_now_utc().date() - timedelta(days=3), completed_at=_now_utc() - timedelta(days=1))
    mk(db, "nodeadline", emp1, manager, "completed", None, completed_at=_now_utc() - timedelta(days=2))
    mk(db, "ancient", emp1, manager, "completed", deadline=TODAY, completed_at=_now_utc() - timedelta(days=90))
    d = svc.employee_dashboard(db, emp1)
    assert d["employee"]["name"] == "Ravi" and d["days"] == 30
    st = d["stats"]
    assert (st["open"], st["in_progress"], st["overdue"], st["due_today"], st["due_soon"]) == (6, 1, 1, 1, 1)
    assert (st["completed"], st["on_time"], st["late"], st["on_time_pct"]) == (4, 2, 1, 67)
    assert [t["title"] for t in d["overdue"]] == ["late"] and d["overdue"][0]["days_late"] == 4
    assert [t["title"] for t in d["upcoming"]] == ["today", "soon", "week"] and d["no_deadline"] == 1
    assert len(d["trend"]) == 14 and sum(x["completed"] for x in d["trend"]) == 4
    assert {t["title"] for t in d["recent_completed"]} == {"ontime1", "ontime2", "toolate", "nodeadline"}
    assert svc.employee_dashboard(db, emp1, days=1)["stats"]["completed"] == 2


def test_on_time_rate_is_none_when_nothing_can_be_judged(db, emp1):
    mk(db, "no deadline", emp1, emp1, "completed", None, completed_at=_now_utc())
    assert svc.employee_dashboard(db, emp1)["stats"]["on_time_pct"] is None
    assert svc.employee_dashboard(db, make_user(db, "new@x.com"))["stats"]["on_time_pct"] is None


def test_failed_count_ignores_later_comments_and_old_failures(db, manager, emp1):
    recent = mk(db, "fails now", emp1, manager, "in_progress")
    svc.set_status(db, emp1, recent.id, "failed", "Site owner refused access")
    old = mk(db, "failed long ago", emp1, manager, "failed")
    db.add(TaskEvent(task_id=old.id, user_id=emp1.id, event="status", detail={"from": "pending", "to": "failed"},
                     created_at=_now_utc() - timedelta(days=90)))
    db.commit()
    svc.add_comment(db, manager, old.id, "Let's discuss")                                   # touches updated_at, must not count
    assert svc.employee_dashboard(db, emp1)["stats"]["failed"] == 1


def test_work_output_comes_from_real_records(db, manager, emp1, emp2, client_a):
    now = _now_utc()
    for st, sub, demo in (("live", now - timedelta(days=2), False), ("live", now - timedelta(days=60), False),
                          ("lost", now - timedelta(days=3), False), ("submitted", now - timedelta(days=1), False),
                          ("live", now, True), ("pending", None, False)):
        db.add(BacklinkSubmission(client_id=client_a.id, assigned_to=emp1.id, status=st, submitted_at=sub, is_demo=demo,
                                  verified_at=now if st in ("live", "lost") else None))
    db.add(BacklinkSubmission(client_id=client_a.id, assigned_to=emp2.id, status="live", submitted_at=now, verified_at=now))
    db.add_all([Audit(client_id=client_a.id, requested_by=emp1.id, url="https://a.com", status="completed"),
                Audit(client_id=client_a.id, requested_by=emp1.id, url="https://a.com", status="completed")])
    db.commit()
    w = svc.employee_dashboard(db, emp1)["work"]
    assert w == {"backlinks_submitted": 3, "backlinks_live": 2, "backlinks_lost": 1, "audits_run": 2, "rank_checks": 0, "tech_scans": 0}
    assert svc.employee_dashboard(db, emp2)["work"]["backlinks_live"] == 1


def test_dashboard_permissions(db, manager, emp1, emp2):
    with pytest.raises(PermissionError):
        svc.employee_dashboard(db, emp1, emp2.id)
    assert svc.employee_dashboard(db, emp1, emp1.id)["employee"]["id"] == emp1.id
    assert svc.employee_dashboard(db, manager, emp2.id)["employee"]["name"] == "Sana"
    with pytest.raises(LookupError):
        svc.employee_dashboard(db, manager, uuid.uuid4())
    with pytest.raises(PermissionError):
        svc.team_overview(db, emp1)


def test_team_overview(db, manager, emp1, emp2, client_a):
    mk(db, "a", emp1, manager, status="in_progress", deadline=TODAY - timedelta(days=1))
    mk(db, "b", emp1, manager, deadline=TODAY + timedelta(days=1))
    mk(db, "c", emp2, manager, "completed", deadline=_now_utc().date(), completed_at=_now_utc())
    mk(db, "unassigned", None, manager)
    mk(db, "unassigned demo", None, manager, is_demo=True)
    r = svc.team_overview(db, manager)
    by = {m["name"]: m for m in r["members"]}
    assert set(by) == {"Ravi", "Sana"} and r["unassigned_open"] == 1
    assert (by["Ravi"]["open"], by["Ravi"]["overdue"], by["Ravi"]["due_soon"]) == (2, 1, 1)
    assert (by["Sana"]["completed"], by["Sana"]["on_time_pct"], by["Sana"]["open"]) == (1, 100, 0)
    assert svc.team_overview(db, manager, days=9999)["days"] == 365
    emp2.is_active = False
    db.commit()
    assert [m["name"] for m in svc.team_overview(db, manager)["members"]] == ["Ravi"]


def test_meta_scopes_people_and_clients(db, manager, emp1, emp2, client_a, client_b):
    m = svc.meta(db, emp1)
    assert [p["name"] for p in m["assignees"]] == ["Ravi"] and [c["name"] for c in m["clients"]] == ["Client A"] and m["can_assign_others"] is False
    mm = svc.meta(db, manager)
    assert {p["name"] for p in mm["assignees"]} >= {"Ravi", "Sana", "Mona Manager"} and len(mm["clients"]) == 2 and mm["can_assign_others"] is True
    assert "overdue" not in mm["statuses"] and mm["transitions"]["pending"] == ["completed", "failed", "in_progress"]


# ------------------------------------------------------------------ HTTP API
def test_api_flow(db, admin, manager, emp1, emp2, client_a):
    h1, hm, h2, ha = hdr("e1@x.com"), hdr("manager@x.com"), hdr("e2@x.com"), hdr("admin@x.com")
    assert api.get("/api/v1/tasks").status_code == 401
    r = api.post("/api/v1/tasks", headers=hm, json={"title": "Write meta tags", "assigned_to": str(emp1.id), "client_id": str(client_a.id),
                                                    "deadline": str(TODAY + timedelta(days=2)), "priority": "high"})
    assert r.status_code == 201
    t = r.json()
    assert t["assignee_name"] == "Ravi" and t["creator_name"] == "Mona Manager" and t["can_reassign"] is True and t["days_left"] == 2
    tid = t["id"]
    assert api.get(f"/api/v1/tasks/{tid}", headers=h2).status_code == 404
    assert api.get("/api/v1/tasks/meta", headers=h1).json()["can_assign_others"] is False
    s = api.post(f"/api/v1/tasks/{tid}/status", headers=h1, json={"status": "in_progress"}).json()
    assert s["status"] == "in_progress" and s["events"][-1]["event"] == "status"
    assert api.post(f"/api/v1/tasks/{tid}/status", headers=h1, json={"status": "failed"}).status_code == 422
    assert api.post(f"/api/v1/tasks/{tid}/status", headers=h2, json={"status": "completed"}).status_code == 404
    assert api.patch(f"/api/v1/tasks/{tid}", headers=h1, json={"title": "Hack"}).status_code == 403
    p = api.patch(f"/api/v1/tasks/{tid}", headers=hm, json={"title": "Write meta tags v2", "deadline": str(TODAY + timedelta(days=5))}).json()
    assert p["title"] == "Write meta tags v2" and p["days_left"] == 5
    assert api.patch(f"/api/v1/tasks/{tid}", headers=hm, json={"title": None}).status_code == 422
    c = api.post(f"/api/v1/tasks/{tid}/comments", headers=h1, json={"text": "Almost there"}).json()
    assert c["events"][-1]["detail"]["text"] == "Almost there"
    assert api.post(f"/api/v1/tasks/{tid}/comments", headers=h1, json={"text": " "}).status_code == 422
    lst = api.get("/api/v1/tasks?status=in_progress", headers=h1).json()
    assert [x["id"] for x in lst["items"]] == [tid] and lst["counts"]["open"] == 1
    assert api.get("/api/v1/tasks?due=nope", headers=h1).status_code == 422
    assert api.get("/api/v1/tasks", headers=h2).json()["items"] == []
    assert api.delete(f"/api/v1/tasks/{tid}", headers=h1).status_code == 403
    assert api.delete(f"/api/v1/tasks/{tid}", headers=hm).status_code == 204
    assert api.delete(f"/api/v1/tasks/{tid}", headers=hm).status_code == 404


def test_api_staff_only_and_dashboard_scope(db, admin, manager, emp1, emp2, client_a):
    h1, hm, ha = hdr("e1@x.com"), hdr("manager@x.com"), hdr("admin@x.com")
    assert api.get("/api/v1/tasks/team", headers=h1).status_code == 403
    assert api.get("/api/v1/tasks/team", headers=hm).status_code == 200
    assert api.post("/api/v1/tasks/check-overdue", headers=hm).status_code == 403
    mk(db, "late", emp1, manager, deadline=TODAY - timedelta(days=2))
    assert api.post("/api/v1/tasks/check-overdue", headers=ha).json() == {"overdue": 1, "due_soon": 0}
    assert api.get(f"/api/v1/tasks/dashboard?employee_id={emp2.id}", headers=h1).status_code == 403
    d = api.get(f"/api/v1/tasks/dashboard?employee_id={emp1.id}", headers=hm).json()
    assert d["stats"]["overdue"] == 1 and d["overdue"][0]["title"] == "late"
    assert api.get("/api/v1/tasks/dashboard", headers=h1).json()["employee"]["name"] == "Ravi"
    assert api.get("/api/v1/tasks/dashboard?days=0", headers=h1).status_code == 422
    assert api.get(f"/api/v1/tasks/dashboard?employee_id={uuid.uuid4()}", headers=hm).status_code == 404
    bell = api.get("/api/v1/notifications", headers=h1).json()
    assert any(n["kind"] == "task_overdue" for n in bell["items"])


def test_phase1_dashboard_still_counts_derived_overdue(db, admin, emp1, client_a):
    mk(db, "late", emp1, admin, client_a, "in_progress", TODAY - timedelta(days=1))
    mk(db, "fine", emp1, admin, client_a, "pending", TODAY + timedelta(days=1))
    t = api.get("/api/v1/dashboard/summary", headers=hdr("admin@x.com")).json()["totals"]
    assert t["tasks_overdue"] == 1 and t["tasks_pending"] == 1
