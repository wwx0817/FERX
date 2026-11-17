"""E over the self-verified D c765951b provider on the real DEV PG (head 0003).

Label REAL_PG_REAL_D_PROVIDER: real D c765 admission for P1-E-M1-01, real
RS256 verification, real D policy source over the D tables (forced RLS), real
``BoundConsumer.decide`` (runtime_authorization=True, RESTRICTED_DEV) through
``DConsumerDecisionPort`` and real ``BoundConsumer.append`` inside the E write
transaction. Synthetic parts: ``real_d.SYNTHETIC_PARTS`` (test issuer key,
realm, evidence authority, role/grant data written through D's repository),
the explicit synthetic adapter (no customer request is ever sent) and the C
rows (SYNTHETIC_TEST_FIXTURE; no complete C delivery). Module switch and
connector configuration come from real G 11a7 (REAL_PG_REAL_G_PROVIDER).
"""

from __future__ import annotations

import uuid

import pytest

from ferx.modules.integration.consumer_bridge import (
    CONNECTOR_FIELD,
    DConsumerDecisionPort,
    EConnectorResolver,
    g_connector_revision,
)
from ferx.modules.integration.d_consumer import DConsumerAuditAppender
from ferx.modules.integration.runtime_pg import (
    READ_ACTION,
    RECONCILE_ACTION,
    WRITE_ACTION,
    ExplicitSyntheticAdapter,
    read_runtime,
    reconcile_runtime,
    write_runtime,
)
from tests.modules.integration.real_d import Grant, real_d
from tests.modules.integration.test_e_peer_integration import _TenantConfig
from tests.modules.integration.test_e_runtime_pg import (
    RECORD,
    URL,
    _audits,
    _seed,
    _store,
)

TASK = "P1-E-M1-01"
ALL = (READ_ACTION, WRITE_ACTION, RECONCILE_ACTION)
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _real(w, actions=ALL):  # type: ignore[no-untyped-def]
    assert URL is not None
    owner = EConnectorResolver(g_connector_revision(_TenantConfig()))
    made = real_d(
        URL,
        w.tenant,
        w.principal,
        owner,
        [
            Grant("integration.connector", w.connector, a, (CONNECTOR_FIELD,))
            for a in actions
        ],
    )
    if made is None:
        pytest.skip("NOT_RUN: self-verified D c765 input or E D admission unavailable")
    return made


def _d_store(rd, task: str = TASK):  # type: ignore[no-untyped-def]
    return _store(
        d_permission=DConsumerDecisionPort(
            rd.bound, require_runtime=True, expected_task_id=task
        ),
        audit=DConsumerAuditAppender(rd.bound),
    )


@needs_pg
def test_real_pg_real_d_allow_write_reconcile_read_with_real_d_audit() -> None:
    """REAL_PG_REAL_D_PROVIDER: real D ALLOW for write/reconcile/read and two
    real D audit rows in the E write transaction; never SUCCEEDED."""

    w = _seed(actions=())  # no fixture grant: only the real D role can allow
    rd = _real(w)
    try:
        port = DConsumerDecisionPort(
            rd.bound, require_runtime=True, expected_task_id=TASK
        )
        decision, ref = port(w.tenant, w.principal, WRITE_ACTION, w.connector)
        assert decision == "ALLOW" and ref == f"d_decision:{WRITE_ACTION}:1:1:1"
        adapter = ExplicitSyntheticAdapter()
        result = write_runtime(w.trusted, w.intent(), adapter, store=_d_store(rd))
        assert result.code == "SIMULATED_READBACK", (result.code, result.detail)
        assert adapter.sends == [w.operation]
        assert result.customer_request_sent is False
        assert result.confirmed_succeeded is False
        assert len(result.audit_refs) == 2
        for reference in result.audit_refs:
            uuid.UUID(str(reference))
        assert len(_audits(w)) == 2
        rec = reconcile_runtime(
            w.trusted,
            connector_id=w.connector,
            object_ref=w.object_ref,
            operation_id=w.operation,
            idempotency_key=w.key,
            adapter=adapter,
            store=_d_store(rd),
        )
        assert rec.code == "SIMULATED_READBACK", (rec.code, rec.detail)
        assert adapter.sends == [w.operation]
        got = read_runtime(
            w.trusted,
            connector_id=w.connector,
            object_ref=w.object_ref,
            credential_ref=f"d:{w.tenant}:conn_ref_1",
            adapter=ExplicitSyntheticAdapter((RECORD,)),
            permitted_fields=("quantity", "status"),
            store=_d_store(rd),
        )
        assert got.code == "RECORDS", (got.code, got.detail)
    finally:
        rd.dispose()


@needs_pg
def test_real_pg_real_d_deny_revoke_and_wrong_task_send_nothing() -> None:
    """REAL_PG_REAL_D_PROVIDER: real D DENY (no write grant, revoked role) and
    a decision for another task are refused before the send point."""

    w = _seed(actions=())
    rd = _real(w, actions=(READ_ACTION,))
    try:
        adapter = ExplicitSyntheticAdapter()
        denied = write_runtime(w.trusted, w.intent(), adapter, store=_d_store(rd))
        assert (denied.code, denied.detail) == ("OBJECT_FORBIDDEN", "D_NO_EXACT_GRANT")
        # Real D ALLOWs the read for this task; bound to another task it is not.
        own = DConsumerDecisionPort(
            rd.bound, require_runtime=True, expected_task_id=TASK
        )
        assert own(w.tenant, w.principal, READ_ACTION, w.connector)[0] == "ALLOW"
        other = DConsumerDecisionPort(
            rd.bound, require_runtime=True, expected_task_id="P1-L-M1-01"
        )
        assert other(w.tenant, w.principal, READ_ACTION, w.connector) == (
            "IDENTITY_INVALID",
            None,
        )
        wrong = read_runtime(
            w.trusted,
            connector_id=w.connector,
            object_ref=w.object_ref,
            credential_ref=f"d:{w.tenant}:conn_ref_1",
            adapter=ExplicitSyntheticAdapter((RECORD,)),
            permitted_fields=("quantity", "status"),
            store=_d_store(rd, "P1-L-M1-01"),
        )
        assert wrong.code == "OBJECT_FORBIDDEN", (wrong.code, wrong.detail)
        rd.revoke_role()
        got = read_runtime(
            w.trusted,
            connector_id=w.connector,
            object_ref=w.object_ref,
            credential_ref=f"d:{w.tenant}:conn_ref_1",
            adapter=ExplicitSyntheticAdapter((RECORD,)),
            permitted_fields=("quantity", "status"),
            store=_d_store(rd),
        )
        assert got.code == "OBJECT_FORBIDDEN", (got.code, got.detail)
        assert adapter.sends == []
        assert _audits(w) == []
    finally:
        rd.dispose()
