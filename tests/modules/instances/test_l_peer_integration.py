"""L over the verified D 0ef4fc88 / G 11a7b923 author ports (20:30 inputs).

Labels (every test carries exactly one):
- REAL_PROVIDER_OFFLINE: the exact D/G author bytes (hash-checked loader,
  ``peer_providers``) are executed without a database.
- REAL_PG_REAL_G_PROVIDER: G 11a7 ``ConfigurationVersionPort`` composed with G's
  own PostgreSQL unit of work over the restricted DEV runtime role. G identity
  and permission are SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION (no D-verified
  identity exists for the L task), so G answers stay runtime_authorization=False.
- REAL_PG_REAL_D_PROVIDER: D 0ef4 ``BoundConsumer.append`` inside the L
  transaction over the real DEV database.
- SYNTHETIC: structural doubles only.
Missing inputs or DEV access are NOT_RUN (skip), never PASS. L COMMITTED (0004)
is untouched and stays NOT_RUN.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from ferx.modules.instances.consumer_bridge import (
    D_DECISION_SOURCE,
    G_MODULE_STATE_UNAVAILABLE,
    L_PROFILE_FIELDS,
    PROFILE_OBJECT_TYPE,
    DConsumerPermissionAdapterV2,
    GConfigurationVersion,
    GModuleState,
    GSwitchedRuntimePublishStore,
    LProfileResolver,
)
from ferx.modules.instances.d_consumer import DConsumerAuditAppender
from ferx.modules.instances.provider_ports import PgLValuesSource
from ferx.modules.instances.runtime_publish import (
    PUBLISH_ACTION,
    PermissionDecision,
    get_profile_runtime,
)
from tests.modules.instances import peer_providers as peers
from tests.modules.instances.current_providers import TASK as _CURRENT_TASK
from tests.modules.instances.test_l_runtime_pg import (
    URL,
    FixturePermission,
    _count,
    _ctx,
    _publish,
    _seed,
    draft_a,
)

TASK = _CURRENT_TASK  # M2: admitted task (FERX_TASK_ID), not M1
FIELDS = L_PROFILE_FIELDS


def _d(name: str):  # type: ignore[no-untyped-def]
    module = peers.submodule("D", name)
    if module is None:
        pytest.skip("NOT_RUN: verified D 0ef4 input unavailable")
    return module


def _g(name: str):  # type: ignore[no-untyped-def]
    module = peers.submodule("G", name)
    if module is None:
        pytest.skip("NOT_RUN: verified G 11a7 input unavailable")
    return module


needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _real_g(tenant: str, principal: str):  # type: ignore[no-untyped-def]
    assert URL is not None
    made = peers.real_g_port(URL, tenant, principal)
    if made is None:
        pytest.skip("NOT_RUN: verified G 11a7 input unavailable")
    return made


def _decision(runtime: bool, tenant: str, principal: str, **over: object):  # type: ignore[no-untyped-def]
    consumer = _d("consumer_ports")
    values: dict[str, object] = {
        "decision": "ALLOW",
        "runtime_authorization": runtime,
        "authorization_scope": "RESTRICTED_DEV" if runtime else "NONE",
        "authorized_task_id": TASK if runtime else None,
        "action": PUBLISH_ACTION,
        "resource_ref": f"l.instance_profile:{tenant}",
        "tenant_id": uuid.UUID(tenant),
        "principal_id": uuid.UUID(principal),
        "allowed_fields": FIELDS,
        "identity_revision": 1,
        "policy_revision": 1,
        "resource_revision": 1,
        "vocabulary_revision": 1,
    }
    values.update(over)
    return consumer.ConsumerDecision(**values)


class _Bound:
    """SYNTHETIC: hands a real D ConsumerDecision back to the adapter."""

    def __init__(self, result: object) -> None:
        self.result = result
        self.calls: list[tuple[object, ...]] = []

    def decide(self, *args: object, **kwargs: object) -> object:
        self.calls.append((*args, kwargs))
        return self.result


# ---------------------------------------------------------------- offline


def test_real_provider_offline_v2_accepts_only_admitted_dev_allow_shape() -> None:
    """REAL_PROVIDER_OFFLINE: D 0ef4 ConsumerDecision objects through V2."""

    tenant, principal = str(uuid.uuid4()), str(uuid.uuid4())
    ref = f"l.instance_profile:{tenant}"
    dev = _decision(True, tenant, principal)
    adapter = DConsumerPermissionAdapterV2(
        _Bound(dev), FIELDS, require_runtime=True, expected_task_id=TASK
    )
    got = adapter.decide(tenant, principal, PUBLISH_ACTION, ref)
    assert got == PermissionDecision(
        "ALLOW", tenant, principal, PUBLISH_ACTION, 1, 1, D_DECISION_SOURCE
    )
    wrong_task = _decision(True, tenant, principal, authorized_task_id="P1-E-M1-01")
    offline = _decision(False, tenant, principal)
    narrow = _decision(True, tenant, principal, allowed_fields=())
    other_ref = _decision(True, tenant, principal, resource_ref="l.instance_profile:x")
    for result in (wrong_task, offline, narrow, other_ref):
        assert (
            DConsumerPermissionAdapterV2(
                _Bound(result), FIELDS, require_runtime=True, expected_task_id=TASK
            ).decide(tenant, principal, PUBLISH_ACTION, ref)
            is None
        )
    consumer = _d("consumer_ports")
    for closed in ("DENY", "UNAVAILABLE"):
        result = consumer.ConsumerDecision(
            decision=closed, action=PUBLISH_ACTION, resource_ref=ref
        )
        assert (
            DConsumerPermissionAdapterV2(
                _Bound(result), FIELDS, require_runtime=True, expected_task_id=TASK
            ).decide(tenant, principal, PUBLISH_ACTION, ref)
            is None
        )
    # Offline composition accepts only the NONE shape, never a runtime ALLOW.
    off = DConsumerPermissionAdapterV2(
        _Bound(offline), FIELDS, require_runtime=False, expected_task_id=None
    )
    assert isinstance(
        off.decide(tenant, principal, PUBLISH_ACTION, ref), PermissionDecision
    )
    assert (
        DConsumerPermissionAdapterV2(
            _Bound(dev), FIELDS, require_runtime=False, expected_task_id=None
        ).decide(tenant, principal, PUBLISH_ACTION, ref)
        is None
    )
    # A runtime adapter without a task binding is unavailable.
    assert not DConsumerPermissionAdapterV2(
        _Bound(dev), FIELDS, require_runtime=True, expected_task_id=None
    ).available()
    # D's own model refuses a runtime flag without RESTRICTED_DEV/task.
    with pytest.raises(ValueError):
        _decision(True, tenant, principal, authorization_scope="NONE")


def test_real_provider_offline_unverified_d_identity_never_allows() -> None:
    """REAL_PROVIDER_OFFLINE: real D BoundConsumer without verified identity.

    decide() is closed and append() raises, so L maps both to refusals. This is
    the state of the L seat today: D 0ef4 DEV admission lists only the D, G and
    COMMON tasks (GAP-L-D-ADMIT-01, owner Codex D/COMMON).
    """

    consumer = _d("consumer_ports")
    application = _d("application")
    tenant, principal = str(uuid.uuid4()), str(uuid.uuid4())
    resolver = LProfileResolver(lambda _tenant: None)
    bound = consumer.ConsumerPorts(application.SecurityApplication(), resolver).bind(
        {
            "authentication_material": "synthetic-unverified-material",
            "issuer_audience_policy_ref": "synthetic.test.issuer",
        }
    )
    adapter = DConsumerPermissionAdapterV2(
        bound, FIELDS, require_runtime=True, expected_task_id=TASK
    )
    assert adapter.available()
    assert (
        adapter.decide(
            tenant, principal, PUBLISH_ACTION, f"l.instance_profile:{tenant}"
        )
        is None
    )
    with pytest.raises(Exception):  # noqa: B017 -- any D refusal is closed
        bound.append(object(), {"tenant_id": tenant})


def test_real_provider_offline_profile_resolver_is_a_d_binding() -> None:
    """REAL_PROVIDER_OFFLINE: LProfileResolver output validates as D binding."""

    consumer = _d("consumer_ports")
    tenant = str(uuid.uuid4())
    ref = f"l.instance_profile:{tenant}"
    first = LProfileResolver(lambda _t: None).resolve_reference(tenant, None, ref)
    later = LProfileResolver(
        lambda _t: {"values_ref": str(uuid.uuid4()), "values_revision": 4}
    ).resolve_reference(uuid.UUID(tenant), None, ref)
    for raw, revision in ((first, 1), (later, 1)):
        binding = consumer.ConsumerResourceBinding.model_validate(raw)
        assert binding.resource_ref == ref
        assert str(binding.resource.object_id) == tenant
        assert binding.resource.object_type == "instance_profile"
        assert binding.resource_revision == revision

    def broken(_t: str) -> object:
        raise RuntimeError("store down")

    assert LProfileResolver(broken).resolve_reference(tenant, None, ref) is None
    assert (
        LProfileResolver(lambda _t: None).resolve_reference(
            tenant, None, f"l.instance_profile:{uuid.uuid4()}"
        )
        is None
    )


def test_real_provider_offline_g_result_and_error_shapes() -> None:
    """REAL_PROVIDER_OFFLINE: G 11a7 Result/Error objects through the G ports."""

    types = _g("types")
    tenant = str(uuid.uuid4())
    ok = types.Result(
        operation="get_module_state",
        data={"state": "ENABLED", "registration_state": "REGISTERED"},
    )
    unreg = types.Result(
        operation="get_module_state",
        data={"state": "DISABLED", "registration_state": "UNREGISTERED"},
    )
    err = types.Error(
        operation="get_module_state",
        code="DEPENDENCY_UNAVAILABLE",
        status=503,
        reason="x",
        trace_id=uuid.uuid4(),
    )

    def port(result: object) -> object:
        return SimpleNamespace(module_state=lambda _m: result, read=lambda *_a: result)

    assert GModuleState(port(ok), tenant)(tenant, "L") == "ENABLED"
    assert GModuleState(port(unreg), tenant)(tenant, "L") == "UNREGISTERED"
    assert GModuleState(port(err), tenant)(tenant, "L") is None
    assert GModuleState(port(ok), tenant)(str(uuid.uuid4()), "L") is None
    assert (
        GConfigurationVersion(port(err)).current(tenant, "L", "instance.profile")
        is None
    )


# ---------------------------------------------------------------- REAL_PG


@needs_pg
def test_real_pg_real_g_module_state_replaces_table_read() -> None:
    """REAL_PG_REAL_G_PROVIDER: G module_state() answers for three tenants."""

    for state, expected in (
        ("ENABLED", "ENABLED"),
        ("DISABLED", "DISABLED"),
        (None, "UNREGISTERED"),
    ):
        ent = _seed(state)
        bound, engine = _real_g(ent.tenant, ent.principal)
        try:
            assert GModuleState(bound, ent.tenant)(ent.tenant, "L") == expected
        finally:
            engine.dispose()  # type: ignore[attr-defined]


@needs_pg
def test_real_pg_real_g_switch_publish_read_and_refusals() -> None:
    """REAL_PG_REAL_G_PROVIDER: the L store takes its switch only from G.

    D permission and C approval stay the existing labelled SYNTHETIC fixtures;
    the G switch, the L chain and the PG rows are real.
    """

    assert URL is not None
    ent = _seed()
    bound, engine = _real_g(ent.tenant, ent.principal)
    try:
        store = GSwitchedRuntimePublishStore(URL, GModuleState(bound, ent.tenant))
        done = _publish(ent, draft_a(ent), store=store)
        assert done.code == "PUBLISHED", (done.code, done.detail)
        read = get_profile_runtime(
            _ctx(ent), store=store, permission=FixturePermission()
        )
        assert read.code == "PROFILE" and read.profile is not None
    finally:
        engine.dispose()  # type: ignore[attr-defined]

    off = _seed("DISABLED")
    absent = _seed(None)
    for target, code, detail in (
        (off, "MODULE_DISABLED", "G_MODULE_L_DISABLED"),
        (absent, "DEPENDENCY_UNAVAILABLE", "G_MODULE_STATE_MISSING"),
    ):
        port, eng = _real_g(target.tenant, target.principal)
        try:
            result = _publish(
                target,
                draft_a(target),
                store=GSwitchedRuntimePublishStore(
                    URL, GModuleState(port, target.tenant)
                ),
            )
        finally:
            eng.dispose()  # type: ignore[attr-defined]
        assert (result.code, result.detail) == (code, detail)
        assert _count(target.tenant, "l_instance_profile_revision") == 0
        assert _count(target.tenant, "d_audit_events") == 0

    # No G port, or a G port bound to another tenant: closed, nothing written.
    lone = _seed()
    port, eng = _real_g(str(uuid.uuid4()), lone.principal)
    try:
        for store in (
            GSwitchedRuntimePublishStore(URL, None),
            GSwitchedRuntimePublishStore(URL, GModuleState(port, str(uuid.uuid4()))),
        ):
            result = _publish(lone, draft_a(lone), store=store)
            assert (result.code, result.detail) == (
                "DEPENDENCY_UNAVAILABLE",
                G_MODULE_STATE_UNAVAILABLE,
            )
    finally:
        eng.dispose()  # type: ignore[attr-defined]
    assert _count(lone.tenant, "l_instance_profile_revision") == 0


@needs_pg
def test_real_pg_real_g_configuration_read_without_config_is_closed() -> None:
    """REAL_PG_REAL_G_PROVIDER: no G L/instance.profile config -> no metadata."""

    ent = _seed()
    bound, engine = _real_g(ent.tenant, ent.principal)
    try:
        result = bound.read("L", "instance.profile")  # type: ignore[attr-defined]
        assert getattr(result, "code", None) == "CONFIG_MISSING"
        assert (
            GConfigurationVersion(bound).current(ent.tenant, "L", "instance.profile")
            is None
        )
    finally:
        engine.dispose()  # type: ignore[attr-defined]


@needs_pg
def test_real_pg_real_d_append_refuses_l_task_and_rolls_back() -> None:
    """REAL_PG_REAL_D_PROVIDER: D 0ef4 append in the L transaction refuses.

    The L seat has no D-verified identity and is not a D DEV caller, so the
    real D appender raises; the whole L publish rolls back with no L row and
    no audit row (fail-closed, not an ALLOW).
    """

    assert URL is not None
    consumer = _d("consumer_ports")
    application = _d("application")
    ent = _seed()
    bound = consumer.ConsumerPorts(application.SecurityApplication()).bind(
        {
            "authentication_material": "synthetic-unverified-material",
            "issuer_audience_policy_ref": "synthetic.test.issuer",
        }
    )
    port, engine = _real_g(ent.tenant, ent.principal)
    try:
        result = _publish(
            ent,
            draft_a(ent),
            store=GSwitchedRuntimePublishStore(URL, GModuleState(port, ent.tenant)),
            audit=DConsumerAuditAppender(bound),
        )
    finally:
        engine.dispose()  # type: ignore[attr-defined]
    assert (result.code, result.detail) == ("STORE_REJECTED", "ROLLED_BACK")
    for table in (
        "l_instance_profile",
        "l_instance_profile_revision",
        "l_publish_request",
        "d_audit_events",
    ):
        assert _count(ent.tenant, table) == 0, table


@needs_pg
def test_real_pg_profile_resolver_tracks_real_l_pointer() -> None:
    """REAL_PG_REAL_G_PROVIDER: resolver revision follows the real L pointer and
    validates as a D 0ef4 ConsumerResourceBinding."""

    assert URL is not None
    consumer = _d("consumer_ports")
    ent = _seed()
    source = PgLValuesSource(URL)
    resolver = LProfileResolver(source.current_reference)
    ref = f"l.instance_profile:{ent.tenant}"
    before = consumer.ConsumerResourceBinding.model_validate(
        resolver.resolve_reference(ent.tenant, None, ref)
    )
    assert before.resource_revision == 1
    port, engine = _real_g(ent.tenant, ent.principal)
    try:
        done = _publish(
            ent,
            draft_a(ent),
            store=GSwitchedRuntimePublishStore(URL, GModuleState(port, ent.tenant)),
        )
    finally:
        engine.dispose()  # type: ignore[attr-defined]
    assert done.code == "PUBLISHED"
    after = consumer.ConsumerResourceBinding.model_validate(
        resolver.resolve_reference(ent.tenant, None, ref)
    )
    assert done.profile is not None and done.profile.revision >= 1
    # D r2: namespace metadata revision, not the profile CAS revision.
    assert after.resource_revision == 1


def test_static_alignment_d_r2_l_vocabulary() -> None:
    """STATIC_ALIGNMENT (not a provider run): L action/object/fields equal the
    D r2 b4e83246 P1ConsumerVocabulary literals self-verified on 2026-10-09."""

    assert PUBLISH_ACTION == "l.instance_profile.publish"
    assert PROFILE_OBJECT_TYPE == "instance_profile"
    assert len(L_PROFILE_FIELDS) == 10 and L_PROFILE_FIELDS[0] == "tenant_id"
    assert L_PROFILE_FIELDS[-1] == "term_examples"
