"""Phase 6: technical SEO scans and findings.

Revision ID: 0005
Revises: 0004
"""
from alembic import op

from app.db import models  # noqa: F401
from app.db.session import Base

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TABLES = ["tech_scans", "tech_findings"]


def upgrade():
    bind = op.get_bind()
    for name in TABLES:
        Base.metadata.tables[name].create(bind)


def downgrade():
    bind = op.get_bind()
    for name in reversed(TABLES):
        Base.metadata.tables[name].drop(bind)
