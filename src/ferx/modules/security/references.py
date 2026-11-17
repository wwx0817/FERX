"""Metadata-only reference/approval/release evaluation; no consume, decrypt or send."""

import re
from datetime import datetime
from typing import Annotated, Literal, Protocol
from uuid import UUID, uuid4

from pydantic import BeforeValidator, StrictBool, model_validator

from .identity import AuthenticationRequest
from .management import Digest, Reference, canonical_digest
from .policy import evaluate_policy
from .types import (
    AuthorizationRequest,
    ErrorCode,
    Fields,
    IdentityContext,
    Ids,
    InternalId,
    ResourceRef,
    Revision,
    SecurityFailure,
    Symbol,
    SyntheticSnapshot,
    UtcTime,
    ValueModel,
    _tuple,
)


class BindingTarget(ValueModel):
    resource_ref: ResourceRef
    system_ref: Reference
    account_ref: Reference
    action: Symbol
    requested_fields: Fields
    payload_digest: Digest
    resource_revision: Revision
    precondition_digest: Digest


class ApprovalRequest(AuthenticationRequest):
    approval_ref: Reference
    canonical_action: BindingTarget


class ApprovalSnapshot(ValueModel):
    source_kind: Literal["SYNTHETIC_C_REFERENCE"]
    approval_ref: Reference
    tenant_id: InternalId
    executor_id: InternalId
    approver_id: InternalId
    approver_kind: Literal["USER", "SERVICE"]
    approver_permission_current: StrictBool
    state: Literal["APPROVED", "REJECTED", "REVOKED", "EXPIRED"]
    expires_at: UtcTime
    executor_identity_revision: Revision
    policy_revision: Revision
    target: BindingTarget


class ApprovalReader(Protocol):
    def read_approval(
        self, context: IdentityContext, reference: str
    ) -> ApprovalSnapshot | None: ...


def _secret_reference(value: object) -> str:
    if type(value) is not str or (not value.startswith("dref:") or len(value) != 41):
        raise ValueError("controlled opaque reference required")
    parsed = UUID(value[5:])
    if parsed.version != 4 or value != "dref:" + str(parsed):
        raise ValueError("canonical UUIDv4 secret reference required")
    return value


type SecretReference = Annotated[str, BeforeValidator(_secret_reference)]


class SecretRequest(AuthenticationRequest):
    secret_ref: SecretReference
    purpose: Symbol
    expected_secret_revision: Revision


class SecretMetadata(ValueModel):
    secret_ref: SecretReference
    reference_id: InternalId
    tenant_id: InternalId
    purpose: Symbol
    allowed_principals: Ids
    revision: Revision
    expires_at: UtcTime
    revoked: StrictBool

    @model_validator(mode="after")
    def match_reference(self) -> "SecretMetadata":
        if self.secret_ref != "dref:" + str(self.reference_id):
            raise ValueError("secret metadata reference mismatch")
        return self


class SecretMetadataReader(Protocol):
    def read_metadata(
        self, context: IdentityContext, reference: str
    ) -> SecretMetadata | None: ...


class RedactionRequirement(ValueModel):
    field: Symbol
    method: Literal["DROP", "MASK"]


class ReleaseCommand(ValueModel):
    source_ref: ResourceRef
    destination_ref: Reference
    purpose: Symbol
    read_action: Symbol
    requested_fields: Fields
    policy_revision: Revision


class ReleaseRequest(AuthenticationRequest, ReleaseCommand):
    pass


class FieldClassification(ValueModel):
    field: Symbol
    classification: Literal["PUBLIC", "INTERNAL", "SECRET"]


class ReleaseSnapshot(ValueModel):
    source_kind: Literal["SYNTHETIC_RELEASE_POLICY"]
    tenant_id: InternalId
    principal_id: InternalId
    source_ref: ResourceRef
    destination_ref: Reference
    purpose: Symbol
    policy_revision: Revision
    allowed_fields: Fields
    classifications: Annotated[tuple[FieldClassification, ...], BeforeValidator(_tuple)]
    blocked_fields: Annotated[tuple[Symbol, ...], BeforeValidator(_tuple)] = ()
    redactions: Annotated[
        tuple[RedactionRequirement, ...], BeforeValidator(_tuple)
    ] = ()

    @model_validator(mode="after")
    def bounded_redaction(self) -> "ReleaseSnapshot":
        if len({r.field for r in self.classifications}) != len(
            self.classifications
        ) or {r.field for r in self.classifications} != set(self.allowed_fields):
            raise ValueError("explicit trusted classification required for every field")
        if len({r.field for r in self.redactions}) != len(self.redactions):
            raise ValueError("duplicate redaction instruction")
        if any(r.field not in self.allowed_fields for r in self.redactions):
            raise ValueError("redaction outside allowed fields")
        return self


class ReleasePolicyReader(Protocol):
    def read_release(
        self, context: IdentityContext, request: ReleaseCommand
    ) -> ReleaseSnapshot | None: ...


class ReferencePolicies(Protocol):
    def read_snapshot(
        self, context: IdentityContext, resource: ResourceRef
    ) -> SyntheticSnapshot: ...


class ReferenceResult(ValueModel):
    operation: Literal[
        "validate_approval_binding",
        "validate_secret_reference",
        "evaluate_data_release",
    ]
    decision: Literal["VALID", "INVALID", "ALLOW", "DENY", "UNAVAILABLE"]
    data_kind: Literal["SYNTHETIC", "NONE"]
    runtime_authorization: Literal[False] = False
    trace_id: InternalId
    error: SecurityFailure | None = None
    binding_digest: Digest | None = None
    secret_ref: SecretReference | None = None
    secret_revision: Revision | None = None
    allowed_fields: Annotated[tuple[Symbol, ...], BeforeValidator(_tuple)] = ()
    redactions: Annotated[
        tuple[RedactionRequirement, ...], BeforeValidator(_tuple)
    ] = ()
    policy_revision: Revision | None = None

    @model_validator(mode="after")
    def status_fields(self) -> "ReferenceResult":
        if self.decision in {"VALID", "ALLOW"}:
            if self.data_kind != "SYNTHETIC" or self.error:
                raise ValueError("synthetic success only")
            if self.operation == "validate_approval_binding":
                if (
                    self.decision != "VALID"
                    or self.binding_digest is None
                    or self.secret_ref
                    or self.allowed_fields
                    or self.secret_revision
                    or self.redactions
                    or self.policy_revision
                ):
                    raise ValueError("binding result shape")
            elif self.operation == "validate_secret_reference":
                if (
                    self.decision != "VALID"
                    or self.secret_ref is None
                    or self.secret_revision is None
                    or self.binding_digest
                    or self.allowed_fields
                    or self.redactions
                    or self.policy_revision
                ):
                    raise ValueError("secret result shape")
            elif (
                self.decision != "ALLOW"
                or not self.allowed_fields
                or self.policy_revision is None
                or self.binding_digest
                or self.secret_ref
                or self.secret_revision
            ):
                raise ValueError("release result shape")
        elif (
            self.error is None
            or self.binding_digest
            or self.secret_ref
            or self.secret_revision
            or self.allowed_fields
            or self.redactions
            or self.policy_revision
        ):
            raise ValueError("denied reference cannot expose metadata or allow fields")
        return self


def sensitive_field(field: str) -> bool:
    parts = field.split(".")
    dangerous = {
        "pwd",
        "passwd",
        "password",
        "apikey",
        "connectionstring",
        "authorization",
        "credential",
        "credentials",
        "secret",
        "token",
        "accesstoken",
        "refreshtoken",
        "privatekey",
    }
    return any(re.sub(r"[^a-z0-9]", "", p.lower()) in dangerous for p in parts)


class ReferenceEvaluator:
    def __init__(
        self,
        policies: ReferencePolicies | None = None,
        *,
        approvals: ApprovalReader | None = None,
        secrets: SecretMetadataReader | None = None,
        releases: ReleasePolicyReader | None = None,
    ) -> None:
        self._policies, self._approvals, self._secrets, self._releases = (
            policies,
            approvals,
            secrets,
            releases,
        )

    def _authorize(
        self,
        context: IdentityContext,
        reference: ResourceRef,
        action: str,
        fields: tuple[str, ...],
        now: datetime,
        expected_revision: int | None = None,
        *,
        require_read: bool = False,
    ) -> SecurityFailure | None:
        if self._policies is None:
            return SecurityFailure(code="DEPENDENCY_UNAVAILABLE", trace_id=uuid4())
        snapshot = SyntheticSnapshot.model_validate(
            self._policies.read_snapshot(context, reference)
        )
        if snapshot.identity != context:
            return SecurityFailure(code="DEPENDENCY_UNAVAILABLE", trace_id=uuid4())
        if require_read and not any(
            a.object_type == reference.object_type
            and a.action == action
            and a.effect == "READ"
            for a in snapshot.actions
        ):
            return SecurityFailure(code="PERMISSION_DENIED", trace_id=uuid4())
        decision = evaluate_policy(
            AuthorizationRequest(
                principal_ref=context.principal_id,
                resource_ref=reference,
                action=action,
                requested_fields=fields,
                expected_resource_revision=expected_revision,
            ),
            snapshot,
            now,
            uuid4(),
        )
        return decision.error

    def evaluate(
        self, context: IdentityContext, request: ValueModel, now: datetime
    ) -> ReferenceResult:
        context = IdentityContext.model_validate(context)
        operation: Literal[
            "validate_approval_binding",
            "validate_secret_reference",
            "evaluate_data_release",
        ] = (
            "validate_approval_binding"
            if isinstance(request, ApprovalRequest)
            else "validate_secret_reference"
            if isinstance(request, SecretRequest)
            else "evaluate_data_release"
        )
        trace = uuid4()

        def reject(code: ErrorCode = "DEPENDENCY_UNAVAILABLE") -> ReferenceResult:
            return ReferenceResult(
                operation=operation,
                decision="UNAVAILABLE"
                if code == "DEPENDENCY_UNAVAILABLE"
                else "DENY"
                if operation == "evaluate_data_release"
                else "INVALID",
                data_kind="NONE",
                trace_id=trace,
                error=SecurityFailure(code=code, trace_id=trace),
            )

        try:
            if context.revoked or not context.verified_at <= now < context.expires_at:
                return reject("IDENTITY_INVALID")
            if isinstance(request, ApprovalRequest):
                request = ApprovalRequest.model_validate(request)
                if self._approvals is None:
                    return reject()
                target = request.canonical_action
                error = self._authorize(
                    context,
                    target.resource_ref,
                    target.action,
                    target.requested_fields,
                    now,
                    target.resource_revision,
                )
                if error:
                    return reject(error.code)
                raw = self._approvals.read_approval(context, request.approval_ref)
                if raw is None:
                    return reject()
                binding = ApprovalSnapshot.model_validate(raw)
                if (
                    binding.tenant_id != context.tenant_id
                    or binding.executor_id != context.principal_id
                    or binding.approval_ref != request.approval_ref
                    or binding.target != target
                    or binding.state != "APPROVED"
                    or binding.approver_kind != "USER"
                    or not binding.approver_permission_current
                    or now >= binding.expires_at
                    or binding.executor_identity_revision != context.identity_revision
                    or binding.policy_revision != context.policy_revision
                ):
                    return reject("PERMISSION_DENIED")
                return ReferenceResult(
                    operation=operation,
                    decision="VALID",
                    data_kind="SYNTHETIC",
                    trace_id=trace,
                    binding_digest=canonical_digest(
                        binding.target.model_dump(mode="json")
                    ),
                )
            if isinstance(request, SecretRequest):
                request = SecretRequest.model_validate(request)
                if self._secrets is None:
                    return reject()
                secret_metadata = self._secrets.read_metadata(
                    context, request.secret_ref
                )
                if secret_metadata is None:
                    return reject()
                metadata = SecretMetadata.model_validate(secret_metadata)
                if metadata.tenant_id != context.tenant_id:
                    return reject("RESOURCE_NOT_VISIBLE")
                if (
                    metadata.secret_ref != request.secret_ref
                    or metadata.revoked
                    or now >= metadata.expires_at
                    or metadata.purpose != request.purpose
                    or context.principal_id not in metadata.allowed_principals
                    or request.expected_secret_revision != metadata.revision
                ):
                    return reject("PERMISSION_DENIED")
                error = self._authorize(
                    context,
                    ResourceRef(
                        object_type="secret_reference", object_id=metadata.reference_id
                    ),
                    "secret.reference.use",
                    ("metadata",),
                    now,
                    metadata.revision,
                    require_read=True,
                )
                if error:
                    return reject(error.code)
                return ReferenceResult(
                    operation=operation,
                    decision="VALID",
                    data_kind="SYNTHETIC",
                    trace_id=trace,
                    secret_ref=metadata.secret_ref,
                    secret_revision=metadata.revision,
                )
            if not isinstance(request, ReleaseRequest):
                return reject("VALIDATION_FAILED")
            request = ReleaseRequest.model_validate(request)
            if self._releases is None:
                return reject()
            command = ReleaseCommand.model_validate(
                request.model_dump(
                    exclude={"authentication_material", "issuer_audience_policy_ref"},
                    exclude_unset=True,
                )
            )
            release_policy = self._releases.read_release(context, command)
            if release_policy is None:
                return reject()
            policy = ReleaseSnapshot.model_validate(release_policy)
            if policy.tenant_id != context.tenant_id:
                return reject("RESOURCE_NOT_VISIBLE")
            if (
                policy.principal_id != context.principal_id
                or policy.source_ref != request.source_ref
                or policy.destination_ref != request.destination_ref
                or policy.purpose != request.purpose
                or policy.policy_revision != context.policy_revision
                or request.policy_revision != policy.policy_revision
            ):
                return reject("PERMISSION_DENIED")
            fields = set(request.requested_fields)
            if (
                not fields <= set(policy.allowed_fields)
                or fields & set(policy.blocked_fields)
                or any(sensitive_field(f) for f in fields)
                or any(
                    r.field in fields and r.classification == "SECRET"
                    for r in policy.classifications
                )
            ):
                return reject("PERMISSION_DENIED")
            for action in [request.read_action, "data.release.evaluate"]:
                error = self._authorize(
                    context,
                    request.source_ref,
                    action,
                    request.requested_fields,
                    now,
                    require_read=True,
                )
                if error:
                    return reject(error.code)
            return ReferenceResult(
                operation=operation,
                decision="ALLOW",
                data_kind="SYNTHETIC",
                trace_id=trace,
                allowed_fields=tuple(sorted(fields)),
                policy_revision=policy.policy_revision,
                redactions=tuple(r for r in policy.redactions if r.field in fields),
            )
        except Exception:  # noqa: BLE001 -- provider exceptions and source values never leak
            return reject()
