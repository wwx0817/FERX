"""Permit append-only L COMMITTED receipts in the profile publishing transaction.

The existing compound FK binds tenant/profile/revision/canonical digest; the
original request primary key and payload hash remain unchanged. No new grants.
"""

from __future__ import annotations

from alembic import op

from ferx.bootstrap.p1_runtime import MIGRATION_ROLE_GUARD_SQL, ExecutionPermit

revision = "0004_l_publish_commit"
down_revision = "0003_b_c_l_runtime"
branch_labels = None
depends_on = None

TENANT = "tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')"
UPGRADE_SQL = (
    "ALTER POLICY l_publish_request_tenant ON public.l_publish_request "
    "USING ("
    + TENANT
    + ") WITH CHECK ("
    + TENANT
    + " AND state IN ('PENDING','UNKNOWN','COMMITTED'))"
)
DOWNGRADE_SQL = (
    "ALTER POLICY l_publish_request_tenant ON public.l_publish_request "
    "USING ("
    + TENANT
    + ") WITH CHECK ("
    + TENANT
    + " AND state IN ('PENDING','UNKNOWN'))"
)


def upgrade() -> None:
    op.execute(MIGRATION_ROLE_GUARD_SQL)
    op.execute("SET LOCAL search_path TO pg_catalog, public, pg_temp")
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    config = op.get_context().config
    permit = None if config is None else config.attributes.get("execution_permit")
    if (
        not isinstance(permit, ExecutionPermit)
        or permit.purpose != "MIGRATION"
        or not permit.allow_downgrade
    ):
        raise RuntimeError(
            "destructive downgrade requires an approved disposable DEV action"
        )
    op.execute(MIGRATION_ROLE_GUARD_SQL)
    op.execute(DOWNGRADE_SQL)
