"""Tenant-scoped repair learning outbox, revisions and fenced experiments."""

from alembic import op

revision = "052"
down_revision = "051"
branch_labels = None
depends_on = None

TABLES = ("repair_signals", "repair_versions", "repair_experiments")


def upgrade() -> None:
    op.execute("""CREATE TABLE repair_signals (
        tenant_id text NOT NULL, owner_id text NOT NULL, run_id text NOT NULL,
        label text NOT NULL, base text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
        processed boolean NOT NULL DEFAULT false, revoked boolean NOT NULL DEFAULT false,
        PRIMARY KEY(tenant_id,owner_id,run_id))""")
    op.execute("""CREATE INDEX repair_pending ON repair_signals(tenant_id,created)
        WHERE NOT processed AND NOT revoked""")
    op.execute("""CREATE TABLE repair_versions (
        tenant_id text NOT NULL, owner_id text NOT NULL, version text NOT NULL,
        label text NOT NULL, draft jsonb NOT NULL, state text NOT NULL DEFAULT 'draft',
        created timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(tenant_id,owner_id,version))""")
    op.execute("""CREATE TABLE repair_experiments (
        tenant_id text NOT NULL, owner_id text NOT NULL, id text NOT NULL,
        version text NOT NULL, suite text NOT NULL, spec_hash text NOT NULL,
        state text NOT NULL DEFAULT 'queued', fence int NOT NULL DEFAULT 0, lease_until timestamptz,
        report jsonb, created timestamptz NOT NULL DEFAULT now(), finished timestamptz,
        PRIMARY KEY(tenant_id,owner_id,id),
        FOREIGN KEY(tenant_id,owner_id,version) REFERENCES repair_versions(tenant_id,owner_id,version))""")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant_scope ON {table}
            USING (tenant_id = nullif(current_setting('app.tenant_id',true),''))
            WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id',true),''))""")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
