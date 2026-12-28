"""Phase 8: saved reports, per-user e-mail digest preference, e-mail delivery log.

Revision ID: 0007
Revises: 0006
"""
from alembic import op

from app.db import models  # noqa: F401
from app.db.session import Base

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TABLES = ("reports", "user_prefs", "notification_deliveries")


def upgrade():
    for name in TABLES:
        Base.metadata.tables[name].create(op.get_bind())


def downgrade():
    for name in reversed(TABLES):
        Base.metadata.tables[name].drop(op.get_bind())
