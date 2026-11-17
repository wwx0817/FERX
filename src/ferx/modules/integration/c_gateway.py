"""E adapter for C state transitions after the synthetic send (prepared).

Shape mirrors Cursor's local, NOT fixed-delivered commit 08d78a0
(``RecordOnlyGateway.consume / mark_unknown / mark_not_sent``). E imports no C
code; a composition root would inject the gateway. Product wiring passes no
port, so E keeps ``c_transition=NOT_PERFORMED_C_PORT_MISSING``.

Rules:
- E never updates C rows; only the injected C port changes C state.
- The transition happens after E's durable attempt audit, the single
  synthetic send and the outcome audit. Only C reports what it did.
- SIMULATED_READBACK may ask C to consume; RESULT_UNKNOWN asks C to keep the
  original operation UNKNOWN. BUSINESS_RESULT_MISMATCH has no C transition in
  08d78a0, so nothing is called. No outcome is ever SUCCEEDED.
- Any port error is ``C_TRANSITION_FAILED``; E does not retry or change keys.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

NOT_WIRED = "NOT_PERFORMED_C_PORT_MISSING"
INCOMPATIBLE = "NOT_PERFORMED_C_PORT_INCOMPATIBLE"
NO_MISMATCH_TRANSITION = "NOT_PERFORMED_C_HAS_NO_MISMATCH_TRANSITION"
FAILED = "C_TRANSITION_FAILED"
CONSUMED = "C_CONSUMED_SIMULATED_RECORDED"
MARKED_UNKNOWN = "C_MARKED_UNKNOWN"

KNOWN_MISMATCHES: tuple[str, ...] = (
    "ISSUE_TARGET_REF_FIXED_TARGET_1",
    "ISSUE_DIGESTS_FIXED_NOT_E_PAYLOAD",
    "CONSUME_NOT_BOUND_TO_CLAIM_PROOF_OR_LEASE_EPOCH",
    "MARK_UNKNOWN_AND_NOT_SENT_NOT_BOUND_TO_HOLDER",
    "NO_MISMATCH_OR_READBACK_TRANSITION_IN_GATEWAY",
    "NO_PUBLIC_DRY_RUN_PREVIEW_IN_GATEWAY",
)


class CTransitionPort(Protocol):
    """Subset of 08d78a0 RecordOnlyGateway used by E (structural only)."""

    def consume(
        self,
        *,
        tenant_id: uuid.UUID,
        operation_id: uuid.UUID,
        holder_id: str,
        now: datetime,
    ) -> str: ...

    def mark_unknown(
        self, *, tenant_id: uuid.UUID, operation_id: uuid.UUID
    ) -> None: ...


def _method(port: object, name: str) -> Callable[..., object] | None:
    found = getattr(port, name, None)
    return found if callable(found) else None


def apply_c_transition(
    port: object | None,
    *,
    tenant_id: str,
    operation_id: str,
    holder_id: str,
    outcome: str,
    clock: Callable[[], datetime] | None = None,
) -> tuple[str, bool]:
    """Return (c_transition, authorization_consumed). Never raises."""

    if port is None:
        return NOT_WIRED, False
    if outcome == "BUSINESS_RESULT_MISMATCH":
        return NO_MISMATCH_TRANSITION, False
    name = {"SIMULATED_READBACK": "consume", "RESULT_UNKNOWN": "mark_unknown"}.get(
        outcome
    )
    if name is None:
        return NOT_WIRED, False
    method = _method(port, name)
    if method is None:
        return INCOMPATIBLE, False
    try:
        tenant, operation = uuid.UUID(tenant_id), uuid.UUID(operation_id)
        if name == "consume":
            now = (clock or (lambda: datetime.now(UTC)))()
            answer = method(
                tenant_id=tenant, operation_id=operation, holder_id=holder_id, now=now
            )
            if answer == "SIMULATED_RECORDED":
                return CONSUMED, True
            return f"C_REFUSED:{answer}" if isinstance(answer, str) else FAILED, False
        method(tenant_id=tenant, operation_id=operation)
        return MARKED_UNKNOWN, False
    except Exception:  # noqa: BLE001 -- a provider failure must not become success
        return FAILED, False
