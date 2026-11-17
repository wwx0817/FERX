"""F read-only view of one C claim cycle (prepared, not product wiring).

Shape mirrors Cursor's local, NOT fixed-delivered commit 08d78a0
(``RecordOnlyGateway.read_cycle(tenant_id, operation_id) -> CycleView``). F
imports no C code. ``read_snapshot`` keeps ``c.claim_cycle`` NOT_CHECKED:
08d78a0 reads one operation by id, while F readiness needs a tenant-level
cycle summary (in-flight / UNKNOWN / expired-lease counts) that C does not
expose yet.

The mapper never writes, never exposes holder or proof ids, and never turns a
missing or failing reader into a healthy entry.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Protocol

ENTRY = "c.claim_cycle"
_FIELDS = ("state", "approval_state", "claim_state", "intent_state", "handling")


class CCycleReader(Protocol):
    def read_cycle(
        self, *, tenant_id: uuid.UUID, operation_id: uuid.UUID
    ) -> object | None: ...


def _uuid(value: object) -> uuid.UUID | None:
    if type(value) is not str:
        return None
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    return parsed if str(parsed) == value else None


def observe_c_cycle(
    reader: object | None, *, tenant_id: object, operation_id: object
) -> Mapping[str, object]:
    """Redacted observation of one C operation cycle. Never raises."""

    method = getattr(reader, "read_cycle", None)
    if reader is None or not callable(method):
        return {
            "entry": ENTRY,
            "status": "NOT_CHECKED",
            "reason": f"REQUIRED_CHECK_NOT_RUN:{ENTRY}",
        }
    tenant, operation = _uuid(tenant_id), _uuid(operation_id)
    if tenant is None or operation is None:
        return {"entry": ENTRY, "status": "UNAVAILABLE", "reason": "VALIDATION_FAILED"}
    try:
        view = method(tenant_id=tenant, operation_id=operation)
    except Exception:  # noqa: BLE001 -- a provider failure is not health
        return {
            "entry": ENTRY,
            "status": "UNAVAILABLE",
            "reason": f"DEPENDENCY_UNAVAILABLE:{ENTRY}",
        }
    if view is None:
        return {
            "entry": ENTRY,
            "status": "UNAVAILABLE",
            "reason": "C_OPERATION_NOT_FOUND",
        }
    out: dict[str, object] = {}
    for name in _FIELDS:
        value = getattr(view, name, None)
        if value is not None and type(value) is not str:
            return {
                "entry": ENTRY,
                "status": "UNAVAILABLE",
                "reason": "C_CYCLE_UNREADABLE",
            }
        out[name] = value
    epoch = getattr(view, "lease_epoch", None)
    if epoch is not None and type(epoch) is not int:
        return {"entry": ENTRY, "status": "UNAVAILABLE", "reason": "C_CYCLE_UNREADABLE"}
    out["lease_epoch"] = epoch
    degraded = out["state"] == "UNKNOWN" or out["handling"] == "NEEDS_HUMAN"
    return {
        "entry": ENTRY,
        "status": "DEGRADED" if degraded else "UP",
        "reason": "C_OPERATION_UNKNOWN" if degraded else None,
        "cycle": out,
    }
