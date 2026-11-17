"""Module K: intelligence types and shared error definitions.

Defines domain entities, request/response structures, and shared error envelope
aligned with contracts/K/contract.json.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class QueryStatus(str, Enum):
    """Query result status enumeration."""

    FOUND = "FOUND"
    NO_RECORD = "NO_RECORD"


class IncidentSeverity(str, Enum):
    """Severity levels for detected incidents."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class IncidentSourceScope(str, Enum):
    """Monitoring source scope."""

    EQUIPMENT = "EQUIPMENT"
    PROCESS = "PROCESS"
    QUALITY = "QUALITY"
    GENERAL = "GENERAL"


class ConfidenceLevel(str, Enum):
    """Analysis confidence level."""

    SYNTHETIC_HIGH = "SYNTHETIC_HIGH"
    SYNTHETIC_MEDIUM = "SYNTHETIC_MEDIUM"
    UNKNOWN = "UNKNOWN"


class DispatchStatus(str, Enum):
    """Dispatch plan resolution status."""

    RESOLVED = "RESOLVED"
    PENDING_RESOLUTION = "PENDING_RESOLUTION"
    UNAVAILABLE = "UNAVAILABLE"


class DispatchRuleType(str, Enum):
    """Rule source type for dispatch suggestions."""

    SYNTHETIC_FIXED_RULE = "SYNTHETIC_FIXED_RULE"


class AssignmentStatus(str, Enum):
    """Owner assignment status."""

    ASSIGNED = "ASSIGNED"
    UNASSIGNED = "UNASSIGNED"
    PENDING_RESOLUTION = "PENDING_RESOLUTION"


class IncidentState(str, Enum):
    """Incident operational lifecycle state."""

    OPEN = "OPEN"
    INVESTIGATING = "INVESTIGATING"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class ErrorCode(str, Enum):
    """Shared error envelope vocabulary."""

    VALIDATION_FAILED = "VALIDATION_FAILED"
    RESOURCE_LIMIT_EXCEEDED = "RESOURCE_LIMIT_EXCEEDED"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    RESOURCE_NOT_VISIBLE = "RESOURCE_NOT_VISIBLE"
    MODULE_DISABLED = "MODULE_DISABLED"
    CONFIG_MISSING = "CONFIG_MISSING"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    CAPABILITY_UNAVAILABLE = "CAPABILITY_UNAVAILABLE"
    TIMEOUT = "TIMEOUT"


@dataclass(frozen=True)
class ServiceError(Exception):
    """Standard error envelope for Module K."""

    code: ErrorCode
    reason: str | None = None
    dependency: str | None = None
    field: str | None = None
    trace_id: str = "trace-k-m1-default"
    retryable: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Convert error to contract envelope dictionary."""
        return {
            "code": self.code.value,
            "reason": self.reason,
            "dependency": self.dependency,
            "field": self.field,
            "trace_id": self.trace_id,
            "retryable": self.retryable,
        }


@dataclass(frozen=True)
class TrustedContext:
    """Server-side trusted security context verified by Module D."""

    tenant_id: str
    principal_id: str
    roles: tuple[str, ...] = field(default_factory=tuple)
    is_authenticated: bool = True


# Request objects
@dataclass(frozen=True)
class DetectIncidentsRequest:
    enterprise_id: str
    source_scope: IncidentSourceScope
    time_range: str = "7D"


@dataclass(frozen=True)
class AnalyzeIncidentRequest:
    enterprise_id: str
    incident_id: str


@dataclass(frozen=True)
class DispatchIncidentRequest:
    enterprise_id: str
    incident_id: str
    target_department_id: str | None = None


@dataclass(frozen=True)
class GetIncidentOwnerRequest:
    enterprise_id: str
    incident_id: str


@dataclass(frozen=True)
class GetIncidentSummaryRequest:
    enterprise_id: str
    time_range: str = "7D"


# Response objects
@dataclass(frozen=True)
class IncidentItem:
    incident_id: str
    title: str
    severity: IncidentSeverity
    source_scope: str
    detected_at: str
    is_synthetic: bool = True
    evidence_references: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "title": self.title,
            "severity": self.severity.value,
            "source_scope": self.source_scope,
            "detected_at": self.detected_at,
            "is_synthetic": self.is_synthetic,
            "evidence_references": list(self.evidence_references),
        }


@dataclass(frozen=True)
class DetectIncidentsResponse:
    status: QueryStatus
    incidents: list[IncidentItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "incidents": [i.to_dict() for i in self.incidents],
        }


@dataclass(frozen=True)
class IncidentAnalysis:
    incident_id: str
    root_cause_hypothesis: str
    evidence_references: list[str]
    confidence_level: ConfidenceLevel
    is_synthetic: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "root_cause_hypothesis": self.root_cause_hypothesis,
            "evidence_references": list(self.evidence_references),
            "confidence_level": self.confidence_level.value,
            "is_synthetic": self.is_synthetic,
        }


@dataclass(frozen=True)
class AnalyzeIncidentResponse:
    status: QueryStatus
    analysis: IncidentAnalysis | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "analysis": self.analysis.to_dict() if self.analysis else None,
        }


@dataclass(frozen=True)
class DispatchPlan:
    incident_id: str
    suggested_assignee_role: str | None
    target_department_id: str | None
    dispatch_status: DispatchStatus
    rule_type: DispatchRuleType = DispatchRuleType.SYNTHETIC_FIXED_RULE
    dispatch_rule_id: str = "RULE-SYNTH-FIXED-01"
    requires_manual_confirmation: bool = True
    is_synthetic: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "suggested_assignee_role": self.suggested_assignee_role,
            "target_department_id": self.target_department_id,
            "dispatch_status": self.dispatch_status.value,
            "rule_type": self.rule_type.value,
            "dispatch_rule_id": self.dispatch_rule_id,
            "requires_manual_confirmation": self.requires_manual_confirmation,
            "is_synthetic": self.is_synthetic,
        }


@dataclass(frozen=True)
class DispatchIncidentResponse:
    status: QueryStatus
    dispatch_plan: DispatchPlan | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "dispatch_plan": self.dispatch_plan.to_dict() if self.dispatch_plan else None,
        }


@dataclass(frozen=True)
class IncidentOwnerInfo:
    incident_id: str
    tenant_id: str
    assigned_role_id: str | None
    department_id: str | None
    assignment_status: AssignmentStatus
    status: IncidentState

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "tenant_id": self.tenant_id,
            "assigned_role_id": self.assigned_role_id,
            "department_id": self.department_id,
            "assignment_status": self.assignment_status.value,
            "status": self.status.value,
        }


@dataclass(frozen=True)
class GetIncidentOwnerResponse:
    status: QueryStatus
    owner_info: IncidentOwnerInfo | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "owner_info": self.owner_info.to_dict() if self.owner_info else None,
        }


@dataclass(frozen=True)
class IncidentSummary:
    total_incidents: int
    critical_incidents: int
    resolved_incidents: int
    open_incidents: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_incidents": self.total_incidents,
            "critical_incidents": self.critical_incidents,
            "resolved_incidents": self.resolved_incidents,
            "open_incidents": self.open_incidents,
        }


@dataclass(frozen=True)
class GetIncidentSummaryResponse:
    status: QueryStatus
    summary: IncidentSummary | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "summary": self.summary.to_dict() if self.summary else None,
        }
