"""Server-injected G public composition proposals; no actual providers started."""

from contextlib import AbstractContextManager
from typing import Protocol
from uuid import UUID

from .types import (
    AuditInput,
    Configuration,
    Context,
    Credentials,
    ModuleState,
    Operation,
    ParticipantEvidence,
    Permit,
    Registry,
    RequestRecord,
    Schema,
    ValuesRef,
    ValuesSnapshot,
    Version,
)


class IdentityPort(Protocol):
    def verify(self, material: Credentials) -> Context: ...


class PermissionPort(Protocol):
    def authorize(
        self,
        context: Context,
        operation: Operation,
        target: str,
        payload_digest: str,
        fields: tuple[str, ...],
    ) -> Permit: ...


class CatalogPort(Protocol):
    def registry(self) -> Registry: ...
    def schema(
        self, module_id: str, config_key: str, version: str
    ) -> Schema | None: ...


class ValuesPort(Protocol):
    def read(
        self,
        context: Context,
        module_id: str,
        config_key: str,
        schema_version: str,
        reference: ValuesRef,
    ) -> ValuesSnapshot: ...


class Repository(Protocol):
    def lock(self, operation: str, key: UUID, target: str) -> None: ...
    def configuration(self, config_id: UUID) -> Configuration | None: ...
    def configuration_by_key(
        self, module_id: str, config_key: str
    ) -> Configuration | None: ...
    def save_configuration(self, record: Configuration) -> None: ...
    def version(self, config_id: UUID, version_id: UUID) -> Version | None: ...
    def append_version(self, record: Version) -> None: ...
    def existing_candidate(
        self, config_id: UUID, schema_version: str, reference: ValuesRef
    ) -> bool: ...
    def was_effective(self, config_id: UUID, version_id: UUID) -> bool: ...
    def append_activation(
        self, config_id: UUID, version_id: UUID, audit_ref: UUID
    ) -> None: ...
    def module_state(self, module_id: str) -> ModuleState | None: ...
    def save_module_state(self, record: ModuleState) -> None: ...
    def request(self, operation: str, key: UUID) -> RequestRecord | None: ...
    def unresolved(self, operation: str, target: str) -> bool: ...
    def append_request(self, record: RequestRecord) -> None: ...


class Transaction(Protocol):
    @property
    def tenant_id(self) -> UUID: ...
    @property
    def transaction_id(self) -> UUID: ...
    @property
    def repository(self) -> Repository: ...
    @property
    def participant_session(self) -> object: ...


class UnitOfWork(Protocol):
    def open(self, context: Context) -> AbstractContextManager[Transaction]: ...


class AuditParticipant(Protocol):
    def append(
        self, transaction: Transaction, event: AuditInput
    ) -> ParticipantEvidence: ...


class ApprovalParticipant(Protocol):
    def claim(
        self, transaction: Transaction, context: Context, permit: Permit, key: UUID
    ) -> ParticipantEvidence: ...


class CommitUnknown(Exception):
    """Original request key is the recovery key; never blind-retry a new key."""


class DependencyUnavailable(Exception):
    pass
