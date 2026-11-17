"""Credential-bound public D ports for P1 consumers; no consumer-table reads.

Caller references are resolved by the owning module, never hashed into UUIDs.
Audit writes join the supplied PostgreSQL transaction and never commit it.
Offline checks have no runtime authority. Admitted, current PostgreSQL policy
can issue a RESTRICTED_DEV runtime permission; this never authorizes production.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Annotated, Literal, Protocol
from uuid import UUID, uuid4

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from .application import SecurityApplication
from .dev import DevRuntimeAdmission
from .identity import AuthenticationRequest, IdentityVerification
from .management import AuditEvent, canonical_digest
from .policy_source import VocabularySnapshot
from .types import (
    IdentityContext,
    InternalId,
    ResourceRef,
    Revision,
    SecurityFailure,
    Symbol,
    ValueModel,
)

L_PROFILE_FIELDS = (
    "tenant_id",
    "profile_id",
    "revision",
    "deployment_class",
    "data_origin",
    "display_name",
    "mode",
    "module_selection",
    "responsibility_routes",
    "term_examples",
)


class P1ConsumerVocabulary:
    """Finite E/F/L action definitions; no grants, identities or object ownership.

    L permissions target its tenant profile namespace, including first publish.
    The L owner must resolve that namespace independently of a profile row.
    Its metadata revision is not the draft/profile CAS revision.
    """

    def read_actions(self) -> VocabularySnapshot:
        definitions = (
            (
                "integration.connector",
                "integration.read",
                "READ",
                ("connector_record",),
            ),
            (
                "integration.connector",
                "integration.write",
                "MUTATE",
                ("connector_record",),
            ),
            (
                "integration.connector",
                "integration.reconcile",
                "MUTATE",
                ("connector_record",),
            ),
            ("ops.runtime", "ops.telemetry.read", "READ", ("runtime_status",)),
            ("ops.runtime", "ops.diagnostic.read", "READ", ("runtime_status",)),
            ("instance_profile", "l.instance_profile.read", "READ", L_PROFILE_FIELDS),
            (
                "instance_profile",
                "l.instance_profile.publish",
                "MUTATE",
                L_PROFILE_FIELDS,
            ),
        )
        return VocabularySnapshot.model_validate(
            {
                "revision": 1,
                "actions": [
                    {
                        "object_type": kind,
                        "action": action,
                        "effect": effect,
                        "fields": fields,
                    }
                    for kind, action, effect, fields in definitions
                ],
            }
        )


class ConsumerResourceBinding(ValueModel):
    resource_ref: Annotated[str, Field(min_length=1, max_length=256)]
    resource: ResourceRef
    resource_revision: Revision


class ConsumerResourcePort(Protocol):
    def resolve_reference(
        self, tenant_id: UUID, context: IdentityContext, resource_ref: str
    ) -> ConsumerResourceBinding | None: ...


class ConsumerDecision(ValueModel):
    decision: Literal["ALLOW", "DENY", "UNAVAILABLE"]
    source: Literal["SYNTHETIC_D_CURRENT_PERMISSION"] = "SYNTHETIC_D_CURRENT_PERMISSION"
    runtime_authorization: StrictBool = False
    authorization_scope: Literal["NONE", "RESTRICTED_DEV"] = "NONE"
    authorized_task_id: str | None = None
    tenant_id: InternalId | None = None
    principal_id: InternalId | None = None
    action: Symbol
    resource_ref: Annotated[str, Field(min_length=1, max_length=256)]
    allowed_fields: tuple[Symbol, ...] = ()
    identity_revision: Revision | None = None
    policy_revision: Revision | None = None
    resource_revision: Revision | None = None
    vocabulary_revision: Revision | None = None

    @model_validator(mode="after")
    def runtime_binding(self) -> ConsumerDecision:
        if self.runtime_authorization != (self.authorization_scope == "RESTRICTED_DEV"):
            raise ValueError("runtime scope mismatch")
        if self.runtime_authorization and (
            self.decision != "ALLOW" or not self.authorized_task_id
        ):
            raise ValueError("current DEV ALLOW required")
        return self


class ConsumerPorts:
    """Bind actual credentials once; reverify them on every identity/decision/audit call."""

    def __init__(
        self,
        application: SecurityApplication,
        resources: ConsumerResourcePort | None = None,
    ) -> None:
        self._application, self._resources = application, resources

    def bind(self, credentials: object) -> BoundConsumer:
        return BoundConsumer(self, AuthenticationRequest.model_validate(credentials))


class BoundConsumer:
    def __init__(
        self, ports: ConsumerPorts, credentials: AuthenticationRequest
    ) -> None:
        self._ports, self._credentials = ports, credentials

    def verify_identity(self) -> IdentityVerification:
        return self._ports._application.verify_identity(self._credentials)

    def _context(
        self,
        *,
        session: Session | None = None,
        cursor: psycopg.Cursor[tuple[object, ...]] | None = None,
    ) -> IdentityContext:
        context = self._ports._application._context(
            self._credentials, session=session, cursor=cursor
        )
        if isinstance(context, SecurityFailure):
            raise ValueError("current D identity unavailable")  # noqa: TRY004 -- actual verification failure
        return context

    def decide(
        self,
        action: str,
        resource_ref: str,
        requested_fields: object,
        *,
        tenant_id: UUID | None = None,
        principal_id: UUID | None = None,
        expected_resource_revision: int | None = None,
    ) -> ConsumerDecision:
        # Validate the envelope even on closed paths. No token enters a receipt.
        closed = ConsumerDecision(
            decision="UNAVAILABLE", action=action, resource_ref=resource_ref
        )
        try:
            context = self._context()
            if (
                tenant_id is not None
                and tenant_id != context.tenant_id
                or principal_id is not None
                and principal_id != context.principal_id
            ):
                return closed.model_copy(update={"decision": "DENY"})
            owner = self._ports._resources
            if owner is None:
                return closed
            raw = owner.resolve_reference(context.tenant_id, context, resource_ref)
            if raw is None:
                return closed.model_copy(update={"decision": "DENY"})
            binding = ConsumerResourceBinding.model_validate(raw)
            if binding.resource_ref != resource_ref:
                return closed
            if expected_resource_revision is not None and (
                type(expected_resource_revision) is not int
                or expected_resource_revision != binding.resource_revision
            ):
                return closed.model_copy(update={"decision": "DENY"})
            result = self._ports._application.authorize_action(
                {
                    **self._credentials.model_dump(),
                    "authorization": {
                        "principal_ref": context.principal_id,
                        "resource_ref": binding.resource,
                        "action": action,
                        "requested_fields": requested_fields,
                        "expected_identity_revision": context.identity_revision,
                        "expected_policy_revision": context.policy_revision,
                        "expected_resource_revision": binding.resource_revision,
                    },
                }
            )
            if result.decision != "ALLOW":
                return closed.model_copy(update={"decision": result.decision})
            runtime = False
            from .policy_source import RepositoryPolicySource
            from .postgres import PostgresSecurityUnitOfWork

            admission = self._ports._application._identity._admission
            policies = self._ports._application._policies
            if admission is not None and isinstance(policies, RepositoryPolicySource):
                policy_uow = policies._uow
                if (
                    isinstance(policy_uow, PostgresSecurityUnitOfWork)
                    and policy_uow._admission is admission
                ):
                    admission.require_current()
                    runtime = True
            return ConsumerDecision(
                runtime_authorization=runtime,
                authorization_scope="RESTRICTED_DEV" if runtime else "NONE",
                authorized_task_id=os.environ.get("FERX_TASK_ID") if runtime else None,
                decision="ALLOW",
                action=action,
                resource_ref=resource_ref,
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                allowed_fields=result.allowed_fields,
                identity_revision=result.identity_revision,
                policy_revision=result.policy_revision,
                resource_revision=result.resource_revision,
                vocabulary_revision=result.vocabulary_revision,
            )
        except Exception:  # noqa: BLE001 -- sanitize all provider failures
            return closed

    def append(self, transaction: object, event: object) -> str:
        """E/F/L AuditAppender shape. Raises on failure; caller must roll back.

        This is an append receipt in the still-open transaction, not a commit ACK.
        event.entity_id is an owner-confirmed entity UUID or None, not an event ID.
        A trusted tenant namespace can be the F diagnostic entity; no invented ID.
        """
        from .identity_directory import PostgresIdentityDirectory

        directory = self._ports._application._identity._directory
        # Only the concrete admitted directory can reuse a physical transaction;
        # synthetic unit identity providers keep their explicit offline contract.
        session = (
            transaction
            if isinstance(transaction, Session)
            and isinstance(directory, PostgresIdentityDirectory)
            else None
        )
        cursor = (
            transaction
            if isinstance(transaction, psycopg.Cursor)
            and isinstance(directory, PostgresIdentityDirectory)
            else None
        )
        context = self._context(session=session, cursor=cursor)
        parsed = AuditEvent.model_validate(event)
        if (
            parsed.tenant_id != context.tenant_id
            or parsed.actor_id != context.principal_id
        ):
            raise ValueError("audit identity/tenant mismatch")
        digest = canonical_digest(parsed.model_dump(mode="json"))
        app = self._ports._application
        from .postgres import PostgresSecurityRepository, PostgresTransaction

        evidence_transaction: object = transaction
        if isinstance(transaction, Session):
            evidence_transaction = PostgresTransaction(
                context.tenant_id,
                PostgresSecurityRepository(transaction, context.tenant_id),
            )
        if app._evidence_permit(
            context,
            "append_audit",
            parsed.entity_id,
            digest,
            transaction=evidence_transaction,
        ):
            raise ValueError("current D audit authority unavailable")
        admission = app._identity._admission or DevRuntimeAdmission()
        if isinstance(transaction, Session):
            return self._append_session(transaction, parsed, digest, context, admission)
        if isinstance(transaction, psycopg.Cursor):
            return self._append_cursor(transaction, parsed, digest, context, admission)
        raise TypeError("active SQLAlchemy Session or psycopg Cursor required")

    def _append_session(
        self,
        session: Session,
        event: AuditEvent,
        digest: str,
        context: IdentityContext,
        admission: DevRuntimeAdmission,
    ) -> str:
        if not session.in_transaction() or not session.is_active:
            raise ValueError("active caller transaction required")
        admission.verify_session(session)
        if session.scalar(text("SELECT current_setting('ferx.tenant_id',true)")) != str(
            context.tenant_id
        ):
            raise ValueError("caller transaction tenant mismatch")
        row = session.execute(
            text(
                "SELECT kind,department_scope,identity_revision,policy_revision,revoked "
                "FROM d_principals WHERE tenant_id=:t AND principal_id=:p FOR SHARE"
            ),
            {"t": context.tenant_id, "p": context.principal_id},
        ).one_or_none()
        BoundConsumer._current_principal(row, context)
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
            {"k": f"d.audit:{context.tenant_id}:{event.event_id}"},
        )
        from .identity_directory import PostgresIdentityDirectory

        latest = (
            self._context(session=session)
            if isinstance(
                self._ports._application._identity._directory, PostgresIdentityDirectory
            )
            else self._context()
        )
        if any(
            getattr(latest, name) != getattr(context, name)
            for name in (
                "tenant_id",
                "principal_id",
                "identity_revision",
                "policy_revision",
                "department_scope",
            )
        ):
            raise ValueError("audit identity changed at execution")
        admission.require_current()
        from .postgres import PostgresSecurityRepository, PostgresTransaction

        transaction = PostgresTransaction(
            context.tenant_id, PostgresSecurityRepository(session, context.tenant_id)
        )
        if self._ports._application._evidence_permit(
            latest, "append_audit", event.entity_id, digest, transaction=transaction
        ):
            raise ValueError("audit authority changed at execution")
        old = session.execute(
            text(
                "SELECT audit_ref,payload_digest FROM d_audit_events WHERE tenant_id=:t AND event_id=:e"
            ),
            {"t": context.tenant_id, "e": event.event_id},
        ).one_or_none()
        if old is not None:
            return BoundConsumer._replay(old, digest)
        from .management import AuditRecord
        from .postgres import PostgresSecurityRepository

        record = AuditRecord(audit_ref=uuid4(), event=event, payload_digest=digest)
        PostgresSecurityRepository(session, context.tenant_id).add_audit(record)
        return str(record.audit_ref)

    @staticmethod
    def _current_principal(
        row: Sequence[object] | None, context: IdentityContext
    ) -> None:
        if row is None or tuple(row) != (
            context.principal_kind,
            [str(x) for x in context.department_scope],
            context.identity_revision,
            context.policy_revision,
            False,
        ):
            raise ValueError("audit principal changed")

    @staticmethod
    def _replay(row: Sequence[object], digest: str) -> str:
        reference, original = row
        if original != digest:
            raise ValueError("audit event idempotency conflict")
        return str(reference)

    def _append_cursor(
        self,
        cursor: psycopg.Cursor[tuple[object, ...]],
        event: AuditEvent,
        digest: str,
        context: IdentityContext,
        admission: DevRuntimeAdmission,
    ) -> str:
        connection = cursor.connection
        if (
            cursor.closed
            or connection.closed
            or connection.autocommit
            or (connection.info.transaction_status != TransactionStatus.INTRANS)
        ):
            raise ValueError("active caller transaction required")
        admission.require_current()
        cursor.execute(
            "SELECT current_database(),current_user,session_user,"
            "current_setting('server_version_num')::int/10000,"
            "rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,"
            "pg_has_role(current_user,'ferx_business_owner','MEMBER'),"
            "has_database_privilege(current_user,current_database(),'TEMP') "
            "FROM pg_roles WHERE rolname=current_user"
        )
        if cursor.fetchone() != (
            "ferx_business_dev",
            "ferx_business_runtime",
            "ferx_business_runtime",
            17,
            False,
            False,
            False,
            False,
            False,
            False,
        ):
            raise ValueError("admitted D connection required")
        cursor.execute(
            "SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,pg_get_userbyid(c.relowner) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relname IN "
            "('d_principals','d_roles','d_principal_roles','d_grants',"
            "'d_security_requests','d_audit_events','d_change_records')"
        )
        rows = cursor.fetchall()
        if len(rows) != 7 or any(
            tuple(row[1:]) != (True, True, "ferx_business_owner") for row in rows
        ):
            raise ValueError("forced D RLS required")
        cursor.execute("SELECT current_setting('ferx.tenant_id',true)")
        if cursor.fetchone() != (str(context.tenant_id),):
            raise ValueError("caller transaction tenant mismatch")
        cursor.execute(
            "SELECT kind,department_scope,identity_revision,policy_revision,revoked "
            "FROM d_principals WHERE tenant_id=%s AND principal_id=%s FOR SHARE",
            (context.tenant_id, context.principal_id),
        )
        BoundConsumer._current_principal(cursor.fetchone(), context)
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"d.audit:{context.tenant_id}:{event.event_id}",),
        )
        from .identity_directory import PostgresIdentityDirectory

        latest = (
            self._context(cursor=cursor)
            if isinstance(
                self._ports._application._identity._directory, PostgresIdentityDirectory
            )
            else self._context()
        )
        if any(
            getattr(latest, name) != getattr(context, name)
            for name in (
                "tenant_id",
                "principal_id",
                "identity_revision",
                "policy_revision",
                "department_scope",
            )
        ):
            raise ValueError("audit identity changed at execution")
        admission.require_current()
        if self._ports._application._evidence_permit(
            latest, "append_audit", event.entity_id, digest, transaction=cursor
        ):
            raise ValueError("audit authority changed at execution")
        cursor.execute(
            "SELECT audit_ref,payload_digest FROM d_audit_events WHERE tenant_id=%s AND event_id=%s",
            (context.tenant_id, event.event_id),
        )
        old = cursor.fetchone()
        if old is not None:
            return BoundConsumer._replay(old, digest)
        reference = uuid4()
        cursor.execute(
            "INSERT INTO d_audit_events(tenant_id,event_id,audit_ref,action,occurred_at,payload_digest,payload) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (
                context.tenant_id,
                event.event_id,
                reference,
                event.action,
                event.occurred_at,
                digest,
                Jsonb(event.model_dump(mode="json")),
            ),
        )
        return str(reference)
