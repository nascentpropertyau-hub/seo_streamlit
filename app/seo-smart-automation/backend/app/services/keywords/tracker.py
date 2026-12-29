"""Keyword and competitor tracking (Phase 5).

Principles: positions come only from real SERP responses; 'not found' is stored as NULL, never as a guess;
every paid call is logged in api_usage_log and refused once the monthly budget would be exceeded.
"""
import math
import re
import threading
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import (
    ApiUsageLog, Client, ClientAssignment, Competitor, CompetitorRanking, Keyword, KeywordRanking, Notification,
    RankRun, User, Website,
)
from app.db.session import SessionLocal
from app.services.dedup_service import accessible_client_ids
from app.services.keywords import dataforseo as dfs
from app.services.url_normalizer import InvalidURL, normalize_domain

MAX_KEYWORD_CHARS, MAX_KEYWORD_WORDS = 80, 10      # DataForSEO search-volume limits; applied everywhere
MAX_ADD_PER_CALL = 200
MAX_PER_RUN = 100
MIN_DEPTH, MAX_DEPTH = 10, 100
DROP_ALERT_POSITIONS = 5
WORKERS = 4
STOP_AFTER_CONSECUTIVE_ERRORS = 3


class BudgetExceeded(Exception):
    pass


# --------------------------------------------------------------------------- helpers
def _check_access(db: Session, user: User | None, client_id) -> None:
    if user is None:
        return
    visible = accessible_client_ids(db, user)
    if visible is not None and client_id not in visible:
        raise PermissionError("You are not assigned to this client")


def normalize_keyword(raw: str) -> str:
    kw = re.sub(r"\s+", " ", (raw or "").strip()).lower()
    if not kw:
        raise ValueError("empty keyword")
    if len(kw) > MAX_KEYWORD_CHARS:
        raise ValueError(f"longer than {MAX_KEYWORD_CHARS} characters")
    if len(kw.split()) > MAX_KEYWORD_WORDS:
        raise ValueError(f"more than {MAX_KEYWORD_WORDS} words")
    if re.search(r"[\x00-\x1f<>{}\[\]|\\^~`]", kw):
        raise ValueError("contains characters the search API does not accept")
    return kw


def split_keywords(text: str) -> list[str]:
    lines = [l for l in re.split(r"[\r\n]+", text) if l.strip()]
    if len(lines) == 1 and "," in lines[0]:
        lines = lines[0].split(",")
    return [l.strip() for l in lines if l.strip()]


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_spend(db: Session) -> float:
    return float(db.scalar(select(func.coalesce(func.sum(ApiUsageLog.cost), 0.0))
                           .where(ApiUsageLog.created_at >= month_start())) or 0.0)


def estimate_cost(n_keywords: int, depth: int) -> float:
    if dfs.get_client().name == "serpapi":      # paid by the SerpApi plan, not per call
        return 0.0
    return round(n_keywords * math.ceil(depth / 10) * get_settings().dataforseo_serp_price_usd, 4)


def budget_status(db: Session) -> dict:
    s = get_settings()
    spent = month_spend(db)
    client = dfs.get_client()
    left = None
    if client.name == "serpapi":
        try:
            left = client.searches_left()
        except dfs.DataForSEOError:
            pass
    return {"provider": client.name, "searches_left": left, "configured": client.configured, "monthly_budget_usd": s.dataforseo_monthly_budget_usd,
            "month_spend_usd": round(spent, 4), "remaining_usd": round(max(0.0, s.dataforseo_monthly_budget_usd - spent), 4),
            "serp_price_estimate_usd": s.dataforseo_serp_price_usd, "default_depth": s.rank_default_depth,
            "auto_check_days": s.rank_check_days}


def _guard_budget(db: Session, estimate: float) -> None:
    s = get_settings()
    spent = month_spend(db)
    if spent + estimate > s.dataforseo_monthly_budget_usd:
        raise BudgetExceeded(
            f"This would exceed the monthly DataForSEO budget (${s.dataforseo_monthly_budget_usd:.2f}). "
            f"Spent this month: ${spent:.2f}; this run is estimated at ${estimate:.2f}. "
            "An administrator can raise DATAFORSEO_MONTHLY_BUDGET_USD.")


def _log_usage(db: Session, endpoint: str, user_id, cost: float, ok: bool, detail: str | None = None, requests: int = 1):
    db.add(ApiUsageLog(provider=dfs.get_client().name, endpoint=endpoint, user_id=user_id, requests=requests, cost=cost,
                       ok=ok, detail=(detail or None) and detail[:300]))


# --------------------------------------------------------------------------- keywords
def add_keywords(db: Session, user: User, client_id, raw_keywords: list[str], *, location_code: int,
                 location_name: str, language_code: str = "en", device: str = "desktop",
                 target_domain: str | None = None, website_id=None) -> dict:
    _check_access(db, user, client_id)
    if db.get(Client, client_id) is None:
        raise LookupError("Client not found")
    if device not in ("desktop", "mobile"):
        raise ValueError("device must be desktop or mobile")
    if not raw_keywords:
        raise ValueError("No keywords given")
    if len(raw_keywords) > MAX_ADD_PER_CALL:
        raise ValueError(f"Add at most {MAX_ADD_PER_CALL} keywords at a time")
    if not isinstance(location_code, int) or location_code <= 0 or not location_name.strip():
        raise ValueError("Choose a location (name and DataForSEO location code)")

    site = None
    if website_id:
        site = db.get(Website, website_id)
        if site is None or site.client_id != client_id:
            raise ValueError("That website does not belong to this client")
    if target_domain:
        try:
            domain = normalize_domain(target_domain if "://" in target_domain else "https://" + target_domain)
        except InvalidURL as exc:
            raise ValueError(f"Invalid domain: {exc}") from exc
    elif site:
        domain = site.normalized_domain
    else:
        sites = list(db.scalars(select(Website).where(Website.client_id == client_id)))
        if len(sites) != 1:
            raise ValueError("Say which website to track: choose a website or type the domain")
        site, domain = sites[0], sites[0].normalized_domain

    out = {"created": [], "duplicates": [], "invalid": []}
    seen = set()
    for raw in raw_keywords:
        try:
            kw = normalize_keyword(raw)
        except ValueError as exc:
            out["invalid"].append({"keyword": raw, "error": str(exc)})
            continue
        if kw in seen:
            out["duplicates"].append(kw)
            continue
        seen.add(kw)
        exists = db.scalar(select(Keyword.id).where(
            Keyword.client_id == client_id, Keyword.keyword == kw, Keyword.location_code == location_code,
            Keyword.language_code == language_code, Keyword.engine == "google", Keyword.device == device))
        if exists:
            out["duplicates"].append(kw)
            continue
        try:
            with db.begin_nested():
                db.add(Keyword(client_id=client_id, website_id=site.id if site else None, keyword=kw,
                               location_code=location_code, location_name=location_name.strip(),
                               language_code=language_code, device=device, target_domain=domain, created_by=user.id))
                db.flush()
            out["created"].append(kw)
        except IntegrityError:          # raced with someone adding the same keyword
            out["duplicates"].append(kw)
    db.commit()
    return out


def set_active(db: Session, user: User, keyword_id, active: bool) -> Keyword:
    kw = db.get(Keyword, keyword_id)
    if kw is None:
        raise LookupError("Keyword not found")
    _check_access(db, user, kw.client_id)
    kw.is_active = active
    db.commit()
    return kw


def delete_keyword(db: Session, user: User, keyword_id) -> None:
    kw = db.get(Keyword, keyword_id)
    if kw is None:
        raise LookupError("Keyword not found")
    _check_access(db, user, kw.client_id)
    db.delete(kw)
    db.commit()


# --------------------------------------------------------------------------- recording a check
def find_position(items: list, target_domain: str) -> tuple[int | None, str | None]:
    """First organic result on the target domain (or one of its subdomains)."""
    for it in items:
        if it.domain == target_domain or it.domain.endswith("." + target_domain):
            return it.position, it.url
    return None, None


def _competitor_hits(items: list, domain: str):
    return find_position(items, domain)


def record_check(db: Session, kw: Keyword, serp: dfs.SerpResult, depth: int, run_id=None, user_id=None) -> KeywordRanking:
    previous = latest_ranking(db, kw.id)
    pos, url = find_position(serp.items, kw.target_domain)
    ranking = KeywordRanking(
        keyword_id=kw.id, run_id=run_id, position=pos, depth=depth, ranking_url=url, cost=serp.cost,
        serp_top=[{"pos": i.position, "domain": i.domain, "url": i.url} for i in serp.items if i.position <= 10])
    db.add(ranking)
    db.flush()
    for comp in db.scalars(select(Competitor).where(Competitor.client_id == kw.client_id)):
        cpos, curl = _competitor_hits(serp.items, comp.domain)
        db.add(CompetitorRanking(ranking_id=ranking.id, competitor_id=comp.id, position=cpos, url=curl))
    _log_usage(db, "serp/google/organic/live/advanced", user_id, serp.cost, True, kw.keyword)
    _alert_on_change(db, kw, previous, ranking)
    db.commit()
    return ranking


def latest_ranking(db: Session, keyword_id) -> KeywordRanking | None:
    return db.scalar(select(KeywordRanking).where(KeywordRanking.keyword_id == keyword_id)
                     .order_by(KeywordRanking.checked_at.desc(), KeywordRanking.id.desc()).limit(1))


def _alert_recipients(db: Session, kw: Keyword) -> list[User]:
    ids = set(db.scalars(select(ClientAssignment.user_id).where(ClientAssignment.client_id == kw.client_id)))
    if kw.created_by:
        ids.add(kw.created_by)
    users = [u for u in (db.get(User, i) for i in ids) if u is not None and u.is_active]
    return users or list(db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True))))


def _alert_on_change(db: Session, kw: Keyword, prev: KeywordRanking | None, cur: KeywordRanking) -> None:
    if prev is None:
        return
    a, b = prev.position, cur.position
    title = msg = None
    kind = "rank_drop"
    if a is not None and b is None:
        title, msg = "Keyword dropped out of the results", f"'{kw.keyword}' was #{a}, now not in the top {cur.depth}."
    elif a is not None and b is not None and a <= 10 < b:
        title, msg = "Keyword left page 1", f"'{kw.keyword}' fell from #{a} to #{b}."
    elif a is not None and b is not None and b - a >= DROP_ALERT_POSITIONS:
        title, msg = "Keyword ranking dropped", f"'{kw.keyword}' fell from #{a} to #{b}."
    elif b is not None and b <= 3 and (a is None or a > 3):
        kind, title, msg = "rank_up", "Keyword reached the top 3", f"'{kw.keyword}' is now #{b}" + (f" (was #{a})." if a else ".")
    if title:
        for u in _alert_recipients(db, kw):
            db.add(Notification(user_id=u.id, kind=kind, title=title[:200],
                                message=f"{msg} Location: {kw.location_name}, {kw.device}."))


# --------------------------------------------------------------------------- runs
def create_run(db: Session, user: User | None, client_id, keyword_ids=None, depth: int | None = None,
               dry_run: bool = False) -> dict | RankRun:
    _check_access(db, user, client_id)
    depth = depth or get_settings().rank_default_depth
    if not MIN_DEPTH <= depth <= MAX_DEPTH:
        raise ValueError(f"depth must be between {MIN_DEPTH} and {MAX_DEPTH}")
    q = select(Keyword).where(Keyword.client_id == client_id, Keyword.is_active.is_(True))
    if keyword_ids:
        q = q.where(Keyword.id.in_(keyword_ids))
    kws = list(db.scalars(q.order_by(Keyword.keyword)))
    if keyword_ids and len(kws) != len(set(keyword_ids)):
        raise ValueError("Some keywords are not active keywords of this client")
    if not kws:
        raise ValueError("There are no active keywords to check")
    if len(kws) > MAX_PER_RUN:
        raise ValueError(f"At most {MAX_PER_RUN} keywords per run; select fewer")
    est = estimate_cost(len(kws), depth)
    if dry_run:
        return {"keywords": len(kws), "depth": depth, "estimated_cost_usd": est, **budget_status(db)}
    if not dfs.get_client().configured:
        raise dfs.NotConfigured("DataForSEO is not connected. Set DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD on the server.")
    running = db.scalar(select(func.count()).select_from(RankRun).where(RankRun.client_id == client_id,
                                                                       RankRun.status.in_(("queued", "running"))))
    if running:
        raise ValueError("A ranking check is already running for this client")
    _guard_budget(db, est)
    run = RankRun(client_id=client_id, started_by=user.id if user else None, status="queued",
                  keyword_ids=[str(k.id) for k in kws], depth=depth, total=len(kws))
    db.add(run)
    db.commit()
    return run


def execute_run(run_id) -> None:
    """Runs in a background thread. API calls run in parallel; every database write happens in this thread."""
    with SessionLocal() as db:
        run = db.get(RankRun, run_id)
        if run is None or run.status != "queued":
            return
        run.status, run.started_at = "running", datetime.now(timezone.utc)
        db.commit()
        client = dfs.get_client()
        kws = [db.get(Keyword, uuid.UUID(k)) for k in run.keyword_ids]
        stop = threading.Event()
        streak = {"n": 0}
        lock = threading.Lock()

        def outcome(ok: bool) -> None:
            """Decided in the worker threads, so no further paid calls start once the limit is hit."""
            with lock:
                streak["n"] = 0 if ok else streak["n"] + 1
                if streak["n"] >= STOP_AFTER_CONSECUTIVE_ERRORS:
                    stop.set()

        def fetch(kw: Keyword):
            if stop.is_set():
                return kw.id, None, "skipped"
            try:
                serp = client.serp(kw.keyword, kw.location_code, kw.language_code, kw.device, run.depth)
                outcome(True)
                return kw.id, serp, None
            except dfs.DataForSEOError as exc:
                outcome(False)
                return kw.id, None, str(exc)
            except Exception as exc:  # noqa: BLE001 - a bug in one call must not kill the run silently
                outcome(False)
                return kw.id, None, f"unexpected error: {type(exc).__name__}"

        by_id = {k.id: k for k in kws if k is not None}
        last_error = None
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = [pool.submit(fetch, k) for k in by_id.values()]
            for fut in as_completed(futures):
                kid, serp, err = fut.result()
                kw = by_id[kid]
                if err == "skipped":
                    run.failed += 1
                elif err:
                    run.failed += 1
                    last_error = err
                    _log_usage(db, "serp/google/organic/live/advanced", run.started_by, 0.0, False, f"{kw.keyword}: {err}")
                else:
                    record_check(db, kw, serp, run.depth, run.id, run.started_by)
                    run.cost += serp.cost
                run.done += 1
                db.commit()
        run.status = "completed" if run.failed < run.total else "failed"
        if run.failed:
            run.error = (f"{run.failed} of {run.total} checks failed. Last error: {last_error}" if last_error
                         else f"{run.failed} checks were skipped.")
        run.finished_at = datetime.now(timezone.utc)
        db.commit()


def launch_run(run_id) -> None:
    threading.Thread(target=execute_run, args=(run_id,), daemon=True, name=f"rank-run-{run_id}").start()


def run_due_checks(db: Session) -> dict:
    """Scheduler entry: check keywords not checked for `rank_check_days` days (off by default)."""
    s = get_settings()
    summary = {"runs": 0, "skipped": None}
    if s.rank_check_days <= 0:
        summary["skipped"] = "automatic checks are off (RANK_CHECK_DAYS=0)"
        return summary
    if not dfs.get_client().configured:
        summary["skipped"] = "DataForSEO is not connected"
        return summary
    cutoff = datetime.now(timezone.utc) - timedelta(days=s.rank_check_days)
    last = (select(KeywordRanking.keyword_id, func.max(KeywordRanking.checked_at).label("t"))
            .group_by(KeywordRanking.keyword_id).subquery())
    due = db.execute(select(Keyword.client_id, Keyword.id).outerjoin(last, last.c.keyword_id == Keyword.id)
                     .where(Keyword.is_active.is_(True), (last.c.t.is_(None)) | (last.c.t < cutoff))).all()
    per_client: dict = {}
    for cid, kid in due:
        per_client.setdefault(cid, []).append(kid)
    for cid, ids in per_client.items():
        for i in range(0, len(ids), MAX_PER_RUN):
            try:
                run = create_run(db, None, cid, ids[i:i + MAX_PER_RUN])
            except (ValueError, BudgetExceeded) as exc:
                summary["skipped"] = str(exc)
                continue
            execute_run(run.id)
            summary["runs"] += 1
    return summary


# --------------------------------------------------------------------------- volumes
def refresh_volumes(db: Session, user: User, client_id) -> dict:
    _check_access(db, user, client_id)
    client = dfs.get_client()
    if not client.configured:
        raise dfs.NotConfigured("DataForSEO is not connected. Set DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD on the server.")
    kws = list(db.scalars(select(Keyword).where(Keyword.client_id == client_id, Keyword.is_active.is_(True))))
    groups: dict = {}
    for k in kws:
        groups.setdefault((k.location_code, k.language_code), []).append(k)
    updated = missing = 0
    cost = 0.0
    s = get_settings()
    for (loc, lang), items in groups.items():
        names = sorted({k.keyword for k in items})
        for i in range(0, len(names), 1000):
            chunk = names[i:i + 1000]
            _guard_budget(db, s.dataforseo_volume_price_usd)
            try:
                data, c = client.search_volume(chunk, loc, lang)
            except dfs.DataForSEOError as exc:
                _log_usage(db, "keywords_data/google_ads/search_volume/live", user.id, 0.0, False, str(exc))
                db.commit()
                raise
            cost += c
            _log_usage(db, "keywords_data/google_ads/search_volume/live", user.id, c, True, f"{len(chunk)} keywords")
            now = datetime.now(timezone.utc)
            for k in items:
                row = data.get(k.keyword)
                if row is None:
                    missing += 1
                    continue
                k.search_volume, k.competition_index, k.cpc, k.volume_checked_at = (
                    row["search_volume"], row.get("competition_index"), row.get("cpc"), now)
                updated += 1
            db.commit()
    return {"updated": updated, "no_data": missing, "cost_usd": round(cost, 4)}


# --------------------------------------------------------------------------- reading
def keyword_table(db: Session, client_id, include_demo: bool = True) -> dict:
    q = select(Keyword).where(Keyword.client_id == client_id).order_by(Keyword.keyword)
    if not include_demo:
        q = q.where(Keyword.is_demo.is_(False))
    kws = list(db.scalars(q))
    ids = [k.id for k in kws]
    latest: dict = {}
    prev: dict = {}
    best: dict = {}
    if ids:
        rn = func.row_number().over(partition_by=KeywordRanking.keyword_id,
                                    order_by=(KeywordRanking.checked_at.desc(), KeywordRanking.id.desc())).label("rn")
        sub = select(KeywordRanking, rn).where(KeywordRanking.keyword_id.in_(ids)).subquery()
        for row in db.execute(select(sub).where(sub.c.rn <= 2)):
            (latest if row.rn == 1 else prev)[row.keyword_id] = row
        best = dict(db.execute(select(KeywordRanking.keyword_id, func.min(KeywordRanking.position))
                               .where(KeywordRanking.keyword_id.in_(ids)).group_by(KeywordRanking.keyword_id)).all())
    rows = []
    for k in kws:
        cur, old = latest.get(k.id), prev.get(k.id)
        change = None
        status = "never_checked" if cur is None else ("found" if cur.position is not None else "not_found")
        if cur is not None and old is not None:
            if cur.position is not None and old.position is not None:
                change = old.position - cur.position          # positive = moved up
            elif cur.position is not None:
                status = "entered"
            elif old.position is not None:
                status = "dropped_out"
        rows.append({"id": k.id, "keyword": k.keyword, "location": k.location_name, "device": k.device,
                     "language": k.language_code, "target_domain": k.target_domain, "is_active": k.is_active,
                     "search_volume": k.search_volume, "competition_index": k.competition_index, "cpc": k.cpc,
                     "position": cur.position if cur else None, "depth": cur.depth if cur else None,
                     "previous_position": old.position if old else None, "change": change, "status": status,
                     "best_position": best.get(k.id), "ranking_url": cur.ranking_url if cur else None,
                     "last_checked_at": cur.checked_at if cur else None, "is_demo": k.is_demo})
    checked = [r for r in rows if r["status"] != "never_checked" and r["is_active"]]
    found = [r["position"] for r in checked if r["position"] is not None]
    summary = {
        "tracked": sum(1 for r in rows if r["is_active"]), "checked": len(checked),
        "top3": sum(1 for p in found if p <= 3), "top10": sum(1 for p in found if p <= 10),
        "found": len(found), "not_found": len(checked) - len(found),
        "avg_position": round(sum(found) / len(found), 1) if found else None,
        "improved": sum(1 for r in checked if (r["change"] or 0) > 0 or r["status"] == "entered"),
        "declined": sum(1 for r in checked if (r["change"] or 0) < 0 or r["status"] == "dropped_out"),
    }
    return {"summary": summary, "items": rows}


def keyword_history(db: Session, user: User, keyword_id, limit: int = 120) -> dict:
    kw = db.get(Keyword, keyword_id)
    if kw is None:
        raise LookupError("Keyword not found")
    _check_access(db, user, kw.client_id)
    rankings = list(db.scalars(select(KeywordRanking).where(KeywordRanking.keyword_id == keyword_id)
                               .order_by(KeywordRanking.checked_at.desc(), KeywordRanking.id.desc()).limit(limit)))
    rankings.reverse()
    comps = {c.id: c.domain for c in db.scalars(select(Competitor).where(Competitor.client_id == kw.client_id))}
    by_ranking: dict = {}
    if rankings:
        for cr in db.scalars(select(CompetitorRanking).where(CompetitorRanking.ranking_id.in_([r.id for r in rankings]))):
            by_ranking.setdefault(cr.ranking_id, {})[comps.get(cr.competitor_id, "?")] = cr.position
    return {"keyword": kw.keyword, "location": kw.location_name, "device": kw.device, "target_domain": kw.target_domain,
            "competitors": sorted(comps.values()),
            "points": [{"checked_at": r.checked_at, "position": r.position, "depth": r.depth, "url": r.ranking_url,
                        "competitors": by_ranking.get(r.id, {})} for r in rankings]}


# --------------------------------------------------------------------------- competitors
def add_competitor(db: Session, user: User, client_id, domain: str, name: str | None = None) -> Competitor:
    _check_access(db, user, client_id)
    try:
        dom = normalize_domain(domain if "://" in domain else "https://" + domain)
    except InvalidURL as exc:
        raise ValueError(f"Invalid domain: {exc}") from exc
    own = set(db.scalars(select(Website.normalized_domain).where(Website.client_id == client_id))) | set(
        db.scalars(select(Keyword.target_domain).where(Keyword.client_id == client_id)))
    if dom in own:
        raise ValueError("That is the client's own website, not a competitor")
    if db.scalar(select(Competitor.id).where(Competitor.client_id == client_id, Competitor.domain == dom)):
        raise ValueError(f"{dom} is already tracked as a competitor")
    comp = Competitor(client_id=client_id, domain=dom, name=(name or None), created_by=user.id)
    db.add(comp)
    db.commit()
    return comp


def remove_competitor(db: Session, user: User, competitor_id) -> None:
    comp = db.get(Competitor, competitor_id)
    if comp is None:
        raise LookupError("Competitor not found")
    _check_access(db, user, comp.client_id)
    db.delete(comp)
    db.commit()


def _latest_rankings(db: Session, client_id) -> list:
    rn = func.row_number().over(partition_by=KeywordRanking.keyword_id,
                                order_by=(KeywordRanking.checked_at.desc(), KeywordRanking.id.desc())).label("rn")
    sub = (select(KeywordRanking, rn).join(Keyword, Keyword.id == KeywordRanking.keyword_id)
           .where(Keyword.client_id == client_id, Keyword.is_active.is_(True)).subquery())
    return list(db.execute(select(sub).where(sub.c.rn == 1)))


def competitor_comparison(db: Session, client_id) -> list[dict]:
    comps = list(db.scalars(select(Competitor).where(Competitor.client_id == client_id).order_by(Competitor.domain)))
    latest = {r.id: r for r in _latest_rankings(db, client_id)}
    out = []
    for c in comps:
        rows = (list(db.scalars(select(CompetitorRanking).where(CompetitorRanking.competitor_id == c.id,
                                                                CompetitorRanking.ranking_id.in_(list(latest))))) if latest else [])
        found = [r.position for r in rows if r.position is not None]
        ahead = behind = 0
        for r in rows:
            mine = latest[r.ranking_id].position
            if r.position is not None and (mine is None or r.position < mine):
                ahead += 1
            elif mine is not None and (r.position is None or mine < r.position):
                behind += 1
        out.append({"id": c.id, "domain": c.domain, "name": c.name, "keywords_compared": len(rows), "found": len(found),
                    "avg_position": round(sum(found) / len(found), 1) if found else None,
                    "ahead_of_client": ahead, "behind_client": behind})
    return out


def suggested_competitors(db: Session, client_id, limit: int = 10) -> list[dict]:
    """Domains that appear most often in the top 10 of this client's keywords (real SERP data we already paid for)."""
    own = set(db.scalars(select(Website.normalized_domain).where(Website.client_id == client_id))) | set(
        db.scalars(select(Keyword.target_domain).where(Keyword.client_id == client_id)))
    tracked = set(db.scalars(select(Competitor.domain).where(Competitor.client_id == client_id)))
    counts, positions = Counter(), {}
    for r in _latest_rankings(db, client_id):
        for item in r.serp_top or []:
            d = item["domain"]
            if d in own or d in tracked:
                continue
            counts[d] += 1
            positions.setdefault(d, []).append(item["pos"])
    return [{"domain": d, "keywords": n, "avg_position": round(sum(positions[d]) / len(positions[d]), 1)}
            for d, n in counts.most_common(limit)]
