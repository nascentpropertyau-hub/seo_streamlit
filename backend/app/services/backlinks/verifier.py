"""Backlink verification: really fetch the page and look for the link.

Nothing here trusts what a person typed. A backlink becomes 'live' only when the referring page
was fetched successfully AND contains a link to the target. It becomes 'lost' only after
`backlink_lost_after` CONSECUTIVE failed checks, so one flaky server does not raise a false alarm.

Outcomes
  ok               page fetched, link to the target found
  link_removed     page fetched fine but no link to the target is on it (deleted backlink)
  page_gone        referring page returns 404 / 410 (deleted page)
  server_error     referring page returns 5xx (error page)
  inaccessible     blocked (401/403/429), timeout, DNS/TLS failure, or refused by the SSRF guard
  inconclusive     page was larger than the download limit and no link was seen: we cannot say it is gone
  no_referring_url nothing to check yet
Extra signals recorded on every check (they raise alerts but do not change status by themselves):
  broken destination (target page 4xx/5xx/unreachable), redirect change of the referring page,
  dofollow -> nofollow change, anchor text change.
"""
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import BacklinkCheck, BacklinkSubmission
from app.services import safe_fetcher
from app.services.backlinks.notifications import notify
from app.services.url_normalizer import InvalidURL, normalize_domain, normalize_url

log = logging.getLogger("seo.backlinks")

VERIFIABLE = ("submitted", "live", "lost")
FAILING = ("link_removed", "page_gone", "server_error", "inaccessible")
NOFOLLOW_TOKENS = {"nofollow", "ugc", "sponsored"}
OUTCOME_TEXT = {
    "link_removed": "the page loads but the link to your site is no longer on it",
    "page_gone": "the page no longer exists (404/410)",
    "server_error": "the page returns a server error",
    "inaccessible": "the page could not be reached or blocks automated checks",
}


@dataclass
class PageCheck:
    outcome: str
    http_status: int | None = None
    final_url: str | None = None
    link_found: bool = False
    is_dofollow: bool | None = None
    anchor: str | None = None
    target_status: int | None = None
    target_final_url: str | None = None
    detail: dict = field(default_factory=dict)


def _same(a: str, b: str) -> bool:
    try:
        return normalize_url(a) == normalize_url(b)
    except InvalidURL:
        return False


def find_link(html: str, base_url: str, target_url: str, robots_meta_nofollow_ok=True) -> dict | None:
    """First link to `target_url` on the page (a dofollow one is preferred). Returns None if absent."""
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.find("meta", attrs={"name": lambda v: v and v.lower() == "robots"})
    page_nofollow = bool(meta and "nofollow" in (meta.get("content") or "").lower())
    best = None
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip())
        if not href.lower().startswith(("http://", "https://")) or not _same(href, target_url):
            continue
        rel = {t.lower() for t in (a.get("rel") or [])} if isinstance(a.get("rel"), list) else set(
            (a.get("rel") or "").lower().split())
        dofollow = not (rel & NOFOLLOW_TOKENS) and not page_nofollow
        anchor = a.get_text(" ", strip=True)
        if not anchor:
            img = a.find("img")
            anchor = f"[image: {img.get('alt')}]" if img and img.get("alt") else "[image or empty link]"
        found = {"dofollow": dofollow, "anchor": anchor[:300], "rel": sorted(rel)}
        if best is None:
            best = found
        if dofollow:
            return found
    return best


def check_target(target_url: str, cache: dict | None = None) -> tuple[int | None, str | None]:
    """Status of the destination page: (status, final_url) or (None, error text) when unreachable."""
    if cache is not None and target_url in cache:
        return cache[target_url]
    try:
        r = safe_fetcher.fetch(target_url, retries=1, max_bytes=200_000)
        res = (r.status_code, r.final_url)
    except (safe_fetcher.UnsafeURLError, httpx.HTTPError) as exc:
        res = (None, f"unreachable: {type(exc).__name__}")
    if cache is not None:
        cache[target_url] = res
    return res


def inspect_backlink(referring_url: str, target_url: str, target_cache: dict | None = None) -> PageCheck:
    """All network work happens here (so tests can replace safe_fetcher.fetch)."""
    try:
        r = safe_fetcher.fetch(referring_url, retries=1)
    except safe_fetcher.UnsafeURLError as exc:
        return PageCheck("inaccessible", detail={"error": f"blocked: {exc}"})
    except httpx.HTTPError as exc:
        return PageCheck("inaccessible", detail={"error": f"{type(exc).__name__}: {exc}"[:300]})
    pc = PageCheck("inaccessible", r.status_code, r.final_url)
    pc.detail["redirects"] = [{"status": s, "from": a, "to": b} for s, a, b in r.redirect_chain]
    if r.status_code in (404, 410):
        pc.outcome = "page_gone"
    elif r.status_code >= 500:
        pc.outcome = "server_error"
    elif r.status_code >= 400:
        pc.outcome = "inaccessible"
        pc.detail["error"] = f"HTTP {r.status_code}"
    else:
        link = find_link(r.text, r.final_url, target_url)
        if link:
            pc.outcome, pc.link_found = "ok", True
            pc.is_dofollow, pc.anchor = link["dofollow"], link["anchor"]
            pc.detail["rel"] = link["rel"]
        elif r.truncated:
            pc.outcome = "inconclusive"
            pc.detail["error"] = "page is larger than the download limit; link not seen in the part we read"
        else:
            pc.outcome = "link_removed"
    pc.target_status, pc.target_final_url = check_target(target_url, target_cache)
    return pc


def _domain(url: str | None) -> str | None:
    try:
        return normalize_domain(url) if url else None
    except InvalidURL:
        return None


def verify_submission(db: Session, sub: BacklinkSubmission, *, target_cache: dict | None = None) -> BacklinkCheck:
    """Check one submission, update it, write the history row and raise alerts. Commits."""
    if sub.status not in VERIFIABLE:
        raise ValueError(f"Only submitted, live or lost backlinks can be verified (this one is '{sub.status}')")
    now = datetime.now(timezone.utc)
    before = sub.status
    settings = get_settings()

    if not sub.referring_url or not sub.target_url:
        pc = PageCheck("no_referring_url", detail={"error": "Add the page URL where the backlink should appear"})
    else:
        pc = inspect_backlink(sub.referring_url, sub.target_url, target_cache)

    previous_final, previous_dofollow, previous_anchor = sub.last_final_url, sub.is_dofollow, sub.found_anchor
    events: list[str] = []

    if pc.outcome == "ok":
        sub.status, sub.verified_at, sub.failed_checks = "live", now, 0
        sub.is_dofollow, sub.found_anchor = pc.is_dofollow, pc.anchor
        if before == "submitted":
            notify(db, sub, "live", "Backlink is live", f"{_label(sub)} was found on the page and is now live.",
                   repeat_quiet=False)
        elif before == "lost":
            notify(db, sub, "recovered", "Lost backlink is back", f"{_label(sub)} is live again.",
                   repeat_quiet=False)
            events.append("recovered")
        if previous_dofollow is True and pc.is_dofollow is False:
            events.append("now_nofollow")
            notify(db, sub, "changed", "Backlink became nofollow",
                   f"{_label(sub)} was dofollow and is now nofollow/ugc/sponsored.")
        if (sub.anchor_text and pc.anchor and previous_anchor and pc.anchor.lower() != previous_anchor.lower()
                and pc.anchor.lower() != sub.anchor_text.lower()):
            events.append("anchor_changed")
            notify(db, sub, "changed", "Backlink anchor text changed",
                   f"{_label(sub)}: anchor was \"{previous_anchor}\", now \"{pc.anchor}\".")
    elif pc.outcome in FAILING:
        sub.failed_checks += 1
        if sub.status == "live" and sub.failed_checks >= settings.backlink_lost_after:
            sub.status = "lost"
            notify(db, sub, "lost", "Backlink lost",
                   f"{_label(sub)} was live but {OUTCOME_TEXT[pc.outcome]}. "
                   f"Failed {sub.failed_checks} checks in a row. Please investigate.", repeat_quiet=False)
        elif sub.status == "live":
            events.append("first_failure")  # waiting for confirmation before alerting
    # 'inconclusive' and 'no_referring_url' change nothing: we do not know, so we do not claim.

    if pc.final_url and previous_final and not _same(pc.final_url, previous_final):
        events.append("redirect_changed")
        notify(db, sub, "changed", "Backlink page redirect changed",
               f"{_label(sub)}: the page used to end at {previous_final} and now ends at {pc.final_url}.")
    if pc.http_status is not None or pc.outcome in FAILING:
        sub.last_final_url = pc.final_url or sub.last_final_url
    if pc.target_status is not None and pc.target_status >= 400 or (
            pc.outcome != "no_referring_url" and pc.target_status is None and pc.target_final_url):
        events.append("target_broken")
        notify(db, sub, "broken_destination", "Destination page is broken",
               f"{_label(sub)}: your target page {sub.target_url} returns "
               f"{pc.target_status or pc.target_final_url}. The backlink points to a broken page.")

    sub.last_checked_at = now
    sub.last_outcome = pc.outcome
    sub.last_http_status = pc.http_status
    sub.target_http_status = pc.target_status
    row = BacklinkCheck(
        submission_id=sub.id, checked_at=now, outcome=pc.outcome, http_status=pc.http_status,
        target_http_status=pc.target_status, final_url=pc.final_url, link_found=pc.link_found,
        is_dofollow=pc.is_dofollow, anchor_found=pc.anchor, status_before=before, status_after=sub.status,
        detail={**pc.detail, "events": events})
    db.add(row)
    db.commit()
    return row


def _label(sub: BacklinkSubmission) -> str:
    where = _domain(sub.referring_url) or "the directory"
    return f"Backlink on {where} → {sub.target_url}"


def verify_due(db: Session, *, limit: int = 200, min_age_hours: float | None = None, client_id=None) -> dict:
    """Verify every submitted/live/lost backlink that has not been checked recently. Polite: one request
    to a domain at a time with `crawl_delay_seconds` between them; each backlink is its own transaction."""
    s = get_settings()
    hours = s.backlink_recheck_hours if min_age_hours is None else min_age_hours
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    q = (select(BacklinkSubmission)
         .where(BacklinkSubmission.status.in_(VERIFIABLE), BacklinkSubmission.referring_url.is_not(None),
                or_(BacklinkSubmission.last_checked_at.is_(None), BacklinkSubmission.last_checked_at < cutoff))
         .order_by(BacklinkSubmission.last_checked_at.asc().nulls_first()).limit(limit))
    if client_id:
        q = q.where(BacklinkSubmission.client_id == client_id)
    ids = [x.id for x in db.scalars(q)]
    summary = {"checked": 0, "errors": 0, "became_live": 0, "became_lost": 0, "outcomes": {}}
    cache: dict = {}
    last_domain = None
    for sid in sorted(ids, key=lambda i: _domain(db.get(BacklinkSubmission, i).referring_url) or ""):
        sub = db.get(BacklinkSubmission, sid)
        dom = _domain(sub.referring_url)
        if dom and dom == last_domain and s.crawl_delay_seconds:
            time.sleep(s.crawl_delay_seconds)
        last_domain = dom
        try:
            row = verify_submission(db, sub, target_cache=cache)
        except Exception:  # one bad row must not stop the run
            db.rollback()
            log.exception("verification failed for %s", sid)
            summary["errors"] += 1
            continue
        summary["checked"] += 1
        summary["outcomes"][row.outcome] = summary["outcomes"].get(row.outcome, 0) + 1
        summary["became_live"] += row.status_before != "live" and row.status_after == "live"
        summary["became_lost"] += row.status_before != "lost" and row.status_after == "lost"
    return summary
