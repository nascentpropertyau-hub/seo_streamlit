"""Phase 1 initial schema + Section H database-level protections.

Revision ID: 0001
Revises:
NOTE: this first migration builds the Phase 1 tables from the models. Every later
migration lists the tables it adds explicitly (see 0002).
"""
import sqlalchemy as sa
from alembic import op

from app.db import models  # noqa: F401
from app.db.session import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TRIGGERS_SQL = """
-- [SECTION H] 1. Only an active administrator may create an override; the
-- admin's name is copied (snapshot) by the database, not trusted from the app.
CREATE FUNCTION trg_override_admin_only() RETURNS trigger AS $$
DECLARE u users%ROWTYPE;
BEGIN
  SELECT * INTO u FROM users WHERE id = NEW.admin_id;
  IF NOT FOUND OR u.role <> 'admin' OR NOT u.is_active THEN
    RAISE EXCEPTION 'Only an active administrator can create a duplicate override'
      USING ERRCODE = '42501';
  END IF;
  NEW.admin_name := u.name;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER duplicate_overrides_admin_only BEFORE INSERT ON duplicate_overrides
  FOR EACH ROW EXECUTE FUNCTION trg_override_admin_only();

-- [SECTION H] 2. Override history and suggestion history are append-only.
CREATE FUNCTION trg_block_modify() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '% is append-only history and cannot be changed or deleted', TG_TABLE_NAME
    USING ERRCODE = '42501';
END $$ LANGUAGE plpgsql;
CREATE TRIGGER duplicate_overrides_append_only BEFORE UPDATE OR DELETE ON duplicate_overrides
  FOR EACH ROW EXECUTE FUNCTION trg_block_modify();
CREATE TRIGGER suggestions_append_only BEFORE UPDATE OR DELETE ON suggestions
  FOR EACH ROW EXECUTE FUNCTION trg_block_modify();

-- [SECTION H] 3. A suggestion of kind 'override' must point to a matching
-- GLOBAL-scope override for the same site (and the same client if one is set).
CREATE FUNCTION trg_suggestion_override_check() RETURNS trigger AS $$
DECLARE o duplicate_overrides%ROWTYPE;
BEGIN
  IF NEW.kind = 'override' THEN
    SELECT * INTO o FROM duplicate_overrides WHERE id = NEW.override_id;
    IF NOT FOUND OR o.site_id <> NEW.site_id OR o.scope NOT IN ('global', 'both')
       OR (o.client_id IS NOT NULL AND o.client_id IS DISTINCT FROM NEW.client_id) THEN
      RAISE EXCEPTION 'No valid global override exists for this suggestion' USING ERRCODE = '42501';
    END IF;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER suggestions_override_check BEFORE INSERT ON suggestions
  FOR EACH ROW EXECUTE FUNCTION trg_suggestion_override_check();

-- [SECTION H] 4. An extra client_site_usage row needs a matching CLIENT-scope override.
CREATE FUNCTION trg_usage_override_check() RETURNS trigger AS $$
DECLARE o duplicate_overrides%ROWTYPE;
BEGIN
  IF NEW.override_id IS NOT NULL THEN
    SELECT * INTO o FROM duplicate_overrides WHERE id = NEW.override_id;
    IF NOT FOUND OR o.site_id <> NEW.site_id OR o.client_id IS DISTINCT FROM NEW.client_id
       OR o.scope NOT IN ('client', 'both') THEN
      RAISE EXCEPTION 'No valid client-level override exists for this usage' USING ERRCODE = '42501';
    END IF;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER client_site_usage_override_check BEFORE INSERT ON client_site_usage
  FOR EACH ROW EXECUTE FUNCTION trg_usage_override_check();
"""

# SQLite version of the same four protections (SQLite triggers cannot edit NEW, so a spoofed
# admin_name is REJECTED instead of being overwritten, which is equally safe).
SQLITE_TRIGGERS = [
    """CREATE TRIGGER duplicate_overrides_admin_only BEFORE INSERT ON duplicate_overrides
    WHEN NOT EXISTS (SELECT 1 FROM users u WHERE u.id = NEW.admin_id AND u.role = 'admin'
                     AND u.is_active = 1 AND u.name = NEW.admin_name)
    BEGIN SELECT RAISE(ABORT, 'Only an active administrator can create a duplicate override'); END""",
    """CREATE TRIGGER duplicate_overrides_no_update BEFORE UPDATE ON duplicate_overrides
    BEGIN SELECT RAISE(ABORT, 'duplicate_overrides is append-only history and cannot be changed or deleted'); END""",
    """CREATE TRIGGER duplicate_overrides_no_delete BEFORE DELETE ON duplicate_overrides
    BEGIN SELECT RAISE(ABORT, 'duplicate_overrides is append-only history and cannot be changed or deleted'); END""",
    """CREATE TRIGGER suggestions_no_update BEFORE UPDATE ON suggestions
    BEGIN SELECT RAISE(ABORT, 'suggestions is append-only history and cannot be changed or deleted'); END""",
    """CREATE TRIGGER suggestions_no_delete BEFORE DELETE ON suggestions
    BEGIN SELECT RAISE(ABORT, 'suggestions is append-only history and cannot be changed or deleted'); END""",
    """CREATE TRIGGER suggestions_override_check BEFORE INSERT ON suggestions
    WHEN NEW.kind = 'override' AND NOT EXISTS (
        SELECT 1 FROM duplicate_overrides o WHERE o.id = NEW.override_id AND o.site_id = NEW.site_id
        AND o.scope IN ('global', 'both') AND (o.client_id IS NULL OR o.client_id = NEW.client_id))
    BEGIN SELECT RAISE(ABORT, 'No valid global override exists for this suggestion'); END""",
    """CREATE TRIGGER client_site_usage_override_check BEFORE INSERT ON client_site_usage
    WHEN NEW.override_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM duplicate_overrides o WHERE o.id = NEW.override_id AND o.site_id = NEW.site_id
        AND o.client_id = NEW.client_id AND o.scope IN ('client', 'both'))
    BEGIN SELECT RAISE(ABORT, 'No valid client-level override exists for this usage'); END""",
]

DROP_SQL = """
DROP TRIGGER IF EXISTS client_site_usage_override_check ON client_site_usage;
DROP TRIGGER IF EXISTS suggestions_override_check ON suggestions;
DROP TRIGGER IF EXISTS suggestions_append_only ON suggestions;
DROP TRIGGER IF EXISTS duplicate_overrides_append_only ON duplicate_overrides;
DROP TRIGGER IF EXISTS duplicate_overrides_admin_only ON duplicate_overrides;
DROP FUNCTION IF EXISTS trg_usage_override_check();
DROP FUNCTION IF EXISTS trg_suggestion_override_check();
DROP FUNCTION IF EXISTS trg_block_modify();
DROP FUNCTION IF EXISTS trg_override_admin_only();
"""


# Tables added by later migrations: 0001 must create only the Phase 1 tables.
LATER_TABLES = {"audits", "audit_pages", "audit_issues", "performance_results", "backlink_checks", "notifications",
                "keywords", "rank_runs", "keyword_rankings", "competitors", "competitor_rankings", "api_usage_log",
                "tech_scans", "tech_findings", "tasks", "task_events", "reports", "user_prefs", "notification_deliveries",
                "backlink_submissions"}  # backlink_submissions is created below in its original Phase 1 shape


def _phase1_tables():
    return [t for t in Base.metadata.sorted_tables if t.name not in LATER_TABLES]


def upgrade():
    bind = op.get_bind()
    Base.metadata.create_all(bind, tables=_phase1_tables())
    # Frozen Phase 1 shape (0003 adds the Phase 3 columns), so old and new databases end up identical.
    op.create_table(
        "backlink_submissions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("website_id", sa.Uuid(), sa.ForeignKey("websites.id")),
        sa.Column("site_id", sa.Uuid(), sa.ForeignKey("backlink_sites.id")),
        sa.Column("submission_page_id", sa.Uuid(), sa.ForeignKey("submission_pages.id")),
        sa.Column("target_url", sa.String(1000)),
        sa.Column("anchor_text", sa.String(300)),
        sa.Column("backlink_type", sa.String(60)),
        sa.Column("assigned_to", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'in_progress', 'submitted', 'live', 'failed', 'rejected', 'lost')",
                           name="ck_backlink_status"),
    )
    op.create_table(      # frozen Phase 1 shape (0006 adds the Phase 7 columns)
        "tasks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("task_type", sa.String(40), nullable=False),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("clients.id", ondelete="CASCADE")),
        sa.Column("assigned_to", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("deadline", sa.Date()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'in_progress', 'completed', 'failed', 'overdue')", name="ck_task_status"),
    )
    if bind.dialect.name == "sqlite":
        for statement in SQLITE_TRIGGERS:
            op.execute(statement)
    else:
        op.execute(TRIGGERS_SQL)


def downgrade():
    if op.get_bind().dialect.name != "sqlite":  # SQLite drops triggers together with their tables
        op.execute(DROP_SQL)
    op.drop_table("backlink_submissions")
    op.drop_table("tasks")
    Base.metadata.drop_all(op.get_bind(), tables=_phase1_tables())
