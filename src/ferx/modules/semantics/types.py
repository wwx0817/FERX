"""Module I (semantics) domain types, enums, and request/response models.

Phase P1 / Milestone M1: term translation, industry standard mapping,
semantic compliance verification, and supported standards listing.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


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
    TIMEOUT = "TIMEOUT"


class DomainType(StrEnum):
    SMT = "SMT"
    PCB = "PCB"
    SEMICONDUCTOR = "SEMICONDUCTOR"
    GENERAL_MANUFACTURING = "GENERAL_MANUFACTURING"


class QueryStatus(StrEnum):
    FOUND = "FOUND"
    NO_RECORD = "NO_RECORD"
    COMPLETED = "COMPLETED"
    AMBIGUOUS = "AMBIGUOUS"


class IssueSeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class TrustedContext(BaseModel):
    """Server-side verified security context provided by Module D."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    principal_id: str
    roles: list[str] = Field(default_factory=list)
    is_platform_admin: bool = False
    platform_scope_ref: str | None = None


class ErrorEnvelope(BaseModel):
    """Standardized error envelope across FERX modules."""

    model_config = ConfigDict(extra="forbid")

    code: ErrorCode
    reason: str | None = None
    dependency: str | None = None
    field: str | None = None
    trace_id: str
    retryable: bool = False


def make_error_envelope(
    code: ErrorCode,
    trace_id: str,
    reason: str | None = None,
    dependency: str | None = None,
    field: str | None = None,
    retryable: bool = False,
) -> ErrorEnvelope:
    return ErrorEnvelope(
        code=code,
        reason=reason,
        dependency=dependency,
        field=field,
        trace_id=trace_id,
        retryable=retryable,
    )


# --- translate_term models ---


class TermTranslation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_term: str
    target_term: str
    target_standard: str
    standard_version: str
    confidence_tag: str
    is_example: bool = True
    is_ambiguous: bool = False
    candidates: list[str] = Field(default_factory=list)
    pending_manual_review: bool = False


class TranslateTermInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    source_term: str
    domain: DomainType
    target_standard: str
    standard_version: str | None = None


class TranslateTermOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: QueryStatus
    translation: TermTranslation | None = None
    candidates: list[str] = Field(default_factory=list)
    pending_manual_review: bool = False


# --- get_standard_mapping models ---


class MappingEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str
    standard_term: str
    data_type: str
    description: str | None = None


class StandardMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    standard_name: str
    version: str
    domain: str
    is_draft: bool = True
    mapping_entries: list[MappingEntry] = Field(default_factory=list)


class GetStandardMappingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    standard_name: str
    version: str | None = None


class GetStandardMappingOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: QueryStatus
    standard: StandardMapping | None = None


# --- validate_semantic_compliance models ---


class FieldDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str
    data_type: str
    description: str | None = None


class ComplianceIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str
    severity: IssueSeverity
    message: str


class ComplianceReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_standard: str
    is_example: bool = True
    is_draft: bool = True
    rule_version: str = "0.1.0-example-draft"
    scope_note: str = (
        "Research prototype example draft rules; not formal legal or industry certification."
    )
    is_compliant: bool
    total_checked: int
    issues: list[ComplianceIssue] = Field(default_factory=list)


class ValidateSemanticComplianceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    target_standard: str
    fields_payload: list[FieldDefinition]


class ValidateSemanticComplianceOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: QueryStatus
    report: ComplianceReport


# --- list_supported_standards models ---


class StandardInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    standard_name: str
    version: str
    domain: str
    status_note: str
    is_example: bool = True


class ListSupportedStandardsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    domain: DomainType | None = None


class ListSupportedStandardsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    standards: list[StandardInfo] = Field(default_factory=list)
