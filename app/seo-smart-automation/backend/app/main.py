"""FastAPI entry point.  Run:  uvicorn app.main:app --reload"""
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1 import admin, auth, backlinks, dashboard, discovery, keywords, notifications, reports, tasks, technical, websites
from app.core.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("seo")

def _auto_verify_loop(hours: float) -> None:
    """Built-in scheduler for the single-process (lite) setup: re-verify due backlinks every `hours`."""
    import time
    from app.db.session import SessionLocal
    from app.services.backlinks.verifier import verify_due
    while True:
        time.sleep(hours * 3600)
        try:
            with SessionLocal() as db:
                log.info("scheduled backlink verification: %s", verify_due(db))
                from app.services.keywords.tracker import run_due_checks
                log.info("scheduled rank checks: %s", run_due_checks(db))
                from app.services.technical.scanner import run_due_scans
                log.info("scheduled technical scans: %s", run_due_scans(db))
        except Exception:  # noqa: BLE001  never let the scheduler thread die
            log.exception("scheduled backlink verification failed")


def _task_check_loop(minutes: float) -> None:
    """Overdue / due-soon alerts. Runs shortly after start (a restart must not hide alerts) and then every `minutes`."""
    import time
    from app.db.session import SessionLocal
    from app.services.tasks import run_overdue_check
    time.sleep(30)
    while True:
        try:
            with SessionLocal() as db:
                log.info("task deadline check: %s", run_overdue_check(db))
        except Exception:  # noqa: BLE001  never let the scheduler thread die
            log.exception("task deadline check failed")
        time.sleep(minutes * 60)


def _digest_loop(minutes: float) -> None:
    """E-mail digest for users who opted in. Does nothing until SMTP is configured."""
    import time
    from app.db.session import SessionLocal
    from app.services.digest import run_digest
    time.sleep(60)
    while True:
        try:
            with SessionLocal() as db:
                result = run_digest(db)
                if result.get("sent") or result.get("failed"):
                    log.info("notification digest: %s", result)
        except Exception:  # noqa: BLE001  never let the scheduler thread die
            log.exception("notification digest failed")
        time.sleep(minutes * 60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    hours = get_settings().auto_verify_hours
    if hours > 0 and not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("DISABLE_SCHEDULER"):
        threading.Thread(target=_auto_verify_loop, args=(hours,), daemon=True, name="backlink-scheduler").start()
    minutes = get_settings().task_check_minutes
    if minutes > 0 and not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("DISABLE_SCHEDULER"):
        threading.Thread(target=_task_check_loop, args=(minutes,), daemon=True, name="task-scheduler").start()
    if get_settings().digest_minutes > 0 and get_settings().smtp_host and not os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("DISABLE_SCHEDULER"):
        threading.Thread(target=_digest_loop, args=(get_settings().digest_minutes,), daemon=True, name="digest-scheduler").start()
    yield


app = FastAPI(title="SEO Smart Automation System", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().cors_origins.split(",")],
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)

for r in (auth.router, admin.router, dashboard.router, websites.router, backlinks.router, discovery.router, keywords.router, technical.router, tasks.router, reports.router, notifications.router):
    app.include_router(r, prefix="/api/v1")


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    """Log the real error server side; never leak internals to the browser."""
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"detail": "Internal server error"}, status_code=500)


@app.get("/health")
def health():
    return {"status": "ok"}


def mount_frontend(application: FastAPI, dist: Path) -> None:
    """Serve the built React app (frontend/dist) from the same server, so Node.js is not
    needed to RUN the application (only to change the frontend code)."""
    dist = dist.resolve()
    index = dist / "index.html"
    if not index.is_file():
        return
    if (dist / "assets").is_dir():
        application.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @application.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        target = (dist / full_path).resolve()
        if full_path and target.is_file() and target.is_relative_to(dist):  # no path traversal
            return FileResponse(target)
        return FileResponse(index)  # client-side routes such as /audit


mount_frontend(app, Path(__file__).resolve().parents[2] / "frontend" / "dist")
