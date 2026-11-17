"""Read-only fixture port and unwired future boundaries; no adapters or I/O."""

from collections.abc import Mapping
from typing import Literal, Protocol
from uuid import UUID

from .types import IdentityContext, ResolvedResource, ResourceRef, SyntheticSnapshot


class SyntheticPolicyPort(Protocol):
    def read_snapshot(
        self, principal_ref: UUID, resource_ref: ResourceRef
    ) -> SyntheticSnapshot:
        """DEV unit tests only. Return current values; never consume a permission."""
        ...


class IdentityPort(Protocol):
    def verify_identity(
        self, authentication_material: object, issuer_audience_policy_ref: str
    ) -> IdentityContext:
        """Future maintained verifier + tenant binding; OPEN-D-01, not wired."""
        ...


class ResourceOwnershipPort(Protocol):
    def resolve(
        self, tenant_id: UUID, resource_ref: ResourceRef
    ) -> ResolvedResource | None:
        """Future owning-module public port; never accept request owner claims."""
        ...


class ApprovalBindingPort(Protocol):
    def validate_binding(
        self, binding: Mapping[str, object]
    ) -> Literal["VALID", "INVALID", "UNAVAILABLE"]:
        """Future C-bound check; no issue/consume/claim operation exists in D."""
        ...


class SecretReferencePort(Protocol):
    def validate_reference(
        self, secret_ref: str, purpose: str, expected_revision: int
    ) -> Literal["VALID", "INVALID", "UNAVAILABLE"]:
        """Metadata only; OPEN-D-05. No plaintext resolution operation."""
        ...


class AuditTransactionPort(Protocol):
    def append_in_transaction(
        self, event: Mapping[str, object], transaction_ref: str
    ) -> str:
        """Future event.entity_id and current tenant bound to same local transaction."""
        ...


class ReleasePolicyPort(Protocol):
    def evaluate_release(
        self, manifest: Mapping[str, object]
    ) -> Literal["ALLOW", "DENY", "UNAVAILABLE"]:
        """Future field-label/purpose/redaction policy; never sends source values."""
        ...


class ChangeRecordPort(Protocol):
    def record_change(self, change: Mapping[str, object], transaction_ref: str) -> str:
        """Future append-only reference record; cannot approve or change controls."""
        ...
