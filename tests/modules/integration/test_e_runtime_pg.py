"""E-M1 real PostgreSQL gates, simulated write attempt and read-back.

Covers E-M1-READ / E-M1-AUTH / E-M1-FAULT / E-M1-NO-C on the runtime path.
Every test is labelled REAL_PG or SYNTHETIC in its name and docstring.

REAL_PG tests use the restricted DEV runtime role read in-process from
FERX_DEV_RUNTIME_ACCESS; the URL is never printed. Without access they are
skipped (NOT_RUN), never PASS.

G source (REAL_PG_REAL_D_G_PERMISSION, 2026-10-10 09:50): the E switch and the
connector configuration are answered by the self-verified G f35691b1
``ConfigurationVersionPort`` (G's own PostgreSQL unit of work) whose identity
is G ``DIdentityAdapter`` over D c765 and whose permission is G
``DPermissionAdapter`` over a real D ``BoundConsumer`` (``g_real_d``; replaces
the earlier SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION doubles). E no longer
reads the G tables.
Without the verified G input these tests are NOT_RUN (skip), never PASS.

Fixture caveat (SYNTHETIC_TEST_FIXTURE): for fresh uuid4 tenants these tests
insert, through the restricted runtime role, D rows (principal/role/grant and
one seed audit row), G rows (switch E, connector config + version) and C rows
(c_task, c_operation, c_approval, c_claim). The C rows are NOT C-issued
proofs: the C issue/claim provider is not in this base. They exist so E's
read-only fence can be exercised against real rows, including wrong and
expired variants. E never writes, claims or consumes C rows.
The only adapter is ExplicitSyntheticAdapter (in-memory, SYNTHETIC); no
customer ERP/MES/WMS and no external network is touched.
"""

from __future__ import annotations

import atexit
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.types.json import Jsonb

from ferx.modules.integration.a_objects import (
    A_DENIED,
    A_NOT_VISIBLE,
    A_REF_INVALID,
    AObjectRevisionPort,
    a_object_ref,
)
from ferx.modules.integration.c_gateway import apply_c_transition
from ferx.modules.integration.consumer_bridge import (
    CONNECTOR_SCHEMA_VERSION,
    G_VALIDATOR,
    GConfigurationVersion,
    GModuleState,
    connector_schemas,
)
from ferx.modules.integration.d_consumer import DConsumerAuditAppender, d_shape_problems
from ferx.modules.integration.runtime_pg import (
    HOLDER_ID,
    READ_ACTION,
    RECONCILE_ACTION,
    RESOURCE_TYPE,
    WRITE_ACTION,
    CProof,
    ExplicitSyntheticAdapter,
    PgDAuditAppender,
    RuntimeStore,
    WriteIntent,
    dry_run_runtime,
    payload_digest,
    read_runtime,
    reconcile_runtime,
    target_ref,
    write_runtime,
)
from ferx.modules.integration.s1 import SyntheticRecord, TrustedContext
from tests.modules.integration.g_real_d import real_g_d

FIXTURE = "SYNTHETIC_TEST_FIXTURE"
# D c765 reference pattern ^[a-z][a-z0-9_.:-]*$ (D repository reads these rows).
FIXTURE_REF = FIXTURE.lower()
FIELDS = (("quantity", "5"), ("status", "planned"))
ALL_ACTIONS = (READ_ACTION, WRITE_ACTION, RECONCILE_ACTION)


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
    return psycopg.connect(
        URL.replace("postgresql+psycopg://", "postgresql://", 1), connect_timeout=5
    )


_CONNECTORS: dict[str, str] = {}


class _RealG:
    """REAL_PG_REAL_D_G_PERMISSION: one G f356 port per tenant, real D permission."""

    def __init__(self) -> None:
        self._ports: dict[str, object] = {}
        self._engines: list[object] = []

    def _bound(self, tenant: str) -> object:
        if tenant not in self._ports:
            assert URL is not None
            known = [_CONNECTORS[tenant]] if tenant in _CONNECTORS else []
            made = real_g_d(
                URL,
                tenant,
                str(uuid.uuid4()),
                connector_schemas=connector_schemas(known),
            )
            if made is None:
                pytest.skip(
                    "NOT_RUN: self-verified G f356/D c765 or G admission unavailable"
                )
            self._ports[tenant] = made.port
            self._engines.append(made)
        return self._ports[tenant]

    def module_state(self, tenant: str, module: str) -> str | None:
        return GModuleState(self._bound(tenant), tenant)(tenant, module)

    def current(self, tenant: str, module: str, key: str) -> dict[str, object] | None:
        return GConfigurationVersion(self._bound(tenant), tenant).current(
            tenant, module, key
        )

    def missing(self, tenant: str, module: str, key: str) -> bool:
        return GConfigurationVersion(self._bound(tenant), tenant).missing(
            tenant, module, key
        )

    def close(self) -> None:
        for made in self._engines:
            made.dispose()  # type: ignore[attr-defined]


REAL_G = _RealG()
atexit.register(REAL_G.close)


def _store(**kw: object) -> RuntimeStore:
    return RuntimeStore(
        URL,
        g_module_state=REAL_G.module_state,
        g_configuration=REAL_G,
        **kw,  # type: ignore[arg-type]
    )


@dataclass(frozen=True)
class World:
    tenant: str
    principal: str
    connector: str
    object_ref: str
    operation: str
    key: str
    proof: CProof

    @property
    def trusted(self) -> TrustedContext:
        return TrustedContext(self.tenant, self.principal)

    def intent(self, **changes: object) -> WriteIntent:
        base = WriteIntent(
            connector_id=self.connector,
            object_ref=self.object_ref,
            operation_id=self.operation,
            idempotency_key=self.key,
            payload_fields=FIELDS,
            expected_revision="rev-1",
            credential_ref=f"d:{self.tenant}:conn_ref_1",
            proof=self.proof,
        )
        return replace(base, **changes)  # type: ignore[arg-type]


def _seed(
    *,
    actions: tuple[str, ...] = ALL_ACTIONS,
    switch: str | None = "ENABLED",
    configured: bool = True,
    c_state: str | None = "CLAIMED",
    approval_ttl: int = 3600,
    lease_ttl: int = 600,
    bound_fields: tuple[tuple[str, str], ...] = FIELDS,
    revoked: bool = False,
    object_ref: str | None = None,
) -> World:
    """SYNTHETIC_TEST_FIXTURE rows for one fresh tenant, via the runtime role."""

    tenant, principal, role = (str(uuid.uuid4()) for _ in range(3))
    connector, operation, key = (str(uuid.uuid4()) for _ in range(3))
    object_ref = object_ref or f"synthetic-order-{uuid.uuid4().hex[:8]}"
    proof = CProof(str(uuid.uuid4()), 1)
    now = datetime.now(UTC)
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (tenant,))
        cur.execute(
            "INSERT INTO public.d_principals (tenant_id, principal_id, create_ref, kind, "
            "issuer, subject, department_scope, revision, identity_revision, "
            "policy_revision, revoked) VALUES (%s, %s, %s, 'USER', NULL, NULL, "
            "'[]'::jsonb, 1, 1, 1, %s)",
            (tenant, principal, f"{FIXTURE_REF}:{principal}", revoked),
        )
        cur.execute(
            "INSERT INTO public.d_roles (tenant_id, role_id, create_ref, revision, revoked) "
            "VALUES (%s, %s, %s, 1, false)",
            (tenant, role, f"{FIXTURE_REF}:{role}"),
        )
        cur.execute(
            "INSERT INTO public.d_principal_roles VALUES (%s, %s, %s)",
            (tenant, principal, role),
        )
        for action in actions:
            grant = {
                "principal_id": principal,
                "vocabulary_revision": 1,
                "tenant_id": tenant,
                "department_id": None,
                "resource_ref": {"object_type": RESOURCE_TYPE, "object_id": connector},
                "action": action,
                "fields": ["connector_record"],
                "identity_revision": 1,
                "policy_revision": 1,
                "resource_revision": 1,
            }
            cur.execute(
                "INSERT INTO public.d_grants VALUES (%s, %s, %s, %s, %s)",
                (tenant, str(uuid.uuid4()), role, principal, Jsonb(grant)),
            )
        if switch is not None:
            cur.execute(
                "INSERT INTO public.g_module_states VALUES (%s, 'E', %s, 1, %s)",
                (tenant, switch, "e-m1-synthetic-fixture"),
            )
        if configured:
            config, version = str(uuid.uuid4()), str(uuid.uuid4())
            values_ref = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO public.g_configurations (tenant_id, config_id, module_id, "
                "config_key, revision, next_version_no, effective_version_id) VALUES "
                "(%s, %s, 'E', %s, 1, 2, %s)",
                (tenant, config, f"connector.{connector}", version),
            )
            cur.execute(
                "INSERT INTO public.g_versions (tenant_id, config_id, version_id, version_no, "
                "schema_version, validator_version, reference, values_ref, values_revision, "
                "payload_digest) VALUES (%s, %s, %s, 1, %s, %s, %s, %s, 1, %s)",
                (
                    tenant,
                    config,
                    version,
                    CONNECTOR_SCHEMA_VERSION,
                    G_VALIDATOR,
                    Jsonb(
                        {
                            "values_ref": values_ref,
                            "values_revision": 1,
                            "payload_digest": "a" * 64,
                        }
                    ),
                    values_ref,
                    "a" * 64,
                ),
            )
        if c_state is not None:
            _seed_c(
                cur,
                tenant,
                principal,
                connector,
                object_ref,
                operation,
                key,
                proof,
                c_state,
                now + timedelta(seconds=approval_ttl),
                now + timedelta(seconds=lease_ttl),
                payload_digest(bound_fields),
            )
    _CONNECTORS[tenant] = connector
    return World(tenant, principal, connector, object_ref, operation, key, proof)


def _seed_c(
    cur,
    tenant,
    principal,
    connector,
    object_ref,
    operation,
    key,
    proof,  # type: ignore[no-untyped-def]
    state,
    approval_expires,
    lease_expires,
    bound,
) -> None:
    audit = str(uuid.uuid4())
    cur.execute(
        "INSERT INTO public.d_audit_events VALUES (%s, %s, %s, 'fixture.seed', now(), %s, "
        "%s)",
        (tenant, str(uuid.uuid4()), audit, "f" * 64, Jsonb({"fixture": FIXTURE})),
    )
    task = str(uuid.uuid4())
    cur.execute(
        "INSERT INTO public.c_task VALUES (%s, %s, %s, 'fixed.record-only', 'OPEN', %s)",
        (tenant, task, principal, audit),
    )
    approval = str(uuid.uuid4())
    intent = str(uuid.uuid4())
    claimed = state == "CLAIMED"
    cur.execute(
        "INSERT INTO public.c_operation (tenant_id, operation_id, task_id, state, target_ref, "
        "action, param_digest, quantity, revision, bound_digest, origin_idempotency_key, "
        "approval_id, approval_state, approval_expires_at, claim_proof_id, claim_state, "
        "holder_id, lease_epoch, lease_expires_at, intent_id, intent_state, audit_ref) "
        "VALUES (%s, %s, %s, %s, %s, 'record', %s, 1, 1, %s, %s, %s, 'APPROVED', %s, "
        "%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            tenant,
            operation,
            task,
            state,
            target_ref(connector, object_ref),
            bound,
            bound,
            key,
            approval,
            approval_expires,
            proof.claim_proof_id if claimed else None,
            "CLAIMED" if claimed else "UNCLAIMED",
            HOLDER_ID if claimed else None,
            proof.lease_epoch if claimed else None,
            lease_expires if claimed else None,
            intent if claimed else None,
            "PERSISTED" if claimed else "ABSENT",
            audit,
        ),
    )
    cur.execute(
        "INSERT INTO public.c_approval (tenant_id, operation_id, approval_id, target_ref, "
        "action, param_digest, quantity, revision, bound_digest, expires_at, state, "
        "audit_ref) VALUES (%s, %s, %s, %s, 'record', %s, 1, 1, %s, %s, 'APPROVED', %s)",
        (
            tenant,
            operation,
            approval,
            target_ref(connector, object_ref),
            bound,
            bound,
            approval_expires,
            audit,
        ),
    )
    if claimed:
        cur.execute(
            "INSERT INTO public.c_claim (tenant_id, operation_id, claim_proof_id, intent_id, "
            "holder_id, lease_epoch, lease_expires_at, state, intent_state, audit_ref) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 'CLAIMED', 'PERSISTED', %s)",
            (
                tenant,
                operation,
                proof.claim_proof_id,
                intent,
                HOLDER_ID,
                proof.lease_epoch,
                lease_expires,
                audit,
            ),
        )


def _c_row(w: World) -> tuple[object, ...]:
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (w.tenant,))
        row = cur.execute(
            "SELECT o.state, o.claim_state, o.approval_state, o.readback_state, c.state, "
            "c.external_request_sent FROM public.c_operation o JOIN public.c_claim c "
            "USING (tenant_id, operation_id) WHERE o.operation_id = %s",
            (w.operation,),
        ).fetchone()
    assert row is not None
    return row


def _audits(w: World) -> list[tuple[object, ...]]:
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (w.tenant,))
        return cur.execute(
            "SELECT payload->>'event_type', payload->>'result', "
            "payload->'payload'->>'reason_ref' FROM public.d_audit_events "
            "WHERE action = %s AND payload->>'entity_id' = %s ORDER BY occurred_at",
            (WRITE_ACTION, w.operation),
        ).fetchall()


CLAIMED_UNTOUCHED = ("CLAIMED", "CLAIMED", "APPROVED", "NONE", "CLAIMED", False)


def _read(w: World, adapter: object, **kw: object):  # type: ignore[no-untyped-def]
    args: dict[str, object] = {
        "connector_id": w.connector,
        "object_ref": w.object_ref,
        "credential_ref": f"d:{w.tenant}:conn_ref_1",
        "adapter": adapter,
        "permitted_fields": ("quantity", "status"),
        "store": _store(),
    }
    args.update(kw)
    return read_runtime(w.trusted, **args)  # type: ignore[arg-type]


RECORD = SyntheticRecord("r1", (("quantity", "5"), ("status", "planned")))


# ---------------------------------------------------------------- REAL_PG


@needs_pg
def test_real_pg_e_m1_read_records_no_records_and_faults() -> None:
    """REAL_PG: G/D gates real; RECORDS / NO_RECORDS vs off / unwired / missing config."""

    w = _seed()
    got = _read(w, ExplicitSyntheticAdapter((RECORD,)))
    assert got.code == "RECORDS" and got.read is not None
    assert (
        got.read.data_origin == "SYNTHETIC"
        and got.read.live_connection_success is False
    )
    assert got.observed_from == "REAL_PG_RESTRICTED_RUNTIME"
    empty = _read(w, ExplicitSyntheticAdapter(()))
    assert empty.code == "NO_RECORDS" and empty.read is not None
    assert empty.read.empty_reason == "NO_RECORDS"
    assert (
        _read(w, ExplicitSyntheticAdapter((RECORD,), isolated=True)).code
        == "DEPENDENCY_ISOLATED"
    )
    assert (
        _read(w, ExplicitSyntheticAdapter((RECORD,), timed_out=True)).code == "TIMEOUT"
    )
    assert (
        _read(w, ExplicitSyntheticAdapter((RECORD,), connected=False)).code
        == "CONNECTOR_NOT_CONNECTED"
    )
    off = _seed(switch="DISABLED")
    assert _read(off, ExplicitSyntheticAdapter(())).code == "MODULE_DISABLED"
    unwired = _seed(switch=None)
    missing = _read(unwired, ExplicitSyntheticAdapter(()))
    assert missing.code == "DEPENDENCY_UNAVAILABLE" and missing.read is None
    noconf = _seed(configured=False)
    assert _read(noconf, ExplicitSyntheticAdapter(())).code == "CONFIG_MISSING"


@needs_pg
def test_real_pg_e_m1_auth_read_denials() -> None:
    """REAL_PG: no D grant, cross-enterprise, foreign principal, secret field, credential."""

    w = _seed(actions=(WRITE_ACTION,))
    assert _read(w, ExplicitSyntheticAdapter((RECORD,))).code == "OBJECT_FORBIDDEN"
    other = _seed()
    claim = read_runtime(
        other.trusted,
        connector_id=other.connector,
        object_ref=other.object_ref,
        credential_ref=f"d:{other.tenant}:x",
        adapter=ExplicitSyntheticAdapter((RECORD,)),
        tenant_claim=w.tenant,
        store=_store(),
    )
    assert claim.code == "TENANT_FORBIDDEN" and claim.read is None
    foreign = read_runtime(
        TrustedContext(other.tenant, w.principal),
        connector_id=other.connector,
        object_ref=other.object_ref,
        credential_ref=f"d:{other.tenant}:x",
        adapter=ExplicitSyntheticAdapter((RECORD,)),
        permitted_fields=("quantity", "status"),
        store=_store(),
    )
    assert foreign.code == "OBJECT_FORBIDDEN"
    secret = SyntheticRecord("r2", (("api_key", "x"),))
    assert (
        _read(
            other, ExplicitSyntheticAdapter((secret,)), permitted_fields=("api_key",)
        ).code
        == "PROJECTION_REFUSED"
    )
    assert (
        _read(
            other, ExplicitSyntheticAdapter((RECORD,)), credential_ref="d:other:x"
        ).code
        == "CREDENTIAL_REF_INVALID"
    )


@needs_pg
def test_real_pg_e_m1_write_simulated_readback_is_not_succeeded() -> None:
    """REAL_PG: gates + C fence pass -> one synthetic call, read-back, two D audits."""

    w = _seed()
    adapter = ExplicitSyntheticAdapter()
    result = write_runtime(w.trusted, w.intent(), adapter, store=_store())
    assert result.code == "SIMULATED_READBACK"
    assert result.operation_id == w.operation and result.idempotency_key == w.key
    assert adapter.sends == [w.operation]
    assert result.synthetic_adapter_called is True
    assert result.customer_request_sent is False
    assert result.business_success is False and result.confirmed_succeeded is False
    assert (
        result.authorization_claimed is False and result.authorization_consumed is False
    )
    assert result.c_transition == "NOT_PERFORMED_C_PORT_MISSING"
    assert len(result.audit_refs) == 2
    assert _audits(w) == [
        ("e.write.attempt", "RECORDED", "e.outcome:send_point_reached"),
        ("e.write.outcome", "RECORDED", "e.outcome:simulated_readback"),
    ]
    assert _c_row(w) == CLAIMED_UNTOUCHED
    again = write_runtime(w.trusted, w.intent(), adapter, store=_store())
    assert (
        again.code == "RESULT_UNKNOWN"
        and again.detail == "PRIOR_ATTEMPT_RECONCILE_FIRST"
    )
    assert adapter.sends == [w.operation]


@needs_pg
def test_real_pg_e_m1_no_c_zero_sends() -> None:
    """REAL_PG: no C row / no durable intent / no proof -> APPROVAL_REQUIRED, zero sends."""

    for world, intent_changes, detail in (
        (_seed(c_state=None), {}, "C_OPERATION_MISSING"),
        (_seed(c_state="APPROVED"), {}, "C_NOT_CLAIMED"),
        (_seed(), {"proof": None}, "C_PROOF_MISSING"),
    ):
        adapter = ExplicitSyntheticAdapter()
        result = write_runtime(
            world.trusted, world.intent(**intent_changes), adapter, store=_store()
        )
        assert (result.code, result.detail) == ("APPROVAL_REQUIRED", detail)
        assert adapter.sends == [] and result.synthetic_adapter_called is False
        assert _audits(world) == []


@needs_pg
def test_real_pg_e_m1_no_c_wrong_or_expired_proof() -> None:
    """REAL_PG: wrong proof/epoch, expired approval/lease, target/digest/key mismatch."""

    cases = [
        (
            _seed(),
            lambda w: {"proof": CProof(str(uuid.uuid4()), 1)},
            "C_PROOF_MISMATCH",
        ),
        (
            _seed(),
            lambda w: {"proof": CProof(w.proof.claim_proof_id, 2)},
            "C_PROOF_MISMATCH",
        ),
        (_seed(approval_ttl=-60), lambda w: {}, "C_APPROVAL_EXPIRED"),
        (_seed(lease_ttl=-60), lambda w: {}, "C_LEASE_EXPIRED"),
        (_seed(bound_fields=(("quantity", "9"),)), lambda w: {}, "C_DIGEST_MISMATCH"),
    ]
    for world, change, detail in cases:
        adapter = ExplicitSyntheticAdapter()
        result = write_runtime(
            world.trusted, world.intent(**change(world)), adapter, store=_store()
        )
        assert (result.code, result.detail) == ("APPROVAL_REQUIRED", detail)
        assert adapter.sends == []
        assert _audits(world) == []
    w = _seed()
    adapter = ExplicitSyntheticAdapter()
    other_obj = write_runtime(
        w.trusted, w.intent(object_ref="synthetic-other"), adapter, store=_store()
    )
    assert (other_obj.code, other_obj.detail) == (
        "APPROVAL_REQUIRED",
        "C_TARGET_MISMATCH",
    )
    other_key = write_runtime(
        w.trusted, w.intent(idempotency_key=str(uuid.uuid4())), adapter, store=_store()
    )
    assert (other_key.code, other_key.detail) == ("APPROVAL_REQUIRED", "C_KEY_MISMATCH")
    assert adapter.sends == []
    assert _c_row(w) == CLAIMED_UNTOUCHED


@needs_pg
def test_real_pg_e_m1_auth_write_denials() -> None:
    """REAL_PG: no D write grant, revoked principal, cross-enterprise, secret payload,
    revision conflict, non-synthetic adapter, G off -> zero sends."""

    checks = [
        (
            _seed(actions=(READ_ACTION,)),
            {},
            ExplicitSyntheticAdapter(),
            ("OBJECT_FORBIDDEN", "D_NO_EXACT_GRANT"),
        ),
        (
            _seed(revoked=True),
            {},
            ExplicitSyntheticAdapter(),
            ("APPROVAL_REQUIRED", "D_IDENTITY_INVALID"),
        ),
        (
            _seed(switch="DISABLED"),
            {},
            ExplicitSyntheticAdapter(),
            ("MODULE_DISABLED", None),
        ),
        (
            _seed(),
            {"expected_revision": "rev-0"},
            ExplicitSyntheticAdapter(),
            ("REVISION_CONFLICT", None),
        ),
        (
            _seed(),
            {"payload_fields": (("password", "x"),)},
            ExplicitSyntheticAdapter(),
            ("PROJECTION_REFUSED", None),
        ),
    ]
    for world, changes, adapter, expected in checks:
        result = write_runtime(
            world.trusted, world.intent(**changes), adapter, store=_store()
        )
        assert (result.code, result.detail) == expected
        assert adapter.sends == []

    class CustomerAdapter(ExplicitSyntheticAdapter):
        """Not the explicit synthetic adapter type -> refused."""

    w = _seed()
    custom = CustomerAdapter()
    refused = write_runtime(w.trusted, w.intent(), custom, store=_store())
    assert (refused.code, refused.detail) == (
        "CAPABILITY_UNAVAILABLE",
        "ADAPTER_NOT_EXPLICIT_SYNTHETIC",
    )
    assert custom.sends == []
    other = _seed()
    claim = write_runtime(
        w.trusted,
        w.intent(tenant_claim=other.tenant),
        ExplicitSyntheticAdapter(),
        store=_store(),
    )
    assert claim.code == "TENANT_FORBIDDEN" and claim.operation_id == ""
    foreign = write_runtime(
        TrustedContext(w.tenant, other.principal),
        w.intent(),
        ExplicitSyntheticAdapter(),
        store=_store(),
    )
    assert (
        foreign.code == "APPROVAL_REQUIRED" and foreign.detail == "D_IDENTITY_INVALID"
    )
    assert _audits(w) == []


@needs_pg
def test_real_pg_e_m1_fault_unknown_reconciles_original_operation() -> None:
    """REAL_PG: lost result -> UNKNOWN with original op/key; no resend, no key change;
    reconcile by original operation_id reads back without sending."""

    w = _seed()
    adapter = ExplicitSyntheticAdapter(mode="LOSE")
    lost = write_runtime(w.trusted, w.intent(), adapter, store=_store())
    assert (lost.code, lost.operation_id, lost.idempotency_key) == (
        "RESULT_UNKNOWN",
        w.operation,
        w.key,
    )
    assert lost.new_operation_created is False and lost.key_changed is False
    assert _audits(w)[-1] == ("e.write.outcome", "UNKNOWN", "e.outcome:result_unknown")
    retry = write_runtime(w.trusted, w.intent(), adapter, store=_store())
    assert retry.detail == "PRIOR_ATTEMPT_RECONCILE_FIRST"
    swapped = write_runtime(
        w.trusted, w.intent(idempotency_key=str(uuid.uuid4())), adapter, store=_store()
    )
    assert swapped.code == "IDEMPOTENCY_CONFLICT"
    assert adapter.sends == [w.operation]
    rec = reconcile_runtime(
        w.trusted,
        connector_id=w.connector,
        object_ref=w.object_ref,
        operation_id=w.operation,
        idempotency_key=w.key,
        adapter=adapter,
        store=_store(),
    )
    assert (rec.code, rec.operation_id, rec.idempotency_key) == (
        "SIMULATED_READBACK",
        w.operation,
        w.key,
    )
    assert rec.detail == "LAST_RECORDED:e.outcome:result_unknown"
    assert rec.confirmed_succeeded is False and rec.authorization_consumed is False
    assert adapter.sends == [w.operation]
    wrong_key = reconcile_runtime(
        w.trusted,
        connector_id=w.connector,
        object_ref=w.object_ref,
        operation_id=w.operation,
        idempotency_key=str(uuid.uuid4()),
        adapter=adapter,
        store=_store(),
    )
    assert wrong_key.code == "IDEMPOTENCY_CONFLICT" and wrong_key.operation_id == ""
    assert _c_row(w) == CLAIMED_UNTOUCHED


@needs_pg
def test_real_pg_e_m1_fault_http200_bad_fields_not_succeeded() -> None:
    """REAL_PG: HTTP 200 with different fields -> BUSINESS_RESULT_MISMATCH."""

    w = _seed()
    adapter = ExplicitSyntheticAdapter(mode="HTTP200_BAD")
    result = write_runtime(w.trusted, w.intent(), adapter, store=_store())
    assert result.code == "BUSINESS_RESULT_MISMATCH"
    assert result.business_success is False and result.confirmed_succeeded is False
    rec = reconcile_runtime(
        w.trusted,
        connector_id=w.connector,
        object_ref=w.object_ref,
        operation_id=w.operation,
        idempotency_key=w.key,
        adapter=adapter,
        store=_store(),
    )
    assert rec.code == "BUSINESS_RESULT_MISMATCH"
    assert adapter.sends == [w.operation]


class _WrongTenantAudit(PgDAuditAppender):
    """Test fault: append under another tenant; FORCE RLS rejects the row."""

    def append(self, cur, event):  # type: ignore[no-untyped-def,override]
        return super().append(cur, {**event, "tenant_id": str(uuid.uuid4())})


@needs_pg
def test_real_pg_e_m1_fault_attempt_audit_failure_sends_nothing() -> None:
    """REAL_PG: attempt audit rejected by PG -> AUDIT_UNAVAILABLE, zero sends."""

    w = _seed()
    adapter = ExplicitSyntheticAdapter()
    store = _store(audit=_WrongTenantAudit())
    result = write_runtime(w.trusted, w.intent(), adapter, store=store)
    assert (result.code, result.detail) == ("AUDIT_UNAVAILABLE", "ATTEMPT_NOT_SENT")
    assert adapter.sends == [] and _audits(w) == []


@needs_pg
def test_real_pg_e_m1_dry_run_and_reconcile_do_not_claim_or_send() -> None:
    """REAL_PG: dry run passes gates read-only: no send, no audit, C rows unchanged."""

    w = _seed()
    adapter = ExplicitSyntheticAdapter()
    dry = dry_run_runtime(w.trusted, w.intent(), adapter, store=_store())
    assert (dry.code, dry.detail) == (
        "DRY_RUN_GATES_PASS",
        "LOCAL_ONLY_NOT_PUBLIC_PREVIEW",
    )
    assert adapter.sends == [] and _audits(w) == [] and _c_row(w) == CLAIMED_UNTOUCHED
    bad = dry_run_runtime(
        w.trusted, w.intent(proof=CProof(str(uuid.uuid4()), 1)), adapter, store=_store()
    )
    assert (bad.code, bad.detail) == ("APPROVAL_REQUIRED", "C_PROOF_MISMATCH")
    none = reconcile_runtime(
        w.trusted,
        connector_id=w.connector,
        object_ref=w.object_ref,
        operation_id=w.operation,
        idempotency_key=w.key,
        adapter=adapter,
        store=_store(),
    )
    assert none.code == "OPERATION_NOT_FOUND"
    assert (
        adapter.sends == []
        and adapter.readbacks == []
        and _c_row(w) == CLAIMED_UNTOUCHED
    )


@needs_pg
def test_real_pg_e_m1_independent_process_reconciles_by_original_id() -> None:
    """REAL_PG: a new interpreter (product store) finds the durable attempt by the
    original operation_id; with no read-back available it stays RESULT_UNKNOWN."""

    w = _seed()
    first = write_runtime(
        w.trusted, w.intent(), ExplicitSyntheticAdapter(mode="LOSE"), store=_store()
    )
    assert first.code == "RESULT_UNKNOWN"
    script = (
        "import json,sys\n"
        "from ferx.modules.integration.runtime_pg import ExplicitSyntheticAdapter, reconcile_runtime\n"
        "from ferx.modules.integration.s1 import TrustedContext\n"
        "from tests.modules.integration.test_e_runtime_pg import _store\n"
        "a = ExplicitSyntheticAdapter()\n"
        "r = reconcile_runtime(TrustedContext(sys.argv[1], sys.argv[2]), connector_id=sys.argv[3],"
        " object_ref=sys.argv[4], operation_id=sys.argv[5], idempotency_key=sys.argv[6], adapter=a,"
        " store=_store())\n"
        "print(json.dumps([r.code, r.operation_id, r.idempotency_key, r.detail, a.sends]))\n"
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            w.tenant,
            w.principal,
            w.connector,
            w.object_ref,
            w.operation,
            w.key,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out == [
        "RESULT_UNKNOWN",
        w.operation,
        w.key,
        "LAST_RECORDED:e.outcome:result_unknown",
        [],
    ]
    assert URL is not None and URL not in proc.stdout + proc.stderr


# ---------------------------------------------------------------- SYNTHETIC


def test_synthetic_unwired_runtime_is_not_no_records_and_sends_nothing() -> None:
    """SYNTHETIC: no runtime access -> DEPENDENCY_UNAVAILABLE (not NO_RECORDS), zero sends."""

    tenant, principal = str(uuid.uuid4()), str(uuid.uuid4())
    trusted = TrustedContext(tenant, principal)
    adapter = ExplicitSyntheticAdapter(())
    read = read_runtime(
        trusted,
        connector_id=str(uuid.uuid4()),
        object_ref="o",
        credential_ref=f"d:{tenant}:c",
        adapter=adapter,
        store=RuntimeStore(None),
    )
    assert read.code == "DEPENDENCY_UNAVAILABLE" and read.read is None
    intent = WriteIntent(
        str(uuid.uuid4()),
        "o",
        str(uuid.uuid4()),
        str(uuid.uuid4()),
        FIELDS,
        "rev-1",
        f"d:{tenant}:c",
        CProof(str(uuid.uuid4()), 1),
    )
    write = write_runtime(trusted, intent, adapter, store=RuntimeStore(None))
    assert write.code == "DEPENDENCY_UNAVAILABLE" and adapter.sends == []


def test_synthetic_input_and_adapter_refusals_before_any_io() -> None:
    """SYNTHETIC: malformed ids, non-UUID context, non-synthetic adapter refused first."""

    def boom(url: str) -> psycopg.Connection[tuple[object, ...]]:
        raise AssertionError("must not connect")

    store = RuntimeStore("postgresql://synthetic.invalid/x", connector=boom)
    tenant = str(uuid.uuid4())
    trusted = TrustedContext(tenant, str(uuid.uuid4()))
    good = WriteIntent(
        str(uuid.uuid4()),
        "o",
        str(uuid.uuid4()),
        str(uuid.uuid4()),
        FIELDS,
        "rev-1",
        f"d:{tenant}:c",
        None,
    )
    for ctx, intent, adapter, code in (
        (TrustedContext("t", "c"), good, ExplicitSyntheticAdapter(), "UNAUTHENTICATED"),
        (
            trusted,
            replace(good, operation_id="op-1"),
            ExplicitSyntheticAdapter(),
            "INPUT_REJECTED",
        ),
        (
            trusted,
            replace(good, object_ref=" "),
            ExplicitSyntheticAdapter(),
            "INPUT_REJECTED",
        ),
        (
            trusted,
            replace(good, credential_ref="d:x:c"),
            ExplicitSyntheticAdapter(),
            "CREDENTIAL_REF_INVALID",
        ),
        (trusted, good, object(), "CAPABILITY_UNAVAILABLE"),
    ):
        assert write_runtime(ctx, intent, adapter, store=store).code == code
        assert dry_run_runtime(ctx, intent, adapter, store=store).code == code


# ---------------------------------------------------------------- C gateway (prepared)


class _CGateway08d78a0Shape:
    """SYNTHETIC_TEST_FIXTURE: structural double of Cursor 08d78a0 (not C code,
    not a C proof). It records calls only; it writes no C row."""

    def __init__(self, answer: str = "SIMULATED_RECORDED", fail: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.answer, self.fail = answer, fail

    def consume(self, **kwargs: object) -> str:
        self.calls.append(("consume", kwargs))
        if self.fail:
            raise RuntimeError("c down")
        return self.answer

    def mark_unknown(self, **kwargs: object) -> None:
        self.calls.append(("mark_unknown", kwargs))

    def mark_not_sent(self, **kwargs: object) -> None:
        self.calls.append(("mark_not_sent", kwargs))


def test_synthetic_c_transition_mapping_without_db() -> None:
    """SYNTHETIC: port absent/incompatible/refusing/failing never becomes success."""

    tenant, op = str(uuid.uuid4()), str(uuid.uuid4())
    kw = {"tenant_id": tenant, "operation_id": op, "holder_id": HOLDER_ID}
    assert apply_c_transition(None, outcome="SIMULATED_READBACK", **kw) == (
        "NOT_PERFORMED_C_PORT_MISSING",
        False,
    )
    assert apply_c_transition(object(), outcome="SIMULATED_READBACK", **kw) == (
        "NOT_PERFORMED_C_PORT_INCOMPATIBLE",
        False,
    )
    gate = _CGateway08d78a0Shape()
    assert apply_c_transition(gate, outcome="BUSINESS_RESULT_MISMATCH", **kw) == (
        "NOT_PERFORMED_C_HAS_NO_MISMATCH_TRANSITION",
        False,
    )
    assert gate.calls == []
    assert apply_c_transition(
        _CGateway08d78a0Shape("STALE"), outcome="SIMULATED_READBACK", **kw
    ) == ("C_REFUSED:STALE", False)
    assert apply_c_transition(
        _CGateway08d78a0Shape(fail=True), outcome="SIMULATED_READBACK", **kw
    ) == ("C_TRANSITION_FAILED", False)
    assert apply_c_transition(gate, outcome="RESULT_UNKNOWN", **kw) == (
        "C_MARKED_UNKNOWN",
        False,
    )
    assert gate.calls[0][0] == "mark_unknown"
    assert gate.calls[0][1] == {
        "tenant_id": uuid.UUID(tenant),
        "operation_id": uuid.UUID(op),
    }


@needs_pg
def test_real_pg_e_c_gateway_transition_after_readback_and_unknown() -> None:
    """REAL_PG: with an injected C port double, E still sends once, never SUCCEEDED,
    asks C to consume only after read-back and to mark UNKNOWN on a lost result,
    with the original operation_id and holder. E itself leaves C rows untouched."""

    w = _seed()
    gate = _CGateway08d78a0Shape()
    adapter = ExplicitSyntheticAdapter()
    done = write_runtime(
        w.trusted, w.intent(), adapter, store=_store(), c_transitions=gate
    )
    assert done.code == "SIMULATED_READBACK" and adapter.sends == [w.operation]
    assert done.c_transition == "C_CONSUMED_SIMULATED_RECORDED"
    assert done.authorization_consumed is True
    assert done.business_success is False and done.confirmed_succeeded is False
    assert [name for name, _ in gate.calls] == ["consume"]
    assert gate.calls[0][1]["operation_id"] == uuid.UUID(w.operation)
    assert gate.calls[0][1]["holder_id"] == HOLDER_ID
    assert _c_row(w) == CLAIMED_UNTOUCHED

    lost_world = _seed()
    lost_gate = _CGateway08d78a0Shape()
    lost = write_runtime(
        lost_world.trusted,
        lost_world.intent(),
        ExplicitSyntheticAdapter(mode="LOSE"),
        store=_store(),
        c_transitions=lost_gate,
    )
    assert lost.code == "RESULT_UNKNOWN" and lost.c_transition == "C_MARKED_UNKNOWN"
    assert lost.authorization_consumed is False
    assert [name for name, _ in lost_gate.calls] == ["mark_unknown"]

    refused_world = _seed(c_state=None)
    refused_gate = _CGateway08d78a0Shape()
    refused = write_runtime(
        refused_world.trusted,
        refused_world.intent(),
        ExplicitSyntheticAdapter(),
        store=_store(),
        c_transitions=refused_gate,
    )
    assert refused.code == "APPROVAL_REQUIRED" and refused_gate.calls == []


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
def test_real_pg_e_d_consumer_audit_adapter_strips_helper_and_fails_closed() -> None:
    """REAL_PG: D-shaped audit adapter (b39a76d shape) on the E write path.

    Attempt and outcome events reach the fixture D consumer without private
    keys; a missing D port is AUDIT_UNAVAILABLE before any send.
    """

    w = _seed()
    bound = FixtureDConsumer()
    adapter = ExplicitSyntheticAdapter()
    store = _store(audit=DConsumerAuditAppender(bound))
    done = write_runtime(w.trusted, w.intent(), adapter, store=store)
    assert done.code == "SIMULATED_READBACK" and adapter.sends == [w.operation]
    assert [e["event_type"] for e in bound.events] == [
        "e.write.attempt",
        "e.write.outcome",
    ]
    for event in bound.events:
        assert not any(key.startswith("_") for key in event)
        assert d_shape_problems(event) == ()
    assert [row[0] for row in _audits(w)] == ["e.write.attempt", "e.write.outcome"]

    other = _seed()
    idle = ExplicitSyntheticAdapter()
    missing = _store(audit=DConsumerAuditAppender(None))
    result = write_runtime(other.trusted, other.intent(), idle, store=missing)
    assert (result.code, result.detail) == ("AUDIT_UNAVAILABLE", "ATTEMPT_NOT_SENT")
    assert idle.sends == [] and _audits(other) == []


# ---------------------------------------------------------------- verified A input

A_INPUT_ZIP = pathlib.Path(
    "/output/VERIFIED-PEER-INPUTS-20261009/APPROVED-AHIJK-M1-EXACT-INPUTS.zip"
)
A_INPUT_ZIP_SHA256 = "aae1e63a27c5fde4a12dcb7d021d4ba08c7f12202010ba44b1f08d514a36feba"
A_SOURCE = "2babba7226540ed2ea1f81648200019287a8a8b9"
_A_PACKAGE = "ferx.modules.data"


def _load_verified_a() -> SimpleNamespace | None:
    """A_VERIFIED_INPUT: load A's approved bytes read-only, or None (NOT_RUN).

    The zip and every A source file are checked against the coordinator's
    hashes; A is loaded under its own package name only for the duration of
    the import, then the base package is restored. Nothing is written to the
    E branch.
    """

    path = pathlib.Path(os.environ.get("FERX_A_VERIFIED_INPUT", str(A_INPUT_ZIP)))
    if not path.is_file():
        return None
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != A_INPUT_ZIP_SHA256:
        return None
    prefix = "A/src/ferx/modules/data/"
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        manifest = json.loads(archive.read("SOURCE_MANIFEST.json"))
        record = json.loads(archive.read("A/COORDINATOR.T04.json"))
        if (
            record.get("decision") != "APPROVED"
            or record.get("source_commit") != A_SOURCE
        ):
            return None
        files = {}
        for name in archive.namelist():
            if name.startswith(prefix) and name.endswith(".py"):
                body = archive.read(name)
                if hashlib.sha256(body).hexdigest() != manifest.get(name):
                    return None
                files[name[len(prefix) :]] = body
    import ferx.modules as modules_pkg

    saved = {
        key: value
        for key, value in sys.modules.items()
        if key == _A_PACKAGE or key.startswith(_A_PACKAGE + ".")
    }
    saved_attr = getattr(modules_pkg, "data", None)
    with tempfile.TemporaryDirectory(prefix="ferx-a-verified-") as tmp:
        target = pathlib.Path(tmp) / "data"
        target.mkdir()
        for name, body in files.items():
            (target / name).write_bytes(body)
        for key in saved:
            del sys.modules[key]
        try:
            spec = importlib.util.spec_from_file_location(
                _A_PACKAGE,
                target / "__init__.py",
                submodule_search_locations=[str(target)],
            )
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            sys.modules[_A_PACKAGE] = module
            spec.loader.exec_module(module)
            loaded = SimpleNamespace(
                service=module.DataModuleService,
                asset=module.KnownAssetRecord,
                context=module.TrustedContext,
                source=A_SOURCE,
            )
        finally:
            for key in [
                k
                for k in sys.modules
                if k == _A_PACKAGE or k.startswith(_A_PACKAGE + ".")
            ]:
                del sys.modules[key]
            sys.modules.update(saved)
            if saved_attr is None:
                if hasattr(modules_pkg, "data"):
                    delattr(modules_pkg, "data")
            else:
                modules_pkg.data = saved_attr
    return loaded


VERIFIED_A = _load_verified_a()
needs_a = pytest.mark.skipif(
    VERIFIED_A is None, reason="NOT_RUN: verified A input not present"
)


def _a_port(
    tenant: str,
    assets: dict[str, int],
    *,
    owner: str | None = None,
    decision: str = "ALLOW",
) -> AObjectRevisionPort:
    """A_VERIFIED_INPUT service with SYNTHETIC_TEST_FIXTURE_A_PORTS.

    A's own D/G/L availability flags and decision callback are A-level test
    fixtures (A is original-M1 fixture/read-only); they are not D approval.
    """

    assert VERIFIED_A is not None
    records = {
        asset: VERIFIED_A.asset(
            asset_id=asset,
            tenant_id=owner or tenant,
            source_id=str(uuid.uuid4()),
            revision=revision,
        )
        for asset, revision in assets.items()
    }
    service = VERIFIED_A.service(
        d_available=True,
        g_available=True,
        g_module_enabled=True,
        l_available=True,
        l_configured_tenants={tenant},
        d_decision_callback=lambda _ctx, _action, _ref: decision,
        known_assets=records,
    )
    return AObjectRevisionPort(
        service, lambda t, p: VERIFIED_A.context(tenant_id=t, principal_id=p)
    )


@needs_pg
@needs_a
def test_real_pg_e_a_verified_object_revision_gates_write() -> None:
    """REAL_PG + A_VERIFIED_INPUT: with A wired, the object revision comes from A.

    A refusals and stale revisions stop before the attempt audit: zero sends,
    zero audit rows, C rows untouched. D grant and C fence still apply.
    """

    asset = str(uuid.uuid4())
    w = _seed(object_ref=a_object_ref(asset))
    adapter = ExplicitSyntheticAdapter()
    port = _a_port(w.tenant, {asset: 1})

    def write(objects: AObjectRevisionPort, **changes: object):  # type: ignore[no-untyped-def]
        return write_runtime(
            w.trusted, w.intent(**changes), adapter, store=_store(), objects=objects
        )

    stale = write(port, expected_revision="a-r2")
    assert stale.code == "REVISION_CONFLICT"
    assert write(port).code == "REVISION_CONFLICT"  # synthetic "rev-1" no longer counts
    foreign = write(
        _a_port(w.tenant, {asset: 1}, owner=str(uuid.uuid4())), expected_revision="a-r1"
    )
    assert (foreign.code, foreign.detail) == ("OBJECT_FORBIDDEN", A_NOT_VISIBLE)
    denied = write(
        _a_port(w.tenant, {asset: 1}, decision="DENY"), expected_revision="a-r1"
    )
    assert (denied.code, denied.detail) == ("OBJECT_FORBIDDEN", A_DENIED)
    bad = write(port, object_ref="synthetic-order-x", expected_revision="a-r1")
    assert (bad.code, bad.detail) == ("INPUT_REJECTED", A_REF_INVALID)
    assert adapter.sends == [] and _audits(w) == [] and _c_row(w) == CLAIMED_UNTOUCHED

    dry = dry_run_runtime(
        w.trusted,
        w.intent(expected_revision="a-r1"),
        adapter,
        store=_store(),
        objects=port,
    )
    assert dry.code == "DRY_RUN_GATES_PASS" and adapter.sends == []
    done = write(port, expected_revision="a-r1")
    assert done.code == "SIMULATED_READBACK" and adapter.sends == [w.operation]
    assert [row[0] for row in _audits(w)] == ["e.write.attempt", "e.write.outcome"]
