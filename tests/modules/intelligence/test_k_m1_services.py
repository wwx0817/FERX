"""Acceptance and behavioral tests for Module K (intelligence) M1 services.

Zero-database offline verification (requires_database: false, database_scope: NONE).
Validates multi-tenant concealment, synthetic grounding, UNKNOWN root cause handling,
soft dependency degradation with J, and default-deny authorization invariants.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from ferx.modules.intelligence.models import (
    AnalysisReportRecord,
    IncidentOwnerRecord,
    IncidentRecord,
)
from ferx.modules.intelligence.repository import (
    DAuthProviderPort,
    FHealthProviderPort,
    GModuleSwitchPort,
    InMemoryIntelligenceRepository,
    JDepartmentProviderPort,
    LEnterpriseConfigPort,
)
from ferx.modules.intelligence.service import IntelligenceService
from ferx.modules.intelligence.types import (
    AnalyzeIncidentRequest,
    AssignmentStatus,
    ConfidenceLevel,
    DetectIncidentsRequest,
    DispatchIncidentRequest,
    DispatchRuleType,
    DispatchStatus,
    ErrorCode,
    GetIncidentOwnerRequest,
    GetIncidentSummaryRequest,
    IncidentSeverity,
    IncidentSourceScope,
    QueryStatus,
    ServiceError,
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
        return self._enabled if module_id == "K" else True


class MockLConfig(LEnterpriseConfigPort):
    def __init__(self, available: bool = True, has_config: bool = True) -> None:
        self._available = available
        self._has_config = has_config

    def is_available(self) -> bool:
        return self._available

    def has_required_config(self, tenant_id: str, module_id: str) -> bool:
        return self._has_config


class MockJDept(JDepartmentProviderPort):
    def __init__(self, available: bool = True) -> None:
        self._available = available

    def is_available(self) -> bool:
        return self._available

    def resolve_role_department(
        self,
        tenant_id: str,
        role_id: str,
    ) -> tuple[str, str] | None:
        if not self._available:
            return None
        if role_id == "role-eng-lead":
            return ("Engineering Lead", "dept-eng")
        return None


class MockFHealth(FHealthProviderPort):
    def __init__(self, available: bool = True) -> None:
        self._available = available

    def is_available(self) -> bool:
        return self._available

    def get_system_metrics(self, tenant_id: str) -> dict[str, Any]:
        return {"cpu_utilization": 0.45, "healthy": True}


@pytest.fixture
def test_setup() -> dict[str, Any]:
    repo = InMemoryIntelligenceRepository()
    d_auth = MockDAuth(allow_all=True)
    g_switch = MockGSwitch()
    l_config = MockLConfig()
    j_dept = MockJDept(available=True)
    f_health = MockFHealth(available=True)

    service = IntelligenceService(
        repository=repo,
        d_auth=d_auth,
        g_switch=g_switch,
        l_config=l_config,
        j_dept=j_dept,
        f_health=f_health,
    )

    tenant_a = "tenant-synth-a"
    tenant_b = "tenant-synth-b"
    context_a = TrustedContext(
        tenant_id=tenant_a,
        principal_id="user-a-01",
        roles=("ANALYST",),
    )

    # Seed Incident 1: Grounded known cause
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-001",
            tenant_id=tenant_a,
            title="Cooling fan pressure drop",
            severity="HIGH",
            source_scope="EQUIPMENT",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json=json.dumps(["sensor:fan_press_01", "log:error_code_901"]),
            status="OPEN",
        )
    )
    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-001",
            tenant_id=tenant_a,
            incident_id="inc-001",
            root_cause_hypothesis="Bearing lubrication degraded",
            evidence_references_json=json.dumps(["sensor:fan_press_01", "spec:vibration_limit"]),
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )
    repo.save_incident_owner(
        IncidentOwnerRecord(
            owner_id="own-001",
            tenant_id=tenant_a,
            incident_id="inc-001",
            assigned_role_id="role-eng-lead",
            department_id="dept-eng",
            assignment_status="ASSIGNED",
            status="OPEN",
        )
    )

    # Seed Incident 2: Inconclusive UNKNOWN cause
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-002",
            tenant_id=tenant_a,
            title="Intermittent packet loss on gateway",
            severity="MEDIUM",
            source_scope="GENERAL",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json=json.dumps(["net:gateway_01_metrics"]),
            status="INVESTIGATING",
        )
    )
    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-002",
            tenant_id=tenant_a,
            incident_id="inc-002",
            root_cause_hypothesis="UNKNOWN",
            evidence_references_json=json.dumps(["net:gateway_01_metrics"]),
            confidence_level="UNKNOWN",
            is_synthetic=True,
        )
    )
    repo.save_incident_owner(
        IncidentOwnerRecord(
            owner_id="own-002",
            tenant_id=tenant_a,
            incident_id="inc-002",
            assigned_role_id=None,
            department_id=None,
            assignment_status="UNASSIGNED",
            status="INVESTIGATING",
        )
    )

    # Seed Tenant B incident
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-b-999",
            tenant_id=tenant_b,
            title="Foreign tenant incident",
            severity="CRITICAL",
            source_scope="EQUIPMENT",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json=json.dumps([]),
            status="OPEN",
        )
    )

    return {
        "service": service,
        "repo": repo,
        "d_auth": d_auth,
        "g_switch": g_switch,
        "l_config": l_config,
        "j_dept": j_dept,
        "f_health": f_health,
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "context_a": context_a,
    }


def test_k_m1_detect_incidents_synthetic_grounded(test_setup: dict[str, Any]) -> None:
    """K-M1-DETECT-INCIDENTS-SUCCESS: Incidents returned with is_synthetic=True and evidence."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DetectIncidentsRequest(
        enterprise_id=test_setup["tenant_a"],
        source_scope=IncidentSourceScope.EQUIPMENT,
    )
    resp = svc.detect_incidents(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert len(resp.incidents) == 1
    assert resp.incidents[0].incident_id == "inc-001"
    assert resp.incidents[0].is_synthetic is True
    assert resp.incidents[0].severity == IncidentSeverity.HIGH
    assert len(resp.incidents[0].evidence_references) > 0


def test_k_m1_detect_incidents_no_record(test_setup: dict[str, Any]) -> None:
    """K-M1-DETECT-INCIDENTS-NO-RECORD: Unmatched scope returns NO_RECORD with empty list."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DetectIncidentsRequest(
        enterprise_id=test_setup["tenant_a"],
        source_scope=IncidentSourceScope.QUALITY,
    )
    resp = svc.detect_incidents(req, ctx)
    assert resp.status == QueryStatus.NO_RECORD
    assert resp.incidents == []


def test_k_m1_analyze_incident_grounded_success(test_setup: dict[str, Any]) -> None:
    """K-M1-ANALYZE-INCIDENT-SUCCESS: Grounded report returns hypothesis and confidence."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = AnalyzeIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
    )
    resp = svc.analyze_incident(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.analysis is not None
    assert resp.analysis.root_cause_hypothesis == "Bearing lubrication degraded"
    assert resp.analysis.confidence_level == ConfidenceLevel.SYNTHETIC_HIGH
    assert resp.analysis.is_synthetic is True


def test_k_m1_analyze_incident_unknown_root_cause(test_setup: dict[str, Any]) -> None:
    """K-M1-ANALYZE-INCIDENT-UNKNOWN: Inconclusive incident returns FOUND with UNKNOWN hypothesis (K-R1-01)."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = AnalyzeIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-002",
    )
    resp = svc.analyze_incident(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.analysis is not None
    assert resp.analysis.root_cause_hypothesis == "UNKNOWN"
    assert resp.analysis.confidence_level == ConfidenceLevel.UNKNOWN
    assert resp.analysis.is_synthetic is True


def test_k_m1_analyze_incident_foreign_concealed(test_setup: dict[str, Any]) -> None:
    """K-M1-ANALYZE-INCIDENT-CONCEALED: Foreign or non-existent incident raises RESOURCE_NOT_VISIBLE."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = AnalyzeIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-b-999",  # Tenant B
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(req, ctx)
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


def test_k_m1_dispatch_incident_j_connected(test_setup: dict[str, Any]) -> None:
    """K-M1-DISPATCH-INCIDENT-RESOLVED: When J is connected, suggestion resolves role and department."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DispatchIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
    )
    resp = svc.dispatch_incident(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.dispatch_plan is not None
    assert resp.dispatch_plan.dispatch_status == DispatchStatus.RESOLVED
    assert resp.dispatch_plan.suggested_assignee_role == "role-eng-lead"
    assert resp.dispatch_plan.target_department_id == "dept-eng"
    assert resp.dispatch_plan.requires_manual_confirmation is True
    assert resp.dispatch_plan.rule_type == DispatchRuleType.SYNTHETIC_FIXED_RULE


def test_k_m1_dispatch_incident_j_unconnected_pending_resolution(test_setup: dict[str, Any]) -> None:
    """K-M1-DISPATCH-INCIDENT-PENDING: When J is unavailable, suggestion degrades to PENDING_RESOLUTION and nulls (K-R1-03)."""
    test_setup["j_dept"]._available = False
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DispatchIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
    )
    resp = svc.dispatch_incident(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.dispatch_plan is not None
    assert resp.dispatch_plan.dispatch_status == DispatchStatus.PENDING_RESOLUTION
    assert resp.dispatch_plan.suggested_assignee_role is None  # NEVER fake IDs
    assert resp.dispatch_plan.target_department_id is None
    assert resp.dispatch_plan.requires_manual_confirmation is True


def test_k_m1_get_incident_owner_assigned(test_setup: dict[str, Any]) -> None:
    """K-M1-OWNER-ASSIGNED: Resolves assigned role and department."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetIncidentOwnerRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
    )
    resp = svc.get_incident_owner(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.owner_info is not None
    assert resp.owner_info.assigned_role_id == "role-eng-lead"
    assert resp.owner_info.assignment_status == AssignmentStatus.ASSIGNED


def test_k_m1_get_incident_owner_unassigned(test_setup: dict[str, Any]) -> None:
    """K-M1-OWNER-UNASSIGNED: Visible incident without owner returns UNASSIGNED and null role (K-R1-02)."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetIncidentOwnerRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-002",
    )
    resp = svc.get_incident_owner(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.owner_info is not None
    assert resp.owner_info.assigned_role_id is None
    assert resp.owner_info.assignment_status == AssignmentStatus.UNASSIGNED


def test_k_m1_get_incident_summary_macro(test_setup: dict[str, Any]) -> None:
    """K-M1-SUMMARY-MACRO: Macro summary aggregates correct metrics."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetIncidentSummaryRequest(enterprise_id=test_setup["tenant_a"])
    resp = svc.get_incident_summary(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.summary is not None
    assert resp.summary.total_incidents == 2
    assert resp.summary.open_incidents == 2


def test_k_m1_tenant_tampering_denied(test_setup: dict[str, Any]) -> None:
    """K-M1-TENANT-TAMPERING-DENIED: Mismatched enterprise_id is rejected."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = AnalyzeIncidentRequest(
        enterprise_id="different-enterprise",
        incident_id="inc-001",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(req, ctx)
    assert exc_info.value.code == ErrorCode.PERMISSION_DENIED
    assert exc_info.value.reason == "TENANT_MISMATCH"


def test_k_m1_d_authorization_default_deny(test_setup: dict[str, Any]) -> None:
    """K-M1-D-AUTHORIZATION-DEFAULT-DENY: D authorization denial blocks operation."""
    test_setup["d_auth"].denied_actions.add("k.incident.analyze")
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = AnalyzeIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(req, ctx)
    assert exc_info.value.code == ErrorCode.PERMISSION_DENIED


def test_k_m1_config_missing_and_module_disabled(test_setup: dict[str, Any]) -> None:
    """K-M1-CONFIG-MISSING-AND-MODULE-DISABLED: G disabled and L missing config correctly rejected."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DetectIncidentsRequest(
        enterprise_id=test_setup["tenant_a"],
        source_scope=IncidentSourceScope.EQUIPMENT,
    )

    # G disabled
    test_setup["g_switch"]._enabled = False
    with pytest.raises(ServiceError) as exc_info:
        svc.detect_incidents(req, ctx)
    assert exc_info.value.code == ErrorCode.MODULE_DISABLED

    # G re-enabled, L config missing
    test_setup["g_switch"]._enabled = True
    test_setup["l_config"]._has_config = False
    with pytest.raises(ServiceError) as exc_info:
        svc.detect_incidents(req, ctx)
    assert exc_info.value.code == ErrorCode.CONFIG_MISSING


def test_k_m1_unadmitted_persistence(test_setup: dict[str, Any]) -> None:
    """K-M1-UNADMITTED-PERSISTENCE: Missing repository returns CAPABILITY_UNAVAILABLE."""
    svc_no_repo = IntelligenceService(
        repository=None,
        d_auth=test_setup["d_auth"],
        g_switch=test_setup["g_switch"],
        l_config=test_setup["l_config"],
    )
    ctx = test_setup["context_a"]
    req = AnalyzeIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc_no_repo.analyze_incident(req, ctx)
    assert exc_info.value.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert exc_info.value.reason == "PERSISTENCE_NOT_ADMITTED"


def test_k_m1_payload_size_limit(test_setup: dict[str, Any]) -> None:
    """K-M1-PAYLOAD-SIZE-LIMIT: Payload over 1 MiB rejected with RESOURCE_LIMIT_EXCEEDED."""
    from ferx.modules.intelligence.validation import validate_payload_size

    oversized = b"x" * (1024 * 1024 + 1)
    with pytest.raises(ServiceError) as exc_info:
        validate_payload_size(oversized)
    assert exc_info.value.code == ErrorCode.RESOURCE_LIMIT_EXCEEDED


def test_k_m1_dispatch_incident_foreign_concealed(test_setup: dict[str, Any]) -> None:
    """K-M1-DISPATCH-INCIDENT-CONCEALED: Foreign or non-existent incident raises RESOURCE_NOT_VISIBLE."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DispatchIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-b-999",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.dispatch_incident(req, ctx)
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


def test_k_m1_get_incident_owner_foreign_concealed(test_setup: dict[str, Any]) -> None:
    """K-M1-GET-OWNER-CONCEALED: Foreign or non-existent incident raises RESOURCE_NOT_VISIBLE."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = GetIncidentOwnerRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-b-999",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.get_incident_owner(req, ctx)
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


def test_k_m1_dispatch_incident_closed_no_record(test_setup: dict[str, Any]) -> None:
    """K-M1-DISPATCH-CLOSED-NO-RECORD: Closed incident with no existing plan returns NO_RECORD."""
    repo = test_setup["repo"]
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-closed-001",
            tenant_id=test_setup["tenant_a"],
            title="Old resolved incident",
            severity="LOW",
            source_scope="GENERAL",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json="[]",
            status="CLOSED",
        )
    )
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DispatchIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-closed-001",
    )
    resp = svc.dispatch_incident(req, ctx)
    assert resp.status == QueryStatus.NO_RECORD
    assert resp.dispatch_plan is None


def test_k_m1_dispatch_incident_honors_target_dept(test_setup: dict[str, Any]) -> None:
    """K-M1-DISPATCH-HONORS-TARGET-DEPT: Explicit target_department_id in request is honored."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DispatchIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
        target_department_id="dept-custom-ops",
    )
    resp = svc.dispatch_incident(req, ctx)
    assert resp.status == QueryStatus.FOUND
    assert resp.dispatch_plan is not None
    assert resp.dispatch_plan.target_department_id == "dept-custom-ops"


def test_k_m1_get_incident_summary_empty_no_record(test_setup: dict[str, Any]) -> None:
    """K-M1-SUMMARY-EMPTY-NO-RECORD: Enterprise with 0 incidents returns NO_RECORD with summary=None."""
    svc = test_setup["service"]
    empty_ctx = TrustedContext(
        tenant_id="tenant-empty",
        principal_id="user-empty-01",
    )
    req = GetIncidentSummaryRequest(enterprise_id="tenant-empty")
    resp = svc.get_incident_summary(req, empty_ctx)
    assert resp.status == QueryStatus.NO_RECORD
    assert resp.summary is None


def test_k_m1_time_range_filtering(test_setup: dict[str, Any]) -> None:
    """K-M1-TIME-RANGE-FILTERING: list_incidents and get_summary filter out old incidents outside cutoff."""
    from datetime import timedelta

    repo = test_setup["repo"]
    # Seed an incident from 10 days ago (outside 7D range, within 30D range)
    old_time = datetime.now(UTC) - timedelta(days=10)
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-old-10d",
            tenant_id=test_setup["tenant_a"],
            title="10 days old incident",
            severity="LOW",
            source_scope="GENERAL",
            detected_at=old_time,
            is_synthetic=True,
            evidence_references_json="[]",
            status="OPEN",
        )
    )
    svc = test_setup["service"]
    ctx = test_setup["context_a"]

    # In 7D query: inc-old-10d is excluded
    req_7d = DetectIncidentsRequest(
        enterprise_id=test_setup["tenant_a"],
        source_scope=IncidentSourceScope.GENERAL,
        time_range="7D",
    )
    resp_7d = svc.detect_incidents(req_7d, ctx)
    found_ids_7d = [i.incident_id for i in resp_7d.incidents]
    assert "inc-old-10d" not in found_ids_7d

    # In 30D query: inc-old-10d is included
    req_30d = DetectIncidentsRequest(
        enterprise_id=test_setup["tenant_a"],
        source_scope=IncidentSourceScope.GENERAL,
        time_range="30D",
    )
    resp_30d = svc.detect_incidents(req_30d, ctx)
    found_ids_30d = [i.incident_id for i in resp_30d.incidents]
    assert "inc-old-10d" in found_ids_30d


def test_k_m1_malformed_evidence_json_resilient(test_setup: dict[str, Any]) -> None:
    """K-M1-CORRUPT-JSON-RESILIENT: Corrupt evidence JSON does not crash service."""
    repo = test_setup["repo"]
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-corrupt-json",
            tenant_id=test_setup["tenant_a"],
            title="Incident with corrupt JSON",
            severity="MEDIUM",
            source_scope="EQUIPMENT",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json="{invalid-json-content",
            status="OPEN",
        )
    )
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = DetectIncidentsRequest(
        enterprise_id=test_setup["tenant_a"],
        source_scope=IncidentSourceScope.EQUIPMENT,
    )
    resp = svc.detect_incidents(req, ctx)
    corrupt_item = next(i for i in resp.incidents if i.incident_id == "inc-corrupt-json")
    assert corrupt_item.evidence_references == []


def test_k_m1_r1_01_non_boolean_auth_and_missing_prereqs(test_setup: dict[str, Any]) -> None:
    """K-M1-R1-01: Non-boolean auth decisions and missing G/L prereqs are denied."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = AnalyzeIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
    )
    # Non-boolean decisions
    for invalid_decision in ["DENY", "UNKNOWN", 1]:
        test_setup["d_auth"].authorize_action = lambda *args, dec=invalid_decision, **kwargs: dec
        with pytest.raises(ServiceError) as exc_info:
            svc.analyze_incident(req, ctx)
        assert exc_info.value.code == ErrorCode.PERMISSION_DENIED

    # Reset d_auth
    test_setup["d_auth"].authorize_action = lambda *args, **kwargs: True

    # Missing G switch
    svc.g_switch = None
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(req, ctx)
    assert exc_info.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert exc_info.value.dependency == "G"
    svc.g_switch = test_setup["g_switch"]

    # Missing L config
    svc.l_config = None
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(req, ctx)
    assert exc_info.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert exc_info.value.dependency == "L"
    svc.l_config = test_setup["l_config"]


def test_k_m1_r1_02_provider_exception_sanitization(test_setup: dict[str, Any]) -> None:
    """K-M1-R1-02: Provider exceptions do not leak raw exception text to public envelope."""
    svc = test_setup["service"]
    ctx = test_setup["context_a"]
    req = AnalyzeIncidentRequest(
        enterprise_id=test_setup["tenant_a"],
        incident_id="inc-001",
    )

    def synthetic_error(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("SYNTHETIC_CREDENTIAL_DO_NOT_EXPOSE")

    test_setup["d_auth"].authorize_action = synthetic_error
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(req, ctx)

    envelope = exc_info.value.to_dict()
    assert "SYNTHETIC_CREDENTIAL_DO_NOT_EXPOSE" not in json.dumps(envelope)
    assert exc_info.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert exc_info.value.reason == "D_AUTH_EXCEPTION"


