"""F over the self-verified D c765951b and G f35691b1 providers (DEV PG 0004).

Label REAL_PG_REAL_D_PROVIDER: real D c765 admission for P1-F-M1-01, real
RS256 verification, real D policy source over the D tables (forced RLS) with
``FRuntimeResolver.resolve`` as owner, real ``BoundConsumer.decide``
(runtime_authorization=True, RESTRICTED_DEV) through ``DRuntimePermission``
and real ``BoundConsumer.append`` inside the F diagnostic transaction.
Synthetic parts: ``real_d.SYNTHETIC_PARTS`` (test issuer key, realm, evidence
authority, role/grant data written through D's repository) and the G/L rows
(SYNTHETIC_TEST_FIXTURE). Configuration comes from real G f356 with the F
``ops.signals`` schema (REAL_PG_REAL_G_PROVIDER, G identity/permission
doubles, ``g_peer.SYNTHETIC_PARTS``; the real-D G permission path is
``test_f_g_real_d_0004``). No C claim cycle (C incomplete).
"""

from __future__ import annotations

import uuid

import pytest

from ferx.modules.ops.consumer_bridge import (
    F_OBJECT_TYPE,
    FRuntimeResolver,
    GConfigurationVersion,
    GModuleState,
)
from ferx.modules.ops.d_consumer import DConsumerAuditAppender
from ferx.modules.ops.d_decision import F_RUNTIME_FIELD, DRuntimePermission
from ferx.modules.ops.runtime_observe import (
    DIAGNOSTIC_ACTION,
    TELEMETRY_ACTION,
    Providers,
    RuntimeObserver,
)
from ferx.modules.ops.signals_config import f_ops_signals_values_ref
from tests.modules.ops.g_peer import real_g_peer_port
from tests.modules.ops.real_d import Grant, real_d
from tests.modules.ops.test_f_runtime_pg import (
    BASE_REASONS,
    URL,
    Seeded,
    _audit_count,
    _diagnose,
    _observe,
    _observer,
    _seed,
)

TASK = "P1-F-M1-01"
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _real(seed: Seeded, actions=(TELEMETRY_ACTION, DIAGNOSTIC_ACTION)):  # type: ignore[no-untyped-def]
    assert URL is not None
    made = real_d(
        URL,
        seed.tenant,
        seed.principal,
        FRuntimeResolver(lambda tenant: 1),
        [Grant(F_OBJECT_TYPE, seed.tenant, a, (F_RUNTIME_FIELD,)) for a in actions],
    )
    if made is None:
        pytest.skip("NOT_RUN: self-verified D c765 input or F D admission unavailable")
    return made


def _g_peer(seed: Seeded):  # type: ignore[no-untyped-def]
    assert URL is not None
    made = real_g_peer_port(URL, seed.tenant, str(uuid.uuid4()))
    if made is None:
        pytest.skip("NOT_RUN: self-verified G f356 input unavailable")
    return made


def _d_observer(rd, providers: Providers | None = None, task: str = TASK):  # type: ignore[no-untyped-def]
    permission = DRuntimePermission(
        rd.bound, require_runtime=True, expected_task_id=task
    )
    if providers is None:
        return _observer(audit=DConsumerAuditAppender(rd.bound), permission=permission)
    return RuntimeObserver(
        URL,
        audit=DConsumerAuditAppender(rd.bound),
        providers=providers,
        permission=permission,
    )


@needs_pg
def test_real_pg_real_d_allow_observe_and_diagnose_with_real_d_audit() -> None:
    """REAL_PG_REAL_D_PROVIDER: real D ALLOW for telemetry and diagnostic reads
    and one real D audit row in the F diagnostic transaction."""

    seed = _seed(actions=())  # no fixture grant: only the real D role can allow
    assert _observe(seed).code == "PERMISSION_DENIED"  # D-table path has no grant
    rd = _real(seed)
    try:
        port = DRuntimePermission(rd.bound, require_runtime=True, expected_task_id=TASK)
        check = port(None, seed.tenant, seed.principal, TELEMETRY_ACTION)
        assert check.code == "ALLOW"
        assert check.source.startswith("D_CONSUMER_DECISION:")
        result = _observe(seed, observer=_d_observer(rd))
        assert result.code == "OBSERVATION"
        assert result.permission_source == check.source
        before = _audit_count(seed.tenant)
        diag = _diagnose(seed, observer=_d_observer(rd))
        assert diag.code == "PACKAGE", diag.code
        assert diag.payload is not None
        uuid.UUID(str(diag.audit_ref))
        assert _audit_count(seed.tenant) == before + 1
    finally:
        rd.dispose()


@needs_pg
def test_real_pg_real_d_deny_wrong_task_and_revoke_return_no_bytes() -> None:
    """REAL_PG_REAL_D_PROVIDER: real D DENY (no diagnostic grant, revoked
    role) and a decision bound to another task: no bytes, no audit row."""

    seed = _seed(actions=())
    rd = _real(seed, actions=(TELEMETRY_ACTION,))
    try:
        before = _audit_count(seed.tenant)
        denied = _diagnose(seed, observer=_d_observer(rd))
        assert denied.code == "PERMISSION_DENIED"
        assert denied.payload is None and denied.audit_ref is None
        other = _observe(seed, observer=_d_observer(rd, task="P1-E-M1-01"))
        assert other.code == "IDENTITY_INVALID"
        assert _observe(seed, observer=_d_observer(rd)).code == "OBSERVATION"
        rd.revoke_role()
        assert _observe(seed, observer=_d_observer(rd)).code == "PERMISSION_DENIED"
        assert _audit_count(seed.tenant) == before
    finally:
        rd.dispose()


@needs_pg
def test_real_pg_real_g_acd3_f_schema_makes_config_up_with_real_d() -> None:
    """REAL_PG_REAL_G_PROVIDER (G acd3 + F schema) and REAL_PG_REAL_D_PROVIDER:
    g.config.F is UP from the effective F ops.signals version; the remaining
    readiness reasons are only the unrun D-verifier/migration-head/C checks."""

    seed = _seed(actions=(), values_ref=f_ops_signals_values_ref())
    bound, engine = _g_peer(seed)
    rd = _real(seed)
    try:
        providers = Providers(
            g_module_state=GModuleState(bound, seed.tenant),
            g_configuration=GConfigurationVersion(bound, seed.tenant),
        )
        result = _observe(seed, observer=_d_observer(rd, providers))
        assert result.code == "OBSERVATION"
        status = {e.name: e.status for e in result.dependencies.entries}
        assert status["g.module_switch.F"] == "UP"
        assert status["g.config.F"] == "UP"
        refs = result.refs["g.config.F"]
        assert isinstance(refs, list) and len(refs) == 1
        assert refs[0]["schema_version"] == "f.ops.signals.m1-proposed"
        assert result.readiness is not None
        assert set(result.readiness.reasons) == BASE_REASONS
        assert result.readiness.business_ready is False
    finally:
        rd.dispose()
        engine.dispose()  # type: ignore[attr-defined]
