"""Module H: interaction, messaging, and workbench aggregation.

Phase P1 / Milestone M1: application services and repository abstractions.
"""

from ferx.modules.interaction.models import IdempotencyRecord, NotificationRecord
from ferx.modules.interaction.repository import (
    InteractionRepositoryPort,
    SQLAlchemyInteractionRepository,
    TransactionPort,
)
from ferx.modules.interaction.service import (
    InteractionModuleService,
    KnownRecipientRecord,
    KnownRoleRecord,
)
from ferx.modules.interaction.types import (
    ChannelAvailability,
    ChannelType,
    DeliveryStatus,
    ErrorCode,
    ErrorEnvelope,
    NotificationType,
    QueryStatus,
    ResultKind,
    TrustedContext,
)

__all__ = [
    "ChannelAvailability",
    "ChannelType",
    "DeliveryStatus",
    "ErrorCode",
    "ErrorEnvelope",
    "IdempotencyRecord",
    "InteractionModuleService",
    "InteractionRepositoryPort",
    "KnownRecipientRecord",
    "KnownRoleRecord",
    "NotificationRecord",
    "NotificationType",
    "QueryStatus",
    "ResultKind",
    "SQLAlchemyInteractionRepository",
    "TransactionPort",
    "TrustedContext",
]
