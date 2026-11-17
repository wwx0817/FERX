"""L COMMITTED publish gated by G module state read through real D (head 0004).

Labels: REAL_PG_0004; REAL_PG_REAL_D_PROVIDER (L publish permission + audit,
``real_d``); REAL_PG_REAL_D_G_PERMISSION (``g_real_d``: approved-current G
``get_module_state`` answered only after G ``DPermissionAdapter`` gets a real D
ALLOW for the admitted task, M2: P1-L-M2-01 via G02 4ca5400); SYNTHETIC_TEST_FIXTURE_C_ROWS (C rows inserted by the
test, read-only ``PgCApprovalFence``; C 0689a5e is record-only/incomplete, no
real C approval and no C consumption). Shape follows COMMON fc86's
``admitted_l_publish_inputs``: ``GSwitchedRuntimePublishStore`` +
``COMMIT_MODEL_0004`` + ``DConsumerPermissionAdapterV2`` +
``DConsumerAuditAppender``; COMMON's C record-only consumption is not run here.
"""

from __future__ import annotations

import uuid

import pytest

from ferx.modules.instances.commit_0004 import committed_store
from ferx.modules.instances.consumer_bridge import GModuleState
from tests.modules.instances.current_providers import TASK as _CURRENT_TASK
from tests.modules.instances.g_real_d import real_g_d
from tests.modules.instances.real_d import Grant
from tests.modules.instances.test_l_commit_0004 import (
    _create,
    _publish_audits,
    _request_rows,
    _world,
)
from tests.modules.instances.test_l_runtime_pg import URL, _count, draft_a

TASK = _CURRENT_TASK  # M2: admitted task (FERX_TASK_ID), not M1
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _gd(tenant: str, grants=None):  # type: ignore[no-untyped-def]
    assert URL is not None
    made = real_g_d(URL, tenant, str(uuid.uuid4()), grants)
    if made is None:
        pytest.skip(
            "NOT_RUN: approved-current G (31ae05a5 / G02 4ca5400 dev.py) or D 95023c9 "
            "input, or G DevRuntimeAdmission for this task, unavailable"
        )
    return made


def _store(gd, tenant: str):  # type: ignore[no-untyped-def]
    assert URL is not None
    return committed_store(URL, GModuleState(gd.port, tenant), g_switched=True)


@needs_pg
def test_real_pg_0004_real_d_g_switch_allows_committed_publish() -> None:
    with _world() as w:
        gd = _gd(w.ent.tenant)
        try:
            decision = gd.d.bound.decide(
                "g.get_module_state", "module:L", ("module_state",)
            )
            assert decision.decision == "ALLOW"
            assert decision.runtime_authorization is True
            assert decision.authorization_scope == "RESTRICTED_DEV"
            assert decision.authorized_task_id == TASK
            assert GModuleState(gd.port, w.ent.tenant)(w.ent.tenant, "L") == "ENABLED"
            key = f"req-{uuid.uuid4()}"
            done, pid = _create(
                w, draft_a(w.ent), key=key, store=_store(gd, w.ent.tenant)
            )
            assert done.code == "PUBLISHED", done
            assert done.real_commit and done.audit_ref is not None
            assert _request_rows(w.ent.tenant) == [
                (key, "COMMITTED", pid, 1, done.canonical_sha256)
            ]
            assert _publish_audits(w.ent.tenant) == 1
        finally:
            gd.dispose()


@needs_pg
def test_real_pg_0004_no_g_grant_refuses_without_rows() -> None:
    with _world() as w:
        gd = _gd(w.ent.tenant, ())
        try:
            assert (
                gd.d.bound.decide(
                    "g.get_module_state", "module:L", ("module_state",)
                ).decision
                == "DENY"
            )
            assert GModuleState(gd.port, w.ent.tenant)(w.ent.tenant, "L") is None
            done, _ = _create(
                w,
                draft_a(w.ent),
                key=f"req-{uuid.uuid4()}",
                store=_store(gd, w.ent.tenant),
            )
            assert done.code == "DEPENDENCY_UNAVAILABLE", done
            assert _request_rows(w.ent.tenant) == []
            assert _count(w.ent.tenant, "l_instance_profile_revision") == 0
            assert _publish_audits(w.ent.tenant) == 0
        finally:
            gd.dispose()


@needs_pg
def test_real_pg_0004_revoked_g_role_closes_switch_before_write() -> None:
    with _world() as w:
        gd = _gd(w.ent.tenant)
        try:
            first, _ = _create(
                w,
                draft_a(w.ent),
                key=f"req-{uuid.uuid4()}",
                store=_store(gd, w.ent.tenant),
            )
            assert first.code == "PUBLISHED", first
            gd.d.revoke_role()
            second, _ = _create(
                w,
                draft_a(w.ent),
                key=f"req-{uuid.uuid4()}",
                store=_store(gd, w.ent.tenant),
            )
            assert second.code == "DEPENDENCY_UNAVAILABLE", second
            assert len(_request_rows(w.ent.tenant)) == 1
            assert _publish_audits(w.ent.tenant) == 1
        finally:
            gd.dispose()


@needs_pg
def test_real_pg_0004_other_enterprise_g_reader_cannot_open_l_switch() -> None:
    with _world() as a, _world() as b:
        # B's reader holds a grant naming A's module resource; D binds the
        # resource to A's tenant only, so the G switch stays closed for B and
        # B's G port is never usable for A.
        gd = _gd(
            b.ent.tenant,
            (
                Grant(
                    "g.module.l", a.ent.tenant, "g.get_module_state", ("module_state",)
                ),
            ),
        )
        try:
            assert GModuleState(gd.port, b.ent.tenant)(b.ent.tenant, "L") is None
            assert GModuleState(gd.port, b.ent.tenant)(a.ent.tenant, "L") is None
            done, _ = _create(
                a,
                draft_a(a.ent),
                key=f"req-{uuid.uuid4()}",
                store=_store(gd, b.ent.tenant),
            )
            assert done.code == "DEPENDENCY_UNAVAILABLE", done
            assert _request_rows(a.ent.tenant) == []
        finally:
            gd.dispose()
