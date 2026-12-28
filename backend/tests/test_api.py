from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.db.models import BacklinkSubmission, Client, Task
from app.main import app

api = TestClient(app)
PW = "correct-horse-battery"


def login(email, password=PW):
    return api.post("/api/v1/auth/login", json={"email": email, "password": password})


def auth(email):
    token = login(email).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_login_success_and_me(admin):
    r = login("admin@x.com")
    assert r.status_code == 200 and {"access_token", "refresh_token"} <= set(r.json())
    me = api.get("/api/v1/auth/me", headers=auth("admin@x.com")).json()
    assert me["role"] == "admin" and "password_hash" not in me


def test_login_failures_are_generic(admin):
    assert login("admin@x.com", "wrong-password").status_code == 401
    r = login("nobody@x.com")
    assert r.status_code == 401 and r.json()["detail"] == "Incorrect email or password"


def test_login_rate_limited(admin):
    codes = [login("admin@x.com", "bad").status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]


def test_disabled_user_cannot_login_or_use_token(db, emp1):
    headers = auth("e1@x.com")
    emp1.is_active = False
    db.commit()
    assert login("e1@x.com").status_code == 401
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_refresh_token_cannot_be_used_as_access_token(admin):
    tokens = login("admin@x.com").json()
    bad = api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['refresh_token']}"})
    assert bad.status_code == 401
    assert api.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 200
    assert api.post("/api/v1/auth/refresh", json={"refresh_token": tokens["access_token"]}).status_code == 401


def test_no_token_is_rejected():
    assert api.get("/api/v1/dashboard/summary").status_code == 401


def test_role_permissions(admin, manager, emp1):
    body = {"email": "new@x.com", "name": "New", "password": "a-long-password", "role": "employee"}
    assert api.post("/api/v1/users", json=body, headers=auth("e1@x.com")).status_code == 403
    assert api.post("/api/v1/users", json=body, headers=auth("manager@x.com")).status_code == 403
    assert api.post("/api/v1/users", json=body, headers=auth("admin@x.com")).status_code == 201
    assert api.post("/api/v1/users", json=body, headers=auth("admin@x.com")).status_code == 409
    weak = {**body, "email": "w@x.com", "password": "short"}
    assert api.post("/api/v1/users", json=weak, headers=auth("admin@x.com")).status_code == 422
    assert api.post("/api/v1/clients", json={"name": "Z"}, headers=auth("e1@x.com")).status_code == 403
    assert api.post("/api/v1/clients", json={"name": "Z"}, headers=auth("manager@x.com")).status_code == 201


def test_admin_cannot_demote_self(admin):
    r = api.patch(f"/api/v1/users/{admin.id}", json={"role": "employee"}, headers=auth("admin@x.com"))
    assert r.status_code == 400


def test_employee_sees_only_assigned_clients(emp1, client_a, client_b, manager):
    names = [c["name"] for c in api.get("/api/v1/clients", headers=auth("e1@x.com")).json()]
    assert names == ["Client A"]
    assert len(api.get("/api/v1/clients", headers=auth("manager@x.com")).json()) == 2


def _seed(db, emp1, emp2, client_a, client_b):
    today = date.today()
    rows = [(client_a, "live", False, emp1), (client_a, "live", False, emp2), (client_a, "lost", False, emp1),
            (client_a, "failed", False, emp1), (client_a, "pending", False, emp1),
            (client_a, "live", True, emp1),            # demo row
            (client_b, "submitted", False, emp2)]
    for c, st, demo, who in rows:
        db.add(BacklinkSubmission(client_id=c.id, status=st, is_demo=demo, assigned_to=who.id,
                                  verified_at=datetime.now(timezone.utc) if st in ("live", "lost") else None))
    db.add_all([
        Task(title="t1", client_id=client_a.id, assigned_to=emp1.id, status="completed"),
        Task(title="t2", client_id=client_a.id, assigned_to=emp1.id, status="pending", deadline=today + timedelta(days=2)),
        Task(title="t3", client_id=client_a.id, assigned_to=emp1.id, status="in_progress", deadline=today - timedelta(days=1)),
        Task(title="t4", client_id=client_a.id, assigned_to=emp1.id, status="failed"),
    ])
    db.commit()


def test_dashboard_counts_are_real_and_demo_is_excluded(db, admin, emp1, emp2, client_a, client_b):
    _seed(db, emp1, emp2, client_a, client_b)
    t = api.get("/api/v1/dashboard/summary", headers=auth("admin@x.com")).json()
    assert t["totals"]["backlinks_live"] == 2          # demo "live" row not counted
    assert t["totals"]["backlinks_lost"] == 1
    assert t["totals"]["failed_submissions"] == 1
    assert t["totals"]["backlinks_submitted"] == 2 + 1 + 1   # live + lost + submitted
    assert t["totals"]["tasks_completed"] == 1 and t["totals"]["tasks_pending"] == 1
    assert t["totals"]["tasks_overdue"] == 1            # in_progress with a past deadline
    assert t["avg_keyword_ranking"] is None and t["websites_with_errors"] is None
    with_demo = api.get("/api/v1/dashboard/summary?include_demo=true", headers=auth("admin@x.com")).json()
    assert with_demo["totals"]["backlinks_live"] == 3


def test_dashboard_filters(db, admin, emp1, emp2, client_a, client_b):
    _seed(db, emp1, emp2, client_a, client_b)
    h = auth("admin@x.com")
    by_client = api.get(f"/api/v1/dashboard/summary?client_id={client_b.id}", headers=h).json()
    assert by_client["totals"]["backlinks_submitted"] == 1 and by_client["totals"]["backlinks_live"] == 0
    by_emp = api.get(f"/api/v1/dashboard/summary?employee_id={emp2.id}", headers=h).json()
    assert by_emp["totals"]["backlinks_live"] == 1
    future = (date.today() + timedelta(days=30)).isoformat()
    empty = api.get(f"/api/v1/dashboard/summary?date_from={future}", headers=h).json()
    assert empty["totals"]["backlinks_live"] == 0


def test_dashboard_employee_scope_is_enforced(db, admin, emp1, emp2, client_a, client_b):
    _seed(db, emp1, emp2, client_a, client_b)
    h = auth("e1@x.com")
    assert api.get(f"/api/v1/dashboard/summary?client_id={client_b.id}", headers=h).status_code == 403
    mine = api.get("/api/v1/dashboard/summary", headers=h).json()
    assert mine["totals"]["backlinks_live"] == 1       # emp1's own, non-demo, assigned client only
    spoof = api.get(f"/api/v1/dashboard/summary?employee_id={emp2.id}", headers=h).json()
    assert spoof["totals"]["backlinks_live"] == 1      # the employee filter cannot be spoofed
