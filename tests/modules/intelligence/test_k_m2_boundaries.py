"""Comprehensive boundary, fault, interruption, and recovery tests for Module K (intelligence) M2.

Verifies:
- K-M2-INPUT: empty, missing, invalid fields, bad evidence JSON, oversized payloads (>1MiB).
- K-M2-EVIDENCE: missing, conflicting, expired evidence marked UNKNOWN, zero hallucination.
- K-M2-DEPENDENCY: A/I/J providers missing or raising exceptions, non-boolean return defense, safe unassigned owners.
- K-M2-TENANT: multi-tenant concealment, tenant mismatch refusal, default-deny authorization.
- K-M2-REPLAY: closed incident dispatch idempotency, requires_manual_confirmation invariant.
- K-M2-HONESTY: is_synthetic=True on all outputs, SYNTHETIC_FIXED_RULE provenance, no fake metrics.
- K-M2-CONSUMER: bounded consumption by H module and management dashboards.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from ferx.modules.intelligence.models import (
    AnalysisReportRecord,
    DispatchPlanRecord,
    IncidentOwnerRecord,
    IncidentRecord,
)
from ferx.modules.intelligence.repository import (
    ADataLineageProviderPort,
    DAuthProviderPort,
    FHealthProviderPort,
    GModuleSwitchPort,
    InMemoryIntelligenceRepository,
    ISemanticsProviderPort,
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
    IncidentSourceScope,
    IncidentState,
    QueryStatus,
    ServiceError,
    TrustedContext,
)


class MockDAuth(DAuthProviderPort):
    def __init__(self, allow_all: bool = True) -> None:
        self.allow_all = allow_all
        self.denied_actions: set[str] = set()
        self.non_bool_verify: Any = None
        self.non_bool_auth: Any = None

    def verify_identity(self, context: TrustedContext) -> bool:
        if self.non_bool_verify is not None:
            return self.non_bool_verify  # type: ignore[no-any-return]
        return context.is_authenticated

    def authorize_action(
        self,
        context: TrustedContext,
        action: str,
        resource_id: str,
    ) -> bool:
        if self.non_bool_auth is not None:
            return self.non_bool_auth  # type: ignore[no-any-return]
        if action in self.denied_actions:
            return False
        return self.allow_all


class MockGSwitch(GModuleSwitchPort):
    def __init__(self, available: bool = True, enabled: bool = True) -> None:
        self._available: Any = available
        self._enabled: Any = enabled

    def is_available(self) -> bool:
        return self._available  # type: ignore[no-any-return]

    def is_module_enabled(self, module_id: str) -> bool:
        if module_id == "K":
            return self._enabled  # type: ignore[no-any-return]
        return True


class MockLConfig(LEnterpriseConfigPort):
    def __init__(self, available: bool = True, has_config: bool = True) -> None:
        self._available: Any = available
        self._has_config: Any = has_config

    def is_available(self) -> bool:
        return self._available  # type: ignore[no-any-return]

    def has_required_config(self, tenant_id: str, module_id: str) -> bool:
        return self._has_config  # type: ignore[no-any-return]


class MockJDept(JDepartmentProviderPort):
    def __init__(self, available: bool = True, explode: bool = False) -> None:
        self._available = available
        self._explode = explode

    def is_available(self) -> bool:
        return self._available

    def resolve_role_department(
        self,
        tenant_id: str,
        role_id: str,
    ) -> tuple[str, str] | None:
        if self._explode:
            raise RuntimeError("J Department service crashed")
        if role_id == "role-eng-lead":
            return ("Engineering Lead", "dept-eng")
        return None


class MockAData(ADataLineageProviderPort):
    def __init__(
        self, available: bool = True, explode: bool = False, valid: bool = True
    ) -> None:
        self._available = available
        self._explode = explode
        self._valid = valid

    def is_available(self) -> bool:
        if self._explode:
            raise RuntimeError("A Data service availability check crashed")
        return self._available

    def verify_evidence_reference(self, tenant_id: str, evidence_ref: str) -> bool:
        if self._explode:
            raise RuntimeError("A Data service verification crashed")
        if not evidence_ref.strip().lower().startswith(("evidence:", "lineage:")):
            return False
        return self._valid


class MockISemantics(ISemanticsProviderPort):
    def __init__(
        self, available: bool = True, explode: bool = False, valid: bool = True
    ) -> None:
        self._available = available
        self._explode = explode
        self._valid = valid

    def is_available(self) -> bool:
        if self._explode:
            raise RuntimeError("I Semantics service availability check crashed")
        return self._available

    def is_term_recognized(self, tenant_id: str, term_or_ref: str) -> bool:
        if self._explode:
            raise RuntimeError("I Semantics service validation crashed")
        if not term_or_ref.strip().lower().startswith(("metric:", "semantic:")):
            return False
        return self._valid


class MockFHealth(FHealthProviderPort):
    def __init__(self, available: bool = True, explode: bool = False) -> None:
        self._available = available
        self._explode = explode

    def is_available(self) -> bool:
        if self._explode:
            raise RuntimeError("F Health service availability check crashed")
        return self._available

    def get_system_metrics(self, tenant_id: str) -> dict[str, Any]:
        if self._explode:
            raise RuntimeError("F Health snapshot crashed")
        return {"status": "HEALTHY", "tenant": tenant_id}



@pytest.fixture
def m2_setup() -> dict[str, Any]:
    tenant_a = "tenant-enterprise-alpha"
    tenant_b = "tenant-enterprise-beta"

    context_a = TrustedContext(
        tenant_id=tenant_a,
        principal_id="user-001",
        is_authenticated=True,
    )
    context_b = TrustedContext(
        tenant_id=tenant_b,
        principal_id="user-999",
        is_authenticated=True,
    )

    repo = InMemoryIntelligenceRepository()

    # Seed Incident 1: Normal, grounded, open
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-m2-01",
            tenant_id=tenant_a,
            title="Hydraulic pressure leak in pump 3",
            severity="HIGH",
            source_scope="EQUIPMENT",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json=json.dumps(["sensor:hyd_press_03", "spec:hyd_nominal_psi"]),
            status="OPEN",
        )
    )
    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-m2-01",
            tenant_id=tenant_a,
            incident_id="inc-m2-01",
            root_cause_hypothesis="Seal degradation under thermal stress",
            evidence_references_json=json.dumps(["sensor:hyd_press_03", "spec:hyd_nominal_psi"]),
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )
    repo.save_incident_owner(
        IncidentOwnerRecord(
            owner_id="own-m2-01",
            tenant_id=tenant_a,
            incident_id="inc-m2-01",
            assigned_role_id="role-eng-lead",
            department_id="dept-eng",
            assignment_status="ASSIGNED",
            status="OPEN",
        )
    )

    # Seed Incident 2: Inconclusive, bad/missing evidence
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-m2-02",
            tenant_id=tenant_a,
            title="Spurious bus reset",
            severity="LOW",
            source_scope="GENERAL",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json="[]",
            status="INVESTIGATING",
        )
    )

    # Seed Incident 3: Closed incident with no existing dispatch plan
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-m2-03",
            tenant_id=tenant_a,
            title="Resolved breaker trip",
            severity="MEDIUM",
            source_scope="EQUIPMENT",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json=json.dumps(["log:breaker_reset"]),
            status="CLOSED",
        )
    )

    # Seed Incident 4: Tenant B incident
    repo.save_incident(
        IncidentRecord(
            incident_id="inc-m2-beta",
            tenant_id=tenant_b,
            title="Beta private anomaly",
            severity="CRITICAL",
            source_scope="QUALITY",
            detected_at=datetime.now(UTC),
            is_synthetic=True,
            evidence_references_json=json.dumps(["spec:beta_private"]),
            status="OPEN",
        )
    )

    d_auth = MockDAuth(allow_all=True)
    g_switch = MockGSwitch(available=True, enabled=True)
    l_config = MockLConfig(available=True, has_config=True)
    j_dept = MockJDept(available=True)

    svc = IntelligenceService(
        repository=repo,
        d_auth=d_auth,
        g_switch=g_switch,
        l_config=l_config,
        j_dept=j_dept,
    )

    return {
        "service": svc,
        "repo": repo,
        "d_auth": d_auth,
        "g_switch": g_switch,
        "l_config": l_config,
        "j_dept": j_dept,
        "context_a": context_a,
        "context_b": context_b,
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
    }


# ==============================================================================
# 1. K-M2-INPUT Tests
# ==============================================================================

def test_k_m2_input_oversized_payload_rejected(m2_setup: dict[str, Any]) -> None:
    """K-M2-INPUT: Payload exceeding 1MiB raises RESOURCE_LIMIT_EXCEEDED."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    oversized = b"X" * (1024 * 1024 + 10)

    req = AnalyzeIncidentRequest(
        enterprise_id=m2_setup["tenant_a"],
        incident_id="inc-m2-01",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(req, ctx, raw_payload=oversized)
    assert exc_info.value.code == ErrorCode.RESOURCE_LIMIT_EXCEEDED
    assert exc_info.value.reason == "REQUEST_SIZE_LIMIT_EXCEEDED"
    assert exc_info.value.field == "payload"


def test_k_m2_input_invalid_incident_id_formats(m2_setup: dict[str, Any]) -> None:
    """K-M2-INPUT: Empty, non-string, or overly long incident_ids raise VALIDATION_FAILED."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]

    # Empty string
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(
            AnalyzeIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id=""),
            ctx,
        )
    assert exc_info.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_info.value.reason == "INVALID_INCIDENT_ID"

    # Excessively long string (>64 chars)
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(
            AnalyzeIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="A" * 65),
            ctx,
        )
    assert exc_info.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_info.value.reason == "INVALID_INCIDENT_ID"


def test_k_m2_input_malformed_evidence_json_defended(m2_setup: dict[str, Any]) -> None:
    """K-M2-INPUT: Malformed/non-list evidence JSON in repo is parsed safely without crash."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    repo: InMemoryIntelligenceRepository = m2_setup["repo"]

    # Save a report with corrupt JSON evidence
    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-bad-json",
            tenant_id=m2_setup["tenant_a"],
            incident_id="inc-m2-01",
            root_cause_hypothesis="Something broken",
            evidence_references_json="{not-a-json:bad",
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )

    resp = svc.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.analysis is not None
    # Bad evidence safely degrades to empty list and UNKNOWN hypothesis
    assert resp.analysis.evidence_references == []
    assert resp.analysis.root_cause_hypothesis == "UNKNOWN"
    assert resp.analysis.confidence_level == ConfidenceLevel.UNKNOWN


# ==============================================================================
# 2. K-M2-EVIDENCE Tests
# ==============================================================================

def test_k_m2_evidence_missing_or_empty_returns_unknown(m2_setup: dict[str, Any]) -> None:
    """K-M2-EVIDENCE: Missing or empty evidence references strictly results in UNKNOWN."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    repo: InMemoryIntelligenceRepository = m2_setup["repo"]

    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-no-ev",
            tenant_id=m2_setup["tenant_a"],
            incident_id="inc-m2-01",
            root_cause_hypothesis="Unsubstantiated guess",
            evidence_references_json="[]",
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )

    resp = svc.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.analysis is not None
    assert resp.analysis.root_cause_hypothesis == "UNKNOWN"
    assert resp.analysis.confidence_level == ConfidenceLevel.UNKNOWN


def test_k_m2_evidence_conflicting_or_expired_returns_unknown(m2_setup: dict[str, Any]) -> None:
    """K-M2-EVIDENCE: Evidence containing EXPIRED or CONFLICT references forces UNKNOWN."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    repo: InMemoryIntelligenceRepository = m2_setup["repo"]

    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-expired-ev",
            tenant_id=m2_setup["tenant_a"],
            incident_id="inc-m2-01",
            root_cause_hypothesis="High pressure",
            evidence_references_json=json.dumps(["sensor:01", "spec:EXPIRED_REVISION_12"]),
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )

    resp = svc.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.analysis is not None
    assert resp.analysis.root_cause_hypothesis == "UNKNOWN"
    assert resp.analysis.confidence_level == ConfidenceLevel.UNKNOWN


# ==============================================================================
# 3. K-M2-DEPENDENCY Tests
# ==============================================================================

def test_k_m2_dependency_j_dept_unavailable_soft_degradation(m2_setup: dict[str, Any]) -> None:
    """K-M2-DEPENDENCY: J department service unavailable gracefully sets PENDING_RESOLUTION."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    m2_setup["j_dept"]._available = False

    resp = svc.dispatch_incident(
        DispatchIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.dispatch_plan is not None
    assert resp.dispatch_plan.dispatch_status == DispatchStatus.PENDING_RESOLUTION
    assert resp.dispatch_plan.suggested_assignee_role is None
    assert resp.dispatch_plan.requires_manual_confirmation is True


def test_k_m2_dependency_j_dept_crashed_does_not_break_service(m2_setup: dict[str, Any]) -> None:
    """K-M2-DEPENDENCY: J provider exception does not crash dispatch_incident."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    m2_setup["j_dept"]._explode = True

    resp = svc.dispatch_incident(
        DispatchIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.dispatch_plan is not None
    assert resp.dispatch_plan.dispatch_status == DispatchStatus.PENDING_RESOLUTION
    assert resp.dispatch_plan.suggested_assignee_role is None


def test_k_m2_dependency_d_auth_non_boolean_refusal(m2_setup: dict[str, Any]) -> None:
    """K-M2-DEPENDENCY: D returning non-boolean truthy value ('ALLOW' or 1) is rejected fail-closed."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    m2_setup["d_auth"].non_bool_auth = "ALLOW"

    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(
            AnalyzeIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
            ctx,
        )
    assert exc_info.value.code == ErrorCode.PERMISSION_DENIED
    assert exc_info.value.reason == "ACTION_DENIED_BY_D"


def test_k_m2_dependency_owner_unassigned_when_record_missing(m2_setup: dict[str, Any]) -> None:
    """K-M2-DEPENDENCY: Visible incident without owner record returns status=FOUND with UNASSIGNED status."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]

    # inc-m2-02 has no owner record saved
    resp = svc.get_incident_owner(
        GetIncidentOwnerRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-02"),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.owner_info is not None
    assert resp.owner_info.incident_id == "inc-m2-02"
    assert resp.owner_info.assigned_role_id is None
    assert resp.owner_info.department_id is None
    assert resp.owner_info.assignment_status == AssignmentStatus.UNASSIGNED
    assert resp.owner_info.status == IncidentState.INVESTIGATING


# ==============================================================================
# 4. K-M2-TENANT Tests
# ==============================================================================

def test_k_m2_tenant_mismatch_strictly_denied(m2_setup: dict[str, Any]) -> None:
    """K-M2-TENANT: Calling with enterprise_id != context.tenant_id raises PERMISSION_DENIED."""
    svc: IntelligenceService = m2_setup["service"]
    ctx_a: TrustedContext = m2_setup["context_a"]

    req = AnalyzeIncidentRequest(
        enterprise_id="tenant-spoofed-id",
        incident_id="inc-m2-01",
    )
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(req, ctx_a)
    assert exc_info.value.code == ErrorCode.PERMISSION_DENIED
    assert exc_info.value.reason == "TENANT_MISMATCH"


def test_k_m2_tenant_foreign_incident_concealed(m2_setup: dict[str, Any]) -> None:
    """K-M2-TENANT: Foreign incident ID from another tenant raises RESOURCE_NOT_VISIBLE."""
    svc: IntelligenceService = m2_setup["service"]
    ctx_a: TrustedContext = m2_setup["context_a"]

    # inc-m2-beta belongs to Tenant B; Tenant A requesting it gets RESOURCE_NOT_VISIBLE
    with pytest.raises(ServiceError) as exc_info:
        svc.analyze_incident(
            AnalyzeIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-beta"),
            ctx_a,
        )
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE

    with pytest.raises(ServiceError) as exc_info:
        svc.dispatch_incident(
            DispatchIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-beta"),
            ctx_a,
        )
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE

    with pytest.raises(ServiceError) as exc_info:
        svc.get_incident_owner(
            GetIncidentOwnerRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-beta"),
            ctx_a,
        )
    assert exc_info.value.code == ErrorCode.RESOURCE_NOT_VISIBLE


# ==============================================================================
# 5. K-M2-REPLAY Tests
# ==============================================================================

def test_k_m2_replay_closed_incident_dispatch_returns_no_record(m2_setup: dict[str, Any]) -> None:
    """K-M2-REPLAY: Re-dispatching a CLOSED incident without an existing plan returns NO_RECORD."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]

    resp = svc.dispatch_incident(
        DispatchIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-03"),
        ctx,
    )
    assert resp.status == QueryStatus.NO_RECORD
    assert resp.dispatch_plan is None


def test_k_m2_replay_existing_plan_is_idempotent(m2_setup: dict[str, Any]) -> None:
    """K-M2-REPLAY: Repeated dispatch on incident with existing plan returns identical plan with manual confirmation."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    repo: InMemoryIntelligenceRepository = m2_setup["repo"]

    repo.save_dispatch_plan(
        DispatchPlanRecord(
            plan_id="plan-pre-01",
            tenant_id=m2_setup["tenant_a"],
            incident_id="inc-m2-01",
            suggested_assignee_role="role-eng-lead",
            target_department_id="dept-eng",
            dispatch_status="RESOLVED",
            rule_type="SYNTHETIC_FIXED_RULE",
            dispatch_rule_id="RULE-SYNTH-FIXED-01",
            requires_manual_confirmation=True,
            is_synthetic=True,
        )
    )

    req = DispatchIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01")
    resp1 = svc.dispatch_incident(req, ctx)
    resp2 = svc.dispatch_incident(req, ctx)

    assert resp1.status == QueryStatus.FOUND
    assert resp2.status == QueryStatus.FOUND
    assert resp1.dispatch_plan == resp2.dispatch_plan
    assert resp1.dispatch_plan is not None
    assert resp1.dispatch_plan.requires_manual_confirmation is True


# ==============================================================================
# 6. K-M2-HONESTY Tests
# ==============================================================================

def test_k_m2_honesty_synthetic_and_no_fake_accuracy(m2_setup: dict[str, Any]) -> None:
    """K-M2-HONESTY: All outputs mark is_synthetic=True, no floating-point AI accuracy claimed."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]

    # Detect
    det = svc.detect_incidents(
        DetectIncidentsRequest(
            enterprise_id=m2_setup["tenant_a"],
            source_scope=IncidentSourceScope.EQUIPMENT,
            time_range="7D",
        ),
        ctx,
    )
    assert det.status == QueryStatus.FOUND
    assert all(i.is_synthetic is True for i in det.incidents)

    # Analyze
    ana = svc.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
        ctx,
    )
    assert ana.status == QueryStatus.FOUND
    assert ana.analysis is not None
    assert ana.analysis.is_synthetic is True
    assert ana.analysis.confidence_level in (
        ConfidenceLevel.SYNTHETIC_HIGH,
        ConfidenceLevel.SYNTHETIC_MEDIUM,
        ConfidenceLevel.UNKNOWN,
    )

    # Dispatch
    dis = svc.dispatch_incident(
        DispatchIncidentRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
        ctx,
    )
    assert dis.status == QueryStatus.FOUND
    assert dis.dispatch_plan is not None
    assert dis.dispatch_plan.is_synthetic is True
    assert dis.dispatch_plan.rule_type == DispatchRuleType.SYNTHETIC_FIXED_RULE


# ==============================================================================
# 7. K-M2-CONSUMER Tests
# ==============================================================================

def test_k_m2_consumer_h_module_interaction(m2_setup: dict[str, Any]) -> None:
    """K-M2-CONSUMER: H module verification of related_task_id via get_incident_owner."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]

    resp = svc.get_incident_owner(
        GetIncidentOwnerRequest(enterprise_id=m2_setup["tenant_a"], incident_id="inc-m2-01"),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.owner_info is not None
    assert resp.owner_info.incident_id == "inc-m2-01"
    assert resp.owner_info.assigned_role_id == "role-eng-lead"
    assert resp.owner_info.department_id == "dept-eng"


def test_k_m2_consumer_management_dashboard_summary(m2_setup: dict[str, Any]) -> None:
    """K-M2-CONSUMER: Aggregated summary query for enterprise dashboard."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]

    resp = svc.get_incident_summary(
        GetIncidentSummaryRequest(enterprise_id=m2_setup["tenant_a"], time_range="7D"),
        ctx,
    )
    assert resp.status == QueryStatus.FOUND
    assert resp.summary is not None
    assert resp.summary.total_incidents >= 2
    assert resp.summary.critical_incidents == 0


# ==============================================================================
# 8. Adversarial Self-Review v2.0 Regression & Cross-Module Consumer Tests
# ==============================================================================


def test_k_m2_pending_resolution_target_department_none(m2_setup: dict[str, Any]) -> None:
    """K-M2-PENDING-RESOLUTION-DEPT-LEAK-01: When dispatch_status is PENDING_RESOLUTION, target_department_id is strictly None."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    repo: InMemoryIntelligenceRepository = m2_setup["repo"]

    # Case A: J is unavailable and caller passes target_department_id="dept-spoof"
    m2_setup["j_dept"]._available = False
    resp_a = svc.dispatch_incident(
        DispatchIncidentRequest(
            enterprise_id=m2_setup["tenant_a"],
            incident_id="inc-m2-01",
            target_department_id="dept-spoof",
        ),
        ctx,
    )
    assert resp_a.status == QueryStatus.FOUND
    assert resp_a.dispatch_plan is not None
    assert resp_a.dispatch_plan.dispatch_status == DispatchStatus.PENDING_RESOLUTION
    assert resp_a.dispatch_plan.suggested_assignee_role is None
    assert resp_a.dispatch_plan.target_department_id is None
    assert resp_a.dispatch_plan.requires_manual_confirmation is True

    # Case B: Pre-existing plan in repository has PENDING_RESOLUTION with a stale target_department_id
    repo.save_dispatch_plan(
        DispatchPlanRecord(
            plan_id="plan-stale-dept",
            tenant_id=m2_setup["tenant_a"],
            incident_id="inc-m2-02",
            suggested_assignee_role="role-stale",
            target_department_id="dept-stale",
            dispatch_status="PENDING_RESOLUTION",
            rule_type="SYNTHETIC_FIXED_RULE",
            dispatch_rule_id="RULE-SYNTH-FIXED-01",
            requires_manual_confirmation=True,
            is_synthetic=True,
        )
    )
    resp_b = svc.dispatch_incident(
        DispatchIncidentRequest(
            enterprise_id=m2_setup["tenant_a"],
            incident_id="inc-m2-02",
            target_department_id="dept-override",
        ),
        ctx,
    )
    assert resp_b.status == QueryStatus.FOUND
    assert resp_b.dispatch_plan is not None
    assert resp_b.dispatch_plan.dispatch_status == DispatchStatus.PENDING_RESOLUTION
    assert resp_b.dispatch_plan.suggested_assignee_role is None
    assert resp_b.dispatch_plan.target_department_id is None


def test_k_m2_soft_providers_a_i_f_unavailable_or_exploding(
    m2_setup: dict[str, Any],
) -> None:
    """K-M2-AI-SOFT-PROVIDER-MISSING-01: Soft providers A, I, F missing, unavailable, or exploding degrade safely."""
    ctx: TrustedContext = m2_setup["context_a"]
    repo: InMemoryIntelligenceRepository = m2_setup["repo"]
    tenant_a: str = m2_setup["tenant_a"]

    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-ai-soft",
            tenant_id=tenant_a,
            incident_id="inc-m2-01",
            root_cause_hypothesis="Metric drift detected in lineage",
            evidence_references_json=json.dumps(["evidence:a-001", "metric:i-001"]),
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )

    # 1. When A and I are available and return True, analysis stays grounded
    svc_ok = IntelligenceService(
        repository=repo,
        d_auth=m2_setup["d_auth"],
        g_switch=m2_setup["g_switch"],
        l_config=m2_setup["l_config"],
        j_dept=m2_setup["j_dept"],
        f_health=MockFHealth(available=True, explode=False),
        a_data=MockAData(available=True, explode=False, valid=True),
        i_semantics=MockISemantics(available=True, explode=False, valid=True),
    )
    res_ok = svc_ok.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx,
    )
    assert res_ok.analysis is not None
    assert res_ok.analysis.root_cause_hypothesis == "Metric drift detected in lineage"
    assert res_ok.analysis.confidence_level == ConfidenceLevel.SYNTHETIC_HIGH

    # 2. When A or I explodes or returns unavailable/False, analyze_incident degrades to UNKNOWN without crashing
    svc_bad_ai = IntelligenceService(
        repository=repo,
        d_auth=m2_setup["d_auth"],
        g_switch=m2_setup["g_switch"],
        l_config=m2_setup["l_config"],
        j_dept=m2_setup["j_dept"],
        f_health=MockFHealth(available=True, explode=True),
        a_data=MockAData(available=True, explode=True, valid=False),
        i_semantics=MockISemantics(available=False, explode=False, valid=False),
    )
    res_degraded = svc_bad_ai.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx,
    )
    assert res_degraded.status == QueryStatus.FOUND
    assert res_degraded.analysis is not None
    assert res_degraded.analysis.root_cause_hypothesis == "UNKNOWN"
    assert res_degraded.analysis.confidence_level == ConfidenceLevel.UNKNOWN

    # 3. K-M2-REQUIRED-PROVIDER-NONE-01: When routed references exist but corresponding provider is None -> UNKNOWN
    svc_a_present_i_none = IntelligenceService(
        repository=repo,
        d_auth=m2_setup["d_auth"],
        g_switch=m2_setup["g_switch"],
        l_config=m2_setup["l_config"],
        j_dept=m2_setup["j_dept"],
        a_data=MockAData(available=True, explode=False, valid=True),
        i_semantics=None,
    )
    res_mixed_missing_i = svc_a_present_i_none.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx,
    )
    assert res_mixed_missing_i.analysis is not None
    assert res_mixed_missing_i.analysis.root_cause_hypothesis == "UNKNOWN"
    assert res_mixed_missing_i.analysis.confidence_level == ConfidenceLevel.UNKNOWN

    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-a-only",
            tenant_id=tenant_a,
            incident_id="inc-m2-01",
            root_cause_hypothesis="Unverified external lineage cause",
            evidence_references_json=json.dumps(["evidence:a-001"]),
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )
    svc_both_none = IntelligenceService(
        repository=repo,
        d_auth=m2_setup["d_auth"],
        g_switch=m2_setup["g_switch"],
        l_config=m2_setup["l_config"],
        j_dept=m2_setup["j_dept"],
        a_data=None,
        i_semantics=None,
    )
    res_a_none = svc_both_none.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx,
    )
    assert res_a_none.analysis is not None
    assert res_a_none.analysis.root_cause_hypothesis == "UNKNOWN"
    assert res_a_none.analysis.confidence_level == ConfidenceLevel.UNKNOWN

    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-i-only",
            tenant_id=tenant_a,
            incident_id="inc-m2-01",
            root_cause_hypothesis="Unverified external semantic cause",
            evidence_references_json=json.dumps(["metric:i-001"]),
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )
    res_i_none = svc_both_none.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx,
    )
    assert res_i_none.analysis is not None
    assert res_i_none.analysis.root_cause_hypothesis == "UNKNOWN"
    assert res_i_none.analysis.confidence_level == ConfidenceLevel.UNKNOWN

    # Legacy synthetic sensor/spec references remain grounded when A=None and I=None
    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-legacy-synth",
            tenant_id=tenant_a,
            incident_id="inc-m2-01",
            root_cause_hypothesis="Seal degradation under thermal stress",
            evidence_references_json=json.dumps(["sensor:hyd_press_03", "spec:hyd_nominal_psi"]),
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )
    res_legacy = svc_both_none.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx,
    )
    assert res_legacy.analysis is not None
    assert res_legacy.analysis.root_cause_hypothesis == "Seal degradation under thermal stress"
    assert res_legacy.analysis.confidence_level == ConfidenceLevel.SYNTHETIC_HIGH

    # 4. F exploding during detect_incidents does not crash detection
    det_res = svc_bad_ai.detect_incidents(
        DetectIncidentsRequest(
            enterprise_id=tenant_a,
            source_scope=IncidentSourceScope.EQUIPMENT,
            time_range="7D",
        ),
        ctx,
    )
    assert det_res.status == QueryStatus.FOUND
    assert len(det_res.incidents) >= 1


def test_k_m2_evidence_blank_strings_and_invalid_confidence_enum(
    m2_setup: dict[str, Any],
) -> None:
    """K-M2-EVIDENCE-BLANK-AND-INVALID-CONFIDENCE-01: Blank/non-string evidence or invalid confidence forces UNKNOWN for both hypothesis and confidence."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    repo: InMemoryIntelligenceRepository = m2_setup["repo"]
    tenant_a: str = m2_setup["tenant_a"]

    # Case A: Whitespace-only and non-string items in evidence_references_json
    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-blank-ev",
            tenant_id=tenant_a,
            incident_id="inc-m2-01",
            root_cause_hypothesis="Fabricated cause with blank evidence",
            evidence_references_json=json.dumps(["   ", "", 123, None]),
            confidence_level="SYNTHETIC_HIGH",
            is_synthetic=True,
        )
    )
    resp_blank = svc.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx,
    )
    assert resp_blank.analysis is not None
    assert resp_blank.analysis.evidence_references == []
    assert resp_blank.analysis.root_cause_hypothesis == "UNKNOWN"
    assert resp_blank.analysis.confidence_level == ConfidenceLevel.UNKNOWN

    # Case B: Valid evidence but corrupt/invalid confidence_level enum in record
    repo.save_analysis_report(
        AnalysisReportRecord(
            report_id="rep-bad-conf",
            tenant_id=tenant_a,
            incident_id="inc-m2-01",
            root_cause_hypothesis="Cause with invalid confidence enum",
            evidence_references_json=json.dumps(["sensor:hyd_press_03"]),
            confidence_level="BOGUS_CONFIDENCE_99",
            is_synthetic=True,
        )
    )
    resp_bad_conf = svc.analyze_incident(
        AnalyzeIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx,
    )
    assert resp_bad_conf.analysis is not None
    assert resp_bad_conf.analysis.root_cause_hypothesis == "UNKNOWN"
    assert resp_bad_conf.analysis.confidence_level == ConfidenceLevel.UNKNOWN


def test_k_m2_evaluation_order_and_control_char_rejection(
    m2_setup: dict[str, Any],
) -> None:
    """K-M2-EVAL-ORDER-AND-CONTROL-CHARS-01: Step 1 payload/format runs before Step 2 context/tenant; Step 5 repo runs before Step 6 D auth; whitespace/control chars rejected."""
    svc: IntelligenceService = m2_setup["service"]
    ctx_a: TrustedContext = m2_setup["context_a"]
    tenant_a: str = m2_setup["tenant_a"]

    # 1. Step 1 (payload size) precedes Step 2 (unauthenticated context / tenant mismatch)
    oversized = b"Y" * (1024 * 1024 + 1)
    with pytest.raises(ServiceError) as exc_size:
        svc.detect_incidents(
            DetectIncidentsRequest(
                enterprise_id="tenant-wrong",
                source_scope=IncidentSourceScope.EQUIPMENT,
                time_range="7D",
            ),
            None,
            raw_payload=oversized,
        )
    assert exc_size.value.code == ErrorCode.RESOURCE_LIMIT_EXCEEDED

    # 2. Step 1 (invalid incident_id format) precedes Step 2 (tenant mismatch)
    with pytest.raises(ServiceError) as exc_fmt:
        svc.analyze_incident(
            AnalyzeIncidentRequest(enterprise_id="tenant-wrong", incident_id="   "),
            ctx_a,
        )
    assert exc_fmt.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_fmt.value.reason == "INVALID_INCIDENT_ID"

    # 3. Control character in incident_id or target_department_id is rejected
    with pytest.raises(ServiceError) as exc_ctrl:
        svc.dispatch_incident(
            DispatchIncidentRequest(
                enterprise_id=tenant_a,
                incident_id="inc\x00bad",
                target_department_id="dept-eng",
            ),
            ctx_a,
        )
    assert exc_ctrl.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_ctrl.value.reason == "INVALID_INCIDENT_ID"

    with pytest.raises(ServiceError) as exc_dept_ctrl:
        svc.dispatch_incident(
            DispatchIncidentRequest(
                enterprise_id=tenant_a,
                incident_id="inc-m2-01",
                target_department_id="   ",
            ),
            ctx_a,
        )
    assert exc_dept_ctrl.value.code == ErrorCode.VALIDATION_FAILED
    assert exc_dept_ctrl.value.reason == "INVALID_TARGET_DEPARTMENT_ID"

    # 4. Step 5 (repository availability) precedes Step 6 (D action authorization) on detect_incidents & get_incident_summary
    denied_d = MockDAuth(allow_all=False)
    svc_no_repo = IntelligenceService(
        repository=None,
        d_auth=denied_d,
        g_switch=m2_setup["g_switch"],
        l_config=m2_setup["l_config"],
    )
    with pytest.raises(ServiceError) as exc_repo:
        svc_no_repo.detect_incidents(
            DetectIncidentsRequest(
                enterprise_id=tenant_a,
                source_scope=IncidentSourceScope.EQUIPMENT,
                time_range="7D",
            ),
            ctx_a,
        )
    assert exc_repo.value.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert exc_repo.value.reason == "PERSISTENCE_NOT_ADMITTED"


def test_k_m2_closed_incident_with_prior_plan_and_owner_unassigned_invariant(
    m2_setup: dict[str, Any],
) -> None:
    """K-M2-REPLAY-CLOSED-WITH-PLAN-AND-OWNER-INVARIANT-01: Closed incident with prior plan still returns NO_RECORD; owner record without role normalizes to UNASSIGNED."""
    svc: IntelligenceService = m2_setup["service"]
    ctx: TrustedContext = m2_setup["context_a"]
    repo: InMemoryIntelligenceRepository = m2_setup["repo"]
    tenant_a: str = m2_setup["tenant_a"]

    # Seed a prior dispatch plan on inc-m2-03 (which is CLOSED)
    repo.save_dispatch_plan(
        DispatchPlanRecord(
            plan_id="plan-on-closed",
            tenant_id=tenant_a,
            incident_id="inc-m2-03",
            suggested_assignee_role="role-eng-lead",
            target_department_id="dept-eng",
            dispatch_status="RESOLVED",
            rule_type="SYNTHETIC_FIXED_RULE",
            dispatch_rule_id="RULE-SYNTH-FIXED-01",
            requires_manual_confirmation=True,
            is_synthetic=True,
        )
    )
    disp_closed = svc.dispatch_incident(
        DispatchIncidentRequest(enterprise_id=tenant_a, incident_id="inc-m2-03"),
        ctx,
    )
    assert disp_closed.status == QueryStatus.NO_RECORD
    assert disp_closed.dispatch_plan is None

    # Seed an owner record with blank assigned_role_id but inconsistent ASSIGNED / department_id
    repo.save_incident_owner(
        IncidentOwnerRecord(
            owner_id="own-inconsistent",
            tenant_id=tenant_a,
            incident_id="inc-m2-02",
            assigned_role_id="   ",
            department_id="dept-ghost",
            assignment_status="ASSIGNED",
            status="INVESTIGATING",
        )
    )
    owner_resp = svc.get_incident_owner(
        GetIncidentOwnerRequest(enterprise_id=tenant_a, incident_id="inc-m2-02"),
        ctx,
    )
    assert owner_resp.status == QueryStatus.FOUND
    assert owner_resp.owner_info is not None
    assert owner_resp.owner_info.assigned_role_id is None
    assert owner_resp.owner_info.department_id is None
    assert owner_resp.owner_info.assignment_status == AssignmentStatus.UNASSIGNED


def test_k_m2_consumer_real_h_interaction_service_wiring(
    m2_setup: dict[str, Any],
) -> None:
    """K-M2-CONSUMER: Real cross-module wiring between Module H (InteractionModuleService) and Module K (IntelligenceService)."""
    from ferx.modules.interaction.service import InteractionModuleService
    from ferx.modules.interaction.types import (
        FieldStatus as HFieldStatus,
    )
    from ferx.modules.interaction.types import (
        TrustedContext as HTrustedContext,
    )

    svc_k: IntelligenceService = m2_setup["service"]
    ctx_k: TrustedContext = m2_setup["context_a"]
    tenant_a: str = m2_setup["tenant_a"]

    def k_summary_bridge(tenant_id: str, _view_scope: str) -> dict[str, Any] | None:
        resp = svc_k.get_incident_summary(
            GetIncidentSummaryRequest(enterprise_id=tenant_id, time_range="7D"),
            ctx_k,
        )
        if resp.status != QueryStatus.FOUND or resp.summary is None:
            return None
        return resp.summary.to_dict()

    owner_check = svc_k.get_incident_owner(
        GetIncidentOwnerRequest(enterprise_id=tenant_a, incident_id="inc-m2-01"),
        ctx_k,
    )
    assert owner_check.status == QueryStatus.FOUND
    assert owner_check.owner_info is not None

    svc_h = InteractionModuleService(
        d_available=True,
        g_available=True,
        g_module_enabled=True,
        l_available=True,
        l_configured_tenants={tenant_a},
        d_auth_decision="ALLOW",
        k_available=True,
        incident_summary_provider=k_summary_bridge,
        known_related_tasks={
            owner_check.owner_info.incident_id: (tenant_a, "K"),
        },
    )

    ctx_h = HTrustedContext(
        tenant_id=tenant_a,
        principal_id="user-001",
        roles=["manager"],
        is_platform_admin=False,
    )
    dash_out, dash_err = svc_h.get_management_dashboard(
        {"enterprise_id": tenant_a, "view_scope": "OVERVIEW"},
        ctx_h,
    )
    assert dash_err is None
    assert dash_out is not None
    assert dash_out.dashboard is not None
    assert dash_out.dashboard.incident_summary.status == HFieldStatus.MEASURED
    assert dash_out.dashboard.incident_summary.data == {
        "total_incidents": 3,
        "critical_incidents": 0,
        "resolved_incidents": 1,
        "open_incidents": 2,
    }

