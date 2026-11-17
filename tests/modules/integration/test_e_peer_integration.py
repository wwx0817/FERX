"""E over the verified D 0ef4fc88 / G 11a7b923 / COMMON 9b9c042c ports (20:30).

Labels (every test carries exactly one):
- REAL_PROVIDER_OFFLINE: the exact peer author bytes (hash-checked loader,
  ``peer_providers``) are executed without a database.
- REAL_PG_REAL_G_PROVIDER: G 11a7 ``ConfigurationVersionPort`` with G's own
  PostgreSQL unit of work over the restricted DEV runtime role. G identity and
  permission are SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION, so G answers
  stay runtime_authorization=False.
- REAL_PG_REAL_D_PROVIDER: D 0ef4 ``BoundConsumer.append`` inside the E write
  transaction over the real DEV database.
- REAL_PG: real DEV database, no G port injected.
Missing inputs or DEV access are NOT_RUN (skip), never PASS. E has no D DEV
admission (GAP-E-D-ADMIT-01, owner Codex D/COMMON), so no real D ALLOW and no
real D append can succeed here; those paths are shown fail-closed only.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from ferx.modules.integration.a_objects import (
    A_OBJECT_PREFIX,
    A_OK,
    A_REF_INVALID,
    A_UNAVAILABLE,
    a_revision,
)
from ferx.modules.integration.consumer_bridge import (
    CONNECTOR_SCHEMA_VERSION,
    CommonAssetRevisionPort,
    EConnectorResolver,
    GConfigurationVersion,
    GModuleState,
    connector_config_key,
    connector_schema,
    connector_schemas,
    g_connector_revision,
)
from ferx.modules.integration.d_consumer import DConsumerAuditAppender
from ferx.modules.integration.runtime_pg import (
    ExplicitSyntheticAdapter,
    RuntimeStore,
    read_runtime,
    write_runtime,
)
from tests.modules.integration import peer_providers as peers
from tests.modules.integration.test_e_runtime_pg import (
    REAL_G,
    URL,
    _audits,
    _seed,
    _store,
)

needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _peer(key: str, name: str):  # type: ignore[no-untyped-def]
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


# ---------------------------------------------------------------- offline


def test_real_provider_offline_connector_resolver_is_a_d_binding() -> None:
    """REAL_PROVIDER_OFFLINE: EConnectorResolver output validates as D binding."""

    consumer = _peer("D", "consumer_ports")
    tenant, connector = str(uuid.uuid4()), str(uuid.uuid4())
    ref = f"integration.connector/{connector}"
    raw = EConnectorResolver(lambda _t, _c: 3).resolve_reference(tenant, None, ref)
    binding = consumer.ConsumerResourceBinding.model_validate(raw)
    assert binding.resource_ref == ref
    assert binding.resource.object_type == "integration.connector"
    assert str(binding.resource.object_id) == connector
    assert binding.resource_revision == 3

    def broken(_t: str, _c: str) -> object:
        raise RuntimeError("G down")

    for resolver, value in (
        (EConnectorResolver(broken), ref),
        (EConnectorResolver(lambda _t, _c: None), ref),
        (EConnectorResolver(lambda _t, _c: 0), ref),
        (EConnectorResolver(lambda _t, _c: 1), "integration.connector/not-a-uuid"),
        (EConnectorResolver(lambda _t, _c: 1), f"l.instance_profile:{tenant}"),
    ):
        assert resolver.resolve_reference(tenant, None, value) is None


def test_real_provider_offline_connector_catalog_accepted_by_real_g() -> None:
    """REAL_PROVIDER_OFFLINE: E connector schemas through the G 11a7 catalog."""

    catalog = _peer("G", "consumer_catalog")
    connectors = [str(uuid.uuid4()) for _ in range(3)]
    built = catalog.ConsumerCatalog(connector_schemas=connector_schemas(connectors))
    for connector in connectors:
        assert (
            built.schema("E", connector_config_key(connector), CONNECTOR_SCHEMA_VERSION)
            is not None
        )
    with pytest.raises(ValueError):
        connector_schema("not-a-uuid")
    with pytest.raises(ValueError):
        connector_schemas(str(uuid.uuid4()) for _ in range(201))
    props = connector_schema(connectors[0])["document"]["properties"]  # type: ignore[index]
    assert not any("secret" in k or "credential" in k for k in props)
    # G refuses a credential field in a connector schema (secret classification).
    leaky = connector_schema(connectors[0])
    leaky["document"]["properties"]["credential_ref"] = {  # type: ignore[index]
        "type": "string",
        "maxLength": 128,
    }
    leaky["nonsecret_fields"] = (*leaky["nonsecret_fields"], "credential_ref")  # type: ignore[misc]
    with pytest.raises(ValueError):
        catalog.ConsumerCatalog(connector_schemas={uuid.UUID(connectors[0]): leaky})


def test_real_provider_offline_common_asset_bridge_fails_closed() -> None:
    """REAL_PROVIDER_OFFLINE: COMMON 9b9c BoundAssetReferences behind E.

    The real COMMON resolve with an unverified real D binding raises
    RuntimeUnavailable; E maps it to A_DEPENDENCY_UNAVAILABLE. A real COMMON
    AssetReference (SYNTHETIC holder) maps to the exact A revision.
    """

    common = _peer("COMMON", "")
    tenant, asset = str(uuid.uuid4()), str(uuid.uuid4())
    ref = A_OBJECT_PREFIX + asset
    real = common.BoundAssetReferences(
        SimpleNamespace(), _unverified_d(), SimpleNamespace()
    )
    port = CommonAssetRevisionPort(real)
    assert port.available()
    assert port.resolve(tenant, str(uuid.uuid4()), ref).code == A_UNAVAILABLE

    found = common.AssetReference(
        object_ref=asset,
        tenant_id=uuid.UUID(tenant),
        asset_id=uuid.UUID(asset),
        revision=2,
    )
    holder = SimpleNamespace(resolve=lambda *_a, **_k: found)
    got = CommonAssetRevisionPort(holder).resolve(tenant, str(uuid.uuid4()), ref)
    assert (got.code, got.revision) == (A_OK, a_revision(2))
    other = SimpleNamespace(resolve=lambda *_a, **_k: found)
    assert (
        CommonAssetRevisionPort(other).resolve(str(uuid.uuid4()), "p", ref).code
        == A_UNAVAILABLE
    )
    assert CommonAssetRevisionPort(holder).resolve(tenant, "p", asset).code == (
        A_REF_INVALID
    )
    assert CommonAssetRevisionPort(None).resolve(tenant, "p", ref).code == (
        A_UNAVAILABLE
    )


def test_real_provider_offline_g_shapes_and_unverified_d_decision() -> None:
    """REAL_PROVIDER_OFFLINE: G Result/Error objects and an unverified D decide."""

    types = _peer("G", "types")
    tenant = str(uuid.uuid4())
    err = types.Error(
        operation="read_configuration",
        code="CONFIG_MISSING",
        status=404,
        reason="x",
        trace_id=uuid.uuid4(),
    )
    port = SimpleNamespace(module_state=lambda _m: err, read=lambda *_a: err)
    assert GModuleState(port, tenant)(tenant, "E") is None
    config = GConfigurationVersion(port, tenant)
    assert config.current(tenant, "E", "connector.x") is None
    assert config.missing(tenant, "E", "connector.x") is True
    assert config.missing(str(uuid.uuid4()), "E", "connector.x") is False
    assert g_connector_revision(config)(tenant, str(uuid.uuid4())) is None

    bound = _unverified_d()
    decision = bound.decide(
        "e.connector.write",
        f"integration.connector/{uuid.uuid4()}",
        ("connector_record",),
    )
    assert decision.decision != "ALLOW"
    assert decision.runtime_authorization is False


def test_real_pg_runtime_without_g_ports_refuses_before_send() -> None:
    """REAL_PG: a RuntimeStore without G ports refuses; no G table read, no send."""

    if URL is None:
        pytest.skip("NOT_RUN: no DEV runtime access")
    w = _seed()
    adapter = ExplicitSyntheticAdapter()
    for store, detail in (
        (RuntimeStore(URL), "G_SWITCH_NOT_WIRED"),
        (
            RuntimeStore(URL, g_module_state=REAL_G.module_state),
            "G_CONFIG_NOT_WIRED",
        ),
    ):
        result = write_runtime(w.trusted, w.intent(), adapter, store=store)
        assert (result.code, result.detail) == ("DEPENDENCY_UNAVAILABLE", detail)
    assert adapter.sends == []


# ---------------------------------------------------------------- REAL_PG


@needs_pg
def test_real_pg_real_g_module_state_and_connector_config() -> None:
    """REAL_PG_REAL_G_PROVIDER: E switch and connector config come from G."""

    on, off, absent, bare = (
        _seed(),
        _seed(switch="DISABLED"),
        _seed(switch=None),
        _seed(configured=False),
    )
    assert REAL_G.module_state(on.tenant, "E") == "ENABLED"
    assert REAL_G.module_state(off.tenant, "E") == "DISABLED"
    assert REAL_G.module_state(absent.tenant, "E") == "UNREGISTERED"
    key = connector_config_key(on.connector)
    current = REAL_G.current(on.tenant, "E", key)
    assert current is not None and current["configuration_revision"] == 1
    assert current["schema_version"] == CONNECTOR_SCHEMA_VERSION
    assert (
        REAL_G.current(bare.tenant, "E", connector_config_key(bare.connector)) is None
    )
    assert REAL_G.missing(bare.tenant, "E", connector_config_key(bare.connector))

    revision = g_connector_revision(_TenantConfig())
    consumer = _peer("D", "consumer_ports")
    raw = EConnectorResolver(revision).resolve_reference(
        on.tenant, None, f"integration.connector/{on.connector}"
    )
    assert consumer.ConsumerResourceBinding.model_validate(raw).resource_revision == 1

    adapter = ExplicitSyntheticAdapter()
    for w, code in (
        (off, "MODULE_DISABLED"),
        (absent, "DEPENDENCY_UNAVAILABLE"),
        (bare, "CONFIG_MISSING"),
    ):
        result = write_runtime(w.trusted, w.intent(), adapter, store=_store())
        assert result.code == code, (result.code, result.detail)
        got = read_runtime(
            w.trusted,
            connector_id=w.connector,
            object_ref=w.object_ref,
            credential_ref=f"d:{w.tenant}:conn_ref_1",
            adapter=adapter,
            store=_store(),
        )
        assert got.code == code, (got.code, got.detail)
    assert adapter.sends == []


class _TenantConfig(GConfigurationVersion):
    """Routes ``current`` to the per-tenant real G port (REAL_PG fixture)."""

    def __init__(self) -> None:
        super().__init__(None)

    def current(
        self, tenant_id: str, module_id: str, config_key: str
    ) -> dict[str, object] | None:
        return REAL_G.current(tenant_id, module_id, config_key)


@needs_pg
def test_real_pg_real_g_cross_tenant_port_is_unavailable() -> None:
    """REAL_PG_REAL_G_PROVIDER: a G port bound to another tenant never answers."""

    w, other = _seed(), _seed()
    assert REAL_G.module_state(other.tenant, "E") == "ENABLED"
    bound = REAL_G._bound(other.tenant)
    assert GModuleState(bound, other.tenant)(w.tenant, "E") is None
    config = GConfigurationVersion(bound, other.tenant)
    key = connector_config_key(w.connector)
    assert config.current(w.tenant, "E", key) is None
    assert config.missing(w.tenant, "E", key) is False


@needs_pg
def test_real_pg_real_d_append_refuses_e_task_sends_nothing() -> None:
    """REAL_PG_REAL_D_PROVIDER: D 0ef4 append in the E write transaction.

    The E seat has no D-verified identity and no D DEV admission, so the real
    D appender raises on the attempt event: nothing is sent, no audit row.
    """

    w = _seed()
    adapter = ExplicitSyntheticAdapter()
    store = _store(audit=DConsumerAuditAppender(_unverified_d()))
    result = write_runtime(w.trusted, w.intent(), adapter, store=store)
    assert result.code == "AUDIT_UNAVAILABLE", (result.code, result.detail)
    assert adapter.sends == []
    assert _audits(w) == []  # no e.write attempt/outcome row (seed row excluded)
