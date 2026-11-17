"""Acceptance and behavioral tests for Module J (departments) M1 services.

Zero-database offline verification (requires_database: false, database_scope: NONE).
Validates multi-tenant concealment, role authority, soft dependency degradation,
and default-deny authorization invariants.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ferx.modules.departments.models import (
    AgentProfileRecord,
    DepartmentMemberRecord,
    DepartmentRecord,
    PipelineSnapshotRecord,
    RoleRecord,
)
from ferx.modules.departments.repository import (
    BSessionProviderPort,
    CApprovalProviderPort,
    DAuthProviderPort,
    FHealthProviderPort,
    GModuleSwitchPort,
    InMemoryDepartmentsRepository,
    LEnterpriseConfigPort,
)
from ferx.modules.departments.service import DepartmentsService
from ferx.modules.departments.types import (
    AgentMode,
    BindingScope,
    ErrorCode,
    FieldStatus,
    GetAgentProfileRequest,
    GetDepartmentProgressRequest,
    GetDepartmentStructureRequest,
    GetPipelineMonitorRequest,
    HealthStatus,
    ListDepartmentMembersRequest,
    PermissionLevel,
    QueryStatus,
    ResolveRoleRequest,
    ServiceError,
    SessionBindingStatus,
    TrustedContext,
)


class MockDAuth(DAuthProviderPort):
    def __init__(self, allow_all: bool = True) -> None:
        self.allow_all = allow_all
        self.denied_actions: set[str] = set()

    def verify_identity(self, context: TrustedContext) -> bool:
        return context.is_authenticated

    def authorize_action(
        self,
        context: TrustedContext,
        action: str,
        resource_id: str,
    ) -> bool:
        if action in self.denied_actions:
            return False
        return self.allow_all


class MockGSwitch(GModuleSwitchPort):
    def __init__(self, available: bool = True, enabled: bool = True) -> None:
        self._available = available
        self._enabled = enabled

    def is_available(self) -> bool:
        return self._available

    def is_module_enabled(self, module_id: str) -> bool:
        return self._enabled if module_id == "J" else True


class MockLConfig(LEnterpriseConfigPort):
    def __init__(self, available: bool = True, has_config: bool = True) -> None:
        self._available = available
        self._has_config = has_config

    def is_available(self) -> bool:
        return self._available

    def has_required_config(self, tenant_id: str, module_id: str) -> bool:
        return self._has_config


class MockCApproval(CApprovalProviderPort):
    def __init__(self, available: bool = True, count: int = 5) -> None:
        self._available = available
        self._count = count

    def is_available(self) -> bool:
        return self._available

    def get_approval_tasks_count(
        self,
        tenant_id: str,
        department_id: str,
    ) -> int | None:
        return self._count if self._available else None


class MockBSession(BSessionProviderPort):
    def __init__(
        self,
        available: bool = True,
        status: SessionBindingStatus = SessionBindingStatus.BOUND,
        session_id: str | None = "sess-b-100",
        scope: BindingScope | None = BindingScope.ROLE_DEDICATED,
    ) -> None:
        self._available = available
        self._status = status
        self._session_id = session_id
        self._scope = scope

    def is_available(self) -> bool:
        return self._available

    def get_session_binding(
        self,
        tenant_id: str,
        role_id: str,
    ) -> tuple[SessionBindingStatus, str | None, BindingScope | None]:
        if not self._available:
            return SessionBindingStatus.UNAVAILABLE, None, None
        return self._status, self._session_id, self._scope


class MockFHealth(FHealthProviderPort):
    def __init__(
        self,
        available: bool = True,
        status: HealthStatus = HealthStatus.HEALTHY,
        count: int = 42,
    ) -> None:
        self._available = available
        self._status = status
        self._count = count

    def is_available(self) -> bool:
        return self._available

    def get_pipeline_health(
        self,
        tenant_id: str,
        department_id: str,
        pipeline_id: str,
    ) -> tuple[HealthStatus, int | None]:
        if not self._available:
            return HealthStatus.UNAVAILABLE, None
        return self._status, self._count


@pytest.fixture
def test_setup() -> dict[str, Any]:
    repo = InMemoryDepartmentsRepository()
    d_auth = MockDAuth(allow_all=True)
    g_switch = MockGSwitch()
    l_config = MockLConfig()
    c_approval = MockCApproval(available=True, count=3)
    b_session = MockBSession(available=True)
    f_health = MockFHealth(available=True, count=12)

    service = DepartmentsService(
        repository=repo,
        d_auth=d_auth,
        g_switch=g_switch,
        l_config=l_config,
        c_approval=c_approval,
        b_session=b_session,
        f_health=f_health,
    )

    tenant_a = "tenant-synth-a"
    tenant_b = "tenant-synth-b"
    context_a = TrustedContext(
        tenant_id=tenant_a,
        principal_id="user-a-01",
        roles=("MEMBER",),
    )

    # Seed Department in Tenant A
    repo.save_department(
        DepartmentRecord(
            department_id="dept-eng",
            tenant_id=tenant_a,
            department_name="Engineering",
            parent_id=None,
            manager_role_id="role-eng-lead",
            is_active=True,
        )
    )
    repo.save_department(
        DepartmentRecord(
            department_id="dept-qa",
            tenant_id=tenant_a,
            department_name="Quality Assurance",
            parent_id="dept-eng",
            manager_role_id=None,
            is_active=True,
        )
    )

    # Seed Role in Tenant A
    repo.save_role(
        RoleRecord(
            role_id="role-dev",
            tenant_id=tenant_a,
            department_id="dept-eng",
            role_name="Software Engineer",
            permission_level="STAFF",
            is_active=True,
        )
    )
    repo.save_role(
        RoleRecord(
            role_id="role-qa",
            tenant_id=tenant_a,
            department_id="dept-qa",
            role_name="QA Specialist",
            permission_level="STAFF",
            is_active=True,
        )
    )

    # Seed Member in Tenant A
    repo.save_department_member(
        DepartmentMemberRecord(
            member_id="m-001",
            tenant_id=tenant_a,
            department_id="dept-eng",
            principal_id="user-a-01",
            display_name="Alice Engineer",
            role_id="role-dev",
        )
    )

    # Seed Agent Profile in Tenant A
    repo.save_agent_profile(
        AgentProfileRecord(
            config_id="cfg-001",
            tenant_id=tenant_a,
            role_id="role-dev",
            agent_name="Eng Copilot",
            mode="COPILOT_ASSIST",
            capabilities_json=json.dumps(["code_search", "test_run"]),
            config_source_version="1.0.0",
            mode_selection_rule="dev_standard",
            is_simulated=True,
        )
    )

    # Seed Pipeline Snapshot in Tenant A
    repo.save_pipeline_snapshot(
        PipelineSnapshotRecord(
            snapshot_id="snap-001",
            tenant_id=tenant_a,
            department_id="dept-eng",
            pipeline_id="main-ci",
            health_status="HEALTHY",
            active_tasks_count=12,
            bottlenecks_json=json.dumps(
                [{"stage_name": "build", "reason": "cache_miss"}]
            ),
            is_simulated=True,
        )
    )

    # Seed Tenant B department and role
    repo.save_department(
        DepartmentRecord(
            department_id="dept-b-sales",
            tenant_id=tenant_b,
            department_name="Sales B",
            parent_id=None,
            manager_role_id=None,
            is_active=True,
        )
    )
    repo.save_role(
        RoleRecord(
            role_id="role-b-rep",
            tenant_id=tenant_b,
            department_id="dept-b-sales",
            role_name="Sales Rep B",
            permission_level="STAFF",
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
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "context_a": context_a,
    }


def test_j_m1_resolve_role_success(test_setup: dict[str, Any]) -> None:
    """J-M1-RESOLVE-ROLE-SUCCESS: Resolve valid role in department returns FOUND."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = ResolveRoleRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-dev",
        department_id="dept-eng",
    )
    resp = svc.resolve_role_department(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.role_info is not None
    assert resp.role_info.role_id == "role-dev"
    assert resp.role_info.department_id == "dept-eng"
    assert resp.role_info.permission_level == PermissionLevel.STAFF


def test_j_m1_resolve_role_mismatch_department(test_setup: dict[str, Any]) -> None:
    """J-M1-RESOLVE-ROLE-MISMATCH-DEPT: Role valid in enterprise but not in specified department returns NO_RECORD."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = ResolveRoleRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-dev",
        department_id="dept-qa",  # role-dev is in dept-eng, not dept-qa
    )
    resp = svc.resolve_role_department(req, ctx)
    assert resp.status == QueryStatus.NO_RECORD
    assert resp.role_info is None


def test_j_m1_resolve_role_foreign_concealed(test_setup: dict[str, Any]) -> None:
    """J-M1-RESOLVE-ROLE-FOREIGN-CONCEALED: Requesting foreign role raises RESOURCE_NOT_VISIBLE (concealment)."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = ResolveRoleRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-b-rep",  # Belongs to tenant_b
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.resolve_role_department(req, ctx)
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


def test_j_m1_get_department_structure(test_setup: dict[str, Any]) -> None:
    """J-M1-STRUCTURE-FOUND-AND-NO-RECORD: Hierarchy search returns FOUND or NO_RECORD."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]

    # All departments
    req_all = GetDepartmentStructureRequest(enterprise_id=test_setup["tenant_a"])
    resp_all = svc.get_department_structure(req_all, ctx)
    assert resp_all.status == QueryStatus.FOUND
    assert len(resp_all.departments) == 2

    # Filter by parent dept-eng -> returns dept-qa
    req_sub = GetDepartmentStructureRequest(
        enterprise_id=test_setup["tenant_a"],
        parent_department_id="dept-eng",
    )
    resp_sub = svc.get_department_structure(req_sub, ctx)
    assert resp_sub.status == QueryStatus.FOUND
    assert len(resp_sub.departments) == 1
    assert resp_sub.departments[0].department_id == "dept-qa"

    # Non-existent parent -> RESOURCE_NOT_VISIBLE
    req_non = GetDepartmentStructureRequest(
        enterprise_id=test_setup["tenant_a"],
        parent_department_id="non-existent-dept",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.get_department_structure(req_non, ctx)
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


def test_j_m1_department_progress_measured_c_connected(
    test_setup: dict[str, Any],
) -> None:
    """J-M1-PROGRESS-MEASURED-C-CONNECTED: When C is connected, returns measured progress."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetDepartmentProgressRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-eng",
    )
    resp = svc.get_department_progress(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.progress_summary is not None
    assert resp.progress_summary.tasks_summary.status == FieldStatus.UNAVAILABLE
    assert resp.progress_summary.tasks_summary.total_tasks is None
    assert resp.progress_summary.approval_tasks.status == FieldStatus.MEASURED
    assert resp.progress_summary.approval_tasks.count == 3
    assert resp.progress_summary.status_snapshot == FieldStatus.MEASURED


def test_j_m1_department_progress_soft_degradation_c_missing(
    test_setup: dict[str, Any],
) -> None:
    """J-M1-PROGRESS-SOFT-DEGRADATION-C-MISSING: When C is unavailable, count is None, never fake 0."""
    test_setup["c_approval"]._available = False
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetDepartmentProgressRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-eng",
    )
    resp = svc.get_department_progress(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.progress_summary is not None
    assert resp.progress_summary.approval_tasks.status == FieldStatus.UNAVAILABLE
    assert resp.progress_summary.approval_tasks.count is None  # NEVER fake 0
    assert resp.progress_summary.status_snapshot == FieldStatus.UNAVAILABLE


def test_j_m1_agent_profile_simulated(test_setup: dict[str, Any]) -> None:
    """J-M1-AGENT-PROFILE-SIMULATED: Profile returns is_simulated=True and valid mode."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetAgentProfileRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-dev",
    )
    resp = svc.get_agent_profile(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.agent_profile is not None
    assert resp.agent_profile.is_simulated is True
    assert resp.agent_profile.mode == AgentMode.COPILOT_ASSIST
    assert resp.agent_profile.session_binding.status == SessionBindingStatus.BOUND
    assert resp.agent_profile.session_binding.session_id == "sess-b-100"


def test_j_m1_agent_profile_session_b_unavailable(test_setup: dict[str, Any]) -> None:
    """J-M1-AGENT-PROFILE-SESSION-B-UNAVAILABLE: When B is unavailable, session_binding is UNAVAILABLE."""
    test_setup["b_session"]._available = False
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetAgentProfileRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-dev",
    )
    resp = svc.get_agent_profile(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.agent_profile is not None
    assert resp.agent_profile.session_binding.status == SessionBindingStatus.UNAVAILABLE
    assert resp.agent_profile.session_binding.session_id is None


def test_j_m1_pipeline_monitor_soft_degradation(test_setup: dict[str, Any]) -> None:
    """J-M1-PIPELINE-MONITOR-SOFT-DEGRADATION: Health is UNAVAILABLE when F/C unavailable, never fake HEALTHY."""
    test_setup["f_health"]._available = False
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetPipelineMonitorRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-eng",
        pipeline_id="main-ci",
    )
    resp = svc.get_pipeline_monitor_snapshot(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.snapshot is not None
    assert resp.snapshot.health_status == HealthStatus.UNAVAILABLE
    assert resp.snapshot.tasks_metric.status == FieldStatus.UNAVAILABLE
    assert resp.snapshot.tasks_metric.active_tasks_count is None  # NEVER fake 0


def test_j_m1_list_department_members_pagination_and_bounds(
    test_setup: dict[str, Any],
) -> None:
    """J-M1-MEMBERS-PAGINATION-BOUNDARIES: Pagination bounds validation."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]

    # Valid query
    req = ListDepartmentMembersRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-eng",
        limit=20,
        offset=0,
    )
    resp = svc.list_department_members(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert len(resp.members) == 1
    assert resp.total_count == 1

    # Out of bounds limit > 100
    req_bad_limit = ListDepartmentMembersRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-eng",
        limit=101,
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.list_department_members(req_bad_limit, ctx)
    assert exc_info.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_info.value.reason == "LIMIT_OUT_OF_BOUNDS"

    # Out of bounds offset < 0
    req_bad_offset = ListDepartmentMembersRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-eng",
        offset=-1,
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.list_department_members(req_bad_offset, ctx)
    assert exc_info.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_info.value.reason == "OFFSET_INVALID"


def test_j_m1_tenant_tampering_denied(test_setup: dict[str, Any]) -> None:
    """J-M1-TENANT-TAMPERING-DENIED: Request enterprise_id mismatching trusted context is rejected."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = ResolveRoleRequest(
        enterprise_id="different-tenant",
        role_id="role-dev",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.resolve_role_department(req, ctx)
    assert exc_info.value.code == ErrorCode.PERMISSION_DENIED
    assert exc_info.value.reason == "TENANT_MISMATCH"


def test_j_m1_d_authorization_default_deny(test_setup: dict[str, Any]) -> None:
    """J-M1-D-AUTHORIZATION-DEFAULT-DENY: D authorization denial blocks operation."""
    test_setup["d_auth"].denied_actions.add("j.role.resolve")
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = ResolveRoleRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-dev",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.resolve_role_department(req, ctx)
    assert exc_info.value.code == ErrorCode.PERMISSION_DENIED


def test_j_m1_config_missing_and_module_disabled(test_setup: dict[str, Any]) -> None:
    """J-M1-CONFIG-MISSING-AND-MODULE-DISABLED: G disabled and L missing config correctly rejected."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetDepartmentStructureRequest(enterprise_id=test_setup["tenant_a"])

    # G disabled
    test_setup["g_switch"]._enabled = False
    with pytest.raises(ServiceError) as exc_info:
        svc.get_department_structure(req, ctx)
    assert exc_info.value.code == ErrorCode.MODULE_DISABLED

    # G re-enabled, L config missing
    test_setup["g_switch"]._enabled = True
    test_setup["l_config"]._has_config = False
    with pytest.raises(ServiceError) as exc_info:
        svc.get_department_structure(req, ctx)
    assert exc_info.value.code == ErrorCode.CONFIG_MISSING


def test_j_m1_unadmitted_persistence(test_setup: dict[str, Any]) -> None:
    """J-M1-UNADMITTED-PERSISTENCE: Missing repository returns CAPABILITY_UNAVAILABLE."""
    svc_no_repo = DepartmentsService(
        repository=None,
        d_auth=test_setup["d_auth"],
        g_switch=test_setup["g_switch"],
        l_config=test_setup["l_config"],
    )
    ctx = test_setup["context_a"]
    req = ResolveRoleRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-dev",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc_no_repo.resolve_role_department(req, ctx)
    assert exc_info.value.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert exc_info.value.reason == "PERSISTENCE_NOT_ADMITTED"


def test_j_m1_read_only_progress_no_cross_dept_write(
    test_setup: dict[str, Any],
) -> None:
    """J-M1-READ-ONLY-PROGRESS-NO-CROSS-DEPT-WRITE: Progress sharing is read-only."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    # Check that reading progress succeeds without giving any mutation port or write token
    req = GetDepartmentProgressRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-eng",
    )
    resp = svc.get_department_progress(req, ctx)
    assert resp.status == QueryStatus.FOUND
    # Reading progress for dept-b-sales across tenants is strictly concealed
    req_cross = GetDepartmentProgressRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-b-sales",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.get_department_progress(req_cross, ctx)
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


def test_j_m1_r1_01_non_boolean_auth_and_missing_prereqs(
    test_setup: dict[str, Any],
) -> None:
    """J-M1-R1-01: Non-boolean auth decisions and missing G/L prereqs are denied."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = ResolveRoleRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-dev",
        department_id="dept-eng",
    )
    # Non-boolean decisions
    for invalid_decision in ["DENY", "UNKNOWN", 1]:
        test_setup["d_auth"].authorize_action = (
            lambda *args, dec=invalid_decision, **kwargs: dec
        )
        with pytest.raises(ServiceError) as exc_info:
            svc.resolve_role_department(req, ctx)
        assert exc_info.value.code == ErrorCode.PERMISSION_DENIED

    # Reset d_auth
    test_setup["d_auth"].authorize_action = lambda *args, **kwargs: True

    # Missing G switch
    svc.g_switch = None
    with pytest.raises(ServiceError) as exc_info:
        svc.resolve_role_department(req, ctx)
    assert exc_info.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert exc_info.value.dependency == "G"
    svc.g_switch = test_setup["g_switch"]

    # Missing L config
    svc.l_config = None
    with pytest.raises(ServiceError) as exc_info:
        svc.resolve_role_department(req, ctx)
    assert exc_info.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert exc_info.value.dependency == "L"
    svc.l_config = test_setup["l_config"]


def test_j_m1_r1_02_task_metrics_degradation_without_c_or_unknown_count(
    test_setup: dict[str, Any],
) -> None:
    """J-M1-R1-02: No task provider or unknown count yields UNAVAILABLE null, not constants or 0."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetDepartmentProgressRequest(
        enterprise_id=test_setup["tenant_a"],
        department_id="dept-eng",
    )
    # C is None
    svc.c_approval = None
    resp = svc.get_department_progress(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.progress_summary is not None
    assert resp.progress_summary.tasks_summary.status == FieldStatus.UNAVAILABLE
    assert resp.progress_summary.tasks_summary.total_tasks is None
    assert resp.progress_summary.approval_tasks.status == FieldStatus.UNAVAILABLE
    assert resp.progress_summary.approval_tasks.count is None

    # C returns None count
    svc.c_approval = test_setup["c_approval"]
    test_setup["c_approval"].get_approval_tasks_count = lambda *args: None
    resp2 = svc.get_department_progress(req, ctx)
    assert resp2.status == QueryStatus.FOUND
    assert resp2.progress_summary is not None
    assert resp2.progress_summary.approval_tasks.status == FieldStatus.UNAVAILABLE
    assert resp2.progress_summary.approval_tasks.count is None
    assert resp2.progress_summary.tasks_summary.status == FieldStatus.UNAVAILABLE
    assert resp2.progress_summary.tasks_summary.total_tasks is None


def test_j_m1_r1_03_provider_exception_sanitization(test_setup: dict[str, Any]) -> None:
    """J-M1-R1-03: Provider exceptions do not leak raw exception text to public envelope."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = ResolveRoleRequest(
        enterprise_id=test_setup["tenant_a"],
        role_id="role-dev",
        department_id="dept-eng",
    )

    def synthetic_error(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("SYNTHETIC_CREDENTIAL_DO_NOT_EXPOSE")

    test_setup["d_auth"].authorize_action = synthetic_error
    with pytest.raises(ServiceError) as exc_info:
        svc.resolve_role_department(req, ctx)

    envelope = exc_info.value.to_dict()
    assert "SYNTHETIC_CREDENTIAL_DO_NOT_EXPOSE" not in json.dumps(envelope)
    assert exc_info.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert exc_info.value.reason == "D_AUTH_EXCEPTION"
