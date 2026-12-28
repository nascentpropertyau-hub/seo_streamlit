"""Runs one audit end to end and stores the results.

Stages: 1. health  2. crawl + on-page  3. PageSpeed (mobile + desktop).
A stage that crashes is recorded as an error issue and the other stages still run.
An audit is marked 'completed' only after all stages have run; a site that is down
is a valid result (an error issue), not a failed audit.
"""
import logging
import time
import uuid
from datetime import datetime, timezone

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Audit, AuditIssue, AuditPage, PerformanceResult
from app.services.audit.crawler import crawl
from app.services.audit.health import check_health, get_ssl_info
from app.services.audit.onpage import find_duplicates
from app.services.audit.pagespeed import PageSpeedError, PageSpeedNotConfigured, run_pagespeed
from app.services.audit.types import Issue
from app.services.safe_fetcher import fetch as safe_fetch

log = logging.getLogger("seo.audit")


def _now():
    return datetime.now(timezone.utc)


def run_audit(db: Session, audit_id: uuid.UUID, *, fetch=safe_fetch, ssl_info=get_ssl_info, psi=run_pagespeed,
              api_key: str | None = None, sleep=time.sleep, delay: float | None = None) -> Audit | None:
    settings = get_settings()
    api_key = settings.pagespeed_api_key if api_key is None else api_key
    delay = settings.crawl_delay_seconds if delay is None else delay

    # Claim the audit atomically so it can never run twice.
    claimed = db.execute(
        update(Audit).where(Audit.id == audit_id, Audit.status == "queued")
        .values(status="running", started_at=_now()).returning(Audit.id)
    ).scalar()
    db.commit()
    if claimed is None:
        return None
    audit = db.get(Audit, audit_id)
    db.refresh(audit)  # pick up the status/started_at written by the claim above
    db.commit()        # end the read transaction: do not hold a database connection open while crawling

    issues: list[Issue] = []
    summary: dict = {}
    try:
        # ---- 1. health
        try:
            health = check_health(audit.url, fetch=fetch, ssl_info=ssl_info)
            issues += health.issues
            summary["health"] = health.to_dict()
        except Exception as exc:  # noqa: BLE001 - recorded, not hidden
            log.exception("health stage crashed")
            health = None
            issues.append(Issue("health", "error", "stage_failed", f"The health check crashed: {type(exc).__name__}"))

        reachable = bool(health and health.available and health.final_url)
        target = (health.final_url if reachable else audit.url)

        # ---- 2. crawl + on-page
        pages: list[dict] = []
        if reachable:
            try:
                result = crawl(target, audit.max_pages, fetch, delay=delay, sleep=sleep)
                pages = result.pages
                issues += result.issues
                html_pages = [p for p in pages if "title" in p]
                issues += find_duplicates(html_pages)
                summary["pages_crawled"] = len(pages)
                summary["links_checked"] = result.links_checked
                summary["skipped_by_robots"] = len(result.skipped_by_robots)
            except Exception as exc:  # noqa: BLE001
                log.exception("crawl stage crashed")
                issues.append(Issue("onpage", "error", "stage_failed", f"The page crawl crashed: {type(exc).__name__}"))
        else:
            issues.append(Issue("onpage", "recommendation", "crawl_skipped",
                                "On-page checks were skipped because the website could not be reached."))

        # ---- 3. PageSpeed
        perf_summary: dict = {}
        if audit.run_pagespeed and reachable:
            skipped_noted = False
            for strategy in ("mobile", "desktop"):
                row = PerformanceResult(audit_id=audit.id, strategy=strategy)
                try:
                    res = psi(target, strategy, api_key)
                    row.score, row.rating, row.metrics, row.recommendations = (
                        res["score"], res["rating"], res["metrics"], res["recommendations"])
                    perf_summary[strategy] = {"score": res["score"], "rating": res["rating"]}
                    issues += _performance_issues(strategy, res)
                except PageSpeedNotConfigured:
                    row.error = "PageSpeed API key is not configured"
                    if not skipped_noted:
                        issues.append(Issue("performance", "recommendation", "pagespeed_skipped",
                                            "Speed analysis was skipped: add PAGESPEED_API_KEY to the server configuration."))
                        skipped_noted = True
                except PageSpeedError as exc:
                    row.error = str(exc)[:500]
                    issues.append(Issue("performance", "warning", "pagespeed_failed",
                                        f"PageSpeed analysis failed for {strategy}: {row.error}"))
                db.add(row)
        summary["performance"] = perf_summary

        # ---- store
        for p in pages:
            db.add(AuditPage(audit_id=audit.id, url=p["url"], status_code=p.get("status_code"),
                             response_ms=p.get("response_ms"), title=p.get("title"),
                             meta_description=p.get("meta_description"), h1_count=p.get("h1_count"),
                             h2_count=p.get("h2_count"), images_total=p.get("images_total"),
                             images_missing_alt=p.get("images_missing_alt"), canonical=p.get("canonical"),
                             robots_meta=p.get("robots_meta"), internal_links=p.get("internal_links"),
                             external_links=p.get("external_links")))
        for i in issues:
            db.add(AuditIssue(audit_id=audit.id, category=i.category, severity=i.severity, code=i.code,
                              message=i.message, page_url=i.page_url, detail=i.detail))
        for sev in ("error", "warning", "recommendation"):
            summary[sev + "s"] = sum(i.severity == sev for i in issues)
        audit.summary, audit.status, audit.finished_at = summary, "completed", _now()
        db.commit()
    except Exception as exc:  # noqa: BLE001
        log.exception("audit %s crashed", audit_id)
        db.rollback()
        audit = db.get(Audit, audit_id)
        audit.status, audit.error, audit.finished_at = "failed", f"{type(exc).__name__}: {exc}"[:500], _now()
        db.commit()
    return audit


def _performance_issues(strategy: str, res: dict) -> list[Issue]:
    out = []
    label = strategy.capitalize()
    if res["rating"] == "poor":
        out.append(Issue("performance", "error", "performance_poor", f"{label} performance score is poor ({res['score']}/100)."))
    elif res["rating"] == "needs_improvement":
        out.append(Issue("performance", "warning", "performance_needs_improvement",
                         f"{label} performance score needs improvement ({res['score']}/100)."))
    names = {"lcp_ms": "Largest Contentful Paint", "inp_ms": "Interaction to Next Paint", "cls": "Cumulative Layout Shift",
             "fcp_ms": "First Contentful Paint", "ttfb_ms": "Time to First Byte"}
    for key, m in res["metrics"].items():
        if m["rating"] == "poor":
            unit = "" if key == "cls" else " ms"
            out.append(Issue("performance", "warning", f"{key}_poor",
                             f"{label} {names[key]} is poor ({m['value']}{unit}, {m['source']} data)."))
    for r in res["recommendations"]:
        saving = f" Potential saving: {r['savings_ms']} ms." if r["savings_ms"] else ""
        out.append(Issue("performance", "recommendation", "perf_recommendation",
                         f"{label}: {r['title']}.{saving}", detail={"id": r["id"], "strategy": strategy}))
    return out
