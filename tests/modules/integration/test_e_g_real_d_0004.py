"""E -> G f356 consumer reads with real D permission (DEV PG head 0004).

Label REAL_PG_0004 + REAL_PG_REAL_D_G_PERMISSION (``g_real_d``): G answers
E's ``get_module_state(E)`` and connector ``read_configuration`` only after G's
``DPermissionAdapter`` receives a real D c765 decision (runtime_authorization=
True, RESTRICTED_DEV, authorized_task_id=P1-E-M1-01). The whole E runtime suite
(``test_e_runtime_pg._RealG``) now uses this path. Synthetic: ``real_d`` /
``g_real_d`` SYNTHETIC_PARTS and seeded G/C rows (SYNTHETIC_TEST_FIXTURE).
No G mutation; D ALLOW is not a C approval.
"""

from __future__ import annotations

import uuid

import pytest

from ferx.modules.integration.consumer_bridge import (
    GConfigurationVersion,
    GModuleState,
    connector_schemas,
)
from tests.modules.integration.g_real_d import E_MODULE, E_NAMESPACE, real_g_d
from tests.modules.integration.real_d import Grant
from tests.modules.integration.test_e_runtime_pg import URL, _seed

TASK = "P1-E-M1-01"
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _gd(w, grants=None):  # type: ignore[no-untyped-def]
    assert URL is not None
    made = real_g_d(
        URL,
        w.tenant,
        str(uuid.uuid4()),
        connector_schemas=connector_schemas([w.connector]),
        grants=grants,
    )
    if made is None:
        pytest.skip(
            "NOT_RUN: self-verified G f356/D c765 input or G admission unavailable"
        )
    return made


@needs_pg
def test_real_pg_0004_real_d_permits_e_switch_and_connector_config() -> None:
    w = _seed(c_state=None)
    gd = _gd(w)
    try:
        for action, target, fields in (
            ("g.get_module_state", "module:E", ("module_state",)),
            (
                "g.read_configuration",
                f"create:E:connector.{w.connector}",
                ("configuration_version",),
            ),
        ):
            d = gd.d.bound.decide(action, target, fields)
            assert d.decision == "ALLOW", (action, d)
            assert d.runtime_authorization is True
            assert d.authorization_scope == "RESTRICTED_DEV"
            assert d.authorized_task_id == TASK
        assert GModuleState(gd.port, w.tenant)(w.tenant, "E") == "ENABLED"
        current = GConfigurationVersion(gd.port, w.tenant).current(
            w.tenant, "E", f"connector.{w.connector}"
        )
        assert current is not None
    finally:
        gd.dispose()


@needs_pg
def test_real_pg_0004_without_g_grants_e_sees_nothing() -> None:
    w = _seed(c_state=None)
    gd = _gd(w, ())
    try:
        assert (
            gd.d.bound.decide(
                "g.get_module_state", "module:E", ("module_state",)
            ).decision
            == "DENY"
        )
        assert GModuleState(gd.port, w.tenant)(w.tenant, "E") is None
        g = GConfigurationVersion(gd.port, w.tenant)
        assert g.current(w.tenant, "E", f"connector.{w.connector}") is None
        assert g.missing(w.tenant, "E", f"connector.{w.connector}") is False
    finally:
        gd.dispose()


@needs_pg
def test_real_pg_0004_revoked_g_role_closes_e_reads() -> None:
    w = _seed(c_state=None)
    gd = _gd(w)
    try:
        assert GModuleState(gd.port, w.tenant)(w.tenant, "E") == "ENABLED"
        gd.d.revoke_role()
        assert GModuleState(gd.port, w.tenant)(w.tenant, "E") is None
        assert (
            GConfigurationVersion(gd.port, w.tenant).current(
                w.tenant, "E", f"connector.{w.connector}"
            )
            is None
        )
    finally:
        gd.dispose()


@needs_pg
def test_real_pg_0004_other_enterprise_grant_cannot_read_e() -> None:
    a = _seed(c_state=None)
    b = _seed(c_state=None)
    gd = _gd(
        b,
        (
            Grant(E_MODULE, a.tenant, "g.get_module_state", ("module_state",)),
            Grant(
                E_NAMESPACE,
                a.tenant,
                "g.read_configuration",
                ("configuration_version",),
            ),
        ),
    )
    try:
        assert GModuleState(gd.port, b.tenant)(b.tenant, "E") is None
        assert GModuleState(gd.port, b.tenant)(a.tenant, "E") is None
        assert (
            GConfigurationVersion(gd.port, b.tenant).current(
                a.tenant, "E", f"connector.{a.connector}"
            )
            is None
        )
    finally:
        gd.dispose()
