"""Process-local task store. Restart clears it. This is not PostgreSQL."""

from __future__ import annotations

from threading import Lock

from ferx.modules.workflow.ports import IdempotencyRecord, MemoryUnit


class InMemoryWorkflow:
    def __init__(self, unit: MemoryUnit | None = None) -> None:
        self.unit = unit if unit is not None else MemoryUnit()
        self.lock = Lock()

    def get_idempotency(
        self, tenant_id: str, operation: str, key: str
    ) -> IdempotencyRecord | None:
        with self.lock:
            return self.unit.idempotency.get((tenant_id, operation, key))
