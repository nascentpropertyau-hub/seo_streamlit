"""Notifications page support (Phase 8): full history, filters, e-mail preference. The bell keeps using
GET /notifications and POST /notifications/read from the backlinks router."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.rate_limit import check_rate_limit
from app.core.security import get_current_user, require_roles
from app.db.models import Notification, User
from app.db.session import get_db
from app.services import digest

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("/history")
def history(kind: str | None = Query(default=None, max_length=30), unread_only: bool = False,
            limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=100000),
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(Notification).where(Notification.user_id == user.id)
    if kind:
        q = q.where(Notification.kind == kind)
    if unread_only:
        q = q.where(Notification.is_read.is_(False))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    unread = db.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == user.id, Notification.is_read.is_(False)))
    kinds = list(db.scalars(select(Notification.kind).where(Notification.user_id == user.id).distinct().order_by(Notification.kind)))
    items = db.scalars(q.order_by(Notification.created_at.desc(), Notification.id).limit(limit).offset(offset))
    return {"total": total, "unread": unread, "kinds": kinds, "items": [
        {"id": n.id, "kind": n.kind, "title": n.title, "message": n.message, "submission_id": n.submission_id,
         "is_read": n.is_read, "created_at": n.created_at} for n in items]}


class PrefBody(BaseModel):
    email_digest: bool


@router.get("/preferences")
def get_prefs(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"email_digest": digest.get_pref(db, user), "email": user.email, "email_available": digest.configured()}


@router.put("/preferences")
def put_prefs(body: PrefBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if body.email_digest and not digest.configured():
        raise HTTPException(422, "E-mail is not set up on this server yet. Ask an administrator to configure SMTP.")
    return {"email_digest": digest.set_pref(db, user, body.email_digest), "email": user.email, "email_available": digest.configured()}


@router.post("/digest/run")
def run_digest_now(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    check_rate_limit(f"digest-run:{user.id}", limit=3, window_seconds=60)
    return digest.run_digest(db)
