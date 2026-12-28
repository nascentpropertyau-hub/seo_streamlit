"""Task management API. Static routes come first so 'meta', 'team' and 'dashboard' are never read as a task id."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.rate_limit import check_rate_limit
from app.core.security import get_current_user, require_roles
from app.db.models import User
from app.db.session import get_db
from app.services import tasks as svc

router = APIRouter(prefix="/tasks", tags=["tasks"])


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class TaskCreate(BaseModel):
    title: str = Field(max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    task_type: str = "general"
    priority: str = "normal"
    client_id: uuid.UUID | None = None
    assigned_to: uuid.UUID | None = None      # omitted = yourself; null (managers/admins) = unassigned
    deadline: date | None = None


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    task_type: str | None = None
    priority: str | None = None
    client_id: uuid.UUID | None = None
    assigned_to: uuid.UUID | None = None
    deadline: date | None = None


class StatusBody(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=1000)


class CommentBody(BaseModel):
    text: str = Field(max_length=2000)


@router.get("/meta")
def meta(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return svc.meta(db, user)


@router.get("/team")
def team(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "manager"))):
    return _guard(svc.team_overview, db, user, days)


@router.get("/dashboard")
def dashboard(employee_id: uuid.UUID | None = None, days: int = Query(30, ge=1, le=365),
              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _guard(svc.employee_dashboard, db, user, employee_id, days)


@router.post("/check-overdue")
def check_overdue(db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """Run the overdue / due-soon check now (it also runs on a schedule)."""
    return svc.run_overdue_check(db)


@router.get("")
def list_tasks(status: str | None = None, assignee: uuid.UUID | None = None, client_id: uuid.UUID | None = None,
               task_type: str | None = None, q: str | None = Query(None, max_length=80), overdue: bool | None = None,
               due: str | None = Query(None, pattern="^(today|week)$"), include_demo: bool = False,
               limit: int = Query(200, ge=1, le=500), offset: int = Query(0, ge=0),
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role == "employee":
        assignee = None if assignee in (None, user.id) else assignee      # employees only ever see their own scope anyway
    return svc.list_tasks(db, user, status=status, assignee=assignee, client_id=client_id, task_type=task_type, q=q,
                          overdue=overdue, due=due, include_demo=include_demo, limit=limit, offset=offset)


@router.post("", status_code=201)
def create(body: TaskCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    check_rate_limit(f"task-create:{user.id}", limit=30, window_seconds=60)
    t = _guard(svc.create_task, db, user, body.model_dump(exclude_unset=True))
    return svc.get_task(db, user, t.id)


@router.get("/{task_id}")
def get(task_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _guard(svc.get_task, db, user, task_id)


@router.patch("/{task_id}")
def update(task_id: uuid.UUID, body: TaskUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    changes = body.model_dump(exclude_unset=True)
    for required in ("title", "task_type", "priority"):
        if required in changes and changes[required] is None:
            raise HTTPException(422, f"{required} cannot be empty")
    _guard(svc.update_task, db, user, task_id, changes)
    return svc.get_task(db, user, task_id)


@router.post("/{task_id}/status")
def status(task_id: uuid.UUID, body: StatusBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _guard(svc.set_status, db, user, task_id, body.status, body.note)
    return svc.get_task(db, user, task_id)


@router.post("/{task_id}/comments", status_code=201)
def comment(task_id: uuid.UUID, body: CommentBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    check_rate_limit(f"task-comment:{user.id}", limit=30, window_seconds=60)
    _guard(svc.add_comment, db, user, task_id, body.text)
    return svc.get_task(db, user, task_id)


@router.delete("/{task_id}", status_code=204)
def delete(task_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _guard(svc.delete_task, db, user, task_id)
