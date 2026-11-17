"""Offline synthetic world for the E M2 tests (SYNTHETIC_TEST_FIXTURE).

Fake D/G/C/audit ports with counters. No database, network or session.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from ferx.modules.integration.m2 import (
    AuditRecord,
    AuditUnavailable,
    COperationView,
    OfflinePorts,
)
from ferx.modules.integration.runtime_pg import (
    HOLDER_ID,
    CProof,
    ExplicitSyntheticAdapter,
    WriteIntent,
    payload_digest,
    target_ref,
)
from ferx.modules.integration.s1 import TrustedContext

T1 = "11111111-1111-4111-8111-111111111111"
T2 = "22222222-2222-4222-8222-222222222222"
CALLER = "33333333-3333-4333-8333-333333333333"
NOW = datetime(2026, 10, 18, 12, 0, tzinfo=UTC)
FIELDS: tuple[tuple[str, str], ...] = (("status", "released"), ("qty", "5"))


def cid() -> str:
    return str(uuid.uuid4())


class FakeAudit:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], list[AuditRecord]] = {}
        self.appended: list[tuple[str, str]] = []
        self.fail_on: set[str] = set()
        self._lock = threading.Lock()

    def append(self, tenant_id: str, event: dict[str, object]) -> str:
        kind = str(event["event_type"])
        if kind in self.fail_on:
            raise AuditUnavailable(kind)
        payload = event["payload"]
        assert isinstance(payload, dict)
        op = str(event["entity_id"])
        assert event["tenant_id"] == tenant_id
        with self._lock:
            self._record(tenant_id, op, kind, event, payload)
        return str(event["event_id"])

    def _record(
        self,
        tenant_id: str,
        op: str,
        kind: str,
        event: dict[str, object],
        payload: dict[object, object],
    ) -> None:
        self.rows.setdefault((tenant_id, op), []).append(
            AuditRecord(
                event_type=kind,
                change_ref=str(payload["change_ref"]),
                parameter_digest=str(payload["parameter_digest"]),
                result=str(event["result"]),
                reason=str(payload["reason_ref"]).removeprefix("e.outcome:").upper(),
                target=str(payload["target_ref"]),
                base_revision=str(payload["base_revision"]),
                event_ref=str(event["event_id"]),
            )
        )
        self.appended.append((tenant_id, kind))

    def trail(self, tenant_id: str, operation_id: str) -> tuple[AuditRecord, ...]:
        with self._lock:
            return tuple(self.rows.get((tenant_id, operation_id), ()))


class FakeC:
    """C views (read-only for E) plus an injected transition port with counts."""

    def __init__(self) -> None:
        self.views: dict[tuple[str, str], COperationView] = {}
        self.consumed: dict[str, int] = {}
        self.unknown: dict[str, int] = {}

    def view(self, tenant_id: str, operation_id: str) -> COperationView | None:
        return self.views.get((tenant_id, operation_id))

    def consume(
        self,
        *,
        tenant_id: uuid.UUID,
        operation_id: uuid.UUID,
        holder_id: str,
        now: datetime,
    ) -> str:
        _ = (tenant_id, holder_id, now)
        key = str(operation_id)
        self.consumed[key] = self.consumed.get(key, 0) + 1
        return "SIMULATED_RECORDED" if self.consumed[key] == 1 else "ALREADY_CONSUMED"

    def mark_unknown(self, *, tenant_id: uuid.UUID, operation_id: uuid.UUID) -> None:
        _ = tenant_id
        key = str(operation_id)
        self.unknown[key] = self.unknown.get(key, 0) + 1

    def total_transitions(self) -> int:
        return sum(self.consumed.values()) + sum(self.unknown.values())


@dataclass
class World:
    tenant: str = T1
    switch: dict[str, str | None] = field(default_factory=dict)
    configured: dict[tuple[str, str], bool | None] = field(default_factory=dict)
    decisions: dict[tuple[str, str], str | None] = field(default_factory=dict)
    adapters: dict[tuple[str, str], object] = field(default_factory=dict)
    audit: FakeAudit = field(default_factory=FakeAudit)
    c: FakeC = field(default_factory=FakeC)
    now: datetime = NOW

    def ports(self, **overrides: object) -> OfflinePorts:
        base = OfflinePorts(
            connectors=self.adapters,
            switch=lambda t: self.switch.get(t, "ENABLED"),
            configured=lambda t, c: self.configured.get((t, c), True),
            permission=lambda t, who, action, c: self.decisions.get((t, c), "ALLOW"),
            c_view=self.c.view,
            audit=self.audit,
            c_transitions=self.c,
            clock=lambda: self.now,
        )
        return replace(base, **overrides)  # type: ignore[arg-type]

    def trusted(self, tenant: str | None = None) -> TrustedContext:
        return TrustedContext(enterprise_id=tenant or self.tenant, caller_id=CALLER)

    def add(
        self,
        adapter: object | None = None,
        *,
        tenant: str | None = None,
        connector_id: str | None = None,
        fields: tuple[tuple[str, str], ...] = FIELDS,
        operation_id: str | None = None,
        key: str | None = None,
        **view: object,
    ) -> WriteIntent:
        """Register a connector and a bound, claimed C operation; return the intent."""

        tenant = tenant or self.tenant
        connector = connector_id or cid()
        op = operation_id or cid()
        idem = key or cid()
        self.adapters[(tenant, connector)] = (
            adapter if adapter is not None else ExplicitSyntheticAdapter()
        )
        bound = COperationView(
            operation_id=op,
            tenant_id=tenant,
            state="CLAIMED",
            target_ref=target_ref(connector, "obj-1"),
            action="record",
            bound_digest=payload_digest(fields),
            idempotency_key=idem,
            approval_state="APPROVED",
            approval_expires_at=self.now + timedelta(minutes=5),
            claim_proof_id="proof-1",
            holder_id=HOLDER_ID,
            lease_epoch=1,
            lease_expires_at=self.now + timedelta(minutes=5),
            intent_state="PERSISTED",
            sent=False,
        )
        self.c.views[(tenant, op)] = replace(bound, **view)  # type: ignore[arg-type]
        return WriteIntent(
            connector_id=connector,
            object_ref="obj-1",
            operation_id=op,
            idempotency_key=idem,
            payload_fields=fields,
            expected_revision="rev-1",
            credential_ref=f"d:{tenant}:cred-1",
            proof=CProof("proof-1", 1),
        )


def adapter_of(
    world: World, intent: WriteIntent, tenant: str | None = None
) -> ExplicitSyntheticAdapter:
    found = world.adapters[(tenant or world.tenant, intent.connector_id)]
    assert type(found) is ExplicitSyntheticAdapter
    return found
