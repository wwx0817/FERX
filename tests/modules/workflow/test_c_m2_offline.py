"""C-M2 offline boundaries. These fixtures are not a PostgreSQL run."""

from __future__ import annotations

import threading

from ferx.modules.workflow.rules import binding_digest
from tests.modules.workflow.support import build, digest, new_key, presented


def _open(bundle, quantity=2, revision=1, target="target-1", key=None):
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview = bundle.service.preview_action(
        {
            "task_id": created["output"]["task_id"],
            "idempotency_key": key or new_key(),
            "target_ref": target,
            "action": "record",
            "param_digest": "digest-1",
            "expected_revision": revision,
            "quantity": quantity,
        },
        presented=presented(),
    )
    return created["output"]["task_id"], preview


def _approve(bundle, operation_id, expires="2026-10-08T01:00:00Z", bound=None):
    return bundle.service.decide_approval(
        {
            "operation_id": operation_id,
            "decision": "APPROVE",
            "idempotency_key": new_key(),
            "bound_digest": bound or digest(),
            "expires_at": expires,
        },
        presented=presented(),
    )


def _claim(bundle, operation_id, approval_id, holder="holder-1"):
    return bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approval_id,
            "idempotency_key": new_key(),
            "holder_id": holder,
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )


def test_exact_expiry_and_revocation_start_nothing() -> None:
    bundle = build()
    _task, preview = _open(bundle)
    operation_id = preview["output"]["operation_id"]
    expired = _approve(bundle, operation_id, expires="2026-10-08T00:00:00Z")
    assert expired["error"]["code"] == "APPROVAL_EXPIRED"
    assert bundle.repository.unit.operations[operation_id].approval_state == "PENDING"
    approved = _approve(bundle, operation_id, expires="2026-10-08T00:00:01Z")
    approval_id = approved["output"]["approval_id"]
    bundle.clock.advance(1)
    late = _claim(bundle, operation_id, approval_id)
    assert late["error"]["code"] == "APPROVAL_EXPIRED"
    assert bundle.repository.unit.operations[operation_id].claim_state == "UNCLAIMED"
    fresh = _open(bundle)
    granted = _approve(bundle, fresh[1]["output"]["operation_id"])
    revoked = bundle.service.revoke_approval(
        {
            "operation_id": fresh[1]["output"]["operation_id"],
            "approval_id": granted["output"]["approval_id"],
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert revoked["output"]["external_request_sent"] is False
    assert revoked["output"]["new_steps_started"] is False
    blocked = _claim(bundle, fresh[1]["output"]["operation_id"], granted["output"]["approval_id"])
    assert blocked["error"]["code"] == "APPROVAL_REVOKED"


def test_denied_approver_leaves_the_operation_untouched() -> None:
    bundle = build()
    _task, preview = _open(bundle)
    operation_id = preview["output"]["operation_id"]
    bundle.identity.decisions[("principal-a", "c.operation.decide")] = "DENY"
    denied = _approve(bundle, operation_id)
    assert denied["error"]["code"] == "PERMISSION_DENIED"
    assert bundle.repository.unit.operations[operation_id].state == "AWAITING_DECISION"
    assert bundle.repository.unit.operations[operation_id].claim_proof_id is None


def test_changed_binding_invalidates_the_preview() -> None:
    bundle = build()
    _task, preview = _open(bundle)
    bundle.revisions.values[("tenant-a", "target-1")] = 2
    moved = _approve(bundle, preview["output"]["operation_id"])
    assert moved["error"]["code"] == "STALE_REVISION"
    other_task, other = _open(bundle, quantity=3, target="target-2")
    del other_task
    mismatched = _approve(bundle, other["output"]["operation_id"], bound=digest(quantity=2, target="target-2"))
    assert mismatched["error"]["code"] == "APPROVAL_STALE"


def _preview(bundle, task_id, key, quantity=2):
    return bundle.service.preview_action(
        {
            "task_id": task_id,
            "idempotency_key": key,
            "target_ref": "target-1",
            "action": "record",
            "param_digest": "digest-1",
            "expected_revision": 1,
            "quantity": quantity,
        },
        presented=presented(),
    )


def test_same_key_replays_once_and_a_different_payload_conflicts() -> None:
    bundle = build()
    task_id, first = _open(bundle)
    key = new_key()
    original = _preview(bundle, task_id, key)
    replay = _preview(bundle, task_id, key)
    assert replay["output"]["result_kind"] == "REPLAYED"
    assert replay["output"]["operation_id"] == original["output"]["operation_id"]
    conflict = _preview(bundle, task_id, key, quantity=9)
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    del first


def test_consumed_approval_cannot_be_claimed_again() -> None:
    bundle = build()
    _task, preview = _open(bundle)
    operation_id = preview["output"]["operation_id"]
    approved = _approve(bundle, operation_id)
    claimed = _claim(bundle, operation_id, approved["output"]["approval_id"])
    submitted = bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": claimed["output"]["claim_proof_id"],
            "intent_id": claimed["output"]["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert submitted["output"]["claim_state"] == "CONSUMED"
    again = _claim(bundle, operation_id, approved["output"]["approval_id"], holder="holder-2")
    assert again["error"]["reason"] == "ALREADY_CONSUMED"
    assert bundle.repository.unit.operations[operation_id].claim_state == "CONSUMED"


def test_second_holder_and_old_lease_do_not_submit() -> None:
    bundle = build()
    _task, preview = _open(bundle)
    operation_id = preview["output"]["operation_id"]
    approved = _approve(bundle, operation_id)
    first = _claim(bundle, operation_id, approved["output"]["approval_id"], holder="holder-1")
    second = _claim(bundle, operation_id, approved["output"]["approval_id"], holder="holder-2")
    assert second["error"]["code"] == "CLAIM_CONFLICT"
    stale = bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": first["output"]["claim_proof_id"],
            "intent_id": first["output"]["intent_id"],
            "lease_epoch": 0,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert stale["error"]["code"] == "VALIDATION_FAILED"
    bundle.clock.advance(901)
    expired = bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": first["output"]["claim_proof_id"],
            "intent_id": first["output"]["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert expired["error"]["code"] == "STALE_LEASE"
    assert bundle.repository.unit.operations[operation_id].state == "CLAIMED"


def test_pause_drops_unused_approval_and_keeps_unknown() -> None:
    bundle = build(submit="RESPONSE_LOST")
    task_id, preview = _open(bundle)
    origin_key = new_key()
    preview = _preview(bundle, task_id, origin_key)
    operation_id = preview["output"]["operation_id"]
    approved = _approve(bundle, operation_id)
    claimed = _claim(bundle, operation_id, approved["output"]["approval_id"])
    lost = bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": claimed["output"]["claim_proof_id"],
            "intent_id": claimed["output"]["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert lost["error"]["reason"] == "RESPONSE_LOST"
    spare = _preview(bundle, task_id, new_key(), quantity=4)
    granted = _approve(bundle, spare["output"]["operation_id"], bound=digest(quantity=4))
    paused = bundle.service.pause_task(
        {"task_id": task_id, "idempotency_key": new_key()},
        presented=presented(),
    )
    assert paused["output"]["in_flight_preserved"] is True
    assert bundle.repository.unit.operations[operation_id].state == "UNKNOWN"
    assert bundle.repository.unit.operations[spare["output"]["operation_id"]].approval_state == "REVOKED"
    resumed = bundle.service.resume_task(
        {"task_id": task_id, "idempotency_key": new_key()},
        presented=presented(),
    )
    assert resumed["output"]["old_approval_revived"] is False
    revived = _claim(bundle, spare["output"]["operation_id"], granted["output"]["approval_id"])
    assert revived["error"]["code"] == "APPROVAL_REVOKED"
    still = bundle.service.reconcile_operation(
        {"operation_id": operation_id, "idempotency_key": origin_key},
        presented=presented(),
    )
    assert still["output"]["result_kind"] == "STILL_UNKNOWN"
    assert still["output"]["external_resent"] is False
    assert bundle.repository.unit.operations[operation_id].state == "UNKNOWN"


def test_reject_cancel_and_old_lease_epoch_start_nothing() -> None:
    bundle = build()
    _task_id, preview = _open(bundle)
    operation_id = preview["output"]["operation_id"]
    rejected = bundle.service.decide_approval(
        {
            "operation_id": operation_id,
            "decision": "REJECT",
            "idempotency_key": new_key(),
            "bound_digest": digest(),
            "expires_at": "2026-10-08T01:00:00Z",
        },
        presented=presented(),
    )
    blocked = _claim(bundle, operation_id, rejected["output"]["approval_id"])
    assert blocked["error"]["code"] == "APPROVAL_REJECTED"
    assert bundle.repository.unit.operations[operation_id].claim_state == "UNCLAIMED"
    fresh_task, fresh = _open(bundle)
    granted = _approve(bundle, fresh["output"]["operation_id"])
    cancelled = bundle.service.cancel_task(
        {"task_id": fresh_task, "idempotency_key": new_key()},
        presented=presented(),
    )
    assert cancelled["output"]["new_actions_allowed"] is False
    after_cancel = _claim(bundle, fresh["output"]["operation_id"], granted["output"]["approval_id"])
    assert after_cancel["error"]["reason"] == "TASK_NOT_OPEN"
    live_task, live = _open(bundle, target="target-3")
    del live_task
    live_approval = _approve(bundle, live["output"]["operation_id"], bound=digest(target="target-3"))
    claimed = _claim(bundle, live["output"]["operation_id"], live_approval["output"]["approval_id"])
    wrong_epoch = bundle.service.submit_simulated_result(
        {
            "operation_id": live["output"]["operation_id"],
            "claim_proof_id": claimed["output"]["claim_proof_id"],
            "intent_id": claimed["output"]["intent_id"],
            "lease_epoch": 2,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert wrong_epoch["error"]["code"] == "STALE_LEASE"
    stored = bundle.repository.unit.operations[live["output"]["operation_id"]]
    assert stored.state == "CLAIMED"
    assert stored.intent_state == "PERSISTED"
    assert stored.approval_state == "APPROVED"
    assert claimed["output"]["external_request_sent"] is False


def test_target_and_parameter_changes_do_not_reuse_the_preview() -> None:
    bundle = build()
    task_id, preview = _open(bundle)
    other_target = _approve(bundle, preview["output"]["operation_id"], bound=digest(target="target-9"))
    assert other_target["error"]["code"] == "APPROVAL_STALE"
    assert bundle.repository.unit.operations[preview["output"]["operation_id"]].approval_id is None
    other_param = _preview(bundle, task_id, new_key())
    changed_param = binding_digest(
        target_ref="target-1",
        action="record",
        param_digest="digest-2",
        quantity=2,
        revision=1,
    )
    mismatched = _approve(bundle, other_param["output"]["operation_id"], bound=changed_param)
    assert mismatched["error"]["code"] == "APPROVAL_STALE"
    assert bundle.repository.unit.operations[other_param["output"]["operation_id"]].state == "AWAITING_DECISION"


class _RecordingAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, str]] = []

    def append(self, event: dict[str, str]) -> bool:
        self.events.append(dict(event))
        return True


def _completion(events: list[dict[str, str]], trace_id: str, outcome: str) -> bool:
    return any(event["trace_id"] == trace_id and event["outcome"] == outcome for event in events)


def _run_at_lock(bundle, primary, other) -> dict[str, dict[str, object]]:
    """Run `other` when `primary` enters the repository lock, before the lock is held."""
    real_lock = bundle.repository.lock
    caller = threading.current_thread()
    holder: dict[str, dict[str, object]] = {}
    armed = True

    class Interleave:
        def __enter__(self) -> object:
            nonlocal armed
            if armed and threading.current_thread() is caller:
                armed = False
                holder["other"] = other()
            return real_lock.__enter__()

        def __exit__(self, exc_type, exc, tb) -> bool | None:
            return real_lock.__exit__(exc_type, exc, tb)

    bundle.repository.lock = Interleave()
    holder["primary"] = primary()
    return holder


def test_revoke_before_claim_commit_does_not_audit_claimed() -> None:
    bundle = build()
    _task, preview = _open(bundle)
    operation_id = preview["output"]["operation_id"]
    approved = _approve(bundle, operation_id)
    approval_id = approved["output"]["approval_id"]
    audit = _RecordingAudit()
    bundle.service.audit = audit
    holder = _run_at_lock(
        bundle,
        lambda: _claim(bundle, operation_id, approval_id),
        lambda: bundle.service.revoke_approval(
            {
                "operation_id": operation_id,
                "approval_id": approval_id,
                "idempotency_key": new_key(),
            },
            presented=presented(),
        ),
    )
    claimed = holder["primary"]
    revoked = holder["other"]
    stored = bundle.repository.unit.operations[operation_id]
    assert revoked["ok"] is True
    assert claimed["error"]["code"] == "APPROVAL_REVOKED"
    assert stored.state == "REVOKED"
    assert stored.claim_state == "UNCLAIMED"
    assert not _completion(audit.events, str(claimed["error"]["trace_id"]), "CLAIMED")
    assert _completion(audit.events, str(revoked["trace_id"]), "REVOKED")


def test_late_revoke_does_not_audit_revoked_after_consume() -> None:
    bundle = build()
    _task, preview = _open(bundle)
    operation_id = preview["output"]["operation_id"]
    approved = _approve(bundle, operation_id)
    approval_id = approved["output"]["approval_id"]
    audit = _RecordingAudit()
    bundle.service.audit = audit

    def consume() -> dict[str, object]:
        claimed = _claim(bundle, operation_id, approval_id)
        submitted = bundle.service.submit_simulated_result(
            {
                "operation_id": operation_id,
                "claim_proof_id": claimed["output"]["claim_proof_id"],
                "intent_id": claimed["output"]["intent_id"],
                "lease_epoch": 1,
                "holder_id": "holder-1",
                "idempotency_key": new_key(),
            },
            presented=presented(),
        )
        return submitted

    holder = _run_at_lock(
        bundle,
        lambda: bundle.service.revoke_approval(
            {
                "operation_id": operation_id,
                "approval_id": approval_id,
                "idempotency_key": new_key(),
            },
            presented=presented(),
        ),
        consume,
    )
    late = holder["primary"]
    stored = bundle.repository.unit.operations[operation_id]
    assert late["error"]["reason"] == "ALREADY_CONSUMED"
    assert stored.state == "SIMULATED_RECORDED"
    assert stored.approval_state == "CONSUMED"
    assert stored.claim_state == "CONSUMED"
    assert not _completion(audit.events, str(late["error"]["trace_id"]), "REVOKED")
    assert any(event["outcome"] == "CLAIMED" for event in audit.events)


def test_pause_loses_to_cancel_inside_the_lock() -> None:
    bundle = build()
    task_id, _preview = _open(bundle)
    audit = _RecordingAudit()
    bundle.service.audit = audit
    holder = _run_at_lock(
        bundle,
        lambda: bundle.service.pause_task(
            {"task_id": task_id, "idempotency_key": new_key()},
            presented=presented(),
        ),
        lambda: bundle.service.cancel_task(
            {"task_id": task_id, "idempotency_key": new_key()},
            presented=presented(),
        ),
    )
    paused = holder["primary"]
    cancelled = holder["other"]
    assert cancelled["ok"] is True
    assert paused["error"]["code"] == "VALIDATION_FAILED"
    assert paused["error"]["reason"] == "TASK_STATE"
    assert bundle.repository.unit.tasks[task_id].state == "CANCELLED"
    assert not _completion(audit.events, str(paused["error"]["trace_id"]), "PAUSED")
    assert _completion(audit.events, str(cancelled["trace_id"]), "CANCELLED")
