"""Optional e-mail digest of unread notifications (Phase 8). In-app notifications always work; e-mail is opt-in per
user and only active when SMTP is configured. A notification counts as e-mailed only after the mail server accepted
the message, so a failure is retried on the next run instead of being lost."""
import logging
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Notification, NotificationDelivery, User, UserPref

log = logging.getLogger("seo")
MAX_AGE_DAYS = 3        # older unread alerts are not e-mailed (e.g. right after someone opts in)
MAX_PER_MAIL = 40


def configured() -> bool:
    s = get_settings()
    return bool(s.smtp_host and s.smtp_from)


def get_pref(db: Session, user: User) -> bool:
    p = db.get(UserPref, user.id)
    return bool(p and p.email_digest)


def set_pref(db: Session, user: User, enabled: bool) -> bool:
    p = db.get(UserPref, user.id)
    if p is None:
        p = UserPref(user_id=user.id, email_digest=enabled)
        db.add(p)
    p.email_digest = enabled
    db.commit()
    return enabled


def _send(msg: EmailMessage) -> None:
    s = get_settings()
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
        if s.smtp_starttls:
            smtp.starttls()
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)


def _compose(user: User, notes: list[Notification], more: int) -> EmailMessage:
    s = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"] = s.smtp_from, user.email
    msg["Subject"] = f"SEO Smart Automation: {len(notes) + more} new notification(s)"
    lines = [f"Hello {user.name},", "", "You have unread notifications:", ""]
    for n in notes:
        lines += [f"- {n.title}", f"  {n.message}", ""]
    if more:
        lines += [f"...and {more} more in the app.", ""]
    if s.app_url:
        lines += [f"Open the app: {s.app_url}", ""]
    lines += ["You receive this because you turned on e-mail notifications. You can turn them off in the app (Notifications page)."]
    msg.set_content("\n".join(lines))
    return msg


def run_digest(db: Session, sender=None) -> dict:
    """E-mail every opted-in active user their unread, not-yet-e-mailed notifications. `sender` is injectable for tests."""
    if not configured():
        return {"skipped": "e-mail is not configured (set SMTP_HOST and SMTP_FROM)", "sent": 0, "failed": 0}
    sender = sender or _send
    since = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    sent = failed = 0
    users = db.scalars(select(User).join(UserPref, UserPref.user_id == User.id)
                       .where(UserPref.email_digest.is_(True), User.is_active.is_(True)))
    for user in list(users):
        notes = list(db.scalars(select(Notification).outerjoin(NotificationDelivery, NotificationDelivery.notification_id == Notification.id)
                                .where(Notification.user_id == user.id, Notification.is_read.is_(False),
                                       Notification.created_at >= since, NotificationDelivery.notification_id.is_(None))
                                .order_by(Notification.created_at.desc())))
        if not notes:
            continue
        batch, more = notes[:MAX_PER_MAIL], max(0, len(notes) - MAX_PER_MAIL)
        try:
            sender(_compose(user, batch, more))
        except Exception:  # noqa: BLE001  one bad mailbox must not stop the others
            log.exception("digest e-mail to user %s failed", user.id)
            failed += 1
            continue
        for n in notes:          # the 'more' ones are summarised in the mail, so they count as delivered too
            db.add(NotificationDelivery(notification_id=n.id))
        db.commit()
        sent += 1
    return {"sent": sent, "failed": failed}
