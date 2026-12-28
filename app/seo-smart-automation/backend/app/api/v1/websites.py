"""Websites (per client) and website audits."""
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.rate_limit import check_rate_limit
from app.core.security import get_current_user
from app.db.models import (
    Audit, AuditIssue, AuditPage, Client, PerformanceResult, User, Website,
)
from app.db.session import get_db
from app.services.dedup_service import accessible_client_ids
from app.services.safe_fetcher import UnsafeURLError, validate_url
from app.services.url_normalizer import InvalidURL, normalize_domain

router = APIRouter(tags=["websites and audits"])


def ensure_client_access(db: Session, user: User, client_id: uuid.UUID) -> Client:
    client = db.get(Client, client_id)
    if client is None:
        raise HTTPException(404, "Client not found")
    visible = accessible_client_ids(db, user)
    if visible is not None and client_id not in visible:
        raise HTTPException(403, "You are not assigned to this client")
    return client


def clean_url(raw: str) -> str:
    """Add https:// if missing and validate. Returns the URL or raises HTTP 422."""
    url = raw.strip()
    if "://" not in url:
        url = "https://" + url
    try:
        normalize_domain(url)
        validate_url(url)
    except (InvalidURL, UnsafeURLError) as exc:
        raise HTTPException(422, f"Invalid website URL: {exc}")
    return url


# ------------------------------------------------------------------ websites
class WebsiteCreate(BaseModel):
    client_id: uuid.UUID
    url: str = Field(min_length=3, max_length=500)
    niche: str | None = Field(default=None, max_length=160)
    industry: str | None = Field(default=None, max_length=160)
    country: str | None = Field(default=None, max_length=80)
    location: str | None = Field(default=None, max_length=160)


def _latest_audit(db: Session, website_id):
    return db.scalar(select(Audit).where(Audit.website_id == website_id).order_by(Audit.created_at.desc()).limit(1))


def _website_out(db: Session, w: Website) -> dict:
    a = _latest_audit(db, w.id)
    return {"id": w.id, "client_id": w.client_id, "url": w.url, "domain": w.normalized_domain, "niche": w.niche,
            "industry": w.industry, "country": w.country, "location": w.location, "is_demo": w.is_demo,
            "latest_audit": None if a is None else {
                "id": a.id, "status": a.status, "created_at": a.created_at,
                "errors": (a.summary or {}).get("errors"), "warnings": (a.summary or {}).get("warnings")}}


@router.get("/websites")
def list_websites(client_id: uuid.UUID | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    visible = accessible_client_ids(db, user)
    q = select(Website).order_by(Website.created_at.desc())
    if visible is not None:
        q = q.where(Website.client_id.in_(visible))
    if client_id:
        ensure_client_access(db, user, client_id)
        q = q.where(Website.client_id == client_id)
    return [_website_out(db, w) for w in db.scalars(q.limit(500))]


@router.post("/websites", status_code=201)
def create_website(body: WebsiteCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, body.client_id)
    url = clean_url(body.url)
    w = Website(client_id=body.client_id, url=url, normalized_domain=normalize_domain(url), niche=body.niche,
                industry=body.industry, country=body.country, location=body.location)
    db.add(w)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This website is already added for this client")
    return _website_out(db, w)


# -------------------------------------------------------------------- audits
class AuditCreate(BaseModel):
    client_id: uuid.UUID
    website_id: uuid.UUID | None = None
    url: str | None = Field(default=None, max_length=1000)
    max_pages: int = Field(default=25, ge=1, le=50)
    run_pagespeed: bool = True

    @model_validator(mode="after")
    def need_target(self):
        if not self.website_id and not self.url:
            raise ValueError("Provide a website_id or a url")
        return self


def _audit_out(a: Audit) -> dict:
    return {"id": a.id, "client_id": a.client_id, "website_id": a.website_id, "url": a.url, "status": a.status,
            "max_pages": a.max_pages, "run_pagespeed": a.run_pagespeed, "created_at": a.created_at,
            "started_at": a.started_at, "finished_at": a.finished_at, "error": a.error, "summary": a.summary}


@router.post("/audits", status_code=202)
def start_audit(body: AuditCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, body.client_id)
    check_rate_limit(f"audit:{user.id}", limit=10, window_seconds=60)
    active = db.scalar(select(func.count()).select_from(Audit)
                       .where(Audit.requested_by == user.id, Audit.status.in_(("queued", "running"))))
    if active >= 3:
        raise HTTPException(429, "You already have 3 audits in progress. Wait for one to finish.")

    website = None
    if body.website_id:
        website = db.get(Website, body.website_id)
        if website is None or website.client_id != body.client_id:
            raise HTTPException(404, "Website not found for this client")
    url = clean_url(body.url or website.url)
    if website and normalize_domain(url) != website.normalized_domain:
        raise HTTPException(422, "The URL must be on the website's domain")

    audit = Audit(client_id=body.client_id, website_id=website.id if website else None, requested_by=user.id,
                  url=url, max_pages=body.max_pages, run_pagespeed=body.run_pagespeed)
    db.add(audit)
    db.commit()

    from app.workers.tasks import run_audit_task  # imported here so the API starts without a broker
    try:
        run_audit_task.delay(str(audit.id))
    except Exception:  # noqa: BLE001 - broker down
        db.refresh(audit)
        if audit.status == "queued":
            audit.status, audit.error = "failed", "Task queue unavailable. Is Redis running and the worker started?"
            db.commit()
    db.refresh(audit)
    return _audit_out(audit)


@router.get("/audits")
def list_audits(client_id: uuid.UUID | None = None, website_id: uuid.UUID | None = None,
                limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    visible = accessible_client_ids(db, user)
    q = select(Audit).order_by(Audit.created_at.desc()).limit(limit)
    if visible is not None:
        q = q.where(Audit.client_id.in_(visible))
    if client_id:
        ensure_client_access(db, user, client_id)
        q = q.where(Audit.client_id == client_id)
    if website_id:
        q = q.where(Audit.website_id == website_id)
    return [_audit_out(a) for a in db.scalars(q)]


@router.get("/audits/{audit_id}")
def get_audit(audit_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    audit = db.get(Audit, audit_id)
    if audit is None:
        raise HTTPException(404, "Audit not found")
    ensure_client_access(db, user, audit.client_id)
    order = {"error": 0, "warning": 1, "recommendation": 2}
    issues = sorted(db.scalars(select(AuditIssue).where(AuditIssue.audit_id == audit_id)),
                    key=lambda i: (order[i.severity], i.category, i.code))
    out = _audit_out(audit)
    out["issues"] = [{"id": i.id, "category": i.category, "severity": i.severity, "code": i.code,
                      "message": i.message, "page_url": i.page_url, "detail": i.detail} for i in issues]
    out["pages"] = [{c: getattr(p, c) for c in ("url", "status_code", "response_ms", "title", "meta_description",
                                                "h1_count", "h2_count", "images_missing_alt", "canonical",
                                                "robots_meta", "internal_links", "external_links")}
                    for p in db.scalars(select(AuditPage).where(AuditPage.audit_id == audit_id).order_by(AuditPage.url))]
    out["performance"] = [{"strategy": p.strategy, "score": p.score, "rating": p.rating, "metrics": p.metrics,
                           "recommendations": p.recommendations, "error": p.error}
                          for p in db.scalars(select(PerformanceResult).where(PerformanceResult.audit_id == audit_id))]
    return out
