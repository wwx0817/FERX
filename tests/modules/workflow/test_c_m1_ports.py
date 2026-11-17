"""Issued approvals bind the caller's target. Consume joins the caller transaction."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from ferx.modules.workflow.gateway import RecordOnlyGateway
from ferx.modules.workflow.postgres import (
    BindingMismatch,
    DigestMismatch,
    HolderMismatch,
    PostgresWorkflow,
    PrincipalMissing,
    RecordOnlyBoundary,
    RevisionConflict,
    ServiceDenied,
)
from ferx.modules.workflow.rules import binding_digest
from tests.modules.workflow.d_setup import given_principal

_ACCESS = Path(__file__).resolve().parents[3] / "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json"
_PARAM = "ab" * 32


def _gate() -> RecordOnlyGateway:
    raw = json.loads(_ACCESS.read_text())
    return RecordOnlyGateway(raw["database_url"])


def _store() -> PostgresWorkflow:
    raw = json.loads(_ACCESS.read_text())
    return PostgresWorkflow(raw["database_url"])


def _bound(target: str, quantity: int = 3, revision: int = 4) -> str:
    return binding_digest(
        target_ref=target,
        action="record",
        param_digest=_PARAM,
        quantity=quantity,
        revision=revision,
    )


def test_issue_binds_the_callers_target_and_does_not_insert_a_principal() -> None:
    gate = _gate()
    tenant = uuid4()
    owner = uuid4()
    operation_id = uuid4()
    with pytest.raises(PrincipalMissing):
        gate.issue_record_approval(
            tenant_id=tenant,
            task_id=uuid4(),
            operation_id=operation_id,
            approval_id=uuid4(),
            owner_principal_id=owner,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            idempotency_key=uuid4(),
            target_ref="order-9",
            param_digest=_PARAM,
            quantity=3,
            revision=4,
        )
    assert gate.read_cycle(tenant_id=tenant, operation_id=operation_id) is None
    given_principal(tenant, owner)
    issued = gate.issue_record_approval(
        tenant_id=tenant,
        task_id=uuid4(),
        operation_id=operation_id,
        approval_id=uuid4(),
        owner_principal_id=owner,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
        idempotency_key=uuid4(),
        target_ref="order-9",
        param_digest=_PARAM,
        quantity=3,
        revision=4,
    )
    assert issued.target_ref == "order-9"
    assert issued.quantity == 3
    assert issued.revision == 4
    assert issued.bound_digest == _bound("order-9")
    seen = _gate().read_cycle(tenant_id=tenant, operation_id=operation_id)
    assert seen is not None
    assert seen.target_ref == "order-9"
    assert seen.quantity == 3
    assert seen.revision == 4
    assert seen.approval_expires_at is not None


def test_claim_checks_revision_and_expiry_and_holder_gates_later_moves() -> None:
    gate = _gate()
    tenant = uuid4()
    owner = uuid4()
    task_id = uuid4()
    operation_id = uuid4()
    approval_id = uuid4()
    given_principal(tenant, owner)
    expires = datetime.now(UTC) + timedelta(minutes=15)
    gate.issue_record_approval(
        tenant_id=tenant,
        task_id=task_id,
        operation_id=operation_id,
        approval_id=approval_id,
        owner_principal_id=owner,
        expires_at=expires,
        idempotency_key=uuid4(),
        target_ref="order-9",
        param_digest=_PARAM,
        quantity=3,
        revision=4,
    )
    with pytest.raises(RevisionConflict):
        gate.claim(
            tenant_id=tenant,
            operation_id=operation_id,
            approval_id=approval_id,
            claim_id=uuid4(),
            intent_id=uuid4(),
            holder_id="holder-1",
            lease_epoch=1,
            lease_expires_at=expires,
            now=datetime.now(UTC),
            expected_revision=9,
        )
    claim_id = uuid4()
    intent_id = uuid4()
    claimed = gate.claim(
        tenant_id=tenant,
        operation_id=operation_id,
        approval_id=approval_id,
        claim_id=claim_id,
        intent_id=intent_id,
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
        now=datetime.now(UTC),
        expected_revision=4,
    )
    assert claimed.external_request_sent is False
    with pytest.raises(HolderMismatch):
        gate.mark_unknown(tenant_id=tenant, operation_id=operation_id, holder_id="other")
    assert _gate().read_cycle(tenant_id=tenant, operation_id=operation_id).state == "CLAIMED"
    with pytest.raises(HolderMismatch):
        gate.mark_not_sent(
            tenant_id=tenant,
            operation_id=operation_id,
            evidence_ref="proof-1",
            holder_id="other",
        )
    cycle = _gate().read_cycle(tenant_id=tenant, operation_id=operation_id)
    assert cycle is not None and cycle.lease_expires_at is not None
    assert cycle.state == "CLAIMED"


def test_consume_uses_the_caller_transaction_and_checks_the_binding() -> None:
    gate = _gate()
    tenant = uuid4()
    owner = uuid4()
    task_id = uuid4()
    operation_id = uuid4()
    approval_id = uuid4()
    claim_id = uuid4()
    intent_id = uuid4()
    given_principal(tenant, owner)
    expires = datetime.now(UTC) + timedelta(minutes=15)
    issued = gate.issue_record_approval(
        tenant_id=tenant,
        task_id=task_id,
        operation_id=operation_id,
        approval_id=approval_id,
        owner_principal_id=owner,
        expires_at=expires,
        idempotency_key=uuid4(),
        target_ref="order-9",
        param_digest=_PARAM,
        quantity=3,
        revision=4,
    )
    gate.claim(
        tenant_id=tenant,
        operation_id=operation_id,
        approval_id=approval_id,
        claim_id=claim_id,
        intent_id=intent_id,
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
        now=datetime.now(UTC),
        expected_revision=4,
    )
    with pytest.raises(BindingMismatch):
        gate.consume(
            tenant_id=tenant,
            operation_id=operation_id,
            claim_proof_id=claim_id,
            intent_id=intent_id,
            holder_id="holder-1",
            lease_epoch=1,
            target_ref="order-9",
            bound_digest="cd" * 32,
            now=datetime.now(UTC),
        )
    assert _gate().read_cycle(tenant_id=tenant, operation_id=operation_id).state == "CLAIMED"
    raw = json.loads(_ACCESS.read_text())
    url = raw["database_url"].replace("postgresql+psycopg://", "postgresql://", 1)
    conn = psycopg.connect(url)
    try:
        gate.consume(
            tenant_id=tenant,
            operation_id=operation_id,
            claim_proof_id=claim_id,
            intent_id=intent_id,
            holder_id="holder-1",
            lease_epoch=1,
            target_ref="order-9",
            bound_digest=issued.bound_digest,
            now=datetime.now(UTC),
            conn=conn,
        )
        assert _gate().read_cycle(tenant_id=tenant, operation_id=operation_id).state == "CLAIMED"
        conn.commit()
    finally:
        conn.close()
    done = _gate().read_cycle(tenant_id=tenant, operation_id=operation_id)
    assert done is not None and done.state == "SIMULATED_RECORDED"
    cycles = _gate().read_cycles(tenant_id=tenant, task_id=task_id)
    assert [item.operation_id for item in cycles] == [operation_id]


def test_l_cursor_consumes_inside_the_open_transaction() -> None:
    gate = _gate()
    tenant = uuid4()
    owner = uuid4()
    operation_id = uuid4()
    approval_id = uuid4()
    claim_id = uuid4()
    given_principal(tenant, owner)
    expires = datetime.now(UTC) + timedelta(minutes=15)
    issued = gate.issue_record_approval(
        tenant_id=tenant,
        task_id=uuid4(),
        operation_id=operation_id,
        approval_id=approval_id,
        owner_principal_id=owner,
        expires_at=expires,
        idempotency_key=uuid4(),
        target_ref="l.instance_profile:t:p:7",
        param_digest=_PARAM,
        quantity=1,
        revision=7,
    )
    gate.claim(
        tenant_id=tenant,
        operation_id=operation_id,
        approval_id=approval_id,
        claim_id=claim_id,
        intent_id=uuid4(),
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
        now=datetime.now(UTC),
        expected_revision=7,
    )
    raw = json.loads(_ACCESS.read_text())
    url = raw["database_url"].replace("postgresql+psycopg://", "postgresql://", 1)
    conn = psycopg.connect(url)
    try:
        with conn.cursor() as cursor:
            with pytest.raises(BindingMismatch):
                gate.consume_in_transaction(
                    cursor,
                    tenant_id=str(tenant),
                    operation_id=str(operation_id),
                    claim_proof_id=str(claim_id),
                    holder_id="holder-1",
                    lease_epoch=1,
                    target_ref="l.instance_profile:t:p:7",
                    bound_digest="cd" * 32,
                )
            recorded = gate.consume_in_transaction(
                cursor,
                tenant_id=str(tenant),
                operation_id=str(operation_id),
                claim_proof_id=str(claim_id),
                holder_id="holder-1",
                lease_epoch=1,
                target_ref="l.instance_profile:t:p:7",
                bound_digest=issued.bound_digest,
            )
        assert recorded == "SIMULATED_RECORDED"
        assert _gate().read_cycle(tenant_id=tenant, operation_id=operation_id).state == "CLAIMED"
        conn.commit()
    finally:
        conn.close()
    assert _gate().read_cycle(tenant_id=tenant, operation_id=operation_id).state == "SIMULATED_RECORDED"


def test_publish_is_refused_and_a_service_cannot_issue() -> None:
    gate = _gate()
    tenant = uuid4()
    with pytest.raises(RecordOnlyBoundary):
        gate.issue_record_approval(
            tenant_id=tenant,
            task_id=uuid4(),
            operation_id=uuid4(),
            approval_id=uuid4(),
            owner_principal_id=uuid4(),
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            idempotency_key=uuid4(),
            target_ref="order-9",
            param_digest=_PARAM,
            quantity=3,
            revision=4,
            action="publish",
        )
    service = uuid4()
    owner = uuid4()
    given_principal(tenant, service, kind="SERVICE")
    given_principal(tenant, owner)
    with pytest.raises(ServiceDenied):
        gate.issue_record_approval(
            tenant_id=tenant,
            task_id=uuid4(),
            operation_id=uuid4(),
            approval_id=uuid4(),
            owner_principal_id=owner,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
            idempotency_key=uuid4(),
            target_ref="order-9",
            param_digest=_PARAM,
            quantity=3,
            revision=4,
            principal_id=service,
        )


def test_dry_run_and_readback_transition_are_on_the_port() -> None:
    gate = _gate()
    tenant = uuid4()
    owner = uuid4()
    task_id = uuid4()
    operation_id = uuid4()
    given_principal(tenant, owner)
    expires = datetime.now(UTC) + timedelta(minutes=15)
    gate.issue_record_approval(
        tenant_id=tenant,
        task_id=task_id,
        operation_id=operation_id,
        approval_id=uuid4(),
        owner_principal_id=owner,
        expires_at=expires,
        idempotency_key=uuid4(),
        target_ref="order-9",
        param_digest=_PARAM,
        quantity=3,
        revision=4,
    )
    issued_digest = _store().read_operation(tenant_id=tenant, operation_id=operation_id)["bound_digest"]
    preview = gate.dry_run(
        tenant_id=tenant,
        operation_id=operation_id,
        target_ref="order-9",
        bound_digest=str(issued_digest),
        expected_revision=4,
    )
    assert preview["written"] is False
    assert preview["quantity"] == 3
    approval_id = _store().read_operation(tenant_id=tenant, operation_id=operation_id)["approval_id"]
    gate.claim(
        tenant_id=tenant,
        operation_id=operation_id,
        approval_id=approval_id,
        claim_id=uuid4(),
        intent_id=uuid4(),
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
        now=datetime.now(UTC),
        expected_revision=4,
    )
    gate.mark_unknown(tenant_id=tenant, operation_id=operation_id, holder_id="holder-1")
    assert gate.reconcile(
        tenant_id=tenant, operation_id=operation_id, observed_digest=str(issued_digest)
    ) == "RECONCILED"
    assert _gate().read_cycle(tenant_id=tenant, operation_id=operation_id).state == "SUCCEEDED"


def test_create_task_does_not_insert_a_principal() -> None:
    tenant = uuid4()
    owner = uuid4()
    with pytest.raises(PrincipalMissing):
        _store().create_task(tenant_id=tenant, task_id=uuid4(), owner_principal_id=owner)
    raw = json.loads(_ACCESS.read_text())
    url = raw["database_url"].replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url) as conn:
        conn.execute("select set_config('ferx.tenant_id', %s, true)", (str(tenant),))
        row = conn.execute(
            "select count(*) from d_principals where tenant_id = %s",
            (tenant,),
        ).fetchone()
    assert row is not None and row[0] == 0


def test_claimed_mismatch_moves_unknown_and_match_word_is_not_success() -> None:
    gate = _gate()
    tenant = uuid4()
    owner = uuid4()
    operation_id = uuid4()
    given_principal(tenant, owner)
    expires = datetime.now(UTC) + timedelta(minutes=15)
    issued = gate.issue_record_approval(
        tenant_id=tenant,
        task_id=uuid4(),
        operation_id=operation_id,
        approval_id=uuid4(),
        owner_principal_id=owner,
        expires_at=expires,
        idempotency_key=uuid4(),
        target_ref="order-9",
        param_digest=_PARAM,
        quantity=1,
        revision=2,
    )
    gate.claim(
        tenant_id=tenant,
        operation_id=operation_id,
        approval_id=_store().read_operation(tenant_id=tenant, operation_id=operation_id)["approval_id"],
        claim_id=uuid4(),
        intent_id=uuid4(),
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=expires,
        now=datetime.now(UTC),
        expected_revision=2,
    )
    refused = gate.dry_run(
        tenant_id=tenant,
        operation_id=operation_id,
        target_ref="other",
        bound_digest=issued.bound_digest,
    )
    assert refused["written"] is False and refused["matched"] is False
    assert _gate().read_cycle(tenant_id=tenant, operation_id=operation_id).state == "CLAIMED"
    with pytest.raises(DigestMismatch):
        gate.reconcile(tenant_id=tenant, operation_id=operation_id, observed_digest="MATCH")
    assert gate.reconcile(
        tenant_id=tenant, operation_id=operation_id, observed_digest="cd" * 32
    ) == "MOVED_UNKNOWN"
    moved = _gate().read_cycle(tenant_id=tenant, operation_id=operation_id)
    assert moved.state == "UNKNOWN"
    assert moved.handling == "NEEDS_HUMAN"
    other = uuid4()
    gate.issue_record_approval(
        tenant_id=tenant,
        task_id=uuid4(),
        operation_id=other,
        approval_id=uuid4(),
        owner_principal_id=owner,
        expires_at=expires,
        idempotency_key=uuid4(),
        target_ref="order-8",
        param_digest=_PARAM,
        quantity=1,
        revision=2,
    )
    summary = gate.read_enterprise(tenant_id=tenant)
    assert summary.counts["UNKNOWN"] == 1
    assert summary.counts["APPROVED"] == 1
    assert {item.operation_id for item in summary.cycles} == {operation_id, other}
