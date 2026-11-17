"""Test-only stand-in for a principal D already stored. B does not insert one."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import psycopg

_ACCESS = Path(__file__).resolve().parents[3] / "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json"


def given_principal(tenant_id: UUID, principal_id: UUID | None = None) -> UUID:
    owner = uuid4() if principal_id is None else principal_id
    raw = json.loads(_ACCESS.read_text())
    url = raw["database_url"].replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url) as conn, conn.transaction():
        conn.execute("select set_config('ferx.tenant_id', %s, true)", (str(tenant_id),))
        conn.execute(
            """
            insert into d_principals (
                tenant_id, principal_id, create_ref, kind, issuer, subject,
                department_scope, revision, identity_revision, policy_revision, revoked
            )
            values (%s, %s, %s, 'USER', null, null, '[]'::jsonb, 1, 1, 1, false)
            on conflict (tenant_id, principal_id) do nothing
            """,
            (tenant_id, owner, f"d-precondition-{owner}"),
        )
    return owner
