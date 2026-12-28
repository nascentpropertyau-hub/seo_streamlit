"""Phase 5 API: keywords, runs, competitors, usage. DataForSEO is always the fake."""
import pytest
from fastapi.testclient import TestClient

from app.api.v1 import keywords as kw_api
from app.core.config import get_settings
from app.db.models import Website
from app.main import app
from app.services.keywords import dataforseo as dfs
from app.services.keywords import tracker as kt
from tests.fakedfs import FakeDFS, organic

api = TestClient(app)
PW = "correct-horse-battery"
LOC = {"location_code": 2840, "location_name": "United States"}


def hdr(email):
    return {"Authorization": "Bearer " + api.post("/api/v1/auth/login", json={"email": email, "password": PW}).json()["access_token"]}


@pytest.fixture
def dfx(monkeypatch):
    fake = FakeDFS()
    client = fake.client()
    monkeypatch.setattr(dfs, "get_client", lambda: client)
    monkeypatch.setattr(kt, "launch_run", lambda run_id: kt.execute_run(run_id))      # run synchronously in tests
    kw_api._loc_cache.update(at=0.0, rows=[])
    fake.api = client
    return fake


@pytest.fixture
def site_a(db, client_a):
    db.add(Website(client_id=client_a.id, url="https://client-a.com", normalized_domain="client-a.com"))
    db.commit()


def add(client, words, who="e1@x.com", **extra):
    return api.post(f"/api/v1/clients/{client.id}/keywords", json={"keywords": words, **LOC, **extra}, headers=hdr(who))


def test_status_reports_configuration_and_budget(db, emp1, dfx, monkeypatch):
    s = api.get("/api/v1/keywords/status", headers=hdr("e1@x.com")).json()
    assert s["configured"] is True and s["monthly_budget_usd"] == 10.0 and s["month_spend_usd"] == 0 and s["default_depth"] == 20
    monkeypatch.setattr(dfs, "get_client", lambda: dfs.DataForSEOClient("", "", "https://api.dataforseo.com"))
    assert api.get("/api/v1/keywords/status", headers=hdr("e1@x.com")).json()["configured"] is False
    assert api.get("/api/v1/keywords/status").status_code == 401


def test_add_list_and_access_control(db, emp1, emp2, client_a, site_a, dfx):
    r = add(client_a, "Plumber London\nboiler repair\nplumber  london\n" + "x" * 100)
    assert r.status_code == 201
    d = r.json()
    assert d["created"] == ["plumber london", "boiler repair"] and d["duplicates"] == ["plumber london"] and len(d["invalid"]) == 1
    t = api.get(f"/api/v1/clients/{client_a.id}/keywords", headers=hdr("e1@x.com")).json()
    assert t["summary"]["tracked"] == 2 and {i["status"] for i in t["items"]} == {"never_checked"}
    assert add(client_a, "x", who="e2@x.com").status_code == 403
    assert api.get(f"/api/v1/clients/{client_a.id}/keywords", headers=hdr("e2@x.com")).status_code == 403
    assert add(client_a, "x", device="tablet").status_code == 422
    assert add(client_a, "  \n ").status_code == 422
    assert api.post(f"/api/v1/clients/{client_a.id}/keywords", json={"keywords": "x"}, headers=hdr("e1@x.com")).status_code == 422


def test_full_check_flow_over_http(db, emp1, client_a, site_a, dfx):
    h = hdr("e1@x.com")
    add(client_a, "plumber\nboiler")
    dfx.serps["plumber"] = [organic(1, "https://rival.com/"), organic(3, "https://client-a.com/p")]
    dfx.serps["boiler"] = [organic(1, "https://rival.com/")]
    est = api.post(f"/api/v1/clients/{client_a.id}/keywords/check", json={"dry_run": True}, headers=h)
    assert est.status_code == 202 and est.json()["estimated_cost_usd"] == 0.008 and dfx.requests == []
    r = api.post(f"/api/v1/clients/{client_a.id}/keywords/check", json={}, headers=h)
    assert r.status_code == 202
    run = api.get(f"/api/v1/rank-runs/{r.json()['id']}", headers=h).json()
    assert (run["status"], run["total"], run["done"], run["failed"], run["cost_usd"]) == ("completed", 2, 2, 0, 0.004)
    assert api.get(f"/api/v1/clients/{client_a.id}/rank-runs/latest", headers=h).json()["id"] == run["id"]
    t = api.get(f"/api/v1/clients/{client_a.id}/keywords", headers=h).json()
    pos = {i["keyword"]: (i["position"], i["status"]) for i in t["items"]}
    assert pos == {"plumber": (3, "found"), "boiler": (None, "not_found")} and t["summary"]["top3"] == 1
    kid = next(i["id"] for i in t["items"] if i["keyword"] == "plumber")
    hist = api.get(f"/api/v1/keywords/{kid}/history", headers=h).json()
    assert [p["position"] for p in hist["points"]] == [3]
    assert api.get("/api/v1/keywords/usage", headers=h).status_code == 403          # employees cannot see spend log
    assert api.get("/api/v1/keywords/status", headers=h).json()["month_spend_usd"] == 0.004


def test_run_errors_map_to_http_codes(db, emp1, emp2, client_a, client_b, site_a, dfx, monkeypatch):
    h = hdr("e1@x.com")
    url = f"/api/v1/clients/{client_a.id}/keywords/check"
    assert api.post(url, json={}, headers=h).status_code == 422                      # no keywords yet
    add(client_a, "a")
    assert api.post(url, json={}, headers=hdr("e2@x.com")).status_code == 403
    assert api.post(url, json={"depth": 5}, headers=h).status_code == 422
    monkeypatch.setattr(get_settings(), "dataforseo_monthly_budget_usd", 0.001)
    r = api.post(url, json={}, headers=h)
    assert r.status_code == 402 and "monthly DataForSEO budget" in r.json()["detail"] and dfx.requests == []
    monkeypatch.setattr(get_settings(), "dataforseo_monthly_budget_usd", 10.0)
    monkeypatch.setattr(dfs, "get_client", lambda: dfs.DataForSEOClient("", "", "https://api.dataforseo.com"))
    r = api.post(url, json={}, headers=h)
    assert r.status_code == 503 and "not connected" in r.json()["detail"]
    assert api.post(url, json={"dry_run": True}, headers=h).status_code == 202       # estimate works without credentials
    assert api.get("/api/v1/rank-runs/00000000-0000-0000-0000-000000000000", headers=h).status_code == 404


def test_run_belongs_to_its_client(db, emp1, emp2, client_a, site_a, dfx):
    add(client_a, "a")
    dfx.serps["a"] = [organic(1, "https://client-a.com/")]
    rid = api.post(f"/api/v1/clients/{client_a.id}/keywords/check", json={}, headers=hdr("e1@x.com")).json()["id"]
    assert api.get(f"/api/v1/rank-runs/{rid}", headers=hdr("e2@x.com")).status_code == 403
    assert api.get(f"/api/v1/clients/{client_a.id}/rank-runs/latest", headers=hdr("e2@x.com")).status_code == 403


def test_keyword_pause_delete_and_ownership(db, emp1, emp2, client_a, site_a, dfx):
    h, h2 = hdr("e1@x.com"), hdr("e2@x.com")
    add(client_a, "a\nb")
    items = api.get(f"/api/v1/clients/{client_a.id}/keywords", headers=h).json()["items"]
    a = items[0]["id"]
    assert api.patch(f"/api/v1/keywords/{a}", json={"is_active": False}, headers=h2).status_code == 403
    assert api.patch(f"/api/v1/keywords/{a}", json={"is_active": False}, headers=h).json()["is_active"] is False
    assert api.get(f"/api/v1/clients/{client_a.id}/keywords", headers=h).json()["summary"]["tracked"] == 1
    assert api.delete(f"/api/v1/keywords/{a}", headers=h2).status_code == 403
    assert api.delete(f"/api/v1/keywords/{a}", headers=h).status_code == 204
    assert api.delete(f"/api/v1/keywords/{a}", headers=h).status_code == 404
    assert api.get(f"/api/v1/keywords/{a}/history", headers=h).status_code == 404


def test_competitor_endpoints(db, emp1, emp2, client_a, site_a, dfx):
    h = hdr("e1@x.com")
    add(client_a, "plumber")
    base = f"/api/v1/clients/{client_a.id}/competitors"
    assert api.post(base, json={"domain": "client-a.com"}, headers=h).status_code == 422       # own site
    r = api.post(base, json={"domain": "https://www.rival.com/", "name": "Rival"}, headers=h)
    assert r.status_code == 201 and r.json()["domain"] == "rival.com"
    assert api.post(base, json={"domain": "rival.com"}, headers=h).status_code == 422          # duplicate
    assert api.post(base, json={"domain": "x.com"}, headers=hdr("e2@x.com")).status_code == 403
    dfx.serps["plumber"] = [organic(1, "https://rival.com/"), organic(2, "https://client-a.com/"), organic(3, "https://big.com/")]
    api.post(f"/api/v1/clients/{client_a.id}/keywords/check", json={}, headers=h)
    comp = api.get(base, headers=h).json()
    assert comp[0]["domain"] == "rival.com" and (comp[0]["ahead_of_client"], comp[0]["avg_position"]) == (1, 1.0)
    assert api.get(base + "/suggestions", headers=h).json() == [{"domain": "big.com", "keywords": 1, "avg_position": 3.0}]
    assert api.get(base, headers=hdr("e2@x.com")).status_code == 403
    assert api.delete(f"/api/v1/competitors/{r.json()['id']}", headers=hdr("e2@x.com")).status_code == 403
    assert api.delete(f"/api/v1/competitors/{r.json()['id']}", headers=h).status_code == 204
    assert api.get(base, headers=h).json() == []


def test_volumes_endpoint_and_error_mapping(db, emp1, client_a, site_a, dfx):
    h = hdr("e1@x.com")
    add(client_a, "has data\nno data")
    dfx.volumes["has data"] = {"search_volume": 880, "competition_index": 10, "cpc": 0.5}
    r = api.post(f"/api/v1/clients/{client_a.id}/keywords/volumes", headers=h)
    assert r.status_code == 200 and r.json()["updated"] == 1 and r.json()["no_data"] == 1
    items = {i["keyword"]: i["search_volume"] for i in api.get(f"/api/v1/clients/{client_a.id}/keywords", headers=h).json()["items"]}
    assert items == {"has data": 880, "no data": None}
    dfx.top_status = 40000
    assert api.post(f"/api/v1/clients/{client_a.id}/keywords/volumes", headers=h).status_code == 502


def test_locations_search_cache_and_unconfigured(db, emp1, dfx, monkeypatch):
    h = hdr("e1@x.com")
    r = api.get("/api/v1/keywords/locations?q=ind", headers=h).json()
    assert r["items"] == [{"code": 2356, "name": "India", "country": "IN", "type": "Country"}]
    assert [x["name"] for x in api.get("/api/v1/keywords/locations?q=united", headers=h).json()["items"]] == ["United States"]
    api.get("/api/v1/keywords/locations?q=us", headers=h)
    assert sum(1 for q in dfx.requests if q[1].endswith("/locations")) == 1          # fetched once, then cached
    assert api.get("/api/v1/keywords/locations?q=a", headers=h).status_code == 422
    monkeypatch.setattr(dfs, "get_client", lambda: dfs.DataForSEOClient("", "", "https://api.dataforseo.com"))
    assert api.get("/api/v1/keywords/locations?q=india", headers=h).json() == {"configured": False, "items": []}


def test_usage_log_for_managers(db, manager, emp1, client_a, site_a, dfx):
    add(client_a, "a")
    dfx.serps["a"] = [organic(1, "https://client-a.com/")]
    api.post(f"/api/v1/clients/{client_a.id}/keywords/check", json={}, headers=hdr("e1@x.com"))
    u = api.get("/api/v1/keywords/usage", headers=hdr("manager@x.com")).json()
    assert u["month_spend_usd"] == 0.002 and u["recent"][0]["ok"] is True and "serp" in u["recent"][0]["endpoint"]
