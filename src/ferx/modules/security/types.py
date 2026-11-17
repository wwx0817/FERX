"""S1 value schemas. Parsing a context never authenticates its owner."""

import re
from datetime import datetime, timedelta
from typing import Annotated, Literal, cast
from uuid import UUID

from pydantic import (
    UUID4,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)


def _uuid(value: object) -> UUID:
    if isinstance(value, UUID):
        return value
    if type(value) is str:
        return UUID(value)
    raise ValueError("UUIDv4 required")


def _utc(value: object) -> datetime:
    if type(value) is str:
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("UTC timestamp required")
    return value


def _tuple(value: object) -> tuple[object, ...]:
    if type(value) not in (list, tuple):
        raise ValueError("explicit sequence required")
    items = tuple(cast(list[object] | tuple[object, ...], value))
    if len(items) > 200:
        raise ValueError("sequence exceeds 200 items")
    return items


type InternalId = Annotated[UUID4, BeforeValidator(_uuid)]
type UtcTime = Annotated[datetime, BeforeValidator(_utc)]
type Revision = Annotated[int, Field(strict=True, gt=0)]
type Symbol = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        max_length=128,
        pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$",
    ),
]
type Fields = Annotated[
    tuple[Symbol, ...], BeforeValidator(_tuple), Field(min_length=1, max_length=200)
]
type Ids = Annotated[tuple[InternalId, ...], BeforeValidator(_tuple)]
type ErrorCode = Literal[
    "UNAUTHENTICATED",
    "IDENTITY_INVALID",
    "PERMISSION_DENIED",
    "RESOURCE_NOT_VISIBLE",
    "IDEMPOTENCY_CONFLICT",
    "REVISION_CONFLICT",
    "VALIDATION_FAILED",
    "CAPABILITY_UNAVAILABLE",
    "PRECONDITION_REQUIRED",
    "RESOURCE_LIMIT_EXCEEDED",
    "DEPENDENCY_UNAVAILABLE",
    "AUDIT_UNAVAILABLE",
]


class ValueModel(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        frozen=True,
        validate_default=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )

    @field_validator("*", mode="after")
    @classmethod
    def unique_sequences(cls, value: object) -> object:
        if (
            isinstance(value, tuple)
            and all(isinstance(v, (str, UUID)) for v in value)
            and len(value) != len(set(value))
        ):
            raise ValueError("duplicate scope entries")
        return value


class ResourceRef(ValueModel):
    object_type: Symbol
    object_id: InternalId


class AuthorizationRequest(ValueModel):
    principal_ref: InternalId
    resource_ref: ResourceRef
    action: Symbol
    requested_fields: Fields
    expected_identity_revision: Revision | None = None
    expected_policy_revision: Revision | None = None
    expected_resource_revision: Revision | None = None


class IdentityContext(ValueModel):
    trace_id: InternalId
    tenant_id: InternalId
    principal_id: InternalId
    principal_kind: Literal["USER", "SERVICE"]
    department_scope: Ids
    verified_at: UtcTime
    expires_at: UtcTime
    identity_revision: Revision
    policy_revision: Revision
    revoked: StrictBool

    @model_validator(mode="after")
    def valid_interval(self) -> "IdentityContext":
        if self.verified_at >= self.expires_at:
            raise ValueError("empty identity interval")
        return self


class ResolvedResource(ValueModel):
    resource_ref: ResourceRef
    owner_tenant_id: InternalId
    owner_department_id: InternalId | None
    resource_revision: Revision
    visible: StrictBool
    visible_fields: Annotated[tuple[Symbol, ...], BeforeValidator(_tuple)]


class ActionDefinition(ValueModel):
    object_type: Symbol
    action: Symbol
    effect: Literal["READ", "MUTATE"]
    fields: Fields


class ExactGrant(ValueModel):
    principal_id: InternalId
    vocabulary_revision: Revision
    tenant_id: InternalId
    department_id: InternalId | None
    resource_ref: ResourceRef
    action: Symbol
    fields: Fields
    identity_revision: Revision
    policy_revision: Revision
    resource_revision: Revision


class SyntheticSnapshot(ValueModel):
    data_kind: Literal["SYNTHETIC"]
    fixture_id: Annotated[
        str,
        Field(
            strict=True,
            min_length=11,
            max_length=128,
            pattern=r"^SYNTHETIC_[A-Za-z0-9_]+$",
        ),
    ]
    identity: IdentityContext
    current_identity_revision: Revision
    current_policy_revision: Revision
    resource: ResolvedResource | None
    vocabulary_revision: Revision
    actions: Annotated[tuple[ActionDefinition, ...], BeforeValidator(_tuple)]
    grants: Annotated[tuple[ExactGrant, ...], BeforeValidator(_tuple)]

    @model_validator(mode="after")
    def unique_actions(self) -> "SyntheticSnapshot":
        keys = [(a.object_type, a.action) for a in self.actions]
        if len(keys) != len(set(keys)):
            raise ValueError("ambiguous action vocabulary")
        return self


ERROR_STATUS: dict[ErrorCode, int] = {
    "UNAUTHENTICATED": 401,
    "IDENTITY_INVALID": 401,
    "PERMISSION_DENIED": 403,
    "RESOURCE_NOT_VISIBLE": 404,
    "IDEMPOTENCY_CONFLICT": 409,
    "REVISION_CONFLICT": 412,
    "VALIDATION_FAILED": 422,
    "CAPABILITY_UNAVAILABLE": 422,
    "PRECONDITION_REQUIRED": 428,
    "RESOURCE_LIMIT_EXCEEDED": 429,
    "DEPENDENCY_UNAVAILABLE": 503,
    "AUDIT_UNAVAILABLE": 503,
}


class SecurityFailure(ValueModel):
    code: ErrorCode
    trace_id: InternalId
    retryable: Literal[False] = False

    def problem(self) -> dict[str, object]:
        # No request values, provider exceptions, IDs, secrets or field names.
        title = (
            "Resource unavailable"
            if self.code == "RESOURCE_NOT_VISIBLE"
            else "Request rejected"
        )
        return {
            "type": "urn:ferx:problem:" + self.code.lower().replace("_", "-"),
            "title": title,
            "status": ERROR_STATUS[self.code],
            "detail": title,
            "code": self.code,
            "trace_id": str(self.trace_id),
            "retryable": False,
        }


class AuthorizationDecision(ValueModel):
    decision: Literal["ALLOW", "DENY", "UNAVAILABLE"]
    data_kind: Literal["SYNTHETIC", "NONE"]
    runtime_authorization: Literal[False] = False
    trace_id: InternalId
    error: SecurityFailure | None = None
    allowed_fields: Annotated[tuple[Symbol, ...], BeforeValidator(_tuple)] = ()
    identity_revision: Revision | None = None
    policy_revision: Revision | None = None
    resource_revision: Revision | None = None
    vocabulary_revision: Revision | None = None

    @model_validator(mode="after")
    def consistent_outcome(self) -> "AuthorizationDecision":
        if self.decision == "ALLOW":
            if self.data_kind != "SYNTHETIC" or self.error or not self.allowed_fields:
                raise ValueError("only exact synthetic rule success is available")
            if any(
                v is None
                for v in (
                    self.identity_revision,
                    self.policy_revision,
                    self.resource_revision,
                    self.vocabulary_revision,
                )
            ):
                raise ValueError("success requires version binding")
        else:
            if self.error is None or self.allowed_fields:
                raise ValueError("failure cannot grant fields")
            if any(
                v is not None
                for v in (
                    self.identity_revision,
                    self.policy_revision,
                    self.resource_revision,
                    self.vocabulary_revision,
                )
            ):
                raise ValueError("failure cannot disclose provider versions")
            unavailable = self.error.code in (
                "DEPENDENCY_UNAVAILABLE",
                "CAPABILITY_UNAVAILABLE",
                "AUDIT_UNAVAILABLE",
            )
            if (self.decision == "UNAVAILABLE") != unavailable:
                raise ValueError("error and decision disagree")
        return self


class MutationPrecondition(ValueModel):
    mutation: Literal["CREATE", "PATCH", "REVOKE"]
    idempotency_key: InternalId
    create_ref: (
        Annotated[str, Field(strict=True, min_length=1, max_length=128)] | None
    ) = None
    target_id: InternalId | None = None
    expected_revision: Revision | None = None

    @model_validator(mode="after")
    def target_shape(self) -> "MutationPrecondition":
        if self.mutation == "CREATE":
            if (
                self.create_ref is None
                or self.target_id is not None
                or self.expected_revision is not None
            ):
                raise ValueError(
                    "CREATE requires logical target and no existing revision/ID"
                )
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", self.create_ref):
                raise ValueError("invalid logical target reference")
        elif self.target_id is None or self.create_ref is not None:
            raise ValueError("PATCH/REVOKE require existing ID, not create_ref")
        return self
