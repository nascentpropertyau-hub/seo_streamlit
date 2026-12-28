from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import Audit, AuditIssue, PerformanceResult, Website
from app.main import app
from app.services.audit import pagespeed
from app.services.audit.health import SSLInfo
from app.services.audit.runner import run_audit
from tests.fakeweb import FakeWeb, html
from tests.test_audit_services import psi_payload
from tests.test_api import PW, auth

api = TestClient(app)
ssl_ok = lambda host: SSLInfo(True, None, 120)  # noqa: E731
fake_psi = lambda url, strategy, key: pagespeed.parse_response(psi_payload(0.62 if strategy == "mobile" else 0.95))  # noqa: E731


def web():
    return FakeWeb({
        "https://example.com/robots.txt": {"status": 404},
        "https://example.com/": {"body": html(links=["/a", "/missing"])},
        "https://example.com/a": {"body": html(canon="https://example.com/a")},   # same title as home -> duplicate
    })


def new_audit(db, user, client, **kw):
    a = Audit(client_id=client.id, requested_by=user.id, url=kw.pop("url", "https://example.com/"), **kw)
    db.add(a)
    db.commit()
    return a


def run(db, audit, **over):
    kw = dict(fetch=web(), ssl_info=ssl_ok, psi=fake_psi, api_key="k", sleep=lambda s: None, delay=0)
    kw.update(over)
    return run_audit(db, audit.id, **kw)


# ------------------------------------------------------------------- runner
def test_full_audit_stores_everything(db, emp1, client_a):
    a = run(db, new_audit(db, emp1, client_a))
    assert a.status == "completed" and a.started_at and a.finished_at and a.error is None
    issues = db.scalars(select(AuditIssue).where(AuditIssue.audit_id == a.id)).all()
    codes = {i.code for i in issues}
    assert {"broken_internal_link", "duplicate_title", "performance_needs_improvement", "perf_recommendation"} <= codes
    assert a.summary["errors"] == sum(i.severity == "error" for i in issues)
    assert a.summary["pages_crawled"] == 3  # home, /a and the 404 page /missing and a.summary["health"]["status_code"] == 200
    perf = {p.strategy: p for p in db.scalars(select(PerformanceResult).where(PerformanceResult.audit_id == a.id))}
    assert (perf["mobile"].score, perf["mobile"].rating) == (62, "needs_improvement")
    assert (perf["desktop"].score, perf["desktop"].rating) == (95, "good")
    assert a.summary["performance"]["mobile"]["score"] == 62


def test_audit_runs_only_once(db, emp1, client_a):
    a = new_audit(db, emp1, client_a)
    assert run(db, a) is not None
    assert run(db, a) is None


def test_missing_api_key_is_reported_not_hidden(db, emp1, client_a):
    a = run(db, new_audit(db, emp1, client_a), psi=pagespeed.run_pagespeed, api_key="")
    assert a.status == "completed"
    issue = db.scalars(select(AuditIssue).where(AuditIssue.code == "pagespeed_skipped")).all()
    assert len(issue) == 1 and issue[0].severity == "recommendation"
    assert all(p.error and p.score is None for p in db.scalars(select(PerformanceResult)))


def test_pagespeed_failure_is_a_warning(db, emp1, client_a):
    def failing(url, strategy, key):
        raise pagespeed.PageSpeedError("quota exceeded")
    a = run(db, new_audit(db, emp1, client_a), psi=failing)
    assert a.status == "completed"
    assert len(db.scalars(select(AuditIssue).where(AuditIssue.code == "pagespeed_failed")).all()) == 2


def test_unreachable_site_is_a_completed_audit_with_an_error(db, emp1, client_a):
    import httpx
    calls = []
    dead = FakeWeb({"https://example.com/": {"exc": httpx.ConnectError("down")}})
    a = run(db, new_audit(db, emp1, client_a), fetch=dead, psi=lambda *x: calls.append(x))
    assert a.status == "completed" and calls == []          # no PageSpeed call for a dead site
    codes = {i.code for i in db.scalars(select(AuditIssue))}
    assert {"connection_failed", "crawl_skipped"} <= codes and a.summary["errors"] == 1


def test_crashing_stage_is_recorded_and_audit_still_finishes(db, emp1, client_a):
    class Boom(FakeWeb):
        def __call__(self, *a, **k):
            raise RuntimeError("bug")
    a = run(db, new_audit(db, emp1, client_a), fetch=Boom({}))
    assert a.status == "completed"
    assert "stage_failed" in {i.code for i in db.scalars(select(AuditIssue))}


def test_pagespeed_can_be_switched_off(db, emp1, client_a):
    a = run(db, new_audit(db, emp1, client_a, run_pagespeed=False))
    assert a.status == "completed" and db.scalars(select(PerformanceResult)).all() == []


# ---------------------------------------------------------------------- API
@pytest.fixture
def fake_runner(monkeypatch):
    import app.workers.tasks as tasks
    real = tasks.run_audit
    monkeypatch.setattr(tasks, "run_audit", lambda db, aid: real(
        db, aid, fetch=web(), ssl_info=ssl_ok, psi=fake_psi, api_key="k", sleep=lambda s: None, delay=0))


def test_website_creation_rules(db, emp1, emp2, client_a, client_b):
    h = auth("e1@x.com")
    r = api.post("/api/v1/websites", json={"client_id": str(client_a.id), "url": "WWW.Example.com", "niche": "bakery"}, headers=h)
    assert r.status_code == 201 and r.json()["domain"] == "example.com" and r.json()["url"] == "https://WWW.Example.com"
    assert api.post("/api/v1/websites", json={"client_id": str(client_a.id), "url": "https://example.com/about"}, headers=h).status_code == 409
    for bad in ("localhost", "http://127.0.0.1", "http://169.254.169.254/", "nodots", "ftp://example.com"):
        assert api.post("/api/v1/websites", json={"client_id": str(client_a.id), "url": bad}, headers=h).status_code == 422, bad
    assert api.post("/api/v1/websites", json={"client_id": str(client_b.id), "url": "other.com"}, headers=h).status_code == 403
    assert [w["domain"] for w in api.get("/api/v1/websites", headers=h).json()] == ["example.com"]


def test_start_audit_and_read_results(db, emp1, client_a, fake_runner):
    h = auth("e1@x.com")
    w = api.post("/api/v1/websites", json={"client_id": str(client_a.id), "url": "https://example.com"}, headers=h).json()
    r = api.post("/api/v1/audits", json={"client_id": str(client_a.id), "website_id": w["id"]}, headers=h)
    assert r.status_code == 202
    d = api.get(f"/api/v1/audits/{r.json()['id']}", headers=h).json()
    assert d["status"] == "completed" and d["summary"]["errors"] >= 1
    sev = [i["severity"] for i in d["issues"]]
    assert sev == sorted(sev, key={"error": 0, "warning": 1, "recommendation": 2}.get)       # errors first
    assert {p["strategy"] for p in d["performance"]} == {"mobile", "desktop"} and len(d["pages"]) == 3
    site = api.get("/api/v1/websites", headers=h).json()[0]
    assert site["latest_audit"]["status"] == "completed" and site["latest_audit"]["errors"] == d["summary"]["errors"]
    assert len(api.get("/api/v1/audits", headers=h).json()) == 1


def test_audit_input_validation(db, emp1, client_a, fake_runner):
    h = auth("e1@x.com")
    cid = str(client_a.id)
    assert api.post("/api/v1/audits", json={"client_id": cid}, headers=h).status_code == 422
    assert api.post("/api/v1/audits", json={"client_id": cid, "url": "http://10.0.0.5/"}, headers=h).status_code == 422
    assert api.post("/api/v1/audits", json={"client_id": cid, "url": "example.com", "max_pages": 500}, headers=h).status_code == 422
    w = api.post("/api/v1/websites", json={"client_id": cid, "url": "example.com"}, headers=h).json()
    assert api.post("/api/v1/audits", json={"client_id": cid, "website_id": w["id"], "url": "https://other.org"}, headers=h).status_code == 422
    assert api.post("/api/v1/audits", json={"client_id": cid, "url": "example.com"}, headers=h).status_code == 202  # ad-hoc URL, https:// added


def test_audit_access_control(db, emp1, emp2, client_a, client_b, manager, fake_runner):
    h1 = auth("e1@x.com")
    aid = api.post("/api/v1/audits", json={"client_id": str(client_a.id), "url": "example.com"}, headers=h1).json()["id"]
    h2 = auth("e2@x.com")
    assert api.get(f"/api/v1/audits/{aid}", headers=h2).status_code == 403
    assert api.post("/api/v1/audits", json={"client_id": str(client_a.id), "url": "example.com"}, headers=h2).status_code == 403
    assert api.get("/api/v1/audits", headers=h2).json() == []
    assert api.get(f"/api/v1/audits/{aid}", headers=auth("manager@x.com")).status_code == 200
    assert api.get(f"/api/v1/audits/{aid}").status_code == 401


def test_too_many_active_audits(db, emp1, client_a):
    for _ in range(3):
        new_audit(db, emp1, client_a)  # stay 'queued'
    r = api.post("/api/v1/audits", json={"client_id": str(client_a.id), "url": "example.com"}, headers=auth("e1@x.com"))
    assert r.status_code == 429


def test_queue_down_marks_audit_failed_clearly(db, emp1, client_a):
    from app.workers.celery_app import celery_app
    old = (celery_app.conf.task_always_eager, celery_app.conf.broker_url)
    celery_app.conf.update(task_always_eager=False, broker_url="redis://127.0.0.1:1/0")  # nothing listens on port 1
    try:
        r = api.post("/api/v1/audits", json={"client_id": str(client_a.id), "url": "example.com"}, headers=auth("e1@x.com"))
    finally:
        celery_app.conf.update(task_always_eager=old[0], broker_url=old[1])
    assert r.status_code == 202 and r.json()["status"] == "failed" and "Redis" in r.json()["error"]


def test_dashboard_websites_with_errors(db, admin, emp1, client_a, fake_runner):
    h = auth("admin@x.com")
    assert api.get("/api/v1/dashboard/summary", headers=h).json()["websites_with_errors"] is None  # no audits yet
    he = auth("e1@x.com")
    for url in ("example.com", "second-site.com"):
        api.post("/api/v1/websites", json={"client_id": str(client_a.id), "url": url}, headers=he)
    sites = {w["domain"]: w for w in api.get("/api/v1/websites", headers=he).json()}
    api.post("/api/v1/audits", json={"client_id": str(client_a.id), "website_id": sites["example.com"]["id"]}, headers=he)
    s = api.get("/api/v1/dashboard/summary", headers=h).json()
    assert s["totals"]["websites"] == 2 and s["websites_with_errors"] == 1
