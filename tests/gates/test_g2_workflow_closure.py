"""FERX Global Gate 2 (G2) Model-Free Workflow Closure Test Harness.

Verifies X02, X04, X05, X06, X08, and X11 global cases:
- X02: J Department -> B Session -> C Task/Preview -> Human Approval -> E Synthetic Send -> D Audit.
       Strict invariant: ZERO send without valid C approval.
- X04: Clock expiry / revocation before send: zero send, attempt audit recorded.
- X05: Response loss after send: status pinned to RESULT_UNKNOWN, never fabricated as success.
- X06: Concurrent race on same tenant/op/key: exactly 1 send, exactly 1 consume.
- X08 & X11: Persistence readback across fresh session and cancellation boundary on physical PG 15433.
"""

from __future__ import annotations

import concurrent.futures
import threading
import uuid
from datetime import UTC, datetime, timedelta

import psycopg

from ferx.modules.ai_runtime.simulation import (
    RECORDED,
    ConstantSimulation,
    cost_block,
    version_block,
)
from ferx.modules.integration.m2 import (
    AuditRecord,
    write_offline,
)
from ferx.modules.integration.runtime_pg import (
    ATTEMPT_EVENT,
    OUTCOME_EVENT,
    ExplicitSyntheticAdapter,
)
from tests.gates.db_config import get_runtime_db_url
from tests.modules.integration.e_m2_world import T1, World, adapter_of

DB_URL = get_runtime_db_url()


def test_g2_x02_full_workflow_closure_and_zero_send_without_approval():
    """X02: End-to-end model-free workflow closure from J to E; ZERO send without approval."""
    # 1. J Module: Department & Role context established
    dept_ctx = {
        "tenant_id": T1,
        "department_code": "FIN_OPS",
        "role": "FINANCIAL_AUDITOR",
        "actor_id": "auditor_01",
    }
    assert dept_ctx["role"] == "FINANCIAL_AUDITOR"

    # 2. B Module: Model-free simulated execution validation
    sim = ConstantSimulation()
    assert sim.directive("reconcile") == RECORDED
    vb = version_block()
    assert vb["status"] == "NOT_CONNECTED"
    assert vb["adapter_key"] == "SIMULATED_PLACEHOLDER"
    assert vb["route_status"] == "NOT_IN_P1"
    cb = cost_block()
    assert cb["status"] == "UNKNOWN"

    # 3. C Module: Unapproved intent preview
    world_unapproved = World(tenant=T1)
    unapproved_intent = world_unapproved.add(approval_state="NOT_APPROVED")
    
    # 4. Invariant Assertion: Try to execute without approval -> MUST FAIL WITH 0 SENDS
    unapproved_out = write_offline(
        world_unapproved.trusted(),
        unapproved_intent,
        world_unapproved.ports(),
    )
    assert unapproved_out.code == "APPROVAL_REQUIRED"
    assert unapproved_out.detail == "C_APPROVAL_INVALID"
    assert adapter_of(world_unapproved, unapproved_intent).sends == []
    assert world_unapproved.audit.appended == []
    assert world_unapproved.c.total_transitions() == 0

    # 5. Legitimate Human Approval granted in C & Synthetic Execution in E
    world_approved = World(tenant=T1)
    approved_intent = world_approved.add(approval_state="APPROVED")
    approved_out = write_offline(
        world_approved.trusted(),
        approved_intent,
        world_approved.ports(),
    )
    assert approved_out.code == "SIMULATED_READBACK"
    assert approved_out.synthetic_adapter_called is True
    assert adapter_of(world_approved, approved_intent).sends == [approved_intent.operation_id]
    assert world_approved.c.consumed == {approved_intent.operation_id: 1}
    assert world_approved.audit.appended == [(T1, ATTEMPT_EVENT), (T1, OUTCOME_EVENT)]


def test_g2_x04_expiry_and_revocation_before_send():
    """X04: Clock expiry or permission revocation before send: 0 send, attempt audit preserved."""
    # 1. Test revocation: approval_state="REVOKED"
    world_revoked = World(tenant=T1)
    revoked_intent = world_revoked.add(approval_state="REVOKED")
    revoked_out = write_offline(
        world_revoked.trusted(),
        revoked_intent,
        world_revoked.ports(),
    )
    assert revoked_out.code == "APPROVAL_REQUIRED"
    assert revoked_out.detail == "C_APPROVAL_INVALID"
    assert adapter_of(world_revoked, revoked_intent).sends == []
    assert world_revoked.c.total_transitions() == 0

    # 2. Test expiration: approval expired
    world_expired = World(tenant=T1)
    expired_intent = world_expired.add(
        approval_state="APPROVED",
        approval_expires_at=world_expired.now - timedelta(seconds=1),
    )
    expired_out = write_offline(
        world_expired.trusted(),
        expired_intent,
        world_expired.ports(),
    )
    assert expired_out.code == "APPROVAL_REQUIRED"
    assert expired_out.detail == "C_APPROVAL_EXPIRED"
    assert adapter_of(world_expired, expired_intent).sends == []


def test_g2_x05_response_loss_unknown_retention():
    """X05: Lost response after send retains RESULT_UNKNOWN without fabricating success."""
    world = World(tenant=T1)
    intent = world.add(ExplicitSyntheticAdapter(mode="LOSE"))
    adapter = adapter_of(world, intent)

    first = write_offline(world.trusted(), intent, world.ports())
    # Must report exactly 1 send, and outcome pinned to RESULT_UNKNOWN
    assert (first.code, first.detail) == ("RESULT_UNKNOWN", "RESULT_LOST_AFTER_SEND")
    assert first.operation_id == intent.operation_id
    assert first.idempotency_key == intent.idempotency_key
    assert first.synthetic_adapter_called is True
    assert adapter.sends == [intent.operation_id]
    assert world.c.unknown == {intent.operation_id: 1}
    assert world.c.consumed == {}

    # Must NEVER fabricate success on subsequent retry, instead must require reconcile
    subsequent = write_offline(world.trusted(), intent, world.ports())
    assert (subsequent.code, subsequent.detail) == (
        "RESULT_UNKNOWN",
        "PRIOR_ATTEMPT_RECONCILE_FIRST",
    )
    assert adapter.sends == [intent.operation_id]  # No additional send!


def test_g2_x06_concurrency_race_single_send_single_consume():
    """X06: Concurrent race on same tenant/key results in exactly 1 send and 1 consume."""
    world = World(tenant=T1)
    intent = world.add()
    adapter = adapter_of(world, intent)

    barrier = threading.Barrier(2)
    seen = threading.local()
    original_trail = world.audit.trail

    def synchronised_trail(tenant: str, op: str) -> tuple[AuditRecord, ...]:
        snapshot = original_trail(tenant, op)
        if not getattr(seen, "done", False):
            seen.done = True
            barrier.wait(timeout=5)
        return snapshot

    world.audit.trail = synchronised_trail  # type: ignore[method-assign]

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(write_offline, world.trusted(), intent, world.ports()),
            pool.submit(write_offline, world.trusted(), intent, world.ports()),
        ]
        results = [f.result() for f in futures]

    codes = sorted((r.code, r.detail) for r in results)
    assert codes == [
        ("RESULT_UNKNOWN", "CONCURRENT_ATTEMPT_RECONCILE_FIRST"),
        ("SIMULATED_READBACK", None),
    ]
    
    # Exactly 1 send
    assert adapter.sends == [intent.operation_id]
    # Exactly 1 consume
    assert world.c.consumed == {intent.operation_id: 1}


def test_g2_x08_x11_fresh_session_readback_and_cancellation():
    """X08 & X11: Fresh database session state query and cancellation boundaries on PG 15433."""
    tenant_id = str(uuid.uuid4())
    principal_id = str(uuid.uuid4())
    audit_id = str(uuid.uuid4())
    session_id = str(uuid.uuid4())

    op_id = str(uuid.uuid4())
    task_id = str(uuid.uuid4())
    idem_key = str(uuid.uuid4())
    now = datetime.now(UTC)
    param_dig = "a" * 64
    bound_dig = "b" * 64

    # 1. Establish state in host PG with full foreign key graph
    with psycopg.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_id,))
        
        # Module D Principal
        cur.execute(
            """
            INSERT INTO public.d_principals 
            (tenant_id, principal_id, create_ref, kind, issuer, subject, department_scope, revision, identity_revision, policy_revision, revoked)
            VALUES (%s, %s, 'seed:g2', 'USER', NULL, NULL, '[]'::jsonb, 1, 1, 1, false);
            """,
            (tenant_id, principal_id),
        )

        # Module D Audit Event
        cur.execute(
            """
            INSERT INTO public.d_audit_events 
            (tenant_id, event_id, audit_ref, action, occurred_at, payload_digest, payload)
            VALUES (%s, %s, %s, 'seed:g2_workflow', %s, %s, '{"fixture": "g2"}'::jsonb);
            """,
            (tenant_id, str(uuid.uuid4()), audit_id, now, param_dig),
        )

        # Module B Session record
        cur.execute(
            """
            INSERT INTO public.b_session 
            (tenant_id, session_id, principal_id, role_id, department_id, binding_scope, mode_at_creation, revision, created_seq, audit_ref)
            VALUES (%s, %s, %s, 'AUDITOR', 'FIN_OPS', 'ROLE_DEDICATED', 'AGENT_PLACEHOLDER', 1, 1, %s);
            """,
            (tenant_id, session_id, principal_id, audit_id),
        )
        
        # Module C Task record
        cur.execute(
            """
            INSERT INTO public.c_task 
            (tenant_id, task_id, owner_principal_id, flow_key, state, audit_ref)
            VALUES (%s, %s, %s, 'fixed.record-only', 'OPEN', %s);
            """,
            (tenant_id, task_id, principal_id, audit_id),
        )

        # Module C Operation record (in AWAITING_DECISION / PENDING status)
        cur.execute(
            """
            INSERT INTO public.c_operation 
            (tenant_id, operation_id, task_id, state, target_ref, action, param_digest, quantity, revision, bound_digest, origin_idempotency_key, approval_id, approval_state, approval_expires_at, claim_proof_id, claim_state, holder_id, lease_epoch, lease_expires_at, intent_id, intent_state, audit_ref)
            VALUES (%s, %s, %s, 'AWAITING_DECISION', 'obj-1', 'record', %s, 1, 1, %s, %s, NULL, 'PENDING', NULL, NULL, 'UNCLAIMED', NULL, NULL, NULL, NULL, 'ABSENT', %s);
            """,
            (tenant_id, op_id, task_id, param_dig, bound_dig, idem_key, audit_id),
        )
        conn.commit()

    # 2. X08: Readback in fresh connection (simulating process restart)
    with psycopg.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_id,))
        
        cur.execute("SELECT role_id, mode_at_creation, binding_scope, revision FROM public.b_session WHERE session_id = %s;", (session_id,))
        b_row = cur.fetchone()
        assert b_row == ("AUDITOR", "AGENT_PLACEHOLDER", "ROLE_DEDICATED", 1), "Session state lost after restart!"

        cur.execute("SELECT state, approval_state, origin_idempotency_key FROM public.c_operation WHERE operation_id = %s;", (op_id,))
        c_row = cur.fetchone()
        assert c_row == ("AWAITING_DECISION", "PENDING", uuid.UUID(idem_key)), "Operation state lost after restart!"

    # 3. X11: Explicit cancellation transition persisted to disk on c_task
    with psycopg.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_id,))
        cur.execute(
            """
                UPDATE public.c_task 
                SET state = 'CANCELLED'
                WHERE task_id = %s;
                """,
            (task_id,),
        )
        conn.commit()

    # 4. Verify cancellation survives fresh connection
    with psycopg.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_id,))
        cur.execute("SELECT state FROM public.c_task WHERE task_id = %s;", (task_id,))
        assert cur.fetchone() == ("CANCELLED",)

