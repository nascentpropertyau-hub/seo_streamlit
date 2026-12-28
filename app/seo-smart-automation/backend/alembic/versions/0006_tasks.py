"""Phase 7: task details (description, priority, creator, alert markers) and the task timeline.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

from app.db import models  # noqa: F401
from app.db.session import Base

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("tasks") as batch:          # table rebuild on SQLite, plain ALTER on PostgreSQL
        batch.add_column(sa.Column("description", sa.Text()))
        batch.add_column(sa.Column("priority", sa.String(10), nullable=False, server_default="normal"))
        batch.add_column(sa.Column("created_by", sa.Uuid()))
        batch.add_column(sa.Column("overdue_notified_for", sa.Date()))
        batch.add_column(sa.Column("due_soon_notified_for", sa.Date()))
        batch.add_column(sa.Column("updated_at", sa.DateTime(timezone=True)))
        batch.create_foreign_key("fk_tasks_created_by", "users", ["created_by"], ["id"])
        batch.create_check_constraint("ck_task_priority", "priority IN ('low', 'normal', 'high', 'urgent')")
    op.create_index("ix_tasks_assignee_status", "tasks", ["assigned_to", "status"])
    op.create_index("ix_tasks_deadline", "tasks", ["deadline"])
    Base.metadata.tables["task_events"].create(op.get_bind())


def downgrade():
    Base.metadata.tables["task_events"].drop(op.get_bind())
    op.drop_index("ix_tasks_deadline", table_name="tasks")
    op.drop_index("ix_tasks_assignee_status", table_name="tasks")
    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint("ck_task_priority", type_="check")
        batch.drop_constraint("fk_tasks_created_by", type_="foreignkey")
        for col in ("updated_at", "due_soon_notified_for", "overdue_notified_for", "created_by", "priority", "description"):
            batch.drop_column(col)
