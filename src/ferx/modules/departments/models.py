"""SQLAlchemy domain persistence models for Module J.

Declares schema-bound persistence structures without DDL auto-execution.
No create_all() is called within application runtime.
All 6 Module J tables use composite primary keys starting with ``tenant_id``
(``VARCHAR(64)``, compatible with both 36-char UUID strings and general
enterprise identifiers) and composite same-tenant foreign key constraints.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base declarative class for Module J models."""


class DepartmentRecord(Base):
    """Department organization record (``j_departments``)."""

    __tablename__ = "j_departments"

    tenant_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, index=True, nullable=False
    )
    department_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False
    )
    department_name: Mapped[str] = mapped_column(String(128), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(
        String(64), index=True, nullable=True
    )
    manager_role_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    revision: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "department_name", name="uq_j_dept_name_per_tenant"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "parent_id"],
            ["j_departments.tenant_id", "j_departments.department_id"],
            name="fk_j_dept_parent_same_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "manager_role_id"],
            ["j_roles.tenant_id", "j_roles.role_id"],
            name="fk_j_dept_manager_role_same_tenant",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        CheckConstraint(
            "parent_id IS NULL OR parent_id <> department_id",
            name="ck_j_departments_parent_not_self",
        ),
        CheckConstraint("revision >= 1", name="ck_j_departments_revision_pos"),
    )

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("is_active", True)
        kwargs.setdefault("revision", 1)
        super().__init__(**kwargs)


class RoleRecord(Base):
    """Role directory record (``j_roles``)."""

    __tablename__ = "j_roles"

    tenant_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, index=True, nullable=False
    )
    role_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False
    )
    department_id: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False
    )
    role_name: Mapped[str] = mapped_column(String(128), nullable=False)
    permission_level: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    revision: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "department_id",
            "role_id",
            name="uq_j_role_dept_per_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["j_departments.tenant_id", "j_departments.department_id"],
            name="fk_j_role_dept_same_tenant",
        ),
        CheckConstraint(
            "permission_level IN ('STAFF', 'MANAGER', 'DIRECTOR')",
            name="ck_j_roles_permission_level",
        ),
        CheckConstraint("revision >= 1", name="ck_j_roles_revision_pos"),
    )

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("is_active", True)
        kwargs.setdefault("revision", 1)
        super().__init__(**kwargs)


class DepartmentMemberRecord(Base):
    """Department membership mapping record (``j_department_members``)."""

    __tablename__ = "j_department_members"

    tenant_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, index=True, nullable=False
    )
    member_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False
    )
    department_id: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False
    )
    principal_id: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False
    )
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    role_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "department_id",
            "principal_id",
            name="uq_j_member_per_dept",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["j_departments.tenant_id", "j_departments.department_id"],
            name="fk_j_member_dept_same_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id", "role_id"],
            ["j_roles.tenant_id", "j_roles.department_id", "j_roles.role_id"],
            name="fk_j_member_role_same_tenant",
        ),
    )


class AgentProfileRecord(Base):
    """Current role agent configuration record (``j_agent_configs``).

    One active configuration row per ``(tenant_id, role_id)`` enforced via
    ``uq_j_agent_config_per_role`` and composite FK to ``j_roles(tenant_id, role_id)``.
    Tracks configuration ``revision`` and bound ``l_profile_id``, ``l_revision``,
    ``d_policy_revision`` alongside ``config_source_version``.
    """

    __tablename__ = "j_agent_configs"

    tenant_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, index=True, nullable=False
    )
    config_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False
    )
    role_id: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False
    )
    agent_name: Mapped[str] = mapped_column(String(128), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    capabilities_json: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="[]",
        server_default=text("'[]'"),
    )
    config_source_version: Mapped[str] = mapped_column(
        String(64), nullable=False
    )
    mode_selection_rule: Mapped[str] = mapped_column(
        String(128), nullable=False
    )
    is_simulated: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    revision: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )
    l_profile_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    l_revision: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    d_policy_revision: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "role_id", name="uq_j_agent_config_per_role"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "role_id"],
            ["j_roles.tenant_id", "j_roles.role_id"],
            name="fk_j_agent_config_role_same_tenant",
        ),
        CheckConstraint(
            "mode IN ('COPILOT_ASSIST', 'SUPERVISED_EXECUTION', 'READ_ONLY_SUMMARY')",
            name="ck_j_agent_configs_mode",
        ),
        CheckConstraint(
            "revision >= 1", name="ck_j_agent_configs_revision_pos"
        ),
        CheckConstraint(
            "is_simulated IS TRUE",
            name="ck_j_agent_configs_simulated_only",
        ),
        CheckConstraint(
            "(l_profile_id IS NULL) = (l_revision IS NULL)",
            name="ck_j_agent_configs_l_pair",
        ),
        CheckConstraint(
            "l_revision IS NULL OR l_revision >= 1",
            name="ck_j_agent_configs_l_revision_pos",
        ),
        CheckConstraint(
            "d_policy_revision IS NULL OR d_policy_revision >= 0",
            name="ck_j_agent_configs_d_policy_revision_nonneg",
        ),
    )

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("capabilities_json", "[]")
        kwargs.setdefault("is_simulated", True)
        kwargs.setdefault("revision", 1)
        kwargs.setdefault("l_profile_id", None)
        kwargs.setdefault("l_revision", None)
        kwargs.setdefault("d_policy_revision", None)
        super().__init__(**kwargs)


class PipelineSnapshotRecord(Base):
    """Pipeline monitoring state snapshot record (``j_pipeline_snapshots``)."""

    __tablename__ = "j_pipeline_snapshots"

    tenant_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, index=True, nullable=False
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False
    )
    department_id: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False
    )
    pipeline_id: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False
    )
    health_status: Mapped[str] = mapped_column(String(32), nullable=False)
    active_tasks_count: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    bottlenecks_json: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="[]",
        server_default=text("'[]'"),
    )
    is_simulated: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    snapshot_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["j_departments.tenant_id", "j_departments.department_id"],
            name="fk_j_snapshot_dept_same_tenant",
        ),
        CheckConstraint(
            "health_status IN ('HEALTHY', 'WARNING', 'BLOCKED', 'UNAVAILABLE')",
            name="ck_j_pipeline_snapshots_health_status",
        ),
        CheckConstraint(
            "active_tasks_count IS NULL OR active_tasks_count >= 0",
            name="ck_j_pipeline_snapshots_active_tasks_nonneg",
        ),
        CheckConstraint(
            "is_simulated IS TRUE",
            name="ck_j_pipeline_snapshots_simulated_only",
        ),
    )

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("bottlenecks_json", "[]")
        kwargs.setdefault("is_simulated", True)
        super().__init__(**kwargs)


class ConfigRequestRecord(Base):
    """Committed idempotency/audit request ledger record (``j_requests``).

    Append-only within the same caller transaction as ``j_agent_configs`` and
    D's audit record. Rows are only persisted with ``state == 'COMMITTED'`` and
    non-empty ``audit_ref`` / ``receipt`` (never pending/un-audited).
    """

    __tablename__ = "j_requests"

    tenant_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, index=True, nullable=False
    )
    operation: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128), primary_key=True, nullable=False
    )
    payload_digest: Mapped[str] = mapped_column(String(128), nullable=False)
    state: Mapped[str] = mapped_column(
        String(32),
        default="COMMITTED",
        server_default=text("'COMMITTED'"),
        nullable=False,
    )
    audit_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    receipt: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "state IN ('COMMITTED')",
            name="ck_j_requests_state_committed",
        ),
        CheckConstraint(
            "length(btrim(audit_ref)) > 0",
            name="ck_j_requests_audit_ref_nonempty",
        ),
        CheckConstraint(
            "length(btrim(receipt)) > 0",
            name="ck_j_requests_receipt_nonempty",
        ),
    )

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("state", "COMMITTED")
        if "request_digest" in kwargs and "payload_digest" not in kwargs:
            kwargs["payload_digest"] = kwargs.pop("request_digest")
        super().__init__(**kwargs)

    @property
    def request_digest(self) -> str:
        return self.payload_digest
