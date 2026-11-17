"""Module A (data) repository port and persistence interfaces.

Phase P1 / Milestone M1: repository abstraction and SQLAlchemy implementation.
NOTE: DDL / schema creation is exclusively managed by Alembic migrations;
no create_all() is permitted in module code.
"""

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from ferx.modules.data.models import (
    DataAssetRecord,
    DataSourceRecord,
    IdempotencyRecord,
)


class TransactionPort(Protocol):
    """Transaction port interface."""

    def commit(self) -> None: ...
    def rollback(self) -> None: ...


class DataRepositoryPort(Protocol):
    """Repository port interface for Module A persistence."""

    def get_source(self, tenant_id: str, source_id: str) -> DataSourceRecord | None: ...
    def get_source_by_name(
        self, tenant_id: str, source_name: str
    ) -> DataSourceRecord | None: ...
    def save_source(self, record: DataSourceRecord) -> None: ...

    def get_asset(self, tenant_id: str, asset_id: str) -> DataAssetRecord | None: ...
    def find_asset_by_uniqueness(
        self,
        tenant_id: str,
        source_id: str,
        checksum_algorithm: str,
        checksum: str,
        origin_reference: str,
        original_version: str,
        processed_version: str | None,
    ) -> DataAssetRecord | None: ...
    def save_asset(self, record: DataAssetRecord) -> None: ...

    def get_idempotency_record(
        self, tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None: ...
    def save_idempotency_record(self, record: IdempotencyRecord) -> None: ...


class SQLAlchemyDataRepository:
    """SQLAlchemy implementation of DataRepositoryPort.

    Does NOT execute DDL or create_all; expects schema provided by Alembic migrations.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_source(self, tenant_id: str, source_id: str) -> DataSourceRecord | None:
        stmt = select(DataSourceRecord).where(
            DataSourceRecord.tenant_id == tenant_id,
            DataSourceRecord.id == source_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_source_by_name(
        self, tenant_id: str, source_name: str
    ) -> DataSourceRecord | None:
        stmt = select(DataSourceRecord).where(
            DataSourceRecord.tenant_id == tenant_id,
            DataSourceRecord.source_name == source_name,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def save_source(self, record: DataSourceRecord) -> None:
        self.session.add(record)

    def get_asset(self, tenant_id: str, asset_id: str) -> DataAssetRecord | None:
        stmt = select(DataAssetRecord).where(
            DataAssetRecord.tenant_id == tenant_id,
            DataAssetRecord.id == asset_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def find_asset_by_uniqueness(
        self,
        tenant_id: str,
        source_id: str,
        checksum_algorithm: str,
        checksum: str,
        origin_reference: str,
        original_version: str,
        processed_version: str | None,
    ) -> DataAssetRecord | None:
        stmt = select(DataAssetRecord).where(
            DataAssetRecord.tenant_id == tenant_id,
            DataAssetRecord.source_id == source_id,
            DataAssetRecord.checksum_algorithm == checksum_algorithm,
            DataAssetRecord.checksum == checksum,
            DataAssetRecord.origin_reference == origin_reference,
            DataAssetRecord.original_version == original_version,
            DataAssetRecord.processed_version == processed_version,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def save_asset(self, record: DataAssetRecord) -> None:
        self.session.add(record)

    def get_idempotency_record(
        self, tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None:
        stmt = select(IdempotencyRecord).where(
            IdempotencyRecord.tenant_id == tenant_id,
            IdempotencyRecord.operation == operation,
            IdempotencyRecord.request_id == request_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def save_idempotency_record(self, record: IdempotencyRecord) -> None:
        self.session.add(record)
