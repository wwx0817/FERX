"""Module A (data) type definitions and data models.

Phase P1 / Milestone M1 slice S1: non-persistent independent slice.
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ErrorCode(StrEnum):
    VALIDATION_FAILED = "VALIDATION_FAILED"
    RESOURCE_LIMIT_EXCEEDED = "RESOURCE_LIMIT_EXCEEDED"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    RESOURCE_NOT_VISIBLE = "RESOURCE_NOT_VISIBLE"
    MODULE_DISABLED = "MODULE_DISABLED"
    CONFIG_MISSING = "CONFIG_MISSING"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    CAPABILITY_UNAVAILABLE = "CAPABILITY_UNAVAILABLE"
    SOURCE_ERROR = "SOURCE_ERROR"
    TIMEOUT = "TIMEOUT"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    DUPLICATE_SOURCE = "DUPLICATE_SOURCE"
    DUPLICATE_ASSET = "DUPLICATE_ASSET"
    AUDIT_UNAVAILABLE = "AUDIT_UNAVAILABLE"
    RESULT_UNKNOWN = "RESULT_UNKNOWN"
    SNAPSHOT_INCONSISTENT = "SNAPSHOT_INCONSISTENT"
    MANIFEST_INCOMPLETE = "MANIFEST_INCOMPLETE"


class ClassificationType(StrEnum):
    PUBLIC_REFERENCE = "PUBLIC_REFERENCE"
    SYNTHETIC = "SYNTHETIC"
    ENTERPRISE_PRIVATE = "ENTERPRISE_PRIVATE"


class ChecksumAlgorithm(StrEnum):
    SHA256 = "sha256"


class ChecksumState(StrEnum):
    DECLARED_UNVERIFIED = "DECLARED_UNVERIFIED"


class FetchStatus(StrEnum):
    FOUND = "FOUND"
    NO_RECORD = "NO_RECORD"
    NOT_CONNECTED = "NOT_CONNECTED"


class SearchStatus(StrEnum):
    FOUND = "FOUND"
    NO_RECORD = "NO_RECORD"


class ScopeKind(StrEnum):
    ENTERPRISE = "ENTERPRISE"
    PLATFORM = "PLATFORM"


class AssetClass(StrEnum):
    DATA_SOURCE = "DATA_SOURCE"
    ASSET_METADATA = "ASSET_METADATA"
    LINEAGE = "LINEAGE"
    KNOWLEDGE_INDEX_META = "KNOWLEDGE_INDEX_META"


class ResultKind(StrEnum):
    CREATED = "CREATED"
    REPLAYED = "REPLAYED"


class ErrorEnvelope(BaseModel):
    """Canonical error envelope for Module A, aligned with D/E contracts.

    Per contract.json shared_semantics.error_envelope:
    reason is strictly restricted to VALIDATION_FAILED, CAPABILITY_UNAVAILABLE, DEPENDENCY_UNAVAILABLE.
    """

    model_config = ConfigDict(extra="forbid")

    code: ErrorCode
    reason: str | None = None
    dependency: str | None = None
    field: str | None = None
    trace_id: str
    retryable: bool

    @model_validator(mode="after")
    def enforce_canonical_reason_constraint(self) -> "ErrorEnvelope":
        allowed_reason_codes = {
            ErrorCode.VALIDATION_FAILED,
            ErrorCode.CAPABILITY_UNAVAILABLE,
            ErrorCode.DEPENDENCY_UNAVAILABLE,
        }
        if self.code not in allowed_reason_codes:
            self.reason = None
        return self


def make_error_envelope(
    code: ErrorCode,
    trace_id: str,
    reason: str | None = None,
    dependency: str | None = None,
    field: str | None = None,
    retryable: bool = False,
) -> ErrorEnvelope:
    """Helper to construct an ErrorEnvelope respecting contract reason restrictions."""
    allowed_reason_codes = {
        ErrorCode.VALIDATION_FAILED,
        ErrorCode.CAPABILITY_UNAVAILABLE,
        ErrorCode.DEPENDENCY_UNAVAILABLE,
    }
    actual_reason = reason if code in allowed_reason_codes else None
    return ErrorEnvelope(
        code=code,
        reason=actual_reason,
        dependency=dependency,
        field=field,
        trace_id=trace_id,
        retryable=retryable,
    )


class TrustedContext(BaseModel):
    """Server-side verified identity and authorization context from Module D."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    principal_id: str
    roles: list[str] = Field(default_factory=list)
    is_platform_admin: bool = False
    platform_scope_ref: str | None = None


class RegisterSourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    enterprise_id: str
    source_name: str
    connector_type: str
    classification_type: str


class RegisterSourceOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_kind: ResultKind
    source_id: str
    revision: int


class AssetMetadataInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin_reference: str
    origin_time: str
    original_version: str
    processed_version: str | None
    checksum: str
    checksum_algorithm: str
    parent_asset_id: str | None


class ImportAssetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    enterprise_id: str
    source_id: str
    classification_claim: str | None = None
    asset_metadata: AssetMetadataInput


class ImportAssetOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_kind: ResultKind
    asset_id: str
    lineage_id: str
    classification_type: str
    checksum_state: ChecksumState
    revision: int


class FetchDataInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    source_id: str
    query: dict[str, Any]


class FetchDataOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: FetchStatus
    data: dict[str, Any] | None = None
    lineage_id: str | None = None
    revision: int | None = None


class SearchKnowledgeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    query_text: str


class SearchKnowledgeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: SearchStatus
    results: list[dict[str, Any]]


class PrepareBackupManifestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_kind: ScopeKind
    enterprise_id: str | None = None


class BackupScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_kind: ScopeKind
    scope_id: str


class BackupSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    snapshot_source: str
    snapshot_time: str
    config_revision_ref: str


class BackupEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_ref: str
    asset_class: AssetClass
    scope_kind: ScopeKind
    scope_id: str
    revision: int
    checksum: str
    checksum_algorithm: str
    location_ref: str
    rebuildable: bool


class PrepareBackupManifestOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manifest_id: str
    scope: BackupScope
    snapshot: BackupSnapshot
    entries: list[BackupEntry]
