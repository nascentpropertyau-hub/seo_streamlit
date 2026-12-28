"""Phase 4: discovery (CSV seed import), Known Sites Library, suggestions, diversity, admin overrides."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.websites import ensure_client_access
from app.core.rate_limit import check_rate_limit
from app.core.security import get_current_user, require_roles
from app.db.models import SITE_STATUSES, AuditLog, BacklinkSite, Client, DiscoveryRun, DuplicateOverride, User
from app.db.session import get_db
from app.services import dedup_service as dedup
from app.services import discovery as disc

router = APIRouter(tags=["discovery"])


class ImportBody(BaseModel):
    csv_text: str = Field(min_length=1, max_length=3_000_000)
    client_id: uuid.UUID | None = None


@router.post("/discovery/import")
def import_csv(body: ImportBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Run a CSV seed list through the Section H workflow. Duplicates are excluded and returned with history."""
    check_rate_limit(f"disc-import:{user.id}", limit=10, window_seconds=60)
    if body.client_id:
        ensure_client_access(db, user, body.client_id)
    try:
        parsed = disc.parse_seed_csv(body.csv_text)
    except disc.CsvError as exc:
        raise HTTPException(422, str(exc))
    summary = dedup.register_discovery(db, user, parsed.candidates, client_id=body.client_id, source="csv_seed")
    rows = []
    for o in summary.outcomes[:1000]:
        rows.append({"input": o.input_url, "result": o.result, "domain": o.normalized_domain, "site_id": o.site_id,
                     "error": o.error,
                     "duplicate": None if not o.duplicate else {
                         "reason": o.duplicate.reason, "site_status": o.duplicate.site_status,
                         "used_for_this_client": o.duplicate.used_for_this_client,
                         "history": o.duplicate.history[-6:]}})
    return jsonable_encoder({
        "run_id": summary.run_id, "total": len(parsed.candidates), "new": summary.new_count,
        "duplicate": summary.duplicate_count, "invalid": summary.invalid_count,
        "skipped_rows": parsed.row_errors, "unknown_categories": parsed.unknown_categories, "rows": rows})


@router.get("/discovery/runs")
def runs(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(DiscoveryRun, User.name).join(User, User.id == DiscoveryRun.user_id).order_by(DiscoveryRun.created_at.desc()).limit(50)
    if user.role == "employee":
        q = q.where(DiscoveryRun.user_id == user.id)
    return [{"id": r.id, "by": name, "source": r.source, "found": r.found_count, "new": r.new_count,
             "duplicates": r.duplicate_count, "at": r.created_at} for r, name in db.execute(q)]


# ----------------------------------------------------------------------- library
def _site_out(s: BacklinkSite, clients: int = 0, live: int = 0, mine: bool = False) -> dict:
    return {"id": s.id, "domain": s.normalized_domain, "name": s.display_name, "category": s.category,
            "status": s.status, "source": s.source, "notes": s.notes, "created_at": s.created_at,
            "clients_using": clients, "live_backlinks": live, "used_by_this_client": mine, "is_demo": s.is_demo}


@router.get("/sites")
def library(q: str | None = Query(default=None, max_length=100), category: str | None = None,
            status: str | None = None, client_id: uuid.UUID | None = None, unused_by_client: bool = False,
            limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if status and status not in SITE_STATUSES:
        raise HTTPException(422, "Unknown status")
    if client_id:
        ensure_client_access(db, user, client_id)
    if unused_by_client and not client_id:
        raise HTTPException(422, "unused_by_client needs client_id")
    total, rows = disc.library_query(db, q=q, category=category, status=status, client_id=client_id,
                                     unused_by_client=client_id if unused_by_client else None, limit=limit, offset=offset)
    return {"total": total, "items": [_site_out(s, c, n, m) for s, c, n, m in rows]}


@router.get("/sites/{site_id}")
def site_detail(site_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = db.get(BacklinkSite, site_id)
    if s is None:
        raise HTTPException(404, "Site not found")
    return jsonable_encoder({**_site_out(s), "history": dedup.build_history(db, s.id, user)})


class SiteUpdate(BaseModel):
    status: str | None = None
    category: str | None = Field(default=None, max_length=60)
    name: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)


@router.patch("/sites/{site_id}")
def update_site(site_id: uuid.UUID, body: SiteUpdate, db: Session = Depends(get_db),
                user: User = Depends(require_roles("admin", "manager"))):
    s = db.get(BacklinkSite, site_id)
    if s is None:
        raise HTTPException(404, "Site not found")
    data = body.model_dump(exclude_unset=True)
    if "status" in data:
        if data["status"] not in SITE_STATUSES:
            raise HTTPException(422, "Unknown status")
        s.status = data["status"]
    if "category" in data:
        s.category = disc.normalize_category(data["category"])
    if "name" in data:
        s.display_name = (data["name"] or "").strip() or None
    if "notes" in data:
        s.notes = (data["notes"] or "").strip() or None
    db.add(AuditLog(user_id=user.id, action="site_update", detail={"site": s.normalized_domain, **data}))
    db.commit()
    return _site_out(s)


class ReuseBody(BaseModel):
    client_id: uuid.UUID


@router.post("/sites/{site_id}/reuse")
def reuse(site_id: uuid.UUID, body: ReuseBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Known Sites Library: use an existing site for another client (client-level duplicate check only)."""
    ensure_client_access(db, user, body.client_id)
    try:
        o = dedup.reuse_for_client(db, user, site_id, body.client_id)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    if o.result == "invalid":
        raise HTTPException(422, o.error)
    if o.result == "duplicate":
        raise HTTPException(409, jsonable_encoder({
            "code": "duplicate", "kind": "client_usage", "can_override": user.role == "admin",
            "message": "This client already used this site. An administrator can override this restriction.",
            "domain": o.duplicate.domain, "site_status": o.duplicate.site_status, "history": o.duplicate.history}))
    return {"site_id": o.site_id, "domain": o.normalized_domain, "result": "assigned"}


# -------------------------------------------------------- suggestions + diversity
@router.get("/clients/{client_id}/suggestions")
def suggestions(client_id: uuid.UUID, limit: int = Query(default=20, ge=1, le=100),
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    return jsonable_encoder(disc.suggestions_for_client(db, client_id, limit))


@router.get("/clients/{client_id}/diversity")
def diversity(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    return disc.client_distribution(db, client_id)


# ---------------------------------------------------------------------- overrides
class OverrideBody(BaseModel):
    site_id: uuid.UUID
    scope: str
    client_id: uuid.UUID | None = None
    reason: str = Field(min_length=1, max_length=2000)
    suggested_to: uuid.UUID | None = None


def _override_out(db: Session, o: DuplicateOverride) -> dict:
    site = db.get(BacklinkSite, o.site_id)
    client = db.get(Client, o.client_id) if o.client_id else None
    return {"id": o.id, "scope": o.scope, "site_id": o.site_id, "domain": site.normalized_domain if site else None,
            "client_id": o.client_id, "client_name": client.name if client else None, "reason": o.reason,
            "admin_name": o.admin_name, "created_at": o.created_at}


@router.post("/overrides", status_code=201)
def create_override(body: OverrideBody, db: Session = Depends(get_db), admin: User = Depends(require_roles("admin"))):
    """OVERRIDE DUPLICATE RESTRICTION. Administrators only; single-use; recorded with name, date and reason."""
    check_rate_limit(f"override:{admin.id}", limit=30, window_seconds=60)
    try:
        ov = dedup.override_duplicate(db, admin, body.site_id, body.scope, body.reason,
                                      client_id=body.client_id, suggested_to=body.suggested_to)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return _override_out(db, ov)


@router.get("/overrides")
def list_overrides(db: Session = Depends(get_db), admin: User = Depends(require_roles("admin"))):
    return [_override_out(db, o) for o in dedup.list_overrides(db)]
