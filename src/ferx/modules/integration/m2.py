"""Module E M2 offline boundary (P1-E-M2-01): the M1 runtime gates without PG.

The same gate order and outcome rules as ``runtime_pg.write_runtime``, but
the D/G/C/audit answers come from injected ports instead of the restricted
DEV runtime. Nothing here opens a database, a socket or a customer session.

Rules:
- Only ``ExplicitSyntheticAdapter`` is accepted. Anything else, even one that
  says it is synthetic, is refused before any probe or send.
- Capability answers are distinct codes: unknown connector, not wired,
  module disabled, config missing, dependency port missing.
- Every gate (G, config, D, idempotency trail, revision, C fence) and the
  durable attempt audit come before the send point. Each refusal means zero
  sends.
- Same original key, at most once: after the attempt row is appended, E reads
  the trail back and sends only if its own attempt is the first row for that
  operation. Two concurrent callers that both saw an empty trail append two
  attempts; the D trail order picks one sender, the other gets
  ``RESULT_UNKNOWN/CONCURRENT_ATTEMPT_RECONCILE_FIRST`` and sends nothing.
- Authority is checked again right before the send: G switch and config, the D
  decision and the C fence at the current trusted clock. A change while the
  attempt was being recorded (approval or lease expired, G disabled, D deny,
  C revoked) means zero sends; the attempt row stays and a NOT_SENT outcome
  row is recorded. The same key is never resent.
- E keeps no second intent ledger. Replay and interrupted recovery are decided
  from the D audit trail by the original operation id: an attempt exists, so
  never send again; a different key or digest is an idempotency conflict.
- Send errors, a lost result or a late answer keep the original operation id
  and key and become ``RESULT_UNKNOWN``. HTTP 200 alone is never business
  success. A matching read-back is ``SIMULATED_READBACK`` with data origin
  SIMULATED, never ``SUCCEEDED``.
- The C port (when injected) is asked to consume only after the outcome audit,
  so each operation is consumed at most once. E never writes C state.
- One connector failing in a batch never changes a neighbour's result.
- Any unexpected error after the send point is ``RESULT_UNKNOWN``, never a
  not-sent label (DS E-M2-BATCH-LABEL-01).
- The after-send guard itself never raises: its C unknown mark is
  ``C_TRANSITION_FAILED`` even when the port's method binding cannot be read
  (E-M2-AFTER-SEND-PORT-LOOKUP-01).
- Reconcile is read-only: no send, no audit, no claim, no consumption.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from ferx.modules.integration.c_gateway import FAILED as C_TRANSITION_FAILED
from ferx.modules.integration.c_gateway import apply_c_transition
from ferx.modules.integration.runtime_pg import (
    ATTEMPT_EVENT,
    HOLDER_ID,
    OUTCOME_EVENT,
    RECONCILE_ACTION,
    WRITE_ACTION,
    AdapterResultLost,
    CProof,
    ExplicitSyntheticAdapter,
    RuntimeWrite,
    WriteIntent,
    audit_event,
    payload_digest,
    target_ref,
)
from ferx.modules.integration.s1 import (
    SyntheticRecord,
    TrustedContext,
    _credential_invalid,
    _exposes_secret,
)

OBSERVED_FROM = "OFFLINE_SYNTHETIC_PORTS"
DATA_ORIGIN = "SIMULATED"

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


class AuditUnavailable(Exception):
    """The D audit port could not record the event."""


@dataclass(frozen=True, slots=True)
class AuditRecord:
    """One D audit row as E reads it back (by operation id, own tenant only)."""

    event_type: str
    change_ref: str
    parameter_digest: str
    result: str
    reason: str
    target: str
    base_revision: str
    event_ref: str = ""


class AuditTrailPort(Protocol):
    """D audit trail port. ``append`` returns the event id; ``trail`` returns
    the operation's rows in append order, each carrying that id as
    ``event_ref``. E relies on that order to pick one sender per key."""

    def append(self, tenant_id: str, event: dict[str, object]) -> str: ...

    def trail(self, tenant_id: str, operation_id: str) -> tuple[AuditRecord, ...]: ...


@dataclass(frozen=True, slots=True)
class COperationView:
    """Read-only view of the C operation/approval/claim rows E must match."""

    operation_id: str
    tenant_id: str
    state: str
    target_ref: str
    action: str
    bound_digest: str
    idempotency_key: str
    approval_state: str
    approval_expires_at: datetime
    claim_proof_id: str
    holder_id: str
    lease_epoch: int
    lease_expires_at: datetime
    intent_state: str
    sent: bool


Permission = Callable[[str, str, str, str], str | None]
Switch = Callable[[str], str | None]
Configured = Callable[[str, str], bool | None]
CView = Callable[[str, str], COperationView | None]


@dataclass(frozen=True, slots=True)
class OfflinePorts:
    """Composition-root wiring. Product wiring injects nothing (all None)."""

    connectors: Mapping[tuple[str, str], object] | None = None
    switch: Switch | None = None
    configured: Configured | None = None
    permission: Permission | None = None
    c_view: CView | None = None
    audit: AuditTrailPort | None = None
    c_transitions: object | None = None
    clock: Callable[[], datetime] | None = None
    send_budget_ms: int = 1000


class _Refuse(Exception):
    def __init__(self, code: str, detail: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def product_ports() -> OfflinePorts:
    """Product wiring: no adapters and no D/G/C/audit ports."""

    return OfflinePorts()


def _hidden(code: str, detail: str | None = None) -> RuntimeWrite:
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


def _validate(trusted: TrustedContext | None, intent: WriteIntent) -> str | None:
    code = _context(trusted, intent.tenant_claim)
    if code is not None or trusted is None:
        return code or "UNAUTHENTICATED"
    if not (
        isinstance(intent.connector_id, str)
        and _UUID.fullmatch(intent.connector_id)
        and isinstance(intent.operation_id, str)
        and _UUID4.fullmatch(intent.operation_id)
        and isinstance(intent.idempotency_key, str)
        and _UUID4.fullmatch(intent.idempotency_key)
    ):
        return "INPUT_REJECTED"
    if type(intent.object_ref) is not str or intent.object_ref.strip() == "":
        return "INPUT_REJECTED"
    fields = intent.payload_fields
    if not isinstance(fields, tuple) or not all(
        isinstance(p, tuple)
        and len(p) == 2
        and isinstance(p[0], str)
        and isinstance(p[1], str)
        for p in fields
    ):
        return "INPUT_REJECTED"
    if _credential_invalid(trusted.enterprise_id, intent.credential_ref):
        return "CREDENTIAL_REF_INVALID"
    if _exposes_secret((SyntheticRecord("payload", fields),)):
        return "PROJECTION_REFUSED"
    return None


def _now(ports: OfflinePorts) -> datetime:
    return (ports.clock or (lambda: datetime.now(UTC)))()


def resolve_connector(
    ports: OfflinePorts, tenant: str, connector_id: str
) -> ExplicitSyntheticAdapter:
    """Capability resolution. Raises ``_Refuse`` with a distinct code."""

    if ports.connectors is None:
        raise _Refuse("CAPABILITY_UNAVAILABLE", "CONNECTOR_NOT_WIRED")
    if (tenant, connector_id) not in ports.connectors:
        raise _Refuse("CAPABILITY_UNAVAILABLE", "CONNECTOR_UNKNOWN")
    adapter = ports.connectors[(tenant, connector_id)]
    if type(adapter) is not ExplicitSyntheticAdapter:
        raise _Refuse("CAPABILITY_UNAVAILABLE", "ADAPTER_NOT_EXPLICIT_SYNTHETIC")
    return adapter


def _module(ports: OfflinePorts, tenant: str, connector_id: str) -> None:
    if ports.switch is None:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_SWITCH_NOT_WIRED")
    try:
        switch = ports.switch(tenant)
    except Exception as exc:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_SWITCH_ERROR") from exc
    if switch == "DISABLED":
        raise _Refuse("MODULE_DISABLED")
    if switch != "ENABLED":
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_SWITCH_UNKNOWN")
    if ports.configured is None:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_CONFIG_NOT_WIRED")
    try:
        configured = ports.configured(tenant, connector_id)
    except Exception as exc:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_CONFIG_ERROR") from exc
    if configured is not True:
        raise _Refuse("CONFIG_MISSING")


def _permission(
    ports: OfflinePorts, tenant: str, caller: str, action: str, connector_id: str
) -> None:
    if ports.permission is None:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "D_PERMISSION_NOT_WIRED")
    try:
        decision = ports.permission(tenant, caller, action, connector_id)
    except Exception as exc:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "D_PERMISSION_ERROR") from exc
    if decision == "DENY":
        raise _Refuse("OBJECT_FORBIDDEN", "D_NO_EXACT_GRANT")
    if decision != "ALLOW":
        raise _Refuse("APPROVAL_REQUIRED", "D_IDENTITY_INVALID")


def _trail(
    ports: OfflinePorts, tenant: str, operation_id: str
) -> tuple[AuditRecord, ...]:
    if ports.audit is None:
        raise _Refuse("AUDIT_UNAVAILABLE", "AUDIT_NOT_WIRED")
    try:
        return tuple(ports.audit.trail(tenant, operation_id))
    except Exception as exc:
        raise _Refuse("AUDIT_UNAVAILABLE", "TRAIL_UNREADABLE") from exc


def c_fence(
    view: COperationView | None,
    proof: CProof,
    *,
    tenant: str,
    connector_id: str,
    object_ref: str,
    digest: str,
    idempotency_key: str,
    now: datetime,
) -> str | None:
    """Same checks as ``runtime_pg.c_fence``, against a C view. None = bound."""

    if view is None or view.tenant_id != tenant:
        return "C_OPERATION_MISSING"
    if view.state != "CLAIMED":
        return "C_NOT_CLAIMED"
    if view.intent_state != "PERSISTED":
        return "C_INTENT_NOT_DURABLE"
    if view.approval_state != "APPROVED":
        return "C_APPROVAL_INVALID"
    if not now < view.approval_expires_at:
        return "C_APPROVAL_EXPIRED"
    if (
        view.claim_proof_id != proof.claim_proof_id
        or view.lease_epoch != proof.lease_epoch
        or view.holder_id != HOLDER_ID
    ):
        return "C_PROOF_MISMATCH"
    if not now < view.lease_expires_at:
        return "C_LEASE_EXPIRED"
    if view.action != "record" or view.target_ref != target_ref(
        connector_id, object_ref
    ):
        return "C_TARGET_MISMATCH"
    if view.bound_digest != digest:
        return "C_DIGEST_MISMATCH"
    if view.idempotency_key != idempotency_key:
        return "C_KEY_MISMATCH"
    if view.sent is not False:
        return "C_ALREADY_SENT"
    return None


def _event(
    trusted: TrustedContext,
    intent: WriteIntent,
    *,
    event_type: str,
    result: str,
    reason: str,
    digest: str,
    after: str | None,
    base_revision: str,
) -> dict[str, object]:
    event = audit_event(
        tenant=trusted.enterprise_id,
        actor=trusted.caller_id,
        operation_id=intent.operation_id,
        idempotency_key=intent.idempotency_key,
        event_type=event_type,
        result=result,
        reason=reason,
        parameter_digest=digest,
        after_digest=after,
    )
    event.pop("_occurred_at", None)
    payload = event["payload"]
    if isinstance(payload, dict):
        payload["target_ref"] = target_ref(intent.connector_id, intent.object_ref)
        payload["base_revision"] = base_revision
    return event


def _gate(
    ports: OfflinePorts,
    trusted: TrustedContext,
    intent: WriteIntent,
    adapter: ExplicitSyntheticAdapter,
) -> tuple[str, str]:
    """Every gate before the send point. Return (digest, base revision)."""

    tenant = trusted.enterprise_id
    _module(ports, tenant, intent.connector_id)
    _permission(ports, tenant, trusted.caller_id, WRITE_ACTION, intent.connector_id)
    digest = payload_digest(intent.payload_fields)
    for record in _trail(ports, tenant, intent.operation_id):
        if (
            record.change_ref != f"e.idempotency:{intent.idempotency_key}"
            or record.parameter_digest != digest
        ):
            raise _Refuse("IDEMPOTENCY_CONFLICT")
        raise _Refuse("RESULT_UNKNOWN", "PRIOR_ATTEMPT_RECONCILE_FIRST")
    if not adapter.connected:
        raise _Refuse("CONNECTOR_NOT_CONNECTED")
    if adapter.isolated:
        raise _Refuse("DEPENDENCY_ISOLATED")
    if adapter.timed_out:
        raise _Refuse("TIMEOUT", "BEFORE_SEND_POINT")
    expected = intent.expected_revision
    try:
        current = adapter.current_revision(intent.object_ref)
    except Exception as exc:
        raise _Refuse("DEPENDENCY_ISOLATED", "REVISION_LOOKUP_FAILED") from exc
    if not isinstance(expected, str) or expected.strip() == "" or expected != current:
        raise _Refuse("REVISION_CONFLICT")
    _c_bound(ports, tenant, intent, digest)
    return digest, expected


def _c_bound(
    ports: OfflinePorts, tenant: str, intent: WriteIntent, digest: str
) -> None:
    """C fence against a fresh C view at the current trusted clock."""

    if intent.proof is None:
        raise _Refuse("APPROVAL_REQUIRED", "C_PROOF_MISSING")
    if ports.c_view is None:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "C_VIEW_NOT_WIRED")
    try:
        view = ports.c_view(tenant, intent.operation_id)
    except Exception as exc:
        raise _Refuse("DEPENDENCY_UNAVAILABLE", "C_VIEW_ERROR") from exc
    fence = c_fence(
        view,
        intent.proof,
        tenant=tenant,
        connector_id=intent.connector_id,
        object_ref=intent.object_ref,
        digest=digest,
        idempotency_key=intent.idempotency_key,
        now=_now(ports),
    )
    if fence is not None:
        raise _Refuse("APPROVAL_REQUIRED", fence)


def _first_attempt_is_mine(
    ports: OfflinePorts,
    tenant: str,
    intent: WriteIntent,
    digest: str,
    attempt_ref: str,
) -> None:
    """Read the trail back after the attempt append. Only the caller whose
    attempt is the first row for this operation may send."""

    try:
        trail = _trail(ports, tenant, intent.operation_id)
    except _Refuse as refusal:
        raise _Refuse("RESULT_UNKNOWN", "ATTEMPT_TRAIL_UNREADABLE") from refusal
    if not any(record.event_ref == attempt_ref for record in trail):
        raise _Refuse("RESULT_UNKNOWN", "ATTEMPT_NOT_READ_BACK")
    first = trail[0]
    if first.event_ref == attempt_ref:
        return
    if (
        first.change_ref != f"e.idempotency:{intent.idempotency_key}"
        or first.parameter_digest != digest
    ):
        raise _Refuse("IDEMPOTENCY_CONFLICT", "CONCURRENT_ATTEMPT_NOT_SENT")
    raise _Refuse("RESULT_UNKNOWN", "CONCURRENT_ATTEMPT_RECONCILE_FIRST")


def _authority_at_send(
    ports: OfflinePorts, trusted: TrustedContext, intent: WriteIntent, digest: str
) -> None:
    """G, D and C again, right before the send, at the current trusted clock."""

    tenant = trusted.enterprise_id
    _module(ports, tenant, intent.connector_id)
    _permission(ports, tenant, trusted.caller_id, WRITE_ACTION, intent.connector_id)
    _c_bound(ports, tenant, intent, digest)


def _c_transition(
    port: object | None,
    *,
    tenant_id: str,
    operation_id: str,
    holder_id: str,
    outcome: str,
    clock: Callable[[], datetime] | None,
) -> tuple[str, bool]:
    """The last-resort C ``RESULT_UNKNOWN`` mark of the after-send guard. Never
    raises: a provider that fails even while its method binding is read
    (E-M2-AFTER-SEND-PORT-LOOKUP-01) is ``C_TRANSITION_FAILED``, nothing is
    consumed, and the guard still answers ``RESULT_UNKNOWN``."""

    try:
        return apply_c_transition(
            port,
            tenant_id=tenant_id,
            operation_id=operation_id,
            holder_id=holder_id,
            outcome=outcome,
            clock=clock,
        )
    except Exception:  # noqa: BLE001 -- after the send: never a not-sent label
        return C_TRANSITION_FAILED, False


def write_offline(
    trusted: TrustedContext | None,
    intent: WriteIntent,
    ports: OfflinePorts | None = None,
    *,
    elapsed_ms: Callable[[], int] | None = None,
) -> RuntimeWrite:
    """Gate, durable attempt audit, one synthetic send, read-back, outcome
    audit, then (only if injected) one C transition. Never SUCCEEDED."""

    invalid = _validate(trusted, intent)
    if invalid is not None or trusted is None:
        return _hidden(invalid or "UNAUTHENTICATED")
    wiring = ports or product_ports()
    op, key = intent.operation_id, intent.idempotency_key
    tenant = trusted.enterprise_id

    def refused(code: str, detail: str | None = None) -> RuntimeWrite:
        return RuntimeWrite(code, detail, op, key)

    try:
        adapter = resolve_connector(wiring, tenant, intent.connector_id)
        digest, base = _gate(wiring, trusted, intent, adapter)
        audit = wiring.audit
        if audit is None:
            raise _Refuse("AUDIT_UNAVAILABLE", "AUDIT_NOT_WIRED")
        try:
            attempt_ref = audit.append(
                tenant,
                _event(
                    trusted,
                    intent,
                    event_type=ATTEMPT_EVENT,
                    result="RECORDED",
                    reason="SEND_POINT_REACHED",
                    digest=digest,
                    after=None,
                    base_revision=base,
                ),
            )
        except Exception as exc:
            raise _Refuse("AUDIT_UNAVAILABLE", "ATTEMPT_NOT_SENT") from exc
    except _Refuse as refusal:
        return refused(refusal.code, refusal.detail)

    attempt_ref = str(attempt_ref)
    try:
        _first_attempt_is_mine(wiring, tenant, intent, digest, attempt_ref)
    except _Refuse as refusal:
        # Another caller holds this key, or the order cannot be read back.
        # Nothing is sent; this attempt row stays as it is.
        return RuntimeWrite(
            refusal.code, refusal.detail, op, key, audit_refs=(attempt_ref,)
        )
    try:
        _authority_at_send(wiring, trusted, intent, digest)
    except _Refuse as refusal:
        refs: tuple[str, ...] = (attempt_ref,)
        try:
            not_sent_ref = audit.append(
                tenant,
                _event(
                    trusted,
                    intent,
                    event_type=OUTCOME_EVENT,
                    result="RECORDED",
                    reason="NOT_SENT_AUTHORITY_CHANGED",
                    digest=digest,
                    after=None,
                    base_revision=base,
                ),
            )
        except Exception:  # noqa: BLE001 -- outcome row lost; still nothing sent
            not_sent_ref = None
        if not_sent_ref is not None:
            refs += (str(not_sent_ref),)
        late = refusal.detail or refusal.code
        return RuntimeWrite(
            refusal.code,
            f"{late};NOT_SENT_AFTER_ATTEMPT_AUDIT",
            op,
            key,
            audit_refs=refs,
        )

    # The durable attempt exists. Only now is the synthetic adapter called, once.
    def send_once() -> RuntimeWrite:
        detail: str | None = None
        status: int | None = None
        observed: tuple[tuple[str, str], ...] | None = None
        try:
            adapter.send(op, intent.object_ref, intent.payload_fields)
        except AdapterResultLost:
            detail = "RESULT_LOST_AFTER_SEND"
        except Exception:  # noqa: BLE001 -- the call may have landed: unknown
            detail = "SEND_ERROR_AFTER_SEND_POINT"
        if (
            detail is None
            and elapsed_ms is not None
            and elapsed_ms() > wiring.send_budget_ms
        ):
            detail = "LATE_ANSWER_DISCARDED"
        if detail is None:
            try:
                status, observed = adapter.read_back(intent.object_ref)
            except Exception:  # noqa: BLE001
                detail = "READBACK_ERROR"
        if detail is not None or observed is None or status is None:
            code, result, after = "RESULT_UNKNOWN", "UNKNOWN", None
            detail = detail or "NO_READBACK"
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
            outcome_ref = audit.append(
                tenant,
                _event(
                    trusted,
                    intent,
                    event_type=OUTCOME_EVENT,
                    result=result,
                    reason=code,
                    digest=digest,
                    after=after,
                    base_revision=base,
                ),
            )
        except Exception:  # noqa: BLE001 -- outcome not recorded: hold unknown
            transition, _ = apply_c_transition(
                wiring.c_transitions,
                tenant_id=tenant,
                operation_id=op,
                holder_id=HOLDER_ID,
                outcome="RESULT_UNKNOWN",
                clock=wiring.clock,
            )
            return RuntimeWrite(
                "RESULT_UNKNOWN",
                "OUTCOME_AUDIT_UNAVAILABLE",
                op,
                key,
                synthetic_adapter_called=True,
                data_origin=DATA_ORIGIN,
                audit_refs=(attempt_ref,),
                c_transition=transition,
            )
        transition, consumed = apply_c_transition(
            wiring.c_transitions,
            tenant_id=tenant,
            operation_id=op,
            holder_id=HOLDER_ID,
            outcome=code,
            clock=wiring.clock,
        )
        return RuntimeWrite(
            code,
            detail,
            op,
            key,
            synthetic_adapter_called=True,
            data_origin=DATA_ORIGIN,
            audit_refs=(attempt_ref, outcome_ref),
            c_transition=transition,
            authorization_consumed=consumed,
        )

    try:
        return send_once()
    except Exception:  # noqa: BLE001 -- past the send point: never "not sent"
        transition, _ = _c_transition(
            wiring.c_transitions,
            tenant_id=tenant,
            operation_id=op,
            holder_id=HOLDER_ID,
            outcome="RESULT_UNKNOWN",
            clock=wiring.clock,
        )
        return RuntimeWrite(
            "RESULT_UNKNOWN",
            "UNEXPECTED_ERROR_AFTER_SEND_POINT",
            op,
            key,
            synthetic_adapter_called=True,
            data_origin=DATA_ORIGIN,
            audit_refs=(attempt_ref,),
            c_transition=transition,
        )


def write_batch_offline(
    trusted: TrustedContext | None,
    intents: Sequence[WriteIntent],
    ports: OfflinePorts | None = None,
) -> tuple[RuntimeWrite, ...]:
    """Fault isolation: each intent is decided on its own; neighbours are
    untouched. ``write_offline`` itself turns any unexpected error after the
    send point into ``RESULT_UNKNOWN/UNEXPECTED_ERROR_AFTER_SEND_POINT`` with
    the original operation id and key, so an error that still escapes here
    happened before the send point and the item is ``DEPENDENCY_ISOLATED``."""

    results: list[RuntimeWrite] = []
    for intent in intents:
        try:
            results.append(write_offline(trusted, intent, ports))
        except Exception:  # noqa: BLE001 -- one connector never fakes another
            results.append(
                RuntimeWrite(
                    "DEPENDENCY_ISOLATED",
                    "ITEM_FAILED_ISOLATED",
                    str(getattr(intent, "operation_id", "")),
                    str(getattr(intent, "idempotency_key", "")),
                )
            )
    return tuple(results)


def reconcile_offline(
    trusted: TrustedContext | None,
    *,
    connector_id: str,
    object_ref: str,
    operation_id: str,
    idempotency_key: str,
    ports: OfflinePorts | None = None,
    tenant_claim: str | None = None,
) -> RuntimeWrite:
    """Reconcile by the original operation id. Read-only: never sends, never
    changes the key, never claims or consumes, appends no audit row.

    Target, base revision, digest and fields must all match the recorded
    attempt. Missing read-back stays unknown; HTTP 200 with any difference is
    a mismatch."""

    code = _context(trusted, tenant_claim)
    if code is not None or trusted is None:
        return _hidden(code or "UNAUTHENTICATED")
    if not (
        isinstance(connector_id, str)
        and _UUID.fullmatch(connector_id)
        and isinstance(operation_id, str)
        and _UUID4.fullmatch(operation_id)
        and isinstance(idempotency_key, str)
        and _UUID4.fullmatch(idempotency_key)
        and isinstance(object_ref, str)
        and object_ref.strip() != ""
    ):
        return _hidden("INPUT_REJECTED")
    wiring = ports or product_ports()
    tenant = trusted.enterprise_id
    try:
        adapter = resolve_connector(wiring, tenant, connector_id)
        _module(wiring, tenant, connector_id)
        _permission(wiring, tenant, trusted.caller_id, RECONCILE_ACTION, connector_id)
        trail = _trail(wiring, tenant, operation_id)
    except _Refuse as refusal:
        return _hidden(refusal.code, refusal.detail)
    if not trail:
        return _hidden("OPERATION_NOT_FOUND")
    first = trail[0]
    if first.change_ref != f"e.idempotency:{idempotency_key}":
        return _hidden("IDEMPOTENCY_CONFLICT")
    last = trail[-1].reason

    def answer(outcome: str, detail: str, seen: bool) -> RuntimeWrite:
        return RuntimeWrite(
            outcome,
            f"{detail};LAST_RECORDED:{last}",
            operation_id,
            idempotency_key,
            data_origin=DATA_ORIGIN if seen else None,
        )

    if first.target != target_ref(connector_id, object_ref):
        return answer("BUSINESS_RESULT_MISMATCH", "TARGET_MISMATCH", False)
    try:
        status, observed = adapter.read_back(object_ref)
        revision = adapter.current_revision(object_ref)
    except Exception:  # noqa: BLE001
        return answer("RESULT_UNKNOWN", "READBACK_ERROR", False)
    if observed is None or status is None:
        return answer("RESULT_UNKNOWN", "NO_READBACK", False)
    if not first.parameter_digest:
        return answer("RESULT_UNKNOWN", "NO_RECORDED_DIGEST", True)
    if status != 200:
        return answer("BUSINESS_RESULT_MISMATCH", "STATUS_NOT_200", True)
    if payload_digest(observed) != first.parameter_digest:
        return answer("BUSINESS_RESULT_MISMATCH", "DIGEST_OR_FIELDS_MISMATCH", True)
    if not isinstance(revision, str) or revision != first.base_revision:
        return answer("BUSINESS_RESULT_MISMATCH", "REVISION_MISMATCH", True)
    return answer("SIMULATED_READBACK", "ALL_BOUND_FIELDS_MATCH", True)


def dry_run_offline(
    trusted: TrustedContext | None,
    intent: WriteIntent,
    ports: OfflinePorts | None = None,
) -> RuntimeWrite:
    """Every gate, no audit row, no send, no C transition. Local only: the
    public C preview (E-Q-C-DRY-RUN) stays OPEN."""

    invalid = _validate(trusted, intent)
    if invalid is not None or trusted is None:
        return _hidden(invalid or "UNAUTHENTICATED")
    wiring = ports or product_ports()
    op, key = intent.operation_id, intent.idempotency_key
    try:
        adapter = resolve_connector(wiring, trusted.enterprise_id, intent.connector_id)
        _gate(wiring, trusted, intent, adapter)
    except _Refuse as refusal:
        return RuntimeWrite(refusal.code, refusal.detail, op, key)
    return RuntimeWrite("DRY_RUN_GATES_PASS", "LOCAL_ONLY_NOT_PUBLIC_PREVIEW", op, key)
