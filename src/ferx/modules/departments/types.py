"""Module J: departments types and error definitions.

Defines domain entities, request/response structures, and shared error envelope
aligned with contracts/J/contract.json.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class QueryStatus(str, Enum):
    """Query result status enumeration."""

    FOUND = "FOUND"
    NO_RECORD = "NO_RECORD"


class FieldStatus(str, Enum):
    """Field observation and soft dependency status."""

    MEASURED = "MEASURED"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_CONNECTED = "NOT_CONNECTED"
    TIMEOUT = "TIMEOUT"


class PermissionLevel(str, Enum):
    """Role permission levels."""

    STAFF = "STAFF"
    MANAGER = "MANAGER"
    DIRECTOR = "DIRECTOR"


class AgentMode(str, Enum):
    """Agent operating mode options."""

    COPILOT_ASSIST = "COPILOT_ASSIST"
    SUPERVISED_EXECUTION = "SUPERVISED_EXECUTION"
    READ_ONLY_SUMMARY = "READ_ONLY_SUMMARY"


class SessionBindingStatus(str, Enum):
    """Session binding status managed exclusively by B authority."""

    BOUND = "BOUND"
    UNBOUND = "UNBOUND"
    UNAVAILABLE = "UNAVAILABLE"


class BindingScope(str, Enum):
    """Scope of session binding."""

    ROLE_DEDICATED = "ROLE_DEDICATED"
    DEPARTMENT_SHARED = "DEPARTMENT_SHARED"


class HealthStatus(str, Enum):
    """Pipeline monitor health status."""

    HEALTHY = "HEALTHY"
    WARNING = "WARNING"
    BLOCKED = "BLOCKED"
    UNAVAILABLE = "UNAVAILABLE"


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
    """Standard error envelope for Module J."""

    code: ErrorCode
    reason: str | None = None
    dependency: str | None = None
    field: str | None = None
    trace_id: str = "trace-j-m1-default"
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
class ResolveRoleRequest:
    enterprise_id: str
    role_id: str
    department_id: str | None = None


@dataclass(frozen=True)
class GetDepartmentStructureRequest:
    enterprise_id: str
    parent_department_id: str | None = None


# C a1f500c native task_state values (J never derives COMPLETED/FAILED).
C_NATIVE_TASK_STATES: frozenset[str] = frozenset({"OPEN", "PAUSED", "CANCELLED", "CLOSED"})


@dataclass(frozen=True)
class GetDepartmentProgressRequest:
    enterprise_id: str
    department_id: str
    time_range: str = "7D"
    # RPT-03 (GT 0530/06): optional J-view column filters; None = no filter
    # (original semantics). Values: C native task_state / authoritative
    # completion true|false|null.
    task_state_filter: tuple[str, ...] | None = None
    authoritative_completion_filter: tuple[bool | None, ...] | None = None


@dataclass(frozen=True)
class GetAgentProfileRequest:
    enterprise_id: str
    role_id: str


@dataclass(frozen=True)
class GetPipelineMonitorRequest:
    enterprise_id: str
    department_id: str
    pipeline_id: str | None = None


@dataclass(frozen=True)
class ListDepartmentMembersRequest:
    enterprise_id: str
    department_id: str
    limit: int = 20
    offset: int = 0


# Response objects
@dataclass(frozen=True)
class RoleInfo:
    role_id: str
    department_id: str
    role_name: str
    is_active: bool
    permission_level: PermissionLevel

    def to_dict(self) -> dict[str, Any]:
        return {
            "role_id": self.role_id,
            "department_id": self.department_id,
            "role_name": self.role_name,
            "is_active": self.is_active,
            "permission_level": self.permission_level.value,
        }


@dataclass(frozen=True)
class ResolveRoleResponse:
    status: QueryStatus
    role_info: RoleInfo | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "role_info": self.role_info.to_dict() if self.role_info else None,
        }


@dataclass(frozen=True)
class DepartmentSummary:
    department_id: str
    department_name: str
    parent_id: str | None = None
    manager_role_id: str | None = None
    is_active: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "department_id": self.department_id,
            "department_name": self.department_name,
            "parent_id": self.parent_id,
            "manager_role_id": self.manager_role_id,
            "is_active": self.is_active,
        }


@dataclass(frozen=True)
class GetDepartmentStructureResponse:
    status: QueryStatus
    departments: list[DepartmentSummary] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "departments": [d.to_dict() for d in self.departments],
        }


@dataclass(frozen=True)
class TasksSummary:
    status: FieldStatus
    total_tasks: int | None = None
    completed_tasks: int | None = None
    in_progress_tasks: int | None = None
    blocked_tasks: int | None = None
    # RPT-03: present only when the request carried a filter; never replaces
    # the unfiltered total_tasks/completed_tasks denominator.
    filter_applied: bool = False
    filtered_total: int | None = None
    filtered_completed: int | None = None
    source_snapshot: str | None = None
    revision_kind: str = "NON_MONOTONIC_SNAPSHOT"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": self.status.value,
            "total_tasks": self.total_tasks,
            "completed_tasks": self.completed_tasks,
            "in_progress_tasks": self.in_progress_tasks,
            "blocked_tasks": self.blocked_tasks,
        }
        if self.filter_applied:
            out["filtered_total"] = self.filtered_total
            out["filtered_completed"] = self.filtered_completed
        return out


@dataclass(frozen=True)
class ApprovalTasks:
    status: FieldStatus
    count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "count": self.count,
        }


@dataclass(frozen=True)
class DepartmentProgressSummary:
    department_id: str
    tasks_summary: TasksSummary
    approval_tasks: ApprovalTasks
    status_snapshot: FieldStatus

    def to_dict(self) -> dict[str, Any]:
        return {
            "department_id": self.department_id,
            "tasks_summary": self.tasks_summary.to_dict(),
            "approval_tasks": self.approval_tasks.to_dict(),
            "status_snapshot": self.status_snapshot.value,
        }


@dataclass(frozen=True)
class GetDepartmentProgressResponse:
    status: QueryStatus
    progress_summary: DepartmentProgressSummary | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "progress_summary": (
                self.progress_summary.to_dict() if self.progress_summary else None
            ),
        }


@dataclass(frozen=True)
class SessionBinding:
    status: SessionBindingStatus
    session_id: str | None = None
    binding_scope: BindingScope | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "session_id": self.session_id,
            "binding_scope": self.binding_scope.value if self.binding_scope else None,
        }


@dataclass(frozen=True)
class ConfigSource:
    source_module: str = "L"
    config_version: str = "0.1.0-l-sample"
    mode_selection_rule: str = "enterprise_and_role_matrix"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_module": self.source_module,
            "config_version": self.config_version,
            "mode_selection_rule": self.mode_selection_rule,
        }


@dataclass(frozen=True)
class AgentProfile:
    role_id: str
    agent_name: str
    mode: AgentMode
    capabilities: list[str]
    session_binding: SessionBinding
    config_source: ConfigSource
    is_simulated: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "role_id": self.role_id,
            "agent_name": self.agent_name,
            "mode": self.mode.value,
            "capabilities": list(self.capabilities),
            "session_binding": self.session_binding.to_dict(),
            "config_source": self.config_source.to_dict(),
            "is_simulated": self.is_simulated,
        }


@dataclass(frozen=True)
class GetAgentProfileResponse:
    status: QueryStatus
    agent_profile: AgentProfile | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "agent_profile": (
                self.agent_profile.to_dict() if self.agent_profile else None
            ),
        }


@dataclass(frozen=True)
class PipelineTasksMetric:
    status: FieldStatus
    active_tasks_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "active_tasks_count": self.active_tasks_count,
        }


@dataclass(frozen=True)
class PipelineBottleneck:
    stage_name: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage_name": self.stage_name,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class PipelineSnapshot:
    department_id: str
    pipeline_id: str
    health_status: HealthStatus
    tasks_metric: PipelineTasksMetric
    bottlenecks: list[PipelineBottleneck]
    is_simulated: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "department_id": self.department_id,
            "pipeline_id": self.pipeline_id,
            "health_status": self.health_status.value,
            "tasks_metric": self.tasks_metric.to_dict(),
            "bottlenecks": [b.to_dict() for b in self.bottlenecks],
            "is_simulated": self.is_simulated,
        }


@dataclass(frozen=True)
class GetPipelineMonitorResponse:
    status: QueryStatus
    snapshot: PipelineSnapshot | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "snapshot": self.snapshot.to_dict() if self.snapshot else None,
        }


@dataclass(frozen=True)
class DepartmentMember:
    principal_id: str
    display_name: str
    role_id: str
    department_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "principal_id": self.principal_id,
            "display_name": self.display_name,
            "role_id": self.role_id,
            "department_id": self.department_id,
        }


@dataclass(frozen=True)
class ListDepartmentMembersResponse:
    status: QueryStatus
    members: list[DepartmentMember] = field(default_factory=list)
    total_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "members": [m.to_dict() for m in self.members],
            "total_count": self.total_count,
        }


# --- R-H-01 service-level member snapshot (P1-J-M3-01, GT 1253/07) ---------


@dataclass(frozen=True)
class SnapshotDepartmentMembersRequest:
    """Business identifiers only.

    No caller member list, version or permission flag is accepted: the tenant
    comes from J's D-verified ``TrustedContext`` (``enterprise_id`` must equal
    it) and the department is checked for visibility by J itself.
    """

    enterprise_id: str
    department_id: str


@dataclass(frozen=True)
class SnapshotMember:
    """One member row of a consistent department snapshot (exact identity)."""

    tenant_id: str
    department_id: str
    member_id: str
    principal_id: str
    role_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "department_id": self.department_id,
            "member_id": self.member_id,
            "principal_id": self.principal_id,
            "role_id": self.role_id,
        }


@dataclass(frozen=True)
class SnapshotDepartmentMembersResponse:
    """The WHOLE department member set from ONE consistent repository read.

    ``version`` is the canonical content label (``member_set_digest``) of
    exactly these rows: it changes with tenant, department, any member
    add/delete/replacement, role change or move; it is never a count, page
    number or caller-supplied value. ``NO_RECORD`` is a legal, versioned empty
    department (never a fallback for an unavailable source, which raises).
    """

    status: QueryStatus
    tenant_id: str
    department_id: str
    members: tuple[SnapshotMember, ...]
    member_count: int
    version: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "tenant_id": self.tenant_id,
            "department_id": self.department_id,
            "members": [m.to_dict() for m in self.members],
            "member_count": self.member_count,
            "version": self.version,
        }
