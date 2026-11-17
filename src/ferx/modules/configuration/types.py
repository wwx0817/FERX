"""G internal candidate contracts. No client-supplied identity or L value storage."""

import hashlib
import json
import math
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    StrictBool,
    model_validator,
)


def internal_id(value: object) -> UUID:
    if type(value) is str:
        parsed = UUID(value)
        if str(parsed) != value:
            raise ValueError("canonical UUID required")
        value = parsed
    if not isinstance(value, UUID) or value.version != 4:
        raise ValueError("UUIDv4 required")
    return value


def utc(value: object) -> datetime:
    if type(value) is str:
        if "T" not in value or not value.endswith(("Z", "+00:00")):
            raise ValueError("UTC timestamp required")
        value = datetime.fromisoformat(value)
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() != UTC.utcoffset(value)
    ):
        raise ValueError("UTC timestamp required")
    return value


def sequence(value: object) -> tuple[object, ...]:
    if not isinstance(value, (list, tuple)) or len(value) > 200:
        raise ValueError("bounded explicit list required")
    if len(value) != len(set(value)):
        raise ValueError("duplicate list items")
    return tuple(value)


class LimitExceeded(ValueError):
    pass


def bounded_json(value: object) -> object:
    pending = [(value, 0)]
    count = 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if depth > 16 or count > 16384:
            raise LimitExceeded("JSON bound exceeded")
        if type(item) is dict:
            if any(type(k) is not str or len(k) > 128 for k in item):
                raise ValueError("bounded string keys required")
            pending.extend((v, depth + 1) for v in item.values())
        elif type(item) is list:
            if len(item) > 1024:
                raise LimitExceeded("array bound exceeded")
            pending.extend((v, depth + 1) for v in item)
        elif type(item) not in (str, int, float, bool, type(None)):
            raise ValueError("strict JSON value required")
        elif type(item) is float and not math.isfinite(item):
            raise ValueError("finite numbers required")
        elif type(item) is str and len(item) > 1048576:
            raise LimitExceeded("string bound exceeded")
    if len(json.dumps(value, allow_nan=False, ensure_ascii=False).encode()) > 1048576:
        raise LimitExceeded("1MiB JSON bound exceeded")
    return value


type Id = Annotated[UUID, BeforeValidator(internal_id)]
type Revision = Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]
type Name = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=128, pattern=r"^[a-z][a-z0-9_.:-]*$"),
]
type Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
type Timestamp = Annotated[datetime, BeforeValidator(utc)]
type ModuleId = Literal["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L"]
type VersionTag = Annotated[
    str,
    Field(
        strict=True, min_length=1, max_length=128, pattern=r"^[a-z0-9][a-z0-9_.:+-]*$"
    ),
]
type Ids = Annotated[tuple[Id, ...], BeforeValidator(sequence)]
type Names = Annotated[tuple[Name, ...], BeforeValidator(sequence)]
type Modules = Annotated[tuple[ModuleId, ...], BeforeValidator(sequence)]
type Json = Annotated[JsonValue, BeforeValidator(bounded_json)]
type Operation = Literal[
    "get_schema",
    "validate_configuration",
    "stage_configuration",
    "read_configuration",
    "activate_configuration",
    "rollback_configuration",
    "describe_modules",
    "get_module_state",
    "set_module_state",
    "resolve_runtime_snapshot",
]
type Mutation = Literal[
    "stage_configuration",
    "activate_configuration",
    "rollback_configuration",
    "set_module_state",
]


class Value(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, revalidate_instances="always"
    )


class Credentials(Value):
    authentication_material: SecretStr = Field(min_length=1, max_length=8192)
    issuer_audience_policy_ref: Name
    scope_kind: Literal["TENANT", "PLATFORM"] = "TENANT"


class Context(Value):
    source_kind: Literal["SYNTHETIC_D_VERIFIED"]
    tenant_id: Id
    principal_id: Id
    principal_kind: Literal["USER", "SERVICE"]
    department_scope: Ids
    trace_id: Id
    correlation_id: Id
    identity_revision: Revision
    policy_revision: Revision
    verified_at: Timestamp
    expires_at: Timestamp
    revoked: StrictBool

    @model_validator(mode="after")
    def lifetime(self) -> "Context":
        if self.expires_at <= self.verified_at:
            raise ValueError("invalid context lifetime")
        return self


class Permit(Value):
    decision: Literal["ALLOW", "DENY", "UNAVAILABLE"]
    source_kind: Literal["SYNTHETIC_D_CURRENT_PERMISSION"]
    tenant_id: Id
    principal_id: Id
    operation: Operation
    target: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    payload_digest: Digest
    identity_revision: Revision
    policy_revision: Revision
    requested_fields: Names = ()
    approval_mode: Literal["REQUIRED", "NOT_REQUIRED", "UNKNOWN"]
    approval_reason_ref: Name | None = None


class ValuesRef(Value):
    values_ref: Id
    values_revision: Revision
    payload_digest: Digest


class ValuesSnapshot(Value):
    source_kind: Literal["SYNTHETIC_L_IMMUTABLE_VALUES", "SYNTHETIC_F_IMMUTABLE_VALUES"]
    tenant_id: Id
    module_id: ModuleId
    config_key: Name
    schema_version: VersionTag
    reference: ValuesRef
    values: Json
    current: StrictBool

    @model_validator(mode="after")
    def owner_source_binding(self) -> "ValuesSnapshot":
        if self.source_kind == "SYNTHETIC_F_IMMUTABLE_VALUES" and (
            self.module_id,
            self.config_key,
            self.schema_version,
        ) != ("F", "ops.signals", "f.ops.signals.m1-proposed"):
            raise ValueError("F values source binding mismatch")
        return self


def canonical_values_source(snapshot: ValuesSnapshot) -> ValuesSnapshot:
    """Label F-owned values accurately after the caller validates every binding.

    The fixed first F port used G's older L-only literal. Accept its exact
    F/ops.signals shape, retaining SYNTHETIC provenance and all original values,
    reference, tenant and current checks. This tag grants no runtime authority.
    """
    if (snapshot.module_id, snapshot.config_key, snapshot.schema_version) == (
        "F",
        "ops.signals",
        "f.ops.signals.m1-proposed",
    ):
        return snapshot.model_copy(
            update={"source_kind": "SYNTHETIC_F_IMMUTABLE_VALUES"}
        )
    return snapshot


class BoundValidation(Value):
    validation_scope: Literal["BOUND_L_SNAPSHOT", "BOUND_F_SNAPSHOT"]
    tenant_id: Id
    module_id: ModuleId
    config_key: Name
    schema_version: VersionTag
    contract_version: VersionTag
    validator_version: Literal["g.schema.subset.v1-proposed"]
    reference: ValuesRef
    payload_digest: Digest
    data_kind: Literal["SYNTHETIC"] = "SYNTHETIC"
    runtime_authorization: Literal[False] = False

    @model_validator(mode="after")
    def binding(self) -> "BoundValidation":
        if self.validation_scope == "BOUND_F_SNAPSHOT" and (
            self.module_id,
            self.config_key,
            self.schema_version,
        ) != ("F", "ops.signals", "f.ops.signals.m1-proposed"):
            raise ValueError("F validation scope binding mismatch")
        if self.payload_digest != self.reference.payload_digest:
            raise ValueError("validation digest binding mismatch")
        return self


class Schema(Value):
    module_id: ModuleId
    config_key: Name
    schema_version: VersionTag
    contract_version: VersionTag
    validator_version: Literal["g.schema.subset.v1-proposed"]
    document: Json
    nonsecret_fields: Names


class ModuleDefinition(Value):
    module_id: ModuleId
    manifest_version: VersionTag
    contract_version: VersionTag
    capability_state: Literal[
        "IMPLEMENTED_REAL", "IMPLEMENTED_SIMULATED", "CONTRACT_ONLY", "UNAVAILABLE"
    ]
    dependencies: Modules
    configuration_keys: Names
    graph_confirmed: StrictBool
    environment: Literal["DEV", "PROD"]


class Registry(Value):
    registry_version: VersionTag
    modules: tuple[ModuleDefinition, ...] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def unique(self) -> "Registry":
        if len({m.module_id for m in self.modules}) != len(self.modules):
            raise ValueError("duplicate registered module")
        return self


class Configuration(Value):
    tenant_id: Id
    config_id: Id
    module_id: ModuleId
    config_key: Name
    revision: Revision
    next_version_no: Revision
    effective_version_id: Id | None


class Version(Value):
    tenant_id: Id
    config_id: Id
    version_id: Id
    version_no: Revision
    schema_version: VersionTag
    validator_version: Literal["g.schema.subset.v1-proposed"]
    reference: ValuesRef
    parent_version_id: Id | None
    rollback_from: Id | None


class ModuleState(Value):
    tenant_id: Id
    module_id: ModuleId
    state: Literal["ENABLED", "DISABLED"]
    revision: Revision
    manifest_version: VersionTag


class Receipt(Value):
    request_key: Id
    operation: Mutation
    target: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    config_id: Id | None
    version_id: Id | None
    committed_revision: Revision
    audit_ref: Id
    durability: Literal["CONFIRMED"]
    data_kind: Literal["SYNTHETIC"] = "SYNTHETIC"
    runtime_authorization: Literal[False] = False


class RequestRecord(Value):
    tenant_id: Id
    operation: Mutation
    request_key: Id
    target: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    payload_digest: Digest
    state: Literal["PENDING", "COMMITTED", "REJECTED", "UNKNOWN"]
    receipt: Receipt | None
    error_code: (
        Annotated[
            str, Field(strict=True, min_length=1, max_length=128, pattern=r"^[A-Z_]+$")
        ]
        | None
    ) = None
    error_status: Annotated[int, Field(strict=True, ge=400, le=599)] | None = None

    @model_validator(mode="after")
    def binding(self) -> "RequestRecord":
        if (self.state == "COMMITTED") != (self.receipt is not None):
            raise ValueError("request receipt/state mismatch")
        if (self.state == "REJECTED") != (
            self.error_code is not None and self.error_status is not None
        ) or (
            self.state != "REJECTED"
            and (self.error_code is not None or self.error_status is not None)
        ):
            raise ValueError("rejection state/error binding mismatch")
        if self.receipt and (
            self.receipt.operation != self.operation
            or self.receipt.request_key != self.request_key
            or self.receipt.target != self.target
        ):
            raise ValueError("request receipt binding mismatch")
        return self


class AuditInput(Value):
    event_id: Id
    event_type: Literal["g.configuration.change", "g.module.state.change"]
    entity_id: Id | None
    trace_id: Id
    correlation_id: Id
    tenant_id: Id
    actor_id: Id
    operation: Mutation
    target: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    payload_digest: Digest
    before_revision: Revision | None
    after_revision: Revision
    identity_revision: Revision
    policy_revision: Revision
    approval_mode: Literal["REQUIRED", "NOT_REQUIRED"]
    approval_reason_ref: Name | None
    approval_evidence_ref: Id | None
    occurred_at: Timestamp


class ParticipantEvidence(Value):
    source_kind: Literal["SYNTHETIC_SAME_TRANSACTION"]
    transaction_id: Id
    tenant_id: Id
    principal_id: Id
    operation: Mutation
    target: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    payload_digest: Digest
    evidence_ref: Id
    confirmed: StrictBool


class Error(Value):
    operation: Operation
    code: Annotated[
        str, Field(strict=True, min_length=1, max_length=128, pattern=r"^[A-Z_]+$")
    ]
    status: Annotated[int, Field(strict=True, ge=400, le=599)]
    reason: str
    trace_id: Id
    dependency: Literal["D", "G", "L", "C"] | None = None
    field: Name | None = None
    retryable: StrictBool = False
    data_kind: Literal["NONE"] = "NONE"
    runtime_authorization: Literal[False] = False


class Result(Value):
    operation: Operation
    data: Json
    data_kind: Literal["SYNTHETIC"] = "SYNTHETIC"
    runtime_authorization: Literal[False] = False


def digest(value: object) -> str:
    bounded_json(value)
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def replaced[T: Value](value: T, **updates: object) -> T:
    return type(value).model_validate({**value.model_dump(), **updates})
