"""The one approved P1 migration chain; no implicit database admission."""

from __future__ import annotations

import json
import os
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from ferx.bootstrap.p1_runtime import (
    MIGRATION_ROLE_GUARD_SQL,
    bound_url,
    load_execution_permit,
)

target_metadata = None  # no unapproved module autogenerate/create_all


def run_migrations() -> None:
    if context.is_offline_mode():
        # PostgreSQL SQL rendering needs neither a secret URL nor a connection.
        context.configure(
            dialect_name="postgresql",
            target_metadata=None,
            literal_binds=True,
            transactional_ddl=True,
            version_table_schema="public",
        )
        with context.begin_transaction():
            context.execute(MIGRATION_ROLE_GUARD_SQL)
            context.run_migrations()
        return
    task_path = Path(os.environ.get("FERX_TASK_BASELINE", "BASELINE.json"))
    baseline = json.loads(task_path.read_text())
    spec = baseline["task_records"][baseline["current_task_id"]]
    permit = load_execution_permit(
        Path(os.environ.get("FERX_PUBLIC_EXECUTION_PERMIT", "")),
        os.environ.get("FERX_PUBLIC_EXECUTION_SHA256", ""),
        spec,
        os.environ.get("FERX_SOURCE_COMMIT", ""),
        "MIGRATION",
        Path(os.environ.get("FERX_EVIDENCE_ROOT", ".control")),
    )
    url = bound_url(os.environ.get("FERX_DATABASE_URL", ""), permit, owner=True)
    engine = create_engine(url, poolclass=NullPool, hide_parameters=True, echo=False)
    try:
        with engine.connect() as connection, connection.begin():
            # Fail before Alembic creates/updates its version table.
            connection.execute(text(MIGRATION_ROLE_GUARD_SQL))
            context.configure(
                connection=connection,
                target_metadata=None,
                transactional_ddl=True,
                version_table_schema="public",
            )
            context.config.attributes["execution_permit"] = permit
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


run_migrations()
