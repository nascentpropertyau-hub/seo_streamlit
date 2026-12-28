"""Section H: two-level duplicate prevention engine.

The DATABASE is the real guard (unique indexes + triggers, see models.py and the
0001 migration). This service is the only code that writes to the discovery tables
and it adds: normalization, per-domain advisory locks, readable duplicate
messages with history, and the admin override flow.

Workflow per candidate website (Steps 1-7 of the specification):
  1. normalize domain and submission URL
  2. lock that domain (pg_advisory_xact_lock) so concurrent employees queue up
  3. check the global submission-URL registry
  4. INSERT ... ON CONFLICT DO NOTHING into backlink_sites (global registry)
  5. duplicates are excluded from results and returned WITH their history
  6. admins may override (override_duplicate) with a reason
  7. new sites + their suggestion history are saved in the same transaction
Each candidate is its own short transaction, so a long import never blocks others.
"""
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    AuditLog, BacklinkSite, BacklinkSubmission, Client, ClientAssignment, ClientSiteUsage,
    DiscoveryRun, DuplicateOverride, SubmissionPage, Suggestion, User,
)
from app.services.url_normalizer import InvalidURL, normalize_domain, normalize_url

# A site in one of these states is not offered for reuse by another client.
NON_REUSABLE_STATUSES = ("rejected", "unavailable", "duplicate")


# ----------------------------------------------------------------- data classes
@dataclass
class Candidate:
    url: str
    name: str | None = None
    category: str | None = None
    submission_url: str | None = None
    notes: str | None = None
    source: str = "csv_seed"
    is_demo: bool = False


@dataclass
class DuplicateInfo:
    reason: str  # global_domain | submission_url | client_usage
    site_id: uuid.UUID
    domain: str
    site_status: str
    used_for_this_client: bool = False
    history: list = field(default_factory=list)


@dataclass
class Outcome:
    input_url: str
    result: str  # new | duplicate | invalid
    normalized_domain: str | None = None
    site_id: uuid.UUID | None = None
    duplicate: DuplicateInfo | None = None
    error: str | None = None


@dataclass
class RunSummary:
    run_id: uuid.UUID
    outcomes: list
    new_count: int
    duplicate_count: int
    invalid_count: int

    @property
    def new_site_ids(self):
        return [o.site_id for o in self.outcomes if o.result == "new"]


# ------------------------------------------------------------------ visibility
def accessible_client_ids(db: Session, user: User) -> set | None:
    """None = every client (admin/manager). Employees: only assigned clients."""
    if user.role in ("admin", "manager"):
        return None
    rows = db.scalars(select(ClientAssignment.client_id).where(ClientAssignment.user_id == user.id))
    return set(rows)


def _client_label(db: Session, client_id, visible: set | None) -> str | None:
    if client_id is None:
        return None
    if visible is not None and client_id not in visible:
        return "another client"  # employees never see names of unassigned clients
    return db.scalar(select(Client.name).where(Client.id == client_id))


def build_history(db: Session, site_id, viewer: User) -> list[dict]:
    """Full previous history of a site: suggestions, client usage, submissions."""
    visible = accessible_client_ids(db, viewer)
    events: list[dict] = []
    for s, uname in db.execute(
        select(Suggestion, User.name).join(User, User.id == Suggestion.suggested_to)
        .where(Suggestion.site_id == site_id)
    ):
        events.append({"event": "suggested", "kind": s.kind, "at": s.created_at, "by": uname,
                       "client": _client_label(db, s.client_id, visible)})
    for u, uname in db.execute(
        select(ClientSiteUsage, User.name).join(User, User.id == ClientSiteUsage.created_by)
        .where(ClientSiteUsage.site_id == site_id)
    ):
        events.append({"event": "used", "status": u.status, "at": u.created_at, "by": uname,
                       "client": _client_label(db, u.client_id, visible),
                       "via_override": u.override_id is not None})
    for sub in db.scalars(select(BacklinkSubmission).where(BacklinkSubmission.site_id == site_id)):
        events.append({"event": "submission", "status": sub.status, "at": sub.created_at,
                       "client": _client_label(db, sub.client_id, visible)})
    return sorted(events, key=lambda e: e["at"])


def _duplicate(db, viewer, reason, site: BacklinkSite, client_id=None) -> DuplicateInfo:
    used = bool(client_id) and db.scalar(
        select(func.count()).select_from(ClientSiteUsage)
        .where(ClientSiteUsage.client_id == client_id, ClientSiteUsage.site_id == site.id)
    ) > 0
    return DuplicateInfo(reason, site.id, site.normalized_domain, site.status, used,
                         build_history(db, site.id, viewer))


def _dialect(db: Session) -> str:
    return db.get_bind().dialect.name


def _lock_domain(db: Session, domain: str) -> None:
    """PostgreSQL: transaction-scoped advisory lock so concurrent work on one domain queues up.
    SQLite: only one writer exists at a time, and the unique indexes remain the final guard."""
    if _dialect(db) == "postgresql":
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(domain, 0))))


# -------------------------------------------------------------------- discovery
def register_discovery(db: Session, user: User, candidates: list[Candidate],
                       client_id=None, source: str = "csv_seed") -> RunSummary:
    """Run candidates through the duplicate workflow. Returns every outcome;
    callers show only outcomes with result == 'new' as fresh opportunities."""
    run = DiscoveryRun(user_id=user.id, client_id=client_id, source=source, found_count=len(candidates))
    db.add(run)
    db.commit()

    outcomes: list[Outcome] = []
    prepared = []
    for c in candidates:  # Step 1: normalize
        try:
            domain = normalize_domain(c.url)
            sub_url = normalize_url(c.submission_url) if c.submission_url else None
            if sub_url and normalize_domain(sub_url) != domain:
                raise InvalidURL("submission URL must be on the same domain as the website")
            prepared.append((c, domain, sub_url))
        except InvalidURL as exc:
            outcomes.append(Outcome(c.url, "invalid", error=str(exc)))

    for c, domain, sub_url in sorted(prepared, key=lambda p: p[1]):
        outcomes.append(_register_one(db, user, run.id, client_id, c, domain, sub_url))

    summary = RunSummary(
        run.id, outcomes,
        new_count=sum(o.result == "new" for o in outcomes),
        duplicate_count=sum(o.result == "duplicate" for o in outcomes),
        invalid_count=sum(o.result == "invalid" for o in outcomes),
    )
    run.new_count, run.duplicate_count = summary.new_count, summary.duplicate_count
    db.commit()
    return summary


def _register_one(db, user, run_id, client_id, c: Candidate, domain, sub_url) -> Outcome:
    try:
        _lock_domain(db, domain)  # Step 2

        if sub_url:  # Step 3: submission URL already known company-wide?
            page = db.scalar(select(SubmissionPage).where(SubmissionPage.normalized_url == sub_url))
            if page:
                site = db.get(BacklinkSite, page.site_id)
                info = _duplicate(db, user, "submission_url", site, client_id)
                db.rollback()
                return Outcome(c.url, "duplicate", domain, site.id, info)

        # Step 4: the unique index on normalized_domain decides, atomically.
        insert = pg_insert if _dialect(db) == "postgresql" else sqlite_insert
        site_id = db.scalar(
            insert(BacklinkSite)
            .values(normalized_domain=domain, display_name=c.name, category=c.category,
                    source=c.source, notes=c.notes, is_demo=c.is_demo, first_suggested_to=user.id)
            .on_conflict_do_nothing(index_elements=["normalized_domain"])
            .returning(BacklinkSite.id)
        )
        if site_id is None:  # Step 5: duplicate -> excluded, returned with history
            site = db.scalar(select(BacklinkSite).where(BacklinkSite.normalized_domain == domain))
            info = _duplicate(db, user, "global_domain", site, client_id)
            db.rollback()
            return Outcome(c.url, "duplicate", domain, site.id, info)

        # Step 7: save the new discovery and its history together.
        if sub_url:
            db.add(SubmissionPage(site_id=site_id, normalized_url=sub_url))
        db.add(Suggestion(site_id=site_id, suggested_to=user.id, client_id=client_id,
                          kind="discovery", discovery_run_id=run_id))
        db.commit()
        return Outcome(c.url, "new", domain, site_id)
    except IntegrityError:
        # Safety net: a constraint refused the write, so it is a duplicate.
        db.rollback()
        site = db.scalar(select(BacklinkSite).where(BacklinkSite.normalized_domain == domain))
        if site is None:
            raise
        return Outcome(c.url, "duplicate", domain, site.id, _duplicate(db, user, "global_domain", site, client_id))


# ------------------------------------------------- Known Sites Library (reuse)
def reuse_for_client(db: Session, user: User, site_id, client_id) -> Outcome:
    """Client-level check only: use an already-known site for a DIFFERENT client.
    Refused if this client already used the site (admin override required)."""
    visible = accessible_client_ids(db, user)
    if visible is not None and client_id not in visible:
        raise PermissionError("You are not assigned to this client")
    site = db.get(BacklinkSite, site_id)
    if site is None:
        raise LookupError("Unknown site")
    if site.status in NON_REUSABLE_STATUSES:
        return Outcome(site.normalized_domain, "invalid", site.normalized_domain, site.id,
                       error=f"Site is marked '{site.status}' and cannot be reused")
    try:
        _lock_domain(db, site.normalized_domain)
        db.add(ClientSiteUsage(client_id=client_id, site_id=site.id, created_by=user.id))
        db.add(Suggestion(site_id=site.id, suggested_to=user.id, client_id=client_id, kind="client_reuse"))
        db.commit()
        return Outcome(site.normalized_domain, "new", site.normalized_domain, site.id)
    except IntegrityError:
        db.rollback()
        return Outcome(site.normalized_domain, "duplicate", site.normalized_domain, site.id,
                       _duplicate(db, user, "client_usage", site, client_id))


# ----------------------------------------------------------- administrator override
def override_duplicate(db: Session, admin: User, site_id, scope: str, reason: str,
                       client_id=None, suggested_to=None, commit: bool = True) -> DuplicateOverride:
    """OVERRIDE DUPLICATE RESTRICTION. Administrators only (re-checked by a DB trigger).
    Records admin, date and reason, then applies exactly one extra use:
      scope 'global' -> one more suggestion of the site (to `suggested_to` or the admin)
      scope 'client' -> one more usage of the site for `client_id`
      scope 'both'   -> both of the above
    Original history is never edited; the override only ADDS rows."""
    if admin.role != "admin":
        raise PermissionError("Only administrators can override duplicate restrictions")
    if len((reason or "").strip()) < 15:
        raise ValueError("A reason of at least 15 characters is required")
    if scope not in ("global", "client", "both"):
        raise ValueError("scope must be global, client or both")
    site = db.get(BacklinkSite, site_id)
    if site is None:
        raise LookupError("Unknown site")
    try:
        _lock_domain(db, site.normalized_domain)
        ov = DuplicateOverride(scope=scope, site_id=site.id, client_id=client_id,
                               reason=reason.strip(), admin_id=admin.id, admin_name=admin.name)
        db.add(ov)
        db.flush()
        if scope in ("global", "both"):
            db.add(Suggestion(site_id=site.id, suggested_to=suggested_to or admin.id,
                              client_id=client_id, kind="override", override_id=ov.id))
        if scope in ("client", "both"):
            db.add(ClientSiteUsage(client_id=client_id, site_id=site.id, override_id=ov.id,
                                   created_by=suggested_to or admin.id))
        db.add(AuditLog(user_id=admin.id, action="duplicate_override",
                        detail={"site": site.normalized_domain, "scope": scope,
                                "client_id": str(client_id) if client_id else None, "reason": ov.reason}))
        if commit:
            db.commit()
        else:
            db.flush()  # caller owns the transaction (used when an override and a submission must be atomic)
        return ov
    except Exception:
        db.rollback()
        raise


def list_overrides(db: Session, limit: int = 200) -> list[DuplicateOverride]:
    return list(db.scalars(select(DuplicateOverride).order_by(DuplicateOverride.created_at.desc()).limit(limit)))
