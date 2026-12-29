"""Phase 5: keyword rankings, competitors, spend. Paid calls are capped by a monthly budget."""
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.websites import ensure_client_access
from app.core.rate_limit import check_rate_limit
from app.core.security import get_current_user, require_roles
from app.db.models import ApiUsageLog, Competitor, Keyword, RankRun, User
from app.db.session import get_db
from app.services.keywords import dataforseo as dfs
from app.services.keywords import tracker as kt

router = APIRouter(tags=["keywords"])


def _guard(fn, *args, **kwargs):
    """Run a service call and turn its exceptions into proper HTTP errors."""
    try:
        return fn(*args, **kwargs)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except kt.BudgetExceeded as exc:
        raise HTTPException(402, str(exc))
    except dfs.NotConfigured as exc:
        raise HTTPException(503, str(exc))
    except dfs.DataForSEOError as exc:
        raise HTTPException(502, str(exc))


@router.get("/keywords/status")
def status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return kt.budget_status(db)


_loc_cache: dict = {"at": 0.0, "rows": []}


@router.get("/keywords/locations")
def locations(q: str = Query(min_length=2, max_length=60), user: User = Depends(get_current_user)):
    """Search DataForSEO's list of locations (a free call, cached for a day)."""
    client = dfs.get_client()
    if not client.configured:
        return {"configured": False, "items": []}
    if client.name == "serpapi":
        return {"configured": True, "items": _guard(client.search_locations, q.strip())}
    if time.time() - _loc_cache["at"] > 86400 or not _loc_cache["rows"]:
        _loc_cache["rows"] = _guard(client.locations)
        _loc_cache["at"] = time.time()
    needle = q.strip().lower()
    hits = [r for r in _loc_cache["rows"] if needle in r["name"].lower()]
    hits.sort(key=lambda r: (not r["name"].lower().startswith(needle), len(r["name"])))
    return {"configured": True, "items": hits[:25]}


@router.get("/keywords/usage")
def usage(db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "manager"))):
    rows = db.scalars(select(ApiUsageLog).order_by(ApiUsageLog.created_at.desc()).limit(50))
    return {**kt.budget_status(db), "recent": [
        {"at": r.created_at, "endpoint": r.endpoint, "cost": r.cost, "ok": r.ok, "detail": r.detail} for r in rows]}


class KeywordsAdd(BaseModel):
    keywords: str = Field(min_length=1, max_length=20000)          # one per line (or comma separated)
    location_code: int
    location_name: str = Field(min_length=1, max_length=160)
    language_code: str = Field(default="en", min_length=2, max_length=10)
    device: str = "desktop"
    target_domain: str | None = Field(default=None, max_length=255)
    website_id: uuid.UUID | None = None


def _kw_for_user(db: Session, user: User, keyword_id: uuid.UUID) -> Keyword:
    kw = db.get(Keyword, keyword_id)
    if kw is None:
        raise HTTPException(404, "Keyword not found")
    ensure_client_access(db, user, kw.client_id)
    return kw


@router.get("/clients/{client_id}/keywords")
def list_keywords(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    return kt.keyword_table(db, client_id)


@router.post("/clients/{client_id}/keywords", status_code=201)
def add_keywords(client_id: uuid.UUID, body: KeywordsAdd, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    return _guard(kt.add_keywords, db, user, client_id, kt.split_keywords(body.keywords),
                  location_code=body.location_code, location_name=body.location_name, language_code=body.language_code,
                  device=body.device, target_domain=body.target_domain, website_id=body.website_id)


class KeywordPatch(BaseModel):
    is_active: bool


@router.patch("/keywords/{keyword_id}")
def patch_keyword(keyword_id: uuid.UUID, body: KeywordPatch, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    _kw_for_user(db, user, keyword_id)
    kw = _guard(kt.set_active, db, user, keyword_id, body.is_active)
    return {"id": kw.id, "is_active": kw.is_active}


@router.delete("/keywords/{keyword_id}", status_code=204)
def remove_keyword(keyword_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _kw_for_user(db, user, keyword_id)
    _guard(kt.delete_keyword, db, user, keyword_id)


@router.get("/keywords/{keyword_id}/history")
def history(keyword_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _kw_for_user(db, user, keyword_id)
    return _guard(kt.keyword_history, db, user, keyword_id)


# ------------------------------------------------------------------------- checks
class CheckBody(BaseModel):
    keyword_ids: list[uuid.UUID] | None = None
    depth: int | None = Field(default=None, ge=10, le=100)
    dry_run: bool = False


def _run_out(r: RankRun) -> dict:
    return {"id": r.id, "client_id": r.client_id, "status": r.status, "total": r.total, "done": r.done,
            "failed": r.failed, "cost_usd": round(r.cost, 4), "depth": r.depth, "error": r.error,
            "created_at": r.created_at, "started_at": r.started_at, "finished_at": r.finished_at}


@router.post("/clients/{client_id}/keywords/check", status_code=202)
def check(client_id: uuid.UUID, body: CheckBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """dry_run=true returns the estimated cost only. A real run is refused if it would exceed the monthly budget."""
    ensure_client_access(db, user, client_id)
    check_rate_limit(f"kw-check:{user.id}", limit=10, window_seconds=60)
    result = _guard(kt.create_run, db, user, client_id, body.keyword_ids, body.depth, body.dry_run)
    if body.dry_run:
        return result
    kt.launch_run(result.id)
    return _run_out(result)


@router.get("/rank-runs/{run_id}")
def get_run(run_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    run = db.get(RankRun, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    ensure_client_access(db, user, run.client_id)
    return _run_out(run)


@router.get("/clients/{client_id}/rank-runs/latest")
def latest_run(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    run = db.scalar(select(RankRun).where(RankRun.client_id == client_id).order_by(RankRun.created_at.desc()).limit(1))
    return _run_out(run) if run else None


@router.post("/clients/{client_id}/keywords/volumes")
def refresh_volumes(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    check_rate_limit(f"kw-vol:{user.id}", limit=5, window_seconds=60)
    return _guard(kt.refresh_volumes, db, user, client_id)


# ------------------------------------------------------------------- competitors
class CompetitorAdd(BaseModel):
    domain: str = Field(min_length=3, max_length=255)
    name: str | None = Field(default=None, max_length=160)


@router.get("/clients/{client_id}/competitors")
def competitors(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    return kt.competitor_comparison(db, client_id)


@router.get("/clients/{client_id}/competitors/suggestions")
def competitor_suggestions(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    return kt.suggested_competitors(db, client_id)


@router.post("/clients/{client_id}/competitors", status_code=201)
def add_competitor(client_id: uuid.UUID, body: CompetitorAdd, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    ensure_client_access(db, user, client_id)
    c = _guard(kt.add_competitor, db, user, client_id, body.domain, body.name)
    return {"id": c.id, "domain": c.domain, "name": c.name}


@router.delete("/competitors/{competitor_id}", status_code=204)
def remove_competitor(competitor_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = db.get(Competitor, competitor_id)
    if c is None:
        raise HTTPException(404, "Competitor not found")
    ensure_client_access(db, user, c.client_id)
    _guard(kt.remove_competitor, db, user, competitor_id)
