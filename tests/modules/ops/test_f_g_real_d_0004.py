"""F -> G f356 consumer reads with real D permission (DEV PG head 0004).

Label REAL_PG_0004 + REAL_PG_REAL_D_G_PERMISSION (``g_real_d``): G answers F's
``read_configuration``/``get_module_state`` only after G's ``DPermissionAdapter``
receives a real D c765 ``ConsumerDecision`` (runtime_authorization=True,
RESTRICTED_DEV, authorized_task_id=P1-F-M1-01) from D's policy over G's own
resources and vocabulary. Replaces the earlier G identity/permission doubles
(``g_peer.SYNTHETIC_PARTS``) for these reads. Synthetic: ``real_d``/``g_real_d``
SYNTHETIC_PARTS and the seeded G/F rows (SYNTHETIC_TEST_FIXTURE). No C claim
cycle, no G mutation (G writes require C; D ALLOW is not an approval).
"""

from __future__ import annotations

import uuid

import pytest

from ferx.modules.ops.consumer_bridge import GConfigurationVersion, GModuleState
from ferx.modules.ops.runtime_observe import Providers
from ferx.modules.ops.signals_config import f_ops_signals_values_ref
from tests.modules.ops.g_real_d import F_MODULE, F_NAMESPACE, real_g_d
from tests.modules.ops.real_d import Grant
from tests.modules.ops.test_f_real_d import _d_observer, _real
from tests.modules.ops.test_f_runtime_pg import BASE_REASONS, URL, _observe, _seed

TASK = "P1-F-M1-01"
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _gd(tenant: str, grants=None):  # type: ignore[no-untyped-def]
    assert URL is not None
    made = real_g_d(URL, tenant, str(uuid.uuid4()), grants)
    if made is None:
        pytest.skip(
            "NOT_RUN: self-verified G f356/D c765 input or G admission unavailable"
        )
    return made


@needs_pg
def test_real_pg_0004_real_d_permits_g_reads_and_f_config_up() -> None:
    seed = _seed(actions=(), values_ref=f_ops_signals_values_ref())
    gd = _gd(seed.tenant)
    rd = _real(seed)
    try:
        decision = gd.d.bound.decide(
            "g.read_configuration", "create:F:ops.signals", ("configuration_version",)
        )
        assert decision.decision == "ALLOW"
        assert decision.runtime_authorization is True
        assert decision.authorization_scope == "RESTRICTED_DEV"
        assert decision.authorized_task_id == TASK
        read = gd.port.read("F", "ops.signals")
        data = getattr(read, "data", None)
        assert isinstance(data, dict), read
        assert data["schema_version"] == "f.ops.signals.m1-proposed"
        assert data["module_state"] == "ENABLED"
        state = gd.port.module_state("F")
        assert isinstance(getattr(state, "data", None), dict), state
        providers = Providers(
            g_module_state=GModuleState(gd.port, seed.tenant),
            g_configuration=GConfigurationVersion(gd.port, seed.tenant),
        )
        result = _observe(seed, observer=_d_observer(rd, providers))
        assert result.code == "OBSERVATION"
        status = {e.name: e.status for e in result.dependencies.entries}
        assert status["g.module_switch.F"] == "UP"
        assert status["g.config.F"] == "UP"
        assert result.readiness is not None
        assert set(result.readiness.reasons) == BASE_REASONS
    finally:
        rd.dispose()
        gd.dispose()


@needs_pg
def test_real_pg_0004_no_g_grant_is_denied_by_real_d() -> None:
    seed = _seed(actions=(), values_ref=f_ops_signals_values_ref())
    only_module = (
        Grant(F_MODULE, seed.tenant, "g.get_module_state", ("module_state",)),
    )
    gd = _gd(seed.tenant, only_module)
    try:
        assert (
            gd.d.bound.decide(
                "g.read_configuration",
                "create:F:ops.signals",
                ("configuration_version",),
            ).decision
            == "DENY"
        )
        assert (
            getattr(gd.port.read("F", "ops.signals"), "code", None)
            == "PERMISSION_DENIED"
        )
        assert isinstance(getattr(gd.port.module_state("F"), "data", None), dict)
        st = GConfigurationVersion(gd.port, seed.tenant)
        assert st is not None
    finally:
        gd.dispose()


@needs_pg
def test_real_pg_0004_revoked_role_and_wrong_field_close_g_reads() -> None:
    seed = _seed(actions=(), values_ref=f_ops_signals_values_ref())
    wrong = (
        Grant(
            F_NAMESPACE,
            seed.tenant,
            "g.read_configuration",
            ("configuration_metadata",),
        ),
        Grant(F_MODULE, seed.tenant, "g.get_module_state", ("module_state",)),
    )
    gd = _gd(seed.tenant, wrong)
    try:
        assert (
            getattr(gd.port.read("F", "ops.signals"), "code", None)
            == "PERMISSION_DENIED"
        )
    finally:
        gd.dispose()
    gd = _gd(seed.tenant)
    try:
        assert isinstance(getattr(gd.port.read("F", "ops.signals"), "data", None), dict)
        gd.d.revoke_role()
        assert (
            getattr(gd.port.read("F", "ops.signals"), "code", None)
            == "PERMISSION_DENIED"
        )
        assert getattr(gd.port.module_state("F"), "code", None) == "PERMISSION_DENIED"
    finally:
        gd.dispose()


@needs_pg
def test_real_pg_0004_other_enterprise_grant_cannot_read_f_config() -> None:
    a = _seed(actions=(), values_ref=f_ops_signals_values_ref())
    b = _seed(actions=(), values_ref=f_ops_signals_values_ref())
    # principal of B holds a grant naming A's namespace: D resolves A's
    # resource only for A's tenant, so B's identity is never allowed.
    gd = _gd(
        b.tenant,
        (
            Grant(
                F_NAMESPACE,
                a.tenant,
                "g.read_configuration",
                ("configuration_version",),
            ),
        ),
    )
    try:
        assert gd.d.bound.decide(
            "g.read_configuration", "create:F:ops.signals", ("configuration_version",)
        ).decision in ("DENY", "UNAVAILABLE")
        assert getattr(gd.port.read("F", "ops.signals"), "code", None) in (
            "PERMISSION_DENIED",
            "DEPENDENCY_UNAVAILABLE",
        )
        assert (
            gd.owner.resolve_reference(
                uuid.UUID(a.tenant),
                {"tenant_id": uuid.UUID(b.tenant)},
                "create:F:ops.signals",
            )
            is None
        )
    finally:
        gd.dispose()


@needs_pg
def test_real_pg_0004_wrong_task_context_closes_g_permission(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    seed = _seed(actions=(), values_ref=f_ops_signals_values_ref())
    gd = _gd(seed.tenant)
    try:
        monkeypatch.setenv("FERX_TASK_ID", "P1-X-M1-01")
        assert getattr(gd.port.read("F", "ops.signals"), "code", None) in (
            "PERMISSION_DENIED",
            "DEPENDENCY_UNAVAILABLE",
        )
    finally:
        monkeypatch.undo()
        gd.dispose()
