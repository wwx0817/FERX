"""Module A (data) SQLAlchemy models.

Phase P1 / Milestone M1: persistent domain models.
NOTE: DDL / schema creation is exclusively managed by Alembic migrations;
no create_all() is permitted in module code.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class DataSourceRecord(Base):
    """Data source persistent record."""

    __tablename__ = "data_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # UUIDv4
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)
    connector_type: Mapped[str] = mapped_column(String(64), nullable=False)
    classification_type: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "source_name", name="uq_data_source_tenant_name"),
    )


class DataAssetRecord(Base):
    """Data asset metadata persistent record."""

    __tablename__ = "data_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # UUIDv4
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    lineage_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    classification_type: Mapped[str] = mapped_column(String(64), nullable=False)
    checksum_algorithm: Mapped[str] = mapped_column(String(32), nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    checksum_state: Mapped[str] = mapped_column(String(32), nullable=False)
    origin_reference: Mapped[str] = mapped_column(Text, nullable=False)
    origin_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    original_version: Mapped[str] = mapped_column(String(128), nullable=False)
    processed_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    parent_asset_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "source_id",
            "checksum_algorithm",
            "checksum",
            "origin_reference",
            "original_version",
            "processed_version",
            name="uq_data_asset_uniqueness_tuple",
        ),
    )


class IdempotencyRecord(Base):
    """Idempotency log record for write operations."""

    __tablename__ = "data_idempotency_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # UUIDv4
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    response_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "operation", "request_id", name="uq_idempotency_tenant_op_req"
        ),
    )
