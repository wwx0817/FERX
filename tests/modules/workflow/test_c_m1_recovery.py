"""C-M1 recovery: unknown stays unknown, not-sent reopens the same operation."""

from __future__ import annotations

import json

from tests.modules.workflow.support import build, new_key, presented
from tests.modules.workflow.test_c_m1_claim import _approve, _preview


def _claimed(bundle):
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview_key = new_key()
    preview = _preview(bundle, created["output"]["task_id"], key=preview_key)
    operation_id = preview["output"]["operation_id"]
    approved = _approve(bundle, operation_id)
    claimed = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approved["output"]["approval_id"],
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    return preview_key, operation_id, claimed["output"], approved["output"]["approval_id"]


def test_lost_response_stays_unknown_until_human_review() -> None:
    bundle = build(submit="RESPONSE_LOST")
    origin_key, operation_id, claimed, _approval = _claimed(bundle)
    lost = bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": claimed["claim_proof_id"],
            "intent_id": claimed["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert lost["error"]["code"] == "TIMEOUT"
    assert "output" not in lost
    viewed = bundle.service.get_operation(
        {"operation_id": operation_id}, presented=presented()
    )
    assert viewed["output"]["operation"]["state"] == "UNKNOWN"
    assert viewed["output"]["operation"]["claim_state"] == "CLAIMED"
    wrong_key = bundle.service.reconcile_operation(
        {"operation_id": operation_id, "idempotency_key": new_key()},
        presented=presented(),
    )
    assert wrong_key["error"]["code"] == "VALIDATION_FAILED"
    pending = bundle.service.reconcile_operation(
        {"operation_id": operation_id, "idempotency_key": origin_key},
        presented=presented(),
    )
    assert pending["output"]["result_kind"] == "STILL_UNKNOWN"
    assert pending["output"]["handling"] == "NEEDS_HUMAN"
    assert pending["output"]["external_resent"] is False
    assert pending["output"]["business_success"] is False
    still = bundle.service.get_operation(
        {"operation_id": operation_id}, presented=presented()
    )
    assert still["output"]["operation"]["state"] == "UNKNOWN"


def test_not_sent_repreview_uses_the_same_operation_and_a_new_approval() -> None:
    bundle = build(submit="RESPONSE_LOST")
    _origin, operation_id, claimed, old_approval = _claimed(bundle)
    bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": claimed["claim_proof_id"],
            "intent_id": claimed["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    unproven = bundle.service.record_not_sent(
        {
            "operation_id": operation_id,
            "not_sent_evidence_ref": "guess",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert unproven["error"]["code"] == "EVIDENCE_REQUIRED"
    assert bundle.service.get_operation(
        {"operation_id": operation_id}, presented=presented()
    )["output"]["operation"]["state"] == "UNKNOWN"
    bundle.evidence.accepted.add("proof-1")
    recorded = bundle.service.record_not_sent(
        {
            "operation_id": operation_id,
            "not_sent_evidence_ref": "proof-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    assert recorded["output"]["result_kind"] == "FAILED_NOT_SENT"
    assert recorded["output"]["approval_reusable"] is False
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    task_id = bundle.repository.unit.operations[operation_id].task_id
    del created
    again = bundle.service.preview_action(
        {
            "task_id": task_id,
            "idempotency_key": new_key(),
            "operation_id": operation_id,
            "target_ref": "target-1",
            "action": "record",
            "param_digest": "digest-1",
            "expected_revision": 1,
            "quantity": 2,
        },
        presented=presented(),
    )
    assert again["output"]["operation_id"] == operation_id
    renewed = _approve(bundle, operation_id)
    assert renewed["output"]["approval_id"] != old_approval
    reused = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": old_approval,
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    assert reused["error"]["code"] in {"NO_RECORD", "APPROVAL_REVOKED"}


def test_pause_keeps_unknown_and_resume_does_not_revive_approval() -> None:
    bundle = build(submit="RESPONSE_LOST")
    _origin, operation_id, claimed, approval_id = _claimed(bundle)
    bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": claimed["claim_proof_id"],
            "intent_id": claimed["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    task_id = bundle.repository.unit.operations[operation_id].task_id
    paused = bundle.service.pause_task(
        {"task_id": task_id, "idempotency_key": new_key()}, presented=presented()
    )
    assert paused["output"]["in_flight_preserved"] is True
    assert bundle.service.get_operation(
        {"operation_id": operation_id}, presented=presented()
    )["output"]["operation"]["state"] == "UNKNOWN"
    blocked = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approval_id,
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    assert blocked["error"]["code"] == "VALIDATION_FAILED"
    resumed = bundle.service.resume_task(
        {"task_id": task_id, "idempotency_key": new_key()}, presented=presented()
    )
    assert resumed["output"]["old_approval_revived"] is False
    assert resumed["output"]["task_state"] == "OPEN"


def test_other_enterprise_and_denied_caller_do_not_see_the_task() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    task_id = created["output"]["task_id"]
    hidden = bundle.service.get_task_progress(
        {"task_id": task_id}, presented=presented("b")
    )
    assert hidden["error"]["code"] == "RESOURCE_NOT_VISIBLE"
    assert task_id not in json.dumps(hidden)
    bundle.identity.decisions[("principal-b", "c.task.read")] = "DENY"
    denied_known = bundle.service.get_task_progress(
        {"task_id": task_id}, presented=presented("b")
    )
    denied_missing = bundle.service.get_task_progress(
        {"task_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
        presented=presented("b"),
    )
    assert denied_known["error"]["code"] == "PERMISSION_DENIED"
    assert denied_missing["error"]["code"] == "PERMISSION_DENIED"


def test_progress_timeout_is_not_a_zero_count() -> None:
    bundle = build(submit="CALL_TIMEOUT")
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    # create uses the same policy object; force only the read to time out
    bundle.submit.value = "RECORDED"
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    bundle.submit.value = "CALL_TIMEOUT"
    timed = bundle.service.get_task_progress(
        {"task_id": created["output"]["task_id"]}, presented=presented()
    )
    assert timed["error"]["code"] == "TIMEOUT"
    assert "count" not in json.dumps(timed)


def test_cancel_keeps_unknown_and_blocks_a_new_claim() -> None:
    bundle = build(submit="RESPONSE_LOST")
    _origin, operation_id, claimed, approval_id = _claimed(bundle)
    bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": claimed["claim_proof_id"],
            "intent_id": claimed["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    task_id = bundle.repository.unit.operations[operation_id].task_id
    cancelled = bundle.service.cancel_task(
        {"task_id": task_id, "idempotency_key": new_key()}, presented=presented()
    )
    assert cancelled["output"]["task_state"] == "CANCELLED"
    assert bundle.service.get_operation(
        {"operation_id": operation_id}, presented=presented()
    )["output"]["operation"]["state"] == "UNKNOWN"
    blocked = bundle.service.claim_authorization(
        {
            "operation_id": operation_id,
            "approval_id": approval_id,
            "idempotency_key": new_key(),
            "holder_id": "holder-1",
            "execution_mode": "SIMULATED",
        },
        presented=presented(),
    )
    assert blocked["error"]["code"] == "VALIDATION_FAILED"


def test_readback_match_records_success_and_mismatch_does_not() -> None:
    bundle = build(submit="RESPONSE_LOST")
    origin, operation_id, claimed, _approval = _claimed(bundle)
    bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": claimed["claim_proof_id"],
            "intent_id": claimed["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    bundle.readback.value = "MISMATCH"
    mismatch = bundle.service.reconcile_operation(
        {"operation_id": operation_id, "idempotency_key": origin},
        presented=presented(),
    )
    assert mismatch["error"]["code"] == "BUSINESS_RESULT_MISMATCH"
    assert bundle.repository.unit.operations[operation_id].state == "UNKNOWN"
    bundle.readback.value = "MATCH"
    bundle.audit.ok = False
    blocked = bundle.service.reconcile_operation(
        {"operation_id": operation_id, "idempotency_key": origin},
        presented=presented(),
    )
    assert blocked["error"]["code"] == "AUDIT_UNAVAILABLE"
    assert bundle.repository.unit.operations[operation_id].state == "UNKNOWN"
    bundle.audit.ok = True
    matched = bundle.service.reconcile_operation(
        {"operation_id": operation_id, "idempotency_key": origin},
        presented=presented(),
    )
    assert matched["output"]["result_kind"] == "RECONCILED"
    assert matched["output"]["business_success"] is True
    assert matched["output"]["external_resent"] is False
    assert bundle.repository.unit.operations[operation_id].state == "SUCCEEDED"


def test_unknown_progress_count_is_null() -> None:
    bundle = build(submit="RESPONSE_LOST")
    _origin, operation_id, claimed, _approval = _claimed(bundle)
    bundle.service.submit_simulated_result(
        {
            "operation_id": operation_id,
            "claim_proof_id": claimed["claim_proof_id"],
            "intent_id": claimed["intent_id"],
            "lease_epoch": 1,
            "holder_id": "holder-1",
            "idempotency_key": new_key(),
        },
        presented=presented(),
    )
    task_id = bundle.repository.unit.operations[operation_id].task_id
    progress = bundle.service.get_task_progress(
        {"task_id": task_id}, presented=presented()
    )
    assert progress["output"]["progress"]["status"] == "UNKNOWN"
    assert progress["output"]["progress"]["count"] is None


def test_closed_switches_stay_distinct_from_success() -> None:
    disabled = build(enabled=False)
    missing = build(present=False)
    production = build(production=True)
    empty = build()
    assert disabled.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )["error"]["code"] == "MODULE_DISABLED"
    assert missing.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )["error"]["code"] == "CONFIG_MISSING"
    assert production.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented("test"),
    )["error"]["code"] == "TEST_IDENTITY_REJECTED"
    absent = empty.service.get_operation(
        {"operation_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
        presented=presented(),
    )
    assert absent["output"]["status"] == "NO_RECORD"
    assert absent["output"]["operation"] is None


def test_sources_do_not_embed_a_database_engine() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "src/ferx/modules/workflow"
    text = "\n".join(path.read_text() for path in root.glob("*.py")).lower()
    assert "sqlite" not in text
    assert "create_all" not in text
    assert "sqlalchemy" not in text
