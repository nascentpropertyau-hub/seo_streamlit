"""Technical SEO monitoring: start scans, read findings and history."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.rate_limit import check_rate_limit
from app.core.security import get_current_user
from app.db.models import User
from app.db.session import get_db
from app.services.technical import scanner

router = APIRouter(tags=["technical seo"])


def _guard(fn, *args):
    try:
        return fn(*args)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.get("/technical/overview")
def overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return scanner.overview(db, user)


@router.get("/websites/{website_id}/technical")
def website_view(website_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _guard(scanner.website_view, db, user, website_id)


@router.post("/websites/{website_id}/technical/scans", status_code=202)
def start_scan(website_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    check_rate_limit(f"tech-scan:{user.id}", limit=10, window_seconds=60)
    scan = _guard(scanner.create_scan, db, user, website_id)
    scanner.launch_scan(scan.id)
    db.refresh(scan)
    return scanner.scan_out(scan)


@router.get("/technical/scans/{scan_id}")
def get_scan(scan_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return scanner.scan_out(_guard(scanner.get_scan, db, user, scan_id))
