"""Celery application. Start a worker with:  celery -A app.workers.celery_app worker --loglevel=info
(needs Redis; set CELERY_EAGER=true to run jobs inside the API process instead)."""
from celery import Celery

from app.core.config import get_settings

s = get_settings()
celery_app = Celery("seo", broker=s.redis_url, include=["app.workers.tasks"])
celery_app.conf.update(
    task_always_eager=s.celery_eager,
    broker_connection_timeout=2,
    broker_connection_retry_on_startup=True,
    task_publish_retry_policy={"max_retries": 1, "interval_start": 0, "interval_step": 0.2, "interval_max": 0.5},
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_time_limit=900,
)

# With a worker running, also start the scheduler:  celery -A app.workers.celery_app beat
celery_app.conf.beat_schedule = {
    "verify-backlinks": {"task": "backlinks.verify_due", "schedule": 3600.0 * max(s.auto_verify_hours, 1)},
    # does nothing unless RANK_CHECK_DAYS > 0 and DataForSEO is connected
    "rank-checks": {"task": "keywords.run_due_checks", "schedule": 6 * 3600.0},
    # does nothing when TECH_SCAN_HOURS=0; otherwise scans websites whose last scan is older than that
    "task-deadlines": {"task": "tasks.check_overdue", "schedule": 3600.0},
    "technical-scans": {"task": "technical.run_due_scans", "schedule": 3600.0},
}
