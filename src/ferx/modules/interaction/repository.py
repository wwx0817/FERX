"""Module H (interaction) repository port and persistence interfaces.

Phase P1 / Milestone M1: repository abstraction and SQLAlchemy implementation.
NOTE: DDL / schema creation is exclusively managed by Alembic migrations;
no create_all() is permitted in module code.
"""

from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ferx.modules.interaction.models import (
    IdempotencyRecord,
    NotificationRecord,
)


class TransactionPort(Protocol):
    """Transaction port interface."""

    def commit(self) -> None: ...
    def rollback(self) -> None: ...


class InteractionRepositoryPort(Protocol):
    """Repository port interface for Module H persistence."""

    def save_notification(self, record: NotificationRecord) -> None: ...
    def get_notification(self, tenant_id: str, notification_id: str) -> NotificationRecord | None: ...
    def query_notifications(
        self,
        tenant_id: str,
        recipient_id: str | None,
        channel_type: str | None,
        notification_type: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[NotificationRecord], int]: ...
    def count_unread_notifications(self, tenant_id: str, recipient_id: str) -> int: ...

    def get_idempotency_record(
        self, tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None: ...
    def save_idempotency_record(self, record: IdempotencyRecord) -> None: ...


class SQLAlchemyInteractionRepository:
    """SQLAlchemy implementation of InteractionRepositoryPort.

    Does NOT execute DDL or create_all; expects schema provided by Alembic migrations.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def save_notification(self, record: NotificationRecord) -> None:
        self.session.add(record)

    def get_notification(self, tenant_id: str, notification_id: str) -> NotificationRecord | None:
        stmt = select(NotificationRecord).where(
            NotificationRecord.tenant_id == tenant_id,
            NotificationRecord.id == notification_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def query_notifications(
        self,
        tenant_id: str,
        recipient_id: str | None,
        channel_type: str | None,
        notification_type: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[NotificationRecord], int]:
        stmt = select(NotificationRecord).where(NotificationRecord.tenant_id == tenant_id)
        if recipient_id is not None:
            stmt = stmt.where(NotificationRecord.recipient_id == recipient_id)
        if channel_type is not None:
            stmt = stmt.where(NotificationRecord.channel_type == channel_type)
        if notification_type is not None:
            stmt = stmt.where(NotificationRecord.notification_type == notification_type)
        if status is not None:
            stmt = stmt.where(NotificationRecord.delivery_status == status)

        # Count query
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_count = self.session.execute(count_stmt).scalar_one() or 0

        # Paged items ordered by created_at descending
        paged_stmt = (
            stmt.order_by(NotificationRecord.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.session.execute(paged_stmt).scalars().all())

        return items, total_count

    def count_unread_notifications(self, tenant_id: str, recipient_id: str) -> int:
        stmt = (
            select(func.count())
            .select_from(NotificationRecord)
            .where(
                NotificationRecord.tenant_id == tenant_id,
                NotificationRecord.recipient_id == recipient_id,
                NotificationRecord.delivery_status == "DELIVERED",
            )
        )
        return self.session.execute(stmt).scalar_one() or 0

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
