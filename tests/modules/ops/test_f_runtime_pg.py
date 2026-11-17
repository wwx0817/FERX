"""F-M1 real PostgreSQL observation and diagnostics (F-M1-DIAG, F-M1-DENIAL).

Every test is labelled REAL_PG or SYNTHETIC in its name and docstring.

REAL_PG tests open the restricted DEV runtime role read in-process from
FERX_DEV_RUNTIME_ACCESS; the URL is never printed. Without that access they
are skipped (NOT_RUN), never PASS.

Fixture caveat (SYNTHETIC_TEST_FIXTURE): seed rows for fresh uuid4 tenants
(d_principals, d_roles, d_principal_roles, d_grants, g_module_states,
g_configurations, g_versions, l_instance_profile[_revision]) are inserted by
these tests through the restricted runtime role. They are not produced by the
D/G/L providers (not present in this base). F reads them as real rows under
FORCE RLS; that proves F's reads and refusals, not D/G/L provider behaviour.

G source (REAL_PG_REAL_G_PROVIDER, 2026-10-09 21:40): the F switch and F
configuration are answered by the verified G 11a7 author port (G's own
PostgreSQL unit of work, hash-checked by ``peer_providers``; G identity and
permission are SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION). F is registered
in G only through the F-owned ``f_module_definition`` passed as
``ConsumerCatalog(modules=...)``. G's catalog has no hook for F configuration
schemas, so real G answers CONFIG_MISSING for ``F/ops.signals`` even with an
effective row (GAP-F-G-CAT-01, owner Codex G). Without the verified G input
these tests are NOT_RUN (skip), never PASS.
"""

from __future__ import annotations

import atexit
import json
import os
import pathlib
import subprocess
import sys
import uuid
from dataclasses import dataclass

import psycopg
import pytest
from psycopg.types.json import Jsonb

from ferx.modules.ops.consumer_bridge import (
    GConfigurationVersion,
    GModuleState,
    f_module_definition,
)
from ferx.modules.ops.d_consumer import DConsumerAuditAppender, d_shape_problems
from ferx.modules.ops.runtime_observe import (
    AUDIT_RESULT,
    D_AUDIT_RESULTS,
    DIAGNOSTIC_ACTION,
    RESOURCE_TYPE,
    TELEMETRY_ACTION,
    PgDAuditAppender,
    Providers,
    RuntimeObserver,
    audit_event,
    canonical_digest,
    diagnose_runtime,
    observe_runtime,
)
from ferx.modules.ops.service import TrustedContext
from tests.modules.ops import peer_providers as peers

FIXTURE = "SYNTHETIC_TEST_FIXTURE"
# D create_ref pattern is ^[a-z][a-z0-9_.:-]*$ (real D repository re-save).
FIXTURE_REF = FIXTURE.lower()
CLOCK = "2026-10-09T03:00:00Z"
BASE_REASONS = {
    "REQUIRED_CHECK_NOT_RUN:d.identity_verifier",
    "REQUIRED_CHECK_NOT_RUN:a.migration_head",
    "REQUIRED_CHECK_NOT_RUN:c.claim_cycle",
}


def _url() -> str | None:
    path = os.environ.get("FERX_DEV_RUNTIME_ACCESS")
    if not path or not pathlib.Path(path).is_file():
        return None
    value = json.loads(pathlib.Path(path).read_text()).get("database_url")
    return value if isinstance(value, str) and value else None


URL = _url()
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _conn() -> psycopg.Connection[tuple[object, ...]]:
    assert URL is not None
    url = URL.replace("postgresql+psycopg://", "postgresql://", 1)
    return psycopg.connect(url, connect_timeout=5)


class _RealG:
    """REAL_PG_REAL_G_PROVIDER: one verified G 11a7 bound port per tenant."""

    def __init__(self) -> None:
        self._ports: dict[str, object] = {}
        self._engines: list[object] = []

    def bound(self, tenant: str) -> object:
        if tenant not in self._ports:
            assert URL is not None
            types = peers.submodule("G", "types")
            if types is None:
                pytest.skip("NOT_RUN: verified G 11a7 input unavailable")
            definition = types.ModuleDefinition.model_validate(f_module_definition())
            made = peers.real_g_port(
                URL, tenant, str(uuid.uuid4()), modules=(definition,)
            )
            if made is None:
                pytest.skip("NOT_RUN: verified G 11a7 input unavailable")
            self._ports[tenant], engine = made
            self._engines.append(engine)
        return self._ports[tenant]

    def module_state(self, tenant: str, module: str) -> str | None:
        return GModuleState(self.bound(tenant), tenant)(tenant, module)

    def current(self, tenant: str, module: str, key: str) -> dict[str, object] | None:
        return GConfigurationVersion(self.bound(tenant), tenant).current(
            tenant, module, key
        )

    def missing(self, tenant: str, module: str, key: str) -> bool:
        return GConfigurationVersion(self.bound(tenant), tenant).missing(
            tenant, module, key
        )

    def close(self) -> None:
        for engine in self._engines:
            engine.dispose()  # type: ignore[attr-defined]


REAL_G = _RealG()
atexit.register(REAL_G.close)


def _providers(**kw: object) -> Providers:
    base: dict[str, object] = {
        "g_module_state": REAL_G.module_state,
        "g_configuration": REAL_G,
    }
    base.update(kw)
    return Providers(**base)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Seeded:
    tenant: str
    principal: str


def _seed(
    *,
    switch: str | None = "ENABLED",
    config: str | None = "EFFECTIVE",
    profile_f: str | None = "SELECTED",
    actions: tuple[str, ...] = (TELEMETRY_ACTION,),
    revoked: bool = False,
    stale_grant: bool = False,
    values_ref: dict[str, object] | None = None,
) -> Seeded:
    """SYNTHETIC_TEST_FIXTURE rows for one fresh tenant, via the runtime role."""

    tenant = str(uuid.uuid4())
    principal = str(uuid.uuid4())
    role = str(uuid.uuid4())
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (tenant,))
        cur.execute(
            "INSERT INTO public.d_principals (tenant_id, principal_id, create_ref, "
            "kind, issuer, subject, department_scope, revision, identity_revision, "
            "policy_revision, revoked) VALUES (%s, %s, %s, 'USER', NULL, NULL, "
            "'[]'::jsonb, 1, 1, 1, %s)",
            (tenant, principal, f"{FIXTURE_REF}:{principal}", revoked),
        )
        cur.execute(
            "INSERT INTO public.d_roles (tenant_id, role_id, create_ref, revision, "
            "revoked) VALUES (%s, %s, %s, 1, false)",
            (tenant, role, f"{FIXTURE_REF}:{role}"),
        )
        cur.execute(
            "INSERT INTO public.d_principal_roles (tenant_id, principal_id, role_id) "
            "VALUES (%s, %s, %s)",
            (tenant, principal, role),
        )
        for action in actions:
            grant = {
                "principal_id": principal,
                "vocabulary_revision": 1,
                "tenant_id": tenant,
                "department_id": None,
                "resource_ref": {"object_type": RESOURCE_TYPE, "object_id": tenant},
                "action": action,
                "fields": ["runtime_status"],
                "identity_revision": 1,
                "policy_revision": 2 if stale_grant else 1,
                "resource_revision": 1,
            }
            cur.execute(
                "INSERT INTO public.d_grants (tenant_id, grant_id, role_id, "
                "principal_id, payload) VALUES (%s, %s, %s, %s, %s)",
                (tenant, str(uuid.uuid4()), role, principal, Jsonb(grant)),
            )
        if switch is not None:
            cur.execute(
                "INSERT INTO public.g_module_states (tenant_id, module_id, state, "
                "revision, manifest_version) VALUES (%s, 'F', %s, 1, %s)",
                (tenant, switch, "f-m1-synthetic-fixture"),
            )
        if config is not None:
            config_id = str(uuid.uuid4())
            version_id = str(uuid.uuid4())
            reference = values_ref or {
                "values_ref": str(uuid.uuid4()),
                "values_revision": 1,
                "payload_digest": "a" * 64,
            }
            cur.execute(
                "INSERT INTO public.g_configurations (tenant_id, config_id, "
                "module_id, config_key, revision, next_version_no, "
                "effective_version_id) VALUES (%s, %s, 'F', 'ops.signals', 1, 2, "
                "NULL)",
                (tenant, config_id),
            )
            cur.execute(
                "INSERT INTO public.g_versions (tenant_id, config_id, version_id, "
                "version_no, schema_version, validator_version, reference, "
                "values_ref, values_revision, payload_digest) VALUES "
                "(%s, %s, %s, 1, %s, %s, %s, %s, %s, %s)",
                (
                    tenant,
                    config_id,
                    version_id,
                    "f.ops.signals.m1-proposed",
                    "g.schema.subset.v1-proposed",
                    Jsonb(reference),
                    reference["values_ref"],
                    reference["values_revision"],
                    reference["payload_digest"],
                ),
            )
            if config == "EFFECTIVE":
                cur.execute(
                    "UPDATE public.g_configurations SET effective_version_id = %s "
                    "WHERE config_id = %s",
                    (version_id, config_id),
                )
        if profile_f is not None:
            _seed_profile(cur, tenant, profile_f)
    return Seeded(tenant, principal)


def _seed_profile(cur: psycopg.Cursor[tuple[object, ...]], tenant: str, f: str) -> None:
    profile = str(uuid.uuid4())
    selection = {
        m: ("SELECTED" if m in "DGL" else "NOT_SELECTED") for m in "ABCDEFGHIJKL"
    }
    selection["F"] = f
    body = {
        "tenant_id": tenant,
        "profile_id": profile,
        "revision": 1,
        "deployment_class": "SYNTHETIC_DEV",
        "data_origin": "SYNTHETIC",
        "display_name": FIXTURE,
        "mode": "AGENT_PLACEHOLDER",
        "module_selection": selection,
        "responsibility_routes": [],
        "term_examples": [],
    }
    sha = "b" * 64
    cur.execute(
        "INSERT INTO public.l_instance_profile_revision (tenant_id, profile_id, "
        "revision, deployment_class, data_origin, display_name, mode, module_a, "
        "module_b, module_c, module_d, module_e, module_f, module_g, module_h, "
        "module_i, module_j, module_k, module_l, effective_enablement, "
        "payload_hash, canonical_sha256, canonical_body, committed_at) VALUES "
        "(%s, %s, 1, 'SYNTHETIC_DEV', 'SYNTHETIC', %s, 'AGENT_PLACEHOLDER', "
        + ", ".join(["%s"] * 12)
        + ", 'NOT_EVALUATED', %s, %s, %s, now())",
        (
            tenant,
            profile,
            FIXTURE,
            *[selection[m] for m in "ABCDEFGHIJKL"],
            "c" * 64,
            sha,
            Jsonb(body),
        ),
    )
    cur.execute(
        "INSERT INTO public.l_instance_profile (tenant_id, profile_id, revision, "
        "canonical_sha256) VALUES (%s, %s, 1, %s)",
        (tenant, profile, sha),
    )


def _ctx(seed: Seeded, **flags: object) -> TrustedContext:
    return TrustedContext(seed.tenant, seed.principal, **flags)  # type: ignore[arg-type]


def _observer(**kw: object) -> RuntimeObserver:
    return RuntimeObserver(URL, providers=_providers(), **kw)  # type: ignore[arg-type]


def _audit_count(tenant: str) -> int:
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (tenant,))
        cur.execute(
            "SELECT count(*) FROM public.d_audit_events WHERE action = %s",
            (DIAGNOSTIC_ACTION,),
        )
        row = cur.fetchone()
    assert row is not None
    return int(row[0])  # type: ignore[call-overload]


def _observe(seed: Seeded, ctx: TrustedContext | None = None, **kw: object):
    args: dict[str, object] = {
        "tenant_claim": None,
        "scope_kind": "ENTERPRISE",
        "checked_at": CLOCK,
        "observer": _observer(),
    }
    args.update(kw)
    return observe_runtime(ctx or _ctx(seed), **args)  # type: ignore[arg-type]


def _diagnose(seed: Seeded, ctx: TrustedContext | None = None, **kw: object):
    args: dict[str, object] = {
        "tenant_claim": None,
        "scope_kind": "ENTERPRISE",
        "detail": "synthetic probe ok",
        "redaction_proven": True,
        "checked_at": CLOCK,
        "observer": _observer(),
    }
    args.update(kw)
    return diagnose_runtime(ctx or _ctx(seed), **args)  # type: ignore[arg-type]


# ---------------------------------------------------------------- REAL_PG


@needs_pg
def test_real_pg_f_m1_diag_observation_separates_live_from_ready() -> None:
    """REAL_PG_REAL_G_PROVIDER: G switch/config, D rows, L, 0003 observed.

    Real G has no F configuration schema (GAP-F-G-CAT-01), so g.config.F is
    CONFIG_MISSING even with an effective row; F does not read G tables.
    """

    seed = _seed()
    result = _observe(seed)
    assert result.code == "OBSERVATION"
    assert result.observed_from == "REAL_PG_RESTRICTED_RUNTIME"
    assert result.liveness is not None and result.liveness.alive is True
    assert result.liveness.business_ready_included is False
    assert result.readiness is not None
    assert result.readiness.business_ready is False
    assert set(result.readiness.reasons) == BASE_REASONS | {"CONFIG_MISSING:g.config.F"}
    status = {e.name: e.status for e in result.dependencies.entries}
    assert status["g.module_switch.F"] == "UP"
    assert status["g.config.F"] == "UNAVAILABLE"
    assert status["l.instance_profile"] == "UP"
    assert status["d.audit_append"] == "UP"
    assert status["migration.0003_relations"] == "UP"
    assert status["a.migration_head"] == "NOT_CHECKED"
    assert status["c.claim_cycle"] == "NOT_CHECKED"
    assert status["customer_network"] == "NOT_CHECKED"
    refs = result.refs
    assert refs["l.instance_profile"] == {
        "revision": 1,
        "canonical_sha256": "b" * 64,
        "module_f": "SELECTED",
    }
    assert refs["g.config.F"] == []
    assert refs["g.module_switch.F"] == {"state": "ENABLED", "source": "G_MODULE_STATE"}
    assert "a.migration_head.last_admitted" not in refs
    assert refs["migration.0003_relations"]["missing"] == []  # type: ignore[index]


@needs_pg
def test_real_pg_f_m1_diag_missing_config_and_degraded_are_distinct() -> None:
    """REAL_PG_REAL_G_PROVIDER: no G config / no L profile / F not selected.

    G answers CONFIG_MISSING for a not-effective row too (G does not expose
    CONFIG_NOT_EFFECTIVE), so F reports CONFIG_MISSING, not DEGRADED.
    """

    bare = _observe(_seed(config=None, profile_f=None))
    assert bare.readiness is not None and bare.readiness.business_ready is False
    assert {"CONFIG_MISSING:g.config.F", "CONFIG_MISSING:l.instance_profile"} <= set(
        bare.readiness.reasons
    )
    status = {e.name: e.status for e in bare.dependencies.entries}
    assert status["g.config.F"] == "UNAVAILABLE"
    assert status["l.instance_profile"] == "UNAVAILABLE"

    degraded = _observe(_seed(config="CANDIDATE", profile_f="NOT_SELECTED"))
    assert degraded.readiness is not None
    assert {
        "CONFIG_MISSING:g.config.F",
        "DEPENDENCY_DEGRADED:l.module_selection.F",
    } <= set(degraded.readiness.reasons)
    assert "CONFIG_NOT_EFFECTIVE:g.config.F" not in degraded.readiness.reasons
    status = {e.name: e.status for e in degraded.dependencies.entries}
    assert status["g.config.F"] == "UNAVAILABLE"
    assert status["l.instance_profile"] == "DEGRADED"


@needs_pg
def test_real_pg_f_m1_denial_switch_missing_or_disabled() -> None:
    """REAL_PG_REAL_G_PROVIDER: G UNREGISTERED is UNAVAILABLE; DISABLED no data."""

    missing = _observe(_seed(switch=None))
    assert missing.code == "DEPENDENCY_UNAVAILABLE"
    assert missing.liveness is not None and missing.liveness.alive is True
    assert missing.readiness is not None
    assert missing.readiness.business_ready is False
    assert missing.dependencies.entries == ()

    off = _seed(switch="DISABLED", actions=(TELEMETRY_ACTION, DIAGNOSTIC_ACTION))
    observed = _observe(off)
    assert observed.code == "MODULE_DISABLED"
    assert observed.liveness is None and observed.refs == {}
    diag = _diagnose(off)
    assert diag.code == "MODULE_DISABLED" and diag.payload is None


@needs_pg
def test_real_pg_f_m1_denial_fake_bool_and_wrong_grants() -> None:
    """REAL_PG: caller bools, string 'True', stale/other-action grants refused."""

    no_grant = _seed(actions=())
    for flags in (
        {
            "platform_context": True,
            "telemetry_permitted": True,
            "diagnostic_permitted": True,
            "maintenance_permitted": True,
        },
        {"telemetry_permitted": "True", "diagnostic_permitted": "True"},
    ):
        ctx = _ctx(no_grant, **flags)
        assert _observe(no_grant, ctx).code == "PERMISSION_DENIED"
        assert _diagnose(no_grant, ctx).payload is None
    stale = _seed(stale_grant=True)
    assert _observe(stale).code == "PERMISSION_DENIED"
    telemetry_only = _seed()
    refused = _diagnose(telemetry_only, _ctx(telemetry_only, diagnostic_permitted=True))
    assert refused.code == "PERMISSION_DENIED" and refused.payload is None
    revoked = _seed(revoked=True)
    assert _observe(revoked).code == "IDENTITY_INVALID"
    ok = _seed()
    platform = _observe(ok, _ctx(ok, platform_context=True), scope_kind="PLATFORM")
    assert platform.code == "PERMISSION_DENIED" and platform.refs == {}


@needs_pg
def test_real_pg_f_m1_denial_cross_enterprise() -> None:
    """REAL_PG: tenant claim mismatch and a foreign principal both refused."""

    a = _seed(actions=(TELEMETRY_ACTION, DIAGNOSTIC_ACTION))
    b = _seed(actions=(TELEMETRY_ACTION, DIAGNOSTIC_ACTION))
    claim = _observe(a, tenant_claim=b.tenant)
    assert claim.code == "TENANT_FORBIDDEN" and claim.refs == {}
    assert _diagnose(a, tenant_claim=b.tenant).code == "TENANT_FORBIDDEN"
    foreign = TrustedContext(a.tenant, b.principal)
    assert _observe(a, foreign).code == "PERMISSION_DENIED"
    before = _audit_count(a.tenant)
    assert _diagnose(a, foreign).payload is None
    assert _audit_count(a.tenant) == before


@needs_pg
def test_real_pg_f_m1_diag_package_is_redacted_and_audited() -> None:
    """REAL_PG: diagnostic grant -> package + same-transaction D audit row."""

    seed = _seed(actions=(DIAGNOSTIC_ACTION,))
    before = _audit_count(seed.tenant)
    result = _diagnose(seed)
    assert result.code == "PACKAGE" and result.payload is not None
    assert result.audit_ref is not None and result.session_id is None
    body = json.loads(result.payload)
    assert body["tenant_id"] == seed.tenant
    assert body["module_switch"] == "ENABLED"
    text = result.payload.decode()
    assert "postgresql" not in text and "@" not in text
    assert URL is not None and URL not in text
    assert _audit_count(seed.tenant) == before + 1
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (seed.tenant,))
        cur.execute(
            "SELECT action, payload->>'schema_version', payload->>'actor_id' "
            "FROM public.d_audit_events WHERE audit_ref = %s",
            (result.audit_ref,),
        )
        row = cur.fetchone()
    assert row == (DIAGNOSTIC_ACTION, "d.audit.v1-proposed", seed.principal)


@needs_pg
def test_real_pg_f_m1_denial_secret_and_unproven_redaction() -> None:
    """REAL_PG: secret-like detail or unproven redaction -> no bytes, no audit."""

    seed = _seed(actions=(DIAGNOSTIC_ACTION,))
    before = _audit_count(seed.tenant)
    for detail, proven in (
        ("Data-base_URL=redacted", True),
        ("pass word", True),
        ("api KEY rotated", True),
        ("plain text", "True"),
        ("plain text", False),
    ):
        result = _diagnose(seed, detail=detail, redaction_proven=proven)
        assert result.code == "DIAGNOSTIC_UNSAFE", detail
        assert result.payload is None and result.audit_ref is None
    assert _audit_count(seed.tenant) == before


class _WrongTenantAudit(PgDAuditAppender):
    """Test fault: append under another tenant; FORCE RLS rejects the row."""

    def append(self, cursor, event):  # type: ignore[no-untyped-def,override]
        return super().append(cursor, {**event, "tenant_id": str(uuid.uuid4())})


@needs_pg
def test_real_pg_f_m1_denial_missing_audit_returns_no_bytes() -> None:
    """REAL_PG: audit append rejected by PG -> AUDIT_UNAVAILABLE, rolled back."""

    seed = _seed(actions=(DIAGNOSTIC_ACTION,))
    before = _audit_count(seed.tenant)
    observer = _observer(audit=_WrongTenantAudit())
    result = _diagnose(seed, observer=observer)
    assert result.code == "AUDIT_UNAVAILABLE"
    assert result.payload is None and result.audit_ref is None
    assert _audit_count(seed.tenant) == before


@needs_pg
def test_real_pg_f_m1_diag_independent_process_product_wiring() -> None:
    """REAL_PG_REAL_G_PROVIDER: a new interpreter reads the same rows.

    Product wiring has no G port (fail-closed), so the child composes the same
    real G providers as these tests.
    """

    seed = _seed(actions=(TELEMETRY_ACTION, DIAGNOSTIC_ACTION))
    first = _diagnose(seed)
    assert first.code == "PACKAGE"
    script = (
        "import json,sys\n"
        "from ferx.modules.ops.runtime_observe import observe_runtime\n"
        "from ferx.modules.ops.service import TrustedContext\n"
        "from tests.modules.ops.test_f_runtime_pg import _observer\n"
        "r = observe_runtime(TrustedContext(sys.argv[1], sys.argv[2]),"
        " tenant_claim=None, scope_kind='ENTERPRISE', checked_at=sys.argv[3],"
        " observer=_observer())\n"
        "print(json.dumps({'code': r.code, 'ready': r.readiness.business_ready,"
        " 'l': r.refs.get('l.instance_profile'), 'from': r.observed_from}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, seed.tenant, seed.principal, CLOCK],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out == {
        "code": "OBSERVATION",
        "ready": False,
        "l": {"revision": 1, "canonical_sha256": "b" * 64, "module_f": "SELECTED"},
        "from": "REAL_PG_RESTRICTED_RUNTIME",
    }
    assert URL is not None and URL not in proc.stdout + proc.stderr


# ---------------------------------------------------------------- SYNTHETIC


def test_synthetic_unwired_observer_is_unavailable_not_healthy() -> None:
    """SYNTHETIC: no runtime access -> UNAVAILABLE; liveness only, not ready."""

    ctx = TrustedContext(str(uuid.uuid4()), str(uuid.uuid4()), telemetry_permitted=True)
    result = observe_runtime(
        ctx,
        tenant_claim=None,
        scope_kind="ENTERPRISE",
        checked_at=CLOCK,
        observer=RuntimeObserver(None),
    )
    assert result.code == "DEPENDENCY_UNAVAILABLE"
    assert result.liveness is not None and result.liveness.alive is True
    assert result.readiness is not None
    assert result.readiness.business_ready is False
    assert result.dependencies.entries == ()
    diag = diagnose_runtime(
        ctx,
        tenant_claim=None,
        scope_kind="ENTERPRISE",
        detail=None,
        redaction_proven=True,
        checked_at=CLOCK,
        observer=RuntimeObserver(None),
    )
    assert diag.code == "DEPENDENCY_UNAVAILABLE" and diag.payload is None


def test_synthetic_driver_failure_and_bad_input() -> None:
    """SYNTHETIC: connector failure is UNAVAILABLE; malformed context refused."""

    def boom(url: str) -> psycopg.Connection[tuple[object, ...]]:
        raise psycopg.OperationalError("synthetic")

    ctx = TrustedContext(str(uuid.uuid4()), str(uuid.uuid4()))
    broken = RuntimeObserver("postgresql://synthetic.invalid/x", connector=boom)
    result = observe_runtime(
        ctx,
        tenant_claim=None,
        scope_kind="ENTERPRISE",
        checked_at=CLOCK,
        observer=broken,
    )
    assert result.code == "DEPENDENCY_UNAVAILABLE"
    for bad_ctx, claim, scope, clock, code in (
        (None, None, "ENTERPRISE", CLOCK, "UNAUTHENTICATED"),
        (
            TrustedContext("tenant-a", "caller"),
            None,
            "ENTERPRISE",
            CLOCK,
            "UNAUTHENTICATED",
        ),
        (ctx, "", "ENTERPRISE", CLOCK, "VALIDATION_FAILED"),
        (ctx, str(uuid.uuid4()), "ENTERPRISE", CLOCK, "TENANT_FORBIDDEN"),
        (ctx, None, "GLOBAL", CLOCK, "VALIDATION_FAILED"),
        (ctx, None, "ENTERPRISE", "yesterday", "VALIDATION_FAILED"),
    ):
        refused = observe_runtime(
            bad_ctx,
            tenant_claim=claim,
            scope_kind=scope,
            checked_at=clock,
            observer=broken,
        )
        assert refused.code == code
        assert refused.liveness is None and refused.refs == {}


# ---------------------------------------------------------------- D model guard

D_SNAPSHOT = pathlib.Path(
    os.environ.get(
        "FERX_D_PROVIDER_SNAPSHOT",
        "/output/READ_ONLY_INPUTS/COMMON-da12fe1ad7b0/inputs/providers/D/src/"
        "ferx/modules/security",
    )
)
needs_d_model = pytest.mark.skipif(
    not (D_SNAPSHOT / "management.py").is_file(),
    reason="NOT_RUN: read-only D da12fe snapshot not mounted",
)


def _d_audit_record_model():  # type: ignore[no-untyped-def]
    """Load D da12fe AuditRecord from the read-only snapshot (no copy, no edit)."""

    import importlib
    import types

    name = "_ferx_d_da12fe_snapshot"
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(D_SNAPSHOT)]
        sys.modules[name] = package
    return importlib.import_module(f"{name}.management").AuditRecord


def test_synthetic_audit_result_is_in_d_enum() -> None:
    """SYNTHETIC: F's audit result stays inside D's AuditEvent.result enum."""

    assert AUDIT_RESULT in D_AUDIT_RESULTS
    event = audit_event(str(uuid.uuid4()), str(uuid.uuid4()), "a" * 64, "b" * 64)
    assert event["result"] in D_AUDIT_RESULTS


@needs_d_model
def test_synthetic_audit_event_validates_against_d_da12fe_model() -> None:
    """SYNTHETIC: a built F audit event passes D da12fe AuditRecord validation."""

    record = _d_audit_record_model()
    event = audit_event(str(uuid.uuid4()), str(uuid.uuid4()), "a" * 64, "b" * 64)
    public = {k: v for k, v in event.items() if not k.startswith("_")}
    record.model_validate(
        {
            "audit_ref": str(uuid.uuid4()),
            "event": public,
            "payload_digest": canonical_digest(public),
        }
    )


@needs_pg
@needs_d_model
def test_real_pg_f_m1_diag_audit_row_validates_against_d_da12fe_model() -> None:
    """REAL_PG: the stored d_audit_events row of a diagnostic read passes D's
    da12fe AuditRecord model (result, digest, shape)."""

    seed = _seed(actions=(DIAGNOSTIC_ACTION,))
    result = _diagnose(seed)
    assert result.code == "PACKAGE" and result.audit_ref is not None
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (seed.tenant,))
        cur.execute(
            "SELECT audit_ref::text, payload, payload_digest "
            "FROM public.d_audit_events WHERE audit_ref = %s",
            (result.audit_ref,),
        )
        row = cur.fetchone()
    assert row is not None
    audit_ref, payload, digest = row
    assert isinstance(payload, dict) and payload["result"] == "RECORDED"
    _d_audit_record_model().model_validate(
        {"audit_ref": audit_ref, "event": payload, "payload_digest": digest}
    )


class FixtureDConsumer:
    """SYNTHETIC_TEST_FIXTURE_D_CONSUMER: stands in for Codex D b39a76d
    ``BoundConsumer.append`` (local commit, NOT fixed-delivered). It inserts the
    received public event in the caller's transaction and does NOT perform D's
    principal / evidence-authority re-check. Product wiring is unchanged."""

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    def append(self, transaction: object, event: object) -> str:
        assert isinstance(transaction, psycopg.Cursor)
        assert isinstance(event, dict)
        self.events.append(dict(event))
        reference = str(uuid.uuid4())
        transaction.execute(
            "INSERT INTO public.d_audit_events (tenant_id, event_id, audit_ref, "
            "action, occurred_at, payload_digest, payload) VALUES (%s::uuid, "
            "%s::uuid, %s::uuid, %s, %s::timestamptz, %s, %s)",
            (
                event["tenant_id"],
                event["event_id"],
                reference,
                event["action"],
                event["occurred_at"],
                _d_digest(event),
                Jsonb(event),
            ),
        )
        return reference


def _d_digest(value: object) -> str:
    import hashlib

    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@needs_pg
def test_real_pg_f_d_consumer_audit_adapter_strips_helper_and_fails_closed() -> None:
    """REAL_PG: D-shaped audit adapter (b39a76d shape) on the F diagnostic path.

    The fixture D consumer receives only public D fields; a missing D port is
    AUDIT_UNAVAILABLE with no payload bytes and no audit row.
    """

    seed = _seed(actions=(DIAGNOSTIC_ACTION,))
    bound = FixtureDConsumer()
    before = _audit_count(seed.tenant)
    observer = _observer(audit=DConsumerAuditAppender(bound))
    result = _diagnose(seed, observer=observer)
    assert result.code == "PACKAGE" and result.audit_ref is not None
    assert len(bound.events) == 1
    assert not any(key.startswith("_") for key in bound.events[0])
    assert d_shape_problems(bound.events[0]) == ()
    assert _audit_count(seed.tenant) == before + 1

    missing = _observer(audit=DConsumerAuditAppender(None))
    refused = _diagnose(seed, observer=missing)
    assert refused.code == "AUDIT_UNAVAILABLE"
    assert refused.payload is None and refused.audit_ref is None
    assert _audit_count(seed.tenant) == before + 1
