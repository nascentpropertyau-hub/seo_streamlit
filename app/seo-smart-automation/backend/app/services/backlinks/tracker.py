"""Backlink submission tracker (Phase 3).

Employees record work here; the verifier (verifier.py) is the ONLY code that may set a
submission to 'live' or 'lost'. A submission that someone says is done is merely 'submitted'
until a real fetch of the referring page has found the link.

Duplicate protection (ties into Section H):
  * every ACTIVE submission owns exactly one client_site_usage row (unique partial index
    uq_backlink_active_usage), so a client cannot have two active submissions on one site;
  * a second one needs an admin override, which adds one extra single-use usage row;
  * failed / rejected submissions release their usage row, so a retry is allowed.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    BACKLINK_TYPES, BacklinkSite, BacklinkSubmission, ClientSiteUsage, SubmissionPage, User, Website,
)
from app.services.dedup_service import (
    NON_REUSABLE_STATUSES, Candidate, DuplicateInfo, _duplicate, _lock_domain, accessible_client_ids,
    override_duplicate, register_discovery,
)
from app.services.url_normalizer import InvalidURL, normalize_domain, normalize_url

ACTIVE_EXCLUDED = ("failed", "rejected")

# What a person may do by hand. 'live' and 'lost' are deliberately absent: only verification sets them.
MANUAL_TRANSITIONS = {
    "pending": {"in_progress", "submitted", "failed", "rejected"},
    "in_progress": {"pending", "submitted", "failed", "rejected"},
    "submitted": {"failed", "rejected"},
    "failed": {"pending"},          # retry
    "lost": {"pending"},            # submit again
    "live": set(),                  # a live backlink only changes through verification
    "rejected": set(),
}


class DuplicateSubmission(Exception):
    """Raised when a submission would break a duplicate rule. Carries the readable history."""

    def __init__(self, kind: str, info: DuplicateInfo, message: str):
        super().__init__(message)
        self.kind, self.info, self.message = kind, info, message


def _check_access(db: Session, user: User, client_id) -> None:
    visible = accessible_client_ids(db, user)
    if visible is not None and client_id not in visible:
        raise PermissionError("You are not assigned to this client")


def clean_target(raw: str) -> str:
    """Validate and tidy a URL typed by a person; returns it with a scheme."""
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("URL is required")
    url = raw if "://" in raw else "https://" + raw
    try:
        normalize_url(url)
    except InvalidURL as exc:
        raise ValueError(f"Invalid URL '{raw}': {exc}") from exc
    return url


def _active_for(db: Session, usage_id):
    return db.scalar(select(BacklinkSubmission).where(
        BacklinkSubmission.usage_id == usage_id, BacklinkSubmission.status.not_in(ACTIVE_EXCLUDED)))


def _resolve_site(db: Session, user: User, client_id, site_url: str, sub_url: str | None) -> tuple[BacklinkSite, SubmissionPage | None]:
    domain = normalize_domain(site_url)
    page = None
    if sub_url:
        page = db.scalar(select(SubmissionPage).where(SubmissionPage.normalized_url == sub_url))
        if page is not None:
            site = db.get(BacklinkSite, page.site_id)
            if site.normalized_domain != domain:
                raise ValueError(f"That submission URL is already registered under {site.normalized_domain}, "
                                 f"not {domain}")
            return site, page
    site = db.scalar(select(BacklinkSite).where(BacklinkSite.normalized_domain == domain))
    if site is None:
        # A site nobody has recorded yet: it enters the global registry through the normal Section H path.
        register_discovery(db, user, [Candidate(url=site_url, submission_url=sub_url, source="manual")],
                           client_id=client_id, source="manual")
        site = db.scalar(select(BacklinkSite).where(BacklinkSite.normalized_domain == domain))
        if site is None:
            raise ValueError("Could not register the site")
        page = db.scalar(select(SubmissionPage).where(SubmissionPage.normalized_url == sub_url)) if sub_url else None
    return site, page


def create_submission(db: Session, user: User, *, client_id, site_url: str, target_url: str,
                      submission_url: str | None = None, anchor_text: str | None = None,
                      backlink_type: str | None = None, website_id=None, assigned_to=None,
                      notes: str | None = None, override_reason: str | None = None) -> BacklinkSubmission:
    _check_access(db, user, client_id)
    target_url = clean_target(target_url)
    site_url = clean_target(site_url)
    sub_url = normalize_url(clean_target(submission_url)) if submission_url else None
    if backlink_type is not None and backlink_type not in BACKLINK_TYPES:
        raise ValueError(f"backlink_type must be one of: {', '.join(BACKLINK_TYPES)}")
    if sub_url and normalize_domain(sub_url) != normalize_domain(site_url):
        raise ValueError("The submission URL must be on the same domain as the backlink site")
    if website_id:
        website = db.get(Website, website_id)
        if website is None or website.client_id != client_id:
            raise ValueError("That website does not belong to this client")
    if assigned_to and db.get(User, assigned_to) is None:
        raise ValueError("Unknown employee")
    if override_reason is not None and user.role != "admin":
        raise PermissionError("Only administrators can override duplicate restrictions")

    site, page = _resolve_site(db, user, client_id, site_url, sub_url)
    if site.status in NON_REUSABLE_STATUSES:
        raise ValueError(f"{site.normalized_domain} is marked '{site.status}' and cannot be used")

    try:
        _lock_domain(db, site.normalized_domain)
        if sub_url and page is None:
            page = SubmissionPage(site_id=site.id, normalized_url=sub_url)
            db.add(page)
            db.flush()
        usages = list(db.scalars(select(ClientSiteUsage).where(
            ClientSiteUsage.client_id == client_id, ClientSiteUsage.site_id == site.id)))
        free = next((u for u in usages if _active_for(db, u.id) is None), None)
        if free is None and usages:
            active = [a for a in (_active_for(db, u.id) for u in usages) if a]
            if not (override_reason and user.role == "admin"):
                db.rollback()
                kind, msg = _duplicate_kind(active, target_url, page)
                raise DuplicateSubmission(kind, _duplicate(db, user, kind, site, client_id), msg)
            ov = override_duplicate(db, user, site.id, "client", override_reason, client_id=client_id, commit=False)
            free = db.scalar(select(ClientSiteUsage).where(ClientSiteUsage.override_id == ov.id))
        if free is None:  # first use of this site by this client
            free = ClientSiteUsage(client_id=client_id, site_id=site.id, created_by=user.id)
            db.add(free)
            db.flush()
        if backlink_type is None and site.category in BACKLINK_TYPES:
            backlink_type = site.category      # so diversity can be measured without extra typing
        sub = BacklinkSubmission(
            client_id=client_id, website_id=website_id, site_id=site.id, submission_page_id=page.id if page else None,
            usage_id=free.id, target_url=target_url, anchor_text=(anchor_text or None), backlink_type=backlink_type,
            assigned_to=assigned_to or user.id, created_by=user.id, notes=notes, status="pending")
        db.add(sub)
        db.commit()
        return sub
    except IntegrityError:
        # Safety net: the database refused the write, e.g. two people raced for the same site.
        db.rollback()
        kind = "same_domain"
        raise DuplicateSubmission(kind, _duplicate(db, user, kind, site, client_id),
                                  "This client already has an active backlink on this site")


def _duplicate_kind(active: list, target_url: str, page: SubmissionPage | None) -> tuple[str, str]:
    t = normalize_url(target_url)
    if any(a.target_url and normalize_url(a.target_url) == t and (page is None or a.submission_page_id == page.id)
           for a in active):
        return ("same_target_and_submission",
                "This target page was already submitted to this exact submission page for this client")
    if page is not None and any(a.submission_page_id == page.id for a in active):
        return "same_submission_url", "This submission URL was already used for this client"
    return "same_domain", "This client already has an active backlink on this site"


def _own(db: Session, user: User, sub_id) -> BacklinkSubmission:
    sub = db.get(BacklinkSubmission, sub_id)
    if sub is None:
        raise LookupError("Submission not found")
    _check_access(db, user, sub.client_id)
    return sub


def change_status(db: Session, user: User, sub_id, new_status: str, *, referring_url: str | None = None,
                  note: str | None = None) -> BacklinkSubmission:
    sub = _own(db, user, sub_id)
    if new_status in ("live", "lost"):
        raise ValueError("'live' and 'lost' are set only by verification, never by hand")
    if new_status not in MANUAL_TRANSITIONS.get(sub.status, set()):
        raise ValueError(f"Cannot change a '{sub.status}' backlink to '{new_status}'")
    if referring_url:
        sub.referring_url = clean_target(referring_url)
    if new_status == "submitted":
        sub.submitted_at = datetime.now(timezone.utc)
    if new_status == "pending":
        sub.failed_checks = 0
    if note:
        sub.notes = ((sub.notes + "\n") if sub.notes else "") + note.strip()
    sub.status = new_status
    try:
        db.commit()
    except IntegrityError:  # retrying a failed backlink whose usage slot was taken meanwhile
        db.rollback()
        raise ValueError("Another active backlink now uses this site for this client; "
                         "ask an administrator for an override")
    return sub


def update_details(db: Session, user: User, sub_id, *, referring_url=None, anchor_text=None, notes=None,
                   assigned_to=None, target_url=None) -> BacklinkSubmission:
    sub = _own(db, user, sub_id)
    if referring_url is not None:
        sub.referring_url = clean_target(referring_url) if referring_url.strip() else None
    if target_url is not None:
        sub.target_url = clean_target(target_url)
    if anchor_text is not None:
        sub.anchor_text = anchor_text.strip() or None
    if notes is not None:
        sub.notes = notes.strip() or None
    if assigned_to is not None:
        if db.get(User, assigned_to) is None:
            raise ValueError("Unknown employee")
        sub.assigned_to = assigned_to
    db.commit()
    return sub
