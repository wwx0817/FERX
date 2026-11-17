"""Proposed SQLAlchemy D schema. Importing models never connects or runs DDL."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class SecurityBase(DeclarativeBase):
    pass


class PrincipalModel(SecurityBase):
    __tablename__ = "d_principals"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    create_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    issuer: Mapped[str | None] = mapped_column(String(256))
    subject: Mapped[str | None] = mapped_column(String(128))
    department_scope: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    revision: Mapped[int] = mapped_column(nullable=False)
    identity_revision: Mapped[int] = mapped_column(nullable=False)
    policy_revision: Mapped[int] = mapped_column(nullable=False)
    revoked: Mapped[bool] = mapped_column(nullable=False)
    __table_args__ = (
        UniqueConstraint("tenant_id", "create_ref"),
        UniqueConstraint("tenant_id", "issuer", "subject"),
        CheckConstraint(
            "revision > 0 AND identity_revision > 0 AND policy_revision > 0"
        ),
        CheckConstraint("kind IN ('USER','SERVICE')"),
        CheckConstraint("(issuer IS NULL) = (subject IS NULL)"),
    )


class RoleModel(SecurityBase):
    __tablename__ = "d_roles"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    role_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    create_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    revision: Mapped[int] = mapped_column(nullable=False)
    revoked: Mapped[bool] = mapped_column(nullable=False)
    __table_args__ = (
        UniqueConstraint("tenant_id", "create_ref"),
        CheckConstraint("revision > 0"),
    )


class PrincipalRoleModel(SecurityBase):
    __tablename__ = "d_principal_roles"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    principal_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    role_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "principal_id"],
            ["d_principals.tenant_id", "d_principals.principal_id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "role_id"], ["d_roles.tenant_id", "d_roles.role_id"]
        ),
    )


class GrantModel(SecurityBase):
    __tablename__ = "d_grants"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    grant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    role_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    principal_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "principal_id"],
            ["d_principals.tenant_id", "d_principals.principal_id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "role_id"], ["d_roles.tenant_id", "d_roles.role_id"]
        ),
    )


class RequestModel(SecurityBase):
    __tablename__ = "d_security_requests"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    operation: Mapped[str] = mapped_column(String(128), primary_key=True)
    idempotency_key: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True
    )
    canonical_target: Mapped[str] = mapped_column(String(256), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    receipt: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    audit_ref: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    __table_args__ = (
        CheckConstraint("state IN ('COMPLETED','UNKNOWN')"),
        CheckConstraint("(state = 'COMPLETED') = (audit_ref IS NOT NULL)"),
        ForeignKeyConstraint(
            ["tenant_id", "audit_ref"],
            ["d_audit_events.tenant_id", "d_audit_events.audit_ref"],
        ),
        Index(
            "d_request_target_state",
            "tenant_id",
            "operation",
            "canonical_target",
            "state",
        ),
    )


class AuditModel(SecurityBase):
    __tablename__ = "d_audit_events"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    event_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    audit_ref: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (UniqueConstraint("tenant_id", "audit_ref"),)


class ChangeModel(SecurityBase):
    __tablename__ = "d_change_records"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    change_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    record_ref: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    audit_ref: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        UniqueConstraint("tenant_id", "record_ref"),
        ForeignKeyConstraint(
            ["tenant_id", "audit_ref"],
            ["d_audit_events.tenant_id", "d_audit_events.audit_ref"],
        ),
    )
