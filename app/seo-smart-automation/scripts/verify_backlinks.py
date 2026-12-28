"""Verify all due backlinks once, from the command line (for cron / Windows Task Scheduler).
Run from the backend folder:   python ../scripts/verify_backlinks.py [--all]
--all re-checks every submitted/live/lost backlink now, not only the ones that are due."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.db.session import SessionLocal  # noqa: E402
from app.services.backlinks.verifier import verify_due  # noqa: E402

with SessionLocal() as db:
    print(json.dumps(verify_due(db, limit=1000, min_age_hours=0 if "--all" in sys.argv else None), indent=2))
