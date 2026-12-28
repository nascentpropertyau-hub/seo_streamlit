"""Technical SEO checks for one website: robots.txt, sitemap, redirects, canonical tags.

Pure logic: every request goes through an injected `fetch` (the SSRF-safe fetcher in production, a fake in tests),
so nothing here touches the database. Each finding says what was observed; nothing is guessed.
"""
import re
import secrets
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from app.services.safe_fetcher import FetchResult, UnsafeURLError, fetch as safe_fetch
from app.services.url_normalizer import InvalidURL, normalize_domain

MAX_SITEMAP_URLS = 50_000                  # sitemap protocol limit per file
MAX_SITEMAP_BYTES = 10 * 1024 * 1024       # download cap per sitemap file
MAX_SITEMAP_UNPACKED = 50 * 1024 * 1024    # protocol limit, also our zip-bomb guard
MAX_CHILD_SITEMAPS = 5
MAX_TOTAL_URLS = 200_000
ROBOTS_MAX_BYTES = 500 * 1024              # Google reads only this much of robots.txt
PAGE_MAX_BYTES = 1024 * 1024
MAX_CANONICAL_TARGET_CHECKS = 10
MAX_SAMPLE = 50
MAX_PAGES = 20
BOT_BLOCK_STATUSES = (401, 403, 429)


@dataclass
class Finding:
    area: str        # site | robots | sitemap | redirects | canonical
    severity: str    # error | warning | recommendation
    code: str
    message: str
    url: str | None = None
    detail: dict | None = None


@dataclass
class Outcome:
    findings: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    areas_run: list = field(default_factory=list)


# --------------------------------------------------------------------------- small helpers
class Net:
    """Wraps fetch: counts requests, waits politely between them, and turns network failures into values."""

    def __init__(self, fetch, delay: float, sleep):
        self.fetch, self.delay, self.sleep, self.count = fetch, delay, sleep, 0

    def get(self, url: str, method: str = "GET", **kw):
        """Returns (FetchResult | None, problem | None). problem: 'unsafe', 'loop', 'timeout' or 'connection'."""
        if self.count and self.delay:
            self.sleep(self.delay)
        self.count += 1
        try:
            return self.fetch(url, method=method, timeout=kw.pop("timeout", 15.0), retries=kw.pop("retries", 1), **kw), None
        except UnsafeURLError as exc:
            return None, ("loop" if "too many redirects" in str(exc) else "unsafe")
        except httpx.TimeoutException:
            return None, "timeout"
        except httpx.HTTPError:
            return None, "connection"

    def probe(self, url: str):
        """HEAD, falling back to GET for servers that refuse HEAD."""
        r, problem = self.get(url, "HEAD", max_bytes=1024)
        if r is not None and r.status_code in (405, 501):
            r, problem = self.get(url, "GET", max_bytes=64 * 1024)
        return r, problem


def why(problem: str | None) -> str:
    return {"unsafe": "blocked for safety: not a public web address", "loop": "too many redirects",
            "timeout": "the request timed out", "connection": "connection failed"}.get(problem or "", problem or "unknown error")


def _key(url: str) -> str:
    """Comparable form of a URL: lower-case host, no fragment, no default port, no trailing slash."""
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower()
    port = f":{p.port}" if p.port and not ((p.scheme == "http" and p.port == 80) or (p.scheme == "https" and p.port == 443)) else ""
    path = p.path.rstrip("/") or ""
    return urlunsplit((p.scheme.lower(), host + port, path, p.query, ""))


def _domain(url: str) -> str | None:
    try:
        return normalize_domain(url)
    except (InvalidURL, ValueError):
        return None


def _looks_like_html(r: FetchResult) -> bool:
    ctype = (r.headers.get("content-type") or "").lower()
    head = r.body[:300].lstrip().lower()
    return "text/html" in ctype or head.startswith(b"<!doctype html") or head.startswith(b"<html")


def _spread(items: list, n: int) -> list:
    """n items spread evenly over the list (deterministic, so repeated scans check the same URLs)."""
    if len(items) <= n:
        return list(items)
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


# --------------------------------------------------------------------------- robots.txt
@dataclass
class Robots:
    fetched: bool = False
    status: int | None = None
    sitemaps: list = field(default_factory=list)
    groups: list = field(default_factory=list)     # [(agents[], [(allow: bool, pattern)])]

    def rules_for(self, agent: str = "*") -> list:
        agent = agent.lower()
        exact = [r for agents, r in self.groups if agent in agents]
        if exact:
            return [x for rules in exact for x in rules]
        return [x for agents, r in self.groups if "*" in agents for x in r]

    def allowed(self, path: str, agent: str = "*") -> bool:
        best_len, allow = -1, True
        for is_allow, pattern in self.rules_for(agent):
            if not pattern:
                continue
            if _pattern_matches(pattern, path) and (len(pattern) > best_len or (len(pattern) == best_len and is_allow)):
                best_len, allow = len(pattern), is_allow
        return allow


def _pattern_matches(pattern: str, path: str) -> bool:
    regex = "".join(".*" if ch == "*" else "$" if ch == "$" else re.escape(ch) for ch in pattern)
    return re.match(regex, path) is not None


def parse_robots(text: str) -> Robots:
    robots, agents, rules, in_rules = Robots(fetched=True), [], [], False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        name, value = (x.strip() for x in line.split(":", 1))
        name = name.lower()
        if name == "sitemap":
            if value.lower().startswith(("http://", "https://")) and value not in robots.sitemaps:
                robots.sitemaps.append(value)
        elif name == "user-agent":
            if in_rules:
                robots.groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(value.lower())
        elif name in ("allow", "disallow"):
            in_rules = True
            rules.append((name == "allow", value))
    if agents:
        robots.groups.append((agents, rules))
    return robots


def check_robots(net: Net, origin: str, out: Outcome) -> Robots:
    url = origin + "/robots.txt"
    add = lambda sev, code, msg, **d: out.findings.append(Finding("robots", sev, code, msg, url, d or None))  # noqa: E731
    r, problem = net.get(url, max_bytes=ROBOTS_MAX_BYTES + 1024)
    if r is None:
        add("error", "robots_unreachable", f"robots.txt could not be fetched ({why(problem)}).")
        return Robots()
    sc = r.status_code
    out.facts["robots_status"] = sc
    if sc in (404, 410):
        add("warning", "robots_missing", "There is no robots.txt. Search engines will crawl everything; add one that also points to your sitemap.")
        return Robots(status=sc)
    if sc >= 500:
        add("error", "robots_server_error", f"robots.txt returns HTTP {sc}. A failing robots.txt can stop search engines from crawling the site.", status=sc)
        return Robots(status=sc)
    if sc >= 400:
        add("warning", "robots_access_denied", f"robots.txt returns HTTP {sc}. It may be blocked for automated checks or crawlers.", status=sc)
        return Robots(status=sc)
    if _looks_like_html(r):
        add("warning", "robots_not_text", "robots.txt returns a web page instead of a plain-text file (often a catch-all or soft-404 page). It will be ignored.")
        return Robots(status=sc)
    if r.truncated or len(r.body) > ROBOTS_MAX_BYTES:
        add("warning", "robots_too_large", "robots.txt is larger than 500 KB; search engines read only the first 500 KB.")
    robots = parse_robots(r.text)
    robots.status = sc
    star = robots.rules_for("*")
    if any(not a and p == "/" for a, p in star) and not any(a and p == "/" for a, p in star):
        add("error", "robots_blocks_all", "robots.txt tells all search engines not to crawl the entire site (Disallow: /).")
    elif robots.rules_for("googlebot") != star and any(not a and p == "/" for a, p in robots.rules_for("googlebot")):
        add("error", "robots_blocks_googlebot", "robots.txt tells Googlebot not to crawl the entire site (Disallow: /).")
    if not robots.sitemaps:
        add("recommendation", "robots_no_sitemap", "robots.txt does not list a sitemap. Add a 'Sitemap: https://...' line.")
    out.facts["robots_sitemaps"] = len(robots.sitemaps)
    return robots


# --------------------------------------------------------------------------- sitemap
def _unpack(body: bytes) -> tuple[bytes, bool]:
    """Un-gzip if needed. Returns (data, too_large). Bounded so a zip bomb cannot exhaust memory."""
    if body[:2] != b"\x1f\x8b":
        return body, False
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = d.decompress(body, MAX_SITEMAP_UNPACKED)
    except zlib.error:
        raise ValueError("the file is not valid gzip")
    return data, bool(d.unconsumed_tail)


def parse_sitemap(data: bytes) -> tuple[str, list[str]]:
    """Returns ('urlset' | 'sitemapindex', [loc, ...]). Raises ValueError for anything else.
    DTDs and entities are refused outright: a sitemap never needs them and they enable XML bombs."""
    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in data[:65536].lower():
        raise ValueError("it contains a DOCTYPE/ENTITY declaration, which is not allowed")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(f"not valid XML ({exc})")
    kind = root.tag.split("}")[-1]
    if kind not in ("urlset", "sitemapindex"):
        raise ValueError(f"the root element is <{kind}>, not <urlset> or <sitemapindex>")
    locs = []
    for el in root.iter():
        if el.tag.split("}")[-1] == "loc" and el.text and el.text.strip():
            locs.append(el.text.strip())
            if len(locs) > MAX_SITEMAP_URLS + 1:
                break
    return kind, locs


def _read_sitemap(net: Net, url: str, out: Outcome):
    """Fetch and parse one sitemap file. Returns (kind, locs) or None (a finding was added)."""
    add = lambda sev, code, msg, **d: out.findings.append(Finding("sitemap", sev, code, msg, url, d or None))  # noqa: E731
    r, problem = net.get(url, max_bytes=MAX_SITEMAP_BYTES, timeout=25.0)
    if r is None:
        add("error", "sitemap_unreachable", f"The sitemap could not be fetched ({why(problem)}).")
        return None
    if r.status_code in (404, 410):
        add("error", "sitemap_not_found", f"The sitemap returns HTTP {r.status_code}.", status=r.status_code)
        return None
    if r.status_code in BOT_BLOCK_STATUSES:
        add("warning", "sitemap_access_denied", f"The sitemap returns HTTP {r.status_code}: it may block automated checks.", status=r.status_code)
        return None
    if r.status_code >= 400:
        add("error", "sitemap_http_error", f"The sitemap returns HTTP {r.status_code}.", status=r.status_code)
        return None
    if r.truncated:
        add("warning", "sitemap_truncated", "The sitemap is larger than 10 MB, so it was not read in full. It exceeds the sitemap size limits.")
        return None
    if r.body[:300].lstrip().lower().startswith((b"<!doctype html", b"<html")):
        add("error", "sitemap_is_html", "The sitemap address returns a web page, not XML (often a soft-404 or a redirect to the homepage).")
        return None
    try:
        data, too_large = _unpack(r.body)
        if too_large:
            add("error", "sitemap_too_large", "The sitemap is larger than 50 MB when unpacked (the protocol limit).")
            return None
        kind, locs = parse_sitemap(data)
    except ValueError as exc:
        add("error", "sitemap_invalid", f"The sitemap cannot be read: {exc}.")
        return None
    if len(locs) > MAX_SITEMAP_URLS:
        add("error", "sitemap_too_many_urls", f"The sitemap lists more than {MAX_SITEMAP_URLS:,} URLs (the limit per file). Split it into several files.")
        locs = locs[:MAX_SITEMAP_URLS]
    return kind, locs


def check_sitemap(net: Net, origin: str, site_domain: str, robots: Robots, out: Outcome) -> list[str]:
    """Returns the de-duplicated on-domain URLs found in the sitemap(s)."""
    declared = list(robots.sitemaps[:MAX_CHILD_SITEMAPS])
    candidates = declared or [origin + "/sitemap.xml"]
    files, tried = [], []
    for u in candidates:
        res = _read_sitemap(net, u, out)
        tried.append(u)
        if res is not None:
            files.append((u, res))
    if not declared and not files:
        first = [f for f in out.findings if f.area == "sitemap" and f.url == candidates[0]]
        if first and all(f.code == "sitemap_not_found" for f in first):
            # nothing at /sitemap.xml: look for the other common name before concluding there is none
            out.findings = [f for f in out.findings if f not in first]
            alt = origin + "/sitemap_index.xml"
            res = _read_sitemap(net, alt, out)
            if res is not None:
                files.append((alt, res))
            else:
                alt_f = [f for f in out.findings if f.area == "sitemap" and f.url == alt]
                if all(f.code == "sitemap_not_found" for f in alt_f):
                    out.findings = [f for f in out.findings if f not in alt_f]
                    out.findings.append(Finding("sitemap", "warning", "sitemap_missing",
                                                "No sitemap was found (checked robots.txt, /sitemap.xml and /sitemap_index.xml). "
                                                "A sitemap helps search engines find all your pages.", origin + "/sitemap.xml"))
                return []
        else:
            return []
    if not files:                      # declared sitemap(s) all unreadable: the findings say why; nothing was evaluated
        return []
    urls, seen_children = [], 0
    for src, (kind, locs) in list(files):
        if kind == "sitemapindex":
            for child in locs[:MAX_CHILD_SITEMAPS]:
                seen_children += 1
                res = _read_sitemap(net, child, out)
                if res and res[0] == "urlset":
                    urls.extend((child, u) for u in res[1])
            if len(locs) > MAX_CHILD_SITEMAPS:
                out.findings.append(Finding("sitemap", "recommendation", "sitemap_index_partial",
                                            f"The sitemap index lists {len(locs)} files; only the first {MAX_CHILD_SITEMAPS} were checked.", src))
        else:
            urls.extend((src, u) for u in locs)
        if len(urls) > MAX_TOTAL_URLS:
            urls = urls[:MAX_TOTAL_URLS]
            break
    out.facts["sitemap_files"] = len(files) + seen_children
    total = len(urls)
    all_locs = [u for _, u in urls]
    out.facts["sitemap_urls"] = total
    if total == 0 and not any(f.area == "sitemap" and f.severity == "error" for f in out.findings):
        out.findings.append(Finding("sitemap", "error", "sitemap_empty", "The sitemap exists but lists no URLs.", files[0][0] if files else None))
    uniq = list(dict.fromkeys(all_locs))
    if len(uniq) < total:
        out.findings.append(Finding("sitemap", "recommendation", "sitemap_duplicates", f"{total - len(uniq)} URL(s) are listed more than once.",
                                    None, {"duplicates": total - len(uniq)}))
    other = [u for u in uniq if _domain(u) != site_domain]
    if other:
        out.findings.append(Finding("sitemap", "warning", "sitemap_other_domain",
                                    f"{len(other)} sitemap URL(s) are on a different domain than the website (search engines ignore them).",
                                    None, {"count": len(other), "examples": other[:3]}))
    on_domain = [u for u in uniq if u not in set(other)]
    if origin.startswith("https://"):
        insecure = [u for u in on_domain if u.lower().startswith("http://")]
        if insecure:
            out.findings.append(Finding("sitemap", "warning", "sitemap_http_urls",
                                        f"{len(insecure)} sitemap URL(s) use http:// although the site uses https.",
                                        None, {"count": len(insecure), "examples": insecure[:3]}))
    return on_domain


def check_sitemap_urls(net: Net, urls: list[str], robots: Robots, n: int, out: Outcome) -> list[str]:
    """Status-check an evenly spread sample of sitemap URLs. Returns the sample."""
    sample = _spread(urls, max(0, min(n, MAX_SAMPLE)))
    out.facts["sitemap_urls_checked"] = len(sample)
    out.facts["checked_urls"] = list(dict.fromkeys(out.facts.get("checked_urls", []) + sample))
    results = []
    for u in sample:
        if not robots.allowed(urlsplit(u).path or "/"):
            out.findings.append(Finding("sitemap", "warning", "sitemap_url_blocked_by_robots",
                                        "This sitemap URL is blocked by robots.txt, so it cannot be crawled.", u))
        r, problem = net.probe(u)
        results.append((u, r, problem))
    blocked = [x for x in results if x[1] is not None and x[1].status_code in BOT_BLOCK_STATUSES]
    if results and len(blocked) * 2 >= len(results):
        out.findings.append(Finding("sitemap", "warning", "bot_blocked",
                                    f"{len(blocked)} of {len(results)} sampled pages answered HTTP 401/403/429. The site seems to block automated checks, "
                                    "so page-level results are incomplete.", None, {"count": len(blocked)}))
        return sample
    for u, r, problem in results:
        if r is None:
            out.findings.append(Finding("sitemap", "error", "sitemap_url_unreachable", f"This sitemap URL could not be fetched ({why(problem)}).", u))
        elif r.status_code in (404, 410):
            out.findings.append(Finding("sitemap", "error", "sitemap_url_not_found", f"This sitemap URL returns HTTP {r.status_code}. Remove it or fix the page.", u, {"status": r.status_code}))
        elif r.status_code >= 500:
            out.findings.append(Finding("sitemap", "error", "sitemap_url_server_error", f"This sitemap URL returns HTTP {r.status_code}.", u, {"status": r.status_code}))
        elif r.status_code >= 400 and r.status_code not in BOT_BLOCK_STATUSES:
            out.findings.append(Finding("sitemap", "error", "sitemap_url_client_error", f"This sitemap URL returns HTTP {r.status_code}.", u, {"status": r.status_code}))
        elif r.redirect_chain:
            out.findings.append(Finding("sitemap", "warning", "sitemap_url_redirects", f"This sitemap URL redirects to {r.final_url}. List the final URL instead.", u,
                                        {"final_url": r.final_url, "hops": len(r.redirect_chain)}))
    return sample


# --------------------------------------------------------------------------- redirects
def check_redirects(net: Net, origin: str, host: str, out: Outcome, token=lambda: secrets.token_hex(6)) -> None:
    bare = host[4:] if host.startswith("www.") else host
    variants = [f"http://{bare}/", f"http://www.{bare}/", f"https://{bare}/", f"https://www.{bare}/"]
    finals, reachable = {}, 0
    for v in variants:
        r, problem = net.probe(v)
        if r is None:
            if problem == "loop":
                out.findings.append(Finding("redirects", "error", "redirect_loop", "This address redirects in a loop (more than 5 redirects).", v))
            else:
                out.findings.append(Finding("redirects", "recommendation", "variant_unreachable",
                                            f"{v} cannot be reached ({why(problem)}). Visitors who type this version will not get to the site.", v))
            continue
        reachable += 1
        finals[v] = r
        if r.status_code >= 400 and r.status_code not in BOT_BLOCK_STATUSES:
            out.findings.append(Finding("redirects", "error", "variant_error", f"{v} ends on HTTP {r.status_code}.", v, {"status": r.status_code, "final_url": r.final_url}))
        if len(r.redirect_chain) >= 2:
            out.findings.append(Finding("redirects", "warning", "redirect_chain", f"{v} takes {len(r.redirect_chain)} redirects to reach {r.final_url}. Redirect straight to the final URL.",
                                        v, {"chain": [b for _, _, b in r.redirect_chain]}))
        if r.redirect_chain and r.redirect_chain[0][0] in (302, 303, 307):
            out.findings.append(Finding("redirects", "warning", "redirect_temporary",
                                        f"{v} uses a temporary redirect (HTTP {r.redirect_chain[0][0]}). Use 301/308 for a permanent move.", v, {"status": r.redirect_chain[0][0]}))
        if v.startswith("http://") and r.final_url.lower().startswith("http://"):
            out.findings.append(Finding("redirects", "error", "http_not_redirected",
                                        f"{v} is served over plain http and does not redirect to https.", v, {"final_url": r.final_url}))
    ok = {v: r for v, r in finals.items() if r.status_code < 400}
    distinct = {_key(r.final_url) for r in ok.values()}
    out.facts["redirect_variants_reachable"] = reachable
    if len(distinct) > 1:
        out.findings.append(Finding("redirects", "error", "variants_not_consolidated",
                                    "The four versions of the address (http/https, with/without www) do not all lead to one final URL, "
                                    "so search engines may see duplicate sites.",
                                    None, {"finals": {v: r.final_url for v, r in ok.items()}}))
    # a page that does not exist must answer 404, not 200
    probe_url = f"{origin}/seo-check-{token()}"
    r, problem = net.get(probe_url, max_bytes=16 * 1024)
    if r is not None:
        if r.status_code < 400 and r.redirect_chain:
            out.findings.append(Finding("redirects", "warning", "soft_404",
                                        f"A page that does not exist redirects to {r.final_url} instead of answering 404.", origin + "/", {"probe": probe_url}))
        elif r.status_code == 200:
            out.findings.append(Finding("redirects", "warning", "soft_404",
                                        "A page that does not exist answers HTTP 200 instead of 404 (a 'soft 404'). Search engines may index empty pages.", origin + "/", {"probe": probe_url}))
        elif r.status_code >= 500:
            out.findings.append(Finding("redirects", "warning", "error_page_server_error",
                                        f"A page that does not exist causes a server error (HTTP {r.status_code}) instead of a 404.", origin + "/", {"probe": probe_url}))


# --------------------------------------------------------------------------- canonical / noindex
def _rel_has(value, word: str) -> bool:
    vals = value if isinstance(value, list) else [value or ""]
    return any(word in str(v).lower().split() for v in vals)


def inspect_page(html_text: str, headers: dict) -> dict:
    soup = BeautifulSoup(html_text, "html.parser")
    links = [t for t in soup.find_all("link") if _rel_has(t.get("rel"), "canonical")]
    in_head = [t for t in links if t.find_parent("head") is not None]
    noindex = any("noindex" in (m.get("content") or "").lower() for m in soup.find_all("meta")
                  if (m.get("name") or "").lower() in ("robots", "googlebot"))
    noindex = noindex or "noindex" in (headers.get("x-robots-tag") or "").lower()
    return {"canonicals": [(t.get("href") or "").strip() for t in links], "in_head": len(in_head), "noindex": noindex}


def check_canonical(net: Net, home_url: str, urls: list[str], site_domain: str, max_pages: int, out: Outcome) -> None:
    pages = [home_url] + [u for u in urls if _key(u) != _key(home_url)]
    pages = pages[:max(1, min(max_pages, MAX_PAGES))]
    in_sitemap = {_key(u) for u in urls}
    out.facts["checked_urls"] = list(dict.fromkeys(out.facts.get("checked_urls", []) + pages))
    target_checks, checked = 0, 0
    for page in pages:
        is_home = page == home_url
        r, problem = net.get(page, max_bytes=PAGE_MAX_BYTES)
        if r is None or r.status_code != 200 or not _looks_like_html(r):
            continue       # status problems are reported by the sitemap/redirect checks; nothing to read here
        checked += 1
        info = inspect_page(r.text, r.headers)
        url = r.final_url
        add = lambda sev, code, msg, **d: out.findings.append(Finding("canonical", sev, code, msg, page, d or None))  # noqa: E731
        if info["noindex"]:
            if is_home:
                add("error", "homepage_noindex", "The homepage tells search engines not to index it (noindex).")
            elif _key(page) in in_sitemap:
                add("error", "sitemap_noindex_page", "This page is listed in the sitemap but has a noindex directive.")
        cans = [c for c in info["canonicals"]]
        distinct = list(dict.fromkeys(cans))
        if not cans:
            add("recommendation", "canonical_missing", "The page has no canonical tag. A self-referencing canonical protects against duplicate URLs.")
            continue
        if len(distinct) > 1:
            add("error", "canonical_multiple", "The page declares more than one different canonical URL; search engines may ignore all of them.", canonicals=distinct[:4])
            continue
        raw = distinct[0]
        if not raw:
            add("error", "canonical_empty", "The canonical tag has no URL.")
            continue
        target = urljoin(url, raw)
        if urlsplit(target).scheme not in ("http", "https"):
            add("error", "canonical_invalid", f"The canonical URL is not a valid web address ({raw[:80]}).")
            continue
        if info["in_head"] == 0:
            add("warning", "canonical_not_in_head", "The canonical tag is not inside <head>, so search engines ignore it.")
        tdom = _domain(target)
        if tdom and tdom != site_domain:
            add("warning", "canonical_other_domain", f"The canonical points to another domain ({tdom}). Check that this is intended.", canonical=target)
            continue
        if url.lower().startswith("https://") and target.lower().startswith("http://"):
            add("warning", "canonical_http_on_https", "The canonical uses http:// although the page is served over https.", canonical=target)
        if _key(target) != _key(url):
            code = "canonical_points_elsewhere" if is_home else "sitemap_non_canonical"
            msg = (f"The homepage's canonical is {target}, not itself." if is_home else
                   f"This URL is in the sitemap but its canonical is {target}. List the canonical URL instead.")
            add("warning", code, msg, canonical=target)
            if target_checks < MAX_CANONICAL_TARGET_CHECKS:
                target_checks += 1
                tr, tp = net.probe(target)
                if tr is None or tr.status_code >= 400 or tr.redirect_chain:
                    bad = "cannot be reached" if tr is None else (f"returns HTTP {tr.status_code}" if tr.status_code >= 400 else "redirects elsewhere")
                    add("error", "canonical_target_bad", f"The canonical URL {target} {bad}.", canonical=target)
    out.facts["pages_inspected"] = checked


# --------------------------------------------------------------------------- orchestration
def run_checks(website_url: str, *, fetch=safe_fetch, sample_urls: int = 20, sample_pages: int = 8, delay: float = 0.5,
               sleep=time.sleep, token=lambda: secrets.token_hex(6)) -> Outcome:
    out = Outcome()
    parts = urlsplit(website_url)
    host = (parts.hostname or "").lower()
    scheme = parts.scheme if parts.scheme in ("http", "https") else "https"
    origin = f"{scheme}://{host}" + (f":{parts.port}" if parts.port else "")
    site_domain = normalize_domain(website_url)
    net = Net(fetch, delay, sleep)

    out.areas_run.append("robots")
    robots = check_robots(net, origin, out)
    if robots.status is None and any(f.code == "robots_unreachable" for f in out.findings):
        # robots.txt unreachable: is the whole site down, or just that file?
        home, problem = net.get(origin + "/", max_bytes=64 * 1024)
        if home is None:
            out.findings = [Finding("site", "error", "site_unreachable",
                                    f"The website cannot be reached ({why(problem)}). Other technical checks were skipped.", origin + "/")]
            out.areas_run = ["site"]
            out.facts["requests"] = net.count
            return out
    out.areas_run.append("sitemap")
    urls = check_sitemap(net, origin, site_domain, robots, out)
    sample = check_sitemap_urls(net, urls, robots, sample_urls, out) if urls else []
    out.areas_run.append("redirects")
    check_redirects(net, origin, host, out, token)
    out.areas_run.append("canonical")
    check_canonical(net, origin + "/", sample, site_domain, sample_pages, out)
    out.facts["requests"] = net.count
    return out
