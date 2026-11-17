"""Ports L, E, and F call. They do not update C rows themselves.

Issuance binds the caller's target, digest, quantity, and revision. Consume can
run inside the caller's transaction. Publish is not a C action.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import psycopg

from ferx.modules.workflow.postgres import (
    BindingMismatch,
    PostgresWorkflow,
    RecordOnlyBoundary,
)


@dataclass(frozen=True)
class IssuedApproval:
    operation_id: UUID
    approval_id: UUID
    action: str
    flow_key: str
    target_ref: str
    param_digest: str
    quantity: int
    revision: int
    bound_digest: str


@dataclass(frozen=True)
class IssuedClaim:
    operation_id: UUID
    approval_id: UUID
    claim_proof_id: UUID
    intent_id: UUID
    holder_id: str
    lease_epoch: int
    intent_state: str
    external_request_sent: bool


@dataclass(frozen=True)
class CycleView:
    operation_id: UUID
    task_id: UUID
    state: str
    approval_state: str
    claim_state: str
    intent_state: str
    target_ref: str
    bound_digest: str
    quantity: int
    revision: int
    lease_epoch: int | None
    lease_expires_at: datetime | None
    approval_expires_at: datetime | None
    handling: str | None


@dataclass(frozen=True)
class EnterpriseCycles:
    tenant_id: UUID
    cycles: tuple[CycleView, ...]
    counts: dict[str, int]


class RecordOnlyGateway:
    """C-owned issuance, claim, consume, readback, dry run, and cycle view."""

    def __init__(self, database_url: str) -> None:
        self._store = PostgresWorkflow(database_url)

    def issue_record_approval(
        self,
        *,
        tenant_id: UUID,
        task_id: UUID,
        operation_id: UUID,
        approval_id: UUID,
        owner_principal_id: UUID,
        expires_at: datetime,
        idempotency_key: UUID,
        target_ref: str,
        param_digest: str,
        quantity: int,
        revision: int,
        action: str = "record",
        flow_key: str = "fixed.record-only",
        principal_id: UUID | None = None,
        bound_digest: str | None = None,
    ) -> IssuedApproval:
        stored = self._store.issue_record_approval(
            tenant_id=tenant_id,
            task_id=task_id,
            operation_id=operation_id,
            approval_id=approval_id,
            owner_principal_id=owner_principal_id,
            expires_at=expires_at,
            idempotency_key=idempotency_key,
            target_ref=target_ref,
            param_digest=param_digest,
            quantity=quantity,
            revision=revision,
            action=action,
            flow_key=flow_key,
            principal_id=principal_id,
            bound_digest=bound_digest,
        )
        return IssuedApproval(
            operation_id=operation_id,
            approval_id=approval_id,
            action="record",
            flow_key="fixed.record-only",
            target_ref=target_ref,
            param_digest=param_digest,
            quantity=quantity,
            revision=revision,
            bound_digest=stored,
        )

    def claim(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        approval_id: UUID,
        claim_id: UUID,
        intent_id: UUID,
        holder_id: str,
        lease_epoch: int,
        lease_expires_at: datetime,
        now: datetime,
        expected_revision: int,
    ) -> IssuedClaim:
        current = self._store.read_operation(tenant_id=tenant_id, operation_id=operation_id)
        if current is None or str(current["approval_id"]) != str(approval_id):
            raise RecordOnlyBoundary()
        self._store.take_lease(
            tenant_id=tenant_id,
            operation_id=operation_id,
            claim_id=claim_id,
            intent_id=intent_id,
            holder_id=holder_id,
            lease_epoch=lease_epoch,
            lease_expires_at=lease_expires_at,
            expected_revision=expected_revision,
            now=now,
        )
        return IssuedClaim(
            operation_id=operation_id,
            approval_id=approval_id,
            claim_proof_id=claim_id,
            intent_id=intent_id,
            holder_id=holder_id,
            lease_epoch=lease_epoch,
            intent_state="PERSISTED",
            external_request_sent=False,
        )

    def consume(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        claim_proof_id: UUID,
        intent_id: UUID,
        holder_id: str,
        lease_epoch: int,
        target_ref: str,
        bound_digest: str,
        now: datetime,
        conn: psycopg.Connection[tuple[object, ...]] | None = None,
    ) -> str:
        return self._store.consume_in(
            conn,
            tenant_id=tenant_id,
            operation_id=operation_id,
            claim_proof_id=claim_proof_id,
            intent_id=intent_id,
            holder_id=holder_id,
            lease_epoch=lease_epoch,
            target_ref=target_ref,
            bound_digest=bound_digest,
            now=now,
        )

    def consume_in_transaction(
        self,
        cursor: psycopg.Cursor[tuple[object, ...]] | psycopg.Connection[tuple[object, ...]],
        *,
        tenant_id: str | UUID,
        operation_id: str | UUID,
        claim_proof_id: str | UUID,
        holder_id: str,
        lease_epoch: int,
        target_ref: str,
        bound_digest: str,
    ) -> str:
        """L calls this with its own cursor. C does not commit."""
        tenant = UUID(str(tenant_id))
        operation = UUID(str(operation_id))
        proof = UUID(str(claim_proof_id))
        cursor.execute(
            "select set_config('ferx.tenant_id', %s, true)",
            (str(tenant),),
        ).fetchone()
        found = cursor.execute(
            """
            select intent_id from c_claim
            where tenant_id = %s and operation_id = %s and claim_proof_id = %s
            """,
            (tenant, operation, proof),
        ).fetchone()
        if found is None or found[0] is None:
            raise BindingMismatch()
        intent = found[0] if isinstance(found[0], UUID) else UUID(str(found[0]))
        return self._store.consume_in(
            cursor if isinstance(cursor, psycopg.Connection) else cursor.connection,
            tenant_id=tenant,
            operation_id=operation,
            claim_proof_id=proof,
            intent_id=intent,
            holder_id=holder_id,
            lease_epoch=lease_epoch,
            target_ref=target_ref,
            bound_digest=bound_digest,
            now=datetime.now(UTC),
        )

    def mark_unknown(
        self, *, tenant_id: UUID, operation_id: UUID, holder_id: str
    ) -> None:
        self._store.lose_response(
            tenant_id=tenant_id, operation_id=operation_id, holder_id=holder_id
        )

    def mark_not_sent(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        evidence_ref: str,
        holder_id: str,
    ) -> None:
        self._store.mark_not_sent(
            tenant_id=tenant_id,
            operation_id=operation_id,
            evidence_ref=evidence_ref,
            holder_id=holder_id,
        )

    def reconcile(
        self, *, tenant_id: UUID, operation_id: UUID, observed_digest: str
    ) -> str:
        return self._store.reconcile(
            tenant_id=tenant_id,
            operation_id=operation_id,
            observed_digest=observed_digest,
        )

    def dry_run(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        target_ref: str,
        bound_digest: str,
        expected_revision: int | None = None,
    ) -> dict[str, object]:
        return dict(
            self._store.dry_run(
                tenant_id=tenant_id,
                operation_id=operation_id,
                target_ref=target_ref,
                bound_digest=bound_digest,
                expected_revision=expected_revision,
            )
        )

    def read_cycle(self, *, tenant_id: UUID, operation_id: UUID) -> CycleView | None:
        found = self._store.read_operation(tenant_id=tenant_id, operation_id=operation_id)
        if found is None:
            return None
        return _view(operation_id, found)

    def read_cycles(self, *, tenant_id: UUID, task_id: UUID) -> list[CycleView]:
        rows = self._store.read_task_operations(tenant_id=tenant_id, task_id=task_id)
        return [_view(row["operation_id"], row) for row in rows]

    def read_enterprise(self, *, tenant_id: UUID) -> EnterpriseCycles:
        rows = self._store.read_enterprise(tenant_id=tenant_id)
        cycles = tuple(_view(row["operation_id"], row) for row in rows)
        counts: dict[str, int] = {}
        for cycle in cycles:
            counts[cycle.state] = counts.get(cycle.state, 0) + 1
        return EnterpriseCycles(tenant_id=tenant_id, cycles=cycles, counts=counts)


def _view(operation_id: object, found: Mapping[str, object]) -> CycleView:
    row: dict[str, object] = dict(found)
    epoch = row.get("lease_epoch")
    lease_expires = row["lease_expires_at"]
    approval_expires = row["approval_expires_at"]
    task_id = row["task_id"]
    return CycleView(
        operation_id=operation_id if isinstance(operation_id, UUID) else UUID(str(operation_id)),
        task_id=task_id if isinstance(task_id, UUID) else UUID(str(task_id)),
        state=str(row["state"]),
        approval_state=str(row["approval_state"]),
        claim_state=str(row["claim_state"]),
        intent_state=str(row["intent_state"]),
        target_ref=str(row["target_ref"]),
        bound_digest=str(row["bound_digest"]),
        quantity=int(str(row["quantity"])),
        revision=int(str(row["revision"])),
        lease_epoch=None if epoch is None else int(str(epoch)),
        lease_expires_at=lease_expires if isinstance(lease_expires, datetime) else None,
        approval_expires_at=approval_expires if isinstance(approval_expires, datetime) else None,
        handling=None if row["handling"] is None else str(row["handling"]),
    )
