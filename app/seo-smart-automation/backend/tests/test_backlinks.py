"""Phase 3: submission tracker, duplicate checks, verification, alerts, API."""
import threading
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.models import (
    BacklinkCheck, BacklinkSite, BacklinkSubmission, ClientSiteUsage, DuplicateOverride, Notification, User,
)
from app.db.session import SessionLocal
from app.main import app
from app.services import safe_fetcher
from app.services.backlinks import tracker, verifier
from tests.conftest import make_user
from tests.fakeweb import FakeWeb

TARGET = "https://client-a.com/services"
SITE = "https://best-directory.com"
PAGE = "https://best-directory.com/listing/client-a"
LINK = f'<a href="{TARGET}">Client A services</a>'


def page(body=LINK):
    return {"status": 200, "body": f"<html><body><h1>Listing</h1>{body}</body></html>"}


def make(db, user, client, **kw):
    args = dict(client_id=client.id, site_url=SITE, target_url=TARGET, anchor_text="Client A services")
    args.update(kw)
    return tracker.create_submission(db, user, **args)


def submitted(db, user, client, referring=PAGE, **kw):
    s = make(db, user, client, **kw)
    tracker.change_status(db, user, s.id, "submitted", referring_url=referring)
    return s


@pytest.fixture
def web(monkeypatch):
    w = FakeWeb({PAGE: page(), TARGET: {"status": 200, "body": "<html>ok</html>"}})
    monkeypatch.setattr(safe_fetcher, "fetch", w)
    monkeypatch.setattr(get_settings(), "crawl_delay_seconds", 0)
    return w


# ============================================================ tracker + duplicates
def test_create_registers_site_and_claims_it_for_the_client(db, emp1, client_a):
    s = make(db, emp1, client_a, submission_url=SITE + "/submit/")
    assert s.status == "pending" and s.assigned_to == emp1.id and s.created_by == emp1.id
    assert db.scalar(select(BacklinkSite.normalized_domain)) == "best-directory.com"
    assert db.scalar(select(func.count()).select_from(ClientSiteUsage)) == 1
    assert s.usage_id and s.submission_page_id


def test_same_client_same_domain_is_blocked_with_history(db, emp1, client_a):
    make(db, emp1, client_a)
    with pytest.raises(tracker.DuplicateSubmission) as e:
        make(db, emp1, client_a, site_url="https://www.Best-Directory.com/other", target_url="https://client-a.com/x")
    assert e.value.kind == "same_domain"
    assert any(h["event"] == "submission" for h in e.value.info.history)


def test_duplicate_kinds_are_specific(db, emp1, client_a):
    make(db, emp1, client_a, submission_url=SITE + "/submit")
    with pytest.raises(tracker.DuplicateSubmission) as e:   # same target + same submission page
        make(db, emp1, client_a, submission_url=SITE + "/submit/")
    assert e.value.kind == "same_target_and_submission"
    with pytest.raises(tracker.DuplicateSubmission) as e:   # other target, same submission page
        make(db, emp1, client_a, submission_url=SITE + "/submit", target_url="https://client-a.com/other")
    assert e.value.kind == "same_submission_url"


def test_other_client_may_reuse_the_site_and_never_sees_names(db, emp1, emp2, client_a, client_b):
    make(db, emp1, client_a)
    s2 = make(db, emp2, client_b, target_url="https://client-b.com/")
    assert s2.status == "pending"
    with pytest.raises(tracker.DuplicateSubmission) as e:    # emp2 tries again for client B
        make(db, emp2, client_b, target_url="https://client-b.com/two")
    labels = {h["client"] for h in e.value.info.history if h.get("client")}
    assert "Client A" not in labels and "another client" in labels


def test_employee_cannot_override_admin_can_and_it_is_recorded(db, admin, emp1, client_a):
    make(db, emp1, client_a)
    with pytest.raises(PermissionError):
        make(db, emp1, client_a, target_url="https://client-a.com/2", override_reason="please let me do this one")
    s = make(db, admin, client_a, target_url="https://client-a.com/2",
             override_reason="Client paid for a second premium listing")
    ov = db.scalar(select(DuplicateOverride))
    assert ov.admin_name == "Alice Admin" and ov.reason.startswith("Client paid") and ov.scope == "client"
    assert s.usage_id != db.scalar(select(BacklinkSubmission.usage_id).where(BacklinkSubmission.id != s.id))
    with pytest.raises(tracker.DuplicateSubmission):          # the override was single-use
        make(db, admin, client_a, target_url="https://client-a.com/3")


def test_override_needs_a_real_reason_and_leaves_no_half_state(db, admin, emp1, client_a):
    make(db, emp1, client_a)
    with pytest.raises(ValueError):
        make(db, admin, client_a, target_url="https://client-a.com/2", override_reason="short")
    assert db.scalar(select(func.count()).select_from(BacklinkSubmission)) == 1
    assert db.scalar(select(func.count()).select_from(DuplicateOverride)) == 0


def test_failed_submission_frees_the_site_for_a_retry(db, emp1, client_a):
    s = make(db, emp1, client_a)
    tracker.change_status(db, emp1, s.id, "failed")
    again = make(db, emp1, client_a)
    assert again.usage_id == s.usage_id and again.id != s.id
    with pytest.raises(ValueError):                           # old one cannot be reopened: slot is taken
        tracker.change_status(db, emp1, s.id, "pending")


def test_submission_url_belonging_to_another_domain_is_refused(db, emp1, client_a):
    make(db, emp1, client_a, submission_url=SITE + "/submit")
    with pytest.raises(ValueError):
        make(db, emp1, client_a, site_url="https://other-site.org", submission_url=SITE + "/submit")


def test_unusable_site_is_refused(db, emp1, client_a):
    make(db, emp1, client_a, site_url="https://bad-site.com")
    db.execute(BacklinkSite.__table__.update().where(BacklinkSite.normalized_domain == "bad-site.com")
               .values(status="rejected"))
    db.commit()
    with pytest.raises(ValueError, match="cannot be used"):
        make(db, emp1, client_a, site_url="https://bad-site.com", target_url="https://client-a.com/9")


def test_unassigned_employee_is_refused(db, emp1, emp2, client_a):
    with pytest.raises(PermissionError):
        make(db, emp2, client_a)
    s = make(db, emp1, client_a)
    with pytest.raises(PermissionError):
        tracker.change_status(db, emp2, s.id, "in_progress")


def test_live_and_lost_cannot_be_set_by_hand(db, emp1, client_a):
    s = submitted(db, emp1, client_a)
    for st in ("live", "lost"):
        with pytest.raises(ValueError, match="only by verification"):
            tracker.change_status(db, emp1, s.id, st)
    with pytest.raises(ValueError):
        tracker.change_status(db, emp1, s.id, "in_progress")      # no going backwards


def test_database_refuses_live_without_verification(db, emp1, client_a):
    s = make(db, emp1, client_a)
    s.status = "live"
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_database_refuses_two_active_submissions_on_one_usage(db, emp1, client_a):
    s = make(db, emp1, client_a)
    db.add(BacklinkSubmission(client_id=client_a.id, site_id=s.site_id, usage_id=s.usage_id, status="pending"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_concurrent_creates_for_one_client_and_site_allow_exactly_one(db, emp1, client_a):
    barrier, results = threading.Barrier(8), []

    def worker(i):
        barrier.wait()
        with SessionLocal() as s:
            me = s.get(User, emp1.id)
            try:
                tracker.create_submission(s, me, client_id=client_a.id, site_url=SITE,
                                          target_url=f"https://client-a.com/p{i}")
                results.append("ok")
            except tracker.DuplicateSubmission:
                results.append("dup")
            except Exception as exc:  # noqa: BLE001
                results.append(repr(exc))

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert sorted(results) == ["dup"] * 7 + ["ok"], results
    assert db.scalar(select(func.count()).select_from(BacklinkSubmission)) == 1


# ============================================================ verification
def verify(db, s, **kw):
    db.refresh(s)
    return verifier.verify_submission(db, s, **kw)


def test_submitted_is_not_live_until_the_link_is_really_found(db, emp1, client_a, web):
    s = submitted(db, emp1, client_a)
    web.pages[PAGE] = page("<p>no link here</p>")
    row = verify(db, s)
    assert row.outcome == "link_removed" and s.status == "submitted" and s.verified_at is None
    web.pages[PAGE] = page()
    row = verify(db, s)
    assert row.outcome == "ok" and s.status == "live" and s.verified_at is not None
    assert (s.is_dofollow, s.found_anchor, s.last_http_status, s.target_http_status) == (True, "Client A services", 200, 200)
    kinds = [n.kind for n in db.scalars(select(Notification))]
    assert kinds == ["live"]


def test_lost_needs_consecutive_failures_and_alerts_the_assignee(db, emp1, emp2, client_a, web):
    s = submitted(db, emp1, client_a)
    s.assigned_to = emp2.id          # the responsible employee is not the creator
    db.commit()
    verify(db, s)
    web.pages[PAGE] = page("<p>removed</p>")
    verify(db, s)
    assert s.status == "live" and s.failed_checks == 1          # one miss is not enough
    assert not [n for n in db.scalars(select(Notification)) if n.kind == "lost"]
    verify(db, s)
    assert s.status == "lost" and s.failed_checks == 2
    lost = [n for n in db.scalars(select(Notification)) if n.kind == "lost"]
    assert len(lost) == 1 and lost[0].user_id == emp2.id and "no longer on it" in lost[0].message
    verify(db, s)                                                # still lost: no second alert
    assert len([n for n in db.scalars(select(Notification)) if n.kind == "lost"]) == 1


def test_a_transient_failure_does_not_lose_a_backlink(db, emp1, client_a, web):
    s = submitted(db, emp1, client_a)
    verify(db, s)
    web.pages[PAGE] = {"status": 503, "body": "down"}
    assert verify(db, s).outcome == "server_error" and s.status == "live"
    web.pages[PAGE] = page()
    verify(db, s)
    assert s.status == "live" and s.failed_checks == 0


@pytest.mark.parametrize("entry,outcome", [
    ({"status": 404, "body": "gone"}, "page_gone"),
    ({"status": 410, "body": "gone"}, "page_gone"),
    ({"status": 500, "body": "boom"}, "server_error"),
    ({"status": 403, "body": "blocked"}, "inaccessible"),
    ({"exc": httpx.ConnectTimeout("slow")}, "inaccessible"),
    ({"exc": safe_fetcher.UnsafeURLError("private address")}, "inaccessible"),
])
def test_failure_outcomes_are_classified(db, emp1, client_a, web, entry, outcome):
    s = submitted(db, emp1, client_a)
    verify(db, s)
    web.pages[PAGE] = entry
    assert verify(db, s).outcome == outcome


def test_lost_backlink_that_returns_is_recovered(db, emp1, client_a, web):
    s = submitted(db, emp1, client_a)
    verify(db, s)
    web.pages[PAGE] = {"status": 404}
    verify(db, s), verify(db, s)
    assert s.status == "lost"
    web.pages[PAGE] = page()
    verify(db, s)
    assert s.status == "live" and s.failed_checks == 0
    assert "recovered" in [n.kind for n in db.scalars(select(Notification))]


def test_nofollow_and_anchor_are_recorded_and_changes_alert(db, emp1, client_a, web):
    s = submitted(db, emp1, client_a)
    verify(db, s)
    assert s.is_dofollow is True
    web.pages[PAGE] = page(f'<a rel="nofollow noopener" href="{TARGET}">Click here</a>')
    verify(db, s)
    assert s.is_dofollow is False and s.found_anchor == "Click here"
    changed = [n for n in db.scalars(select(Notification)) if n.kind == "changed"]
    assert any("nofollow" in n.title for n in changed) and any("anchor" in n.title.lower() for n in changed)


@pytest.mark.parametrize("rel,expected", [("ugc", False), ("sponsored", False), ("noopener", True)])
def test_rel_values(rel, expected):
    html = f'<a href="{TARGET}" rel="{rel}">x</a>'
    assert verifier.find_link(html, PAGE, TARGET)["dofollow"] is expected


def test_find_link_matching_rules():
    f = verifier.find_link
    assert f(f'<a href="/x">a</a><a href="https://www.client-a.com/services/?utm_source=z#top">b</a>', PAGE, TARGET)["anchor"] == "b"
    assert f('<a href="https://client-a.com/other">a</a>', PAGE, TARGET) is None
    assert f('<a href="javascript:void(0)">a</a><a href="mailto:a@b.com">b</a>', PAGE, TARGET) is None
    assert f('<meta name="robots" content="noindex, nofollow">' + LINK, PAGE, TARGET)["dofollow"] is False
    assert f(f'<a rel="nofollow" href="{TARGET}">a</a><a href="{TARGET}">b</a>', PAGE, TARGET)["dofollow"] is True
    assert f(f'<a href="{TARGET}"><img src="l.png" alt="Logo"></a>', PAGE, TARGET)["anchor"] == "[image: Logo]"


def test_broken_destination_alert_even_though_link_exists(db, emp1, client_a, web):
    s = submitted(db, emp1, client_a)
    web.pages[TARGET] = {"status": 404, "body": "gone"}
    row = verify(db, s)
    assert row.outcome == "ok" and s.status == "live" and s.target_http_status == 404
    n = [n for n in db.scalars(select(Notification)) if n.kind == "broken_destination"]
    assert len(n) == 1 and TARGET in n[0].message
    verify(db, s)
    assert len([n for n in db.scalars(select(Notification)) if n.kind == "broken_destination"]) == 1  # quiet period


def test_redirect_change_is_detected(db, emp1, client_a, web):
    s = submitted(db, emp1, client_a)
    verify(db, s)
    assert s.last_final_url == PAGE
    web.pages[PAGE] = {"status": 301, "location": "https://best-directory.com/moved"}
    web.pages["https://best-directory.com/moved"] = page()
    row = verify(db, s)
    assert row.outcome == "ok" and "redirect_changed" in row.detail["events"]
    assert s.last_final_url == "https://best-directory.com/moved"
    assert any(n.kind == "changed" and "redirect" in n.title.lower() for n in db.scalars(select(Notification)))


def test_oversized_page_without_link_is_inconclusive_not_lost(db, emp1, client_a, monkeypatch):
    big = FakeWeb({PAGE: page(), TARGET: {"body": "ok"}})
    monkeypatch.setattr(safe_fetcher, "fetch", big)
    s = submitted(db, emp1, client_a)
    verify(db, s)
    real = FakeWeb({PAGE: page("<p>x</p>"), TARGET: {"body": "ok"}})

    def truncated(url, **kw):
        r = real(url, **kw)
        r.truncated = True
        return r
    monkeypatch.setattr(safe_fetcher, "fetch", truncated)
    for _ in range(3):
        assert verify(db, s).outcome == "inconclusive"
    assert s.status == "live" and s.failed_checks == 0


def test_missing_referring_url_means_nothing_is_claimed(db, emp1, client_a, web):
    s = submitted(db, emp1, client_a, referring=None)
    row = verify(db, s)
    assert row.outcome == "no_referring_url" and s.status == "submitted" and web.requests == []


def test_only_submitted_live_lost_can_be_verified(db, emp1, client_a, web):
    s = make(db, emp1, client_a)
    with pytest.raises(ValueError):
        verifier.verify_submission(db, s)


def test_every_check_is_kept_as_history(db, emp1, client_a, web):
    s = submitted(db, emp1, client_a)
    verify(db, s), verify(db, s)
    rows = db.scalars(select(BacklinkCheck).where(BacklinkCheck.submission_id == s.id).order_by(BacklinkCheck.checked_at)).all()
    assert [(r.status_before, r.status_after) for r in rows] == [("submitted", "live"), ("live", "live")]


def test_verify_due_only_checks_what_is_due(db, emp1, client_a, client_b, emp2, web):
    a = submitted(db, emp1, client_a)
    b = make(db, emp1, client_a, site_url="https://other-dir.com")      # pending: never checked
    fresh = submitted(db, emp2, client_b, target_url="https://client-b.com/", referring=PAGE)
    fresh.last_checked_at = datetime.now(timezone.utc)
    db.commit()
    web.pages["https://client-b.com/"] = {"body": "ok"}
    out = verifier.verify_due(db)
    assert out["checked"] == 1 and out["became_live"] == 1 and out["outcomes"] == {"ok": 1}
    db.refresh(a), db.refresh(b)
    assert a.status == "live" and b.status == "pending"
    assert verifier.verify_due(db)["checked"] == 0                        # nothing due now
    assert verifier.verify_due(db, min_age_hours=0)["checked"] == 2       # forced run: a and fresh


def test_one_crashing_check_does_not_stop_the_run(db, emp1, emp2, client_a, client_b, web, monkeypatch):
    submitted(db, emp1, client_a)
    submitted(db, emp2, client_b, target_url="https://client-b.com/", referring="https://best-directory.com/b")
    web.pages["https://best-directory.com/b"] = page('<a href="https://client-b.com/">b</a>')
    web.pages["https://client-b.com/"] = {"body": "ok"}
    real = verifier.inspect_backlink

    def flaky(ref, tgt, cache=None):
        if ref.endswith("/b"):
            raise RuntimeError("boom")
        return real(ref, tgt, cache)
    monkeypatch.setattr(verifier, "inspect_backlink", flaky)
    out = verifier.verify_due(db)
    assert out["errors"] == 1 and out["checked"] == 1 and out["became_live"] == 1


def test_alert_goes_to_admins_when_nobody_is_responsible(db, admin, emp1, client_a, web):
    s = submitted(db, emp1, client_a)
    s.assigned_to, s.created_by = None, None
    db.commit()
    verify(db, s)
    assert [n.user_id for n in db.scalars(select(Notification))] == [admin.id]


# ============================================================ API
api = TestClient(app)
PW = "correct-horse-battery"


def hdr(email):
    return {"Authorization": "Bearer " + api.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]}


def body(client, **kw):
    return {"client_id": str(client.id), "site_url": SITE, "target_url": TARGET, **kw}


def test_api_create_list_and_access_control(db, admin, emp1, emp2, client_a, client_b):
    r = api.post("/api/v1/backlinks", json=body(client_a), headers=hdr("e1@x.com"))
    assert r.status_code == 201 and r.json()["status"] == "pending" and r.json()["site_domain"] == "best-directory.com"
    assert api.post("/api/v1/backlinks", json=body(client_a), headers=hdr("e2@x.com")).status_code == 403
    mine = api.get("/api/v1/backlinks", headers=hdr("e1@x.com")).json()
    assert mine["counts"]["pending"] == 1 and len(mine["items"]) == 1
    assert api.get("/api/v1/backlinks", headers=hdr("e2@x.com")).json()["items"] == []
    assert api.get(f"/api/v1/backlinks/{r.json()['id']}", headers=hdr("e2@x.com")).status_code == 403
    assert len(api.get("/api/v1/backlinks?q=best-dir", headers=hdr("admin@x.com")).json()["items"]) == 1
    assert api.get("/api/v1/backlinks?status=bogus", headers=hdr("admin@x.com")).status_code == 422


def test_api_duplicate_returns_409_with_history_and_override_works_for_admin_only(db, admin, emp1, client_a):
    api.post("/api/v1/backlinks", json=body(client_a), headers=hdr("e1@x.com"))
    r = api.post("/api/v1/backlinks", json=body(client_a, target_url="https://client-a.com/2"), headers=hdr("e1@x.com"))
    d = r.json()["detail"]
    assert r.status_code == 409 and d["code"] == "duplicate" and d["can_override"] is False and d["history"]
    r = api.post("/api/v1/backlinks", json=body(client_a, target_url="https://client-a.com/2",
                                                override_reason="Employee tries to bypass the rule"), headers=hdr("e1@x.com"))
    assert r.status_code == 403
    r = api.post("/api/v1/backlinks", json=body(client_a, target_url="https://client-a.com/2"), headers=hdr("admin@x.com"))
    assert r.status_code == 409 and r.json()["detail"]["can_override"] is True
    r = api.post("/api/v1/backlinks", json=body(client_a, target_url="https://client-a.com/2",
                                                override_reason="Client approved a second listing"), headers=hdr("admin@x.com"))
    assert r.status_code == 201


def test_api_status_flow_and_verify_endpoint(db, emp1, client_a, web):
    h = hdr("e1@x.com")
    sid = api.post("/api/v1/backlinks", json=body(client_a), headers=h).json()["id"]
    assert api.post(f"/api/v1/backlinks/{sid}/status", json={"status": "live"}, headers=h).status_code == 422
    r = api.post(f"/api/v1/backlinks/{sid}/status", json={"status": "submitted", "referring_url": PAGE}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "submitted" and r.json()["submitted_at"]
    r = api.post(f"/api/v1/backlinks/{sid}/verify", headers=h)
    d = r.json()
    assert r.status_code == 200 and d["status"] == "live" and d["checks"][0]["outcome"] == "ok" and d["is_dofollow"] is True
    assert api.patch(f"/api/v1/backlinks/{sid}", json={"notes": "checked"}, headers=h).json()["notes"] == "checked"
    assert api.post(f"/api/v1/backlinks/{sid}/verify", headers=hdr("e1@x.com")).status_code == 200


def test_api_verify_due_is_for_managers_and_notifications_flow(db, manager, emp1, client_a, web):
    h = hdr("e1@x.com")
    sid = api.post("/api/v1/backlinks", json=body(client_a), headers=h).json()["id"]
    api.post(f"/api/v1/backlinks/{sid}/status", json={"status": "submitted", "referring_url": PAGE}, headers=h)
    assert api.post("/api/v1/backlinks/verify-due", headers=h).status_code == 403
    out = api.post("/api/v1/backlinks/verify-due", headers=hdr("manager@x.com")).json()
    assert out["checked"] == 1 and out["became_live"] == 1
    n = api.get("/api/v1/notifications", headers=h).json()
    assert n["unread"] == 1 and n["items"][0]["kind"] == "live"
    assert api.get("/api/v1/notifications", headers=hdr("manager@x.com")).json()["items"] == []   # not theirs
    assert api.post("/api/v1/notifications/read", json={}, headers=h).json()["marked"] == 1
    assert api.get("/api/v1/notifications", headers=h).json()["unread"] == 0


def test_api_validation(db, emp1, client_a):
    h = hdr("e1@x.com")
    assert api.post("/api/v1/backlinks", json=body(client_a, site_url="not a url"), headers=h).status_code == 422
    assert api.post("/api/v1/backlinks", json=body(client_a, backlink_type="bogus"), headers=h).status_code == 422
    assert api.post("/api/v1/backlinks", json=body(client_a, target_url="ftp://x.com"), headers=h).status_code == 422
    assert api.get("/api/v1/backlinks/meta", headers=h).json()["types"]
    assert api.get("/api/v1/backlinks", headers={}).status_code == 401
