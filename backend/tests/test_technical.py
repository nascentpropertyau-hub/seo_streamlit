"""Technical scans end to end: stored findings, new/fixed tracking, alerts, access control, scheduler, API."""
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.models import Notification, TechFinding, TechScan, Website
from app.main import app
from app.services.technical import scanner
from tests.fakeweb import FakeWeb, html
from tests.test_technical_checks import H, site

api = TestClient(app)
PW = "correct-horse-battery"


def hdr(email):
    return {"Authorization": "Bearer " + api.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]}


@pytest.fixture
def web_a(db, client_a):
    w = Website(client_id=client_a.id, url=f"{H}/", normalized_domain="example.com")
    db.add(w)
    db.commit()
    return w


def run(db, web, website, user=None):
    scan = scanner.create_scan(db, user, website.id)
    scanner.execute_scan(scan.id, fetch=web, sleep=lambda s: None)
    db.expire_all()
    return db.get(TechScan, scan.id)


@pytest.fixture(autouse=True)
def _no_delay(monkeypatch):
    monkeypatch.setattr(get_settings(), "crawl_delay_seconds", 0.0)


def notes(db, user):
    db.expire_all()
    return list(db.query(Notification).filter(Notification.user_id == user.id, Notification.kind == "tech_issue"))


# ------------------------------------------------------------------ scan lifecycle
def test_first_scan_stores_findings_without_alerts(db, emp1, web_a):
    s = run(db, site({f"{H}/sitemap.xml": {"status": 404}}), web_a, emp1)
    assert s.status == "completed" and s.started_by == emp1.id and s.finished_at is not None
    sm = s.summary
    assert sm["errors"] == 1 and sm["first_scan"] is True and sm["new"] == 0 and sm["fixed"] == 0
    assert sm["areas"] == {"site": "skipped", "robots": "ok", "sitemap": "error", "redirects": "ok", "canonical": "ok"}
    assert sm["facts"]["requests"] > 5
    rows = db.query(TechFinding).filter_by(scan_id=s.id).all()
    assert [(r.code, r.is_new) for r in rows] == [("sitemap_not_found", False)]
    assert notes(db, emp1) == []


def test_new_error_alerts_assigned_employee_once(db, emp1, emp2, web_a):
    run(db, site(), web_a, emp1)
    broken = site({"http://example.com/": {"body": html()}})                 # http no longer redirects to https
    s2 = run(db, broken, web_a, emp1)
    assert s2.summary["new_errors"] == 2 and s2.summary["new"] == 2
    got = notes(db, emp1)
    assert len(got) == 1 and "2 new technical errors on example.com" in got[0].title
    assert "plain http" in got[0].message and notes(db, emp2) == []           # emp2 is not assigned to the client
    s3 = run(db, broken, web_a, emp1)                                         # same problems: still there, not new
    assert s3.summary["new"] == 0 and s3.summary["errors"] == 2 and len(notes(db, emp1)) == 1
    assert all(not f.is_new for f in db.query(TechFinding).filter_by(scan_id=s3.id))


def test_fixed_problems_are_counted_and_warnings_do_not_alert(db, emp1, web_a):
    run(db, site({"http://example.com/": {"body": html()}}), web_a, emp1)
    s2 = run(db, site(), web_a, emp1)
    assert s2.summary["fixed"] == 2 and s2.summary["errors"] == 0 and notes(db, emp1) == []
    s3 = run(db, site({f"{H}/seo-check-" + "x": {}}), web_a, emp1)           # no change
    assert s3.summary["new"] == 0


def test_new_warning_is_marked_new_but_does_not_alert(db, emp1, web_a):
    run(db, site(), web_a, emp1)
    s = run(db, site({"http://example.com/": {"status": 302, "location": f"{H}/"}}), web_a, emp1)
    assert s.summary["new"] == 1 and s.summary["new_errors"] == 0 and notes(db, emp1) == []


def test_alert_goes_to_admins_when_nobody_is_assigned(db, admin, emp1, web_a):
    from app.db.models import ClientAssignment
    db.query(ClientAssignment).delete()
    db.commit()
    run(db, site(), web_a, admin)
    run(db, site({"http://example.com/": {"body": html()}}), web_a, admin)
    assert len(notes(db, admin)) == 1 and notes(db, emp1) == []


def test_site_down_is_a_completed_scan_with_an_error(db, emp1, web_a):
    run(db, site(), web_a, emp1)

    def down(url, **kw):
        raise httpx.ConnectError("refused")
    s = run(db, down, web_a, emp1)
    assert s.status == "completed" and s.summary["areas"]["site"] == "error" and s.summary["areas"]["robots"] == "skipped"
    assert s.summary["new_errors"] == 1 and "cannot be reached" in notes(db, emp1)[0].message


def test_crashing_scan_is_marked_failed_without_leaking_details(db, emp1, web_a):
    def boom(url, **kw):
        raise RuntimeError("secret internal path /srv/x")
    s = run(db, boom, web_a, emp1)
    assert s.status == "failed" and s.error == "The scan crashed: RuntimeError" and "secret" not in s.error
    assert db.query(TechFinding).filter_by(scan_id=s.id).count() == 0
    assert run(db, site(), web_a, emp1).status == "completed"                  # a later scan works


def test_only_one_active_scan_and_stale_scans_are_released(db, emp1, web_a):
    first = scanner.create_scan(db, emp1, web_a.id)
    with pytest.raises(ValueError, match="already running"):
        scanner.create_scan(db, emp1, web_a.id)
    first.created_at = datetime.now(timezone.utc) - timedelta(minutes=45)
    db.commit()
    second = scanner.create_scan(db, emp1, web_a.id)
    db.refresh(first)
    assert first.status == "failed" and "did not finish" in first.error and second.status == "queued"


def test_executing_twice_does_nothing(db, emp1, web_a):
    s = run(db, site(), web_a, emp1)
    before = s.finished_at
    scanner.execute_scan(s.id, fetch=site())
    db.expire_all()
    assert db.get(TechScan, s.id).finished_at == before


def test_findings_are_deduplicated_per_scan(db, emp1, web_a):
    urls = (f"{H}/", f"{H}/a", f"{H}/a", f"{H}/a")
    s = run(db, site(urls=urls), web_a, emp1)
    fps = [f.fingerprint for f in db.query(TechFinding).filter_by(scan_id=s.id)]
    assert len(fps) == len(set(fps))


def test_access_control_in_service(db, emp1, emp2, web_a):
    with pytest.raises(PermissionError):
        scanner.create_scan(db, emp2, web_a.id)
    with pytest.raises(PermissionError):
        scanner.website_view(db, emp2, web_a.id)
    with pytest.raises(LookupError):
        scanner.create_scan(db, emp1, uuid.UUID(int=0))


# ------------------------------------------------------------------ views
def test_website_view_lists_findings_by_severity_with_resolved_and_history(db, emp1, web_a):
    run(db, site({"http://example.com/": {"body": html()}, f"{H}/robots.txt": {"body": "User-agent: *\nDisallow:\n", "ctype": "text/plain"}}), web_a, emp1)
    run(db, site({f"{H}/robots.txt": {"body": "User-agent: *\nDisallow:\n", "ctype": "text/plain"}, f"{H}/a": {"body": html(canon="https://other.org/")}}), web_a, emp1)
    v = scanner.website_view(db, emp1, web_a.id)
    sev = [f["severity"] for f in v["findings"]]
    assert sev == sorted(sev, key={"error": 0, "warning": 1, "recommendation": 2}.get)
    assert {f["code"] for f in v["findings"]} == {"robots_no_sitemap", "canonical_other_domain"}
    assert {f["code"] for f in v["resolved"]} == {"http_not_redirected", "variants_not_consolidated"}
    assert [h["errors"] for h in v["history"]] == [2, 0] and v["active_scan"] is None and v["latest"]["summary"]["fixed"] == 2
    assert v["website"]["domain"] == "example.com"


def test_view_before_any_scan(db, emp1, web_a):
    v = scanner.website_view(db, emp1, web_a.id)
    assert v["latest"] is None and v["findings"] == [] and v["history"] == []


def test_overview_is_scoped_to_assigned_clients(db, emp1, emp2, manager, client_a, web_a):
    from app.db.models import Client
    other = Client(name="Other")
    db.add(other)
    db.commit()
    db.add(Website(client_id=other.id, url="https://other.com/", normalized_domain="other.com"))
    db.commit()
    run(db, site(), web_a, emp1)
    mine = scanner.overview(db, emp1)
    assert [r["domain"] for r in mine] == ["example.com"] and mine[0]["errors"] == 0 and mine[0]["areas"]["robots"] == "ok"
    assert scanner.overview(db, emp2) == []
    allsites = {r["domain"]: r for r in scanner.overview(db, manager)}
    assert set(allsites) == {"example.com", "other.com"} and allsites["other.com"]["errors"] is None


# ------------------------------------------------------------------ scheduler
def test_scheduler_scans_only_due_real_websites(db, emp1, client_a, web_a, monkeypatch):
    s = get_settings()
    demo = Website(client_id=client_a.id, url="https://demo.example.net/", normalized_domain="demo.example.net", is_demo=True)
    fresh = Website(client_id=client_a.id, url="https://fresh.example.org/", normalized_domain="fresh.example.org")
    db.add_all([demo, fresh])
    db.commit()
    monkeypatch.setattr(s, "tech_scan_hours", 0)
    assert scanner.run_due_scans(db)["skipped"].startswith("scheduled technical scans are off")
    monkeypatch.setattr(s, "tech_scan_hours", 24)
    monkeypatch.setattr(scanner, "safe_fetch", site())
    db.add(TechScan(website_id=fresh.id, client_id=client_a.id, status="completed", created_at=datetime.now(timezone.utc) - timedelta(hours=2)))
    db.commit()
    assert scanner.run_due_scans(db)["scans"] == 1                          # only web_a: demo skipped, fresh scanned 2h ago
    assert db.query(TechScan).filter_by(website_id=web_a.id, status="completed").count() == 1
    assert db.query(TechScan).filter_by(website_id=demo.id).count() == 0
    assert scanner.run_due_scans(db)["scans"] == 0                          # nothing is due any more
    db.query(TechScan).filter_by(website_id=web_a.id).update({"created_at": datetime.now(timezone.utc) - timedelta(hours=25)})
    db.commit()
    assert scanner.run_due_scans(db)["scans"] == 1


# ------------------------------------------------------------------ HTTP API
@pytest.fixture
def sync_launch(monkeypatch):
    web = {"w": site()}
    monkeypatch.setattr(scanner, "launch_scan", lambda sid: scanner.execute_scan(sid, fetch=web["w"], sleep=lambda s: None))
    return web


def test_api_flow_and_access_control(db, emp1, emp2, manager, web_a, sync_launch):
    h, h2, hm = hdr("e1@x.com"), hdr("e2@x.com"), hdr("manager@x.com")
    base = f"/api/v1/websites/{web_a.id}/technical"
    assert api.get(base).status_code == 401
    assert api.get(base, headers=h2).status_code == 403
    assert api.post(base + "/scans", headers=h2).status_code == 403
    assert api.get(f"/api/v1/websites/00000000-0000-0000-0000-000000000000/technical", headers=h).status_code == 404
    r = api.post(base + "/scans", headers=h)
    assert r.status_code == 202 and r.json()["website_id"] == str(web_a.id)
    sid = r.json()["id"]
    st = api.get(f"/api/v1/technical/scans/{sid}", headers=h).json()
    assert st["status"] == "completed" and st["summary"]["errors"] == 0
    assert api.get(f"/api/v1/technical/scans/{sid}", headers=h2).status_code == 403
    assert api.get(f"/api/v1/technical/scans/{sid}", headers=hm).status_code == 200            # managers see every client
    sync_launch["w"] = site({"http://example.com/": {"body": html()}})
    api.post(base + "/scans", headers=h)
    v = api.get(base, headers=h).json()
    assert [f["code"] for f in v["findings"]][0] in ("http_not_redirected", "variants_not_consolidated") and v["latest"]["summary"]["new_errors"] == 2
    assert all(f["is_new"] for f in v["findings"])
    o = api.get("/api/v1/technical/overview", headers=h).json()
    assert o[0]["errors"] == 2 and o[0]["new_errors"] == 2 and api.get("/api/v1/technical/overview", headers=h2).json() == []


def test_api_rejects_a_second_active_scan(db, emp1, web_a, monkeypatch):
    monkeypatch.setattr(scanner, "launch_scan", lambda sid: None)                               # stays queued
    h = hdr("e1@x.com")
    url = f"/api/v1/websites/{web_a.id}/technical/scans"
    assert api.post(url, headers=h).status_code == 202
    r = api.post(url, headers=h)
    assert r.status_code == 409 and "already running" in r.json()["detail"]
    v = api.get(f"/api/v1/websites/{web_a.id}/technical", headers=h).json()
    assert v["active_scan"]["status"] == "queued" and v["latest"] is None


def test_api_reports_a_failed_scan(db, emp1, web_a, monkeypatch):
    def boom(url, **kw):
        raise RuntimeError("x")
    monkeypatch.setattr(scanner, "launch_scan", lambda sid: scanner.execute_scan(sid, fetch=boom, sleep=lambda s: None))
    h = hdr("e1@x.com")
    api.post(f"/api/v1/websites/{web_a.id}/technical/scans", headers=h)
    v = api.get(f"/api/v1/websites/{web_a.id}/technical", headers=h).json()
    assert v["last_failed"]["error"] == "The scan crashed: RuntimeError" and v["latest"] is None


# ------------------------------------------------------------------ "fixed" only when it was really re-checked
def test_problems_that_were_not_looked_at_are_not_called_fixed(db, emp1, web_a):
    first = site({f"{H}/gone": {"status": 404}, f"{H}/a": {"body": html(canon="https://other.org/a")}},
                 urls=(f"{H}/", f"{H}/a", f"{H}/gone"))
    s1 = run(db, first, web_a, emp1)
    assert {"sitemap_url_not_found", "canonical_other_domain"} <= {f.code for f in db.query(TechFinding).filter_by(scan_id=s1.id)}
    s2 = run(db, site({f"{H}/sitemap.xml": {"status": 404}}), web_a, emp1)         # sitemap unreadable: no pages sampled
    sm = s2.summary
    assert sm["fixed"] == 0 and sm["not_rechecked"] == 2 and sm["errors"] == 1
    v = scanner.website_view(db, emp1, web_a.id)
    assert v["resolved"] == []                                                      # not shown as fixed either
    s3 = run(db, site(), web_a, emp1)                                               # sitemap healthy again, problems really gone
    assert s3.summary["fixed"] == 1 and s3.summary["not_rechecked"] == 0            # only the sitemap error from scan 2


def test_url_problem_is_fixed_when_that_url_was_checked_again(db, emp1, web_a):
    run(db, site({f"{H}/gone": {"status": 404}}, urls=(f"{H}/", f"{H}/a", f"{H}/gone")), web_a, emp1)
    s2 = run(db, site({f"{H}/gone": {"body": html(canon=f"{H}/gone")}}, urls=(f"{H}/", f"{H}/a", f"{H}/gone")), web_a, emp1)
    assert s2.summary["fixed"] == 1 and s2.summary["not_rechecked"] == 0
    assert [f["code"] for f in scanner.website_view(db, emp1, web_a.id)["resolved"]] == ["sitemap_url_not_found"]


def test_url_that_dropped_out_of_the_sample_is_not_called_fixed(db, emp1, web_a):
    urls = [f"{H}/p{i}" for i in range(40)]
    pages = {f"{H}/p{i}": {"body": html(canon=f"{H}/p{i}")} for i in range(40)}
    run(db, site({**pages, f"{H}/p0": {"status": 404}}, urls=urls), web_a, emp1)
    s2 = run(db, site(pages, urls=urls[1:]), web_a, emp1)                           # p0 removed from the sitemap
    assert s2.summary["fixed"] == 0 and s2.summary["not_rechecked"] == 1


def test_site_down_does_not_fix_anything_and_recovery_fixes_the_outage(db, emp1, web_a):
    run(db, site({f"{H}/gone": {"status": 404}}, urls=(f"{H}/", f"{H}/gone")), web_a, emp1)

    def down(url, **kw):
        raise httpx.ConnectError("refused")
    s2 = run(db, down, web_a, emp1)
    assert s2.summary["fixed"] == 0 and s2.summary["not_rechecked"] == 1
    s3 = run(db, site(), web_a, emp1)
    assert s3.summary["fixed"] == 1 and s3.summary["not_rechecked"] == 0            # outage resolved; the 404 was not re-seen in scan 2


def test_unreadable_sitemap_does_not_mark_sitemap_level_problems_fixed(db, emp1, web_a):
    run(db, site(urls=(f"{H}/", f"{H}/a", f"{H}/a", "https://other.org/x")), web_a, emp1)     # duplicates + other-domain URL
    s2 = run(db, site({f"{H}/sitemap.xml": {"status": 404}}), web_a, emp1)
    assert "sitemap_urls" not in s2.summary["facts"]
    assert s2.summary["fixed"] == 0 and s2.summary["not_rechecked"] == 2
