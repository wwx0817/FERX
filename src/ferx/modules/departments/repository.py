"""Repository and external provider port definitions for Module J."""

from __future__ import annotations

from typing import Protocol

from ferx.modules.departments.models import (
    AgentProfileRecord,
    ConfigRequestRecord,
    DepartmentMemberRecord,
    DepartmentRecord,
    PipelineSnapshotRecord,
    RoleRecord,
)
from ferx.modules.departments.types import (
    BindingScope,
    HealthStatus,
    SessionBindingStatus,
    TrustedContext,
)


class DepartmentsRepositoryPort(Protocol):
    """Port for Module J domain entities persistence."""

    def get_department(
        self,
        tenant_id: str,
        department_id: str,
    ) -> DepartmentRecord | None:
        """Fetch department by tenant and ID."""
        ...

    def list_departments(
        self,
        tenant_id: str,
        parent_id: str | None = None,
    ) -> list[DepartmentRecord]:
        """List departments in tenant, optionally filtered by parent_id."""
        ...

    def get_role(
        self,
        tenant_id: str,
        role_id: str,
    ) -> RoleRecord | None:
        """Fetch role by tenant and ID."""
        ...

    def list_roles_in_department(
        self,
        tenant_id: str,
        department_id: str,
    ) -> list[RoleRecord]:
        """List all active roles in a department."""
        ...

    def list_department_members(
        self,
        tenant_id: str,
        department_id: str,
        limit: int,
        offset: int,
    ) -> tuple[list[DepartmentMemberRecord], int]:
        """List members of department with pagination and total count."""
        ...

    def get_agent_profile(
        self,
        tenant_id: str,
        role_id: str,
    ) -> AgentProfileRecord | None:
        """Fetch agent profile configuration for role."""
        ...

    def get_pipeline_snapshot(
        self,
        tenant_id: str,
        department_id: str,
        pipeline_id: str | None = None,
    ) -> PipelineSnapshotRecord | None:
        """Fetch pipeline snapshot record."""
        ...

    def save_department(self, record: DepartmentRecord) -> None:
        """Persist or update department."""
        ...

    def save_role(self, record: RoleRecord) -> None:
        """Persist or update role."""
        ...

    def save_department_member(self, record: DepartmentMemberRecord) -> None:
        """Persist department member."""
        ...

    def save_agent_profile(self, record: AgentProfileRecord) -> None:
        """Persist agent profile."""
        ...

    def save_pipeline_snapshot(self, record: PipelineSnapshotRecord) -> None:
        """Persist pipeline snapshot."""
        ...


from typing import Self


class TransactionPort(Protocol):
    """Transaction control port."""

    def __enter__(self) -> Self: ...

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


class DAuthProviderPort(Protocol):
    """Port for D authentication and authorization engine."""

    def verify_identity(self, context: TrustedContext) -> bool: ...

    def authorize_action(
        self,
        context: TrustedContext,
        action: str,
        resource_id: str,
    ) -> bool: ...


class GModuleSwitchPort(Protocol):
    """Port for G module lifecycle and enablement switch."""

    def is_available(self) -> bool: ...

    def is_module_enabled(self, module_id: str) -> bool: ...


class LEnterpriseConfigPort(Protocol):
    """Port for L enterprise configuration center."""

    def is_available(self) -> bool: ...

    def has_required_config(self, tenant_id: str, module_id: str) -> bool: ...


class CApprovalProviderPort(Protocol):
    """Soft dependency port for C approval task query."""

    def is_available(self) -> bool: ...

    def get_approval_tasks_count(
        self,
        tenant_id: str,
        department_id: str,
    ) -> int | None: ...


class BSessionProviderPort(Protocol):
    """Soft dependency port for B session lifecycle authority."""

    def is_available(self) -> bool: ...

    def get_session_binding(
        self,
        tenant_id: str,
        role_id: str,
        *,
        principal_id: str | None = None,
    ) -> tuple[SessionBindingStatus, str | None, BindingScope | None]: ...


class FHealthProviderPort(Protocol):
    """Soft dependency port for F pipeline health and metrics."""

    def is_available(self) -> bool: ...

    def get_pipeline_health(
        self,
        tenant_id: str,
        department_id: str,
        pipeline_id: str,
    ) -> tuple[HealthStatus, int | None]: ...


class InMemoryTransaction(TransactionPort):
    """In-memory transaction context manager for tests."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        if exc_type is not None:
            self.rollback()

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


class InMemoryDepartmentsRepository(DepartmentsRepositoryPort):
    """In-memory mock repository implementing DepartmentsRepositoryPort."""

    def __init__(self) -> None:
        self.departments: dict[tuple[str, str], DepartmentRecord] = {}
        self.roles: dict[tuple[str, str], RoleRecord] = {}
        self.members: dict[tuple[str, str, str], DepartmentMemberRecord] = {}
        self.agent_profiles: dict[tuple[str, str], AgentProfileRecord] = {}
        self.pipeline_snapshots: dict[tuple[str, str, str], PipelineSnapshotRecord] = {}
        self.requests: dict[tuple[str, str, str], ConfigRequestRecord] = {}

    def get_department(
        self,
        tenant_id: str,
        department_id: str,
    ) -> DepartmentRecord | None:
        return self.departments.get((tenant_id, department_id))

    def list_departments(
        self,
        tenant_id: str,
        parent_id: str | None = None,
    ) -> list[DepartmentRecord]:
        res = [
            d
            for d in self.departments.values()
            if d.tenant_id == tenant_id and d.is_active
        ]
        if parent_id is not None:
            res = [d for d in res if d.parent_id == parent_id]
        return sorted(res, key=lambda x: x.department_id)

    def get_role(
        self,
        tenant_id: str,
        role_id: str,
    ) -> RoleRecord | None:
        return self.roles.get((tenant_id, role_id))

    def list_roles_in_department(
        self,
        tenant_id: str,
        department_id: str,
    ) -> list[RoleRecord]:
        return [
            r
            for r in self.roles.values()
            if r.tenant_id == tenant_id
            and r.department_id == department_id
            and r.is_active
        ]

    def list_department_members(
        self,
        tenant_id: str,
        department_id: str,
        limit: int,
        offset: int,
    ) -> tuple[list[DepartmentMemberRecord], int]:
        all_members = [
            m
            for m in self.members.values()
            if m.tenant_id == tenant_id and m.department_id == department_id
        ]
        all_members.sort(key=lambda x: x.principal_id)
        total = len(all_members)
        sliced = all_members[offset : offset + limit]
        return sliced, total

    def snapshot_department_members(
        self,
        tenant_id: str,
        department_id: str,
    ) -> list[DepartmentMemberRecord]:
        """Full department member set in one consistent read (J-02 tally source)."""
        rows = [
            m
            for m in list(self.members.values())
            if m.tenant_id == tenant_id and m.department_id == department_id
        ]
        rows.sort(key=lambda x: (x.principal_id, x.member_id))
        return rows

    def get_agent_profile(
        self,
        tenant_id: str,
        role_id: str,
    ) -> AgentProfileRecord | None:
        return self.agent_profiles.get((tenant_id, role_id))

    def get_pipeline_snapshot(
        self,
        tenant_id: str,
        department_id: str,
        pipeline_id: str | None = None,
    ) -> PipelineSnapshotRecord | None:
        p_id = pipeline_id or "default"
        return self.pipeline_snapshots.get((tenant_id, department_id, p_id))

    def get_config_request(
        self,
        tenant_id: str,
        operation: str,
        idempotency_key: str,
    ) -> ConfigRequestRecord | None:
        return self.requests.get((tenant_id, operation, idempotency_key))

    def list_config_requests(
        self,
        tenant_id: str,
    ) -> list[ConfigRequestRecord]:
        rows = [r for r in self.requests.values() if r.tenant_id == tenant_id]
        rows.sort(key=lambda r: (r.operation, r.idempotency_key))
        return rows

    def save_department(self, record: DepartmentRecord) -> None:
        self.departments[(record.tenant_id, record.department_id)] = record

    def save_role(self, record: RoleRecord) -> None:
        self.roles[(record.tenant_id, record.role_id)] = record

    def save_department_member(self, record: DepartmentMemberRecord) -> None:
        self.members[(record.tenant_id, record.department_id, record.principal_id)] = (
            record
        )

    def save_agent_profile(self, record: AgentProfileRecord) -> None:
        existing = self.agent_profiles.get((record.tenant_id, record.role_id))
        if (
            existing is not None
            and existing is not record
            and existing.config_id == record.config_id
            and record.revision <= existing.revision
        ):
            record.revision = existing.revision + 1
        self.agent_profiles[(record.tenant_id, record.role_id)] = record

    def save_pipeline_snapshot(self, record: PipelineSnapshotRecord) -> None:
        self.pipeline_snapshots[
            (record.tenant_id, record.department_id, record.pipeline_id)
        ] = record

    def save_config_request(self, record: ConfigRequestRecord) -> None:
        self.requests[
            (record.tenant_id, record.operation, record.idempotency_key)
        ] = record

