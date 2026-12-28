"""Small polite crawler: same-domain only, robots.txt aware, page cap, link verification.
Used for the on-page checks and the broken internal link detector."""
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.services.audit.onpage import analyze_page
from app.services.audit.types import Issue
from app.services.safe_fetcher import UnsafeURLError, USER_AGENT
from app.services.url_normalizer import InvalidURL, normalize_domain, normalize_url

LINK_CHECK_LIMIT = 50   # extra (not crawled) internal links verified with HEAD
BROKEN_REPORT_LIMIT = 100
SKIP_CRAWL_EXT = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".zip", ".css", ".js", ".mp4", ".mp3",
                  ".ico", ".xml", ".doc", ".docx", ".xls", ".xlsx")


@dataclass
class CrawlResult:
    pages: list = field(default_factory=list)      # metrics dicts (one per crawled HTML page)
    page_statuses: dict = field(default_factory=dict)  # url -> (status_code, response_ms)
    issues: list = field(default_factory=list)
    skipped_by_robots: list = field(default_factory=list)
    links_checked: int = 0


def _key(url: str) -> str:
    try:
        return normalize_url(url)
    except InvalidURL:
        return url


def _status_of(fetch, url, method="HEAD"):
    """Return (status_code | None, error | None)."""
    try:
        r = fetch(url, method=method, timeout=10.0, retries=0)
        if method == "HEAD" and r.status_code in (403, 405, 501):
            r = fetch(url, method="GET", timeout=10.0, retries=0)
        return r.status_code, None
    except UnsafeURLError as exc:
        return None, f"blocked: {exc}"
    except httpx.HTTPError as exc:
        return None, type(exc).__name__


def crawl(start_url: str, max_pages: int, fetch, delay: float = 0.5, sleep=time.sleep) -> CrawlResult:
    out = CrawlResult()
    domain = normalize_domain(start_url)
    first_request = True

    def polite():
        nonlocal first_request
        if not first_request and delay:
            sleep(delay)
        first_request = False

    # ---- robots.txt (respected for crawling)
    robots = RobotFileParser()
    parts = urlsplit(start_url)
    try:
        polite()
        rr = fetch(f"{parts.scheme}://{parts.netloc}/robots.txt", timeout=10.0, retries=0)
        robots.parse(rr.text.splitlines() if rr.status_code == 200 else [])
    except (UnsafeURLError, httpx.HTTPError):
        robots.parse([])

    queue, seen = [start_url], {_key(start_url)}
    sources: dict[str, list[str]] = {}      # target key -> pages linking to it
    target_url: dict[str, str] = {}         # target key -> a real URL to request
    statuses: dict[str, tuple] = {}         # target key -> (status, error)

    while queue and len(out.pages) < max_pages:
        url = queue.pop(0)
        if not robots.can_fetch(USER_AGENT, url):
            out.skipped_by_robots.append(url)
            continue
        polite()
        try:
            r = fetch(url, timeout=15.0, retries=1)
        except (UnsafeURLError, httpx.HTTPError) as exc:
            statuses[_key(url)] = (None, type(exc).__name__)
            continue
        statuses[_key(url)] = (r.status_code, None)
        out.page_statuses[url] = (r.status_code, r.elapsed_ms)
        ctype = r.headers.get("content-type", "")
        if r.status_code >= 400 or ("html" not in ctype and ctype):
            out.pages.append({"url": url, "status_code": r.status_code, "response_ms": r.elapsed_ms})
            continue
        metrics, page_issues, links = analyze_page(r.final_url, r.text, start_url)
        metrics.update(status_code=r.status_code, response_ms=r.elapsed_ms)
        out.pages.append(metrics)
        out.issues.extend(page_issues)
        for link in links:
            k = _key(link)
            sources.setdefault(k, [])
            if r.final_url not in sources[k]:
                sources[k].append(r.final_url)
            target_url.setdefault(k, link)
            if k not in seen:
                seen.add(k)
                if not urlsplit(link).path.lower().endswith(SKIP_CRAWL_EXT):
                    queue.append(link)

    # ---- verify internal links that were not fetched as pages
    # (pages disallowed by robots.txt are never requested, not even to check a link)
    to_check = [k for k in sources if k not in statuses and robots.can_fetch(USER_AGENT, target_url[k])][:LINK_CHECK_LIMIT]
    for k in to_check:
        polite()
        statuses[k] = _status_of(fetch, target_url[k])
        out.links_checked += 1

    # ---- broken internal links
    reported = 0
    for k, srcs in sources.items():
        status, err = statuses.get(k, (None, None))
        if k not in statuses:
            continue  # beyond the link-check limit: not verified, not reported
        if (status is not None and status >= 400) or (status is None and err):
            for src in srcs:
                if reported >= BROKEN_REPORT_LIMIT:
                    break
                what = f"HTTP {status}" if status else f"unreachable ({err})"
                out.issues.append(Issue("health", "error", "broken_internal_link",
                                        f"Broken internal link to {target_url[k]} ({what}).", src,
                                        {"target": target_url[k], "status": status, "error": err}))
                reported += 1
    return out
