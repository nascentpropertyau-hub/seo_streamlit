"""Background tasks."""
import uuid

from app.db.session import SessionLocal
from app.services.audit.runner import run_audit
from app.workers.celery_app import celery_app


@celery_app.task(name="audit.run")
def run_audit_task(audit_id: str) -> str:
    with SessionLocal() as db:
        audit = run_audit(db, uuid.UUID(audit_id))
        return audit.status if audit else "skipped"


@celery_app.task(name="backlinks.verify_due")
def verify_due_task() -> dict:
    from app.services.backlinks.verifier import verify_due
    with SessionLocal() as db:
        return verify_due(db)


@celery_app.task(name="keywords.run_due_checks")
def run_due_checks_task() -> dict:
    from app.services.keywords.tracker import run_due_checks
    with SessionLocal() as db:
        return run_due_checks(db)


@celery_app.task(name="technical.run_due_scans")
def run_due_scans_task() -> dict:
    from app.services.technical.scanner import run_due_scans
    with SessionLocal() as db:
        return run_due_scans(db)


@celery_app.task(name="tasks.check_overdue")
def check_overdue_task() -> dict:
    from app.services.tasks import run_overdue_check
    with SessionLocal() as db:
        return run_overdue_check(db)
