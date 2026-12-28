"""Phase 2: website audit tables.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

from app.db import models  # noqa: F401
from app.db.session import Base

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES = ["audits", "audit_pages", "audit_issues", "performance_results"]  # creation order (FK dependencies)


def upgrade():
    bind = op.get_bind()
    for name in TABLES:
        Base.metadata.tables[name].create(bind)


def downgrade():
    bind = op.get_bind()
    for name in reversed(TABLES):
        Base.metadata.tables[name].drop(bind)
