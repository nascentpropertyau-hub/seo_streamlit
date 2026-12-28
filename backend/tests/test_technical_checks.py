"""Technical SEO checks against an in-memory fake web (no network)."""
import gzip

import httpx
import pytest

from app.services.safe_fetcher import UnsafeURLError
from app.services.technical import checks
from tests.fakeweb import FakeWeb, html

H = "https://example.com"
ROBOTS_OK = f"User-agent: *\nDisallow: /admin\nSitemap: {H}/sitemap.xml\n"


def sitemap(*urls):
    body = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
    return {"body": f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>',
            "ctype": "application/xml"}


def page(canon=None, extra=""):
    canon = canon or "{self}"
    return {"body": html(canon=canon, extra_head='<link rel="canonical" href="{canon}">' + extra)}


def site(overrides=None, urls=(f"{H}/", f"{H}/a", f"{H}/b")):
    pages = {
        f"{H}/robots.txt": {"body": ROBOTS_OK, "ctype": "text/plain"},
        f"{H}/sitemap.xml": sitemap(*urls),
        "http://example.com/": {"status": 301, "location": f"{H}/"},
        "http://www.example.com/": {"status": 301, "location": f"{H}/"},
        "https://www.example.com/": {"status": 301, "location": f"{H}/"},
        f"{H}/": {"body": html(canon=f"{H}/")},
        f"{H}/a": {"body": html(canon=f"{H}/a")},
        f"{H}/b": {"body": html(canon=f"{H}/b")},
    }
    pages.update(overrides or {})
    return FakeWeb(pages)


def scan(web, **kw):
    kw.setdefault("delay", 0)
    return checks.run_checks(f"{H}/", fetch=web, token=lambda: "tok", **kw)


def codes(out, area=None):
    return sorted(f.code for f in out.findings if area in (None, f.area))


def one(out, code):
    hits = [f for f in out.findings if f.code == code]
    assert len(hits) == 1, f"{code}: {[f.code for f in out.findings]}"
    return hits[0]


# ------------------------------------------------------------------ the happy path
def test_healthy_site_has_no_findings():
    out = scan(site())
    assert out.findings == []
    assert out.areas_run == ["robots", "sitemap", "redirects", "canonical"]
    assert out.facts["sitemap_urls"] == 3 and out.facts["pages_inspected"] == 3 and out.facts["requests"] > 8


def test_polite_delay_between_requests():
    sleeps = []
    out = checks.run_checks(f"{H}/", fetch=site(), delay=0.25, sleep=sleeps.append, token=lambda: "tok")
    assert len(sleeps) == out.facts["requests"] - 1 and set(sleeps) == {0.25}


def test_scan_is_deterministic_and_only_reads():
    web = site()
    scan(web)
    assert {m for m, _ in web.requests} <= {"GET", "HEAD"}


# ------------------------------------------------------------------ robots.txt
@pytest.mark.parametrize("robots,code,sev", [
    ({"status": 404}, "robots_missing", "warning"),
    ({"status": 500}, "robots_server_error", "error"),
    ({"status": 403}, "robots_access_denied", "warning"),
    ({"body": "<html><body>Welcome</body></html>"}, "robots_not_text", "warning"),
    ({"body": "User-agent: *\nDisallow: /\n", "ctype": "text/plain"}, "robots_blocks_all", "error"),
    ({"body": "User-agent: Googlebot\nDisallow: /\n", "ctype": "text/plain"}, "robots_blocks_googlebot", "error"),
    ({"body": "User-agent: *\nDisallow: /admin\n", "ctype": "text/plain"}, "robots_no_sitemap", "recommendation"),
])
def test_robots_findings(robots, code, sev):
    out = scan(site({f"{H}/robots.txt": robots}))
    f = one(out, code)
    assert f.severity == sev and f.area == "robots"


def test_disallow_root_with_allow_root_is_not_a_block():
    out = scan(site({f"{H}/robots.txt": {"body": f"User-agent: *\nDisallow: /\nAllow: /\nSitemap: {H}/sitemap.xml", "ctype": "text/plain"}}))
    assert "robots_blocks_all" not in codes(out)


def test_missing_robots_still_finds_default_sitemap():
    out = scan(site({f"{H}/robots.txt": {"status": 404}}))
    assert codes(out) == ["robots_missing"] and out.facts["sitemap_urls"] == 3


def test_robots_over_500kb_is_flagged():
    big = "User-agent: *\nDisallow: /x\n" + ("# padding\n" * 60000) + f"Sitemap: {H}/sitemap.xml\n"
    assert "robots_too_large" in codes(scan(site({f"{H}/robots.txt": {"body": big, "ctype": "text/plain"}})))


def test_robots_parser_rules():
    r = checks.parse_robots("""
        # comment
        User-agent: *
        User-agent: bingbot
        Disallow: /private   # trailing comment
        Allow: /private/public
        Disallow: /*.pdf$
        Disallow: /search?
        User-agent: googlebot
        Disallow: /g
        Sitemap: https://example.com/s1.xml
        Sitemap: not-a-url
        sitemap: https://example.com/s1.xml
    """)
    assert r.sitemaps == ["https://example.com/s1.xml"]
    assert not r.allowed("/private/x") and r.allowed("/private/public/page") and r.allowed("/other")
    assert not r.allowed("/files/a.pdf") and r.allowed("/files/a.pdf.html")
    assert not r.allowed("/search?q=1") and r.allowed("/search")
    assert r.allowed("/private/x", agent="googlebot") and not r.allowed("/g/1", agent="googlebot")
    assert not r.allowed("/private/x", agent="bingbot")


# ------------------------------------------------------------------ sitemap
def test_no_sitemap_anywhere():
    out = scan(site({f"{H}/robots.txt": {"body": "User-agent: *\nDisallow:\n", "ctype": "text/plain"}, f"{H}/sitemap.xml": {"status": 404}}))
    assert set(codes(out, "sitemap")) == {"sitemap_missing"} and one(out, "sitemap_missing").severity == "warning"
    assert out.facts.get("sitemap_urls") is None
    assert "canonical_missing" not in codes(out)          # homepage is still inspected


def test_sitemap_index_xml_fallback():
    out = scan(site({f"{H}/robots.txt": {"body": "User-agent: *\nDisallow:\n", "ctype": "text/plain"}, f"{H}/sitemap.xml": {"status": 404},
                     f"{H}/sitemap_index.xml": sitemap(f"{H}/", f"{H}/a")}))
    assert codes(out) == ["robots_no_sitemap"] and out.facts["sitemap_urls"] == 2


def test_broken_default_sitemap_is_invalid_not_missing():
    out = scan(site({f"{H}/robots.txt": {"body": "User-agent: *\nDisallow:\n", "ctype": "text/plain"},
                     f"{H}/sitemap.xml": {"body": "<urlset><url><loc>x</url>", "ctype": "application/xml"}}))
    assert "sitemap_invalid" in codes(out) and "sitemap_missing" not in codes(out)


def test_declared_sitemap_404_is_an_error():
    out = scan(site({f"{H}/sitemap.xml": {"status": 404}}))
    f = one(out, "sitemap_not_found")
    assert f.severity == "error" and f.url == f"{H}/sitemap.xml"


@pytest.mark.parametrize("entry,code", [
    ({"body": "<urlset><url><loc>https://example.com/</url>", "ctype": "application/xml"}, "sitemap_invalid"),
    ({"body": "<?xml version='1.0'?><html><body/></html>", "ctype": "application/xml"}, "sitemap_invalid"),
    ({"body": "<!DOCTYPE html><html><body>Not found</body></html>"}, "sitemap_is_html"),
    ({"body": '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>', "ctype": "application/xml"}, "sitemap_empty"),
    ({"status": 503}, "sitemap_http_error"),
])
def test_sitemap_file_errors(entry, code):
    out = scan(site({f"{H}/sitemap.xml": entry}))
    assert one(out, code).severity == "error"


def test_sitemap_with_entity_declaration_is_refused():
    bomb = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
            '<urlset><url><loc>&b;</loc></url></urlset>')
    out = scan(site({f"{H}/sitemap.xml": {"body": bomb, "ctype": "application/xml"}}))
    f = one(out, "sitemap_invalid")
    assert "DOCTYPE" in f.message


def test_gzip_sitemap_is_read_and_zip_bomb_is_refused():
    ok = gzip.compress(sitemap(f"{H}/", f"{H}/a")["body"].encode())
    out = scan(site({f"{H}/sitemap.xml": {"body": ok, "ctype": "application/gzip"}}))
    assert out.findings == [] and out.facts["sitemap_urls"] == 2
    bomb = gzip.compress(b"<urlset>" + b"<!-- -->" * 1 + b"0" * (51 * 1024 * 1024))
    out = scan(site({f"{H}/sitemap.xml": {"body": bomb, "ctype": "application/gzip"}}))
    assert "sitemap_too_large" in codes(out)
    out = scan(site({f"{H}/sitemap.xml": {"body": b"\x1f\x8bnot really gzip", "ctype": "application/gzip"}}))
    assert "sitemap_invalid" in codes(out)


def test_sitemap_over_50000_urls():
    big = sitemap(*[f"{H}/p{i}" for i in range(50001)])
    out = scan(site({f"{H}/sitemap.xml": big}), sample_urls=3, sample_pages=1)
    assert one(out, "sitemap_too_many_urls").severity == "error"


def test_sitemap_index_reads_children_and_limits():
    index = {"body": '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                     + "".join(f"<sitemap><loc>{H}/s{i}.xml</loc></sitemap>" for i in range(7)) + "</sitemapindex>", "ctype": "application/xml"}
    pages = {f"{H}/sitemap.xml": index}
    for i in range(7):
        pages[f"{H}/s{i}.xml"] = sitemap(f"{H}/a")
    out = scan(site(pages), sample_urls=2, sample_pages=1)
    assert out.facts["sitemap_files"] == 6 and out.facts["sitemap_urls"] == 5
    assert one(out, "sitemap_index_partial").severity == "recommendation"
    assert "sitemap_duplicates" in codes(out)


def test_sitemap_url_problems():
    out = scan(site(urls=(f"{H}/", f"{H}/a", f"{H}/a", "https://other.org/x", "http://example.com/old")))
    assert one(out, "sitemap_other_domain").detail["count"] == 1
    assert one(out, "sitemap_http_urls").detail["count"] == 1
    assert one(out, "sitemap_duplicates").detail["duplicates"] == 1
    assert one(out, "sitemap_other_domain").url is None            # stable fingerprint


def test_sampled_sitemap_urls_are_status_checked():
    urls = (f"{H}/", f"{H}/gone", f"{H}/boom", f"{H}/moved", f"{H}/admin/x", f"{H}/denied")
    out = scan(site({f"{H}/gone": {"status": 404}, f"{H}/boom": {"status": 500}, f"{H}/moved": {"status": 301, "location": f"{H}/a"},
                     f"{H}/admin/x": {"body": html()}, f"{H}/denied": {"status": 410}}, urls=urls), sample_urls=10)
    nf = sorted(f.url for f in out.findings if f.code == "sitemap_url_not_found")
    assert nf == [f"{H}/denied", f"{H}/gone"]
    assert one(out, "sitemap_url_server_error").url == f"{H}/boom"
    f = one(out, "sitemap_url_redirects")
    assert f.severity == "warning" and f.detail["final_url"] == f"{H}/a"
    assert one(out, "sitemap_url_blocked_by_robots").url == f"{H}/admin/x"
    assert out.facts["sitemap_urls_checked"] == 6


def test_sample_is_limited_and_spread():
    urls = [f"{H}/p{i}" for i in range(200)]
    web = site({f"{H}/p{i}": {"body": html(canon=f"{H}/p{i}")} for i in range(200)}, urls=urls)
    out = scan(web, sample_urls=10, sample_pages=1)
    probed = [u for m, u in web.requests if m == "HEAD" and "/p" in u]
    assert len(probed) == 10 and probed[0] == f"{H}/p0" and probed[-1] == f"{H}/p180"
    assert out.facts["sitemap_urls_checked"] == 10


def test_site_that_blocks_bots_gets_one_summary_not_many_errors():
    urls = [f"{H}/p{i}" for i in range(6)]
    out = scan(site({f"{H}/p{i}": {"status": 403} for i in range(6)}, urls=urls), sample_urls=6)
    assert one(out, "bot_blocked").severity == "warning"
    assert not [f for f in out.findings if f.code.startswith("sitemap_url_")]


def test_head_refused_falls_back_to_get():
    calls = []

    def fetch(url, method="GET", **kw):
        calls.append((method, url))
        base = site()
        if method == "HEAD" and url.endswith("/a"):
            from app.services.safe_fetcher import FetchResult
            return FetchResult(url, url, 405, {}, b"", [], False, 5)
        return base(url, method=method, **kw)
    out = checks.run_checks(f"{H}/", fetch=fetch, delay=0, token=lambda: "tok")
    assert ("GET", f"{H}/a") in calls and "sitemap_url_client_error" not in codes(out)


# ------------------------------------------------------------------ redirects
def test_variants_that_do_not_consolidate():
    out = scan(site({"https://www.example.com/": {"body": html(canon="https://www.example.com/")}}))
    f = one(out, "variants_not_consolidated")
    assert f.severity == "error" and set(f.detail["finals"].values()) == {f"{H}/", "https://www.example.com/"}


def test_http_served_without_https_redirect():
    out = scan(site({"http://example.com/": {"body": html()}}))
    assert one(out, "http_not_redirected").url == "http://example.com/"
    assert "variants_not_consolidated" in codes(out)


def test_redirect_chain_and_temporary_redirect():
    out = scan(site({"http://example.com/": {"status": 302, "location": "http://www.example.com/"}}))
    assert one(out, "redirect_chain").url == "http://example.com/"
    t = one(out, "redirect_temporary")
    assert t.detail["status"] == 302 and t.severity == "warning"
    assert "variants_not_consolidated" not in codes(out)


def test_redirect_loop_and_unreachable_variant():
    base = site()

    def fetch(url, method="GET", **kw):
        if url == "http://www.example.com/":
            raise UnsafeURLError("too many redirects (more than 5)")
        if url == "https://www.example.com/":
            raise httpx.ConnectError("refused")
        return base(url, method=method, **kw)
    out = checks.run_checks(f"{H}/", fetch=fetch, delay=0, token=lambda: "tok")
    assert one(out, "redirect_loop").url == "http://www.example.com/"
    v = one(out, "variant_unreachable")
    assert v.severity == "recommendation" and "connection failed" in v.message


def test_variant_ending_on_error_page():
    out = scan(site({"http://example.com/": {"status": 301, "location": f"{H}/dead"}, f"{H}/dead": {"status": 500}}))
    assert one(out, "variant_error").detail["status"] == 500


@pytest.mark.parametrize("entry,code", [
    ({"body": html()}, "soft_404"),
    ({"status": 302, "location": f"{H}/"}, "soft_404"),
    ({"status": 500}, "error_page_server_error"),
])
def test_missing_page_must_answer_404(entry, code):
    out = scan(site({f"{H}/seo-check-tok": entry}))
    f = one(out, code)
    assert f.severity == "warning" and f.url == f"{H}/"            # stable url: no new alert on every scan
    assert f.detail["probe"].endswith("seo-check-tok")


# ------------------------------------------------------------------ canonical and noindex
def test_canonical_problems_on_homepage():
    cases = [
        (html(canon="https://other.org/"), "canonical_other_domain", "warning"),
        (html(canon="http://example.com/"), "canonical_http_on_https", "warning"),
        (html(canon=f"{H}/a"), "canonical_points_elsewhere", "warning"),
        (html(extra_head=""), "canonical_missing", "recommendation"),
        (html(extra_head='<link rel="canonical" href="">'), "canonical_empty", "error"),
        (html(extra_head='<link rel="canonical" href="javascript:x">'), "canonical_invalid", "error"),
        (html(extra_head=f'<link rel="canonical" href="{H}/"><link rel="canonical" href="{H}/zzz">'), "canonical_multiple", "error"),
        (html(extra_head="").replace("<h1>", f'<link rel="canonical" href="{H}/"><h1>'), "canonical_not_in_head", "warning"),
    ]
    for body, code, sev in cases:
        out = scan(site({f"{H}/": {"body": body}}), sample_pages=1)
        f = one(out, code)
        assert (f.severity, f.area) == (sev, "canonical"), code


def test_canonical_variants_that_are_the_same_page():
    for canon in (f"{H}", "/", "HTTPS://EXAMPLE.COM/", f"{H}/#top"):
        out = scan(site({f"{H}/": {"body": html(canon=canon)}}), sample_pages=1)
        assert out.findings == [], canon


def test_sitemap_page_whose_canonical_is_elsewhere_and_target_is_dead():
    out = scan(site({f"{H}/a": {"body": html(canon=f"{H}/gone")}, f"{H}/gone": {"status": 404}}))
    assert one(out, "sitemap_non_canonical").url == f"{H}/a"
    bad = one(out, "canonical_target_bad")
    assert bad.severity == "error" and "HTTP 404" in bad.message


def test_canonical_target_that_redirects_is_bad():
    out = scan(site({f"{H}/a": {"body": html(canon=f"{H}/old")}, f"{H}/old": {"status": 301, "location": f"{H}/b"}}))
    assert "redirects elsewhere" in one(out, "canonical_target_bad").message


def test_noindex_homepage_and_noindex_sitemap_page():
    out = scan(site({f"{H}/": {"body": html(extra_head='<link rel="canonical" href="{canon}"><meta name="robots" content="noindex, follow">')},
                     f"{H}/a": {"body": html(canon=f"{H}/a"), "headers": {"x-robots-tag": "NOINDEX"}},
                     f"{H}/b": {"body": html(canon=f"{H}/b", extra_head='<link rel="canonical" href="{canon}"><meta name="googlebot" content="noindex">')}}))
    assert one(out, "homepage_noindex").severity == "error"
    assert sorted(f.url for f in out.findings if f.code == "sitemap_noindex_page") == [f"{H}/a", f"{H}/b"]


def test_pages_that_fail_are_not_reported_twice():
    out = scan(site({f"{H}/a": {"status": 404}}))
    assert codes(out) == ["sitemap_url_not_found"]


def test_page_inspection_limit_is_respected():
    urls = [f"{H}/p{i}" for i in range(30)]
    web = site({f"{H}/p{i}": {"body": html(canon=f"{H}/p{i}")} for i in range(30)}, urls=urls)
    out = scan(web, sample_urls=30, sample_pages=5)
    assert out.facts["pages_inspected"] == 5
    assert sum(1 for m, u in web.requests if m == "GET" and u.startswith(f"{H}/p")) == 4


# ------------------------------------------------------------------ site down and safety
def test_site_down_gives_one_finding_and_skips_the_rest():
    def fetch(url, **kw):
        raise httpx.ConnectError("refused")
    out = checks.run_checks(f"{H}/", fetch=fetch, delay=0)
    assert [(f.code, f.severity, f.area) for f in out.findings] == [("site_unreachable", "error", "site")]
    assert out.areas_run == ["site"] and out.facts["requests"] == 2


def test_blocked_destination_is_reported_not_followed():
    def fetch(url, **kw):
        raise UnsafeURLError("example.com resolves to a non-public address")
    out = checks.run_checks(f"{H}/", fetch=fetch, delay=0)
    f = one(out, "site_unreachable")
    assert "blocked for safety" in f.message


def test_robots_failure_alone_does_not_hide_the_rest():
    base = site()

    def fetch(url, method="GET", **kw):
        if url.endswith("/robots.txt"):
            raise httpx.ReadTimeout("slow")
        return base(url, method=method, **kw)
    out = checks.run_checks(f"{H}/", fetch=fetch, delay=0, token=lambda: "tok")
    assert codes(out) == ["robots_unreachable"] and out.facts["sitemap_urls"] == 3
