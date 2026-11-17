"""Module E on the restricted DEV runtime role: real D/G/C gates, explicit
synthetic adapter only, simulated write attempt and read-back.

What is real here: the G switch/config answers from the injected G 11a7
``module_state()``/``read()`` ports (no G table read), D principal and exact-grant rows, the
C operation/approval/claim rows (read-only fence, ``FOR SHARE``), and D audit
rows appended in the same transaction as each attempt/outcome record. All
reads run under the caller's tenant (FORCE RLS).

What is not: no customer ERP/MES/WMS adapter exists. Only
``ExplicitSyntheticAdapter`` is accepted; anything else is refused before the
send point. E never claims, consumes or transitions a C row (the C transition
port is missing, see docs/modules/E/M1-interface-gaps.md), so a matching
read-back is ``SIMULATED_READBACK``, never ``SUCCEEDED``.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol, cast

import psycopg
from psycopg.types.json import Jsonb

from ferx.modules.integration.a_objects import (
    A_DENIED,
    A_NOT_VISIBLE,
    A_OK,
    A_REF_INVALID,
    AObjectRevisionPort,
)
from ferx.modules.integration.c_gateway import apply_c_transition
from ferx.modules.integration.consumer_bridge import connector_config_key
from ferx.modules.integration.protocol import ConnectorProbe
from ferx.modules.integration.s1 import (
    ReadRequest,
    ReadResult,
    SyntheticRecord,
    TrustedContext,
    _credential_invalid,
    _exposes_secret,
    read_external,
)

READ_ACTION = "integration.read"
WRITE_ACTION = "integration.write"
RECONCILE_ACTION = "integration.reconcile"
RESOURCE_TYPE = "integration.connector"
HOLDER_ID = "e.integration"
AUDIT_SCHEMA = "d.audit.v1-proposed"
ATTEMPT_EVENT = "e.write.attempt"
OUTCOME_EVENT = "e.write.outcome"
OBSERVED_FROM = "REAL_PG_RESTRICTED_RUNTIME"

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

_ROLE_SQL = """
SELECT r.rolsuper, r.rolbypassrls, r.rolcreatedb, r.rolcreaterole,
       pg_catalog.has_schema_privilege(current_user, 'public', 'CREATE'),
       pg_catalog.has_database_privilege(current_user, current_database(), 'CREATE')
FROM pg_catalog.pg_roles AS r WHERE r.rolname = current_user
"""
_SET_TENANT = "SELECT set_config('ferx.tenant_id', %s, true)"
_PRINCIPAL_SQL = (
    "SELECT revoked, identity_revision, policy_revision FROM public.d_principals "
    "WHERE principal_id = %s::uuid"
)
_GRANT_SQL = """
SELECT g.grant_id, g.payload
FROM public.d_grants AS g
JOIN public.d_principal_roles AS pr
  ON pr.tenant_id = g.tenant_id AND pr.principal_id = g.principal_id
 AND pr.role_id = g.role_id
JOIN public.d_roles AS r
  ON r.tenant_id = g.tenant_id AND r.role_id = g.role_id AND r.revoked IS FALSE
WHERE g.principal_id = %s::uuid
ORDER BY g.grant_id
"""
_FENCE_SQL = """
SELECT o.state, o.target_ref, o.action, o.bound_digest,
       o.origin_idempotency_key::text, o.approval_state,
       o.approval_expires_at > now(), o.claim_proof_id::text, o.claim_state,
       o.holder_id, o.lease_epoch, o.lease_expires_at > now(), o.intent_state,
       a.state, a.expires_at > now(), c.state, c.intent_state,
       c.external_request_sent
FROM public.c_operation AS o
LEFT JOIN public.c_approval AS a
  ON a.tenant_id = o.tenant_id AND a.operation_id = o.operation_id
 AND a.approval_id = o.approval_id
LEFT JOIN public.c_claim AS c
  ON c.tenant_id = o.tenant_id AND c.operation_id = o.operation_id
 AND c.claim_proof_id = o.claim_proof_id
WHERE o.operation_id = %s::uuid
"""
_TRAIL_SQL = """
SELECT payload->>'event_type', payload->'payload'->>'change_ref',
       payload->'payload'->>'parameter_digest', payload->>'result',
       payload->'payload'->>'reason_ref'
FROM public.d_audit_events
WHERE action = %s AND payload->>'entity_id' = %s
ORDER BY occurred_at, event_id
"""
_AUDIT_INSERT = (
    "INSERT INTO public.d_audit_events (tenant_id, event_id, audit_ref, action, "
    "occurred_at, payload_digest, payload) "
    "VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s)"
)

_Cursor = psycopg.Cursor[tuple[object, ...]]
Connector = Callable[[str], "psycopg.Connection[tuple[object, ...]]"]


def canonical_digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def payload_digest(fields: tuple[tuple[str, str], ...]) -> str:
    """Canonical hash a C operation must carry as bound_digest."""

    return canonical_digest([[k, v] for k, v in fields])


def target_ref(connector_id: str, object_ref: str) -> str:
    """Exact C target_ref an E write operation must be bound to."""

    return f"e.connector:{connector_id}:{object_ref}"


# ---------------------------------------------------------------- adapter


class AdapterResultLost(Exception):
    """The synthetic adapter accepted the call but the result was lost."""


class ExplicitSyntheticAdapter:
    """The only adapter E accepts. In-memory, SYNTHETIC, never a network client.

    ``mode`` scripts the read-back: ``ECHO`` applies the fields, ``HTTP200_BAD``
    returns HTTP 200 with different fields, ``LOSE`` applies the fields but
    loses the result, ``NO_READBACK`` returns nothing.
    """

    data_origin = "SYNTHETIC"

    def __init__(
        self,
        records: tuple[SyntheticRecord, ...] = (),
        *,
        mode: str = "ECHO",
        isolated: bool = False,
        timed_out: bool = False,
        connected: bool = True,
        revision: str = "rev-1",
    ) -> None:
        self.records = records
        self.mode = mode
        self.isolated = isolated
        self.timed_out = timed_out
        self.connected = connected
        self.revision = revision
        self.sends: list[str] = []
        self.readbacks: list[str] = []
        self._applied: dict[str, tuple[tuple[str, str], ...]] = {}

    def current_revision(self, object_ref: str) -> str:
        _ = object_ref
        return self.revision

    def send(
        self, operation_id: str, object_ref: str, fields: tuple[tuple[str, str], ...]
    ) -> None:
        self.sends.append(operation_id)
        self._applied[object_ref] = fields
        if self.mode == "LOSE":
            raise AdapterResultLost()

    def read_back(
        self, object_ref: str
    ) -> tuple[int | None, tuple[tuple[str, str], ...] | None]:
        self.readbacks.append(object_ref)
        if self.mode == "NO_READBACK" or object_ref not in self._applied:
            return None, None
        if self.mode == "HTTP200_BAD":
            return 200, (("status", "unexpected"),)
        return 200, self._applied[object_ref]


class _GateConnector:
    """Connector view for read_external: G flags are real, the rest synthetic."""

    def __init__(
        self, adapter: ExplicitSyntheticAdapter, enabled: bool, configured: bool
    ) -> None:
        self._adapter = adapter
        self._enabled = enabled
        self._configured = configured

    def probe(self) -> ConnectorProbe:
        a = self._adapter
        return ConnectorProbe(
            module_enabled=self._enabled,
            configured=self._configured,
            isolated=a.isolated,
            declaration_only=False,
            scenario_connected=a.connected,
            timed_out=a.timed_out,
            result_unknown=False,
        )

    def fetch_records(self) -> tuple[object, ...]:
        return tuple(self._adapter.records)


# ---------------------------------------------------------------- gates


@dataclass(frozen=True, slots=True)
class CProof:
    """What the caller presents. E verifies it against C rows; never trusts it."""

    claim_proof_id: str
    lease_epoch: int


def _grant_ok(
    payload: object,
    tenant: str,
    principal: str,
    action: str,
    connector: str,
    ident: object,
    policy: object,
) -> bool:
    if not isinstance(payload, dict):
        return False
    g = cast(dict[str, object], payload)
    fields = g.get("fields")
    return (
        g.get("principal_id") == principal
        and g.get("tenant_id") == tenant
        and g.get("action") == action
        and g.get("department_id") is None
        and g.get("resource_ref")
        == {"object_type": RESOURCE_TYPE, "object_id": connector}
        and g.get("identity_revision") == ident
        and g.get("policy_revision") == policy
        and isinstance(fields, list)
        and "connector_record" in fields
    )


def check_permission(
    cur: _Cursor, tenant: str, principal: str, action: str, connector: str
) -> tuple[str, str | None]:
    """ALLOW with the D grant ref, DENY, or IDENTITY_INVALID. Rows read under RLS."""

    cur.execute(_PRINCIPAL_SQL, (principal,))
    row = cur.fetchone()
    if row is None or row[0] is not False:
        return "IDENTITY_INVALID", None
    for grant_id, payload in cur.execute(_GRANT_SQL, (principal,)).fetchall():
        if _grant_ok(payload, tenant, principal, action, connector, row[1], row[2]):
            return "ALLOW", f"d_grants:{grant_id}"
    return "DENY", None


def _permission(
    source: RuntimeStore,
    cur: _Cursor,
    tenant: str,
    principal: str,
    action: str,
    connector: str,
) -> tuple[str, str | None]:
    port = source.d_permission
    if port is None:
        return check_permission(cur, tenant, principal, action, connector)
    try:
        decision, ref = port(tenant, principal, action, connector)
    except Exception:  # noqa: BLE001 -- a D failure is never an ALLOW
        return "IDENTITY_INVALID", None
    if decision == "ALLOW" and type(ref) is str and ref:
        return "ALLOW", ref
    return ("DENY", None) if decision == "DENY" else ("IDENTITY_INVALID", None)


def _switch(source: RuntimeStore, tenant: str) -> str | None:
    """E module switch from G ``module_state()`` only (no G table read)."""

    port = source.g_module_state
    if port is None:
        return None
    try:
        state = port(tenant, "E")
    except Exception:  # noqa: BLE001 -- a G failure is never a switch
        return None
    return state if state in {"ENABLED", "DISABLED"} else None


def _configured(source: RuntimeStore, tenant: str, connector: str) -> bool:
    """Connector configured iff G ``read()`` returns exact current metadata.

    No G configuration port, or any inexact/unavailable G answer, refuses as
    a missing dependency; only G's explicit CONFIG_MISSING is "not configured".
    """

    port = source.g_configuration
    if port is None:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_CONFIG_NOT_WIRED")
    key = connector_config_key(connector)
    if port.current(tenant, "E", key) is not None:
        return True
    if port.missing(tenant, "E", key):
        return False
    raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_CONFIG_UNAVAILABLE")


def c_fence(
    cur: _Cursor,
    operation_id: str,
    proof: CProof,
    *,
    connector_id: str,
    object_ref: str,
    digest: str,
    idempotency_key: str,
    lock: bool,
) -> str | None:
    """Read-only check of C rows. None means the C claim is current and bound."""

    sql = _FENCE_SQL + (" FOR SHARE OF o" if lock else "")
    row = cur.execute(sql, (operation_id,)).fetchone()
    if row is None:
        return "C_OPERATION_MISSING"
    (
        state,
        target,
        action,
        bound,
        origin_key,
        appr_state,
        appr_live,
        proof_id,
        claim_state,
        holder,
        epoch,
        lease_live,
        intent,
        a_state,
        a_live,
        c_state,
        c_intent,
        c_sent,
    ) = row
    if state != "CLAIMED" or claim_state != "CLAIMED" or c_state != "CLAIMED":
        return "C_NOT_CLAIMED"
    if intent != "PERSISTED" or c_intent != "PERSISTED":
        return "C_INTENT_NOT_DURABLE"
    if appr_state != "APPROVED" or a_state != "APPROVED":
        return "C_APPROVAL_INVALID"
    if appr_live is not True or a_live is not True:
        return "C_APPROVAL_EXPIRED"
    if (
        proof_id != proof.claim_proof_id
        or epoch != proof.lease_epoch
        or holder != HOLDER_ID
    ):
        return "C_PROOF_MISMATCH"
    if lease_live is not True:
        return "C_LEASE_EXPIRED"
    if action != "record" or target != target_ref(connector_id, object_ref):
        return "C_TARGET_MISMATCH"
    if bound != digest:
        return "C_DIGEST_MISMATCH"
    if origin_key != idempotency_key:
        return "C_KEY_MISMATCH"
    if c_sent is not False:
        return "C_ALREADY_SENT"
    return None


# ---------------------------------------------------------------- audit


class AuditAppender(Protocol):
    def append(self, cur: _Cursor, event: dict[str, object]) -> str: ...


class PgDAuditAppender:
    """Append one d.audit.v1-proposed row in the caller's transaction."""

    def append(self, cur: _Cursor, event: dict[str, object]) -> str:
        audit_ref = str(uuid.uuid4())
        public = {k: v for k, v in event.items() if not k.startswith("_")}
        cur.execute(
            _AUDIT_INSERT,
            (
                event["tenant_id"],
                event["event_id"],
                audit_ref,
                event["action"],
                event["_occurred_at"],
                canonical_digest(public),
                Jsonb(public),
            ),
        )
        return audit_ref


def audit_event(
    *,
    tenant: str,
    actor: str,
    operation_id: str,
    idempotency_key: str,
    event_type: str,
    result: str,
    reason: str,
    parameter_digest: str,
    after_digest: str | None,
) -> dict[str, object]:
    moment = datetime.now(UTC)
    if moment.microsecond == 0:
        moment = moment.replace(microsecond=1)
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "tenant_id": tenant,
        "entity_id": operation_id,
        "occurred_at": moment.isoformat().replace("+00:00", "Z"),
        "schema_version": AUDIT_SCHEMA,
        "trace_id": str(uuid.uuid4()),
        "correlation_id": str(uuid.uuid4()),
        "actor_id": actor,
        "action": WRITE_ACTION,
        "result": result,
        "payload": {
            "parameter_digest": parameter_digest,
            "before_digest": None,
            "after_digest": after_digest,
            "reason_ref": f"e.outcome:{reason.lower()}",
            "change_ref": f"e.idempotency:{idempotency_key}",
            "attempt_ref": operation_id,
        },
        "_occurred_at": moment,
    }


# ---------------------------------------------------------------- store


def runtime_url() -> str | None:
    """Read the private DEV access in-process. Never echo the value."""

    for name in ("FERX_RUNTIME_DATABASE_URL", "FERX_DATABASE_URL"):
        value = os.environ.get(name)
        if isinstance(value, str) and value.strip() != "":
            return value
    path = os.environ.get("FERX_DEV_RUNTIME_ACCESS")
    if not path:
        return None
    try:
        data = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError):
        return None
    url = data.get("database_url") if isinstance(data, dict) else None
    return url if isinstance(url, str) and url.strip() != "" else None


def _connect(url: str) -> psycopg.Connection[tuple[object, ...]]:
    prefix = "postgresql+psycopg://"
    if url.startswith(prefix):
        url = "postgresql://" + url[len(prefix) :]
    elif not url.startswith("postgresql://"):
        raise psycopg.OperationalError()
    return psycopg.connect(url, connect_timeout=5)


class _AuditFailed(Exception):
    pass


class _Refuse(Exception):
    def __init__(self, code: str, detail: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class GConfigurationPort(Protocol):
    def current(
        self, tenant_id: str, module_id: str, config_key: str
    ) -> dict[str, object] | None: ...

    def missing(self, tenant_id: str, module_id: str, config_key: str) -> bool: ...


@dataclass
class RuntimeStore:
    """Real PG store. The G switch/config come only from injected G ports
    (``consumer_bridge.GModuleState`` / ``GConfigurationVersion``); without
    them E refuses ``G_SWITCH_NOT_WIRED`` / ``G_CONFIG_NOT_WIRED``."""

    url: str | None
    connector: Connector | None = None
    audit: AuditAppender = field(default_factory=PgDAuditAppender)
    g_module_state: Callable[[str, str], str | None] | None = None
    g_configuration: GConfigurationPort | None = None
    # D decision port (``consumer_bridge.DConsumerDecisionPort``). When set it
    # replaces the direct d_grants read; without it E keeps the row check.
    d_permission: Callable[[str, str, str, str], tuple[str, str | None]] | None = None

    @property
    def wired(self) -> bool:
        return isinstance(self.url, str) and self.url.strip() != ""

    def open(self) -> psycopg.Connection[tuple[object, ...]]:
        return (self.connector or _connect)(cast(str, self.url))


def product_store() -> RuntimeStore:
    return RuntimeStore(runtime_url())


def _begin(cur: _Cursor, tenant: str) -> None:
    row = cur.execute(_ROLE_SQL).fetchone()
    if row is None or any(flag is not False for flag in row):
        raise _Refuse("CAPABILITY_UNAVAILABLE", "ROLE_NOT_RESTRICTED")
    cur.execute(_SET_TENANT, (tenant,))


def _module(source: RuntimeStore, tenant: str) -> None:
    switch = _switch(source, tenant)
    if switch is None:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_SWITCH_NOT_WIRED")
    if switch == "DISABLED":
        raise _Refuse("MODULE_DISABLED")


# ---------------------------------------------------------------- results


@dataclass(frozen=True, slots=True)
class RuntimeRead:
    code: str
    detail: str | None
    read: ReadResult | None
    observed_from: str | None = None


@dataclass(frozen=True, slots=True)
class RuntimeWrite:
    code: str
    detail: str | None
    operation_id: str
    idempotency_key: str
    synthetic_adapter_called: bool = False
    customer_request_sent: bool = False
    business_success: bool = False
    confirmed_succeeded: bool = False
    authorization_claimed: bool = False
    authorization_consumed: bool = False
    new_operation_created: bool = False
    key_changed: bool = False
    c_transition: str = "NOT_PERFORMED_C_PORT_MISSING"
    data_origin: str | None = None
    audit_refs: tuple[str, ...] = ()


def _hidden_write(code: str, detail: str | None = None) -> RuntimeWrite:
    return RuntimeWrite(code, detail, "", "")


def _context(trusted: TrustedContext | None, tenant_claim: object) -> str | None:
    if trusted is None:
        return "UNAUTHENTICATED"
    if not (
        isinstance(trusted.enterprise_id, str)
        and _UUID.fullmatch(trusted.enterprise_id)
        and isinstance(trusted.caller_id, str)
        and _UUID.fullmatch(trusted.caller_id)
    ):
        return "UNAUTHENTICATED"
    if tenant_claim is not None and tenant_claim != trusted.enterprise_id:
        return "TENANT_FORBIDDEN"
    return None


# ---------------------------------------------------------------- read


def read_runtime(
    trusted: TrustedContext | None,
    *,
    connector_id: str,
    object_ref: str,
    credential_ref: str | None,
    adapter: object,
    permitted_fields: tuple[str, ...] | None = None,
    tenant_claim: str | None = None,
    store: RuntimeStore | None = None,
) -> RuntimeRead:
    """Real G/D gates, then the existing one-code read over the synthetic adapter."""

    code = _context(trusted, tenant_claim)
    if code is not None or trusted is None:
        return RuntimeRead(code or "UNAUTHENTICATED", None, None)
    if not _UUID.fullmatch(connector_id or ""):
        return RuntimeRead("INPUT_REJECTED", None, None)
    if type(adapter) is not ExplicitSyntheticAdapter:
        return RuntimeRead(
            "CAPABILITY_UNAVAILABLE", "ADAPTER_NOT_EXPLICIT_SYNTHETIC", None
        )
    source = store or product_store()
    if not source.wired:
        return RuntimeRead("DEPENDENCY_UNAVAILABLE", "RUNTIME_NOT_WIRED", None)
    tenant = trusted.enterprise_id
    try:
        with source.open() as conn, conn.transaction():
            cur = conn.cursor()
            cur.execute("SET TRANSACTION READ ONLY")
            _begin(cur, tenant)
            switch = _switch(source, tenant)
            if switch is None:
                raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_SWITCH_NOT_WIRED")
            configured = _configured(source, tenant, connector_id)
            decision, ref = _permission(
                source, cur, tenant, trusted.caller_id, READ_ACTION, connector_id
            )
    except _Refuse as refusal:
        return RuntimeRead(refusal.code, refusal.detail, None)
    except psycopg.Error:
        return RuntimeRead("DEPENDENCY_UNAVAILABLE", "PG_ERROR", None)
    request = ReadRequest(
        trusted=trusted,
        connector_id=connector_id,
        object_ref=object_ref,
        tenant_claim=tenant_claim,
        permission_decision_ref=ref,
        credential_ref=credential_ref,
        object_permitted=decision == "ALLOW",
        module_enabled=switch == "ENABLED",
        configured=configured,
        declaration_only=False,
        scenario_connected=True,
        permitted_fields=permitted_fields,
    )
    view = _GateConnector(adapter, switch == "ENABLED", configured)
    result = read_external(request, view)
    return RuntimeRead(str(result.code), None, result, OBSERVED_FROM)


# ---------------------------------------------------------------- write


@dataclass(frozen=True, slots=True)
class WriteIntent:
    connector_id: str
    object_ref: str
    operation_id: str
    idempotency_key: str
    payload_fields: tuple[tuple[str, str], ...]
    expected_revision: str | None
    credential_ref: str | None
    proof: CProof | None
    tenant_claim: str | None = None


def _trail(cur: _Cursor, operation_id: str) -> list[tuple[object, ...]]:
    return cur.execute(_TRAIL_SQL, (WRITE_ACTION, operation_id)).fetchall()


def _validate(
    trusted: TrustedContext | None, intent: WriteIntent
) -> RuntimeWrite | None:
    code = _context(trusted, intent.tenant_claim)
    if code is not None or trusted is None:
        return _hidden_write(code or "UNAUTHENTICATED")
    if not (
        _UUID.fullmatch(intent.connector_id or "")
        and _UUID4.fullmatch(intent.operation_id or "")
        and _UUID4.fullmatch(intent.idempotency_key or "")
    ):
        return _hidden_write("INPUT_REJECTED")
    if type(intent.object_ref) is not str or intent.object_ref.strip() == "":
        return _hidden_write("INPUT_REJECTED")
    if _credential_invalid(trusted.enterprise_id, intent.credential_ref):
        return _hidden_write("CREDENTIAL_REF_INVALID")
    if _exposes_secret((SyntheticRecord("payload", intent.payload_fields),)):
        return _hidden_write("PROJECTION_REFUSED")
    return None


def _gate_write(
    cur: _Cursor,
    trusted: TrustedContext,
    intent: WriteIntent,
    adapter: ExplicitSyntheticAdapter,
    *,
    lock: bool,
    source: RuntimeStore,
    objects: AObjectRevisionPort | None = None,
) -> str:
    """Run every gate before the send point. Return the payload digest."""

    tenant = trusted.enterprise_id
    _begin(cur, tenant)
    _module(source, tenant)
    if not _configured(source, tenant, intent.connector_id):
        raise _Refuse("CONFIG_MISSING")
    decision, _ref = _permission(
        source, cur, tenant, trusted.caller_id, WRITE_ACTION, intent.connector_id
    )
    if decision == "DENY":
        raise _Refuse("OBJECT_FORBIDDEN", "D_NO_EXACT_GRANT")
    if decision != "ALLOW":
        raise _Refuse("APPROVAL_REQUIRED", "D_IDENTITY_INVALID")
    digest = payload_digest(intent.payload_fields)
    for _type, change_ref, prior_digest, result, _reason in _trail(
        cur, intent.operation_id
    ):
        if (
            change_ref != f"e.idempotency:{intent.idempotency_key}"
            or prior_digest != digest
        ):
            raise _Refuse("IDEMPOTENCY_CONFLICT")
        raise _Refuse("RESULT_UNKNOWN", "PRIOR_ATTEMPT_RECONCILE_FIRST")
    expected = intent.expected_revision
    if objects is not None:
        found = objects.resolve(tenant, trusted.caller_id, intent.object_ref)
        if found.code == A_REF_INVALID:
            raise _Refuse("INPUT_REJECTED", A_REF_INVALID)
        if found.code in (A_NOT_VISIBLE, A_DENIED):
            raise _Refuse("OBJECT_FORBIDDEN", found.code)
        if found.code != A_OK or found.revision is None:
            raise _Refuse("DEPENDENCY_UNAVAILABLE", found.code)
        current = found.revision
    else:
        current = adapter.current_revision(intent.object_ref)
    if not isinstance(expected, str) or expected.strip() == "" or expected != current:
        raise _Refuse("REVISION_CONFLICT")
    if intent.proof is None:
        raise _Refuse("APPROVAL_REQUIRED", "C_PROOF_MISSING")
    fence = c_fence(
        cur,
        intent.operation_id,
        intent.proof,
        connector_id=intent.connector_id,
        object_ref=intent.object_ref,
        digest=digest,
        idempotency_key=intent.idempotency_key,
        lock=lock,
    )
    if fence is not None:
        raise _Refuse("APPROVAL_REQUIRED", fence)
    return digest


def write_runtime(
    trusted: TrustedContext | None,
    intent: WriteIntent,
    adapter: object,
    *,
    store: RuntimeStore | None = None,
    c_transitions: object | None = None,
    objects: AObjectRevisionPort | None = None,
) -> RuntimeWrite:
    """Gate, record the attempt with D audit, call the synthetic adapter once,
    read back, record the outcome. Never SUCCEEDED. E never writes C rows; an
    injected C port (not product wiring) may consume or mark UNKNOWN after."""

    invalid = _validate(trusted, intent)
    if invalid is not None or trusted is None:
        return invalid or _hidden_write("UNAUTHENTICATED")
    op, key = intent.operation_id, intent.idempotency_key

    def refused(code: str, detail: str | None = None) -> RuntimeWrite:
        return RuntimeWrite(code, detail, op, key)

    if type(adapter) is not ExplicitSyntheticAdapter:
        return refused("CAPABILITY_UNAVAILABLE", "ADAPTER_NOT_EXPLICIT_SYNTHETIC")
    source = store or product_store()
    if not source.wired:
        return refused("DEPENDENCY_UNAVAILABLE", "RUNTIME_NOT_WIRED")
    tenant = trusted.enterprise_id
    try:
        with source.open() as conn:
            with conn.transaction():
                cur = conn.cursor()
                digest = _gate_write(
                    cur,
                    trusted,
                    intent,
                    adapter,
                    lock=True,
                    source=source,
                    objects=objects,
                )
                try:
                    attempt_ref = source.audit.append(
                        cur,
                        audit_event(
                            tenant=tenant,
                            actor=trusted.caller_id,
                            operation_id=op,
                            idempotency_key=key,
                            event_type=ATTEMPT_EVENT,
                            result="RECORDED",
                            reason="SEND_POINT_REACHED",
                            parameter_digest=digest,
                            after_digest=None,
                        ),
                    )
                except psycopg.Error as exc:
                    raise _AuditFailed() from exc
            # Durable attempt is committed. Only now is the synthetic adapter called.
            lost = False
            try:
                adapter.send(op, intent.object_ref, intent.payload_fields)
            except AdapterResultLost:
                lost = True
            if lost:
                status, observed = None, None
            else:
                status, observed = adapter.read_back(intent.object_ref)
            if observed is None or status is None:
                code, result, after = "RESULT_UNKNOWN", "UNKNOWN", None
            elif status == 200 and observed == intent.payload_fields:
                code, result, after = (
                    "SIMULATED_READBACK",
                    "RECORDED",
                    payload_digest(observed),
                )
            else:
                code, result, after = (
                    "BUSINESS_RESULT_MISMATCH",
                    "RECORDED",
                    payload_digest(observed),
                )
            try:
                with conn.transaction():
                    cur = conn.cursor()
                    cur.execute(_SET_TENANT, (tenant,))
                    outcome_ref = source.audit.append(
                        cur,
                        audit_event(
                            tenant=tenant,
                            actor=trusted.caller_id,
                            operation_id=op,
                            idempotency_key=key,
                            event_type=OUTCOME_EVENT,
                            result=result,
                            reason=code,
                            parameter_digest=digest,
                            after_digest=after,
                        ),
                    )
            except psycopg.Error:
                transition, _consumed = apply_c_transition(
                    c_transitions,
                    tenant_id=tenant,
                    operation_id=op,
                    holder_id=HOLDER_ID,
                    outcome="RESULT_UNKNOWN",
                )
                return RuntimeWrite(
                    "RESULT_UNKNOWN",
                    "OUTCOME_AUDIT_UNAVAILABLE",
                    op,
                    key,
                    synthetic_adapter_called=True,
                    data_origin="SIMULATED",
                    audit_refs=(attempt_ref,),
                    c_transition=transition,
                )
    except _Refuse as refusal:
        return refused(refusal.code, refusal.detail)
    except _AuditFailed:
        return refused("AUDIT_UNAVAILABLE", "ATTEMPT_NOT_SENT")
    except psycopg.Error:
        return refused("DEPENDENCY_UNAVAILABLE", "PG_ERROR")
    transition, consumed = apply_c_transition(
        c_transitions,
        tenant_id=tenant,
        operation_id=op,
        holder_id=HOLDER_ID,
        outcome=code,
    )
    return RuntimeWrite(
        code,
        None,
        op,
        key,
        synthetic_adapter_called=True,
        data_origin="SIMULATED",
        audit_refs=(attempt_ref, outcome_ref),
        c_transition=transition,
        authorization_consumed=consumed,
    )


# ---------------------------------------------------------------- dry run / reconcile


def dry_run_runtime(
    trusted: TrustedContext | None,
    intent: WriteIntent,
    adapter: object,
    *,
    store: RuntimeStore | None = None,
    objects: AObjectRevisionPort | None = None,
) -> RuntimeWrite:
    """Evaluate every gate in a READ ONLY transaction. No send, no audit row,
    no claim, no consumption. The public C preview (E-Q-C-DRY-RUN) stays OPEN."""

    invalid = _validate(trusted, intent)
    if invalid is not None or trusted is None:
        return invalid or _hidden_write("UNAUTHENTICATED")
    op, key = intent.operation_id, intent.idempotency_key
    if type(adapter) is not ExplicitSyntheticAdapter:
        return RuntimeWrite(
            "CAPABILITY_UNAVAILABLE", "ADAPTER_NOT_EXPLICIT_SYNTHETIC", op, key
        )
    source = store or product_store()
    if not source.wired:
        return RuntimeWrite("DEPENDENCY_UNAVAILABLE", "RUNTIME_NOT_WIRED", op, key)
    try:
        with source.open() as conn, conn.transaction():
            cur = conn.cursor()
            cur.execute("SET TRANSACTION READ ONLY")
            _gate_write(
                cur,
                trusted,
                intent,
                adapter,
                lock=False,
                source=source,
                objects=objects,
            )
    except _Refuse as refusal:
        return RuntimeWrite(refusal.code, refusal.detail, op, key)
    except psycopg.Error:
        return RuntimeWrite("DEPENDENCY_UNAVAILABLE", "PG_ERROR", op, key)
    return RuntimeWrite("DRY_RUN_GATES_PASS", "LOCAL_ONLY_NOT_PUBLIC_PREVIEW", op, key)


def reconcile_runtime(
    trusted: TrustedContext | None,
    *,
    connector_id: str,
    object_ref: str,
    operation_id: str,
    idempotency_key: str,
    adapter: object,
    tenant_claim: str | None = None,
    store: RuntimeStore | None = None,
) -> RuntimeWrite:
    """Reconcile by the original operation_id first. Reads only; never sends,
    never changes the key, never claims or consumes."""

    code = _context(trusted, tenant_claim)
    if code is not None or trusted is None:
        return _hidden_write(code or "UNAUTHENTICATED")
    if not (
        _UUID.fullmatch(connector_id or "")
        and _UUID4.fullmatch(operation_id or "")
        and _UUID4.fullmatch(idempotency_key or "")
    ):
        return _hidden_write("INPUT_REJECTED")
    source = store or product_store()
    if not source.wired:
        return _hidden_write("DEPENDENCY_UNAVAILABLE", "RUNTIME_NOT_WIRED")
    tenant = trusted.enterprise_id
    try:
        with source.open() as conn, conn.transaction():
            cur = conn.cursor()
            cur.execute("SET TRANSACTION READ ONLY")
            _begin(cur, tenant)
            _module(source, tenant)
            decision, _ref = _permission(
                source, cur, tenant, trusted.caller_id, RECONCILE_ACTION, connector_id
            )
            if decision != "ALLOW":
                raise _Refuse("OBJECT_FORBIDDEN")
            trail = _trail(cur, operation_id)
    except _Refuse as refusal:
        return _hidden_write(refusal.code, refusal.detail)
    except psycopg.Error:
        return _hidden_write("DEPENDENCY_UNAVAILABLE", "PG_ERROR")
    if not trail:
        return _hidden_write("OPERATION_NOT_FOUND")
    if trail[0][1] != f"e.idempotency:{idempotency_key}":
        return _hidden_write("IDEMPOTENCY_CONFLICT")
    digest = trail[0][2]
    last = trail[-1][4]
    readback: tuple[int | None, tuple[tuple[str, str], ...] | None] = (None, None)
    if type(adapter) is ExplicitSyntheticAdapter:
        readback = adapter.read_back(object_ref)
    status, observed = readback
    if observed is None or status is None:
        outcome = "RESULT_UNKNOWN"
    elif status == 200 and payload_digest(observed) == digest:
        outcome = "SIMULATED_READBACK"
    else:
        outcome = "BUSINESS_RESULT_MISMATCH"
    return RuntimeWrite(
        outcome,
        f"LAST_RECORDED:{last}",
        operation_id,
        idempotency_key,
        data_origin="SIMULATED" if observed is not None else None,
    )
