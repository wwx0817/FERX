"""Local simulated write/readback for module E.

This algorithm does not send, claim a C authorization, or store a row.
A matching field observation is still not SUCCEEDED.
"""

from dataclasses import dataclass
from enum import StrEnum

from ferx.modules.integration.s1 import (
    Observation,
    SyntheticRecord,
    TrustedContext,
    _exposes_secret,
)


@dataclass(frozen=True, slots=True)
class SimOutcome:
    code: str
    operation_id: str
    idempotency_key: str
    external_request_sent: bool
    business_success: bool
    confirmed_succeeded: bool
    new_operation_created: bool
    key_changed: bool
    execution: str | None
    stored: bool
    data_origin: str | None


class TransactionCode(StrEnum):
    """Offline transaction result. The value stays the refusal string."""

    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"


class TransactionPort:
    """Product persistence port. Offline admission has no live transaction."""

    def available(self) -> bool:
        return False

    def open_attempt(self) -> TransactionCode:
        return TransactionCode.DEPENDENCY_UNAVAILABLE


def _hidden(code: str) -> SimOutcome:
    return SimOutcome(
        code=code,
        operation_id="",
        idempotency_key="",
        external_request_sent=False,
        business_success=False,
        confirmed_succeeded=False,
        new_operation_created=False,
        key_changed=False,
        execution=None,
        stored=False,
        data_origin=None,
    )


def _bound(
    code: str, operation_id: str, idempotency_key: str, execution: str | None
) -> SimOutcome:
    return SimOutcome(
        code=code,
        operation_id=operation_id,
        idempotency_key=idempotency_key,
        external_request_sent=False,
        business_success=False,
        confirmed_succeeded=False,
        new_operation_created=False,
        key_changed=False,
        execution=execution,
        stored=False,
        data_origin="SIMULATED" if execution == "SIMULATED" else None,
    )


def simulate_write_readback(
    *,
    trusted: TrustedContext,
    operation_id: str,
    idempotency_key: str,
    payload_canonical_hash: str,
    enterprise_id: str,
    object_ref: str,
    action_permitted: object,
    payload_fields: tuple[tuple[str, str], ...] = (),
    known_hash_for_key: str | None = None,
    observation: Observation | None = None,
) -> SimOutcome:
    """Bind one operation and compare a frozen observation. Nothing is sent."""
    if type(action_permitted) is not bool or action_permitted is not True:
        return _hidden("OBJECT_FORBIDDEN")
    if enterprise_id != trusted.enterprise_id:
        return _hidden("TENANT_FORBIDDEN")
    if type(object_ref) is not str or object_ref.strip() == "":
        return _hidden("OBJECT_FORBIDDEN")
    if _exposes_secret((SyntheticRecord("payload", payload_fields),)):
        return _bound("PROJECTION_REFUSED", operation_id, idempotency_key, None)
    if known_hash_for_key is not None and known_hash_for_key != payload_canonical_hash:
        return _bound("IDEMPOTENCY_CONFLICT", operation_id, idempotency_key, None)
    match = None if observation is None else observation.fields_match
    if type(match) is not bool:
        return _bound("RESULT_UNKNOWN", operation_id, idempotency_key, "SIMULATED")
    if match is False:
        return _bound(
            "BUSINESS_RESULT_MISMATCH", operation_id, idempotency_key, "SIMULATED"
        )
    return _bound("SIMULATED_READBACK", operation_id, idempotency_key, "SIMULATED")


def bind_module_transaction(port: TransactionPort | None) -> TransactionCode:
    """Ask the admitted transaction port. The offline port cannot open one."""
    if port is None or not port.available():
        return TransactionCode.DEPENDENCY_UNAVAILABLE
    return port.open_attempt()
