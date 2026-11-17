"""SQLAlchemy domain persistence models for Module K.

Declares schema-bound persistence structures without DDL auto-execution.
No create_all() is called within application runtime.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base declarative class for Module K models."""



class IncidentRecord(Base):
    """Incident event record."""

    __tablename__ = "k_incidents"

    incident_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    source_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    evidence_references_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(String(32), default="OPEN", nullable=False)


class AnalysisReportRecord(Base):
    """Incident analysis report record."""

    __tablename__ = "k_analysis_reports"

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    incident_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    root_cause_hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_references_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    confidence_level: Mapped[str] = mapped_column(String(32), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "incident_id", name="uq_k_analysis_per_incident"),
    )


class DispatchPlanRecord(Base):
    """Incident dispatch plan recommendation record."""

    __tablename__ = "k_dispatch_plans"

    plan_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    incident_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    suggested_assignee_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_department_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dispatch_status: Mapped[str] = mapped_column(String(32), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(64), default="SYNTHETIC_FIXED_RULE", nullable=False)
    dispatch_rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    requires_manual_confirmation: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "incident_id", name="uq_k_plan_per_incident"),
    )


class IncidentOwnerRecord(Base):
    """Incident ownership and resolution tracking record."""

    __tablename__ = "k_incident_owners"

    owner_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    incident_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    assigned_role_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    department_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    assignment_status: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", nullable=False)

    __table_args__ = (
        UniqueConstraint("tenant_id", "incident_id", name="uq_k_owner_per_incident"),
    )
