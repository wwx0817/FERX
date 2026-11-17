"""Repository and external provider port definitions for Module K."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, Self

from ferx.modules.intelligence.models import (
    AnalysisReportRecord,
    DispatchPlanRecord,
    IncidentOwnerRecord,
    IncidentRecord,
)
from ferx.modules.intelligence.types import TrustedContext


class IntelligenceRepositoryPort(Protocol):
    """Port for Module K domain persistence."""

    def get_incident(
        self,
        tenant_id: str,
        incident_id: str,
    ) -> IncidentRecord | None:
        """Fetch incident by tenant and ID."""
        ...

    def list_incidents(
        self,
        tenant_id: str,
        source_scope: str,
        time_range: str,
    ) -> list[IncidentRecord]:
        """List incidents matching scope and range."""
        ...

    def get_analysis_report(
        self,
        tenant_id: str,
        incident_id: str,
    ) -> AnalysisReportRecord | None:
        """Fetch analysis report by tenant and incident ID."""
        ...

    def get_dispatch_plan(
        self,
        tenant_id: str,
        incident_id: str,
    ) -> DispatchPlanRecord | None:
        """Fetch dispatch plan by tenant and incident ID."""
        ...

    def get_incident_owner(
        self,
        tenant_id: str,
        incident_id: str,
    ) -> IncidentOwnerRecord | None:
        """Fetch incident owner record by tenant and incident ID."""
        ...

    def get_summary(
        self,
        tenant_id: str,
        time_range: str,
    ) -> dict[str, int]:
        """Aggregate summary statistics for enterprise incidents."""
        ...

    def save_incident(self, record: IncidentRecord) -> None:
        """Persist or update incident."""
        ...

    def save_analysis_report(self, record: AnalysisReportRecord) -> None:
        """Persist or update analysis report."""
        ...

    def save_dispatch_plan(self, record: DispatchPlanRecord) -> None:
        """Persist or update dispatch plan."""
        ...

    def save_incident_owner(self, record: IncidentOwnerRecord) -> None:
        """Persist or update incident owner."""
        ...


class TransactionPort(Protocol):
    """Transaction control port."""

    def __enter__(self) -> Self:
        ...

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        ...

    def commit(self) -> None:
        ...

    def rollback(self) -> None:
        ...


class DAuthProviderPort(Protocol):
    """Port for D authentication and authorization engine."""

    def verify_identity(self, context: TrustedContext) -> bool:
        ...

    def authorize_action(
        self,
        context: TrustedContext,
        action: str,
        resource_id: str,
    ) -> bool:
        ...


class GModuleSwitchPort(Protocol):
    """Port for G module lifecycle and enablement switch."""

    def is_available(self) -> bool:
        ...

    def is_module_enabled(self, module_id: str) -> bool:
        ...


class LEnterpriseConfigPort(Protocol):
    """Port for L enterprise configuration center."""

    def is_available(self) -> bool:
        ...

    def has_required_config(self, tenant_id: str, module_id: str) -> bool:
        ...


class JDepartmentProviderPort(Protocol):
    """Soft dependency port for J department and role verification."""

    def is_available(self) -> bool:
        ...

    def resolve_role_department(
        self,
        tenant_id: str,
        role_id: str,
    ) -> tuple[str, str] | None:
        """Resolve role name and department_id from J."""
        ...


class FHealthProviderPort(Protocol):
    """Soft dependency port for F system monitoring metrics."""

    def is_available(self) -> bool:
        ...

    def get_system_metrics(self, tenant_id: str) -> dict[str, Any]:
        ...


class ADataLineageProviderPort(Protocol):
    """Soft dependency port for A data lineage and evidence reference verification."""

    def is_available(self) -> bool:
        ...

    def verify_evidence_reference(
        self,
        tenant_id: str,
        evidence_ref: str,
    ) -> bool:
        """Verify whether an evidence/lineage reference is valid and grounded in A."""
        ...


class ISemanticsProviderPort(Protocol):
    """Soft dependency port for I semantic term and standard reference verification."""

    def is_available(self) -> bool:
        ...

    def is_term_recognized(
        self,
        tenant_id: str,
        term_or_ref: str,
    ) -> bool:
        """Check whether a semantic term or standard reference is recognized by I."""
        ...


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


class InMemoryIntelligenceRepository(IntelligenceRepositoryPort):
    """In-memory mock repository implementing IntelligenceRepositoryPort."""

    def __init__(self) -> None:
        self.incidents: dict[tuple[str, str], IncidentRecord] = {}
        self.analysis_reports: dict[tuple[str, str], AnalysisReportRecord] = {}
        self.dispatch_plans: dict[tuple[str, str], DispatchPlanRecord] = {}
        self.incident_owners: dict[tuple[str, str], IncidentOwnerRecord] = {}

    def _calculate_cutoff(self, time_range: str) -> datetime | None:
        """Calculate UTC cutoff datetime based on standard time range."""
        now = datetime.now(UTC)
        if time_range == "1D":
            return now - timedelta(days=1)
        if time_range == "7D":
            return now - timedelta(days=7)
        if time_range == "30D":
            return now - timedelta(days=30)
        return None

    def get_incident(
        self,
        tenant_id: str,
        incident_id: str,
    ) -> IncidentRecord | None:
        return self.incidents.get((tenant_id, incident_id))

    def list_incidents(
        self,
        tenant_id: str,
        source_scope: str,
        time_range: str,
    ) -> list[IncidentRecord]:
        cutoff = self._calculate_cutoff(time_range)
        res = [
            i for i in self.incidents.values()
            if i.tenant_id == tenant_id
            and (source_scope == "GENERAL" or i.source_scope == source_scope)
            and (cutoff is None or i.detected_at >= cutoff)
        ]
        return sorted(res, key=lambda x: x.incident_id)

    def get_analysis_report(
        self,
        tenant_id: str,
        incident_id: str,
    ) -> AnalysisReportRecord | None:
        return self.analysis_reports.get((tenant_id, incident_id))

    def get_dispatch_plan(
        self,
        tenant_id: str,
        incident_id: str,
    ) -> DispatchPlanRecord | None:
        return self.dispatch_plans.get((tenant_id, incident_id))

    def get_incident_owner(
        self,
        tenant_id: str,
        incident_id: str,
    ) -> IncidentOwnerRecord | None:
        return self.incident_owners.get((tenant_id, incident_id))

    def get_summary(
        self,
        tenant_id: str,
        time_range: str,
    ) -> dict[str, int]:
        cutoff = self._calculate_cutoff(time_range)
        tenant_incidents = [
            i for i in self.incidents.values()
            if i.tenant_id == tenant_id
            and (cutoff is None or i.detected_at >= cutoff)
        ]
        if not tenant_incidents:
            return {
                "total_incidents": 0,
                "critical_incidents": 0,
                "resolved_incidents": 0,
                "open_incidents": 0,
            }
        total = len(tenant_incidents)
        critical = sum(1 for i in tenant_incidents if i.severity == "CRITICAL")
        resolved = sum(1 for i in tenant_incidents if i.status in ("RESOLVED", "CLOSED"))
        open_count = sum(1 for i in tenant_incidents if i.status in ("OPEN", "INVESTIGATING"))
        return {
            "total_incidents": total,
            "critical_incidents": critical,
            "resolved_incidents": resolved,
            "open_incidents": open_count,
        }

    def save_incident(self, record: IncidentRecord) -> None:
        self.incidents[(record.tenant_id, record.incident_id)] = record

    def save_analysis_report(self, record: AnalysisReportRecord) -> None:
        self.analysis_reports[(record.tenant_id, record.incident_id)] = record

    def save_dispatch_plan(self, record: DispatchPlanRecord) -> None:
        self.dispatch_plans[(record.tenant_id, record.incident_id)] = record

    def save_incident_owner(self, record: IncidentOwnerRecord) -> None:
        self.incident_owners[(record.tenant_id, record.incident_id)] = record
