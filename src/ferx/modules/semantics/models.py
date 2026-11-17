"""Module I (semantics) SQLAlchemy domain models.

Phase P1 / Milestone M1: term mapping records and standard definitions.
NOTE: DDL / schema creation is exclusively managed by Alembic migrations;
no create_all() is permitted in module code.
"""

from typing import Any

from sqlalchemy import JSON, Boolean, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TermMappingRecord(Base):
    """Term mapping dictionary record."""

    __tablename__ = "i_semantic_mappings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source_term: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    target_term: Mapped[str] = mapped_column(String(256), nullable=False)
    domain: Mapped[str] = mapped_column(String(64), nullable=False)
    target_standard: Mapped[str] = mapped_column(String(64), nullable=False)
    standard_version: Mapped[str] = mapped_column(String(64), default="0.1.0-example-draft", nullable=False)
    confidence_tag: Mapped[str] = mapped_column(String(32), default="HIGH", nullable=False)
    is_example: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class StandardDefinitionRecord(Base):
    """Industry standard specification mapping record."""

    __tablename__ = "i_standard_definitions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    standard_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(64), default="0.1.0-example-draft", nullable=False)
    domain: Mapped[str] = mapped_column(String(64), nullable=False)
    is_draft: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    mapping_entries: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
