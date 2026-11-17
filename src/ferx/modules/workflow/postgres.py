"""PostgreSQL store for the installed C tables.

The runtime role inserts rows and updates the granted columns. It does not
change the migration. A later process reads committed rows with a new connection.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from uuid import UUID, uuid4

import psycopg


class LeaseConflict(Exception):
    """A second holder cannot take the same lease."""


class TaskNotOpen(Exception):
    """A paused task does not accept a new claim."""


class IdempotencyConflict(Exception):
    """The same key cannot be reused for a different target."""


class DigestMismatch(Exception):
    """A decision is not stored when the digest is not the preview digest."""


class RevisionConflict(Exception):
    """A claim is not stored when the target revision has moved."""


class NotConnected(Exception):
    """A live execution mode does not create a claim."""


class RecordOnlyBoundary(Exception):
    """Only action record on flow fixed.record-only can be issued."""


class PrincipalMissing(Exception):
    """The owner must already exist in D. C does not insert principals."""


class PermissionDenied(Exception):
    """A revoked principal is refused before any replay body is returned."""


class BindingMismatch(Exception):
    """Claim proof, lease, target, or digest does not match the operation."""


class HolderMismatch(Exception):
    """Only the current holder can move the operation."""


class StaleLease(Exception):
    """The lease is missing or already expired."""


class ApprovalExpired(Exception):
    """An expired approval does not create a claim."""


class ServiceDenied(Exception):
    """A service identity cannot approve."""


class GateRefusal(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class SchemaUnavailable(Exception):
    def __init__(self, relation: str) -> None:
        self.relation = relation
        super().__init__(relation)


class PostgresWorkflow:
    def __init__(self, database_url: str) -> None:
        self._url = _normalize(database_url)

    def mark_module_disabled(self, *, tenant_id: UUID) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            conn.execute(
                """
                insert into g_module_states (
                    tenant_id, module_id, state, revision, manifest_version
                )
                values (%s, 'C', 'DISABLED', 1, '0.1.0')
                on conflict (tenant_id, module_id) do update set state = 'DISABLED'
                """,
                (tenant_id,),
            )

    def refuse_closed_task(
        self, *, tenant_id: UUID, task_id: UUID, owner_principal_id: UUID
    ) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            state = conn.execute(
                """
                select state from g_module_states
                where tenant_id = %s and module_id = 'C'
                """,
                (tenant_id,),
            ).fetchone()
            if state is not None and state[0] == "DISABLED":
                raise GateRefusal("MODULE_DISABLED")
            if conn.execute(
                "select 1 from l_instance_profile where tenant_id = %s",
                (str(tenant_id),),
            ).fetchone() is None:
                raise GateRefusal("CONFIG_MISSING")
            _require_principal(conn, tenant_id, owner_principal_id)
            audit_ref = _audit(conn, tenant_id, action="create_task", object_id=task_id)
            conn.execute(
                """
                insert into c_task (
                    tenant_id, task_id, owner_principal_id, flow_key, state, audit_ref
                )
                values (%s, %s, %s, 'fixed.record-only', 'OPEN', %s)
                """,
                (tenant_id, task_id, owner_principal_id, audit_ref),
            )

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
    ) -> str:
        if action != "record" or flow_key != "fixed.record-only":
            raise RecordOnlyBoundary()
        if quantity < 1 or revision < 1 or not _hex64(param_digest):
            raise DigestMismatch()
        from ferx.modules.workflow.rules import binding_digest

        computed = binding_digest(
            target_ref=target_ref,
            action="record",
            param_digest=param_digest,
            quantity=quantity,
            revision=revision,
        )
        if bound_digest is not None and bound_digest != computed:
            raise DigestMismatch()
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            if principal_id is not None and _principal_kind(conn, tenant_id, principal_id) == "SERVICE":
                raise ServiceDenied()
            if _principal_kind(conn, tenant_id, owner_principal_id) is None:
                raise PrincipalMissing()
            task_audit = _audit(conn, tenant_id, action="create_task", object_id=task_id)
            conn.execute(
                """
                insert into c_task (
                    tenant_id, task_id, owner_principal_id, flow_key, state, audit_ref
                )
                values (%s, %s, %s, 'fixed.record-only', 'OPEN', %s)
                on conflict (tenant_id, task_id) do nothing
                """,
                (tenant_id, task_id, owner_principal_id, task_audit),
            )
            op_audit = _audit(conn, tenant_id, action="preview_action", object_id=operation_id)
            conn.execute(
                """
                insert into c_operation (
                    tenant_id, operation_id, task_id, state, target_ref, action,
                    param_digest, quantity, revision, bound_digest, origin_idempotency_key,
                    audit_ref
                )
                values (%s, %s, %s, 'AWAITING_DECISION', %s, 'record', %s, %s, %s, %s, %s, %s)
                """,
                (
                    tenant_id,
                    operation_id,
                    task_id,
                    target_ref,
                    param_digest,
                    quantity,
                    revision,
                    computed,
                    idempotency_key,
                    op_audit,
                ),
            )
            approval_audit = _audit(conn, tenant_id, action="decide_approval", object_id=approval_id)
            conn.execute(
                """
                insert into c_approval (
                    tenant_id, operation_id, approval_id, target_ref, action,
                    param_digest, quantity, revision, bound_digest, expires_at,
                    state, reusable, audit_ref
                )
                values (%s, %s, %s, %s, 'record', %s, %s, %s, %s, %s, 'APPROVED', false, %s)
                """,
                (
                    tenant_id,
                    operation_id,
                    approval_id,
                    target_ref,
                    param_digest,
                    quantity,
                    revision,
                    computed,
                    expires_at,
                    approval_audit,
                ),
            )
            decided = _audit(conn, tenant_id, action="decide_approval", object_id=operation_id)
            conn.execute(
                """
                update c_operation
                set state = 'APPROVED', approval_id = %s, approval_state = 'APPROVED',
                    approval_expires_at = %s, audit_ref = %s
                where tenant_id = %s and operation_id = %s
                """,
                (approval_id, expires_at, decided, tenant_id, operation_id),
            )
        return computed

    def audit_count(self, *, tenant_id: UUID) -> int:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            row = conn.execute(
                "select count(*) from d_audit_events where tenant_id = %s",
                (tenant_id,),
            ).fetchone()
        return 0 if row is None else int(row[0])

    def create_task(
        self,
        *,
        tenant_id: UUID,
        task_id: UUID,
        owner_principal_id: UUID,
        flow_key: str = "fixed.record-only",
    ) -> UUID:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            _require(conn, "c_task")
            _require_principal(conn, tenant_id, owner_principal_id)
            existing = conn.execute(
                "select audit_ref from c_task where tenant_id = %s and task_id = %s",
                (tenant_id, task_id),
            ).fetchone()
            if existing is not None:
                return UUID(str(existing[0]))
            audit_ref = _audit(conn, tenant_id, action="create_task", object_id=task_id)
            conn.execute(
                """
                insert into c_task (
                    tenant_id, task_id, owner_principal_id, flow_key, state, audit_ref
                )
                values (%s, %s, %s, %s, 'OPEN', %s)
                """,
                (tenant_id, task_id, owner_principal_id, flow_key, audit_ref),
            )
        return audit_ref

    def read_task(self, *, tenant_id: UUID, task_id: UUID) -> Mapping[str, object] | None:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            row = conn.execute(
                """
                select task_id, state, flow_key
                from c_task
                where tenant_id = %s and task_id = %s
                """,
                (tenant_id, task_id),
            ).fetchone()
        if row is None:
            return None
        return {"task_id": row[0], "state": row[1], "flow_key": row[2]}

    def claim(
        self,
        *,
        tenant_id: UUID,
        task_id: UUID,
        operation_id: UUID,
        approval_id: UUID,
        claim_id: UUID,
        intent_id: UUID,
        holder_id: str,
        lease_epoch: int,
        lease_expires_at: datetime,
        owner_principal_id: UUID,
        target_ref: str,
        param_digest: str,
        quantity: int,
        revision: int,
    ) -> None:
        """Insert the approved operation, approval, and claim together."""
        if quantity < 1 or revision < 1 or not _hex64(param_digest):
            raise DigestMismatch()
        from ferx.modules.workflow.rules import binding_digest

        computed = binding_digest(
            target_ref=target_ref,
            action="record",
            param_digest=param_digest,
            quantity=quantity,
            revision=revision,
        )
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            _require(conn, "c_operation")
            _require(conn, "c_claim")
            _require_principal(conn, tenant_id, owner_principal_id)
            task_audit = _audit(conn, tenant_id, action="create_task", object_id=task_id)
            conn.execute(
                """
                insert into c_task (
                    tenant_id, task_id, owner_principal_id, flow_key, state, audit_ref
                )
                values (%s, %s, %s, 'fixed.record-only', 'OPEN', %s)
                on conflict (tenant_id, task_id) do nothing
                """,
                (tenant_id, task_id, owner_principal_id, task_audit),
            )
            op_audit = _audit(conn, tenant_id, action="claim_authorization", object_id=operation_id)
            conn.execute(
                """
                insert into c_operation (
                    tenant_id, operation_id, task_id, state, target_ref, action,
                    param_digest, quantity, revision, bound_digest, origin_idempotency_key,
                    approval_id, approval_state, approval_expires_at, approval_reusable,
                    claim_proof_id, claim_state, holder_id, lease_epoch, lease_expires_at,
                    intent_id, intent_state, readback_state, audit_ref
                )
                values (
                    %s, %s, %s, 'CLAIMED', %s, 'record',
                    %s, %s, %s, %s, %s,
                    %s, 'APPROVED', %s, false,
                    %s, 'CLAIMED', %s, %s, %s,
                    %s, 'PERSISTED', 'NONE', %s
                )
                on conflict (tenant_id, operation_id) do nothing
                """,
                (
                    tenant_id,
                    operation_id,
                    task_id,
                    target_ref,
                    param_digest,
                    quantity,
                    revision,
                    computed,
                    uuid4(),
                    approval_id,
                    lease_expires_at,
                    claim_id,
                    holder_id,
                    lease_epoch,
                    lease_expires_at,
                    intent_id,
                    op_audit,
                ),
            )
            approval_audit = _audit(conn, tenant_id, action="decide_approval", object_id=approval_id)
            conn.execute(
                """
                insert into c_approval (
                    tenant_id, operation_id, approval_id, target_ref, action,
                    param_digest, quantity, revision, bound_digest, expires_at,
                    state, reusable, audit_ref
                )
                values (
                    %s, %s, %s, %s, 'record',
                    %s, %s, %s, %s, %s,
                    'APPROVED', false, %s
                )
                on conflict (tenant_id, approval_id) do nothing
                """,
                (
                    tenant_id,
                    operation_id,
                    approval_id,
                    target_ref,
                    param_digest,
                    quantity,
                    revision,
                    computed,
                    lease_expires_at,
                    approval_audit,
                ),
            )
            claim_audit = _audit(conn, tenant_id, action="claim_authorization", object_id=claim_id)
            conn.execute(
                """
                insert into c_claim (
                    tenant_id, operation_id, claim_proof_id, intent_id, holder_id,
                    lease_epoch, lease_expires_at, state, intent_state,
                    external_request_sent, audit_ref
                )
                values (%s, %s, %s, %s, %s, %s, %s, 'CLAIMED', 'PERSISTED', false, %s)
                on conflict (tenant_id, claim_proof_id) do nothing
                """,
                (
                    tenant_id,
                    operation_id,
                    claim_id,
                    intent_id,
                    holder_id,
                    lease_epoch,
                    lease_expires_at,
                    claim_audit,
                ),
            )

    def preview(
        self,
        *,
        tenant_id: UUID,
        task_id: UUID,
        operation_id: UUID,
        owner_principal_id: UUID,
        idempotency_key: UUID,
        target_ref: str,
        param_digest: str,
        quantity: int,
        revision: int,
    ) -> str:
        if quantity < 1 or revision < 1 or not _hex64(param_digest):
            raise DigestMismatch()
        from ferx.modules.workflow.rules import binding_digest

        computed = binding_digest(
            target_ref=target_ref,
            action="record",
            param_digest=param_digest,
            quantity=quantity,
            revision=revision,
        )
        payload_hash = hashlib.sha256(
            f"{target_ref}|{param_digest}|{quantity}|{revision}".encode()
        ).hexdigest()
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            prior = conn.execute(
                """
                select payload_hash, output from c_idempotency
                where tenant_id = %s and operation = 'preview_action' and idempotency_key = %s
                """,
                (tenant_id, idempotency_key),
            ).fetchone()
            _require_principal(conn, tenant_id, owner_principal_id)
            if prior is not None:
                if prior[0] != payload_hash:
                    raise IdempotencyConflict()
                stored = prior[1]
                if isinstance(stored, str):
                    stored = json.loads(stored)
                if isinstance(stored, dict) and stored.get("operation_id"):
                    return str(stored["operation_id"])
                return "REPLAYED"
            task_audit = _audit(conn, tenant_id, action="create_task", object_id=task_id)
            conn.execute(
                """
                insert into c_task (
                    tenant_id, task_id, owner_principal_id, flow_key, state, audit_ref
                )
                values (%s, %s, %s, 'fixed.record-only', 'OPEN', %s)
                on conflict (tenant_id, task_id) do nothing
                """,
                (tenant_id, task_id, owner_principal_id, task_audit),
            )
            audit_ref = _audit(conn, tenant_id, action="preview_action", object_id=operation_id)
            conn.execute(
                """
                insert into c_operation (
                    tenant_id, operation_id, task_id, state, target_ref, action,
                    param_digest, quantity, revision, bound_digest, origin_idempotency_key,
                    audit_ref
                )
                values (%s, %s, %s, 'AWAITING_DECISION', %s, 'record', %s, %s, %s, %s, %s, %s)
                """,
                (
                    tenant_id,
                    operation_id,
                    task_id,
                    target_ref,
                    param_digest,
                    quantity,
                    revision,
                    computed,
                    idempotency_key,
                    audit_ref,
                ),
            )
            ledger_audit = _audit(conn, tenant_id, action="preview_action", object_id=idempotency_key)
            conn.execute(
                """
                insert into c_idempotency (
                    tenant_id, operation, idempotency_key, payload_hash, kind, output, audit_ref
                )
                values (%s, 'preview_action', %s, %s, 'SUCCESS', %s::jsonb, %s)
                """,
                (
                    tenant_id,
                    idempotency_key,
                    payload_hash,
                    json.dumps({"operation_id": str(operation_id)}),
                    ledger_audit,
                ),
            )
        return "CREATED"

    def approve(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        approval_id: UUID,
        expires_at: datetime,
        bound_digest: str | None = None,
        principal_id: UUID | None = None,
    ) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            if principal_id is not None:
                kind = conn.execute(
                    """
                    select kind from d_principals
                    where tenant_id = %s and principal_id = %s
                    """,
                    (tenant_id, principal_id),
                ).fetchone()
                if kind is not None and kind[0] == "SERVICE":
                    raise ServiceDenied()
            stored = conn.execute(
                """
                select target_ref, param_digest, quantity, revision, bound_digest
                from c_operation
                where tenant_id = %s and operation_id = %s
                """,
                (tenant_id, operation_id),
            ).fetchone()
            if stored is None or (bound_digest is not None and stored[4] != bound_digest):
                raise DigestMismatch()
            audit_ref = _audit(conn, tenant_id, action="decide_approval", object_id=approval_id)
            conn.execute(
                """
                insert into c_approval (
                    tenant_id, operation_id, approval_id, target_ref, action,
                    param_digest, quantity, revision, bound_digest, expires_at,
                    state, reusable, audit_ref
                )
                values (%s, %s, %s, %s, 'record', %s, %s, %s, %s, %s, 'APPROVED', false, %s)
                """,
                (
                    tenant_id,
                    operation_id,
                    approval_id,
                    stored[0],
                    stored[1],
                    stored[2],
                    stored[3],
                    stored[4],
                    expires_at,
                    audit_ref,
                ),
            )
            op_audit = _audit(conn, tenant_id, action="decide_approval", object_id=operation_id)
            conn.execute(
                """
                update c_operation
                set state = 'APPROVED', approval_id = %s, approval_state = 'APPROVED',
                    approval_expires_at = %s, audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'AWAITING_DECISION'
                """,
                (approval_id, expires_at, op_audit, tenant_id, operation_id),
            )

    def reject(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        approval_id: UUID,
        expires_at: datetime,
    ) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            stored = conn.execute(
                """
                select target_ref, param_digest, quantity, revision, bound_digest
                from c_operation
                where tenant_id = %s and operation_id = %s
                """,
                (tenant_id, operation_id),
            ).fetchone()
            if stored is None:
                raise DigestMismatch()
            audit_ref = _audit(conn, tenant_id, action="decide_approval", object_id=approval_id)
            conn.execute(
                """
                insert into c_approval (
                    tenant_id, operation_id, approval_id, target_ref, action,
                    param_digest, quantity, revision, bound_digest, expires_at,
                    state, reusable, audit_ref
                )
                values (%s, %s, %s, %s, 'record', %s, %s, %s, %s, %s, 'REJECTED', false, %s)
                """,
                (
                    tenant_id,
                    operation_id,
                    approval_id,
                    stored[0],
                    stored[1],
                    stored[2],
                    stored[3],
                    stored[4],
                    expires_at,
                    audit_ref,
                ),
            )
            op_audit = _audit(conn, tenant_id, action="decide_approval", object_id=operation_id)
            conn.execute(
                """
                update c_operation
                set state = 'REJECTED', approval_id = %s, approval_state = 'REJECTED',
                    approval_expires_at = %s, audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'AWAITING_DECISION'
                """,
                (approval_id, expires_at, op_audit, tenant_id, operation_id),
            )

    def take_lease(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        claim_id: UUID,
        intent_id: UUID,
        holder_id: str,
        lease_epoch: int,
        lease_expires_at: datetime,
        expected_revision: int | None = None,
        execution_mode: str = "SIMULATED",
        now: datetime | None = None,
    ) -> None:
        if execution_mode != "SIMULATED":
            raise NotConnected()
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            if now is not None:
                expiry = conn.execute(
                    """
                    select approval_expires_at from c_operation
                    where tenant_id = %s and operation_id = %s
                    """,
                    (tenant_id, operation_id),
                ).fetchone()
                if expiry is None or expiry[0] is None or expiry[0] <= now:
                    raise ApprovalExpired()
            revision = conn.execute(
                "select revision from c_operation where tenant_id = %s and operation_id = %s",
                (tenant_id, operation_id),
            ).fetchone()
            if expected_revision is not None and (
                revision is None or int(revision[0]) != expected_revision
            ):
                raise RevisionConflict()
            task = conn.execute(
                """
                select task.state
                from c_operation operation
                join c_task task
                  on task.tenant_id = operation.tenant_id and task.task_id = operation.task_id
                where operation.tenant_id = %s and operation.operation_id = %s
                """,
                (tenant_id, operation_id),
            ).fetchone()
            if task is None or task[0] != "OPEN":
                raise TaskNotOpen()
            audit_ref = _audit(conn, tenant_id, action="claim_authorization", object_id=claim_id)
            conn.execute(
                """
                insert into c_claim (
                    tenant_id, operation_id, claim_proof_id, intent_id, holder_id,
                    lease_epoch, lease_expires_at, state, intent_state,
                    external_request_sent, audit_ref
                )
                values (%s, %s, %s, %s, %s, %s, %s, 'CLAIMED', 'PERSISTED', false, %s)
                """,
                (
                    tenant_id,
                    operation_id,
                    claim_id,
                    intent_id,
                    holder_id,
                    lease_epoch,
                    lease_expires_at,
                    audit_ref,
                ),
            )
            op_audit = _audit(conn, tenant_id, action="claim_authorization", object_id=operation_id)
            updated = conn.execute(
                """
                update c_operation
                set state = 'CLAIMED', claim_proof_id = %s, claim_state = 'CLAIMED',
                    holder_id = %s, lease_epoch = %s, lease_expires_at = %s,
                    intent_id = %s, intent_state = 'PERSISTED', audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'APPROVED'
                """,
                (
                    claim_id,
                    holder_id,
                    lease_epoch,
                    lease_expires_at,
                    intent_id,
                    op_audit,
                    tenant_id,
                    operation_id,
                ),
            ).rowcount
            if updated != 1:
                raise LeaseConflict()

    def submit(self, *, tenant_id: UUID, operation_id: UUID, holder_id: str, now: datetime) -> str:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            row = conn.execute(
                """
                select holder_id, lease_epoch, lease_expires_at, state
                from c_operation
                where tenant_id = %s and operation_id = %s
                """,
                (tenant_id, operation_id),
            ).fetchone()
            if row is not None and row[0] == holder_id and row[3] == "SIMULATED_RECORDED":
                return "REPLAYED"
            expires_at = None if row is None else row[2]
            if (
                row is None
                or row[0] != holder_id
                or row[3] != "CLAIMED"
                or not isinstance(expires_at, datetime)
                or expires_at <= now
            ):
                return "STALE"
            audit_ref = _audit(conn, tenant_id, action="submit_simulated_result", object_id=operation_id)
            claim_updated = conn.execute(
                """
                update c_claim
                set state = 'CONSUMED', audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'CLAIMED'
                """,
                (audit_ref, tenant_id, operation_id),
            ).rowcount
            approval_updated = conn.execute(
                """
                update c_approval
                set state = 'CONSUMED', audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'APPROVED'
                """,
                (audit_ref, tenant_id, operation_id),
            ).rowcount
            operation_updated = conn.execute(
                """
                update c_operation
                set state = 'SIMULATED_RECORDED', approval_state = 'CONSUMED',
                    claim_state = 'CONSUMED', audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'CLAIMED'
                """,
                (audit_ref, tenant_id, operation_id),
            ).rowcount
            if claim_updated != 1 or approval_updated != 1 or operation_updated != 1:
                raise BindingMismatch()
        return "SIMULATED_RECORDED"

    def consume_in(
        self,
        conn: psycopg.Connection[tuple[object, ...]] | None,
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
    ) -> str:
        """Consume inside the caller's transaction when conn is supplied."""
        if conn is None:
            with psycopg.connect(self._url) as owned, owned.transaction():
                _tenant(owned, tenant_id)
                return _consume(
                    owned,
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
        _tenant(conn, tenant_id)
        return _consume(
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

    def lose_response(
        self, *, tenant_id: UUID, operation_id: UUID, holder_id: str | None = None
    ) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            _move_unknown(conn, tenant_id, operation_id, holder_id)

    def keep_unknown(self, *, tenant_id: UUID, operation_id: UUID) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            audit_ref = _audit(conn, tenant_id, action="reconcile_operation", object_id=operation_id)
            conn.execute(
                """
                update c_operation
                set handling = 'NEEDS_HUMAN', audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'UNKNOWN'
                """,
                (audit_ref, tenant_id, operation_id),
            )

    def read_operation(self, *, tenant_id: UUID, operation_id: UUID) -> Mapping[str, object] | None:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            row = conn.execute(
                """
                select state, claim_state, intent_state, handling, approval_state, approval_id,
                       readback_state, lease_epoch, lease_expires_at, approval_expires_at,
                       target_ref, bound_digest, quantity, revision, task_id
                from c_operation
                where tenant_id = %s and operation_id = %s
                """,
                (tenant_id, operation_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "state": row[0],
            "claim_state": row[1],
            "intent_state": row[2],
            "handling": row[3],
            "approval_state": row[4],
            "approval_id": row[5],
            "readback_state": row[6],
            "lease_epoch": row[7],
            "lease_expires_at": row[8],
            "approval_expires_at": row[9],
            "target_ref": row[10],
            "bound_digest": row[11],
            "quantity": row[12],
            "revision": row[13],
            "task_id": row[14],
        }

    def read_task_operations(self, *, tenant_id: UUID, task_id: UUID) -> list[Mapping[str, object]]:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            rows = conn.execute(
                """
                select operation_id from c_operation
                where tenant_id = %s and task_id = %s
                order by operation_id
                """,
                (tenant_id, task_id),
            ).fetchall()
        found: list[Mapping[str, object]] = []
        for (operation_id,) in rows:
            row = self.read_operation(tenant_id=tenant_id, operation_id=operation_id)
            if row is not None:
                copied = dict(row)
                copied["operation_id"] = operation_id
                found.append(copied)
        return found

    def reconcile(
        self, *, tenant_id: UUID, operation_id: UUID, observed_digest: str
    ) -> str:
        if not _hex64(observed_digest):
            raise DigestMismatch()
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            current = conn.execute(
                """
                select state, bound_digest from c_operation
                where tenant_id = %s and operation_id = %s
                """,
                (tenant_id, operation_id),
            ).fetchone()
            if current is None:
                return "NOT_UNKNOWN"
            state, bound = current
            audit_ref = _audit(conn, tenant_id, action="reconcile_operation", object_id=operation_id)
            if state == "CLAIMED" and observed_digest != bound:
                conn.execute(
                    """
                    update c_claim
                    set intent_state = 'UNKNOWN', audit_ref = %s
                    where tenant_id = %s and operation_id = %s and state = 'CLAIMED'
                    """,
                    (audit_ref, tenant_id, operation_id),
                )
                conn.execute(
                    """
                    update c_operation
                    set state = 'UNKNOWN', intent_state = 'UNKNOWN',
                        readback_state = 'NOT_MATCH', handling = 'NEEDS_HUMAN',
                        audit_ref = %s
                    where tenant_id = %s and operation_id = %s and state = 'CLAIMED'
                    """,
                    (audit_ref, tenant_id, operation_id),
                )
                return "MOVED_UNKNOWN"
            if state != "UNKNOWN":
                return "NOT_UNKNOWN"
            if observed_digest == bound:
                conn.execute(
                    """
                    update c_operation
                    set state = 'SUCCEEDED', readback_state = 'MATCH', audit_ref = %s
                    where tenant_id = %s and operation_id = %s and state = 'UNKNOWN'
                      and bound_digest = %s
                    """,
                    (audit_ref, tenant_id, operation_id, observed_digest),
                )
                return "RECONCILED"
            conn.execute(
                """
                update c_operation
                set readback_state = 'NOT_MATCH', handling = 'NEEDS_HUMAN', audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'UNKNOWN'
                """,
                (audit_ref, tenant_id, operation_id),
            )
        return "BUSINESS_RESULT_MISMATCH"

    def resume(self, *, tenant_id: UUID, task_id: UUID) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            audit_ref = _audit(conn, tenant_id, action="resume_task", object_id=task_id)
            conn.execute(
                """
                update c_task
                set state = 'OPEN', audit_ref = %s
                where tenant_id = %s and task_id = %s and state = 'PAUSED'
                """,
                (audit_ref, tenant_id, task_id),
            )
            _retire_unused_approvals(conn, tenant_id, task_id, audit_ref)

    def cancel(self, *, tenant_id: UUID, task_id: UUID) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            audit_ref = _audit(conn, tenant_id, action="cancel_task", object_id=task_id)
            conn.execute(
                """
                update c_task
                set state = 'CANCELLED', audit_ref = %s
                where tenant_id = %s and task_id = %s and state in ('OPEN', 'PAUSED')
                """,
                (audit_ref, tenant_id, task_id),
            )
            _retire_unused_approvals(conn, tenant_id, task_id, audit_ref)

    def progress_count(self, *, tenant_id: UUID, task_id: UUID) -> int | None:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            rows = conn.execute(
                "select state from c_operation where tenant_id = %s and task_id = %s",
                (tenant_id, task_id),
            ).fetchall()
        if any(row[0] == "UNKNOWN" for row in rows):
            return None
        return len(rows)

    def dry_run(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        target_ref: str,
        bound_digest: str,
        expected_revision: int | None = None,
    ) -> Mapping[str, object]:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            before = conn.execute(
                """
                select state, quantity, revision, target_ref, bound_digest,
                       (select count(*) from c_idempotency where tenant_id = %s)
                from c_operation
                where tenant_id = %s and operation_id = %s
                """,
                (tenant_id, tenant_id, operation_id),
            ).fetchone()
        if before is None:
            return {"written": False, "matched": False}
        matched = before[3] == target_ref and before[4] == bound_digest
        stale = expected_revision is not None and int(before[2]) != expected_revision
        if not matched or stale:
            return {
                "stale": stale,
                "matched": matched,
                "written": False,
                "ledger_count": before[5],
                "external_request_sent": False,
            }
        return {
            "state": before[0],
            "quantity": before[1],
            "ledger_count": before[5],
            "written": False,
            "stale": False,
            "matched": True,
            "external_request_sent": False,
        }

    def read_enterprise(self, *, tenant_id: UUID) -> list[Mapping[str, object]]:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            rows = conn.execute(
                """
                select operation_id, state, claim_state, intent_state, handling, approval_state,
                       approval_id, readback_state, lease_epoch, lease_expires_at,
                       approval_expires_at, target_ref, bound_digest, quantity, revision, task_id
                from c_operation
                where tenant_id = %s
                order by operation_id
                """,
                (tenant_id,),
            ).fetchall()
        found: list[Mapping[str, object]] = []
        for row in rows:
            found.append(
                {
                    "operation_id": row[0],
                    "state": row[1],
                    "claim_state": row[2],
                    "intent_state": row[3],
                    "handling": row[4],
                    "approval_state": row[5],
                    "approval_id": row[6],
                    "readback_state": row[7],
                    "lease_epoch": row[8],
                    "lease_expires_at": row[9],
                    "approval_expires_at": row[10],
                    "target_ref": row[11],
                    "bound_digest": row[12],
                    "quantity": row[13],
                    "revision": row[14],
                    "task_id": row[15],
                }
            )
        return found

    def mark_not_sent(
        self,
        *,
        tenant_id: UUID,
        operation_id: UUID,
        evidence_ref: str,
        holder_id: str | None = None,
    ) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            if holder_id is not None and not _holder_matches(conn, tenant_id, operation_id, holder_id):
                raise HolderMismatch()
            audit_ref = _audit(conn, tenant_id, action="record_not_sent", object_id=operation_id)
            conn.execute(
                """
                update c_claim
                set state = 'RELEASED_NOT_SENT', audit_ref = %s
                where tenant_id = %s and operation_id = %s
                """,
                (audit_ref, tenant_id, operation_id),
            )
            conn.execute(
                """
                update c_approval
                set state = 'REVOKED', audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'APPROVED'
                """,
                (audit_ref, tenant_id, operation_id),
            )
            conn.execute(
                """
                update c_operation
                set state = 'FAILED_NOT_SENT', approval_state = 'REVOKED',
                    claim_state = 'RELEASED_NOT_SENT', not_sent_evidence_ref = %s,
                    audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'CLAIMED'
                """,
                (evidence_ref, audit_ref, tenant_id, operation_id),
            )

    def repreview(self, *, tenant_id: UUID, operation_id: UUID) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            audit_ref = _audit(conn, tenant_id, action="preview_action", object_id=operation_id)
            conn.execute(
                """
                update c_operation
                set state = 'AWAITING_DECISION', approval_id = null, approval_state = 'PENDING',
                    approval_expires_at = null, claim_proof_id = null, claim_state = 'UNCLAIMED',
                    holder_id = null, lease_epoch = null, lease_expires_at = null,
                    intent_id = null, intent_state = 'ABSENT', not_sent_evidence_ref = null,
                    handling = null, audit_ref = %s
                where tenant_id = %s and operation_id = %s and state = 'FAILED_NOT_SENT'
                """,
                (audit_ref, tenant_id, operation_id),
            )

    def pause(self, *, tenant_id: UUID, task_id: UUID) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            audit_ref = _audit(conn, tenant_id, action="pause_task", object_id=task_id)
            conn.execute(
                """
                update c_task
                set state = 'PAUSED', audit_ref = %s
                where tenant_id = %s and task_id = %s and state = 'OPEN'
                """,
                (audit_ref, tenant_id, task_id),
            )
            _retire_unused_approvals(conn, tenant_id, task_id, audit_ref)

    def task_without_audit_does_not_remain(
        self, *, tenant_id: UUID, task_id: UUID, owner_principal_id: UUID
    ) -> bool:
        """A task row that cannot point at an audit event is discarded."""
        with psycopg.connect(self._url) as conn:
            try:
                with conn.transaction():
                    _tenant(conn, tenant_id)
                    _require_principal(conn, tenant_id, owner_principal_id)
                    conn.execute(
                        """
                        insert into c_task (
                            tenant_id, task_id, owner_principal_id, flow_key, state, audit_ref
                        )
                        values (%s, %s, %s, 'fixed.record-only', 'OPEN', %s)
                        """,
                        (tenant_id, task_id, owner_principal_id, uuid4()),
                    )
            except psycopg.Error:
                return self.read_task(tenant_id=tenant_id, task_id=task_id) is None
        return False

    def read_claim(self, *, tenant_id: UUID, claim_id: UUID) -> Mapping[str, object] | None:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            row = conn.execute(
                """
                select state, intent_state, external_request_sent
                from c_claim
                where tenant_id = %s and claim_proof_id = %s
                """,
                (tenant_id, claim_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "state": row[0],
            "intent_state": row[1],
            "external_request_sent": row[2],
        }


def _normalize(database_url: str) -> str:
    prefix = "postgresql+psycopg://"
    if database_url.startswith(prefix):
        return "postgresql://" + database_url[len(prefix) :]
    return database_url


def _hex64(value: str) -> bool:
    return len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _principal_kind(
    conn: psycopg.Connection[tuple[object, ...]], tenant_id: UUID, principal_id: UUID
) -> str | None:
    row = conn.execute(
        "select kind from d_principals where tenant_id = %s and principal_id = %s",
        (tenant_id, principal_id),
    ).fetchone()
    if row is None:
        return None
    return str(row[0])


def _holder_matches(
    conn: psycopg.Connection[tuple[object, ...]],
    tenant_id: UUID,
    operation_id: UUID,
    holder_id: str,
) -> bool:
    row = conn.execute(
        "select holder_id from c_operation where tenant_id = %s and operation_id = %s",
        (tenant_id, operation_id),
    ).fetchone()
    return row is not None and row[0] == holder_id


def _move_unknown(
    conn: psycopg.Connection[tuple[object, ...]],
    tenant_id: UUID,
    operation_id: UUID,
    holder_id: str | None,
) -> None:
    if holder_id is not None and not _holder_matches(conn, tenant_id, operation_id, holder_id):
        raise HolderMismatch()
    audit_ref = _audit(conn, tenant_id, action="submit_simulated_result", object_id=operation_id)
    claim = conn.execute(
        """
        update c_claim
        set intent_state = 'UNKNOWN', audit_ref = %s
        where tenant_id = %s and operation_id = %s
        """,
        (audit_ref, tenant_id, operation_id),
    ).rowcount
    updated = conn.execute(
        """
        update c_operation
        set state = 'UNKNOWN', intent_state = 'UNKNOWN', audit_ref = %s
        where tenant_id = %s and operation_id = %s and state = 'CLAIMED'
        """,
        (audit_ref, tenant_id, operation_id),
    ).rowcount
    if holder_id is not None and (claim != 1 or updated != 1):
        raise HolderMismatch()


def _consume(
    conn: psycopg.Connection[tuple[object, ...]],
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
) -> str:
    row = conn.execute(
        """
        select holder_id, lease_epoch, lease_expires_at, state, target_ref, bound_digest,
               claim_proof_id, intent_id
        from c_operation
        where tenant_id = %s and operation_id = %s
        """,
        (tenant_id, operation_id),
    ).fetchone()
    if row is None:
        raise BindingMismatch()
    same = (
        row[0] == holder_id
        and row[1] == lease_epoch
        and row[4] == target_ref
        and row[5] == bound_digest
        and str(row[6]) == str(claim_proof_id)
        and str(row[7]) == str(intent_id)
    )
    if row[3] == "SIMULATED_RECORDED" and same:
        return "REPLAYED"
    if not same:
        raise BindingMismatch()
    expires_at = row[2]
    if row[3] != "CLAIMED" or not isinstance(expires_at, datetime) or expires_at <= now:
        raise StaleLease()
    audit_ref = _audit(conn, tenant_id, action="submit_simulated_result", object_id=operation_id)
    claim_updated = conn.execute(
        """
        update c_claim set state = 'CONSUMED', audit_ref = %s
        where tenant_id = %s and operation_id = %s and state = 'CLAIMED'
        """,
        (audit_ref, tenant_id, operation_id),
    ).rowcount
    approval_updated = conn.execute(
        """
        update c_approval set state = 'CONSUMED', audit_ref = %s
        where tenant_id = %s and operation_id = %s and state = 'APPROVED'
        """,
        (audit_ref, tenant_id, operation_id),
    ).rowcount
    operation_updated = conn.execute(
        """
        update c_operation
        set state = 'SIMULATED_RECORDED', approval_state = 'CONSUMED',
            claim_state = 'CONSUMED', audit_ref = %s
        where tenant_id = %s and operation_id = %s and state = 'CLAIMED'
        """,
        (audit_ref, tenant_id, operation_id),
    ).rowcount
    if claim_updated != 1 or approval_updated != 1 or operation_updated != 1:
        raise BindingMismatch()
    return "SIMULATED_RECORDED"


def _retire_unused_approvals(
    conn: psycopg.Connection[tuple[object, ...]],
    tenant_id: UUID,
    task_id: UUID,
    audit_ref: UUID,
) -> None:
    """Drop unused approvals. Leave UNKNOWN and an already claimed lease alone."""
    conn.execute(
        """
        update c_approval
        set state = 'REVOKED', audit_ref = %s
        where tenant_id = %s and state = 'APPROVED'
          and operation_id in (
            select operation_id from c_operation
            where tenant_id = %s and task_id = %s
              and state = 'APPROVED' and approval_state = 'APPROVED'
              and claim_state = 'UNCLAIMED'
          )
        """,
        (audit_ref, tenant_id, tenant_id, task_id),
    )
    conn.execute(
        """
        update c_operation
        set state = 'REVOKED', approval_state = 'REVOKED', audit_ref = %s
        where tenant_id = %s and task_id = %s
          and state = 'APPROVED' and approval_state = 'APPROVED'
          and claim_state = 'UNCLAIMED'
        """,
        (audit_ref, tenant_id, task_id),
    )


def _tenant(conn: psycopg.Connection[tuple[object, ...]], tenant_id: UUID) -> None:
    conn.execute("select set_config('ferx.tenant_id', %s, true)", (str(tenant_id),))


def _require(conn: psycopg.Connection[tuple[object, ...]], name: str) -> None:
    row = conn.execute("select to_regclass(%s)", (f"public.{name}",)).fetchone()
    if row is None or row[0] is None:
        raise SchemaUnavailable(name)


def _require_principal(
    conn: psycopg.Connection[tuple[object, ...]],
    tenant_id: UUID,
    principal_id: UUID,
) -> None:
    row = conn.execute(
        """
        select revoked from d_principals
        where tenant_id = %s and principal_id = %s
        """,
        (tenant_id, principal_id),
    ).fetchone()
    if row is None:
        raise PrincipalMissing()
    if row[0] is True:
        raise PermissionDenied()


def _audit(
    conn: psycopg.Connection[tuple[object, ...]],
    tenant_id: UUID,
    *,
    action: str,
    object_id: UUID,
) -> UUID:
    payload = {"action": action, "object_id": str(object_id)}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(raw.encode()).hexdigest()
    event_id = uuid4()
    conn.execute(
        """
        insert into d_audit_events (
            tenant_id, event_id, audit_ref, action, occurred_at, payload_digest, payload
        )
        values (%s, %s, %s, %s, clock_timestamp(), %s, %s::jsonb)
        """,
        (tenant_id, event_id, event_id, action, digest, raw),
    )
    return event_id
