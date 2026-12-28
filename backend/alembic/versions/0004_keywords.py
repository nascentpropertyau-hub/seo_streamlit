"""Phase 5: keyword tracking, rankings, competitors, API usage log.

Revision ID: 0004
Revises: 0003
"""
from alembic import op

from app.db import models  # noqa: F401
from app.db.session import Base

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TABLES = ["keywords", "rank_runs", "keyword_rankings", "competitors", "competitor_rankings", "api_usage_log"]


def upgrade():
    bind = op.get_bind()
    for name in TABLES:                      # dependency order
        Base.metadata.tables[name].create(bind)


def downgrade():
    bind = op.get_bind()
    for name in reversed(TABLES):
        Base.metadata.tables[name].drop(bind)
