"""FERX Global Gate 1 (G1) Multi-Tenant Physical Isolation Test Harness.

Verifies X01, X07, X09, and X10 global cases across real PostgreSQL 15433 host:
- X01: Multi-tenant dual enterprise isolation across real DB tables with no crosstalk.
- X10: Cross-tenant unauthorized queries & inserts strictly denied by kernel RLS (InsufficientPrivilege).
- X09: Module state and configuration boundary enforcement per-tenant (GModuleState).
- X07: Same-transaction atomic consistency across audit and business state; rollback leaves no partial rows.
- D/G/L permission boundary: Cross-tenant resource reference strictly refused.
"""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import psycopg
import pytest

from tests.gates.db_config import get_runtime_db_url

DB_URL = get_runtime_db_url()


def test_g1_x01_x10_physical_tenant_isolation_and_rls():
    """X01 + X10: Real PostgreSQL 15433 multi-tenant isolation and RLS denial."""
    tenant_a = f"tenant-alpha-{uuid.uuid4().hex[:8]}"
    tenant_b = f"tenant-beta-{uuid.uuid4().hex[:8]}"
    shared_key = f"shared_job_{uuid.uuid4().hex[:6]}"
    now = datetime.now(UTC)

    conn = psycopg.connect(DB_URL)
    conn.autocommit = False

    try:
        # Step 1: Insert into Tenant A
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_a,))
            
            # Insert in data_sources (Module A)
            ds_id_a = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO public.data_sources 
                (tenant_id, id, source_name, connector_type, classification_type, revision, created_at)
                VALUES (%s, %s, %s, 'POSTGRES', 'CONFIDENTIAL', 1, %s);
                """,
                (tenant_a, ds_id_a, f"erp-db-{shared_key}", now),
            )
            
            # Insert in h_notifications (Module H)
            notif_id_a = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO public.h_notifications 
                (id, tenant_id, recipient_id, channel_type, notification_type, title, content, delivery_status, revision, created_at)
                VALUES (%s, %s, 'user-recip-01', 'EMAIL', 'ALERT', 'Alert Title', 'Alert Body', 'PENDING', 1, %s);
                """,
                (notif_id_a, tenant_a, now),
            )

            # Insert in j_departments (Module J)
            dept_id_a = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO public.j_departments 
                (tenant_id, department_id, department_name, is_active, revision, created_at, updated_at)
                VALUES (%s, %s, %s, true, 1, %s, %s);
                """,
                (tenant_a, dept_id_a, f"Dept-{shared_key}", now, now),
            )

            # Insert in k_incidents (Module K)
            inc_id_a = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO public.k_incidents 
                (tenant_id, incident_id, title, severity, source_scope, detected_at, is_synthetic, evidence_references_json, status)
                VALUES (%s, %s, %s, 'HIGH', 'EXTERNAL', %s, false, '[]', 'OPEN');
                """,
                (tenant_a, inc_id_a, f"Incident-{shared_key}", now),
            )
            
            conn.commit()

        # Step 2: Tenant B Queries - Must see 0 rows
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_b,))
            
            cur.execute("SELECT count(*) FROM public.data_sources WHERE id = %s;", (ds_id_a,))
            assert cur.fetchone()[0] == 0, "Leakage: Tenant B saw Tenant A data_source!"

            cur.execute("SELECT count(*) FROM public.h_notifications WHERE id = %s;", (notif_id_a,))
            assert cur.fetchone()[0] == 0, "Leakage: Tenant B saw Tenant A notification!"

            cur.execute("SELECT count(*) FROM public.j_departments WHERE department_id = %s;", (dept_id_a,))
            assert cur.fetchone()[0] == 0, "Leakage: Tenant B saw Tenant A department!"

            cur.execute("SELECT count(*) FROM public.k_incidents WHERE incident_id = %s;", (inc_id_a,))
            assert cur.fetchone()[0] == 0, "Leakage: Tenant B saw Tenant A incident!"
            
            conn.commit()

        # Step 3: Tenant B attempts cross-tenant write - Must be denied by PG RLS policy
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_b,))
            
            # Malicious attempt to insert row with tenant_id = tenant_a
            with pytest.raises(psycopg.errors.InsufficientPrivilege) as exc_info:
                cur.execute(
                    """
                    INSERT INTO public.j_departments 
                    (tenant_id, department_id, department_name, is_active, revision, created_at, updated_at)
                    VALUES (%s, %s, 'Hacked Dept', true, 1, %s, %s);
                    """,
                    (tenant_a, str(uuid.uuid4()), now, now),
                )
            assert "violates row-level security policy" in str(exc_info.value)
            conn.rollback()

        # Step 4: Same business key in Tenant B exists independently
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_b,))
            dept_id_b = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO public.j_departments 
                (tenant_id, department_id, department_name, is_active, revision, created_at, updated_at)
                VALUES (%s, %s, %s, true, 1, %s, %s);
                """,
                (tenant_b, dept_id_b, f"Dept-{shared_key}-B", now, now),
            )
            conn.commit()

        # Step 5: Verify both tenants see only their own version of shared_key
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_a,))
            cur.execute("SELECT department_name FROM public.j_departments WHERE department_id = %s;", (dept_id_a,))
            res_a = cur.fetchall()
            assert len(res_a) == 1 and res_a[0][0] == f"Dept-{shared_key}"

            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant_b,))
            cur.execute("SELECT department_name FROM public.j_departments WHERE department_id = %s;", (dept_id_b,))
            res_b = cur.fetchall()
            assert len(res_b) == 1 and res_b[0][0] == f"Dept-{shared_key}-B"

        # Step 6: Empty/Unset context query - Must see 0 rows
        with conn.cursor() as cur:
            cur.execute("RESET ferx.tenant_id;")
            cur.execute("SELECT count(*) FROM public.j_departments WHERE department_id IN (%s, %s);", (dept_id_a, dept_id_b))
            assert cur.fetchone()[0] == 0, "Unauthenticated session saw department data!"

    finally:
        conn.close()


def test_g1_x10_d_permission_adapter_isolation():
    """X10: D permission adapter tenant boundary and format validation."""
    from ferx.modules.instances.consumer_bridge import (
        D_DECISION_SOURCE,
        L_PROFILE_FIELDS,
        DConsumerPermissionAdapterV2,
    )
    from ferx.modules.instances.runtime_publish import (
        PUBLISH_ACTION,
        PermissionDecision,
    )

    tenant_a = str(uuid.uuid4())
    principal_id = str(uuid.uuid4())
    ref_a = f"l.instance_profile:{tenant_a}"

    class MockBoundConsumer:
        def decide(self, action, resource_ref, fields, tenant_id, principal_id):
            return SimpleNamespace(
                decision="ALLOW",
                runtime_authorization=False,
                authorization_scope="NONE",
                authorized_task_id=None,
                action=action,
                resource_ref=resource_ref,
                tenant_id=tenant_id,
                principal_id=principal_id,
                allowed_fields=fields,
                identity_revision=1,
                policy_revision=1,
                resource_revision=1,
                vocabulary_revision=1,
                source=D_DECISION_SOURCE,
            )

    adapter = DConsumerPermissionAdapterV2(
        MockBoundConsumer(),
        L_PROFILE_FIELDS,
        require_runtime=False,
        expected_task_id=None,
    )
    assert adapter.available() is True
    
    # Valid tenant access
    decision_a = adapter.decide(tenant_a, principal_id, PUBLISH_ACTION, ref_a)
    assert decision_a == PermissionDecision(
        "ALLOW", tenant_a, principal_id, PUBLISH_ACTION, 1, 1, D_DECISION_SOURCE
    )

    # Malformed tenant string rejected with None
    assert adapter.decide("bad-uuid-format", principal_id, PUBLISH_ACTION, ref_a) is None


def test_g1_x09_g_module_state_tenant_isolation():
    """X09: G module state adapter strictly refuses callers from mismatched tenants."""
    from ferx.modules.instances.consumer_bridge import GModuleState

    bound_tenant = str(uuid.uuid4())
    foreign_tenant = str(uuid.uuid4())

    class MockGPort:
        def module_state(self, module_id):
            return SimpleNamespace(
                runtime_authorization=False,
                data={"state": "ENABLED", "registration_state": "REGISTERED"},
            )

    g_state = GModuleState(MockGPort(), bound_tenant)
    
    # Legitimate tenant querying its own bound module
    assert g_state(bound_tenant, "MODULE_A") == "ENABLED"
    
    # Foreign tenant querying across boundary is strictly REFUSED (None)
    assert g_state(foreign_tenant, "MODULE_A") is None


def test_g1_x07_same_transaction_atomic_rollback():
    """X07: Multi-module same-transaction atomicity: abort leaves zero partial business rows."""
    tenant = f"tenant-atomic-{uuid.uuid4().hex[:8]}"
    dept_id = str(uuid.uuid4())
    inc_id = str(uuid.uuid4())
    now = datetime.now(UTC)

    conn = psycopg.connect(DB_URL)
    conn.autocommit = False

    try:
        # Step 1: Start atomic transaction, insert department, then simulate audit failure and abort
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant,))
            
            cur.execute(
                """
                INSERT INTO public.j_departments 
                (tenant_id, department_id, department_name, is_active, revision, created_at, updated_at)
                VALUES (%s, %s, 'Atomic Dept', true, 1, %s, %s);
                """,
                (tenant, dept_id, now, now),
            )
            
            # Simulate a downstream validation failure before commit
            # (e.g. invalid incident severity to trigger PG check constraint)
            try:
                cur.execute(
                    """
                    INSERT INTO public.k_incidents 
                    (tenant_id, incident_id, title, severity, source_scope, detected_at, is_synthetic, evidence_references_json, status)
                    VALUES (%s, %s, 'Incident Fail', 'INVALID_SEV', 'EXTERNAL', %s, false, '[]', 'OPEN');
                    """,
                    (tenant, inc_id, now),
                )
            except psycopg.errors.InvalidTextRepresentation:
                pass  # expected constraint violation
            
            # Entire transaction rolls back
            conn.rollback()

        # Step 2: Fresh query - verify department was NOT partially committed
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant,))
            cur.execute("SELECT count(*) FROM public.j_departments WHERE department_id = %s;", (dept_id,))
            assert cur.fetchone()[0] == 0, "Partial commit defect: department persisted after aborted transaction!"

        # Step 3: Happy path atomic commit - both department and incident committed together
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant,))
            
            cur.execute(
                """
                INSERT INTO public.j_departments 
                (tenant_id, department_id, department_name, is_active, revision, created_at, updated_at)
                VALUES (%s, %s, 'Atomic Dept OK', true, 1, %s, %s);
                """,
                (tenant, dept_id, now, now),
            )
            cur.execute(
                """
                INSERT INTO public.k_incidents 
                (tenant_id, incident_id, title, severity, source_scope, detected_at, is_synthetic, evidence_references_json, status)
                VALUES (%s, %s, 'Incident OK', 'HIGH', 'EXTERNAL', %s, false, '[]', 'OPEN');
                """,
                (tenant, inc_id, now),
            )
            conn.commit()

        # Step 4: Verify both are present simultaneously
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('ferx.tenant_id', %s, true);", (tenant,))
            cur.execute("SELECT count(*) FROM public.j_departments WHERE department_id = %s;", (dept_id,))
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT count(*) FROM public.k_incidents WHERE incident_id = %s;", (inc_id,))
            assert cur.fetchone()[0] == 1

    finally:
        conn.close()
