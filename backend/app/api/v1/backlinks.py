"""Backlink tracker, verification and notifications (Phase 3)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.v1.websites import ensure_client_access
from app.core.rate_limit import check_rate_limit
from app.core.security import get_current_user
from app.db.models import (
    BACKLINK_STATUSES, BACKLINK_TYPES, BacklinkCheck, BacklinkSite, BacklinkSubmission, Client, Notification,
    User,
)
from app.db.session import get_db
from app.services.backlinks import notifications as notif
from app.services.backlinks import tracker, verifier
from app.services.dedup_service import accessible_client_ids

router = APIRouter(tags=["backlinks"])


class SubmissionCreate(BaseModel):
    client_id: uuid.UUID
    site_url: str = Field(min_length=3, max_length=500)          # the directory / site
    target_url: str = Field(min_length=3, max_length=1000)       # the client page we link to
    submission_url: str | None = Field(default=None, max_length=1000)
    anchor_text: str | None = Field(default=None, max_length=300)
    backlink_type: str | None = None
    website_id: uuid.UUID | None = None
    assigned_to: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=4000)
    override_reason: str | None = Field(default=None, max_length=2000)   # administrators only


class StatusChange(BaseModel):
    status: str
    referring_url: str | None = Field(default=None, max_length=1000)
    note: str | None = Field(default=None, max_length=2000)


class DetailsUpdate(BaseModel):
    referring_url: str | None = Field(default=None, max_length=1000)
    target_url: str | None = Field(default=None, max_length=1000)
    anchor_text: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=4000)
    assigned_to: uuid.UUID | None = None


def _label(db: Session, viewer_clients: set | None, client_id) -> str | None:
    return db.scalar(select(Client.name).where(Client.id == client_id))


def _out(db: Session, s: BacklinkSubmission) -> dict:
    site = db.get(BacklinkSite, s.site_id) if s.site_id else None
    client = db.get(Client, s.client_id)
    who = db.get(User, s.assigned_to) if s.assigned_to else None
    return {
        "id": s.id, "client_id": s.client_id, "client_name": client.name if client else None,
        "site_domain": site.normalized_domain if site else None, "site_name": site.display_name if site else None,
        "target_url": s.target_url, "referring_url": s.referring_url, "anchor_text": s.anchor_text,
        "backlink_type": s.backlink_type, "status": s.status, "assigned_to": s.assigned_to,
        "assigned_name": who.name if who else None, "notes": s.notes,
        "submitted_at": s.submitted_at, "verified_at": s.verified_at, "created_at": s.created_at,
        "is_dofollow": s.is_dofollow, "found_anchor": s.found_anchor, "last_http_status": s.last_http_status,
        "target_http_status": s.target_http_status, "last_checked_at": s.last_checked_at,
        "last_outcome": s.last_outcome, "failed_checks": s.failed_checks, "is_demo": s.is_demo,
    }


def _get(db: Session, user: User, sid: uuid.UUID) -> BacklinkSubmission:
    s = db.get(BacklinkSubmission, sid)
    if s is None:
        raise HTTPException(404, "Backlink not found")
    ensure_client_access(db, user, s.client_id)
    return s


@router.get("/backlinks/meta")
def meta(user: User = Depends(get_current_user)):
    return {"statuses": list(BACKLINK_STATUSES), "types": list(BACKLINK_TYPES),
            "manual_transitions": {k: sorted(v) for k, v in tracker.MANUAL_TRANSITIONS.items()}}


@router.get("/backlinks")
def list_backlinks(client_id: uuid.UUID | None = None, status: str | None = None,
                   assigned_to: uuid.UUID | None = None, q: str | None = Query(default=None, max_length=200),
                   limit: int = Query(default=200, ge=1, le=500),
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    visible = accessible_client_ids(db, user)
    cond = []
    if visible is not None:
        cond.append(BacklinkSubmission.client_id.in_(visible))
    if client_id:
        ensure_client_access(db, user, client_id)
        cond.append(BacklinkSubmission.client_id == client_id)
    if status:
        if status not in BACKLINK_STATUSES:
            raise HTTPException(422, "Unknown status")
        cond.append(BacklinkSubmission.status == status)
    if assigned_to:
        cond.append(BacklinkSubmission.assigned_to == assigned_to)
    if q:
        like = f"%{q.strip().lower()}%"
        cond.append(or_(func.lower(BacklinkSubmission.target_url).like(like),
                        func.lower(BacklinkSubmission.referring_url).like(like),
                        BacklinkSubmission.site_id.in_(select(BacklinkSite.id).where(
                            BacklinkSite.normalized_domain.like(like)))))
    counts = dict(db.execute(select(BacklinkSubmission.status, func.count()).where(*cond)
                             .group_by(BacklinkSubmission.status)).all())
    rows = db.scalars(select(BacklinkSubmission).where(*cond).order_by(BacklinkSubmission.created_at.desc()).limit(limit))
    return {"counts": {s: counts.get(s, 0) for s in BACKLINK_STATUSES}, "items": [_out(db, r) for r in rows]}


@router.post("/backlinks", status_code=201)
def create_backlink(body: SubmissionCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, body.client_id)
    check_rate_limit(f"bl-create:{user.id}", limit=60, window_seconds=60)
    try:
        sub = tracker.create_submission(
            db, user, client_id=body.client_id, site_url=body.site_url, target_url=body.target_url,
            submission_url=body.submission_url, anchor_text=body.anchor_text, backlink_type=body.backlink_type,
            website_id=body.website_id, assigned_to=body.assigned_to, notes=body.notes,
            override_reason=body.override_reason)
    except tracker.DuplicateSubmission as dup:
        raise HTTPException(409, jsonable_encoder({
            "code": "duplicate", "kind": dup.kind, "message": dup.message,
            "can_override": user.role == "admin", "domain": dup.info.domain,
            "site_status": dup.info.site_status, "history": dup.info.history}))
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return _out(db, sub)


@router.get("/backlinks/{sid}")
def get_backlink(sid: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = _get(db, user, sid)
    checks = db.scalars(select(BacklinkCheck).where(BacklinkCheck.submission_id == sid)
                        .order_by(BacklinkCheck.checked_at.desc()).limit(50))
    out = _out(db, s)
    out["checks"] = [{"id": c.id, "checked_at": c.checked_at, "outcome": c.outcome, "http_status": c.http_status,
                      "target_http_status": c.target_http_status, "final_url": c.final_url,
                      "link_found": c.link_found, "is_dofollow": c.is_dofollow, "anchor_found": c.anchor_found,
                      "status_before": c.status_before, "status_after": c.status_after, "detail": c.detail}
                     for c in checks]
    return out


@router.patch("/backlinks/{sid}")
def update_backlink(sid: uuid.UUID, body: DetailsUpdate, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    _get(db, user, sid)
    try:
        s = tracker.update_details(db, user, sid, **body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return _out(db, s)


@router.post("/backlinks/{sid}/status")
def set_status(sid: uuid.UUID, body: StatusChange, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    _get(db, user, sid)
    try:
        s = tracker.change_status(db, user, sid, body.status, referring_url=body.referring_url, note=body.note)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return _out(db, s)


@router.post("/backlinks/{sid}/verify")
def verify_now(sid: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = _get(db, user, sid)
    check_rate_limit(f"bl-verify:{user.id}", limit=30, window_seconds=60)
    try:
        verifier.verify_submission(db, s)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return get_backlink(sid, db, user)


@router.post("/backlinks/verify-due")
def verify_due(client_id: uuid.UUID | None = None, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    if user.role not in ("admin", "manager"):
        raise HTTPException(403, "Managers and administrators only")
    check_rate_limit(f"bl-verify-due:{user.id}", limit=3, window_seconds=60)
    return verifier.verify_due(db, limit=100, min_age_hours=0, client_id=client_id)


# ------------------------------------------------------------- notifications
@router.get("/notifications")
def my_notifications(unread_only: bool = False, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        q = q.where(Notification.is_read.is_(False))
    unread = db.scalar(select(func.count()).select_from(Notification)
                       .where(Notification.user_id == user.id, Notification.is_read.is_(False)))
    items = db.scalars(q.order_by(Notification.created_at.desc()).limit(50))
    return {"unread": unread, "items": [
        {"id": n.id, "kind": n.kind, "title": n.title, "message": n.message, "submission_id": n.submission_id,
         "is_read": n.is_read, "created_at": n.created_at} for n in items]}


class ReadBody(BaseModel):
    ids: list[uuid.UUID] | None = None


@router.post("/notifications/read")
def read_notifications(body: ReadBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"marked": notif.mark_read(db, user, body.ids)}
