"""Notification history/preferences, the opt-in e-mail digest, and whole-app security checks."""
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.models import Notification, NotificationDelivery
from app.main import app
from app.services import digest

api = TestClient(app)
PW = "correct-horse-battery"


def hdr(email):
    return {"Authorization": "Bearer " + api.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]}


@pytest.fixture
def smtp_on(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "smtp_host", "mail.example.com")
    monkeypatch.setattr(s, "smtp_from", "SEO <seo@example.com>")
    return s


def note(db, user, title="Lost backlink", kind="lost", read=False, age_days=0):
    n = Notification(user_id=user.id, kind=kind, title=title, message="msg " + title, is_read=read,
                     created_at=datetime.now(timezone.utc) - timedelta(days=age_days))
    db.add(n)
    db.commit()
    return n


class Outbox:
    def __init__(self, fail_for=()):
        self.sent, self.fail_for = [], set(fail_for)

    def __call__(self, msg):
        if msg["To"] in self.fail_for:
            raise OSError("mail server down")
        self.sent.append(msg)


# ------------------------------------------------------------------ history and preferences
def test_history_filters_paging_and_isolation(db, emp1, emp2):
    for i in range(5):
        note(db, emp1, f"n{i}", kind="lost" if i < 3 else "task_overdue", read=i == 0)
    note(db, emp2, "not yours")
    h = hdr("e1@x.com")
    r = api.get("/api/v1/notifications/history?limit=2", headers=h).json()
    assert r["total"] == 5 and r["unread"] == 4 and len(r["items"]) == 2 and r["kinds"] == ["lost", "task_overdue"]
    assert {i["title"] for i in api.get("/api/v1/notifications/history?kind=task_overdue", headers=h).json()["items"]} == {"n3", "n4"}
    assert api.get("/api/v1/notifications/history?unread_only=true", headers=h).json()["total"] == 4
    assert all(i["title"] != "not yours" for i in api.get("/api/v1/notifications/history", headers=h).json()["items"])
    assert api.get("/api/v1/notifications/history?limit=1000", headers=h).status_code == 422


def test_preference_needs_smtp(db, emp1):
    h = hdr("e1@x.com")
    assert api.get("/api/v1/notifications/preferences", headers=h).json() == {"email_digest": False, "email": "e1@x.com", "email_available": False}
    assert api.put("/api/v1/notifications/preferences", json={"email_digest": True}, headers=h).status_code == 422
    assert api.put("/api/v1/notifications/preferences", json={"email_digest": False}, headers=h).status_code == 200


def test_preference_roundtrip(db, emp1, smtp_on):
    h = hdr("e1@x.com")
    assert api.put("/api/v1/notifications/preferences", json={"email_digest": True}, headers=h).json()["email_digest"] is True
    assert api.get("/api/v1/notifications/preferences", headers=h).json()["email_digest"] is True
    assert api.put("/api/v1/notifications/preferences", json={"email_digest": False}, headers=h).json()["email_digest"] is False


def test_run_digest_endpoint_is_admin_only(db, admin, emp1, smtp_on):
    assert api.post("/api/v1/notifications/digest/run", headers=hdr("e1@x.com")).status_code == 403
    assert api.post("/api/v1/notifications/digest/run", headers=hdr("admin@x.com")).status_code == 200


# ------------------------------------------------------------------ digest behaviour
def test_digest_off_without_smtp(db, emp1):
    digest.set_pref(db, emp1, True)
    note(db, emp1)
    out = Outbox()
    assert "not configured" in digest.run_digest(db, out)["skipped"] and out.sent == []


def test_digest_sends_once_and_only_to_opted_in(db, emp1, emp2, smtp_on):
    digest.set_pref(db, emp1, True)                         # emp2 never opted in
    note(db, emp1, "A"), note(db, emp1, "B"), note(db, emp2, "C")
    out = Outbox()
    assert digest.run_digest(db, out) == {"sent": 1, "failed": 0}
    assert len(out.sent) == 1 and out.sent[0]["To"] == "e1@x.com"
    body = out.sent[0].get_content()
    assert "A" in body and "B" in body and "C" not in body and "2 new" in out.sent[0]["Subject"]
    assert digest.run_digest(db, out) == {"sent": 0, "failed": 0} and len(out.sent) == 1        # nothing repeated
    note(db, emp1, "D")
    digest.run_digest(db, out)
    assert len(out.sent) == 2 and "D" in out.sent[1].get_content() and "A" not in out.sent[1].get_content()


def test_digest_skips_read_old_and_inactive(db, emp1, emp2, smtp_on):
    digest.set_pref(db, emp1, True)
    digest.set_pref(db, emp2, True)
    note(db, emp1, "read", read=True), note(db, emp1, "ancient", age_days=10), note(db, emp2, "x")
    emp2.is_active = False
    db.commit()
    out = Outbox()
    assert digest.run_digest(db, out) == {"sent": 0, "failed": 0} and out.sent == []


def test_failed_send_is_retried_not_lost(db, emp1, emp2, smtp_on):
    for u in (emp1, emp2):
        digest.set_pref(db, u, True)
        note(db, u, "alert for " + u.name)
    out = Outbox(fail_for={"e1@x.com"})
    assert digest.run_digest(db, out) == {"sent": 1, "failed": 1}           # one bad mailbox does not stop the other
    assert db.query(NotificationDelivery).count() == 1
    out.fail_for.clear()
    assert digest.run_digest(db, out) == {"sent": 1, "failed": 0}
    assert db.query(NotificationDelivery).count() == 2


def test_digest_caps_a_single_mail(db, emp1, smtp_on):
    digest.set_pref(db, emp1, True)
    for i in range(digest.MAX_PER_MAIL + 5):
        note(db, emp1, f"n{i}")
    out = Outbox()
    digest.run_digest(db, out)
    assert "and 5 more" in out.sent[0].get_content() and digest.run_digest(db, out)["sent"] == 0


def test_mail_headers_cannot_be_injected(db, emp1, smtp_on):
    digest.set_pref(db, emp1, True)
    note(db, emp1, "Bad\r\nBcc: attacker@evil.example")
    out = Outbox()
    digest.run_digest(db, out)
    assert out.sent[0]["Bcc"] is None and out.sent[0]["Subject"].startswith("SEO Smart Automation")


def test_smtp_transport_uses_starttls_and_login(monkeypatch, smtp_on):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout): calls.append(("connect", host, port, timeout))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): calls.append("starttls")
        def login(self, u, p): calls.append(("login", u))
        def send_message(self, m): calls.append("send")

    monkeypatch.setattr(digest.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtp_on, "smtp_user", "bot")
    monkeypatch.setattr(smtp_on, "smtp_password", "pw")
    digest._send(object())
    assert calls == [("connect", "mail.example.com", 587, 20), "starttls", ("login", "bot"), "send"]


# ------------------------------------------------------------------ whole-app security
def _operations():
    for path, ops in app.openapi()["paths"].items():
        for method, op in ops.items():
            yield method.upper(), path, bool(op.get("security"))


def test_every_api_route_requires_a_login():
    """Walks the real route table: anything under /api/v1 except login/refresh must reject anonymous and forged callers."""
    checked = 0
    for method, path, secured in _operations():
        if not path.startswith("/api/v1"):
            continue
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
        if path in ("/api/v1/auth/login", "/api/v1/auth/refresh"):
            assert not secured
            continue
        for headers in ({}, {"Authorization": "Bearer not.a.token"}):
            res = api.request(method, url, headers=headers, json={} if method in ("POST", "PUT", "PATCH") else None)
            assert res.status_code == 401, (method, path, res.status_code)
        checked += 1
    assert checked >= 60


def test_refresh_token_is_not_accepted_as_access_token(db, emp1):
    tokens = api.post("/api/v1/auth/login", json={"email": "e1@x.com", "password": PW}).json()
    res = api.get("/api/v1/reports", headers={"Authorization": "Bearer " + tokens["refresh_token"]})
    assert res.status_code == 401


def test_deactivated_user_loses_access_immediately(db, emp1):
    h = hdr("e1@x.com")
    assert api.get("/api/v1/reports", headers=h).status_code == 200
    emp1.is_active = False
    db.commit()
    assert api.get("/api/v1/reports", headers=h).status_code == 401


def test_errors_never_leak_internals(db, admin):
    h = hdr("admin@x.com")
    res = api.get("/api/v1/reports/not-a-uuid", headers=h)
    assert res.status_code == 422 and "Traceback" not in res.text
