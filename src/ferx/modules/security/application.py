"""Full offline D application. Defaults close every operation without providers.

DEV fixture factories never create production permissions. Public assembly/DB/
C/issuer admission are still required before any real persistence or identity.
"""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import islice
from typing import Annotated, Literal, Protocol
from uuid import UUID, uuid4

import psycopg
from pydantic import Field, StrictBool, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from .dev import DevRuntimeAdmission
from .identity import AuthenticationRequest, IdentityApplication, IdentityVerification
from .management import (
    AuditAppendRequest,
    AuditEvent,
    AuditPayload,
    AuditQuery,
    AuditRecord,
    ChangeRecord,
    ChangeRequest,
    Digest,
    ManagementCommand,
    ManagementPermit,
    ManagementRequest,
    MutationReceipt,
    PrincipalRecord,
    RequestRecord,
    RoleRecord,
    canonical_digest,
    canonical_management,
    check_management_permit,
    copy_validated,
)
from .policy import check_mutation_precondition, denied, evaluate_policy
from .references import (
    ApprovalRequest,
    ReferenceEvaluator,
    ReferenceResult,
    ReleaseRequest,
    SecretRequest,
)
from .repository import (
    CommitOutcomeUnknown,
    SecurityRepository,
    SecurityTransaction,
    SecurityUnitOfWork,
)
from .types import (
    AuthorizationDecision,
    AuthorizationRequest,
    ErrorCode,
    IdentityContext,
    InternalId,
    ResourceRef,
    SecurityFailure,
    SyntheticSnapshot,
    UtcTime,
    ValueModel,
)


class ManagementAuthority(Protocol):
    def authorize_management(
        self,
        context: IdentityContext,
        command: ManagementCommand,
        target: str,
        digest: str,
    ) -> ManagementPermit: ...


class TrustedPolicySource(Protocol):
    def read_snapshot(
        self, context: IdentityContext, resource: ResourceRef
    ) -> SyntheticSnapshot: ...


class EvidencePermit(ValueModel):
    decision: Literal["ALLOW", "DENY", "UNAVAILABLE"]
    data_kind: Literal["SYNTHETIC"]
    tenant_id: InternalId
    principal_id: InternalId
    operation: Literal["append_audit", "query_audit", "record_change"]
    entity_id: InternalId | None
    payload_digest: Digest
    identity_revision: Annotated[int, Field(strict=True, gt=0)]
    policy_revision: Annotated[int, Field(strict=True, gt=0)]
    object_binding_verified: StrictBool
    approval_reference_verified: StrictBool


class EvidenceAuthority(Protocol):
    def authorize_evidence(
        self,
        context: IdentityContext,
        operation: str,
        entity_id: UUID | None,
        digest: str,
    ) -> EvidencePermit: ...


class AuthenticatedAuthorization(AuthenticationRequest):
    authorization: AuthorizationRequest


class AuditPage(ValueModel):
    data: tuple[AuditRecord, ...]
    request_id: InternalId
    cursor: InternalId | None
    has_next: Literal[True, False]
    data_kind: Literal["SYNTHETIC"]
    runtime_authorization: Literal[False] = False


class ChangeReceipt(ValueModel):
    change_ref: InternalId
    audit_ref: InternalId
    replayed: Literal[True, False]
    data_kind: Literal["SYNTHETIC"]
    runtime_authorization: Literal[False] = False


class SecurityApplication:
    def __init__(self) -> None:
        self._identity = IdentityApplication()
        self._policies: TrustedPolicySource | None = None
        self._management: ManagementAuthority | None = None
        self._evidence: EvidenceAuthority | None = None
        self._uow: SecurityUnitOfWork | None = None
        self._references: ReferenceEvaluator | None = None
        self._clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    @classmethod
    def for_dev_tests(
        cls,
        *,
        environment: str,
        purpose: str,
        identity: IdentityApplication,
        clock: Callable[[], datetime],
        policies: TrustedPolicySource | None = None,
        management: ManagementAuthority | None = None,
        evidence: EvidenceAuthority | None = None,
        uow: SecurityUnitOfWork | None = None,
        references: ReferenceEvaluator | None = None,
    ) -> "SecurityApplication":
        if (
            type(environment) is not str
            or environment != "DEV"
            or type(purpose) is not str
            or purpose != "UNIT_TESTS"
        ):
            raise ValueError("offline D application requires explicit DEV tests")
        service = cls()
        service._identity, service._clock, service._policies = identity, clock, policies
        service._management, service._evidence, service._uow, service._references = (
            management,
            evidence,
            uow,
            references,
        )
        return service

    @classmethod
    def for_admitted_dev(
        cls,
        *,
        admission: DevRuntimeAdmission,
        identity: IdentityApplication,
        uow: SecurityUnitOfWork,
        policies: TrustedPolicySource | None = None,
        management: ManagementAuthority | None = None,
        evidence: EvidenceAuthority | None = None,
        references: ReferenceEvaluator | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> "SecurityApplication":
        """Use the current D DEV gate; unprovided business authorities stay closed."""
        if not isinstance(admission, DevRuntimeAdmission):
            raise TypeError("current D DEV admission required")
        admission.require_current()
        if identity._admission is not admission:
            raise ValueError("identity must use the same current D DEV admission")
        from .postgres import PostgresSecurityUnitOfWork

        if not isinstance(uow, PostgresSecurityUnitOfWork):
            raise TypeError("admitted PostgreSQL unit of work required")
        service = cls()
        service._identity = identity
        service._uow = PostgresSecurityUnitOfWork(uow._sessions, admission=admission)
        service._policies, service._management, service._evidence = (
            policies,
            management,
            evidence,
        )
        service._references = references
        service._clock = clock or (lambda: datetime.now(UTC))
        return service

    @staticmethod
    def _failure(code: ErrorCode) -> SecurityFailure:
        return SecurityFailure(code=code, trace_id=uuid4())

    def _context(
        self,
        request: AuthenticationRequest,
        *,
        session: Session | None = None,
        cursor: psycopg.Cursor[tuple[object, ...]] | None = None,
    ) -> IdentityContext | SecurityFailure:
        result = self._identity.verify_identity(
            request.model_dump(
                include={"authentication_material", "issuer_audience_policy_ref"}
            ),
            session=session,
            cursor=cursor,
        )
        result = IdentityVerification.model_validate(result)
        if result.decision != "VERIFIED" or result.trusted_context is None:
            return result.error or self._failure("IDENTITY_INVALID")
        context = IdentityContext.model_validate(result.trusted_context)
        now = TypeAdapter[datetime](UtcTime).validate_python(self._clock())
        if context.revoked or not context.verified_at <= now < context.expires_at:
            return self._failure("IDENTITY_INVALID")
        return context

    def verify_identity(self, request: object) -> IdentityVerification:
        return self._identity.verify_identity(request)

    def authorize_action(self, request: object) -> AuthorizationDecision:
        trace = uuid4()
        try:
            parsed = AuthenticatedAuthorization.model_validate(request)
        except (ValidationError, ValueError, TypeError):
            return denied("VALIDATION_FAILED", trace)
        if self._policies is None:
            return denied("DEPENDENCY_UNAVAILABLE", trace)
        try:
            context = self._context(parsed)
            if isinstance(context, SecurityFailure):
                return denied(context.code, trace)
            snapshot = SyntheticSnapshot.model_validate(
                self._policies.read_snapshot(context, parsed.authorization.resource_ref)
            )
            if snapshot.identity != context:
                return denied("DEPENDENCY_UNAVAILABLE", trace)
            now = TypeAdapter[datetime](UtcTime).validate_python(self._clock())
            return evaluate_policy(parsed.authorization, snapshot, now, trace)
        except Exception:  # noqa: BLE001 -- fail closed at provider boundary
            return denied("DEPENDENCY_UNAVAILABLE", trace)

    def revise_security_principal(
        self, request: object
    ) -> MutationReceipt | SecurityFailure:
        return self._mutate(request, "revise_security_principal")

    def revise_role_grants(self, request: object) -> MutationReceipt | SecurityFailure:
        return self._mutate(request, "revise_role_grants")

    def _mutate(
        self, request: object, operation: str
    ) -> MutationReceipt | SecurityFailure:
        try:
            parsed = ManagementRequest.model_validate(request)
            if parsed.operation != operation:
                return self._failure("VALIDATION_FAILED")
            command = ManagementCommand.model_validate(
                parsed.model_dump(
                    exclude={"authentication_material", "issuer_audience_policy_ref"},
                    exclude_unset=True,
                )
            )
        except (ValidationError, ValueError, TypeError):
            return self._failure("VALIDATION_FAILED")
        if self._uow is None or self._management is None:
            return self._failure("DEPENDENCY_UNAVAILABLE")
        try:
            context = self._context(parsed)
            if isinstance(context, SecurityFailure):
                return context
            target, digest = canonical_management(command, context)
            permit = ManagementPermit.model_validate(
                self._management.authorize_management(context, command, target, digest)
            )
            if permit.decision == "UNAVAILABLE":
                return self._failure("DEPENDENCY_UNAVAILABLE")
            if not check_management_permit(permit, command, context, target, digest):
                return self._failure("PERMISSION_DENIED")
            with self._uow.open(context) as tx:
                if tx.tenant_id != context.tenant_id:
                    return self._failure("DEPENDENCY_UNAVAILABLE")
                repository = tx.repository
                repository.lock_request_target(
                    operation, parsed.intent.idempotency_key, target
                )
                # Recheck current authority after target serialization.
                # M2 live callbacks reuse this same owning transaction.
                current_permit = self._transaction_management(
                    tx, context, command, target, digest
                )
                if isinstance(current_permit, SecurityFailure):
                    return current_permit
                permit = current_permit
                if permit.decision == "UNAVAILABLE":
                    return self._failure("DEPENDENCY_UNAVAILABLE")
                if not check_management_permit(
                    permit, command, context, target, digest
                ):
                    return self._failure("PERMISSION_DENIED")
                principal = operation == "revise_security_principal"
                if parsed.intent.mutation == "CREATE":
                    existing = (
                        repository.principal_by_ref(parsed.intent.create_ref or "")
                        if principal
                        else repository.role_by_ref(parsed.intent.create_ref or "")
                    )
                else:
                    target_id = parsed.intent.target_id
                    if target_id is None:
                        return self._failure("VALIDATION_FAILED")
                    existing = (
                        repository.get_principal(target_id)
                        if principal
                        else repository.get_role(target_id)
                    )
                if existing is not None:
                    existing = (
                        PrincipalRecord.model_validate(existing)
                        if principal
                        else RoleRecord.model_validate(existing)
                    )
                if existing is not None and (
                    existing.tenant_id != context.tenant_id
                    or (
                        parsed.intent.mutation == "CREATE"
                        and existing.create_ref != parsed.intent.create_ref
                    )
                    or (
                        parsed.intent.mutation != "CREATE"
                        and (
                            existing.principal_id
                            if isinstance(existing, PrincipalRecord)
                            else existing.role_id
                        )
                        != parsed.intent.target_id
                    )
                ):
                    return self._failure("RESOURCE_NOT_VISIBLE")
                if parsed.intent.mutation != "CREATE" and existing is None:
                    return self._failure("RESOURCE_NOT_VISIBLE")
                error = self._execution_identity(parsed, repository, context)
                if error:
                    return error
                # Fresh authority precedes sensitive ledger lookup and replay.
                old = repository.get_request(operation, parsed.intent.idempotency_key)
                if old is not None:
                    old = RequestRecord.model_validate(old)
                    if old.tenant_id != context.tenant_id:
                        return self._failure("RESOURCE_NOT_VISIBLE")
                    if (
                        old.operation != operation
                        or old.idempotency_key != parsed.intent.idempotency_key
                    ):
                        return self._failure("DEPENDENCY_UNAVAILABLE")
                    if old.canonical_target != target or old.payload_digest != digest:
                        return self._failure("IDEMPOTENCY_CONFLICT")
                    if old.state == "COMPLETED" and (
                        existing is None
                        or old.receipt.resource_id
                        != (
                            existing.principal_id
                            if isinstance(existing, PrincipalRecord)
                            else existing.role_id
                        )
                        or old.receipt.status
                        != {
                            "CREATE": "CREATED",
                            "PATCH": "UPDATED",
                            "REVOKE": "REVOKED",
                        }[parsed.intent.mutation]
                    ):
                        return self._failure("DEPENDENCY_UNAVAILABLE")
                    return copy_validated(old.receipt, replayed=True)
                if repository.unresolved_target(operation, target):
                    return self._failure("DEPENDENCY_UNAVAILABLE")
                code = check_mutation_precondition(
                    parsed.intent, existing.revision if existing else None
                )
                if code:
                    return self._failure(code)
                if existing is not None and existing.revoked:
                    return self._failure("RESOURCE_NOT_VISIBLE")
                entity = (
                    self._principal_change(
                        repository,
                        context,
                        command,
                        existing if isinstance(existing, PrincipalRecord) else None,
                    )
                    if principal
                    else self._role_change(
                        repository,
                        context,
                        command,
                        existing if isinstance(existing, RoleRecord) else None,
                    )
                )
                if isinstance(entity, SecurityFailure):
                    return entity
                event_id, audit_ref = uuid4(), uuid4()
                entity_id = (
                    entity.principal_id
                    if isinstance(entity, PrincipalRecord)
                    else entity.role_id
                )
                status: Literal["CREATED", "UPDATED", "REVOKED"] = {
                    "CREATE": "CREATED",
                    "PATCH": "UPDATED",
                    "REVOKE": "REVOKED",
                }[parsed.intent.mutation]  # type: ignore[assignment]
                event = AuditEvent(
                    event_id=event_id,
                    event_type="security.mutation",
                    tenant_id=context.tenant_id,
                    entity_id=entity_id,
                    occurred_at=self._clock(),
                    schema_version="d.audit.v1-proposed",
                    trace_id=context.trace_id,
                    correlation_id=parsed.intent.idempotency_key,
                    actor_id=context.principal_id,
                    action=operation,
                    result=status,
                    payload=AuditPayload(
                        parameter_digest=digest,
                        change_ref=parsed.change_ref,
                        before_digest=canonical_digest(existing.model_dump(mode="json"))
                        if existing
                        else None,
                        after_digest=canonical_digest(entity.model_dump(mode="json")),
                    ),
                )
                if isinstance(entity, PrincipalRecord):
                    repository.save_principal(entity)
                else:
                    repository.save_role(entity)
                repository.add_audit(
                    AuditRecord(
                        audit_ref=audit_ref,
                        event=event,
                        payload_digest=canonical_digest(event.model_dump(mode="json")),
                    )
                )
                receipt = MutationReceipt(
                    status=status,
                    data_kind="SYNTHETIC",
                    resource_id=entity_id,
                    revision=entity.revision,
                    audit_ref=audit_ref,
                )
                repository.add_request(
                    RequestRecord(
                        tenant_id=context.tenant_id,
                        operation=operation,
                        idempotency_key=parsed.intent.idempotency_key,
                        canonical_target=target,
                        payload_digest=digest,
                        state="COMPLETED",
                        receipt=receipt,
                    )
                )
            return receipt  # Only after transaction exit/commit confirmation.
        except CommitOutcomeUnknown:
            return MutationReceipt(status="UNKNOWN", data_kind="SYNTHETIC")
        except Exception:  # noqa: BLE001 -- persistence failure never becomes successful ACK
            return self._failure("AUDIT_UNAVAILABLE")

    def _principal_change(
        self,
        repository: SecurityRepository,
        context: IdentityContext,
        command: ManagementCommand,
        old: PrincipalRecord | None,
    ) -> PrincipalRecord | SecurityFailure:
        patch = command.patch.model_dump(exclude_unset=True) if command.patch else {}
        # Existing revoked memberships cannot prevent revoking a principal.
        roles = patch.get("role_ids", ())
        for role_id in roles:
            role = repository.get_role(role_id)
            if role is not None:
                role = RoleRecord.model_validate(role)
            if (
                role is None
                or role.tenant_id != context.tenant_id
                or role.role_id != role_id
                or role.revoked
            ):
                return self._failure("RESOURCE_NOT_VISIBLE")
        if old is None:
            return PrincipalRecord.model_validate(
                {
                    "tenant_id": context.tenant_id,
                    "principal_id": uuid4(),
                    "create_ref": command.intent.create_ref,
                    "revision": 1,
                    "identity_revision": 1,
                    "policy_revision": 1,
                    "revoked": False,
                    **patch,
                }
            )
        return copy_validated(
            old,
            **patch,
            revision=old.revision + 1,
            identity_revision=old.identity_revision + 1,
            policy_revision=old.policy_revision + 1,
            revoked=command.intent.mutation == "REVOKE",
        )

    def _role_change(
        self,
        repository: SecurityRepository,
        context: IdentityContext,
        command: ManagementCommand,
        old: RoleRecord | None,
    ) -> RoleRecord | SecurityFailure:
        adjusted = []
        for grant in command.grants or ():
            subject = repository.get_principal(grant.principal_id)
            if subject is not None:
                subject = PrincipalRecord.model_validate(subject)
            if (
                subject is None
                or subject.tenant_id != context.tenant_id
                or subject.principal_id != grant.principal_id
                or subject.revoked
                or subject.identity_revision != grant.identity_revision
                or subject.policy_revision != grant.policy_revision
            ):
                return self._failure("RESOURCE_NOT_VISIBLE")
            adjusted.append(
                copy_validated(grant, policy_revision=subject.policy_revision + 1)
                if old is not None and old.role_id in subject.role_ids
                else grant
            )
        if old is None:
            if command.intent.create_ref is None:
                return self._failure("VALIDATION_FAILED")
            return RoleRecord(
                tenant_id=context.tenant_id,
                role_id=uuid4(),
                create_ref=command.intent.create_ref,
                revision=1,
                revoked=False,
                grants=tuple(adjusted),
            )
        return copy_validated(
            old,
            revision=old.revision + 1,
            revoked=command.intent.mutation == "REVOKE",
            grants=tuple(adjusted),
        )

    def _m2_live(self) -> bool:
        return self._identity._admission is not None and "-M2-" in os.environ.get(
            "FERX_TASK_ID", ""
        )

    def _transaction_management(
        self,
        transaction: SecurityTransaction,
        context: IdentityContext,
        command: ManagementCommand,
        target: str,
        digest: str,
    ) -> ManagementPermit | SecurityFailure:
        if self._management is None:
            return self._failure("DEPENDENCY_UNAVAILABLE")
        callback = getattr(
            self._management, "authorize_management_in_transaction", None
        )
        if callable(callback):
            return ManagementPermit.model_validate(
                callback(transaction, context, command, target, digest)
            )
        if self._m2_live():
            return self._failure("DEPENDENCY_UNAVAILABLE")
        return ManagementPermit.model_validate(
            self._management.authorize_management(context, command, target, digest)
        )

    def _execution_identity(
        self,
        request: AuthenticationRequest,
        repository: SecurityRepository,
        context: IdentityContext,
    ) -> SecurityFailure | None:
        # Recheck token/current directory after waiting for the transaction lock.
        # Transient trace/time fields change on verification; authority fields may not.
        from .identity_directory import PostgresIdentityDirectory
        from .postgres import PostgresSecurityRepository

        session = (
            repository.session
            if (
                isinstance(repository, PostgresSecurityRepository)
                and isinstance(self._identity._directory, PostgresIdentityDirectory)
            )
            else None
        )
        latest = self._context(request, session=session)
        if isinstance(latest, SecurityFailure):
            return latest
        fields = (
            "tenant_id",
            "principal_id",
            "principal_kind",
            "department_scope",
            "identity_revision",
            "policy_revision",
        )
        if any(getattr(latest, field) != getattr(context, field) for field in fields):
            return self._failure("IDENTITY_INVALID")
        if not self._current_identity(repository, context):
            return self._failure("IDENTITY_INVALID")
        now = TypeAdapter[datetime](UtcTime).validate_python(self._clock())
        if not latest.verified_at <= now < latest.expires_at:
            return self._failure("IDENTITY_INVALID")
        return None

    @staticmethod
    def _current_identity(
        repository: SecurityRepository, context: IdentityContext
    ) -> bool:
        principal = repository.get_principal(context.principal_id)
        if principal is None:
            return False
        principal = PrincipalRecord.model_validate(principal)
        return (
            principal.tenant_id == context.tenant_id
            and principal.principal_id == context.principal_id
            and principal.principal_kind == context.principal_kind
            and principal.department_scope == context.department_scope
            and not principal.revoked
            and principal.identity_revision == context.identity_revision
            and principal.policy_revision == context.policy_revision
        )

    def _evidence_permit(
        self,
        context: IdentityContext,
        operation: str,
        entity_id: UUID | None,
        digest: str,
        *,
        transaction: object | None = None,
    ) -> SecurityFailure | None:
        if self._evidence is None:
            return self._failure("DEPENDENCY_UNAVAILABLE")
        callback = getattr(self._evidence, "authorize_evidence_in_transaction", None)
        if transaction is not None and callable(callback):
            raw = callback(transaction, context, operation, entity_id, digest)
        elif transaction is not None and self._m2_live():
            return self._failure("DEPENDENCY_UNAVAILABLE")
        else:
            raw = self._evidence.authorize_evidence(
                context, operation, entity_id, digest
            )
        permit = EvidencePermit.model_validate(raw)
        if permit.decision == "UNAVAILABLE":
            return self._failure("DEPENDENCY_UNAVAILABLE")
        if (
            permit.decision != "ALLOW"
            or not permit.object_binding_verified
            or not permit.approval_reference_verified
            or permit.tenant_id != context.tenant_id
            or permit.principal_id != context.principal_id
            or permit.operation != operation
            or permit.entity_id != entity_id
            or permit.payload_digest != digest
            or permit.identity_revision != context.identity_revision
            or permit.policy_revision != context.policy_revision
        ):
            return self._failure("PERMISSION_DENIED")
        return None

    def append_audit(
        self, request: object
    ) -> AuditRecord | MutationReceipt | SecurityFailure:
        try:
            parsed = AuditAppendRequest.model_validate(request)
        except (ValidationError, ValueError, TypeError):
            return self._failure("VALIDATION_FAILED")
        if self._uow is None or self._evidence is None:
            return self._failure("AUDIT_UNAVAILABLE")
        try:
            context = self._context(parsed)
            if isinstance(context, SecurityFailure):
                return context
            if parsed.event.tenant_id != context.tenant_id:
                return self._failure("RESOURCE_NOT_VISIBLE")
            if parsed.event.actor_id != context.principal_id:
                return self._failure("PERMISSION_DENIED")
            digest = canonical_digest(parsed.event.model_dump(mode="json"))
            error = self._evidence_permit(
                context, "append_audit", parsed.event.entity_id, digest
            )
            if error:
                return error
            with self._uow.open(context) as tx:
                if tx.tenant_id != context.tenant_id:
                    return self._failure("DEPENDENCY_UNAVAILABLE")
                tx.repository.lock_request_target(
                    "append_audit", parsed.event_id, str(parsed.event_id)
                )
                error = self._evidence_permit(
                    context,
                    "append_audit",
                    parsed.event.entity_id,
                    digest,
                    transaction=tx,
                )
                if error:
                    return error
                error = self._execution_identity(parsed, tx.repository, context)
                if error:
                    return error
                existing = tx.repository.get_audit(parsed.event_id)
                if existing:
                    existing = AuditRecord.model_validate(existing)
                    if (
                        existing.event.tenant_id != context.tenant_id
                        or existing.event.event_id != parsed.event_id
                    ):
                        return self._failure("RESOURCE_NOT_VISIBLE")
                    return (
                        existing
                        if existing.payload_digest == digest
                        else self._failure("IDEMPOTENCY_CONFLICT")
                    )
                record = AuditRecord(
                    audit_ref=uuid4(), event=parsed.event, payload_digest=digest
                )
                tx.repository.add_audit(record)
            return record
        except CommitOutcomeUnknown:
            return MutationReceipt(status="UNKNOWN", data_kind="SYNTHETIC")
        except Exception:  # noqa: BLE001 -- no audit success before commit
            return self._failure("AUDIT_UNAVAILABLE")

    def query_audit(self, request: object) -> AuditPage | SecurityFailure:
        try:
            parsed = AuditQuery.model_validate(request)
        except (ValidationError, ValueError, TypeError):
            return self._failure("VALIDATION_FAILED")
        if self._uow is None or self._evidence is None:
            return self._failure("DEPENDENCY_UNAVAILABLE")
        try:
            context = self._context(parsed)
            if isinstance(context, SecurityFailure):
                return context
            digest = canonical_digest(
                {
                    "action": parsed.action,
                    "after_event_id": str(parsed.after_event_id)
                    if parsed.after_event_id
                    else None,
                    "limit": parsed.limit,
                }
            )
            error = self._evidence_permit(context, "query_audit", None, digest)
            if error:
                return error
            with self._uow.open(context) as tx:
                if tx.tenant_id != context.tenant_id:
                    return self._failure("DEPENDENCY_UNAVAILABLE")
                error = self._evidence_permit(
                    context, "query_audit", None, digest, transaction=tx
                )
                if error:
                    return error
                error = self._execution_identity(parsed, tx.repository, context)
                if error:
                    return error
                records = tuple(
                    AuditRecord.model_validate(x)
                    for x in islice(
                        tx.repository.query_audits(
                            parsed.action, parsed.after_event_id, parsed.limit + 1
                        ),
                        parsed.limit + 2,
                    )
                )
                ids = [x.event.event_id.int for x in records]
                if (
                    len(records) > parsed.limit + 1
                    or ids != sorted(set(ids))
                    or any(
                        x.event.tenant_id != context.tenant_id
                        or (
                            parsed.action is not None
                            and x.event.action != parsed.action
                        )
                        or (
                            parsed.after_event_id is not None
                            and x.event.event_id.int <= parsed.after_event_id.int
                        )
                        for x in records
                    )
                ):
                    return self._failure("DEPENDENCY_UNAVAILABLE")
            page = records[: parsed.limit]
            return AuditPage(
                data=page,
                request_id=uuid4(),
                cursor=page[-1].event.event_id if len(records) > parsed.limit else None,
                has_next=len(records) > parsed.limit,
                data_kind="SYNTHETIC",
            )
        except Exception:  # noqa: BLE001 -- backend failure is not an empty list
            return self._failure("DEPENDENCY_UNAVAILABLE")

    def record_change(
        self, request: object
    ) -> ChangeReceipt | MutationReceipt | SecurityFailure:
        try:
            parsed = ChangeRequest.model_validate(request)
        except (ValidationError, ValueError, TypeError):
            return self._failure("VALIDATION_FAILED")
        if parsed.change_scope == "PLATFORM":
            return self._failure("DEPENDENCY_UNAVAILABLE")
        if self._uow is None or self._evidence is None:
            return self._failure("AUDIT_UNAVAILABLE")
        try:
            context = self._context(parsed)
            if isinstance(context, SecurityFailure):
                return context
            payload = parsed.model_dump(
                mode="json",
                exclude={"authentication_material", "issuer_audience_policy_ref"},
            )
            payload.update(
                tenant_id=str(context.tenant_id), actor_id=str(context.principal_id)
            )
            payload["requirements"] = sorted(payload["requirements"])
            digest = canonical_digest(payload)
            error = self._evidence_permit(context, "record_change", None, digest)
            if error:
                return error
            with self._uow.open(context) as tx:
                if tx.tenant_id != context.tenant_id:
                    return self._failure("DEPENDENCY_UNAVAILABLE")
                tx.repository.lock_request_target(
                    "record_change", parsed.change_id, str(parsed.change_id)
                )
                error = self._evidence_permit(
                    context, "record_change", None, digest, transaction=tx
                )
                if error:
                    return error
                error = self._execution_identity(parsed, tx.repository, context)
                if error:
                    return error
                old = tx.repository.get_change(parsed.change_id)
                if old:
                    old = ChangeRecord.model_validate(old)
                    if (
                        old.tenant_id != context.tenant_id
                        or old.change_id != parsed.change_id
                        or old.actor_id != context.principal_id
                    ):
                        return self._failure("RESOURCE_NOT_VISIBLE")
                    return (
                        ChangeReceipt(
                            change_ref=old.record_ref,
                            audit_ref=old.audit_ref,
                            replayed=True,
                            data_kind="SYNTHETIC",
                        )
                        if old.payload_digest == digest
                        else self._failure("IDEMPOTENCY_CONFLICT")
                    )
                event = AuditEvent(
                    event_id=uuid4(),
                    event_type="security.change",
                    tenant_id=context.tenant_id,
                    entity_id=None,
                    occurred_at=self._clock(),
                    schema_version="d.audit.v1-proposed",
                    trace_id=context.trace_id,
                    correlation_id=parsed.change_id,
                    actor_id=context.principal_id,
                    action="change.record",
                    result="RECORDED",
                    payload=AuditPayload(
                        parameter_digest=digest, reason_ref=parsed.reason_ref
                    ),
                )
                audit_ref = uuid4()
                tx.repository.add_audit(
                    AuditRecord(
                        audit_ref=audit_ref,
                        event=event,
                        payload_digest=canonical_digest(event.model_dump(mode="json")),
                    )
                )
                record = ChangeRecord(
                    tenant_id=context.tenant_id,
                    change_id=parsed.change_id,
                    actor_id=context.principal_id,
                    payload_digest=digest,
                    audit_ref=audit_ref,
                    record_ref=uuid4(),
                    reason_ref=parsed.reason_ref,
                    requirements=parsed.requirements,
                    base_commit=parsed.base_commit,
                    source_commit=parsed.source_commit,
                    approval_ref=parsed.approval_ref,
                )
                tx.repository.add_change(record)
            return ChangeReceipt(
                change_ref=record.record_ref,
                audit_ref=audit_ref,
                replayed=False,
                data_kind="SYNTHETIC",
            )
        except CommitOutcomeUnknown:
            return MutationReceipt(status="UNKNOWN", data_kind="SYNTHETIC")
        except Exception:  # noqa: BLE001 -- append-only change and audit share one unit of work
            return self._failure("AUDIT_UNAVAILABLE")

    def _reference[T: AuthenticationRequest](
        self, request: object, model: type[T]
    ) -> ReferenceResult | SecurityFailure:
        try:
            parsed = model.model_validate(request)
        except (ValidationError, ValueError, TypeError):
            return self._failure("VALIDATION_FAILED")
        if self._references is None:
            return self._failure("DEPENDENCY_UNAVAILABLE")
        try:
            context = self._context(parsed)
            if isinstance(context, SecurityFailure):
                return context
            now = TypeAdapter[datetime](UtcTime).validate_python(self._clock())
            return self._references.evaluate(context, parsed, now)
        except Exception:  # noqa: BLE001 -- no secrets/reference provider details in errors
            return self._failure("DEPENDENCY_UNAVAILABLE")

    def validate_approval_binding(
        self, request: object = None
    ) -> ReferenceResult | SecurityFailure:
        return self._reference(request, ApprovalRequest)

    def validate_secret_reference(
        self, request: object = None
    ) -> ReferenceResult | SecurityFailure:
        return self._reference(request, SecretRequest)

    def evaluate_data_release(
        self, request: object = None
    ) -> ReferenceResult | SecurityFailure:
        return self._reference(request, ReleaseRequest)
