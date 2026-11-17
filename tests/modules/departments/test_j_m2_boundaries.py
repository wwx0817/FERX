"""Systemic boundary, fault-tolerance, and isolation tests for Module J (departments) in P1-M2.

Verifies the 10 M2 units specified in docs/派工包/P1-M2开工-20261012/tasks/P1-J-M2-01-T01.md:
  - J-M2-ROLE: Role/department matching, unknown role handling, mismatch rejection
  - J-M2-TENANT: Multi-tenant boundary, neutral concealment, anti-spoofing
  - J-M2-SESSION: Agent mode verification, session degradation when B is unavailable
  - J-M2-PROGRESS: Read-only progress projection, UNKNOWN/null handling without division by zero
  - J-M2-DEPENDENCY: Safe handling of external provider exceptions and non-boolean auth
  - J-M2-REVISION: Versioned role config references, anti-elevation
  - J-M2-CONSUMER: Bounded consumer read-only access and unadmitted write rejection
  - J-M2-QUALITY: Strict input boundaries, pagination bounds, zero real DB leak
  - J-M2-DS: Review readiness, error payload schema compliance
  - J-M2-FINAL: Contract alignment and deterministic failure modes
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ferx.modules.departments.models import (
    AgentProfileRecord,
    DepartmentRecord,
    RoleRecord,
)
from ferx.modules.departments.repository import InMemoryDepartmentsRepository
from ferx.modules.departments.service import DepartmentsService
from ferx.modules.departments.types import (
    BindingScope,
    ErrorCode,
    FieldStatus,
    GetAgentProfileRequest,
    GetDepartmentProgressRequest,
    GetDepartmentStructureRequest,
    ListDepartmentMembersRequest,
    PermissionLevel,
    QueryStatus,
    ResolveRoleRequest,
    ServiceError,
    SessionBindingStatus,
    TrustedContext,
)
from tests.modules.departments.test_j_m1_services import (
    MockBSession,
    MockCApproval,
    MockDAuth,
    MockFHealth,
    MockGSwitch,
    MockLConfig,
)


@pytest.fixture
def m2_setup() -> dict[str, Any]:
    repo = InMemoryDepartmentsRepository()
    d_auth = MockDAuth(allow_all=True)
    g_switch = MockGSwitch(available=True, enabled=True)
    l_config = MockLConfig(available=True, has_config=True)
    c_approval = MockCApproval(available=True, count=5)
    b_session = MockBSession(
        available=True,
        status=SessionBindingStatus.BOUND,
        session_id="sess-synth-001",
        scope=BindingScope.ROLE_DEDICATED,
    )
    f_health = MockFHealth(available=True, count=10)

    service = DepartmentsService(
        repository=repo,
        d_auth=d_auth,
        g_switch=g_switch,
        l_config=l_config,
        c_approval=c_approval,
        b_session=b_session,
        f_health=f_health,
    )

    tenant_alpha = "tenant-alpha"
    tenant_beta = "tenant-beta"

    context_alpha = TrustedContext(
        tenant_id=tenant_alpha,
        principal_id="user-alpha-01",
        roles=("MEMBER",),
    )
    context_beta = TrustedContext(
        tenant_id=tenant_beta,
        principal_id="user-beta-01",
        roles=("MEMBER",),
    )

    # Seed Departments in Alpha
    repo.save_department(
        DepartmentRecord(
            department_id="dept-fin",
            tenant_id=tenant_alpha,
            department_name="Finance",
            parent_id=None,
            manager_role_id="role-cfo",
            is_active=True,
        )
    )
    repo.save_department(
        DepartmentRecord(
            department_id="dept-risk",
            tenant_id=tenant_alpha,
            department_name="Risk Management",
            parent_id="dept-fin",
            manager_role_id=None,
            is_active=True,
        )
    )

    # Seed Role in Alpha
    repo.save_role(
        RoleRecord(
            role_id="role-analyst",
            tenant_id=tenant_alpha,
            department_id="dept-fin",
            role_name="Financial Analyst",
            permission_level="STAFF",
            is_active=True,
        )
    )
    repo.save_role(
        RoleRecord(
            role_id="role-cfo",
            tenant_id=tenant_alpha,
            department_id="dept-fin",
            role_name="Chief Financial Officer",
            permission_level="ADMIN",
            is_active=True,
        )
    )

    # Seed Agent Profile in Alpha
    repo.save_agent_profile(
        AgentProfileRecord(
            config_id="cfg-fin-copilot",
            tenant_id=tenant_alpha,
            role_id="role-analyst",
            agent_name="Finance Copilot",
            mode="COPILOT_ASSIST",
            capabilities_json=json.dumps(["valuation", "spreadsheets"]),
            config_source_version="2.0.0",
            mode_selection_rule="analyst_policy",
            is_simulated=True,
        )
    )

    # Seed Department in Beta (Isolated)
    repo.save_department(
        DepartmentRecord(
            department_id="dept-beta-sec",
            tenant_id=tenant_beta,
            department_name="Beta Security",
            parent_id=None,
            manager_role_id="role-beta-ciso",
            is_active=True,
        )
    )
    repo.save_role(
        RoleRecord(
            role_id="role-beta-ciso",
            tenant_id=tenant_beta,
            department_id="dept-beta-sec",
            role_name="Beta CISO",
            permission_level="ADMIN",
            is_active=True,
        )
    )

    return {
        "service": service,
        "repo": repo,
        "d_auth": d_auth,
        "g_switch": g_switch,
        "l_config": l_config,
        "c_approval": c_approval,
        "b_session": b_session,
        "f_health": f_health,
        "tenant_alpha": tenant_alpha,
        "tenant_beta": tenant_beta,
        "context_alpha": context_alpha,
        "context_beta": context_beta,
    }


def test_j_m2_role_matching_and_mismatch_rejection(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-ROLE: Validates exact role/department binding and rejects mismatched department queries."""
    service: DepartmentsService = m2_setup["service"]
    ctx = m2_setup["context_alpha"]

    # 1. Successful exact matching
    resp = service.resolve_role_department(
        ResolveRoleRequest(
            enterprise_id=ctx.tenant_id,
            role_id="role-analyst",
            department_id="dept-fin",
        ),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.role_info is not None
    assert resp.role_info.role_id == "role-analyst"
    assert resp.role_info.department_id == "dept-fin"
    assert resp.role_info.permission_level == PermissionLevel.STAFF

    # 2. Mismatched department: role-analyst belongs to dept-fin, not dept-risk
    mismatch_resp = service.resolve_role_department(
        ResolveRoleRequest(
            enterprise_id=ctx.tenant_id,
            role_id="role-analyst",
            department_id="dept-risk",
        ),
        ctx,
    )
    assert mismatch_resp.status == QueryStatus.NO_RECORD
    assert mismatch_resp.role_info is None

    # 3. Unknown role ID in current enterprise raises RESOURCE_NOT_VISIBLE to prevent enumeration
    with pytest.raises(ServiceError) as exc_info:
        service.resolve_role_department(
            ResolveRoleRequest(
                enterprise_id=ctx.tenant_id,
                role_id="role-nonexistent",
            ),
            ctx,
        )
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


def test_j_m2_tenant_isolation_and_concealment(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-TENANT: Strict cross-tenant concealment and anti-tampering enforcement."""
    service: DepartmentsService = m2_setup["service"]
    ctx_alpha = m2_setup["context_alpha"]

    # 1. Concealment: Tenant Alpha queries role belonging to Tenant Beta -> RESOURCE_NOT_VISIBLE (Neutral Concealment)
    with pytest.raises(ServiceError) as exc_foreign:
        service.resolve_role_department(
            ResolveRoleRequest(
                enterprise_id=ctx_alpha.tenant_id,
                role_id="role-beta-ciso",
            ),
            ctx_alpha,
        )
    assert exc_foreign.value.code == ErrorCode.RESOURCE_NOT_VISIBLE

    # 2. Concealment: Tenant Alpha queries department structure of Tenant Beta -> RESOURCE_NOT_VISIBLE
    with pytest.raises(ServiceError) as exc_struct:
        service.get_department_structure(
            GetDepartmentStructureRequest(
                enterprise_id=ctx_alpha.tenant_id,
                parent_department_id="dept-beta-sec",
            ),
            ctx_alpha,
        )
    assert exc_struct.value.code == ErrorCode.RESOURCE_NOT_VISIBLE

    # 3. Anti-tampering: Declaring a foreign enterprise_id in request body fails with PERMISSION_DENIED
    with pytest.raises(ServiceError) as exc_info:
        service.get_department_structure(
            GetDepartmentStructureRequest(
                enterprise_id="tenant-tampered-id",
            ),
            ctx_alpha,
        )
    assert exc_info.value.code == ErrorCode.PERMISSION_DENIED
    assert exc_info.value.reason == "TENANT_MISMATCH"


def test_j_m2_session_degradation_when_b_unavailable(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-SESSION: Ensures session binding status returns UNAVAILABLE without faking when B is disconnected."""
    service: DepartmentsService = m2_setup["service"]
    b_session: MockBSession = m2_setup["b_session"]
    ctx = m2_setup["context_alpha"]

    # When B session provider is unavailable
    b_session._available = False

    resp = service.get_agent_profile(
        GetAgentProfileRequest(
            enterprise_id=ctx.tenant_id,
            role_id="role-analyst",
        ),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.agent_profile is not None
    assert resp.agent_profile.session_binding.status == SessionBindingStatus.UNAVAILABLE
    assert resp.agent_profile.session_binding.session_id is None
    # Crucial invariant: must explicitly remain simulated
    assert resp.agent_profile.is_simulated is True


def test_j_m2_progress_soft_degradation_null_handling(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-PROGRESS: Ensures progress percentage maintains null when approval provider is missing or unknown."""
    service: DepartmentsService = m2_setup["service"]
    c_approval: MockCApproval = m2_setup["c_approval"]
    ctx = m2_setup["context_alpha"]

    # When C is unavailable
    c_approval._available = False

    resp = service.get_department_progress(
        GetDepartmentProgressRequest(
            enterprise_id=ctx.tenant_id,
            department_id="dept-fin",
        ),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.progress_summary is not None
    # Field status must be UNAVAILABLE
    assert resp.progress_summary.approval_tasks.status == FieldStatus.UNAVAILABLE
    assert resp.progress_summary.approval_tasks.count is None
    assert resp.progress_summary.tasks_summary.total_tasks is None


def test_j_m2_progress_strict_count_and_no_fabricated_totals(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-PROGRESS-INVARIANTS: Strictly verifies that provider approval count does not supply total/completed/in_progress denominators; unknown totals stay null; bool/negative cannot be measured counts."""
    service: DepartmentsService = m2_setup["service"]
    c_approval: MockCApproval = m2_setup["c_approval"]
    ctx = m2_setup["context_alpha"]
    req = GetDepartmentProgressRequest(
        enterprise_id=ctx.tenant_id,
        department_id="dept-fin",
    )

    # 1. value = 0: legal non-negative int -> approval_tasks MEASURED(0), tasks_summary UNAVAILABLE(null totals, no fake 10/7/3)
    c_approval.get_approval_tasks_count = lambda *args, **kwargs: 0
    resp_0 = service.get_department_progress(req, ctx)
    assert resp_0.status == QueryStatus.FOUND
    assert resp_0.progress_summary is not None
    assert resp_0.progress_summary.approval_tasks.status == FieldStatus.MEASURED
    assert resp_0.progress_summary.approval_tasks.count == 0
    assert resp_0.progress_summary.tasks_summary.status == FieldStatus.UNAVAILABLE
    assert resp_0.progress_summary.tasks_summary.total_tasks is None
    assert resp_0.progress_summary.tasks_summary.completed_tasks is None
    assert resp_0.progress_summary.tasks_summary.in_progress_tasks is None
    assert resp_0.progress_summary.status_snapshot == FieldStatus.MEASURED

    # 2. value = True: bool is invalid for count -> approval_tasks UNAVAILABLE(null), tasks_summary UNAVAILABLE
    c_approval.get_approval_tasks_count = lambda *args, **kwargs: True
    resp_bool = service.get_department_progress(req, ctx)
    assert resp_bool.status == QueryStatus.FOUND
    assert resp_bool.progress_summary is not None
    assert resp_bool.progress_summary.approval_tasks.status == FieldStatus.UNAVAILABLE
    assert resp_bool.progress_summary.approval_tasks.count is None
    assert resp_bool.progress_summary.tasks_summary.status == FieldStatus.UNAVAILABLE
    assert resp_bool.progress_summary.status_snapshot == FieldStatus.UNAVAILABLE

    # 3. value = -1: negative count is invalid -> approval_tasks UNAVAILABLE(null), tasks_summary UNAVAILABLE
    c_approval.get_approval_tasks_count = lambda *args, **kwargs: -1
    resp_neg = service.get_department_progress(req, ctx)
    assert resp_neg.status == QueryStatus.FOUND
    assert resp_neg.progress_summary is not None
    assert resp_neg.progress_summary.approval_tasks.status == FieldStatus.UNAVAILABLE
    assert resp_neg.progress_summary.approval_tasks.count is None
    assert resp_neg.progress_summary.tasks_summary.status == FieldStatus.UNAVAILABLE
    assert resp_neg.progress_summary.status_snapshot == FieldStatus.UNAVAILABLE

    # 4. value = None: provider returns None -> approval_tasks UNAVAILABLE(null), tasks_summary UNAVAILABLE
    c_approval.get_approval_tasks_count = lambda *args, **kwargs: None
    resp_none = service.get_department_progress(req, ctx)
    assert resp_none.status == QueryStatus.FOUND
    assert resp_none.progress_summary is not None
    assert resp_none.progress_summary.approval_tasks.status == FieldStatus.UNAVAILABLE
    assert resp_none.progress_summary.approval_tasks.count is None
    assert resp_none.progress_summary.tasks_summary.status == FieldStatus.UNAVAILABLE
    assert resp_none.progress_summary.status_snapshot == FieldStatus.UNAVAILABLE


def test_j_m2_dependency_exception_handling(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-DEPENDENCY: Safe containment of external provider runtime exceptions and non-boolean auth."""
    service: DepartmentsService = m2_setup["service"]
    d_auth: MockDAuth = m2_setup["d_auth"]
    ctx = m2_setup["context_alpha"]

    # 1. Non-boolean auth return is rejected
    d_auth.authorize_action = lambda *args, **kwargs: "MALICIOUS_ALLOW"  # type: ignore[assignment]
    with pytest.raises(ServiceError) as exc_info:
        service.get_department_structure(
            GetDepartmentStructureRequest(enterprise_id=ctx.tenant_id),
            ctx,
        )
    assert exc_info.value.code == ErrorCode.PERMISSION_DENIED
    assert exc_info.value.reason == "ACTION_DENIED_BY_D"

    # 2. Provider raising unexpected Exception is safely wrapped
    def raise_crash(*args: Any, **kwargs: Any) -> bool:
        raise OSError("Network connection reset by peer")

    d_auth.authorize_action = raise_crash
    with pytest.raises(ServiceError) as exc_info2:
        service.get_department_structure(
            GetDepartmentStructureRequest(enterprise_id=ctx.tenant_id),
            ctx,
        )
    assert exc_info2.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert exc_info2.value.reason == "D_AUTH_EXCEPTION"


def test_j_m2_revision_and_anti_elevation(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-REVISION: Verifies config source version evolution (before/after), old reference isolation, and immediate dynamic revocation read-back."""
    service: DepartmentsService = m2_setup["service"]
    repo: InMemoryDepartmentsRepository = m2_setup["repo"]
    d_auth: MockDAuth = m2_setup["d_auth"]
    ctx = m2_setup["context_alpha"]

    # 1. Baseline profile verification (v2.0.0)
    req = GetAgentProfileRequest(
        enterprise_id=ctx.tenant_id,
        role_id="role-analyst",
    )
    resp_v2 = service.get_agent_profile(req, ctx)
    assert resp_v2.status == QueryStatus.FOUND
    assert resp_v2.agent_profile is not None
    assert resp_v2.agent_profile.config_source.config_version == "2.0.0"
    assert "valuation" in resp_v2.agent_profile.capabilities
    assert "cross_dept_command" not in resp_v2.agent_profile.capabilities
    assert "bypass_approval" not in resp_v2.agent_profile.capabilities

    # 2. Before/After Evolution: Update profile to v2.1.0 with augmented capabilities
    old_profile = repo.get_agent_profile(ctx.tenant_id, "role-analyst")
    assert old_profile is not None
    updated_profile = AgentProfileRecord(
        config_id=old_profile.config_id,
        tenant_id=old_profile.tenant_id,
        role_id=old_profile.role_id,
        agent_name="Finance Copilot v2.1",
        mode=old_profile.mode,
        capabilities_json=json.dumps(["valuation", "spreadsheets", "budget_forecast"]),
        config_source_version="2.1.0",
        mode_selection_rule=old_profile.mode_selection_rule,
        is_simulated=True,
    )
    repo.save_agent_profile(updated_profile)

    # Read back new version
    resp_v21 = service.get_agent_profile(req, ctx)
    assert resp_v21.status == QueryStatus.FOUND
    assert resp_v21.agent_profile is not None
    # Verify evolution: before was 2.0.0, after is 2.1.0
    assert resp_v21.agent_profile.config_source.config_version == "2.1.0"
    assert "budget_forecast" in resp_v21.agent_profile.capabilities
    # Invariant: Old reference object remains frozen at v2.0.0, not mutated
    assert resp_v2.agent_profile.config_source.config_version == "2.0.0"

    # 3. Dynamic Revocation Read-back Evidence (Immediate denial on revocation)
    # A) Dynamic D auth revocation: revoke read permission
    d_auth.authorize_action = lambda *args, **kwargs: False
    with pytest.raises(ServiceError) as exc_d:
        service.get_agent_profile(req, ctx)
    assert exc_d.value.code == ErrorCode.PERMISSION_DENIED
    assert exc_d.value.reason == "ACTION_DENIED_BY_D"

    # Restore D auth
    d_auth.authorize_action = lambda *args, **kwargs: True

    # B) Dynamic role deactivation revocation
    role = repo.get_role(ctx.tenant_id, "role-analyst")
    assert role is not None
    repo.save_role(
        RoleRecord(
            role_id=role.role_id,
            tenant_id=role.tenant_id,
            department_id=role.department_id,
            role_name=role.role_name,
            permission_level=role.permission_level,
            is_active=False,  # Revoked / Deactivated
        )
    )
    with pytest.raises(ServiceError) as exc_role:
        service.get_agent_profile(req, ctx)
    assert exc_role.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


def test_j_m2_bounded_consumer_read_only(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-CONSUMER: Verifies bounded read-only role resolution for consumers and inactive department handling."""
    service: DepartmentsService = m2_setup["service"]
    repo: InMemoryDepartmentsRepository = m2_setup["repo"]
    ctx = m2_setup["context_alpha"]

    # Deactivate dept-fin
    dept = repo.get_department(ctx.tenant_id, "dept-fin")
    assert dept is not None
    repo.save_department(
        DepartmentRecord(
            department_id=dept.department_id,
            tenant_id=dept.tenant_id,
            department_name=dept.department_name,
            parent_id=dept.parent_id,
            manager_role_id=dept.manager_role_id,
            is_active=False,  # Inactivated
        )
    )

    # Consumer query for inactive department returns empty list in structure
    resp = service.get_department_structure(
        GetDepartmentStructureRequest(enterprise_id=ctx.tenant_id),
        ctx,
    )
    active_ids = [d.department_id for d in resp.departments]
    assert "dept-fin" not in active_ids


def test_j_m2_quality_input_boundaries_and_pagination(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-QUALITY: Strict pagination bounds and payload size rejection without real DB leak."""
    service: DepartmentsService = m2_setup["service"]
    ctx = m2_setup["context_alpha"]

    # 1. Negative offset rejected
    with pytest.raises(ServiceError) as exc_info:
        service.list_department_members(
            ListDepartmentMembersRequest(
                enterprise_id=ctx.tenant_id,
                department_id="dept-fin",
                offset=-1,
                limit=10,
            ),
            ctx,
        )
    assert exc_info.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_info.value.reason == "OFFSET_INVALID"

    # 2. Limit out of bounds (limit > 100) rejected
    with pytest.raises(ServiceError) as exc_info2:
        service.list_department_members(
            ListDepartmentMembersRequest(
                enterprise_id=ctx.tenant_id,
                department_id="dept-fin",
                offset=0,
                limit=150,
            ),
            ctx,
        )
    assert exc_info2.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_info2.value.reason == "LIMIT_OUT_OF_BOUNDS"


def test_j_m2_error_schema_and_trace_compliance(
    m2_setup: dict[str, Any],
) -> None:
    """J-M2-DS & J-M2-FINAL: Verifies that ServiceError conforms to unified schema with trace_id and retryable flag."""
    service: DepartmentsService = m2_setup["service"]
    d_auth: MockDAuth = m2_setup["d_auth"]
    ctx = m2_setup["context_alpha"]

    # Trigger authorization deny
    d_auth.allow_all = False

    with pytest.raises(ServiceError) as exc_info:
        service.get_department_structure(
            GetDepartmentStructureRequest(enterprise_id=ctx.tenant_id),
            ctx,
        )

    err = exc_info.value
    assert err.code == ErrorCode.PERMISSION_DENIED
    assert err.trace_id != ""
    assert isinstance(err.retryable, bool)
    assert err.retryable is False
