"""C-M1 dry run calculates impact and writes nothing."""

from __future__ import annotations

from tests.modules.workflow.support import build, new_key, presented
from tests.modules.workflow.test_c_m1_claim import _preview


def test_dry_run_does_not_change_state_ledger_or_authorization() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview = _preview(bundle, created["output"]["task_id"])
    operation_id = preview["output"]["operation_id"]
    before = (
        bundle.repository.unit.operations[operation_id].state,
        bundle.repository.unit.operations[operation_id].claim_state,
        len(bundle.repository.unit.idempotency),
    )
    result = bundle.service.dry_run_action(
        {
            "operation_id": operation_id,
            "target_ref": "target-1",
            "action": "record",
            "param_digest": "digest-1",
            "expected_revision": 1,
        },
        presented=presented(),
    )
    after = (
        bundle.repository.unit.operations[operation_id].state,
        bundle.repository.unit.operations[operation_id].claim_state,
        len(bundle.repository.unit.idempotency),
    )
    assert result["output"]["result_kind"] == "IMPACT_CALCULATED"
    assert result["output"]["business_state_changed"] is False
    assert result["output"]["ledger_written"] is False
    assert result["output"]["authorization_consumed"] is False
    assert result["output"]["external_request_sent"] is False
    assert result["output"]["impacts"][0]["after"] == 2
    assert before == after
    assert preview["output"]["consumed"] is False


def test_dry_run_audit_failure_returns_no_impacts() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview = _preview(bundle, created["output"]["task_id"])
    operation_id = preview["output"]["operation_id"]
    before = (
        bundle.repository.unit.operations[operation_id].state,
        len(bundle.repository.unit.idempotency),
    )
    bundle.audit.ok = False
    refused = bundle.service.dry_run_action(
        {
            "operation_id": operation_id,
            "target_ref": "target-1",
            "action": "record",
            "param_digest": "digest-1",
            "expected_revision": 1,
        },
        presented=presented(),
    )
    after = (
        bundle.repository.unit.operations[operation_id].state,
        len(bundle.repository.unit.idempotency),
    )
    assert refused["error"]["code"] == "AUDIT_UNAVAILABLE"
    assert "impacts" not in refused
    assert before == after


def test_dry_run_rejects_a_moved_revision() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview = _preview(bundle, created["output"]["task_id"])
    bundle.revisions.values[("tenant-a", "target-1")] = 4
    refused = bundle.service.dry_run_action(
        {
            "operation_id": preview["output"]["operation_id"],
            "target_ref": "target-1",
            "action": "record",
            "param_digest": "digest-1",
            "expected_revision": 1,
        },
        presented=presented(),
    )
    assert refused["error"]["code"] == "STALE_REVISION"
    assert "impacts" not in refused


def test_preview_text_is_not_a_dry_run() -> None:
    bundle = build()
    created = bundle.service.create_task(
        {"idempotency_key": new_key(), "flow_key": "fixed.record-only"},
        presented=presented(),
    )
    preview = _preview(bundle, created["output"]["task_id"])
    assert preview["output"]["result_kind"] == "PREVIEWED"
    assert "impacts" not in preview["output"]
    assert preview["output"]["consumed"] is False
