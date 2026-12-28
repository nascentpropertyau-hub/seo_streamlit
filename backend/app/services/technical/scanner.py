"""Runs technical scans, stores findings, compares with the previous scan and raises alerts."""
import hashlib
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import ClientAssignment, Notification, TechFinding, TechScan, User, Website
from app.db.session import SessionLocal
from app.services.dedup_service import accessible_client_ids
from app.services.safe_fetcher import fetch as safe_fetch
from app.services.technical import checks

log = logging.getLogger(__name__)
STALE_AFTER = timedelta(minutes=30)       # a scan "running" longer than this died with its process
SEVERITY_ORDER = {"error": 0, "warning": 1, "recommendation": 2}
AREAS = ("site", "robots", "sitemap", "redirects", "canonical")


def fingerprint(code: str, url: str | None) -> str:
    return hashlib.sha256(f"{code}|{url or ''}".encode()).hexdigest()


def _utc(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _website_for(db: Session, user: User | None, website_id) -> Website:
    w = db.get(Website, website_id)
    if w is None:
        raise LookupError("Website not found")
    if user is not None:
        visible = accessible_client_ids(db, user)
        if visible is not None and w.client_id not in visible:
            raise PermissionError("You are not assigned to this client")
    return w


# --------------------------------------------------------------------------- scans
def create_scan(db: Session, user: User | None, website_id) -> TechScan:
    w = _website_for(db, user, website_id)
    cutoff = datetime.now(timezone.utc) - STALE_AFTER
    for s in db.scalars(select(TechScan).where(TechScan.website_id == w.id, TechScan.status.in_(("queued", "running")))):
        if _utc(s.created_at) < cutoff:
            s.status, s.error, s.finished_at = "failed", "The scan did not finish (the server may have restarted).", datetime.now(timezone.utc)
        else:
            db.rollback()
            raise ValueError("A technical scan is already running for this website")
    scan = TechScan(website_id=w.id, client_id=w.client_id, started_by=user.id if user else None)
    db.add(scan)
    db.commit()
    return scan


def _recipients(db: Session, client_id) -> list[User]:
    ids = set(db.scalars(select(ClientAssignment.user_id).where(ClientAssignment.client_id == client_id)))
    users = [u for u in (db.get(User, i) for i in ids) if u is not None and u.is_active]
    return users or list(db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True))))


def _previous(db: Session, scan: TechScan) -> TechScan | None:
    return db.scalar(select(TechScan).where(TechScan.website_id == scan.website_id, TechScan.status == "completed",
                                            TechScan.id != scan.id, TechScan.created_at < scan.created_at)
                     .order_by(TechScan.created_at.desc()).limit(1))


def area_status(findings: list, areas_run: list) -> dict:
    out = {}
    for a in AREAS:
        if a not in areas_run:
            out[a] = "skipped"
            continue
        sev = {f.severity for f in findings if f.area == a}
        out[a] = "error" if "error" in sev else "warning" if "warning" in sev else "notice" if sev else "ok"
    return out


def was_rechecked(f: TechFinding, summary: dict) -> bool:
    """Could the CURRENT scan have seen this earlier problem again? If a check did not run (for example the sitemap
    could not be read, so no pages were sampled), a missing finding means 'not looked at', not 'fixed'."""
    areas, facts = summary.get("areas", {}), summary.get("facts", {})
    if f.area == "site":                       # fixed as soon as the site answers again
        return areas.get("robots", "skipped") != "skipped"
    if areas.get(f.area, "skipped") == "skipped":
        return False
    if f.area == "sitemap":
        if "sitemap_urls" not in facts:
            return False
        return f.url in set(facts.get("checked_urls", [])) if f.code.startswith("sitemap_url_") or f.code in ("sitemap_noindex_page", "sitemap_non_canonical") else True
    if f.area == "canonical":
        return f.url in set(facts.get("checked_urls", []))
    return True


def execute_scan(scan_id, fetch=None, sleep=None) -> None:
    """Runs one queued scan with its own database session (called from a background thread or the scheduler)."""
    s = get_settings()
    with SessionLocal() as db:
        scan = db.get(TechScan, scan_id)
        if scan is None or scan.status != "queued":
            return
        scan.status, scan.started_at = "running", datetime.now(timezone.utc)
        db.commit()
        try:
            site = db.get(Website, scan.website_id)
            kwargs = {"sample_urls": s.tech_sample_urls, "sample_pages": s.tech_sample_pages, "delay": s.crawl_delay_seconds}
            if sleep is not None:
                kwargs["sleep"] = sleep
            outcome = checks.run_checks(site.url, fetch=fetch or safe_fetch, **kwargs)
            _store(db, scan, site, outcome)
        except Exception as exc:  # noqa: BLE001 - one bad site must never crash the worker
            log.exception("technical scan %s failed", scan_id)
            db.rollback()
            scan = db.get(TechScan, scan_id)
            scan.status, scan.finished_at = "failed", datetime.now(timezone.utc)
            scan.error = f"The scan crashed: {type(exc).__name__}"
            db.commit()


def _store(db: Session, scan: TechScan, site: Website, outcome: "checks.Outcome") -> None:
    prev = _previous(db, scan)
    prev_fps = set(db.scalars(select(TechFinding.fingerprint).where(TechFinding.scan_id == prev.id))) if prev else None
    seen, rows = set(), []
    for f in outcome.findings:
        fp = fingerprint(f.code, f.url)
        if fp in seen:
            continue
        seen.add(fp)
        rows.append(TechFinding(scan_id=scan.id, area=f.area, severity=f.severity, code=f.code, message=f.message[:2000],
                                url=(f.url or None) and f.url[:1000], detail=f.detail, fingerprint=fp,
                                is_new=prev_fps is not None and fp not in prev_fps))
    db.add_all(rows)
    count = lambda sev: sum(1 for r in rows if r.severity == sev)  # noqa: E731
    new_errors = [r for r in rows if r.is_new and r.severity == "error"]
    summary_base = {"areas": area_status(outcome.findings, outcome.areas_run), "facts": outcome.facts}
    gone = [f for f in db.scalars(select(TechFinding).where(TechFinding.scan_id == prev.id)) if f.fingerprint not in seen] if prev else []
    fixed = sum(1 for f in gone if was_rechecked(f, summary_base))
    scan.summary = {"errors": count("error"), "warnings": count("warning"), "recommendations": count("recommendation"),
                    "new": sum(1 for r in rows if r.is_new), "new_errors": len(new_errors), "fixed": fixed,
                    "not_rechecked": len(gone) - fixed, "first_scan": prev is None, **summary_base}
    scan.status, scan.finished_at = "completed", datetime.now(timezone.utc)
    if new_errors:                                  # the first scan never alerts: everything would be "new"
        top = "; ".join(r.message[:110] for r in new_errors[:3])
        more = f" (+{len(new_errors) - 3} more)" if len(new_errors) > 3 else ""
        for u in _recipients(db, scan.client_id):
            db.add(Notification(user_id=u.id, kind="tech_issue",
                                title=f"{len(new_errors)} new technical error{'s' if len(new_errors) != 1 else ''} on {site.normalized_domain}"[:200],
                                message=top + more))
    db.commit()


def launch_scan(scan_id) -> None:
    threading.Thread(target=execute_scan, args=(scan_id,), daemon=True, name=f"tech-scan-{scan_id}").start()


def run_due_scans(db: Session) -> dict:
    """Scheduler entry: scan every real website whose last scan is older than `tech_scan_hours` (0 = off)."""
    s = get_settings()
    summary = {"scans": 0, "skipped": None}
    if s.tech_scan_hours <= 0:
        summary["skipped"] = "scheduled technical scans are off (TECH_SCAN_HOURS=0)"
        return summary
    cutoff = datetime.now(timezone.utc) - timedelta(hours=s.tech_scan_hours)
    last = select(TechScan.website_id, func.max(TechScan.created_at).label("t")).group_by(TechScan.website_id).subquery()
    due = db.scalars(select(Website.id).outerjoin(last, last.c.website_id == Website.id)
                     .where(Website.is_demo.is_(False), (last.c.t.is_(None)) | (last.c.t < cutoff)).limit(20))
    for wid in list(due):
        try:
            scan = create_scan(db, None, wid)
        except ValueError:
            continue
        execute_scan(scan.id)
        summary["scans"] += 1
    return summary


# --------------------------------------------------------------------------- reading
def _finding_out(f: TechFinding) -> dict:
    return {"id": f.id, "area": f.area, "severity": f.severity, "code": f.code, "message": f.message, "url": f.url,
            "detail": f.detail, "is_new": f.is_new}


def scan_out(s: TechScan) -> dict:
    return {"id": s.id, "website_id": s.website_id, "status": s.status, "created_at": s.created_at, "started_at": s.started_at,
            "finished_at": s.finished_at, "error": s.error, "summary": s.summary}


def get_scan(db: Session, user: User, scan_id) -> TechScan:
    scan = db.get(TechScan, scan_id)
    if scan is None:
        raise LookupError("Scan not found")
    _website_for(db, user, scan.website_id)
    return scan


def website_view(db: Session, user: User, website_id, history: int = 30) -> dict:
    w = _website_for(db, user, website_id)
    scans = list(db.scalars(select(TechScan).where(TechScan.website_id == w.id).order_by(TechScan.created_at.desc()).limit(history + 1)))
    active = next((s for s in scans if s.status in ("queued", "running")), None)
    done = [s for s in scans if s.status == "completed"]
    latest, prev = (done[0] if done else None), (done[1] if len(done) > 1 else None)
    findings, resolved = [], []
    if latest:
        findings = sorted(db.scalars(select(TechFinding).where(TechFinding.scan_id == latest.id)),
                          key=lambda f: (SEVERITY_ORDER[f.severity], f.area, f.code, f.url or ""))
        if prev:
            now = {f.fingerprint for f in findings}
            resolved = [f for f in db.scalars(select(TechFinding).where(TechFinding.scan_id == prev.id))
                        if f.fingerprint not in now and was_rechecked(f, latest.summary or {})]
            resolved.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.code))
    return {
        "website": {"id": w.id, "client_id": w.client_id, "url": w.url, "domain": w.normalized_domain},
        "active_scan": scan_out(active) if active else None,
        "latest": scan_out(latest) if latest else None,
        "last_failed": scan_out(scans[0]) if scans and scans[0].status == "failed" else None,
        "findings": [_finding_out(f) for f in findings],
        "resolved": [_finding_out(f) for f in resolved],
        "history": [{"id": s.id, "at": s.created_at, "errors": (s.summary or {}).get("errors", 0),
                     "warnings": (s.summary or {}).get("warnings", 0), "recommendations": (s.summary or {}).get("recommendations", 0)}
                    for s in reversed(done[:history])],
    }


def overview(db: Session, user: User) -> list[dict]:
    visible = accessible_client_ids(db, user)
    q = select(Website).order_by(Website.normalized_domain)
    if visible is not None:
        q = q.where(Website.client_id.in_(visible))
    out = []
    for w in db.scalars(q.limit(500)):
        scans = list(db.scalars(select(TechScan).where(TechScan.website_id == w.id).order_by(TechScan.created_at.desc()).limit(10)))
        done = next((s for s in scans if s.status == "completed"), None)
        sm = (done.summary or {}) if done else {}
        out.append({"website_id": w.id, "client_id": w.client_id, "domain": w.normalized_domain, "url": w.url, "is_demo": w.is_demo,
                    "scanning": any(s.status in ("queued", "running") for s in scans),
                    "last_scan_at": done.created_at if done else None,
                    "errors": sm.get("errors"), "warnings": sm.get("warnings"), "recommendations": sm.get("recommendations"),
                    "new_errors": sm.get("new_errors"), "areas": sm.get("areas")})
    return out
