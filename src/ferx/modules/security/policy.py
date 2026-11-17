"""Deterministic S1 rules. An ALLOW is a synthetic comparison, never a permit."""

from datetime import datetime
from uuid import UUID

from .types import (
    AuthorizationDecision,
    AuthorizationRequest,
    ErrorCode,
    MutationPrecondition,
    SecurityFailure,
    SyntheticSnapshot,
)


def denied(
    code: ErrorCode, trace_id: UUID, *, synthetic: bool = False
) -> AuthorizationDecision:
    unavailable = code in (
        "DEPENDENCY_UNAVAILABLE",
        "CAPABILITY_UNAVAILABLE",
        "AUDIT_UNAVAILABLE",
    )
    return AuthorizationDecision(
        decision="UNAVAILABLE" if unavailable else "DENY",
        data_kind="SYNTHETIC" if synthetic else "NONE",
        trace_id=trace_id,
        error=SecurityFailure(code=code, trace_id=trace_id),
    )


def evaluate_policy(
    request: AuthorizationRequest,
    snapshot: SyntheticSnapshot,
    now: datetime,
    trace_id: UUID,
) -> AuthorizationDecision:
    identity = snapshot.identity

    def reject(code: ErrorCode) -> AuthorizationDecision:
        return denied(code, trace_id, synthetic=True)

    if (
        identity.principal_id != request.principal_ref
        or identity.revoked
        or not identity.verified_at <= now < identity.expires_at
        or identity.identity_revision != snapshot.current_identity_revision
    ):
        return reject("IDENTITY_INVALID")
    if identity.policy_revision != snapshot.current_policy_revision:
        return reject("PERMISSION_DENIED")
    resource = snapshot.resource
    # Absence, explicit invisibility and cross-enterprise all produce the same 404.
    if (
        resource is None
        or not resource.visible
        or resource.owner_tenant_id != identity.tenant_id
    ):
        return reject("RESOURCE_NOT_VISIBLE")
    if resource.resource_ref != request.resource_ref:
        return reject("DEPENDENCY_UNAVAILABLE")
    if (
        resource.owner_department_id is not None
        and resource.owner_department_id not in identity.department_scope
    ):
        return reject("PERMISSION_DENIED")
    if not snapshot.actions:
        return reject("DEPENDENCY_UNAVAILABLE")
    action = next(
        (
            a
            for a in snapshot.actions
            if a.action == request.action
            and a.object_type == request.resource_ref.object_type
        ),
        None,
    )
    if action is None:
        return reject("PERMISSION_DENIED")
    fields = set(request.requested_fields)
    if not fields <= set(action.fields) or not fields <= set(resource.visible_fields):
        return reject("PERMISSION_DENIED")
    # Require one exact grant. Independent grants cannot form a scope cross-product.
    matched = any(
        g.principal_id == identity.principal_id
        and g.vocabulary_revision == snapshot.vocabulary_revision
        and g.tenant_id == identity.tenant_id
        and g.department_id == resource.owner_department_id
        and g.resource_ref == resource.resource_ref
        and g.action == request.action
        and g.identity_revision == snapshot.current_identity_revision
        and g.policy_revision == snapshot.current_policy_revision
        and g.resource_revision == resource.resource_revision
        and fields <= set(g.fields)
        for g in snapshot.grants
    )
    if not matched:
        return reject("PERMISSION_DENIED")
    if (
        request.expected_identity_revision is not None
        and request.expected_identity_revision != snapshot.current_identity_revision
    ):
        return reject("IDENTITY_INVALID")
    if (
        request.expected_policy_revision is not None
        and request.expected_policy_revision != snapshot.current_policy_revision
    ):
        return reject("REVISION_CONFLICT")
    if action.effect == "MUTATE" and request.expected_resource_revision is None:
        return reject("PRECONDITION_REQUIRED")
    if (
        request.expected_resource_revision is not None
        and request.expected_resource_revision != resource.resource_revision
    ):
        return reject("REVISION_CONFLICT")
    return AuthorizationDecision(
        decision="ALLOW",
        data_kind="SYNTHETIC",
        trace_id=trace_id,
        allowed_fields=tuple(sorted(fields)),
        identity_revision=snapshot.current_identity_revision,
        policy_revision=snapshot.current_policy_revision,
        resource_revision=resource.resource_revision,
        vocabulary_revision=snapshot.vocabulary_revision,
    )


def check_mutation_precondition(
    intent: MutationPrecondition, current_revision: int | None
) -> ErrorCode | None:
    """Structural new-request check only; no lookup, replay ledger or mutation."""
    intent = MutationPrecondition.model_validate(intent)
    if current_revision is not None and (
        type(current_revision) is not int or current_revision < 1
    ):
        return "DEPENDENCY_UNAVAILABLE"
    if intent.mutation == "CREATE":
        return None if current_revision is None else "IDEMPOTENCY_CONFLICT"
    if intent.expected_revision is None:
        return "PRECONDITION_REQUIRED"
    if type(current_revision) is not int or current_revision < 1:
        return "DEPENDENCY_UNAVAILABLE"
    return None if intent.expected_revision == current_revision else "REVISION_CONFLICT"
