"""Version pins, exposure measurements and append-only repair history."""

from alembic import op

revision = "053"
down_revision = "052"
branch_labels = None
depends_on = None
TABLES = ("repair_lanes", "repair_pins", "repair_history")


def upgrade() -> None:
    op.execute("""CREATE TABLE repair_lanes(
        tenant_id text NOT NULL,owner_id text NOT NULL,project text NOT NULL,
        candidate text NOT NULL,stable text NOT NULL,stage int NOT NULL CHECK(stage IN (0,5,25,100)),
        trial text NOT NULL, evidence text NOT NULL, started timestamptz NOT NULL DEFAULT now(),
        previous_metrics jsonb, PRIMARY KEY (tenant_id,owner_id,project))""")
    op.execute("""CREATE TABLE repair_pins(
        tenant_id text NOT NULL,owner_id text NOT NULL,project text NOT NULL,root_run text NOT NULL,
        version text NOT NULL,trial text NOT NULL,stage int NOT NULL,created timestamptz DEFAULT now(),
        label text, latency_ms double precision, adopted boolean, operation text,
        PRIMARY KEY (tenant_id,owner_id,project,root_run))""")
    op.execute("""CREATE INDEX repair_samples ON repair_pins(tenant_id,owner_id,project,trial,stage,version)
                   WHERE label IS NOT NULL""")
    op.execute("""CREATE TABLE repair_history(
        tenant_id text NOT NULL,owner_id text NOT NULL,project text NOT NULL,trial text NOT NULL,
        actor text NOT NULL, action text NOT NULL,stage int NOT NULL, version text NOT NULL,
        evidence text NOT NULL,reason text NOT NULL,created timestamptz DEFAULT clock_timestamp(),
        PRIMARY KEY(tenant_id,owner_id,project,trial,action,stage))""")
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        check = "tenant_id=nullif(current_setting('app.tenant_id',true),'')"
        if t == "repair_history":
            op.execute(f"CREATE POLICY audit_read ON {t} FOR SELECT USING ({check})")
            op.execute(f"CREATE POLICY audit_insert ON {t} FOR INSERT WITH CHECK ({check})")
        else:
            op.execute(f"CREATE POLICY tenant_scope ON {t} USING ({check}) WITH CHECK ({check})")


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE {t}")
