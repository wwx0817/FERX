"""G-owned PostgreSQL model proposal; imports never create tables/connections."""

from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class ConfigurationBase(DeclarativeBase):
    pass


class ConfigModel(ConfigurationBase):
    __tablename__ = "g_configurations"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    config_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    module_id: Mapped[str] = mapped_column(String(1), nullable=False)
    config_key: Mapped[str] = mapped_column(String(128), nullable=False)
    revision: Mapped[int] = mapped_column(nullable=False)
    next_version_no: Mapped[int] = mapped_column(nullable=False)
    effective_version_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    __table_args__ = (
        UniqueConstraint("tenant_id", "module_id", "config_key"),
        CheckConstraint("revision > 0 AND next_version_no > 1"),
        ForeignKeyConstraint(
            ["tenant_id", "config_id", "effective_version_id"],
            ["g_versions.tenant_id", "g_versions.config_id", "g_versions.version_id"],
            use_alter=True,
            name="g_effective_same_config",
            deferrable=True,
            initially="DEFERRED",
        ),
    )


class VersionModel(ConfigurationBase):
    __tablename__ = "g_versions"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    config_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    version_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    version_no: Mapped[int] = mapped_column(nullable=False)
    schema_version: Mapped[str] = mapped_column(String(128), nullable=False)
    validator_version: Mapped[str] = mapped_column(String(128), nullable=False)
    reference: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    values_ref: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    values_revision: Mapped[int] = mapped_column(nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_version_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    rollback_from: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "config_id"],
            ["g_configurations.tenant_id", "g_configurations.config_id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "config_id", "parent_version_id"],
            ["g_versions.tenant_id", "g_versions.config_id", "g_versions.version_id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "config_id", "rollback_from"],
            ["g_versions.tenant_id", "g_versions.config_id", "g_versions.version_id"],
        ),
        UniqueConstraint("tenant_id", "config_id", "version_no"),
        CheckConstraint("version_no > 0 AND values_revision > 0"),
        Index(
            "g_unique_candidate_values",
            "tenant_id",
            "config_id",
            "schema_version",
            "values_ref",
            "values_revision",
            "payload_digest",
            unique=True,
            postgresql_where=rollback_from.is_(None),
        ),
    )


class StateModel(ConfigurationBase):
    __tablename__ = "g_module_states"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    module_id: Mapped[str] = mapped_column(String(1), primary_key=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    revision: Mapped[int] = mapped_column(nullable=False)
    manifest_version: Mapped[str] = mapped_column(String(128), nullable=False)
    __table_args__ = (
        CheckConstraint("revision > 0"),
        CheckConstraint("state IN (\x27ENABLED\x27,\x27DISABLED\x27)"),
    )


class RequestModel(ConfigurationBase):
    __tablename__ = "g_requests"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    operation: Mapped[str] = mapped_column(String(128), primary_key=True)
    request_key: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    target: Mapped[str] = mapped_column(String(256), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    # SQL NULL is required by the immutable UNKNOWN/PENDING ledger constraint.
    receipt: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(String(128))
    error_status: Mapped[int | None] = mapped_column()
    audit_ref: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    __table_args__ = (
        CheckConstraint(
            "state IN (\x27PENDING\x27,\x27COMMITTED\x27,\x27REJECTED\x27,\x27UNKNOWN\x27)"
        ),
        CheckConstraint(
            "(state = \x27COMMITTED\x27 AND receipt IS NOT NULL AND audit_ref IS NOT NULL) OR (state <> \x27COMMITTED\x27 AND receipt IS NULL AND audit_ref IS NULL)"
        ),
        CheckConstraint(
            "(state = 'REJECTED' AND error_code IS NOT NULL AND error_status IS NOT NULL AND error_status BETWEEN 400 AND 599) OR (state <> 'REJECTED' AND error_code IS NULL AND error_status IS NULL)"
        ),
        Index("g_unknown_target", "tenant_id", "target", "state"),
    )


class ActivationModel(ConfigurationBase):
    __tablename__ = "g_activation_history"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    config_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    version_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    audit_ref: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "config_id", "version_id"],
            ["g_versions.tenant_id", "g_versions.config_id", "g_versions.version_id"],
        ),
    )
