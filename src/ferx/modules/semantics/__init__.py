"""Module I: semantics, term mapping, and industry standard compliance.

Phase P1 / Milestone M1: term translation and standard compliance services.
"""

from ferx.modules.semantics.models import (
    StandardDefinitionRecord,
    TermMappingRecord,
)
from ferx.modules.semantics.repository import (
    SemanticsRepositoryPort,
    SQLAlchemySemanticsRepository,
    TransactionPort,
)
from ferx.modules.semantics.service import SemanticsModuleService
from ferx.modules.semantics.types import (
    DomainType,
    ErrorCode,
    ErrorEnvelope,
    QueryStatus,
    TrustedContext,
)

__all__ = [
    "DomainType",
    "ErrorCode",
    "ErrorEnvelope",
    "QueryStatus",
    "SQLAlchemySemanticsRepository",
    "SemanticsModuleService",
    "SemanticsRepositoryPort",
    "StandardDefinitionRecord",
    "TermMappingRecord",
    "TransactionPort",
    "TrustedContext",
]
