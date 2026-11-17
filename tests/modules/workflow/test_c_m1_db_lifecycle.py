"""Durable approval, lease fence, and unknown recovery on the installed tables."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from ferx.modules.workflow.postgres import (
    ApprovalExpired,
    DigestMismatch,
    IdempotencyConflict,
    LeaseConflict,
    NotConnected,
    PermissionDenied,
    PostgresWorkflow,
    RevisionConflict,
    ServiceDenied,
    TaskNotOpen,
)
from ferx.modules.workflow.rules import binding_digest
from tests.modules.workflow.d_setup import given_principal

_ACCESS = Path(__file__).resolve().parents[3] / "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json"


def _bound() -> str:
    return binding_digest(
        target_ref="target-1",
        action="record",
        param_digest="ab" * 32,
        quantity=2,
        revision=1,
    )


def _store() -> PostgresWorkflow:
    raw = json.loads(_ACCESS.read_text())
    return PostgresWorkflow(raw["database_url"])


def _ready_preview(store: PostgresWorkflow) -> dict[str, object]:
    ids = {
        "tenant_id": uuid4(),
        "owner": uuid4(),
        "task_id": uuid4(),
        "operation_id": uuid4(),
    }
    given_principal(ids["tenant_id"], ids["owner"])
    store.preview(
        tenant_id=ids["tenant_id"],
        task_id=ids["task_id"],
        operation_id=ids["operation_id"],
        owner_principal_id=ids["owner"],
        target_ref="target-1",
        param_digest="ab" * 32,
        quantity=2,
        revision=1,
        idempotency_key=uuid4(),
    )
    return ids


def _ready(store: PostgresWorkflow, expires: datetime) -> dict[str, object]:
    ids = {
        "tenant_id": uuid4(),
        "owner": uuid4(),
        "task_id": uuid4(),
        "operation_id": uuid4(),
        "approval_id": uuid4(),
        "claim_id": uuid4(),
        "intent_id": uuid4(),
    }
    given_principal(ids["tenant_id"], ids["owner"])
    store.preview(
        tenant_id=ids["tenant_id"],
        task_id=ids["task_id"],
        operation_id=ids["operation_id"],
        owner_principal_id=ids["owner"],
        target_ref="target-1",
        param_digest="ab" * 32,
        quantity=2,
        revision=1,
        idempotency_key=uuid4(),
    )
    store.approve(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        approval_id=ids["approval_id"],
        expires_at=expires,
    )
    return ids


def test_second_holder_cannot_take_the_lease_and_a_fresh_read_sees_the_first() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        store.take_lease(
            tenant_id=ids["tenant_id"],
            operation_id=ids["operation_id"],
            claim_id=uuid4(),
            intent_id=uuid4(),
            holder_id="holder-2",
            lease_epoch=1,
            lease_expires_at=expires,
        )
    found = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert found is not None
    assert found["state"] == "CLAIMED"
    assert found["claim_state"] == "CLAIMED"


def test_expired_lease_does_not_consume() -> None:
    store = _store()
    expires = datetime.now(UTC) - timedelta(seconds=5)
    ids = _ready(store, expires + timedelta(hours=1))
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    assert store.submit(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        holder_id="holder-1",
        now=datetime.now(UTC),
    ) == "STALE"
    found = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert found is not None
    assert found["state"] == "CLAIMED"
    assert found["approval_state"] == "APPROVED"


def test_submit_consumes_once_and_a_new_connection_sees_it() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    assert store.submit(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        holder_id="holder-1",
        now=datetime.now(UTC),
    ) == "SIMULATED_RECORDED"
    found = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert found is not None
    assert found["state"] == "SIMULATED_RECORDED"
    assert found["claim_state"] == "CONSUMED"
    assert found["approval_state"] == "CONSUMED"


def test_dry_run_does_not_write_the_operation() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    bound = _bound()
    before = store.dry_run(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        target_ref="target-1",
        bound_digest=bound,
    )
    after = _store().dry_run(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        target_ref="target-1",
        bound_digest=bound,
    )
    assert before["written"] is False
    assert before["external_request_sent"] is False
    assert after["state"] == before["state"] == "APPROVED"
    assert after["ledger_count"] == before["ledger_count"]
    assert after["quantity"] == 2


def test_not_sent_repreview_uses_the_same_operation_and_a_new_approval() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    store.mark_not_sent(
        tenant_id=ids["tenant_id"], operation_id=ids["operation_id"], evidence_ref="proof-1"
    )
    store.repreview(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    new_approval = uuid4()
    store.approve(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        approval_id=new_approval,
        expires_at=expires,
    )
    found = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert found is not None
    assert found["state"] == "APPROVED"
    assert found["approval_id"] == new_approval
    assert found["approval_id"] != ids["approval_id"]


def test_pause_keeps_unknown_and_blocks_a_new_claim() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    store.lose_response(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    store.pause(tenant_id=ids["tenant_id"], task_id=ids["task_id"])
    paused_operation = uuid4()
    store.preview(
        tenant_id=ids["tenant_id"],
        task_id=ids["task_id"],
        operation_id=paused_operation,
        owner_principal_id=ids["owner"],
        target_ref="target-1",
        param_digest="ab" * 32,
        quantity=2,
        revision=1,
        idempotency_key=uuid4(),
    )
    store.approve(
        tenant_id=ids["tenant_id"],
        operation_id=paused_operation,
        approval_id=uuid4(),
        expires_at=expires,
    )
    with pytest.raises(TaskNotOpen):
        store.take_lease(
            tenant_id=ids["tenant_id"],
            operation_id=paused_operation,
            claim_id=uuid4(),
            intent_id=uuid4(),
            holder_id="holder-2",
            lease_epoch=1,
            lease_expires_at=expires,
        )
    unknown = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    blocked = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=paused_operation)
    assert unknown is not None and unknown["state"] == "UNKNOWN"
    assert blocked is not None and blocked["state"] == "APPROVED"
    assert blocked["claim_state"] == "UNCLAIMED"


def test_rejected_approval_and_moved_revision_do_not_claim() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    rejected = _ready_preview(store)
    store.reject(
        tenant_id=rejected["tenant_id"],
        operation_id=rejected["operation_id"],
        approval_id=uuid4(),
        expires_at=expires,
    )
    with pytest.raises(LeaseConflict):
        store.take_lease(
            tenant_id=rejected["tenant_id"],
            operation_id=rejected["operation_id"],
            claim_id=uuid4(),
            intent_id=uuid4(),
            holder_id="holder-1",
            lease_epoch=1,
            lease_expires_at=expires,
        )
    stayed = _store().read_operation(
        tenant_id=rejected["tenant_id"], operation_id=rejected["operation_id"]
    )
    assert stayed is not None and stayed["state"] == "REJECTED"
    assert stayed["claim_state"] == "UNCLAIMED"
    moved = _ready(store, expires)
    with pytest.raises(RevisionConflict):
        store.take_lease(
            tenant_id=moved["tenant_id"],
            operation_id=moved["operation_id"],
            claim_id=uuid4(),
            intent_id=uuid4(),
            holder_id="holder-1",
            lease_epoch=1,
            lease_expires_at=expires,
            expected_revision=9,
        )
    untouched = _store().read_operation(
        tenant_id=moved["tenant_id"], operation_id=moved["operation_id"]
    )
    assert untouched is not None and untouched["state"] == "APPROVED"
    assert untouched["claim_state"] == "UNCLAIMED"


def test_wrong_digest_does_not_mint_an_approval() -> None:
    store = _store()
    preview = _ready_preview(store)
    with pytest.raises(DigestMismatch):
        store.approve(
            tenant_id=preview["tenant_id"],
            operation_id=preview["operation_id"],
            approval_id=uuid4(),
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            bound_digest="cd" * 32,
        )
    found = _store().read_operation(
        tenant_id=preview["tenant_id"], operation_id=preview["operation_id"]
    )
    assert found is not None
    assert found["state"] == "AWAITING_DECISION"
    assert found["approval_id"] is None


def test_cancel_keeps_unknown_and_blocks_a_new_claim() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    store.lose_response(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    store.cancel(tenant_id=ids["tenant_id"], task_id=ids["task_id"])
    fresh = uuid4()
    store.preview(
        tenant_id=ids["tenant_id"],
        task_id=ids["task_id"],
        operation_id=fresh,
        owner_principal_id=ids["owner"],
        target_ref="target-1",
        param_digest="ab" * 32,
        quantity=2,
        revision=1,
        idempotency_key=uuid4(),
    )
    store.approve(
        tenant_id=ids["tenant_id"],
        operation_id=fresh,
        approval_id=uuid4(),
        expires_at=expires,
    )
    with pytest.raises(TaskNotOpen):
        store.take_lease(
            tenant_id=ids["tenant_id"],
            operation_id=fresh,
            claim_id=uuid4(),
            intent_id=uuid4(),
            holder_id="holder-2",
            lease_epoch=1,
            lease_expires_at=expires,
        )
    unknown = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert unknown is not None and unknown["state"] == "UNKNOWN"
    assert _store().progress_count(tenant_id=ids["tenant_id"], task_id=ids["task_id"]) is None


def test_live_mode_expired_approval_and_service_identity_do_not_grant() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    live = _ready(store, expires)
    with pytest.raises(NotConnected):
        store.take_lease(
            tenant_id=live["tenant_id"],
            operation_id=live["operation_id"],
            claim_id=uuid4(),
            intent_id=uuid4(),
            holder_id="holder-1",
            lease_epoch=1,
            lease_expires_at=expires,
            execution_mode="LIVE",
        )
    assert _store().read_operation(
        tenant_id=live["tenant_id"], operation_id=live["operation_id"]
    )["claim_state"] == "UNCLAIMED"
    stale = _ready_preview(store)
    store.approve(
        tenant_id=stale["tenant_id"],
        operation_id=stale["operation_id"],
        approval_id=uuid4(),
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    with pytest.raises(ApprovalExpired):
        store.take_lease(
            tenant_id=stale["tenant_id"],
            operation_id=stale["operation_id"],
            claim_id=uuid4(),
            intent_id=uuid4(),
            holder_id="holder-1",
            lease_epoch=1,
            lease_expires_at=expires,
            now=datetime.now(UTC),
        )
    service = uuid4()
    preview = _ready_preview(store)
    given_principal(preview["tenant_id"], service, kind="SERVICE")
    with pytest.raises(ServiceDenied):
        store.approve(
            tenant_id=preview["tenant_id"],
            operation_id=preview["operation_id"],
            approval_id=uuid4(),
            expires_at=expires,
            principal_id=service,
        )
    found = _store().read_operation(
        tenant_id=preview["tenant_id"], operation_id=preview["operation_id"]
    )
    assert found is not None and found["approval_id"] is None


def test_dry_run_rejects_a_moved_revision_without_writing() -> None:
    store = _store()
    ids = _ready(store, datetime.now(UTC) + timedelta(minutes=15))
    result = store.dry_run(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        target_ref="target-1",
        bound_digest=_bound(),
        expected_revision=9,
    )
    assert result["stale"] is True
    assert result["written"] is False
    found = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert found is not None and found["state"] == "APPROVED"


def test_same_preview_key_replays_and_a_new_target_conflicts() -> None:
    store = _store()
    tenant = uuid4()
    task_id = uuid4()
    owner = uuid4()
    given_principal(tenant, owner)
    key = uuid4()
    first = uuid4()
    assert store.preview(
        tenant_id=tenant,
        task_id=task_id,
        operation_id=first,
        owner_principal_id=owner,
        target_ref="target-1",
        param_digest="ab" * 32,
        quantity=2,
        revision=1,
        idempotency_key=key,
    ) == "CREATED"
    assert store.preview(
        tenant_id=tenant,
        task_id=task_id,
        operation_id=uuid4(),
        owner_principal_id=owner,
        target_ref="target-1",
        param_digest="ab" * 32,
        quantity=2,
        revision=1,
        idempotency_key=key,
    ) == str(first)
    assert _store().read_operation(tenant_id=tenant, operation_id=first) is not None
    with pytest.raises(IdempotencyConflict):
        store.preview(
            tenant_id=tenant,
            task_id=task_id,
            operation_id=uuid4(),
            owner_principal_id=owner,
            target_ref="target-2",
            param_digest="ab" * 32,
            quantity=2,
            revision=1,
            idempotency_key=key,
        )


def test_revoked_principal_is_refused_before_replay() -> None:
    store = _store()
    tenant = uuid4()
    owner = uuid4()
    given_principal(tenant, owner)
    key = uuid4()
    operation_id = uuid4()
    binding = {
        "target_ref": "target-1",
        "param_digest": "ab" * 32,
        "quantity": 2,
        "revision": 1,
    }
    assert store.preview(
        tenant_id=tenant,
        task_id=uuid4(),
        operation_id=operation_id,
        owner_principal_id=owner,
        idempotency_key=key,
        **binding,
    ) == "CREATED"
    raw = json.loads(_ACCESS.read_text())
    url = raw["database_url"].replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url) as conn, conn.transaction():
        conn.execute("select set_config('ferx.tenant_id', %s, true)", (str(tenant),))
        conn.execute(
            "update d_principals set revoked = true where tenant_id = %s and principal_id = %s",
            (tenant, owner),
        )
    with pytest.raises(PermissionDenied) as denied:
        store.preview(
            tenant_id=tenant,
            task_id=uuid4(),
            operation_id=uuid4(),
            owner_principal_id=owner,
            idempotency_key=key,
            **binding,
        )
    assert str(operation_id) not in str(denied.value)


def test_matching_readback_succeeds_and_a_mismatch_does_not() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    store.lose_response(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert store.reconcile(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        observed_digest="cd" * 32,
    ) == "BUSINESS_RESULT_MISMATCH"
    mismatched = _store().read_operation(
        tenant_id=ids["tenant_id"], operation_id=ids["operation_id"]
    )
    assert mismatched is not None
    assert mismatched["state"] == "UNKNOWN"
    assert mismatched["readback_state"] == "NOT_MATCH"
    assert store.reconcile(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        observed_digest=_bound(),
    ) == "RECONCILED"
    matched = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert matched is not None and matched["state"] == "SUCCEEDED"
    assert matched["readback_state"] == "MATCH"


def test_second_submit_does_not_consume_again() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    assert store.submit(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        holder_id="holder-1",
        now=datetime.now(UTC),
    ) == "SIMULATED_RECORDED"
    assert store.submit(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        holder_id="holder-1",
        now=datetime.now(UTC),
    ) == "REPLAYED"
    found = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert found is not None and found["claim_state"] == "CONSUMED"


def test_resume_reopens_the_task_without_reviving_an_old_approval() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    store.submit(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        holder_id="holder-1",
        now=datetime.now(UTC),
    )
    store.pause(tenant_id=ids["tenant_id"], task_id=ids["task_id"])
    store.resume(tenant_id=ids["tenant_id"], task_id=ids["task_id"])
    task = _store().read_task(tenant_id=ids["tenant_id"], task_id=ids["task_id"])
    operation = _store().read_operation(
        tenant_id=ids["tenant_id"], operation_id=ids["operation_id"]
    )
    assert task is not None and task["state"] == "OPEN"
    assert operation is not None and operation["approval_state"] == "CONSUMED"


def test_lost_response_stays_unknown_for_a_new_connection() -> None:
    store = _store()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    ids = _ready(store, expires)
    store.take_lease(
        tenant_id=ids["tenant_id"],
        operation_id=ids["operation_id"],
        claim_id=ids["claim_id"],
        intent_id=ids["intent_id"],
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
    )
    store.lose_response(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    store.keep_unknown(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    found = _store().read_operation(tenant_id=ids["tenant_id"], operation_id=ids["operation_id"])
    assert found is not None
    assert found["state"] == "UNKNOWN"
    assert found["intent_state"] == "UNKNOWN"
    assert found["handling"] == "NEEDS_HUMAN"
    assert found["approval_state"] == "APPROVED"
