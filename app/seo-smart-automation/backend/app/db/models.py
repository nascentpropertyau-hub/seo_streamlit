"""Database models (Phase 1).

Duplicate prevention (Section H) is enforced HERE and in the migration
(unique indexes, CHECK constraints, triggers) - not only in application code.
Look for the comments marked  [SECTION H].
"""
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer,
    String, Text, TypeDecorator, UniqueConstraint, Uuid, func, text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base

ROLES = ("admin", "manager", "employee")
BACKLINK_STATUSES = ("pending", "in_progress", "submitted", "live", "failed", "rejected", "lost")
TASK_STATUSES = ("pending", "in_progress", "completed", "failed", "overdue")   # "overdue" is legacy: new code derives it
TASK_PRIORITIES = ("low", "normal", "high", "urgent")
BACKLINK_TYPES = (
    "business_directory", "local_citation", "social_bookmarking", "profile_creation", "blog_comment",
    "guest_post", "article_submission", "forum", "niche_directory", "resource_page", "supplier_directory",
    "industry_association", "editorial_pr", "community_discussion", "educational_resource", "other",
)
# Statuses a person may set by hand. 'live' and 'lost' are set ONLY by verification.
MANUAL_BACKLINK_STATUSES = ("pending", "in_progress", "submitted", "failed", "rejected")
KEYWORD_DEVICES = ("desktop", "mobile")
RUN_STATUSES = ("queued", "running", "completed", "failed")
SITE_STATUSES = (
    "new_opportunity", "not_reviewed", "approved", "rejected", "assigned",
    "submitted", "live", "unavailable", "duplicate",
)


class UTCDateTime(TypeDecorator):
    """Timezone-aware UTC datetimes on every database (SQLite drops the timezone, so it is restored here)."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


def _in(column: str, values) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _pk():
    return mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _ts():
    return mapped_column(UTCDateTime(), server_default=func.now(), nullable=False)


# --------------------------------------------------------------------------- access
class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="employee")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (CheckConstraint(_in("role", ROLES), name="ck_users_role"),)


class Client(Base):
    __tablename__ = "clients"
    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = _ts()


class ClientAssignment(Base):
    """Which employees may see which clients (managers/admins see all)."""
    __tablename__ = "client_assignments"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)


class Website(Base):
    __tablename__ = "websites"
    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    niche: Mapped[str | None] = mapped_column(String(160))
    industry: Mapped[str | None] = mapped_column(String(160))
    country: Mapped[str | None] = mapped_column(String(80))
    location: Mapped[str | None] = mapped_column(String(160))
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("client_id", "normalized_domain", name="uq_website_client_domain"),)


# --------------------------------------------------------------------- [SECTION H]
class BacklinkSite(Base):
    """GLOBAL registry: one row per backlink website known to the whole company.
    normalized_domain is UNIQUE, so the same site can never be stored twice."""
    __tablename__ = "backlink_sites"
    id: Mapped[uuid.UUID] = _pk()
    normalized_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(60))
    source: Mapped[str] = mapped_column(String(60), nullable=False)  # csv_seed, manual_entry, dataforseo_serp...
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="new_opportunity")
    first_suggested_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        UniqueConstraint("normalized_domain", name="uq_backlink_sites_domain"),
        # Stored value must already be normalized (lowercase, no scheme/www/path).
        CheckConstraint(
            "normalized_domain ~ '^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$' AND normalized_domain NOT LIKE 'www.%'",
            name="ck_backlink_sites_domain_normalized",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "length(normalized_domain) > 0 AND normalized_domain NOT GLOB '*[^a-z0-9.-]*' "
            "AND normalized_domain NOT LIKE 'www.%'",
            name="ck_backlink_sites_domain_normalized",
        ).ddl_if(dialect="sqlite"),
        CheckConstraint(_in("status", SITE_STATUSES), name="ck_backlink_sites_status"),
    )


class SubmissionPage(Base):
    """GLOBAL: each normalized submission URL may exist once in the whole company."""
    __tablename__ = "submission_pages"
    id: Mapped[uuid.UUID] = _pk()
    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("backlink_sites.id", ondelete="CASCADE"), nullable=False)
    normalized_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    http_status: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        UniqueConstraint("normalized_url", name="uq_submission_pages_url"),
        CheckConstraint("normalized_url ~ '^https?://[^/#]+' AND normalized_url NOT LIKE '%#%'",
                        name="ck_submission_pages_url_normalized").ddl_if(dialect="postgresql"),
        CheckConstraint("normalized_url LIKE 'http%://_%' AND normalized_url NOT LIKE '%#%'",
                        name="ck_submission_pages_url_normalized").ddl_if(dialect="sqlite"),
    )


class DiscoveryRun(Base):
    """History of every discovery/import run: who ran it and what it found."""
    __tablename__ = "discovery_runs"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("clients.id"))
    source: Mapped[str] = mapped_column(String(60), nullable=False)
    found_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = _ts()


class DuplicateOverride(Base):
    """ADMIN-ONLY, APPEND-ONLY record of every override. Each override is single-use:
    it unlocks exactly one extra suggestion and/or one extra client usage.
    Admin check, name snapshot and immutability are enforced by DB triggers."""
    __tablename__ = "duplicate_overrides"
    id: Mapped[uuid.UUID] = _pk()
    scope: Mapped[str] = mapped_column(String(10), nullable=False)  # global | client | both
    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("backlink_sites.id"), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("clients.id"))
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    admin_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    admin_name: Mapped[str] = mapped_column(String(120), nullable=False)  # snapshot, set by trigger
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint(_in("scope", ("global", "client", "both")), name="ck_override_scope"),
        CheckConstraint("length(trim(reason)) >= 15", name="ck_override_reason_len"),
        CheckConstraint("scope = 'global' OR client_id IS NOT NULL", name="ck_override_client_required"),
    )


class Suggestion(Base):
    """GLOBAL append-only history of who was shown which site, for which client.
    kind='discovery' is allowed once per site, company-wide (partial unique index)."""
    __tablename__ = "suggestions"
    id: Mapped[uuid.UUID] = _pk()
    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("backlink_sites.id", ondelete="CASCADE"), nullable=False)
    suggested_to: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("clients.id"))
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # discovery | client_reuse | override
    override_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("duplicate_overrides.id"))
    discovery_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("discovery_runs.id"))
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint(_in("kind", ("discovery", "client_reuse", "override")), name="ck_suggestions_kind"),
        CheckConstraint("(kind = 'override') = (override_id IS NOT NULL)", name="ck_suggestions_override_link"),
        Index("uq_suggestions_first_discovery", "site_id", unique=True, postgresql_where=text("kind = 'discovery'"), sqlite_where=text("kind = 'discovery'")),
        Index("uq_suggestions_override_once", "override_id", unique=True, postgresql_where=text("override_id IS NOT NULL"), sqlite_where=text("override_id IS NOT NULL")),
    )


class ClientSiteUsage(Base):
    """CLIENT level: which site was used for which client's campaign.
    One normal row per (client, site); an extra row needs a (single-use) override."""
    __tablename__ = "client_site_usage"
    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("backlink_sites.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="assigned")
    override_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("duplicate_overrides.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint(_in("status", SITE_STATUSES), name="ck_client_site_usage_status"),
        Index("uq_client_site_usage_normal", "client_id", "site_id", unique=True,
              postgresql_where=text("override_id IS NULL"), sqlite_where=text("override_id IS NULL")),
        Index("uq_client_site_usage_override_once", "override_id", unique=True,
              postgresql_where=text("override_id IS NOT NULL"), sqlite_where=text("override_id IS NOT NULL")),
    )


# --------------------------------------------------------------------- work records
class BacklinkSubmission(Base):
    __tablename__ = "backlink_submissions"
    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    website_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("websites.id"))
    site_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("backlink_sites.id"))
    submission_page_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("submission_pages.id"))
    target_url: Mapped[str | None] = mapped_column(String(1000))
    anchor_text: Mapped[str | None] = mapped_column(String(300))
    backlink_type: Mapped[str | None] = mapped_column(String(60))
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = _ts()
    # ---- Phase 3: where the link should appear, and what verification last saw
    referring_url: Mapped[str | None] = mapped_column(String(1000))   # page that should contain the link
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    is_dofollow: Mapped[bool | None] = mapped_column(Boolean)         # None = not verified yet
    found_anchor: Mapped[str | None] = mapped_column(String(300))
    last_http_status: Mapped[int | None] = mapped_column(Integer)     # of the referring page
    target_http_status: Mapped[int | None] = mapped_column(Integer)   # of the destination page
    last_final_url: Mapped[str | None] = mapped_column(String(1000))
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_outcome: Mapped[str | None] = mapped_column(String(30))
    failed_checks: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Section H at submission level: each ACTIVE submission owns exactly one client_site_usage row.
    usage_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("client_site_usage.id"))
    __table_args__ = (
        Index("uq_backlink_active_usage", "usage_id", unique=True,
              postgresql_where=text("usage_id IS NOT NULL AND status NOT IN ('failed', 'rejected')"),
              sqlite_where=text("usage_id IS NOT NULL AND status NOT IN ('failed', 'rejected')")),
        CheckConstraint(_in("status", BACKLINK_STATUSES), name="ck_backlink_status"),
        # A backlink is never 'live' just because someone says so: verification must have confirmed it.
        CheckConstraint("status <> 'live' OR verified_at IS NOT NULL", name="ck_backlink_live_needs_verification"),
        Index("ix_backlink_due", "status", "last_checked_at"),
    )


class BacklinkCheck(Base):
    """History: one row per verification run of a backlink."""
    __tablename__ = "backlink_checks"
    id: Mapped[uuid.UUID] = _pk()
    submission_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("backlink_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    checked_at: Mapped[datetime] = _ts()
    outcome: Mapped[str] = mapped_column(String(30), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    target_http_status: Mapped[int | None] = mapped_column(Integer)
    final_url: Mapped[str | None] = mapped_column(String(1000))
    link_found: Mapped[bool | None] = mapped_column(Boolean)
    is_dofollow: Mapped[bool | None] = mapped_column(Boolean)
    anchor_found: Mapped[str | None] = mapped_column(String(300))
    status_before: Mapped[str] = mapped_column(String(20), nullable=False)
    status_after: Mapped[str] = mapped_column(String(20), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSON)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # lost | changed | recovered | live | broken_destination
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    submission_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("backlink_submissions.id", ondelete="SET NULL"))
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (Index("ix_notifications_user_read", "user_id", "is_read"),)


class Task(Base):
    """A unit of work. "Overdue" is DERIVED (open and past its deadline), never stored by new code, so resuming
    work on a late task cannot flap the status; a stored 'overdue' (old demo data) is treated as open and late."""
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = _pk()
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    task_type: Mapped[str] = mapped_column(String(40), nullable=False, default="general")
    priority: Mapped[str] = mapped_column(String(10), nullable=False, default="normal", server_default="normal")
    client_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    deadline: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    overdue_notified_for: Mapped[date | None] = mapped_column(Date)    # the deadline an overdue alert was sent for
    due_soon_notified_for: Mapped[date | None] = mapped_column(Date)   # the deadline a reminder was sent for
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    __table_args__ = (
        CheckConstraint(_in("status", TASK_STATUSES), name="ck_task_status"),
        CheckConstraint(_in("priority", TASK_PRIORITIES), name="ck_task_priority"),
        Index("ix_tasks_assignee_status", "assigned_to", "status"),
        Index("ix_tasks_deadline", "deadline"),
    )


class TaskEvent(Base):
    """Timeline of a task: creation, assignment, status and deadline changes, comments, system alerts."""
    __tablename__ = "task_events"
    id: Mapped[uuid.UUID] = _pk()
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))   # NULL = the system
    event: Mapped[str] = mapped_column(String(20), nullable=False)   # created | assigned | status | deadline | edited | comment | overdue
    detail: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (Index("ix_task_events_task", "task_id", "created_at"),)


class AuditLog(Base):
    """Who did what: logins, overrides, user changes."""
    __tablename__ = "audit_log"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = _ts()


# ------------------------------------------------------------------ Phase 2: audits
AUDIT_STATUSES = ("queued", "running", "completed", "failed")
ISSUE_SEVERITIES = ("error", "warning", "recommendation")
ISSUE_CATEGORIES = ("health", "performance", "onpage")


class Audit(Base):
    """One website audit run. 'completed' means every stage ran to the end (a site
    that is down is a valid completed audit with an error issue); 'failed' means
    the audit itself crashed."""
    __tablename__ = "audits"
    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    website_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("websites.id", ondelete="SET NULL"))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    max_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=25)
    run_pagespeed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict | None] = mapped_column(JSON)  # counts + health snapshot
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint(_in("status", AUDIT_STATUSES), name="ck_audit_status"),
        CheckConstraint("max_pages BETWEEN 1 AND 50", name="ck_audit_max_pages"),
        Index("ix_audits_client_created", "client_id", "created_at"),
    )


class AuditPage(Base):
    __tablename__ = "audit_pages"
    id: Mapped[uuid.UUID] = _pk()
    audit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer)
    response_ms: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(Text)
    meta_description: Mapped[str | None] = mapped_column(Text)
    h1_count: Mapped[int | None] = mapped_column(Integer)
    h2_count: Mapped[int | None] = mapped_column(Integer)
    images_total: Mapped[int | None] = mapped_column(Integer)
    images_missing_alt: Mapped[int | None] = mapped_column(Integer)
    canonical: Mapped[str | None] = mapped_column(String(1000))
    robots_meta: Mapped[str | None] = mapped_column(String(200))
    internal_links: Mapped[int | None] = mapped_column(Integer)
    external_links: Mapped[int | None] = mapped_column(Integer)


class AuditIssue(Base):
    __tablename__ = "audit_issues"
    id: Mapped[uuid.UUID] = _pk()
    audit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    page_url: Mapped[str | None] = mapped_column(String(1000))
    detail: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (
        CheckConstraint(_in("category", ISSUE_CATEGORIES), name="ck_issue_category"),
        CheckConstraint(_in("severity", ISSUE_SEVERITIES), name="ck_issue_severity"),
    )


class PerformanceResult(Base):
    """PageSpeed Insights result for one strategy (mobile/desktop)."""
    __tablename__ = "performance_results"
    id: Mapped[uuid.UUID] = _pk()
    audit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"), nullable=False)
    strategy: Mapped[str] = mapped_column(String(10), nullable=False)
    score: Mapped[int | None] = mapped_column(Integer)
    rating: Mapped[str | None] = mapped_column(String(20))
    metrics: Mapped[dict | None] = mapped_column(JSON)
    recommendations: Mapped[list | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("audit_id", "strategy", name="uq_perf_audit_strategy"),
        CheckConstraint(_in("strategy", ("mobile", "desktop")), name="ck_perf_strategy"),
    )


# ----------------------------------------------------------------------------- Phase 5: keywords
class Keyword(Base):
    """A keyword tracked for one client in one place/language/device. The same keyword may be tracked for
    several clients, but only once per client in a given scope (unique constraint)."""
    __tablename__ = "keywords"
    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    website_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("websites.id", ondelete="SET NULL"))
    keyword: Mapped[str] = mapped_column(String(200), nullable=False)          # lower-case, single spaces
    location_code: Mapped[int] = mapped_column(Integer, nullable=False)        # DataForSEO location code
    location_name: Mapped[str] = mapped_column(String(160), nullable=False)
    language_code: Mapped[str] = mapped_column(String(10), nullable=False, default="en")
    engine: Mapped[str] = mapped_column(String(20), nullable=False, default="google")
    device: Mapped[str] = mapped_column(String(10), nullable=False, default="desktop")
    target_domain: Mapped[str] = mapped_column(String(255), nullable=False)    # whose ranking we look for
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    search_volume: Mapped[int | None] = mapped_column(Integer)                 # only ever filled from the API
    competition_index: Mapped[int | None] = mapped_column(Integer)
    cpc: Mapped[float | None] = mapped_column(Float)
    volume_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        UniqueConstraint("client_id", "keyword", "location_code", "language_code", "engine", "device",
                         name="uq_keyword_scope"),
        CheckConstraint(_in("device", KEYWORD_DEVICES), name="ck_keyword_device"),
        CheckConstraint("engine = 'google'", name="ck_keyword_engine"),
        CheckConstraint("length(trim(keyword)) > 0", name="ck_keyword_not_blank"),
    )


class RankRun(Base):
    """One 'check rankings' job: progress is visible while it runs, and what it cost afterwards."""
    __tablename__ = "rank_runs"
    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    started_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(15), nullable=False, default="queued")
    keyword_ids: Mapped[list | None] = mapped_column(JSON)
    depth: Mapped[int] = mapped_column(Integer, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    __table_args__ = (CheckConstraint(_in("status", RUN_STATUSES), name="ck_rank_run_status"),)


class KeywordRanking(Base):
    """One row per check. History and the previous position both come from this table.
    position NULL means 'not found in the top `depth` organic results' (never a made-up number)."""
    __tablename__ = "keyword_rankings"
    id: Mapped[uuid.UUID] = _pk()
    keyword_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("keywords.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("rank_runs.id", ondelete="SET NULL"))
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    position: Mapped[int | None] = mapped_column(Integer)
    depth: Mapped[int] = mapped_column(Integer, nullable=False)
    ranking_url: Mapped[str | None] = mapped_column(String(1000))
    serp_top: Mapped[list | None] = mapped_column(JSON)     # [{pos, domain, url}] for the first 10 organic results
    cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    __table_args__ = (
        Index("ix_keyword_rankings_kw_time", "keyword_id", "checked_at"),
        CheckConstraint("position IS NULL OR position >= 1", name="ck_ranking_position"),
    )


class Competitor(Base):
    __tablename__ = "competitors"
    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    domain: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str | None] = mapped_column(String(160))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("client_id", "domain", name="uq_competitor_client_domain"),)


class CompetitorRanking(Base):
    """Where a tracked competitor stood in the SERP of one ranking check (same call: no extra cost)."""
    __tablename__ = "competitor_rankings"
    id: Mapped[uuid.UUID] = _pk()
    ranking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("keyword_rankings.id", ondelete="CASCADE"), nullable=False)
    competitor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("competitors.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int | None] = mapped_column(Integer)
    url: Mapped[str | None] = mapped_column(String(1000))
    __table_args__ = (UniqueConstraint("ranking_id", "competitor_id", name="uq_comp_ranking"),)


class ApiUsageLog(Base):
    """Every paid API call, so spend can be capped and audited."""
    __tablename__ = "api_usage_log"
    id: Mapped[uuid.UUID] = _pk()
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(120), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    requests: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status_code: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (Index("ix_api_usage_created", "created_at"),)


# ------------------------------------------------------------------ Phase 6: technical SEO monitoring
TECH_SCAN_STATUSES = ("queued", "running", "completed", "failed")
TECH_CHECKS = ("site", "robots", "sitemap", "redirects", "canonical")


class TechScan(Base):
    """One technical scan of one website. 'completed' means every check ran to the end;
    a site that is down is a valid completed scan with a 'site_unreachable' error finding."""
    __tablename__ = "tech_scans"
    id: Mapped[uuid.UUID] = _pk()
    website_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("websites.id", ondelete="CASCADE"), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    started_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))  # NULL = scheduler
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict | None] = mapped_column(JSON)   # counts by severity, per-check status, facts (sitemap size...)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint(_in("status", TECH_SCAN_STATUSES), name="ck_tech_scan_status"),
        Index("ix_tech_scans_website_created", "website_id", "created_at"),
    )


class TechFinding(Base):
    __tablename__ = "tech_findings"
    id: Mapped[uuid.UUID] = _pk()
    scan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tech_scans.id", ondelete="CASCADE"), nullable=False, index=True)
    area: Mapped[str] = mapped_column(String(20), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(String(1000))
    detail: Mapped[dict | None] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)   # sha256(code|url): same problem across scans
    is_new: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    __table_args__ = (
        CheckConstraint(_in("severity", ISSUE_SEVERITIES), name="ck_tech_finding_severity"),
        CheckConstraint(_in("area", TECH_CHECKS), name="ck_tech_finding_area"),
    )


# ------------------------------------------------------------------ Phase 8: reports and e-mail digests
REPORT_SECTIONS = ("backlinks", "keywords", "technical", "audit", "tasks")


class Report(Base):
    """A saved snapshot. The data is frozen when the report is generated, so PDF/Excel/CSV always agree
    and an old report reproduces exactly, whatever has happened since."""
    __tablename__ = "reports"
    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    sections: Mapped[list] = mapped_column(JSON, nullable=False)
    data: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (Index("ix_reports_client_created", "client_id", "created_at"),)


class UserPref(Base):
    """Per-user settings. E-mail digests are opt-in (a row only exists once the user chose)."""
    __tablename__ = "user_prefs"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email_digest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class NotificationDelivery(Base):
    """A row means 'this notification was e-mailed'. Written only after the mail server accepted the message."""
    __tablename__ = "notification_deliveries"
    notification_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("notifications.id", ondelete="CASCADE"), primary_key=True)
    sent_at: Mapped[datetime] = _ts()
