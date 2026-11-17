"""F observes the L publish linkage on the admitted DEV head 0004.

Labels: REAL_PG_0004 (restricted runtime role; head 0004 is the coordinator's
last-admitted head, F does not read alembic_version) with
SYNTHETIC_TEST_FIXTURE L rows (profile/revision/request rows inserted by the
test through the runtime role, not by L's publish chain). G switch/config are
answered by the real G provider as in ``test_f_runtime_pg``. The observation
is evidence only and does not change readiness.
"""

from __future__ import annotations

import pytest

from tests.modules.ops.test_f_runtime_pg import URL, _conn, _observe, _seed

needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _current(tenant: str) -> tuple[str, int, str]:
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (tenant,))
        cur.execute(
            "SELECT profile_id::text, revision, canonical_sha256 "
            "FROM public.l_instance_profile"
        )
        row = cur.fetchone()
    assert row is not None
    return str(row[0]), int(row[1]), str(row[2])  # type: ignore[call-overload]


def _request(tenant: str, state: str, payload: str, link: bool) -> None:
    profile, revision, canonical = _current(tenant)
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (tenant,))
        if link:
            cur.execute(
                "INSERT INTO public.l_publish_request (tenant_id, request_key, "
                "payload_hash, state, profile_id, revision, canonical_sha256) "
                "VALUES (%s, 'f-fixture-committed', %s, 'COMMITTED', %s::uuid, %s, %s)",
                (tenant, payload, profile, revision, canonical),
            )
        else:
            cur.execute(
                "INSERT INTO public.l_publish_request (tenant_id, request_key, "
                "payload_hash, state) VALUES (%s, 'f-fixture-pending', %s, %s)",
                (tenant, payload, state),
            )


@needs_pg
def test_real_pg_0004_f_observes_l_committed_pending_and_unlinked() -> None:
    """REAL_PG_0004 + SYNTHETIC_TEST_FIXTURE L rows: COMMITTED row bound to the
    current revision -> COMMITTED_LINKED; 0003-model PENDING row with the
    revision payload hash -> PENDING_LINKED_0003_MODEL; none -> NO_LINKED_REQUEST.
    Readiness reasons are identical in all three."""

    committed, pending, bare = _seed(), _seed(), _seed()
    _request(committed.tenant, "COMMITTED", "c" * 64, link=True)
    _request(pending.tenant, "PENDING", "c" * 64, link=False)
    seen = {}
    for name, seed in (("c", committed), ("p", pending), ("b", bare)):
        result = _observe(seed)
        assert result.code == "OBSERVATION", result.code
        assert result.readiness is not None
        seen[name] = (result.refs["l.publish_commit"], set(result.readiness.reasons))
    source = "L_TABLES_READ_ONLY_RLS"
    assert seen["c"][0] == {"state": "COMMITTED_LINKED", "source": source}
    assert seen["p"][0] == {"state": "PENDING_LINKED_0003_MODEL", "source": source}
    assert seen["b"][0] == {"state": "NO_LINKED_REQUEST", "source": source}
    assert seen["c"][1] == seen["p"][1] == seen["b"][1]


@needs_pg
def test_real_pg_0004_f_does_not_see_other_tenant_commit() -> None:
    """REAL_PG_0004: a COMMITTED row of another tenant is invisible (RLS)."""

    mine, other = _seed(), _seed()
    _request(other.tenant, "COMMITTED", "c" * 64, link=True)
    result = _observe(mine)
    assert result.refs["l.publish_commit"]["state"] == "NO_LINKED_REQUEST"  # type: ignore[index]


@needs_pg
def test_real_pg_0004_f_without_profile_has_no_commit_ref() -> None:
    """REAL_PG_0004: no L profile -> CONFIG_MISSING and no l.publish_commit ref."""

    result = _observe(_seed(profile_f=None))
    assert "l.publish_commit" not in result.refs
    assert result.readiness is not None
    assert "CONFIG_MISSING:l.instance_profile" in result.readiness.reasons
