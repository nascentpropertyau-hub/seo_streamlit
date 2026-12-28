import httpx
import pytest

from app.services.audit import pagespeed
from app.services.audit.crawler import crawl
from app.services.audit.health import SSLInfo, check_health
from app.services.audit.onpage import analyze_page, find_duplicates
from app.services.safe_fetcher import UnsafeURLError
from tests.fakeweb import FakeWeb, html

ssl_ok = lambda host: SSLInfo(True, None, 120)  # noqa: E731


def codes(issues):
    return {i.code for i in issues}


# ------------------------------------------------------------------- health
def test_healthy_site_has_no_issues():
    web = FakeWeb({"https://example.com/": {"body": html(), "server": "nginx"}})
    r = check_health("https://example.com/", fetch=web, ssl_info=ssl_ok)
    assert r.available and r.status_code == 200 and r.server == "nginx" and r.issues == []


def test_server_error_and_not_found():
    r = check_health("https://example.com/", fetch=FakeWeb({"https://example.com/": {"status": 503}}), ssl_info=ssl_ok)
    assert "server_error" in codes(r.issues) and not r.available
    r = check_health("https://example.com/", fetch=FakeWeb({}), ssl_info=ssl_ok)
    assert "not_found" in codes(r.issues)


def test_forbidden_is_a_warning_not_an_error():
    r = check_health("https://example.com/", fetch=FakeWeb({"https://example.com/": {"status": 403}}), ssl_info=ssl_ok)
    assert [i.severity for i in r.issues] == ["warning"] and r.available


@pytest.mark.parametrize("exc,code", [
    (httpx.ConnectTimeout("t"), "timeout"), (httpx.ConnectError("x"), "connection_failed"),
    (UnsafeURLError("private address"), "blocked_url"),
])
def test_connection_problems(exc, code):
    r = check_health("https://example.com/", fetch=FakeWeb({"https://example.com/": {"exc": exc}}), ssl_info=ssl_ok)
    assert codes(r.issues) == {code} and not r.available and r.status_code is None


def test_redirect_chain_and_temporary_redirect():
    web = FakeWeb({
        "http://example.com/": {"status": 302, "location": "https://example.com/"},
        "https://example.com/": {"status": 301, "location": "https://www.example.com/home"},
        "https://www.example.com/home": {"body": html()},
    })
    r = check_health("http://example.com/", fetch=web, ssl_info=ssl_ok)
    assert {"redirect_chain", "temporary_redirect"} <= codes(r.issues)
    assert len(r.redirect_chain) == 2 and r.final_url == "https://www.example.com/home"


def test_redirect_to_other_domain_and_https_downgrade():
    web = FakeWeb({"https://example.com/": {"status": 301, "location": "http://other.org/"},
                   "http://other.org/": {"body": html()}})
    r = check_health("https://example.com/", fetch=web, ssl_info=ssl_ok)
    assert {"redirect_other_domain", "https_downgrade", "no_https"} <= codes(r.issues)


def test_plain_http_site_is_flagged():
    r = check_health("http://example.com/", fetch=FakeWeb({"http://example.com/": {"body": html()}}), ssl_info=ssl_ok)
    assert "no_https" in codes(r.issues) and r.ssl is None


@pytest.mark.parametrize("info,severity,code", [
    (SSLInfo(True, None, 10), "error", "ssl_expiring"),
    (SSLInfo(True, None, 20), "warning", "ssl_expiring_soon"),
    (SSLInfo(True, None, -2), "error", "ssl_expired"),
    (SSLInfo(False, error="certificate has expired"), "error", "ssl_invalid"),
])
def test_ssl_checks(info, severity, code):
    web = FakeWeb({"https://example.com/": {"body": html()}})
    r = check_health("https://example.com/", fetch=web, ssl_info=lambda h: info)
    assert [(i.severity, i.code) for i in r.issues] == [(severity, code)]


def test_slow_response_warning():
    web = FakeWeb({"https://example.com/": {"body": html(), "ms": 4200}})
    r = check_health("https://example.com/", fetch=web, ssl_info=ssl_ok)
    assert codes(r.issues) == {"slow_response"}


# ------------------------------------------------------------------ on-page
def test_clean_page_has_no_onpage_issues():
    m, issues, links = analyze_page("https://example.com/", html(links=["/a", "https://other.org/x"]), "https://example.com/")
    assert issues == [] and links == ["https://example.com/a"]
    assert (m["internal_links"], m["external_links"], m["h1_count"], m["images_missing_alt"]) == (1, 1, 1, 0)


def test_empty_page_reports_every_missing_element():
    _, issues, _ = analyze_page("https://example.com/", "<html><body><p>hi</p></body></html>", "https://example.com/")
    by_sev = {s: {i.code for i in issues if i.severity == s} for s in ("error", "warning", "recommendation")}
    assert by_sev["error"] == {"title_missing", "meta_description_missing", "h1_missing"}
    assert by_sev["warning"] == {"canonical_missing"}
    assert by_sev["recommendation"] == {"h2_missing", "viewport_missing"}


def test_length_and_structure_warnings():
    page = html(title="Short", desc="Too short", h1="A", imgs='<img src="1.jpg"><img src="2.jpg" alt=""><img src="3.jpg" alt="x">')
    page = page.replace("<h1>A</h1>", "<h1>A</h1><h1>B</h1>")
    _, issues, _ = analyze_page("https://example.com/", page, "https://example.com/")
    assert codes(issues) == {"title_short", "meta_description_short", "h1_multiple", "image_alt_missing"}
    alt = next(i for i in issues if i.code == "image_alt_missing")
    assert alt.detail["count"] == 1  # alt="" (decorative) is valid, only a missing attribute counts


def test_long_title_and_description():
    _, issues, _ = analyze_page("https://example.com/", html(title="T" * 80, desc="D" * 200), "https://example.com/")
    assert {"title_long", "meta_description_long"} <= codes(issues)


def test_canonical_and_robots_meta():
    page = html(canon="https://example.com/other").replace("</head>", '<meta name="robots" content="noindex, nofollow"></head>')
    _, issues, _ = analyze_page("https://example.com/", page, "https://example.com/")
    assert {"canonical_other_url", "noindex", "nofollow"} <= codes(issues)
    two = html().replace("</head>", '<link rel="canonical" href="https://example.com/x"></head>')
    assert "canonical_multiple" in codes(analyze_page("https://example.com/", two, "https://example.com/")[1])


def test_trailing_slash_and_www_canonical_is_not_flagged():
    page = html(canon="https://www.example.com/pricing/")
    assert "canonical_other_url" not in codes(analyze_page("https://example.com/pricing", page, "https://example.com/")[1])


def test_duplicate_titles_and_descriptions():
    pages = [{"url": "https://e.com/1", "title": "Same  Title", "meta_description": "Unique one"},
             {"url": "https://e.com/2", "title": "same title", "meta_description": "Unique two"},
             {"url": "https://e.com/3", "title": "Other", "meta_description": "unique one"}]
    issues = find_duplicates(pages)
    assert sorted((i.code, i.page_url) for i in issues) == [
        ("duplicate_description", "https://e.com/1"), ("duplicate_description", "https://e.com/3"),
        ("duplicate_title", "https://e.com/1"), ("duplicate_title", "https://e.com/2")]


# ------------------------------------------------------------------ crawler
def site():
    return FakeWeb({
        "https://example.com/robots.txt": {"body": "User-agent: *\nDisallow: /private", "ctype": "text/plain"},
        "https://example.com/": {"body": html(links=["/a", "/b", "/files/menu.pdf", "/private/x", "https://other.org/", "#top"])},
        "https://example.com/a": {"body": html(title="Page A - A Perfectly Reasonable Title Length", links=["/", "/c"], canon="https://example.com/a")},
        "https://example.com/c": {"body": html(title="Page C - Another Reasonable Title Length Here", canon="https://example.com/c")},
        "https://example.com/files/menu.pdf": {"status": 404},
    })


def test_crawl_finds_broken_internal_links_and_stays_on_domain():
    web = site()
    r = crawl("https://example.com/", 25, web, delay=0, sleep=lambda s: None)
    broken = {(i.page_url, i.detail["target"]) for i in r.issues if i.code == "broken_internal_link"}
    assert broken == {("https://example.com/", "https://example.com/b"), ("https://example.com/", "https://example.com/files/menu.pdf")}
    assert all(not u.startswith("https://other.org") for _, u in web.requests)           # never leaves the domain
    assert not any(u.endswith("/private/x") for _, u in web.requests)                    # robots.txt respected
    assert r.skipped_by_robots == ["https://example.com/private/x"]
    assert [p["url"] for p in r.pages if "title" in p] == ["https://example.com/", "https://example.com/a", "https://example.com/c"]


def test_crawl_respects_page_cap():
    r = crawl("https://example.com/", 2, site(), delay=0, sleep=lambda s: None)
    assert len(r.pages) == 2


def test_crawl_is_polite_between_requests():
    sleeps = []
    crawl("https://example.com/", 25, site(), delay=0.5, sleep=sleeps.append)
    assert sleeps and set(sleeps) == {0.5}


def test_crawl_head_falls_back_to_get():
    web = FakeWeb({"https://example.com/": {"body": html(links=["/x"])}})
    web.pages["https://example.com/x"] = {"status": 405, "body": "no HEAD"}
    r = crawl("https://example.com/", 1, web, delay=0, sleep=lambda s: None)
    assert [m for m, u in web.requests if u.endswith("/x")] == ["HEAD", "GET"]
    assert any(i.code == "broken_internal_link" for i in r.issues)  # GET still said 405


# --------------------------------------------------------------- PageSpeed
def psi_payload(score=0.62):
    audits = {
        "largest-contentful-paint": {"numericValue": 4600.4, "score": 0.1},
        "cumulative-layout-shift": {"numericValue": 0.05, "score": 1},
        "first-contentful-paint": {"numericValue": 1500, "score": 0.9},
        "server-response-time": {"numericValue": 900, "score": 0.4, "title": "Reduce initial server response time",
                                 "displayValue": "Root document took 900 ms", "details": {"overallSavingsMs": 300}},
        "render-blocking-resources": {"score": 0.3, "title": "Eliminate render-blocking resources",
                                      "displayValue": "Potential savings of 850 ms", "details": {"overallSavingsMs": 850}},
        "uses-http2": {"score": 1, "title": "Uses HTTP/2"},
        "some-informative-audit": {"score": None, "title": "Info"},
    }
    refs = [{"id": "server-response-time", "group": "diagnostics"}, {"id": "render-blocking-resources", "group": "load-opportunities"},
            {"id": "uses-http2", "group": "diagnostics"}, {"id": "some-informative-audit", "group": "diagnostics"},
            {"id": "largest-contentful-paint", "group": "metrics"}]
    return {"lighthouseResult": {"categories": {"performance": {"score": score, "auditRefs": refs}}, "audits": audits},
            "loadingExperience": {"metrics": {"INTERACTION_TO_NEXT_PAINT": {"percentile": 350},
                                              "CUMULATIVE_LAYOUT_SHIFT_SCORE": {"percentile": 15}}}}


def test_parse_pagespeed_response():
    r = pagespeed.parse_response(psi_payload())
    assert (r["score"], r["rating"]) == (62, "needs_improvement")
    m = r["metrics"]
    assert m["lcp_ms"] == {"value": 4600, "rating": "poor", "source": "lab"}
    assert m["inp_ms"] == {"value": 350, "rating": "needs_improvement", "source": "field"}
    assert m["cls"]["value"] == 0.15 and m["cls"]["source"] == "field" and m["cls"]["lab_value"] == 0.05
    assert m["fcp_ms"]["rating"] == "good" and m["ttfb_ms"]["rating"] == "needs_improvement"
    assert [x["id"] for x in r["recommendations"]] == ["render-blocking-resources", "server-response-time"]  # by savings, only failing audits


def test_missing_metrics_are_omitted_not_invented():
    data = {"lighthouseResult": {"categories": {"performance": {"score": 0.95, "auditRefs": []}}, "audits": {}}}
    r = pagespeed.parse_response(data)
    assert r["metrics"] == {} and r["rating"] == "good"


@pytest.mark.parametrize("score,rating", [(100, "good"), (90, "good"), (89, "needs_improvement"), (50, "needs_improvement"), (49, "poor")])
def test_score_ratings(score, rating):
    assert pagespeed.rate_score(score) == rating


@pytest.mark.parametrize("name,value,rating", [
    ("lcp_ms", 2500, "good"), ("lcp_ms", 2501, "needs_improvement"), ("lcp_ms", 4001, "poor"),
    ("inp_ms", 200, "good"), ("inp_ms", 501, "poor"), ("cls", 0.1, "good"), ("cls", 0.26, "poor"),
    ("fcp_ms", 1800, "good"), ("ttfb_ms", 1801, "poor"),
])
def test_metric_thresholds(name, value, rating):
    assert pagespeed.rate_metric(name, value) == rating


def test_no_score_is_an_error():
    with pytest.raises(pagespeed.PageSpeedError):
        pagespeed.parse_response({"lighthouseResult": {"categories": {"performance": {"score": None}}, "runtimeError": {"message": "FAILED_DOCUMENT_REQUEST"}}})


def test_missing_key_is_reported_clearly():
    with pytest.raises(pagespeed.PageSpeedNotConfigured):
        pagespeed.run_pagespeed("https://example.com", "mobile", "")


def test_request_parameters():
    seen = {}
    pagespeed.run_pagespeed("https://example.com", "desktop", "K", http_get=lambda p: seen.update(p) or psi_payload())
    assert seen == {"url": "https://example.com", "strategy": "desktop", "category": "performance", "key": "K"}


def test_api_key_never_leaks_in_errors(monkeypatch):
    monkeypatch.setattr(pagespeed.time, "sleep", lambda s: None)
    def boom(*a, **k):
        raise httpx.ConnectError("failed for https://x/runPagespeed?key=SECRET123")
    monkeypatch.setattr(pagespeed.httpx, "get", boom)
    with pytest.raises(pagespeed.PageSpeedError) as e:
        pagespeed.run_pagespeed("https://example.com", "mobile", "SECRET123")
    assert "SECRET123" not in str(e.value)
