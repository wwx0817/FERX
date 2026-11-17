"""Soft-injected policy assembly; owning resources are resolved without calling D back."""

from typing import TYPE_CHECKING, Annotated, Protocol, cast
from uuid import UUID

from pydantic import BeforeValidator

from .management import PrincipalRecord, RoleRecord
from .repository import SecurityUnitOfWork
from .types import (
    ActionDefinition,
    ExactGrant,
    IdentityContext,
    ResolvedResource,
    ResourceRef,
    Revision,
    SyntheticSnapshot,
    ValueModel,
    _tuple,
)

if TYPE_CHECKING:
    from .dev import DevRuntimeAdmission
    from .postgres import PostgresSecurityUnitOfWork


class VocabularySnapshot(ValueModel):
    revision: Revision
    actions: Annotated[tuple[ActionDefinition, ...], BeforeValidator(_tuple)]


class VocabularyPort(Protocol):
    def read_actions(self) -> VocabularySnapshot: ...


class ResourceResolver(Protocol):
    def resolve(
        self, tenant_id: UUID, reference: ResourceRef
    ) -> ResolvedResource | None: ...


class RepositoryPolicySource:
    def __init__(
        self,
        uow: SecurityUnitOfWork,
        resources: ResourceResolver,
        vocabulary: VocabularyPort,
    ) -> None:
        self._uow, self._resources, self._vocabulary = uow, resources, vocabulary

    @classmethod
    def for_admitted_dev(
        cls,
        admission: "DevRuntimeAdmission",
        uow: "PostgresSecurityUnitOfWork",
        resources: ResourceResolver,
        vocabulary: VocabularyPort,
    ) -> "RepositoryPolicySource":
        from .dev import DevRuntimeAdmission
        from .postgres import PostgresSecurityUnitOfWork

        if not isinstance(admission, DevRuntimeAdmission) or not isinstance(
            uow, PostgresSecurityUnitOfWork
        ):
            raise TypeError("actual admitted D policy source required")
        admission.require_current()
        return cls(
            cast(
                SecurityUnitOfWork,
                PostgresSecurityUnitOfWork(uow._sessions, admission=admission),
            ),
            resources,
            vocabulary,
        )

    def read_snapshot(
        self, context: IdentityContext, resource: ResourceRef
    ) -> SyntheticSnapshot:
        context = IdentityContext.model_validate(context)
        resource = ResourceRef.model_validate(resource)
        resolved = self._resources.resolve(context.tenant_id, resource)
        if resolved is not None:
            resolved = ResolvedResource.model_validate(resolved)
        vocabulary = VocabularySnapshot.model_validate(self._vocabulary.read_actions())
        with self._uow.open(context) as tx:
            if tx.tenant_id != context.tenant_id:
                raise ValueError("transaction tenant mismatch")
            principal = tx.repository.get_principal(context.principal_id)
            if principal is None or principal.tenant_id != context.tenant_id:
                raise ValueError("identity missing")
            principal = PrincipalRecord.model_validate(principal)
            if (
                principal.principal_id != context.principal_id
                or principal.principal_kind != context.principal_kind
            ):
                raise ValueError("identity lookup mismatch")
            grants: list[ExactGrant] = []
            for role_id in principal.role_ids:
                role = tx.repository.get_role(role_id)
                if role is not None:
                    role = RoleRecord.model_validate(role)
                    if role.role_id != role_id:
                        raise ValueError("role lookup mismatch")
                if (
                    role is not None
                    and role.tenant_id == context.tenant_id
                    and not role.revoked
                ):
                    grants.extend(
                        g for g in role.grants if g.principal_id == context.principal_id
                    )
            # Current directory and policy reads must agree; no stale context/scope reuse.
            if (
                principal.revoked
                or principal.department_scope != context.department_scope
                or principal.identity_revision != context.identity_revision
                or principal.policy_revision != context.policy_revision
            ):
                raise ValueError("identity snapshot changed")
            return SyntheticSnapshot(
                data_kind="SYNTHETIC",
                fixture_id="SYNTHETIC_REPOSITORY_POLICY_V1",
                identity=context,
                current_identity_revision=principal.identity_revision,
                current_policy_revision=principal.policy_revision,
                resource=resolved,
                vocabulary_revision=vocabulary.revision,
                actions=vocabulary.actions,
                grants=tuple(grants),
            )
