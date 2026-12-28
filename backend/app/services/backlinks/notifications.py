"""In-app notifications. Lost-backlink alerts go to the responsible employee."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import BacklinkSubmission, Notification, User

REPEAT_QUIET_DAYS = 7  # the same alert for the same backlink is not repeated more often than this


def recipients(db: Session, sub: BacklinkSubmission) -> list[User]:
    """The responsible employee; if that person is gone/inactive, the creator; finally the admins."""
    for uid in (sub.assigned_to, sub.created_by):
        u = db.get(User, uid) if uid else None
        if u is not None and u.is_active:
            return [u]
    return list(db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True))))


def notify(db: Session, sub: BacklinkSubmission, kind: str, title: str, message: str,
           *, repeat_quiet: bool = True) -> int:
    """Create one notification per recipient. Returns how many were created (0 if suppressed as a repeat)."""
    created = 0
    since = datetime.now(timezone.utc) - timedelta(days=REPEAT_QUIET_DAYS)
    for user in recipients(db, sub):
        if repeat_quiet:
            exists = db.scalar(select(Notification.id).where(
                Notification.user_id == user.id, Notification.submission_id == sub.id,
                Notification.kind == kind, Notification.created_at >= since).limit(1))
            if exists:
                continue
        db.add(Notification(user_id=user.id, kind=kind, title=title[:200], message=message, submission_id=sub.id))
        created += 1
    return created


def mark_read(db: Session, user: User, ids: list | None = None) -> int:
    q = select(Notification).where(Notification.user_id == user.id, Notification.is_read.is_(False))
    if ids:
        q = q.where(Notification.id.in_(ids))
    rows = list(db.scalars(q))
    for n in rows:
        n.is_read = True
    db.commit()
    return len(rows)
