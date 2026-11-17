"""Offline task, approval, claim, and recovery service for module C.

Database verification is out of scope. This service does not open PostgreSQL,
an embedded database, or a connector.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

from ferx.modules.workflow.errors import error_envelope, success_envelope
from ferx.modules.workflow.memory import InMemoryWorkflow
from ferx.modules.workflow.ports import (
    AuditPort,
    ClockPort,
    EvidencePort,
    IdempotencyRecord,
    IdentityPort,
    ModuleGatePort,
    OperationRecord,
    ProfilePort,
    ReadbackPort,
    SubmitPolicy,
    TargetRevisionPort,
    TaskRecord,
    TrustedContext,
)
from ferx.modules.workflow.rules import FLOWS, LEASE_SECONDS, binding_digest

_MAX_BODY = 1024 * 1024
_UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_RECORDED = "RECORDED"
_RESPONSE_LOST = "RESPONSE_LOST"
_AUDIT_FIELDS = ("operation", "tenant_id", "object_id", "outcome", "trace_id")


@dataclass
class _Bound:
    target_ref: str
    action: str
    param_digest: str
    quantity: int
    revision: int


@dataclass
class _Ready:
    trace_id: str
    context: TrustedContext
    fields: dict[str, object]


class _SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class _EchoRevisions:
    def current(self, tenant_id: str, target_ref: str) -> int | None:
        del tenant_id, target_ref
        return None


class _NoReadback:
    def read(self, operation_id: str) -> str | None:
        del operation_id
        return None


class _NoEvidence:
    def proves_not_sent(self, evidence_ref: str) -> bool:
        del evidence_ref
        return False


class _RecordedSubmit:
    def outcome(self, operation: str) -> str:
        del operation
        return _RECORDED


class WorkflowService:
    """Fixed flows, one-time simulated claims, and unknown recovery."""

    def __init__(
        self,
        repository: InMemoryWorkflow,
        *,
        identity: IdentityPort,
        gate: ModuleGatePort,
        profiles: ProfilePort,
        audit: AuditPort | None,
        clock: ClockPort | None = None,
        revisions: TargetRevisionPort | None = None,
        readback: ReadbackPort | None = None,
        evidence: EvidencePort | None = None,
        submit_policy: SubmitPolicy | None = None,
    ) -> None:
        self.repository = repository
        self.identity = identity
        self.gate = gate
        self.profiles = profiles
        self.audit = audit
        self.clock = clock if clock is not None else _SystemClock()
        self.revisions = revisions if revisions is not None else _EchoRevisions()
        self.readback = readback if readback is not None else _NoReadback()
        self.evidence = evidence if evidence is not None else _NoEvidence()
        self.submit_policy = submit_policy if submit_policy is not None else _RecordedSubmit()

    def create_task(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body,
            presented,
            raw_body_size,
            allowed={"enterprise_id", "idempotency_key", "approval_ref", "flow_key"},
        )
        if isinstance(ready, dict):
            return ready
        flow = ready.fields.get("flow_key")
        if not isinstance(flow, str) or flow not in FLOWS:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="UNKNOWN_FLOW", field="flow_key")
        if self._bad_approval(body):
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="APPROVAL_NOT_ACCEPTED", field="approval_ref")
        profile = self.profiles.load(ready.context.tenant_id)
        if profile is not None and profile.production and ready.context.test_identity:
            return self._fail("TEST_IDENTITY_REJECTED", ready.trace_id, reason="TEST_IDENTITY_REJECTED")
        decision = self._permit(ready, "c.task.create")
        if isinstance(decision, dict):
            return decision
        if self._timed_out("create_task"):
            return self._timeout(ready.trace_id)
        payload = {"flow_key": flow}
        replay = self._idempotency(ready, "create_task", payload)
        if isinstance(replay, dict):
            return replay
        task_id = str(uuid.uuid4())
        output = {"result_kind": "CREATED", "task_id": task_id, "task_state": "OPEN"}
        if not self._audit(ready, operation="create_task", object_id=task_id, outcome="CREATED"):
            return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
        with self.repository.lock:
            if self._stored(ready, "create_task", payload) is not None:
                return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="IDEMPOTENCY_CONFLICT")
            self.repository.unit.tasks[task_id] = TaskRecord(
                task_id=task_id,
                tenant_id=ready.context.tenant_id,
                owner_principal_id=ready.context.principal_id,
                flow_key=flow,
                state="OPEN",
            )
            self._remember(ready, "create_task", payload, output)
        return self._ok(ready.trace_id, output)

    def preview_action(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body,
            presented,
            raw_body_size,
            allowed={
                "task_id",
                "idempotency_key",
                "operation_id",
                "target_ref",
                "action",
                "param_digest",
                "expected_revision",
                "quantity",
            },
            revision_name="expected_revision",
        )
        if isinstance(ready, dict):
            return ready
        parsed = self._binding(ready, body)
        if isinstance(parsed, dict):
            return parsed
        decision = self._permit(ready, "c.operation.preview")
        if isinstance(decision, dict):
            return decision
        task = self._task(ready, cast(str, ready.fields["task_id"]))
        if isinstance(task, dict):
            return task
        if task.state != "OPEN":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="TASK_NOT_OPEN")
        if parsed.action not in FLOWS[task.flow_key]:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="ACTION_NOT_IN_FLOW", field="action")
        current = self.revisions.current(ready.context.tenant_id, parsed.target_ref)
        if current is not None and current != parsed.revision:
            return self._fail("STALE_REVISION", ready.trace_id, reason="STALE_REVISION")
        supplied = body.get("operation_id")
        payload = {
            "action": parsed.action,
            "expected_revision": parsed.revision,
            "operation_id": supplied if isinstance(supplied, str) else None,
            "param_digest": parsed.param_digest,
            "quantity": parsed.quantity,
            "target_ref": parsed.target_ref,
            "task_id": task.task_id,
        }
        replay = self._idempotency(ready, "preview_action", payload)
        if isinstance(replay, dict):
            return replay
        existing: OperationRecord | None = None
        if isinstance(supplied, str):
            existing = self.repository.unit.operations.get(supplied)
            if existing is None or existing.tenant_id != ready.context.tenant_id:
                return self._fail("NO_RECORD", ready.trace_id, reason="OPERATION_NOT_IN_TENANT")
            if existing.task_id != task.task_id or existing.state != "FAILED_NOT_SENT":
                return self._fail("VALIDATION_FAILED", ready.trace_id, reason="OPERATION_NOT_REPREVIEWABLE")
        operation_id = existing.operation_id if existing is not None else str(uuid.uuid4())
        digest = binding_digest(
            target_ref=parsed.target_ref,
            action=parsed.action,
            param_digest=parsed.param_digest,
            quantity=parsed.quantity,
            revision=parsed.revision,
        )
        output = {
            "result_kind": "PREVIEWED",
            "operation_id": operation_id,
            "preview_text": f"PREVIEW {parsed.action} x{parsed.quantity}",
            "consumed": False,
        }
        if not self._audit(ready, operation="preview_action", object_id=operation_id, outcome="PREVIEWED"):
            return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
        with self.repository.lock:
            if existing is None:
                self.repository.unit.operations[operation_id] = OperationRecord(
                    operation_id=operation_id,
                    tenant_id=ready.context.tenant_id,
                    task_id=task.task_id,
                    state="AWAITING_DECISION",
                    target_ref=parsed.target_ref,
                    action=parsed.action,
                    param_digest=parsed.param_digest,
                    quantity=parsed.quantity,
                    revision=parsed.revision,
                    bound_digest=digest,
                    origin_idempotency_key=cast(str, ready.fields["idempotency_key"]),
                )
            else:
                existing.state = "AWAITING_DECISION"
                existing.target_ref = parsed.target_ref
                existing.action = parsed.action
                existing.param_digest = parsed.param_digest
                existing.quantity = parsed.quantity
                existing.revision = parsed.revision
                existing.bound_digest = digest
                existing.approval_id = None
                existing.approval_state = "PENDING"
            self._remember(ready, "preview_action", payload, output)
        return self._ok(ready.trace_id, output)

    def dry_run_action(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body,
            presented,
            raw_body_size,
            allowed={"operation_id", "target_ref", "action", "param_digest", "expected_revision"},
            revision_name="expected_revision",
        )
        if isinstance(ready, dict):
            return ready
        parsed = self._binding(ready, body, quantity_required=False)
        if isinstance(parsed, dict):
            return parsed
        decision = self._permit(ready, "c.operation.dry_run")
        if isinstance(decision, dict):
            return decision
        found = self._need(ready, cast(str, ready.fields["operation_id"]))
        if isinstance(found, dict):
            return found
        if (
            found.target_ref != parsed.target_ref
            or found.action != parsed.action
            or found.param_digest != parsed.param_digest
        ):
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="BINDING_MISMATCH")
        if found.revision != parsed.revision or self._revision_drift(
            ready.context.tenant_id, found.target_ref, found.revision
        ):
            return self._fail("STALE_REVISION", ready.trace_id, reason="STALE_REVISION")
        before = (found.state, found.claim_state, found.approval_state, len(self.repository.unit.idempotency))
        if not self._audit(ready, operation="dry_run_action", object_id=found.operation_id, outcome="IMPACT_CALCULATED"):
            return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
        impacts: list[dict[str, object]] = []
        if found.action == "record":
            impacts.append(
                {
                    "target_ref": found.target_ref,
                    "field": "quantity",
                    "after": found.quantity,
                }
            )
        after = (found.state, found.claim_state, found.approval_state, len(self.repository.unit.idempotency))
        if before != after:
            return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="DRY_RUN_MUTATED")
        return self._ok(
            ready.trace_id,
            {
                "result_kind": "IMPACT_CALCULATED",
                "impacts": impacts,
                "business_state_changed": False,
                "ledger_written": False,
                "authorization_consumed": False,
                "external_request_sent": False,
            },
        )

    def decide_approval(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body,
            presented,
            raw_body_size,
            allowed={"operation_id", "decision", "idempotency_key", "bound_digest", "expires_at"},
        )
        if isinstance(ready, dict):
            return ready
        if ready.context.service_identity:
            return self._fail("PERMISSION_DENIED", ready.trace_id, reason="SERVICE_CANNOT_APPROVE")
        decision_name = body.get("decision")
        if decision_name not in {"APPROVE", "REJECT"}:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="BAD_ENUM", field="decision")
        digest = body.get("bound_digest")
        expires = body.get("expires_at")
        expires_at = _parse_time(expires) if isinstance(expires, str) else None
        if not isinstance(digest, str) or digest == "" or expires_at is None:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED", field="bound_digest")
        permit = self._permit(ready, "c.operation.decide")
        if isinstance(permit, dict):
            return permit
        found = self._need(ready, cast(str, ready.fields["operation_id"]))
        if isinstance(found, dict):
            return found
        payload = {
            "bound_digest": digest,
            "decision": decision_name,
            "expires_at": expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "operation_id": found.operation_id,
        }
        replay = self._idempotency(ready, "decide_approval", payload)
        if isinstance(replay, dict):
            return replay
        if found.bound_digest != digest:
            return self._fail("APPROVAL_STALE", ready.trace_id, reason="DIGEST_MISMATCH")
        if expires_at <= self.clock.now():
            return self._fail("APPROVAL_EXPIRED", ready.trace_id, reason="APPROVAL_EXPIRED")
        if self._revision_drift(ready.context.tenant_id, found.target_ref, found.revision):
            return self._fail("STALE_REVISION", ready.trace_id, reason="STALE_REVISION")
        if found.state != "AWAITING_DECISION":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="OPERATION_NOT_AWAITING")
        approval_id = str(uuid.uuid4())
        approved = decision_name == "APPROVE"
        outcome = "APPROVED" if approved else "REJECTED"
        output = {
            "result_kind": outcome,
            "approval_id": approval_id,
            "operation_id": found.operation_id,
        }
        with self.repository.lock:
            if found.bound_digest != digest:
                return self._fail("APPROVAL_STALE", ready.trace_id, reason="DIGEST_MISMATCH")
            if expires_at <= self.clock.now():
                return self._fail("APPROVAL_EXPIRED", ready.trace_id, reason="APPROVAL_EXPIRED")
            if self._revision_drift(ready.context.tenant_id, found.target_ref, found.revision):
                return self._fail("STALE_REVISION", ready.trace_id, reason="STALE_REVISION")
            if found.state != "AWAITING_DECISION":
                return self._fail("VALIDATION_FAILED", ready.trace_id, reason="OPERATION_NOT_AWAITING")
            if not self._audit(ready, operation="decide_approval", object_id=approval_id, outcome=outcome):
                return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
            found.approval_id = approval_id
            found.approval_state = outcome
            found.approval_expires_at = str(payload["expires_at"])
            found.approval_reusable = False
            found.state = outcome
            self._remember(ready, "decide_approval", payload, output)
        return self._ok(ready.trace_id, output)

    def revoke_approval(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body,
            presented,
            raw_body_size,
            allowed={"operation_id", "approval_id", "idempotency_key"},
        )
        if isinstance(ready, dict):
            return ready
        if ready.context.service_identity:
            return self._fail("PERMISSION_DENIED", ready.trace_id, reason="SERVICE_CANNOT_APPROVE")
        approval_id = body.get("approval_id")
        if not isinstance(approval_id, str) or approval_id == "":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED", field="approval_id")
        permit = self._permit(ready, "c.approval.revoke")
        if isinstance(permit, dict):
            return permit
        found = self._need(ready, cast(str, ready.fields["operation_id"]))
        if isinstance(found, dict):
            return found
        payload = {"approval_id": approval_id, "operation_id": found.operation_id}
        replay = self._idempotency(ready, "revoke_approval", payload)
        if isinstance(replay, dict):
            return replay
        if found.approval_id != approval_id:
            return self._fail("NO_RECORD", ready.trace_id, reason="APPROVAL_NOT_ON_OPERATION")
        if found.approval_state == "CONSUMED" or found.claim_state == "CONSUMED":
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="ALREADY_CONSUMED")
        if found.approval_state == "REVOKED":
            return self._fail("APPROVAL_REVOKED", ready.trace_id, reason="APPROVAL_REVOKED")
        if found.approval_state != "APPROVED" or found.claim_state != "UNCLAIMED":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="APPROVAL_NOT_REVOCABLE")
        output = {
            "result_kind": "REVOKED",
            "approval_id": approval_id,
            "operation_id": found.operation_id,
            "external_request_sent": False,
            "new_steps_started": False,
        }
        with self.repository.lock:
            blocked = self._revoke_blocked(found, ready)
            if blocked is not None:
                return blocked
            if not self._audit(ready, operation="revoke_approval", object_id=approval_id, outcome="REVOKED"):
                return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
            found.approval_state = "REVOKED"
            found.approval_reusable = False
            found.state = "REVOKED"
            self._remember(ready, "revoke_approval", payload, output)
        return self._ok(ready.trace_id, output)

    def claim_authorization(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body,
            presented,
            raw_body_size,
            allowed={"operation_id", "approval_id", "idempotency_key", "holder_id", "execution_mode"},
        )
        if isinstance(ready, dict):
            return ready
        mode = body.get("execution_mode")
        holder = body.get("holder_id")
        approval_id = body.get("approval_id")
        if mode == "":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED", field="execution_mode")
        if not isinstance(holder, str) or holder == "" or not isinstance(approval_id, str) or approval_id == "":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED")
        permit = self._permit(ready, "c.operation.claim")
        if isinstance(permit, dict):
            return permit
        found = self._need(ready, cast(str, ready.fields["operation_id"]))
        if isinstance(found, dict):
            return found
        task = self.repository.unit.tasks.get(found.task_id)
        if task is None or task.state != "OPEN":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="TASK_NOT_OPEN")
        if mode != "SIMULATED":
            return self._fail("NOT_CONNECTED", ready.trace_id, reason="EXECUTION_NOT_CONNECTED")
        payload = {
            "approval_id": approval_id,
            "execution_mode": "SIMULATED",
            "holder_id": holder,
            "operation_id": found.operation_id,
        }
        replay = self._idempotency(ready, "claim_authorization", payload)
        if isinstance(replay, dict):
            return replay
        if found.approval_id != approval_id:
            return self._fail("NO_RECORD", ready.trace_id, reason="APPROVAL_NOT_ON_OPERATION")
        if found.approval_state == "REJECTED":
            return self._fail("APPROVAL_REJECTED", ready.trace_id, reason="APPROVAL_REJECTED")
        if found.approval_state == "CONSUMED" or found.claim_state == "CONSUMED":
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="ALREADY_CONSUMED")
        if found.approval_state == "REVOKED":
            return self._fail("APPROVAL_REVOKED", ready.trace_id, reason="APPROVAL_REVOKED")
        if found.approval_state != "APPROVED":
            return self._fail("APPROVAL_STALE", ready.trace_id, reason="APPROVAL_NOT_APPROVED")
        expires = _parse_time(found.approval_expires_at or "")
        if expires is None or expires <= self.clock.now():
            return self._fail("APPROVAL_EXPIRED", ready.trace_id, reason="APPROVAL_EXPIRED")
        if self._revision_drift(ready.context.tenant_id, found.target_ref, found.revision):
            return self._fail("APPROVAL_STALE", ready.trace_id, reason="STALE_REVISION")
        if found.state == "CLAIMED" or found.claim_state == "CLAIMED":
            return self._fail("CLAIM_CONFLICT", ready.trace_id, reason="CLAIM_CONFLICT")
        if found.state != "APPROVED":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="OPERATION_NOT_APPROVED")
        claim_id = str(uuid.uuid4())
        intent_id = str(uuid.uuid4())
        lease_end = self.clock.now() + timedelta(seconds=LEASE_SECONDS)
        output = {
            "result_kind": "CLAIMED",
            "claim_proof_id": claim_id,
            "intent_id": intent_id,
            "operation_id": found.operation_id,
            "lease_epoch": 1,
            "lease_expires_at": _stamp(lease_end),
            "holder_id": holder,
            "approval_state": "APPROVED",
            "external_request_sent": False,
        }
        with self.repository.lock:
            blocked = self._claim_blocked(found, ready, approval_id)
            if blocked is not None:
                return blocked
            if not self._audit(ready, operation="claim_authorization", object_id=claim_id, outcome="CLAIMED"):
                return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
            found.state = "CLAIMED"
            found.claim_state = "CLAIMED"
            found.claim_proof_id = claim_id
            found.intent_id = intent_id
            found.intent_state = "PERSISTED"
            found.holder_id = holder
            found.lease_epoch = 1
            found.lease_expires_at = cast(str, output["lease_expires_at"])
            self._remember(ready, "claim_authorization", payload, output)
        return self._ok(ready.trace_id, output)

    def submit_simulated_result(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body,
            presented,
            raw_body_size,
            allowed={
                "operation_id",
                "claim_proof_id",
                "intent_id",
                "lease_epoch",
                "holder_id",
                "idempotency_key",
            },
        )
        if isinstance(ready, dict):
            return ready
        epoch = body.get("lease_epoch")
        if type(epoch) is not int or epoch < 1:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED", field="lease_epoch")
        holder = body.get("holder_id")
        claim_id = body.get("claim_proof_id")
        intent_id = body.get("intent_id")
        if not all(isinstance(item, str) and item != "" for item in (holder, claim_id, intent_id)):
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED")
        permit = self._permit(ready, "c.operation.submit")
        if isinstance(permit, dict):
            return permit
        found = self._need(ready, cast(str, ready.fields["operation_id"]))
        if isinstance(found, dict):
            return found
        task = self.repository.unit.tasks.get(found.task_id)
        if task is None or task.state != "OPEN":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="TASK_NOT_OPEN")
        payload = {
            "claim_proof_id": claim_id,
            "holder_id": holder,
            "intent_id": intent_id,
            "lease_epoch": epoch,
            "operation_id": found.operation_id,
        }
        replay = self._idempotency(ready, "submit_simulated_result", payload)
        if isinstance(replay, dict):
            return replay
        if self._same_consumed_proof(found, claim_id, intent_id, holder, epoch):
            output = self._replayed_submit(found)
            with self.repository.lock:
                self._remember(ready, "submit_simulated_result", payload, output)
            return self._ok(ready.trace_id, output)
        if found.state == "UNKNOWN":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="UNKNOWN_MUST_RECONCILE")
        lease_end = _parse_time(found.lease_expires_at or "")
        lease_ok = (
            found.claim_proof_id == claim_id
            and found.intent_id == intent_id
            and found.intent_state == "PERSISTED"
            and found.holder_id == holder
            and found.lease_epoch == epoch
            and lease_end is not None
            and lease_end > self.clock.now()
        )
        if not lease_ok:
            return self._fail("STALE_LEASE", ready.trace_id, reason="STALE_LEASE")
        if self.submit_policy.outcome("submit_simulated_result") == _RESPONSE_LOST:
            with self.repository.lock:
                if found.state != "CLAIMED" or found.claim_state != "CLAIMED":
                    return self._fail("STALE_LEASE", ready.trace_id, reason="STALE_LEASE")
                if not self._audit(ready, operation="submit_simulated_result", object_id=found.operation_id, outcome="UNKNOWN"):
                    return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
                found.state = "UNKNOWN"
                found.intent_state = "UNKNOWN"
            return self._timeout(ready.trace_id, reason="RESPONSE_LOST")
        output = {
            "result_kind": "SIMULATED_RECORDED",
            "operation_id": found.operation_id,
            "operation_state": "SIMULATED_RECORDED",
            "claim_state": "CONSUMED",
            "business_success": False,
            "external_request_sent": False,
        }
        with self.repository.lock:
            if found.claim_state == "CONSUMED" or found.approval_state == "CONSUMED":
                return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="ALREADY_CONSUMED")
            if found.approval_state == "REVOKED" or found.state == "REVOKED":
                return self._fail("APPROVAL_REVOKED", ready.trace_id, reason="APPROVAL_REVOKED")
            if found.state != "CLAIMED" or found.claim_state != "CLAIMED":
                return self._fail("STALE_LEASE", ready.trace_id, reason="STALE_LEASE")
            if not self._audit(ready, operation="submit_simulated_result", object_id=found.operation_id, outcome="SIMULATED_RECORDED"):
                return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
            found.state = "SIMULATED_RECORDED"
            found.claim_state = "CONSUMED"
            found.approval_state = "CONSUMED"
            found.approval_reusable = False
            found.submit_output = dict(output)
            self._remember(ready, "submit_simulated_result", payload, output)
        return self._ok(ready.trace_id, output)

    def get_operation(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(body, presented, raw_body_size, allowed={"operation_id"})
        if isinstance(ready, dict):
            return ready
        permit = self._permit(ready, "c.operation.read")
        if isinstance(permit, dict):
            return permit
        if self._timed_out("get_operation"):
            return self._timeout(ready.trace_id)
        found = self._operation(ready, cast(str, ready.fields["operation_id"]), missing_ok=True)
        if isinstance(found, dict):
            return found
        if found is None:
            return self._ok(ready.trace_id, {"status": "NO_RECORD", "operation": None})
        return self._ok(
            ready.trace_id,
            {
                "status": "FOUND",
                "operation": {
                    "operation_id": found.operation_id,
                    "task_id": found.task_id,
                    "state": found.state,
                    "approval_state": found.approval_state,
                    "claim_state": found.claim_state,
                    "intent_state": found.intent_state,
                },
            },
        )

    def reconcile_operation(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body, presented, raw_body_size, allowed={"operation_id", "idempotency_key"}
        )
        if isinstance(ready, dict):
            return ready
        permit = self._permit(ready, "c.operation.reconcile")
        if isinstance(permit, dict):
            return permit
        found = self._need(ready, cast(str, ready.fields["operation_id"]))
        if isinstance(found, dict):
            return found
        if cast(str, ready.fields["idempotency_key"]) != found.origin_idempotency_key:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="NOT_ORIGINAL_KEY", field="idempotency_key")
        if found.state != "UNKNOWN":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="NOT_UNKNOWN")
        evidence = self.readback.read(found.operation_id)
        if evidence == "MATCH":
            with self.repository.lock:
                if found.state != "UNKNOWN":
                    return self._fail("VALIDATION_FAILED", ready.trace_id, reason="NOT_UNKNOWN")
                if not self._audit(ready, operation="reconcile_operation", object_id=found.operation_id, outcome="RECONCILED"):
                    return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
                found.state = "SUCCEEDED"
                found.handling = None
            return self._ok(
                ready.trace_id,
                {
                    "result_kind": "RECONCILED",
                    "handling": None,
                    "operation_id": found.operation_id,
                    "external_resent": False,
                    "business_success": True,
                },
            )
        if evidence == "MISMATCH":
            return self._fail("BUSINESS_RESULT_MISMATCH", ready.trace_id, reason="BUSINESS_RESULT_MISMATCH")
        with self.repository.lock:
            found.handling = "NEEDS_HUMAN"
            found.state = "UNKNOWN"
        return self._ok(
            ready.trace_id,
            {
                "result_kind": "STILL_UNKNOWN",
                "handling": "NEEDS_HUMAN",
                "operation_id": found.operation_id,
                "external_resent": False,
                "business_success": False,
            },
        )

    def record_not_sent(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(
            body,
            presented,
            raw_body_size,
            allowed={"operation_id", "not_sent_evidence_ref", "idempotency_key"},
        )
        if isinstance(ready, dict):
            return ready
        evidence_ref = body.get("not_sent_evidence_ref")
        if not isinstance(evidence_ref, str) or evidence_ref == "":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED", field="not_sent_evidence_ref")
        permit = self._permit(ready, "c.operation.record_not_sent")
        if isinstance(permit, dict):
            return permit
        found = self._need(ready, cast(str, ready.fields["operation_id"]))
        if isinstance(found, dict):
            return found
        payload = {"not_sent_evidence_ref": evidence_ref, "operation_id": found.operation_id}
        replay = self._idempotency(ready, "record_not_sent", payload)
        if isinstance(replay, dict):
            return replay
        if not self.evidence.proves_not_sent(evidence_ref):
            return self._fail("EVIDENCE_REQUIRED", ready.trace_id, reason="EVIDENCE_REQUIRED")
        if found.state not in {"CLAIMED", "UNKNOWN"}:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="NOT_IN_FLIGHT")
        output = {
            "result_kind": "FAILED_NOT_SENT",
            "operation_id": found.operation_id,
            "approval_reusable": False,
        }
        with self.repository.lock:
            if found.state not in {"CLAIMED", "UNKNOWN"}:
                return self._fail("VALIDATION_FAILED", ready.trace_id, reason="NOT_IN_FLIGHT")
            if not self._audit(ready, operation="record_not_sent", object_id=found.operation_id, outcome="FAILED_NOT_SENT"):
                return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
            found.state = "FAILED_NOT_SENT"
            found.claim_state = "RELEASED_NOT_SENT"
            found.approval_state = "REVOKED"
            found.approval_reusable = False
            self._remember(ready, "record_not_sent", payload, output)
        return self._ok(ready.trace_id, output)

    def pause_task(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        return self._move_task(body, presented, raw_body_size, action="c.task.pause", name="pause_task", target="PAUSED", sources={"OPEN"}, kind="PAUSED", extra={"in_flight_preserved": True})

    def cancel_task(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        return self._move_task(body, presented, raw_body_size, action="c.task.cancel", name="cancel_task", target="CANCELLED", sources={"OPEN", "PAUSED"}, kind="CANCELLED", extra={"new_actions_allowed": False})

    def resume_task(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        return self._move_task(body, presented, raw_body_size, action="c.task.resume", name="resume_task", target="OPEN", sources={"PAUSED"}, kind="RESUMED", extra={"old_approval_revived": False})

    def get_task_owner(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(body, presented, raw_body_size, allowed={"task_id"})
        if isinstance(ready, dict):
            return ready
        permit = self._permit(ready, "c.task.read")
        if isinstance(permit, dict):
            return permit
        task = self._task(ready, cast(str, ready.fields["task_id"]), hidden_missing=True)
        if isinstance(task, dict):
            return task
        return self._ok(
            ready.trace_id,
            {
                "status": "FOUND",
                "owner_principal_id": task.owner_principal_id,
                "tenant_id": ready.context.tenant_id,
            },
        )

    def get_task_progress(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._open(body, presented, raw_body_size, allowed={"task_id"})
        if isinstance(ready, dict):
            return ready
        permit = self._permit(ready, "c.task.read")
        if isinstance(permit, dict):
            return permit
        if self._timed_out("get_task_progress"):
            return self._timeout(ready.trace_id)
        task = self._task(ready, cast(str, ready.fields["task_id"]))
        if isinstance(task, dict):
            return task
        owned = [item for item in self.repository.unit.operations.values() if item.task_id == task.task_id]
        if any(item.state == "UNKNOWN" for item in owned):
            return self._ok(
                ready.trace_id,
                {"status": "FOUND", "progress": {"status": "UNKNOWN", "count": None}},
            )
        return self._ok(
            ready.trace_id,
            {"status": "FOUND", "progress": {"status": "MEASURED", "count": len(owned)}},
        )

    def _move_task(
        self,
        body: dict[str, object],
        presented: dict[str, object] | None,
        raw_body_size: int | None,
        *,
        action: str,
        name: str,
        target: str,
        sources: set[str],
        kind: str,
        extra: dict[str, object],
    ) -> dict[str, object]:
        ready = self._open(body, presented, raw_body_size, allowed={"task_id", "idempotency_key"})
        if isinstance(ready, dict):
            return ready
        permit = self._permit(ready, action)
        if isinstance(permit, dict):
            return permit
        task = self._task(ready, cast(str, ready.fields["task_id"]))
        if isinstance(task, dict):
            return task
        payload = {"task_id": task.task_id}
        replay = self._idempotency(ready, name, payload)
        if isinstance(replay, dict):
            return replay
        if task.state not in sources:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="TASK_STATE")
        output = {"result_kind": kind, "task_state": target, **extra}
        with self.repository.lock:
            if task.state not in sources:
                return self._fail("VALIDATION_FAILED", ready.trace_id, reason="TASK_STATE")
            if not self._audit(ready, operation=name, object_id=task.task_id, outcome=kind):
                return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
            task.state = target
            self._retire_unused_approvals(task.task_id)
            self._remember(ready, name, payload, output)
        return self._ok(ready.trace_id, output)

    def _retire_unused_approvals(self, task_id: str) -> None:
        for operation in self.repository.unit.operations.values():
            if operation.task_id != task_id:
                continue
            if operation.state == "UNKNOWN" or operation.intent_state == "UNKNOWN":
                continue
            if operation.claim_state == "CLAIMED" and operation.state == "CLAIMED":
                continue
            if operation.approval_state == "APPROVED" and operation.claim_state == "UNCLAIMED":
                operation.approval_state = "REVOKED"
                operation.approval_reusable = False
                operation.state = "REVOKED"

    def _claim_blocked(
        self, found: OperationRecord, ready: _Ready, approval_id: str
    ) -> dict[str, object] | None:
        task = self.repository.unit.tasks.get(found.task_id)
        if task is None or task.state != "OPEN":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="TASK_NOT_OPEN")
        if found.approval_id != approval_id:
            return self._fail("NO_RECORD", ready.trace_id, reason="APPROVAL_NOT_ON_OPERATION")
        if found.approval_state == "REJECTED":
            return self._fail("APPROVAL_REJECTED", ready.trace_id, reason="APPROVAL_REJECTED")
        if (
            found.approval_state == "CONSUMED"
            or found.claim_state == "CONSUMED"
            or found.state == "SIMULATED_RECORDED"
        ):
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="ALREADY_CONSUMED")
        if found.approval_state == "REVOKED" or found.state == "REVOKED":
            return self._fail("APPROVAL_REVOKED", ready.trace_id, reason="APPROVAL_REVOKED")
        if found.state == "CLAIMED" or found.claim_state == "CLAIMED":
            return self._fail("CLAIM_CONFLICT", ready.trace_id, reason="CLAIM_CONFLICT")
        if found.approval_state != "APPROVED" or found.state != "APPROVED":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="OPERATION_NOT_APPROVED")
        expires = _parse_time(found.approval_expires_at or "")
        if expires is None or expires <= self.clock.now():
            return self._fail("APPROVAL_EXPIRED", ready.trace_id, reason="APPROVAL_EXPIRED")
        if self._revision_drift(ready.context.tenant_id, found.target_ref, found.revision):
            return self._fail("APPROVAL_STALE", ready.trace_id, reason="STALE_REVISION")
        return None

    def _revoke_blocked(self, found: OperationRecord, ready: _Ready) -> dict[str, object] | None:
        if (
            found.approval_state == "CONSUMED"
            or found.claim_state == "CONSUMED"
            or found.state in {"SIMULATED_RECORDED", "SUCCEEDED"}
        ):
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="ALREADY_CONSUMED")
        if found.approval_state == "REVOKED" or found.state == "REVOKED":
            return self._fail("APPROVAL_REVOKED", ready.trace_id, reason="APPROVAL_REVOKED")
        if found.approval_state != "APPROVED" or found.claim_state != "UNCLAIMED" or found.state != "APPROVED":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="APPROVAL_NOT_REVOCABLE")
        return None

    def _open(
        self,
        body: dict[str, object],
        presented: dict[str, object] | None,
        raw_body_size: int | None,
        *,
        allowed: set[str],
        revision_name: str | None = None,
    ) -> _Ready | dict[str, object]:
        trace_id = str(uuid.uuid4())
        measured = len(json.dumps(body, ensure_ascii=False).encode())
        claimed = measured if raw_body_size is None else raw_body_size
        if measured > _MAX_BODY or claimed > _MAX_BODY:
            return self._fail("RESOURCE_LIMIT_EXCEEDED", trace_id, reason="BODY_TOO_LARGE")
        unknown = sorted(set(body) - allowed)
        if unknown:
            return self._fail("VALIDATION_FAILED", trace_id, reason="UNDECLARED_FIELD", field=unknown[0])
        for name in ("approval_ref", "operation_id", "not_sent_evidence_ref"):
            if body.get(name) == "":
                return self._fail("VALIDATION_FAILED", trace_id, reason="VALIDATION_FAILED", field=name)
        if "idempotency_key" in allowed:
            key = body.get("idempotency_key")
            if not isinstance(key, str) or _UUID4.fullmatch(key) is None:
                return self._fail("VALIDATION_FAILED", trace_id, reason="VALIDATION_FAILED", field="idempotency_key")
        if "task_id" in allowed and "task_id" not in body:
            return self._fail("VALIDATION_FAILED", trace_id, reason="VALIDATION_FAILED", field="task_id")
        operation_optional = "task_id" in allowed and "operation_id" in allowed
        if "operation_id" in allowed and not operation_optional and "operation_id" not in body:
            return self._fail("VALIDATION_FAILED", trace_id, reason="VALIDATION_FAILED", field="operation_id")
        for name in ("task_id", "operation_id"):
            if name in body and body[name] is not None:
                value = body[name]
                if not isinstance(value, str) or _UUID4.fullmatch(value) is None:
                    return self._fail("VALIDATION_FAILED", trace_id, reason="VALIDATION_FAILED", field=name)
        if revision_name is not None and revision_name not in body:
            return self._fail("REVISION_REQUIRED", trace_id, reason="REVISION_REQUIRED", field=revision_name)
        if revision_name is not None:
            revision = body[revision_name]
            if type(revision) is not int or revision < 1:
                return self._fail("VALIDATION_FAILED", trace_id, reason="VALIDATION_FAILED", field=revision_name)
        if "enterprise_id" in body and (not isinstance(body["enterprise_id"], str) or body["enterprise_id"] == ""):
            return self._fail("VALIDATION_FAILED", trace_id, reason="VALIDATION_FAILED", field="enterprise_id")
        if presented is None:
            return self._fail("UNAUTHENTICATED", trace_id, reason="NO_CONTEXT")
        verified = self.identity.verify(presented)
        if verified.status == "UNAVAILABLE":
            return self._fail("DEPENDENCY_UNAVAILABLE", trace_id, dependency="D")
        if verified.status != "AUTHENTICATED" or verified.context is None:
            return self._fail("UNAUTHENTICATED", trace_id, reason="NO_CONTEXT")
        if "enterprise_id" in body and body["enterprise_id"] != verified.context.tenant_id:
            return self._fail("PERMISSION_DENIED", trace_id, reason="ENTERPRISE_MISMATCH")
        enabled = self.gate.module_enabled("C")
        if enabled is None:
            return self._fail("DEPENDENCY_UNAVAILABLE", trace_id, dependency="G")
        if not enabled:
            return self._fail("MODULE_DISABLED", trace_id, reason="MODULE_DISABLED")
        profile = self.profiles.load(verified.context.tenant_id)
        if profile is None:
            return self._fail("DEPENDENCY_UNAVAILABLE", trace_id, dependency="L")
        if not profile.present:
            return self._fail("CONFIG_MISSING", trace_id, reason="PROFILE_MISSING")
        fields = dict(body)
        return _Ready(trace_id=trace_id, context=verified.context, fields=fields)

    def _binding(
        self, ready: _Ready, body: dict[str, object], *, quantity_required: bool = True
    ) -> _Bound | dict[str, object]:
        target = body.get("target_ref")
        action = body.get("action")
        digest = body.get("param_digest")
        if not all(isinstance(item, str) and item != "" for item in (target, action, digest)):
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED")
        quantity = body.get("quantity", 1)
        if quantity_required and (type(quantity) is not int or quantity < 1):
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="VALIDATION_FAILED", field="quantity")
        if type(quantity) is not int:
            quantity = 1
        return _Bound(
            target_ref=cast(str, target),
            action=cast(str, action),
            param_digest=cast(str, digest),
            quantity=quantity,
            revision=cast(int, body["expected_revision"]),
        )

    def _permit(self, ready: _Ready, action: str) -> dict[str, object] | None:
        decision = self.identity.authorize(
            tenant_id=ready.context.tenant_id,
            principal_id=ready.context.principal_id,
            action=action,
        )
        if decision == "ALLOW":
            return None
        if decision == "DENY":
            return self._fail("PERMISSION_DENIED", ready.trace_id, reason="DENY")
        return self._fail("DEPENDENCY_UNAVAILABLE", ready.trace_id, dependency="D")

    def _task(
        self, ready: _Ready, task_id: str, *, hidden_missing: bool = False
    ) -> TaskRecord | dict[str, object]:
        found = self.repository.unit.tasks.get(task_id)
        if found is not None and found.tenant_id != ready.context.tenant_id:
            return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="CROSS_TENANT")
        if found is None:
            if hidden_missing:
                return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="TASK_NOT_VISIBLE")
            return self._fail("NO_RECORD", ready.trace_id, reason="TASK_NOT_IN_TENANT")
        return found

    def _operation(
        self, ready: _Ready, operation_id: str, *, missing_ok: bool = False
    ) -> OperationRecord | None | dict[str, object]:
        found = self.repository.unit.operations.get(operation_id)
        if found is not None and found.tenant_id != ready.context.tenant_id:
            return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="CROSS_TENANT")
        if found is None and not missing_ok:
            return self._fail("NO_RECORD", ready.trace_id, reason="OPERATION_NOT_IN_TENANT")
        return found

    def _need(self, ready: _Ready, operation_id: str) -> OperationRecord | dict[str, object]:
        found = self._operation(ready, operation_id)
        if isinstance(found, dict) or found is None:
            if found is None:
                return self._fail("NO_RECORD", ready.trace_id, reason="OPERATION_NOT_IN_TENANT")
            return found
        return found

    def _idempotency(
        self, ready: _Ready, operation: str, payload: Mapping[str, object]
    ) -> dict[str, object] | None:
        key = cast(str, ready.fields["idempotency_key"])
        existing = self.repository.get_idempotency(ready.context.tenant_id, operation, key)
        if existing is None:
            return None
        if existing.payload_hash != _hash(payload):
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="IDEMPOTENCY_CONFLICT")
        output = dict(existing.output or {})
        if "result_kind" in output:
            output["result_kind"] = "REPLAYED"
        return self._ok(ready.trace_id, output)

    def _stored(
        self, ready: _Ready, operation: str, payload: Mapping[str, object]
    ) -> IdempotencyRecord | None:
        key = cast(str, ready.fields["idempotency_key"])
        return self.repository.unit.idempotency.get((ready.context.tenant_id, operation, key))

    def _remember(
        self,
        ready: _Ready,
        operation: str,
        payload: Mapping[str, object],
        output: Mapping[str, object],
    ) -> None:
        key = cast(str, ready.fields["idempotency_key"])
        self.repository.unit.idempotency[(ready.context.tenant_id, operation, key)] = IdempotencyRecord(
            tenant_id=ready.context.tenant_id,
            operation=operation,
            key=key,
            payload_hash=_hash(payload),
            kind="SUCCESS",
            output=dict(output),
        )

    def _revision_drift(self, tenant_id: str, target_ref: str, bound: int) -> bool:
        current = self.revisions.current(tenant_id, target_ref)
        return current is not None and current != bound

    def _same_consumed_proof(
        self,
        found: OperationRecord,
        claim_id: object,
        intent_id: object,
        holder: object,
        epoch: object,
    ) -> bool:
        return (
            found.claim_state == "CONSUMED"
            and found.state == "SIMULATED_RECORDED"
            and found.claim_proof_id == claim_id
            and found.intent_id == intent_id
            and found.holder_id == holder
            and found.lease_epoch == epoch
        )

    def _replayed_submit(self, found: OperationRecord) -> dict[str, object]:
        stored = dict(found.submit_output or {})
        stored["result_kind"] = "REPLAYED"
        stored["operation_id"] = found.operation_id
        stored["operation_state"] = "SIMULATED_RECORDED"
        stored["claim_state"] = "CONSUMED"
        stored["business_success"] = False
        stored["external_request_sent"] = False
        return stored

    def _bad_approval(self, body: dict[str, object]) -> bool:
        return "approval_ref" in body and body["approval_ref"] is not None

    def _timed_out(self, operation: str) -> bool:
        return self.submit_policy.outcome(operation) == "CALL_TIMEOUT"

    def _timeout(self, trace_id: str, *, reason: str = "CALL_TIMEOUT") -> dict[str, object]:
        return self._fail("TIMEOUT", trace_id, reason=reason, retryable=True)

    def _audit(self, ready: _Ready, *, operation: str, object_id: str, outcome: str) -> bool:
        if self.audit is None:
            return False
        event = {
            "operation": operation,
            "tenant_id": ready.context.tenant_id,
            "object_id": object_id,
            "outcome": outcome,
            "trace_id": ready.trace_id,
        }
        if tuple(event) != _AUDIT_FIELDS:
            return False
        return self.audit.append(event)

    def _fail(
        self,
        code: str,
        trace_id: str,
        *,
        reason: str | None = None,
        dependency: str | None = None,
        field: str | None = None,
        retryable: bool = False,
    ) -> dict[str, object]:
        return error_envelope(
            code=code,
            trace_id=trace_id,
            reason=reason,
            dependency=dependency,
            field=field,
            retryable=retryable,
        )

    def _ok(self, trace_id: str, output: Mapping[str, object]) -> dict[str, object]:
        copied: dict[str, object] = dict(output)
        return success_envelope(trace_id=trace_id, output=copied)


def _hash(payload: Mapping[str, object]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _parse_time(value: str) -> datetime | None:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
