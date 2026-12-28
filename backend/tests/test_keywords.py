"""Phase 5: keyword tracking service, DataForSEO client, runs, competitors."""
import base64
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import (
    ApiUsageLog, Competitor, CompetitorRanking, Keyword, KeywordRanking, Notification, RankRun, Website,
)
from app.services.keywords import dataforseo as dfs
from app.services.keywords import tracker as kt
from tests.fakedfs import FakeDFS, organic

LOC = dict(location_code=2840, location_name="United States")


@pytest.fixture
def dfx(monkeypatch):
    fake = FakeDFS()
    client = fake.client()
    monkeypatch.setattr(dfs, "get_client", lambda: client)
    fake.api = client
    return fake


@pytest.fixture
def site_a(db, client_a):
    w = Website(client_id=client_a.id, url="https://client-a.com", normalized_domain="client-a.com")
    db.add(w)
    db.commit()
    return w


def add(db, user, client, words, **kw):
    return kt.add_keywords(db, user, client.id, words, **{**LOC, **kw})


def kw_of(db, text):
    return db.scalar(select(Keyword).where(Keyword.keyword == text))


def check(db, kw, items, dfx_, depth=20, cost=0.002):
    dfx_.serps[kw.keyword] = items
    dfx_.cost = cost
    return kt.record_check(db, kw, dfx_.api.serp(kw.keyword, kw.location_code, kw.language_code, kw.device, depth), depth)


# ============================================================ keyword input
@pytest.mark.parametrize("raw,ok", [
    ("  Best   Plumber  London ", "best plumber london"), ("a" * 81, None), ("one two three four five six seven eight nine ten eleven", None),
    ("", None), ("   ", None), ("bad<script>", None), ("bell\x07char", None), ("tab\there", "tab here"), ("café près", "café près"),
])
def test_keyword_normalization(raw, ok):
    if ok is None:
        with pytest.raises(ValueError):
            kt.normalize_keyword(raw)
    else:
        assert kt.normalize_keyword(raw) == ok


def test_split_keywords():
    assert kt.split_keywords("a b\n\n c d \r\ne") == ["a b", "c d", "e"]
    assert kt.split_keywords("one, two,three") == ["one", "two", "three"]
    assert kt.split_keywords("one phrase, with comma\nsecond") == ["one phrase, with comma", "second"]


def test_add_keywords_dedupes_and_reports(db, emp1, client_a, site_a):
    r = add(db, emp1, client_a, ["Plumber London", "plumber   london", "boiler repair", "x" * 90])
    assert r["created"] == ["plumber london", "boiler repair"] and r["duplicates"] == ["plumber london"]
    assert r["invalid"][0]["error"].startswith("longer than")
    again = add(db, emp1, client_a, ["plumber london"])
    assert again["created"] == [] and again["duplicates"] == ["plumber london"]
    assert add(db, emp1, client_a, ["plumber london"], device="mobile")["created"] == ["plumber london"]      # other device
    assert add(db, emp1, client_a, ["plumber london"], location_code=2826, location_name="United Kingdom")["created"]  # other place
    k = kw_of(db, "boiler repair")
    assert k.target_domain == "client-a.com" and k.engine == "google" and k.created_by == emp1.id


def test_add_keywords_validation_and_access(db, emp1, emp2, client_a, client_b, site_a):
    with pytest.raises(PermissionError):
        add(db, emp2, client_a, ["x"])
    with pytest.raises(ValueError, match="at most"):
        add(db, emp1, client_a, [f"k{i}" for i in range(201)])
    with pytest.raises(ValueError, match="device"):
        add(db, emp1, client_a, ["x"], device="tablet")
    with pytest.raises(ValueError, match="location"):
        kt.add_keywords(db, emp1, client_a.id, ["x"], location_code=0, location_name="")
    with pytest.raises(ValueError, match="does not belong"):
        add(db, emp1, client_a, ["x"], website_id=uuid.uuid4())
    assert add(db, emp1, client_a, ["x"], target_domain="https://WWW.Other-Site.com/page")["created"] == ["x"]
    assert kw_of(db, "x").target_domain == "other-site.com"


def test_target_domain_must_be_clear(db, emp1, client_a):
    with pytest.raises(ValueError, match="which website"):       # client has no website yet
        add(db, emp1, client_a, ["x"])
    db.add_all([Website(client_id=client_a.id, url="https://a.com", normalized_domain="a.com"),
                Website(client_id=client_a.id, url="https://b.com", normalized_domain="b.com")])
    db.commit()
    with pytest.raises(ValueError, match="which website"):       # two websites: ambiguous
        add(db, emp1, client_a, ["x"])


# ============================================================ DataForSEO client
def test_serp_uses_organic_rank_group_not_absolute(dfx):
    dfx.serps["q"] = [{"type": "ai_overview", "rank_group": 1, "rank_absolute": 1},
                      {"type": "paid", "rank_group": 1, "rank_absolute": 2, "url": "https://ad.com/", "domain": "ad.com"},
                      organic(1, "https://www.first.com/a", rank_absolute=3), organic(2, "https://second.com/")]
    res = dfx.api.serp("q", 2840, "en", "desktop", 20)
    assert [(i.position, i.domain) for i in res.items] == [(1, "first.com"), (2, "second.com")] and res.cost == 0.002
    method, path, body, auth = dfx.requests[0]
    assert (method, path) == ("POST", "/v3/serp/google/organic/live/advanced")
    assert body == [{"keyword": "q", "location_code": 2840, "language_code": "en", "device": "desktop", "depth": 20}]
    assert auth == "Basic " + base64.b64encode(b"me@x.com:s3cret-api-pw").decode()


@pytest.mark.parametrize("domain,url,expected", [
    ("client-a.com", "https://client-a.com/x", 1), ("client-a.com", "https://shop.client-a.com/x", 1),
    ("client-a.com", "https://www.client-a.com/", 1), ("client-a.com", "https://evilclient-a.com/", None),
    ("client-a.com", "https://client-a.com.evil.net/", None), ("client-a.com", "https://other.com/client-a.com", None),
])
def test_domain_matching_is_exact(dfx, domain, url, expected):
    dfx.serps["q"] = [organic(1, url)]
    items = dfx.api.serp("q", 2840, "en", "desktop", 10).items
    assert kt.find_position(items, domain)[0] == expected


def test_first_matching_result_wins(dfx):
    dfx.serps["q"] = [organic(1, "https://x.com/"), organic(4, "https://client-a.com/two"), organic(2, "https://client-a.com/one")]
    items = dfx.api.serp("q", 2840, "en", "desktop", 10).items
    assert kt.find_position(items, "client-a.com") == (2, "https://client-a.com/one")


@pytest.mark.parametrize("setup,msg", [
    (lambda f: f.errors.update(q=(401, None)), "rejected the login"),
    (lambda f: f.errors.update(q=(500, None)), "HTTP 500"),
    (lambda f: f.errors.update(q=(200, "not json")), "unreadable|HTTP"),
    (lambda f: setattr(f, "top_status", 40000), "error 40000"),
    (lambda f: setattr(f, "task_status", 40501), "task error 40501"),
])
def test_client_errors_are_explicit_and_never_leak_the_password(dfx, setup, msg):
    setup(dfx)
    with pytest.raises(dfs.DataForSEOError, match=msg) as e:
        dfx.api.serp("q", 2840, "en", "desktop", 10)
    assert "s3cret-api-pw" not in str(e.value) and len(dfx.requests) == 1       # no automatic retry (double billing)


def test_unreachable_server_and_missing_credentials():
    def boom(request):
        raise httpx.ConnectTimeout("slow")
    bad = dfs.DataForSEOClient("a", "b", "https://api.dataforseo.com", transport=httpx.MockTransport(boom))
    with pytest.raises(dfs.DataForSEOError, match="Could not reach"):
        bad.serp("q", 2840, "en", "desktop", 10)
    none = dfs.DataForSEOClient("", "", "https://api.dataforseo.com")
    assert not none.configured
    with pytest.raises(dfs.NotConfigured):
        none.serp("q", 2840, "en", "desktop", 10)


def test_locations_skip_malformed_rows(dfx):
    assert dfx.api.locations() == [{"code": 2840, "name": "United States", "country": "US", "type": "Country"},
                                   {"code": 2356, "name": "India", "country": "IN", "type": "Country"}]


# ============================================================ recording + alerts
def test_check_records_position_serp_and_cost(db, emp1, client_a, site_a, dfx):
    add(db, emp1, client_a, ["plumber"])
    k = kw_of(db, "plumber")
    r = check(db, k, [organic(i, f"https://s{i}.com/") for i in range(1, 6)] + [organic(6, "https://client-a.com/p")] + [organic(i, f"https://s{i}.com/") for i in range(7, 16)], dfx)
    assert (r.position, r.depth, r.ranking_url, r.cost) == (6, 20, "https://client-a.com/p", 0.002)
    assert [x["pos"] for x in r.serp_top] == list(range(1, 11))
    u = db.scalar(select(ApiUsageLog))
    assert (u.provider, u.cost, u.ok, u.user_id) == ("dataforseo", 0.002, True, None)


def test_not_found_is_null_never_a_guess(db, emp1, client_a, site_a, dfx):
    add(db, emp1, client_a, ["plumber"])
    r = check(db, kw_of(db, "plumber"), [organic(1, "https://other.com/")], dfx)
    assert r.position is None and r.ranking_url is None


def test_competitors_are_recorded_from_the_same_serp(db, emp1, client_a, site_a, dfx):
    add(db, emp1, client_a, ["plumber"])
    c1, c2 = kt.add_competitor(db, emp1, client_a.id, "https://www.rival.com"), kt.add_competitor(db, emp1, client_a.id, "ghost.com")
    r = check(db, kw_of(db, "plumber"), [organic(1, "https://rival.com/x"), organic(3, "https://client-a.com/")], dfx)
    rows = {x.competitor_id: x.position for x in db.scalars(select(CompetitorRanking).where(CompetitorRanking.ranking_id == r.id))}
    assert rows == {c1.id: 1, c2.id: None}
    assert len(dfx.requests) == 1            # one SERP call served the keyword AND both competitors


def alerts(db):
    return [(n.kind, n.title, n.user_id) for n in db.scalars(select(Notification).order_by(Notification.created_at))]


@pytest.mark.parametrize("before,after,expected_title", [
    (3, 9, "Keyword ranking dropped"), (8, 12, "Keyword left page 1"), (5, None, "Keyword dropped out of the results"),
    (20, 2, "Keyword reached the top 3"), (None, 3, "Keyword reached the top 3"),
    (15, 25, "Keyword ranking dropped"), (4, 8, None), (2, 1, None), (15, 18, None), (None, None, None), (None, 7, None),
])
def test_alert_rules(db, emp1, client_a, site_a, dfx, before, after, expected_title):
    add(db, emp1, client_a, ["plumber"])
    k = kw_of(db, "plumber")
    def items(p):
        return ([organic(i, f"https://f{i}.com/") for i in range(1, p)] + [organic(p, "https://client-a.com/")]) if p else [organic(1, "https://f.com/")]
    check(db, k, items(before), dfx)
    assert alerts(db) == []                                   # the first check never alerts
    check(db, k, items(after), dfx)
    got = alerts(db)
    if expected_title is None:
        assert got == []
    else:
        assert [(a, b) for a, b, _ in got] == [("rank_up" if "top 3" in expected_title else "rank_drop", expected_title)]
        assert got[0][2] == emp1.id


# ============================================================ reading tables
def test_table_change_best_status_and_summary(db, emp1, client_a, site_a, dfx):
    add(db, emp1, client_a, ["up", "down", "same", "new", "gone", "never", "fresh"])
    plan = {"up": (10, 4), "down": (2, 7), "same": (5, 5), "new": (None, 9), "gone": (6, None)}
    for word, (a, b) in plan.items():
        for p in (a, b):
            check(db, kw_of(db, word), ([organic(p, "https://client-a.com/")] if p else [organic(1, "https://x.com/")]), dfx)
    check(db, kw_of(db, "fresh"), [organic(1, "https://client-a.com/")], dfx)
    t = kt.keyword_table(db, client_a.id)
    rows = {r["keyword"]: r for r in t["items"]}
    assert (rows["up"]["change"], rows["up"]["best_position"], rows["up"]["position"]) == (6, 4, 4)
    assert (rows["down"]["change"], rows["down"]["best_position"]) == (-5, 2)
    assert rows["same"]["change"] == 0 and rows["new"]["status"] == "entered" and rows["gone"]["status"] == "dropped_out"
    assert rows["never"]["status"] == "never_checked" and rows["never"]["position"] is None
    assert rows["fresh"]["status"] == "found" and rows["fresh"]["change"] is None
    s = t["summary"]
    assert (s["tracked"], s["checked"], s["top3"], s["top10"], s["found"], s["not_found"]) == (7, 6, 1, 5, 5, 1)
    assert s["improved"] == 2 and s["declined"] == 2 and s["avg_position"] == round((4 + 7 + 5 + 9 + 1) / 5, 1)


def test_history_includes_competitor_positions_oldest_first(db, emp1, emp2, client_a, site_a, dfx):
    add(db, emp1, client_a, ["plumber"])
    kt.add_competitor(db, emp1, client_a.id, "rival.com")
    k = kw_of(db, "plumber")
    for me, rival in [(8, 2), (6, 3), (None, 1)]:
        items = [organic(rival, "https://rival.com/")] + ([organic(me, "https://client-a.com/")] if me else [])
        check(db, k, sorted(items, key=lambda i: i["rank_group"]), dfx)
    h = kt.keyword_history(db, emp1, k.id)
    assert [p["position"] for p in h["points"]] == [8, 6, None] and [p["competitors"]["rival.com"] for p in h["points"]] == [2, 3, 1]
    with pytest.raises(PermissionError):
        kt.keyword_history(db, emp2, k.id)


# ============================================================ competitors
def test_competitor_rules(db, emp1, emp2, client_a, site_a):
    with pytest.raises(ValueError, match="own website"):
        kt.add_competitor(db, emp1, client_a.id, "www.client-a.com")
    c = kt.add_competitor(db, emp1, client_a.id, "https://Rival.com/about", name="Rival")
    assert c.domain == "rival.com"
    with pytest.raises(ValueError, match="already tracked"):
        kt.add_competitor(db, emp1, client_a.id, "rival.com")
    with pytest.raises(ValueError, match="Invalid"):
        kt.add_competitor(db, emp1, client_a.id, "not a domain")
    with pytest.raises(PermissionError):
        kt.add_competitor(db, emp2, client_a.id, "x.com")
    with pytest.raises(PermissionError):
        kt.remove_competitor(db, emp2, c.id)
    kt.remove_competitor(db, emp1, c.id)
    assert db.scalar(select(func.count()).select_from(Competitor)) == 0


def test_comparison_and_suggestions(db, emp1, client_a, site_a, dfx):
    add(db, emp1, client_a, ["k1", "k2", "k3"])
    kt.add_competitor(db, emp1, client_a.id, "rival.com")
    data = {"k1": [organic(1, "https://rival.com/"), organic(2, "https://client-a.com/"), organic(3, "https://big.com/")],
            "k2": [organic(1, "https://client-a.com/"), organic(4, "https://rival.com/"), organic(5, "https://big.com/")],
            "k3": [organic(1, "https://rival.com/"), organic(2, "https://big.com/")]}       # client not found
    for w, items in data.items():
        check(db, kw_of(db, w), items, dfx)
    comp = kt.competitor_comparison(db, client_a.id)[0]
    assert (comp["domain"], comp["keywords_compared"], comp["found"], comp["avg_position"]) == ("rival.com", 3, 3, 2.0)
    assert (comp["ahead_of_client"], comp["behind_client"]) == (2, 1)
    sug = kt.suggested_competitors(db, client_a.id)
    assert sug == [{"domain": "big.com", "keywords": 3, "avg_position": 3.3}]                 # not own, not tracked


# ============================================================ runs, budget, volumes
def make_kws(db, emp1, client_a, n=3):
    add(db, emp1, client_a, [f"kw{i}" for i in range(n)])


def test_dry_run_estimate_and_depth_bounds(db, emp1, client_a, site_a, dfx):
    make_kws(db, emp1, client_a, 5)
    d = kt.create_run(db, emp1, client_a.id, dry_run=True)
    assert d["keywords"] == 5 and d["depth"] == 20 and d["estimated_cost_usd"] == 0.02 and d["configured"] is True
    assert kt.create_run(db, emp1, client_a.id, depth=100, dry_run=True)["estimated_cost_usd"] == 0.1
    for bad in (5, 101):
        with pytest.raises(ValueError, match="depth"):
            kt.create_run(db, emp1, client_a.id, depth=bad, dry_run=True)
    assert db.scalar(select(func.count()).select_from(RankRun)) == 0


def test_run_refusals(db, emp1, emp2, client_a, client_b, site_a, dfx, monkeypatch):
    with pytest.raises(ValueError, match="no active keywords"):
        kt.create_run(db, emp1, client_a.id)
    make_kws(db, emp1, client_a)
    with pytest.raises(PermissionError):
        kt.create_run(db, emp2, client_a.id)
    other = kt.add_keywords(db, emp2, client_b.id, ["zzz"], target_domain="b.com", **LOC)
    with pytest.raises(ValueError, match="not active keywords of this client"):
        kt.create_run(db, emp1, client_a.id, [kw_of(db, "zzz").id])
    monkeypatch.setattr(dfs, "get_client", lambda: dfs.DataForSEOClient("", "", "https://api.dataforseo.com"))
    with pytest.raises(dfs.NotConfigured):
        kt.create_run(db, emp1, client_a.id)
    assert kt.create_run(db, emp1, client_a.id, dry_run=True)["configured"] is False       # estimate still allowed


def test_budget_is_enforced_before_any_paid_call(db, emp1, client_a, site_a, dfx, monkeypatch):
    make_kws(db, emp1, client_a, 3)
    monkeypatch.setattr(get_settings(), "dataforseo_monthly_budget_usd", 0.01)
    with pytest.raises(kt.BudgetExceeded, match="monthly DataForSEO budget"):
        kt.create_run(db, emp1, client_a.id)
    assert dfx.requests == [] and db.scalar(select(func.count()).select_from(RankRun)) == 0
    monkeypatch.setattr(get_settings(), "dataforseo_monthly_budget_usd", 0.0135)       # 3 keywords x 2 units x 0.002 = 0.012, plus 0.001 already spent, fits
    db.add(ApiUsageLog(provider="dataforseo", endpoint="x", cost=0.001, ok=True, created_at=datetime.now(timezone.utc)))
    db.add(ApiUsageLog(provider="dataforseo", endpoint="old", cost=99.0, ok=True,
                       created_at=datetime.now(timezone.utc) - timedelta(days=40)))     # last month does not count
    db.commit()
    assert kt.create_run(db, emp1, client_a.id).total == 3


def run_all(db, emp1, client_a, **kw):
    run = kt.create_run(db, emp1, client_a.id, **kw)
    kt.execute_run(run.id)
    db.expire_all()
    return db.get(RankRun, run.id)


def test_run_records_every_keyword_and_progress(db, emp1, client_a, site_a, dfx):
    make_kws(db, emp1, client_a, 6)
    for i in range(6):
        dfx.serps[f"kw{i}"] = [organic(i + 1, "https://client-a.com/")]
    run = run_all(db, emp1, client_a)
    assert (run.status, run.total, run.done, run.failed, round(run.cost, 4), run.error) == ("completed", 6, 6, 0, 0.012, None)
    assert run.started_at and run.finished_at
    t = {r["keyword"]: r["position"] for r in kt.keyword_table(db, client_a.id)["items"]}
    assert t == {f"kw{i}": i + 1 for i in range(6)}
    assert db.scalar(select(func.count()).select_from(ApiUsageLog).where(ApiUsageLog.ok.is_(True))) == 6
    assert db.scalar(select(ApiUsageLog.user_id)) == emp1.id
    assert kt.budget_status(db)["month_spend_usd"] == 0.012


def test_partial_failures_are_reported_and_cost_nothing(db, emp1, client_a, site_a, dfx):
    make_kws(db, emp1, client_a, 4)
    dfx.errors["kw1"] = (500, None)
    for i in (0, 2, 3):
        dfx.serps[f"kw{i}"] = [organic(1, "https://client-a.com/")]
    run = run_all(db, emp1, client_a)
    assert (run.status, run.done, run.failed) == ("completed", 4, 1) and "1 of 4 checks failed" in run.error
    assert round(run.cost, 4) == 0.006
    bad = db.scalar(select(ApiUsageLog).where(ApiUsageLog.ok.is_(False)))
    assert bad.cost == 0.0 and "kw1" in bad.detail
    assert kt.keyword_table(db, client_a.id)["summary"]["checked"] == 3


def test_run_stops_after_consecutive_errors(db, emp1, client_a, site_a, dfx, monkeypatch):
    monkeypatch.setattr(kt, "WORKERS", 1)
    make_kws(db, emp1, client_a, 8)
    for i in range(8):
        dfx.errors[f"kw{i}"] = (401, None)
    run = run_all(db, emp1, client_a)
    assert run.status == "failed" and run.failed == 8 and "rejected the login" in run.error
    assert len(dfx.requests) < 8                                  # later keywords were skipped, not billed
    assert "s3cret-api-pw" not in run.error


def test_only_one_run_at_a_time_per_client(db, emp1, client_a, site_a, dfx):
    make_kws(db, emp1, client_a)
    kt.create_run(db, emp1, client_a.id)
    with pytest.raises(ValueError, match="already running"):
        kt.create_run(db, emp1, client_a.id)


def test_scheduler_is_off_by_default_and_checks_only_due_keywords(db, emp1, client_a, site_a, dfx, monkeypatch):
    make_kws(db, emp1, client_a, 3)
    assert kt.run_due_checks(db)["skipped"].startswith("automatic checks are off")
    monkeypatch.setattr(get_settings(), "rank_check_days", 7)
    for i in range(3):
        dfx.serps[f"kw{i}"] = [organic(1, "https://client-a.com/")]
    assert kt.run_due_checks(db) == {"runs": 1, "skipped": None}
    assert len(dfx.requests) == 3
    assert kt.run_due_checks(db)["runs"] == 0                      # all fresh now
    db.execute(KeywordRanking.__table__.update().where(KeywordRanking.keyword_id == kw_of(db, "kw0").id)
               .values(checked_at=datetime.now(timezone.utc) - timedelta(days=8)))
    db.commit()
    assert kt.run_due_checks(db)["runs"] == 1 and len(dfx.requests) == 4
    monkeypatch.setattr(dfs, "get_client", lambda: dfs.DataForSEOClient("", "", "https://api.dataforseo.com"))
    assert kt.run_due_checks(db)["skipped"] == "DataForSEO is not connected"


def test_volumes_fill_only_what_the_api_returns(db, emp1, client_a, site_a, dfx):
    add(db, emp1, client_a, ["has data", "no data"])
    dfx.volumes["has data"] = {"search_volume": 1900, "competition_index": 42, "cpc": 1.25}
    r = kt.refresh_volumes(db, emp1, client_a.id)
    assert r == {"updated": 1, "no_data": 1, "cost_usd": 0.15}
    a, b = kw_of(db, "has data"), kw_of(db, "no data")
    assert (a.search_volume, a.competition_index, a.cpc) == (1900, 42, 1.25) and a.volume_checked_at is not None
    assert b.search_volume is None                                 # not zero: unknown stays unknown
    assert len(dfx.requests) == 1 and dfx.requests[0][2][0]["keywords"] == ["has data", "no data"]


def test_volumes_respect_budget_and_log_failures(db, emp1, client_a, site_a, dfx, monkeypatch):
    add(db, emp1, client_a, ["a"])
    monkeypatch.setattr(get_settings(), "dataforseo_monthly_budget_usd", 0.01)
    with pytest.raises(kt.BudgetExceeded):
        kt.refresh_volumes(db, emp1, client_a.id)
    assert dfx.requests == []
    monkeypatch.setattr(get_settings(), "dataforseo_monthly_budget_usd", 5.0)
    dfx.top_status = 40000
    with pytest.raises(dfs.DataForSEOError):
        kt.refresh_volumes(db, emp1, client_a.id)
    assert db.scalar(select(ApiUsageLog.ok).where(ApiUsageLog.endpoint.like("keywords_data%"))) is False


def test_keywords_can_be_paused_and_deleted_with_their_history(db, emp1, emp2, client_a, site_a, dfx):
    add(db, emp1, client_a, ["a", "b"])
    a = kw_of(db, "a")
    check(db, a, [organic(1, "https://client-a.com/")], dfx)
    kt.set_active(db, emp1, a.id, False)
    with pytest.raises(ValueError, match="no active keywords|not active"):
        kt.create_run(db, emp1, client_a.id, [a.id])
    with pytest.raises(PermissionError):
        kt.delete_keyword(db, emp2, a.id)
    kt.delete_keyword(db, emp1, a.id)
    assert db.scalar(select(func.count()).select_from(KeywordRanking)) == 0
