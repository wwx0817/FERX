"""C-M1 claim: one grant, one consume, stale lease, no real send."""

from __future__ import annotations

import json

from tests.modules.workflow.support import build, digest, new_key, presented


def _preview(bundle, task_id, key=None, target="target-1"):
    return bundle.service.preview_action(
        {
            "task_id": task_id,
            "idempotency_key": key or new_key(),
            "target_ref": target,
            "action": "record",
            "param_digest": "digest-1",
            "expected_revision": 1,
            "quantity": 2,
        },
        presented=presented(),
    )


def _approve(bundle, operation_id):
    return bundle.service.decide_approval(
        {
            "operation_id": operation_id,
            "decision": "APPROVE",
            "idempotency_key": new_key(),
            "bound_digest": digest(),
            "expires_at": "2026-10-08T01:00:00Z",
        },
        presented=presented(),
    )


def _ready(bundle):
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview = _preview(bundle, created["output"]["task_id"])
    approved = _approve(bundle, preview["output"]["operation_id"])
    return created["output"]["task_id"], preview["output"]["operation_id"], approved["output"]["approval_id"]


def test_claim_does_not_consume_until_simulated_submit() -> None:
    bundle = build()
    _task, operation_id, approval_id = _ready(bundle)
    claimed = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approval_id,
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    assert claimed["output"]["approval_state"] == "APPROVED"
    assert claimed["output"]["external_request_sent"] is False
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
    assert submitted["output"]["result_kind"] == "SIMULATED_RECORDED"
    assert submitted["output"]["claim_state"] == "CONSUMED"
    assert submitted["output"]["business_success"] is False
    assert submitted["output"]["external_request_sent"] is False
    again = bundle.service.submit_simulated_result(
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
    assert again["output"]["result_kind"] == "REPLAYED"
    assert again["output"]["claim_state"] == "CONSUMED"
    assert again["output"]["business_success"] is False
    viewed = bundle.service.get_operation(
        {"operation_id": operation_id}, presented=presented()
    )
    assert viewed["output"]["operation"]["claim_state"] == "CONSUMED"


def test_other_holder_and_stale_lease_do_not_submit() -> None:
    bundle = build()
    _task, operation_id, approval_id = _ready(bundle)
    first = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approval_id,
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    second = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approval_id,
            "idempotency_key": new_key(),
            "holder_id": "holder-2",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    assert second["error"]["code"] == "CLAIM_CONFLICT"
    stale = bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": first["output"]["claim_proof_id"],
            "intent_id": first["output"]["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-2",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert stale["error"]["code"] == "STALE_LEASE"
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
    viewed = bundle.service.get_operation(
        {"operation_id": operation_id}, presented=presented()
    )
    assert viewed["output"]["operation"]["state"] == "CLAIMED"
    assert viewed["output"]["operation"]["claim_state"] == "CLAIMED"


def test_real_execution_mode_does_not_claim() -> None:
    bundle = build()
    _task, operation_id, approval_id = _ready(bundle)
    refused = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approval_id,
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "LIVE",
        },
        presented=presented(),
    )
    assert refused["error"]["code"] == "NOT_CONNECTED"
    assert "output" not in refused
    assert bundle.repository.unit.operations[operation_id].claim_proof_id is None


def test_same_key_cannot_change_target() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    key = new_key()
    task_id = created["output"]["task_id"]
    first = _preview(bundle, task_id, key=key, target="target-1")
    second = _preview(bundle, task_id, key=key, target="target-2")
    assert second["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(bundle.repository.unit.operations) == 1
    assert first["output"]["operation_id"] in bundle.repository.unit.operations


def test_service_identity_cannot_approve() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview = _preview(bundle, created["output"]["task_id"])
    refused = bundle.service.decide_approval(
        {
            "operation_id": preview["output"]["operation_id"],
            "decision": "APPROVE",
            "idempotency_key": new_key(),
            "bound_digest": digest(),
            "expires_at": "2026-10-08T01:00:00Z",
        },
        presented=presented("svc"),
    )
    assert refused["error"]["code"] == "PERMISSION_DENIED"
    assert bundle.repository.unit.operations[preview["output"]["operation_id"]].approval_id is None


def test_rejected_expired_and_moved_revision_cannot_be_claimed() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    task_id = created["output"]["task_id"]
    rejected_preview = _preview(bundle, task_id)
    rejected = bundle.service.decide_approval(
        {
            "operation_id": rejected_preview["output"]["operation_id"],
            "decision": "REJECT",
            "idempotency_key": new_key(),
            "bound_digest": digest(),
            "expires_at": "2026-10-08T01:00:00Z",
        },
        presented=presented(),
    )
    refused = bundle.service.claim_authorization(
        {
            "operation_id": rejected_preview["output"]["operation_id"],
            "approval_id": rejected["output"]["approval_id"],
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    assert refused["error"]["code"] == "APPROVAL_REJECTED"
    preview = _preview(bundle, task_id, target="target-2")
    operation_id = preview["output"]["operation_id"]
    approved = bundle.service.decide_approval(
        {
            "operation_id": operation_id,
            "decision": "APPROVE",
            "idempotency_key": new_key(),
            "bound_digest": digest(target="target-2"),
            "expires_at": "2026-10-08T00:10:00Z",
        },
        presented=presented(),
    )
    bundle.clock.advance(11 * 60)
    expired = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approved["output"]["approval_id"],
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    assert expired["error"]["code"] == "APPROVAL_EXPIRED"
    fresh = _preview(bundle, task_id, target="target-3")
    fresh_id = fresh["output"]["operation_id"]
    approved_fresh = bundle.service.decide_approval(
        {
            "operation_id": fresh_id,
            "decision": "APPROVE",
            "idempotency_key": new_key(),
            "bound_digest": digest(target="target-3"),
            "expires_at": "2026-10-08T02:00:00Z",
        },
        presented=presented(),
    )
    bundle.revisions.values[("tenant-a", "target-3")] = 2
    stale = bundle.service.claim_authorization(
        {
            "operation_id": fresh_id,
            "approval_id": approved_fresh["output"]["approval_id"],
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    assert stale["error"]["code"] == "APPROVAL_STALE"
    assert bundle.repository.unit.operations[fresh_id].claim_proof_id is None


def test_same_create_key_replays_and_denial_hides_the_old_body() -> None:
    bundle = build()
    key = new_key()
    first = bundle.service.create_task(
        {"idempotency_key": key, "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    second = bundle.service.create_task(
        {"idempotency_key": key, "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    assert second["output"]["result_kind"] == "REPLAYED"
    assert second["output"]["task_id"] == first["output"]["task_id"]
    bundle.identity.decisions[("principal-a", "c.task.create")] = "DENY"
    hidden = bundle.service.create_task(
        {"idempotency_key": key, "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    assert hidden["error"]["code"] == "PERMISSION_DENIED"
    assert first["output"]["task_id"] not in json.dumps(hidden)


def test_digest_mismatch_does_not_mint_an_approval() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview = _preview(bundle, created["output"]["task_id"])
    refused = bundle.service.decide_approval(
        {
            "operation_id": preview["output"]["operation_id"],
            "decision": "APPROVE",
            "idempotency_key": new_key(),
            "bound_digest": "not-the-preview",
            "expires_at": "2026-10-08T01:00:00Z",
        },
        presented=presented(),
    )
    assert refused["error"]["code"] == "APPROVAL_STALE"
    assert "approval_id" not in json.dumps(refused)
    assert bundle.repository.unit.operations[preview["output"]["operation_id"]].approval_id is None
