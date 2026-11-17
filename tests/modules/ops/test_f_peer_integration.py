"""F over the verified D 0ef4fc88 / G 11a7b923 / COMMON 9b9c042c ports (20:30).

Labels (every test carries exactly one):
- REAL_PROVIDER_OFFLINE: the exact peer author bytes (hash-checked loader,
  ``peer_providers``) are executed without a database.
- REAL_PG: real DEV database, F observer without (or with failing) providers.
- REAL_PG_REAL_G_PROVIDER: G 11a7 ``ConfigurationVersionPort`` with G's own
  PostgreSQL unit of work over the restricted DEV runtime role; G identity and
  permission are SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION.
- REAL_PG_REAL_D_PROVIDER: D 0ef4 ``BoundConsumer.append`` inside the F
  diagnostic transaction over the real DEV database.
Missing inputs or DEV access are NOT_RUN (skip), never PASS. F has no D DEV
admission (GAP-F-D-ADMIT-01, owner Codex D/COMMON) and the COMMON migration
port needs a protected coordinator task record this seat does not hold, so
those paths are shown fail-closed only; ``a.migration_head`` stays NOT_CHECKED.
"""

from __future__ import annotations

import pathlib
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from ferx.modules.ops.consumer_bridge import (
    F_CONFIG_KEYS,
    MIGRATION_KIND,
    MIGRATION_UNAVAILABLE,
    FRuntimeResolver,
    GConfigurationVersion,
    GModuleState,
    f_module_definition,
    observe_migration_head,
)
from ferx.modules.ops.d_consumer import DConsumerAuditAppender
from ferx.modules.ops.runtime_observe import (
    DIAGNOSTIC_ACTION,
    TELEMETRY_ACTION,
    Providers,
    RuntimeObserver,
    _g_config,
)
from tests.modules.ops import peer_providers as peers
from tests.modules.ops.test_f_runtime_pg import (
    REAL_G,
    URL,
    _audit_count,
    _diagnose,
    _observe,
    _observer,
    _providers,
    _seed,
)

needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _peer(key: str, name: str) -> Any:
    module = peers.submodule(key, name) if name else peers.load(key)
    if module is None:
        pytest.skip(f"NOT_RUN: verified {key} input unavailable")
    return module


def _unverified_d() -> Any:
    consumer = _peer("D", "consumer_ports")
    application = _peer("D", "application")
    return consumer.ConsumerPorts(application.SecurityApplication()).bind(
        {
            "authentication_material": "synthetic-unverified-material",
            "issuer_audience_policy_ref": "synthetic.test.issuer",
        }
    )


def _real_migration_port() -> Any:
    """Real COMMON 9b9c MigrationObservationPort with the seat's task context.

    The entry exposes no protected coordinator task record to F, so the reader
    returns an empty record; the real port must refuse (never fabricated).
    """

    common = _peer("COMMON", "")
    return common.MigrationObservationPort(dict, pathlib.Path("/nonexistent"))


# ---------------------------------------------------------------- offline


def test_real_provider_offline_f_module_definition_in_real_g_catalog() -> None:
    """REAL_PROVIDER_OFFLINE: F registers in G only via modules=; no F schema."""

    types = _peer("G", "types")
    catalog = _peer("G", "consumer_catalog")
    definition = types.ModuleDefinition.model_validate(f_module_definition())
    built = catalog.ConsumerCatalog(modules=(definition,))
    registered = {m.module_id: m for m in built.registry().modules}
    assert set(registered) == {"E", "F", "L"}
    assert tuple(registered["F"].configuration_keys) == F_CONFIG_KEYS
    # GAP-F-G-CAT-01: G's catalog has no hook for F configuration schemas.
    for key in F_CONFIG_KEYS:
        assert built.schema("F", key, "f.ops.signals.m1-proposed") is None
    assert "F" not in {
        m.module_id for m in catalog.ConsumerCatalog().registry().modules
    }


def test_real_provider_offline_runtime_resolver_is_a_d_binding() -> None:
    """REAL_PROVIDER_OFFLINE: FRuntimeResolver output validates as D binding."""

    consumer = _peer("D", "consumer_ports")
    tenant = str(uuid.uuid4())
    ref = f"ops.runtime/{tenant}"
    raw = FRuntimeResolver(lambda _t: 2).resolve_reference(tenant, None, ref)
    binding = consumer.ConsumerResourceBinding.model_validate(raw)
    assert binding.resource_ref == ref
    assert binding.resource.object_type == "ops.runtime"
    assert str(binding.resource.object_id) == tenant
    assert binding.resource_revision == 2

    def broken(_t: str) -> object:
        raise RuntimeError("down")

    for resolver, value in (
        (FRuntimeResolver(broken), ref),
        (FRuntimeResolver(lambda _t: None), ref),
        (FRuntimeResolver(lambda _t: 0), ref),
        (FRuntimeResolver(lambda _t: 1), f"ops.runtime/{uuid.uuid4()}"),
        (FRuntimeResolver(lambda _t: 1), f"l.instance_profile:{tenant}"),
    ):
        assert resolver.resolve_reference(tenant, None, value) is None


def test_real_provider_offline_common_migration_head_projection() -> None:
    """REAL_PROVIDER_OFFLINE: COMMON 9b9c MigrationObservationPort behind F.

    The real port without a protected task record raises RuntimeUnavailable;
    F maps it to unavailable. A real MigrationHeadObservation (SYNTHETIC
    holder) is projected as last-admitted evidence, never a live head.
    """

    common = _peer("COMMON", "")
    assert observe_migration_head(None) is None
    assert observe_migration_head(_real_migration_port()) == {
        "unavailable": MIGRATION_UNAVAILABLE
    }
    found = common.MigrationHeadObservation(
        version_num="0003_b_c_l_runtime",
        verified_at_utc="2026-10-09T00:00:00+00:00",
        evidence_sha256="e" * 64,
        checked_at_utc="2026-10-09T01:00:00+00:00",
        evidence_age_seconds=3600,
    )
    got = observe_migration_head(SimpleNamespace(read=lambda: found))
    assert got == {
        "observation_kind": MIGRATION_KIND,
        "last_admitted_version_num": "0003_b_c_l_runtime",
        "verified_at_utc": "2026-10-09T00:00:00+00:00",
        "evidence_age_seconds": 3600,
        "evidence_sha256": "e" * 64,
        "live_database_query": False,
    }
    live = common.MigrationHeadObservation(
        version_num="0003_b_c_l_runtime",
        verified_at_utc="x",
        evidence_sha256="e" * 64,
        checked_at_utc="x",
        evidence_age_seconds=1,
        live_database_query=True,
    )
    for port in (SimpleNamespace(read=lambda: live), SimpleNamespace(), object()):
        assert observe_migration_head(port) == {"unavailable": MIGRATION_UNAVAILABLE}


def test_real_provider_offline_g_result_mapping_and_unverified_d() -> None:
    """REAL_PROVIDER_OFFLINE: real G Result/Error objects through F's G mapping."""

    types = _peer("G", "types")
    tenant = str(uuid.uuid4())
    key = F_CONFIG_KEYS[0]
    ok = types.Result(
        operation="read_configuration",
        data={
            "tenant_id": tenant,
            "module_id": "F",
            "config_key": key,
            "is_current": True,
            "values_verified": False,
            "configuration_revision": 3,
            "version_id": str(uuid.uuid4()),
            "schema_version": "f.ops.signals.m1-proposed",
        },
    )
    missing = types.Error(
        operation="read_configuration",
        code="CONFIG_MISSING",
        status=409,
        reason="x",
        trace_id=uuid.uuid4(),
    )
    down = types.Error(
        operation="read_configuration",
        code="DEPENDENCY_UNAVAILABLE",
        status=503,
        reason="x",
        trace_id=uuid.uuid4(),
    )

    def port(result: object) -> GConfigurationVersion:
        return GConfigurationVersion(SimpleNamespace(read=lambda *_a: result), tenant)

    assert _g_config(Providers(g_configuration=port(ok)), tenant)[0] == "UP"
    assert _g_config(Providers(g_configuration=port(missing)), tenant)[1] == (
        "CONFIG_MISSING:g.config.F"
    )
    assert _g_config(Providers(g_configuration=port(down)), tenant)[1] == (
        "DEPENDENCY_UNAVAILABLE:g.config.F"
    )
    assert _g_config(Providers(), tenant)[1] == "DEPENDENCY_UNAVAILABLE:g.config.F"
    assert port(ok).current(str(uuid.uuid4()), "F", key) is None
    state = SimpleNamespace(module_state=lambda _m: down)
    assert GModuleState(state, tenant)(tenant, "F") is None

    decision = _unverified_d().decide(
        TELEMETRY_ACTION, f"ops.runtime/{tenant}", ("runtime_status",)
    )
    assert decision.decision != "ALLOW"
    assert decision.runtime_authorization is False


# ---------------------------------------------------------------- REAL_PG


@needs_pg
def test_real_pg_observer_without_providers_is_unavailable() -> None:
    """REAL_PG: no G port -> switch UNAVAILABLE; F never reads G tables."""

    seed = _seed()
    result = _observe(seed, observer=RuntimeObserver(URL))
    assert result.code == "DEPENDENCY_UNAVAILABLE"
    assert result.readiness is not None
    assert result.readiness.business_ready is False
    assert result.dependencies.entries == ()


@needs_pg
def test_real_pg_real_common_migration_port_stays_not_checked() -> None:
    """REAL_PG: the real COMMON port refuses here; a.migration_head NOT_CHECKED."""

    seed = _seed()
    observer = RuntimeObserver(
        URL, providers=_providers(migration_head=_real_migration_port())
    )
    result = _observe(seed, observer=observer)
    assert result.code == "OBSERVATION", result.code
    status = {e.name: e.status for e in result.dependencies.entries}
    assert status["a.migration_head"] == "NOT_CHECKED"
    assert result.refs["a.migration_head.last_admitted"] == {
        "unavailable": MIGRATION_UNAVAILABLE
    }
    assert result.readiness is not None
    assert "REQUIRED_CHECK_NOT_RUN:a.migration_head" in result.readiness.reasons


@needs_pg
def test_real_pg_real_g_module_state_and_f_config() -> None:
    """REAL_PG_REAL_G_PROVIDER: F switch and F config answered by real G."""

    on, off, absent = _seed(), _seed(switch="DISABLED"), _seed(switch=None)
    assert REAL_G.module_state(on.tenant, "F") == "ENABLED"
    assert REAL_G.module_state(off.tenant, "F") == "DISABLED"
    assert REAL_G.module_state(absent.tenant, "F") == "UNREGISTERED"
    key = F_CONFIG_KEYS[0]
    # Effective row, but G has no F schema: CONFIG_MISSING (GAP-F-G-CAT-01).
    assert REAL_G.current(on.tenant, "F", key) is None
    assert REAL_G.missing(on.tenant, "F", key) is True
    raw = REAL_G.bound(on.tenant).read("F", key)  # type: ignore[attr-defined]
    assert getattr(raw, "code", None) == "CONFIG_MISSING"
    # A G port bound to another tenant never answers.
    other = REAL_G.bound(off.tenant)
    assert GModuleState(other, off.tenant)(on.tenant, "F") is None
    assert (
        GConfigurationVersion(other, off.tenant).missing(on.tenant, "F", key) is False
    )


@needs_pg
def test_real_pg_real_d_append_refuses_f_diagnostic_and_rolls_back() -> None:
    """REAL_PG_REAL_D_PROVIDER: D 0ef4 append in the F diagnostic transaction.

    The F seat has no D-verified identity and no D DEV admission, so the real
    D appender refuses; no bytes are released and no audit row remains.
    """

    seed = _seed(actions=(DIAGNOSTIC_ACTION,))
    before = _audit_count(seed.tenant)
    observer = _observer(audit=DConsumerAuditAppender(_unverified_d()))
    result = _diagnose(seed, observer=observer)
    assert result.code == "AUDIT_UNAVAILABLE", result.code
    assert result.payload is None and result.audit_ref is None
    assert _audit_count(seed.tenant) == before
