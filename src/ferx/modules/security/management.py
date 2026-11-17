"""Typed D-owned records and canonical requests; never a C authorization ledger."""

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, StrictBool, TypeAdapter, model_validator

from .identity import AuthenticationRequest
from .types import (
    ExactGrant,
    IdentityContext,
    Ids,
    InternalId,
    MutationPrecondition,
    Revision,
    Symbol,
    UtcTime,
    ValueModel,
    _tuple,
)

type Reference = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=128, pattern=r"^[a-z][a-z0-9_.:-]*$"),
]
type Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
type Grants = Annotated[tuple[ExactGrant, ...], BeforeValidator(_tuple)]


class PrincipalRecord(ValueModel):
    tenant_id: InternalId
    principal_id: InternalId
    create_ref: Reference
    principal_kind: Literal["USER", "SERVICE"]
    issuer: Annotated[str, Field(strict=True, min_length=1, max_length=256)] | None = (
        None
    )
    subject: Annotated[str, Field(strict=True, min_length=1, max_length=128)] | None = (
        None
    )
    department_scope: Ids = ()
    role_ids: Ids = ()
    revision: Revision
    identity_revision: Revision
    policy_revision: Revision
    revoked: StrictBool

    @model_validator(mode="after")
    def identity_pair(self) -> "PrincipalRecord":
        if (self.issuer is None) != (self.subject is None):
            raise ValueError("issuer and subject must be supplied together")
        return self


class RoleRecord(ValueModel):
    tenant_id: InternalId
    role_id: InternalId
    create_ref: Reference
    revision: Revision
    revoked: StrictBool
    grants: Grants = ()

    @model_validator(mode="after")
    def exact_tenant(self) -> "RoleRecord":
        if any(g.tenant_id != self.tenant_id for g in self.grants):
            raise ValueError("role grant tenant mismatch")
        serialized = [g.model_dump_json() for g in self.grants]
        if len(serialized) != len(set(serialized)):
            raise ValueError("duplicate role grant")
        return self


class PrincipalPatch(ValueModel):
    principal_kind: Literal["USER", "SERVICE"] | None = None
    issuer: Annotated[str, Field(strict=True, min_length=1, max_length=256)] | None = (
        None
    )
    subject: Annotated[str, Field(strict=True, min_length=1, max_length=128)] | None = (
        None
    )
    department_scope: Ids | None = None
    role_ids: Ids | None = None

    @model_validator(mode="after")
    def binding_pair(self) -> "PrincipalPatch":
        if ("issuer" in self.model_fields_set) != ("subject" in self.model_fields_set):
            raise ValueError("identity binding patch must include issuer and subject")
        if (self.issuer is None) != (self.subject is None):
            raise ValueError("identity binding must be complete")
        return self


class ManagementCommand(ValueModel):
    operation: Literal["revise_security_principal", "revise_role_grants"]
    intent: MutationPrecondition
    change_ref: Reference
    patch: PrincipalPatch | None = None
    grants: Grants | None = None

    @model_validator(mode="after")
    def operation_shape(self) -> "ManagementCommand":
        mutation = self.intent.mutation
        if mutation == "CREATE":
            TypeAdapter[str](Reference).validate_python(self.intent.create_ref)
        if self.operation == "revise_security_principal":
            if self.grants is not None or (mutation != "REVOKE" and self.patch is None):
                raise ValueError("principal mutation requires only a typed patch")
            if mutation == "CREATE" and (
                self.patch is None or self.patch.principal_kind is None
            ):
                raise ValueError("principal CREATE requires kind")
            if (
                mutation == "PATCH"
                and self.patch is not None
                and self.patch.principal_kind is not None
            ):
                raise ValueError("principal kind is immutable")
        elif self.patch is not None or (mutation != "REVOKE" and self.grants is None):
            raise ValueError("role mutation requires only exact grants")
        if mutation == "REVOKE" and (self.patch is not None or self.grants is not None):
            raise ValueError("REVOKE has no change fields")
        if self.patch is not None:
            for field in ["principal_kind", "department_scope", "role_ids"]:
                if (
                    field in self.patch.model_fields_set
                    and getattr(self.patch, field) is None
                ):
                    raise ValueError("explicit null scope/kind is not allowed")
            if mutation == "PATCH" and not self.patch.model_fields_set:
                raise ValueError("empty PATCH")
        return self


class ManagementRequest(AuthenticationRequest, ManagementCommand):
    pass


def canonical_digest(value: object) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    if len(encoded.encode()) > 65536:
        raise ValueError("canonical payload exceeds bound")
    return hashlib.sha256(encoded.encode()).hexdigest()


def canonical_management(
    request: ManagementCommand, context: IdentityContext
) -> tuple[str, str]:
    """Only declared sets are sorted; no transient trace, token, time or request key."""
    request = ManagementCommand.model_validate(request)
    context = IdentityContext.model_validate(context)
    kind = "PRINCIPAL" if request.operation == "revise_security_principal" else "ROLE"
    if request.intent.mutation == "CREATE":
        if request.intent.create_ref is None:
            raise ValueError("create reference required")
        target = kind + ":" + request.intent.create_ref
    else:
        if request.intent.target_id is None:
            raise ValueError("target required")
        target = kind + ":" + str(request.intent.target_id)
    patch = (
        request.patch.model_dump(mode="json", exclude_unset=True)
        if request.patch
        else None
    )
    if patch:
        for field in ["department_scope", "role_ids"]:
            if isinstance(patch.get(field), list):
                patch[field] = sorted(patch[field])
    grants = None
    if request.grants is not None:
        grants = []
        for grant in request.grants:
            item = grant.model_dump(mode="json")
            item["fields"] = sorted(item["fields"])
            grants.append(item)
        grants.sort(key=canonical_digest)
    value = {
        "canonical_version": "D-CANONICAL-JSON-v1-PROPOSED",
        "tenant_id": str(context.tenant_id),
        "principal_id": str(context.principal_id),
        "operation": request.operation,
        "mutation": request.intent.mutation,
        "canonical_target": target,
        "patch": patch,
        "grants": grants,
        "expected_revision": request.intent.expected_revision,
        "change_ref": request.change_ref,
    }
    return target, canonical_digest(value)


class ManagementPermit(ValueModel):
    decision: Literal["ALLOW", "DENY", "UNAVAILABLE"]
    data_kind: Literal["SYNTHETIC"]
    tenant_id: InternalId
    principal_id: InternalId
    operation: Literal["revise_security_principal", "revise_role_grants"]
    mutation: Literal["CREATE", "PATCH", "REVOKE"]
    canonical_target: Annotated[str, Field(min_length=1, max_length=256)]
    payload_digest: Digest
    identity_revision: Revision
    policy_revision: Revision
    change_binding_valid: StrictBool
    delegation_grants: Grants = ()
    allowed_role_ids: Ids = ()
    allowed_department_ids: Ids = ()


def check_management_permit(
    permit: ManagementPermit,
    request: ManagementCommand,
    context: IdentityContext,
    target: str,
    digest: str,
) -> bool:
    permit = ManagementPermit.model_validate(permit)
    if (
        permit.decision != "ALLOW"
        or not permit.change_binding_valid
        or permit.tenant_id != context.tenant_id
        or permit.principal_id != context.principal_id
        or permit.identity_revision != context.identity_revision
        or permit.policy_revision != context.policy_revision
        or permit.operation != request.operation
        or permit.mutation != request.intent.mutation
        or permit.canonical_target != target
        or permit.payload_digest != digest
    ):
        return False
    if request.patch:
        if request.patch.role_ids is not None and not set(
            request.patch.role_ids
        ) <= set(permit.allowed_role_ids):
            return False
        if request.patch.department_scope is not None and not set(
            request.patch.department_scope
        ) <= set(permit.allowed_department_ids):
            return False
    for grant in request.grants or ():
        if grant.tenant_id != context.tenant_id:
            return False
        if not any(
            grant.model_dump(exclude={"fields"})
            == allowed.model_dump(exclude={"fields"})
            and set(grant.fields) <= set(allowed.fields)
            for allowed in permit.delegation_grants
        ):
            return False
    return True


class MutationReceipt(ValueModel):
    status: Literal["CREATED", "UPDATED", "REVOKED", "UNKNOWN"]
    data_kind: Literal["SYNTHETIC"]
    runtime_authorization: Literal[False] = False
    resource_id: InternalId | None = None
    revision: Revision | None = None
    audit_ref: InternalId | None = None
    replayed: StrictBool = False

    @model_validator(mode="after")
    def result_shape(self) -> "MutationReceipt":
        if self.status == "UNKNOWN":
            if any(
                x is not None for x in [self.resource_id, self.revision, self.audit_ref]
            ):
                raise ValueError("unknown cannot invent a committed result")
        elif any(x is None for x in [self.resource_id, self.revision, self.audit_ref]):
            raise ValueError("completed mutation requires result and audit")
        return self


class RequestRecord(ValueModel):
    tenant_id: InternalId
    operation: Symbol
    idempotency_key: InternalId
    canonical_target: Annotated[str, Field(min_length=1, max_length=256)]
    payload_digest: Digest
    state: Literal["COMPLETED", "UNKNOWN"]
    receipt: MutationReceipt

    @model_validator(mode="after")
    def status_match(self) -> "RequestRecord":
        if (self.state == "UNKNOWN") != (self.receipt.status == "UNKNOWN"):
            raise ValueError("request state/result mismatch")
        return self


class AuditPayload(ValueModel):
    parameter_digest: Digest | None = None
    before_digest: Digest | None = None
    after_digest: Digest | None = None
    reason_ref: Reference | None = None
    change_ref: Reference | None = None
    attempt_ref: InternalId | None = None


class AuditEvent(ValueModel):
    event_id: InternalId
    event_type: Symbol
    tenant_id: InternalId
    entity_id: InternalId | None
    occurred_at: UtcTime
    schema_version: Literal["d.audit.v1-proposed"]
    trace_id: InternalId
    correlation_id: InternalId
    actor_id: InternalId
    action: Symbol
    result: Literal["CREATED", "UPDATED", "REVOKED", "RECORDED", "DENIED", "UNKNOWN"]
    payload: AuditPayload


class AuditRecord(ValueModel):
    audit_ref: InternalId
    event: AuditEvent
    payload_digest: Digest

    @model_validator(mode="after")
    def event_digest(self) -> "AuditRecord":
        if self.payload_digest != canonical_digest(self.event.model_dump(mode="json")):
            raise ValueError("audit event digest mismatch")
        return self


class AuditAppendRequest(AuthenticationRequest):
    event_id: InternalId
    event: AuditEvent
    payload: AuditPayload

    @model_validator(mode="after")
    def exact_event(self) -> "AuditAppendRequest":
        if self.event_id != self.event.event_id or self.payload != self.event.payload:
            raise ValueError("event ID/payload mismatch")
        return self


class AuditQuery(AuthenticationRequest):
    action: Symbol | None = None
    after_event_id: InternalId | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=200)] = 50


class ChangeRequest(AuthenticationRequest):
    change_id: InternalId
    change_scope: Literal["TENANT", "PLATFORM"]
    reason_ref: Reference
    requirements: Annotated[
        tuple[Annotated[int, Field(strict=True, ge=1, le=77)], ...],
        BeforeValidator(_tuple),
    ]
    base_commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    source_commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    approval_ref: Reference

    @model_validator(mode="after")
    def preserve_scope(self) -> "ChangeRequest":
        if (
            57 in self.requirements
            or not self.requirements
            or len(set(self.requirements)) != len(self.requirements)
        ):
            raise ValueError("explicit original requirements required; 57 removed")
        return self


class ChangeRecord(ValueModel):
    tenant_id: InternalId
    change_id: InternalId
    actor_id: InternalId
    payload_digest: Digest
    audit_ref: InternalId
    record_ref: InternalId
    reason_ref: Reference
    requirements: Annotated[
        tuple[Annotated[int, Field(strict=True, ge=1, le=77)], ...],
        BeforeValidator(_tuple),
    ]
    base_commit: Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{40}$")]
    source_commit: Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{40}$")]
    approval_ref: Reference

    @model_validator(mode="after")
    def preserve_scope(self) -> "ChangeRecord":
        if (
            not self.requirements
            or 57 in self.requirements
            or len(set(self.requirements)) != len(self.requirements)
        ):
            raise ValueError("explicit original requirements required; 57 removed")
        return self


def copy_validated[T: ValueModel](record: T, **updates: object) -> T:
    return type(record).model_validate({**record.model_dump(), **updates})
