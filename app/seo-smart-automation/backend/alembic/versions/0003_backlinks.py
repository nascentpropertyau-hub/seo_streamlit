"""Phase 3: backlink verification columns, check history, notifications.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

from app.db import models  # noqa: F401
from app.db.session import Base

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

NEW_COLUMNS = [
    sa.Column("referring_url", sa.String(1000)),
    sa.Column("created_by", sa.Uuid()),
    sa.Column("notes", sa.Text()),
    sa.Column("is_dofollow", sa.Boolean()),
    sa.Column("found_anchor", sa.String(300)),
    sa.Column("last_http_status", sa.Integer()),
    sa.Column("target_http_status", sa.Integer()),
    sa.Column("last_final_url", sa.String(1000)),
    sa.Column("last_checked_at", sa.DateTime(timezone=True)),
    sa.Column("last_outcome", sa.String(30)),
    sa.Column("failed_checks", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("usage_id", sa.Uuid()),
]


def upgrade():
    # Honesty first: nothing may be 'live' without a verification date. Rows without one are reset to
    # 'submitted' (only demo data can be affected: real rows could not be created before Phase 3).
    op.execute("UPDATE backlink_submissions SET status = 'submitted' WHERE status = 'live' AND verified_at IS NULL")
    with op.batch_alter_table("backlink_submissions") as batch:   # batch = table rebuild on SQLite, plain ALTER on PostgreSQL
        for col in NEW_COLUMNS:
            batch.add_column(sa.Column(col.name, col.type, nullable=col.nullable, server_default=col.server_default))
        batch.create_foreign_key("fk_backlink_created_by", "users", ["created_by"], ["id"])
        batch.create_foreign_key("fk_backlink_usage", "client_site_usage", ["usage_id"], ["id"])
        batch.create_check_constraint("ck_backlink_live_needs_verification", "status <> 'live' OR verified_at IS NOT NULL")
    op.create_index("ix_backlink_due", "backlink_submissions", ["status", "last_checked_at"])
    live = "usage_id IS NOT NULL AND status NOT IN ('failed', 'rejected')"
    op.create_index("uq_backlink_active_usage", "backlink_submissions", ["usage_id"], unique=True,
                    postgresql_where=sa.text(live), sqlite_where=sa.text(live))
    bind = op.get_bind()
    for name in ("backlink_checks", "notifications"):
        Base.metadata.tables[name].create(bind)


def downgrade():
    bind = op.get_bind()
    for name in ("notifications", "backlink_checks"):
        Base.metadata.tables[name].drop(bind)
    op.drop_index("uq_backlink_active_usage", table_name="backlink_submissions")
    op.drop_index("ix_backlink_due", table_name="backlink_submissions")
    with op.batch_alter_table("backlink_submissions") as batch:
        batch.drop_constraint("ck_backlink_live_needs_verification", type_="check")
        batch.drop_constraint("fk_backlink_usage", type_="foreignkey")
        batch.drop_constraint("fk_backlink_created_by", type_="foreignkey")
        for col in reversed(NEW_COLUMNS):
            batch.drop_column(col.name)
