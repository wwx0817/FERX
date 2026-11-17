"""Module I (semantics) repository port and persistence interfaces.

Phase P1 / Milestone M1: repository abstraction and SQLAlchemy implementation.
NOTE: DDL / schema creation is exclusively managed by Alembic migrations;
no create_all() is permitted in module code.
"""

from typing import Protocol

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ferx.modules.semantics.models import (
    StandardDefinitionRecord,
    TermMappingRecord,
)


class TransactionPort(Protocol):
    """Transaction port interface."""

    def commit(self) -> None: ...
    def rollback(self) -> None: ...


class SemanticsRepositoryPort(Protocol):
    """Repository port interface for Module I persistence."""

    def get_term_translation(
        self, tenant_id: str | None, domain: str, target_standard: str, source_term: str
    ) -> TermMappingRecord | None: ...

    def get_standard_definition(
        self, standard_name: str, version: str | None
    ) -> StandardDefinitionRecord | None: ...

    def list_supported_standards(
        self, domain: str | None
    ) -> list[StandardDefinitionRecord]: ...

    def save_term_mapping(self, record: TermMappingRecord) -> None: ...
    def save_standard_definition(self, record: StandardDefinitionRecord) -> None: ...


class SQLAlchemySemanticsRepository:
    """SQLAlchemy implementation of SemanticsRepositoryPort.

    Does NOT execute DDL or create_all; expects schema provided by Alembic migrations.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_term_translation(
        self, tenant_id: str | None, domain: str, target_standard: str, source_term: str
    ) -> TermMappingRecord | None:
        # Matches either tenant-specific override or public entry (tenant_id IS NULL)
        stmt = (
            select(TermMappingRecord)
            .where(
                TermMappingRecord.domain == domain,
                TermMappingRecord.target_standard == target_standard,
                TermMappingRecord.source_term == source_term,
                or_(
                    TermMappingRecord.tenant_id == tenant_id,
                    TermMappingRecord.tenant_id.is_(None),
                ),
            )
            .order_by(TermMappingRecord.tenant_id.desc().nullslast())
        )
        return self.session.execute(stmt).scalars().first()

    def get_standard_definition(
        self, standard_name: str, version: str | None
    ) -> StandardDefinitionRecord | None:
        stmt = select(StandardDefinitionRecord).where(
            StandardDefinitionRecord.standard_name == standard_name
        )
        if version is not None:
            stmt = stmt.where(StandardDefinitionRecord.version == version)
        return self.session.execute(stmt).scalars().first()

    def list_supported_standards(
        self, domain: str | None
    ) -> list[StandardDefinitionRecord]:
        stmt = select(StandardDefinitionRecord)
        if domain is not None:
            stmt = stmt.where(StandardDefinitionRecord.domain == domain)
        return list(self.session.execute(stmt).scalars().all())

    def save_term_mapping(self, record: TermMappingRecord) -> None:
        self.session.add(record)

    def save_standard_definition(self, record: StandardDefinitionRecord) -> None:
        self.session.add(record)
