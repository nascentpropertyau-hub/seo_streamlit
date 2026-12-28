"""Reports (Phase 8): generate a snapshot, list, view, export, delete."""
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.rate_limit import check_rate_limit
from app.core.security import get_current_user
from app.db.models import REPORT_SECTIONS, User
from app.db.session import get_db
from app.services.reports import builder, export

router = APIRouter(prefix="/reports", tags=["reports"])


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class ReportCreate(BaseModel):
    client_id: uuid.UUID
    period_start: date
    period_end: date
    sections: list[str] | None = None
    title: str | None = Field(default=None, max_length=200)


@router.get("/meta")
def meta(user: User = Depends(get_current_user)):
    return {"sections": [{"key": k, "title": builder.SECTION_TITLES[k]} for k in REPORT_SECTIONS], "max_days": builder.MAX_DAYS}


@router.get("")
def list_reports(client_id: uuid.UUID | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _guard(builder.list_reports, db, user, client_id)


@router.post("", status_code=201)
def create(body: ReportCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    check_rate_limit(f"report:{user.id}", limit=10, window_seconds=60)
    r = _guard(builder.create_report, db, user, body.client_id, body.period_start, body.period_end, body.sections, body.title)
    return builder.report_out(r, full=True)


@router.get("/{report_id}")
def get_one(report_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return builder.report_out(_guard(builder.load_report, db, user, report_id), full=True)


@router.get("/{report_id}/export")
def export_report(report_id: uuid.UUID, format: Literal["pdf", "xlsx", "csv"] = "pdf", section: str | None = Query(default=None, max_length=20),
                  db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """csv: `section` = summary or a section key gives one CSV; omitted gives a ZIP with all of them."""
    check_rate_limit(f"report-export:{user.id}", limit=20, window_seconds=60)
    r = _guard(builder.load_report, db, user, report_id)
    data = r.data
    if format == "pdf":
        body, mime, name = export.pdf_bytes(data, r.title), "application/pdf", export.filename(r, "pdf")
    elif format == "xlsx":
        body, mime, name = export.xlsx_bytes(data, r.title), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", export.filename(r, "xlsx")
    elif section:
        if section != "summary" and section not in REPORT_SECTIONS:
            raise HTTPException(422, "Unknown section")
        body = _guard(export.csv_bytes, data, section)
        mime, name = "text/csv; charset=utf-8", export.filename(r, "csv", section)
    else:
        body, mime, name = export.csv_zip_bytes(data), "application/zip", export.filename(r, "zip", "csv")
    return Response(body, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.delete("/{report_id}", status_code=204)
def delete(report_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _guard(builder.delete_report, db, user, report_id)
    return Response(status_code=204)
