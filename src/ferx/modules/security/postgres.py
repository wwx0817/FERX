"""PostgreSQL repositories/transaction adapter; no engine, connection URL or DDL."""

import hashlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.orm import Session

from .dev import DevRuntimeAdmission
from .management import (
    AuditRecord,
    ChangeRecord,
    PrincipalRecord,
    RequestRecord,
    RoleRecord,
)
from .models import (
    AuditModel,
    ChangeModel,
    GrantModel,
    PrincipalModel,
    PrincipalRoleModel,
    RequestModel,
    RoleModel,
)
from .repository import CommitOutcomeUnknown
from .types import IdentityContext


class PostgresSecurityRepository:
    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self.session, self.tenant_id = session, tenant_id

    def _tenant(self, tenant_id: UUID) -> None:
        if tenant_id != self.tenant_id:
            raise ValueError("repository tenant mismatch")

    def lock_request_target(self, operation: str, key: UUID, target: str) -> None:
        # Always lock target before request. Distinct tenants have distinct locks.
        for value in [
            f"target:{self.tenant_id}:{operation}:{target}",
            f"request:{self.tenant_id}:{operation}:{key}",
        ]:
            number = int.from_bytes(
                hashlib.sha256(value.encode()).digest()[:8], signed=True
            )
            self.session.execute(select(func.pg_advisory_xact_lock(number)))

    def get_request(self, operation: str, key: UUID) -> RequestRecord | None:
        # Immutable ledger: SELECT/INSERT only. Writers serialize via the original-key
        # transaction advisory lock; a row lock would require an UPDATE grant.
        row = self.session.scalar(
            select(RequestModel).where(
                RequestModel.tenant_id == self.tenant_id,
                RequestModel.operation == operation,
                RequestModel.idempotency_key == key,
            )
        )
        if row is None:
            return None
        record = RequestRecord.model_validate(
            {
                "tenant_id": row.tenant_id,
                "operation": row.operation,
                "idempotency_key": row.idempotency_key,
                "canonical_target": row.canonical_target,
                "payload_digest": row.payload_digest,
                "state": row.state,
                "receipt": row.receipt,
            }
        )
        if record.receipt.audit_ref != row.audit_ref:
            raise ValueError("request audit reference mismatch")
        return record

    def unresolved_target(self, operation: str, target: str) -> bool:
        return (
            self.session.scalar(
                select(RequestModel.idempotency_key)
                .where(
                    RequestModel.tenant_id == self.tenant_id,
                    RequestModel.operation == operation,
                    RequestModel.canonical_target == target,
                    RequestModel.state == "UNKNOWN",
                )
                .limit(1)
            )
            is not None
        )

    def add_request(self, record: RequestRecord) -> None:
        record = RequestRecord.model_validate(record)
        self._tenant(record.tenant_id)
        self.session.add(
            RequestModel(
                tenant_id=self.tenant_id,
                operation=record.operation,
                idempotency_key=record.idempotency_key,
                canonical_target=record.canonical_target,
                payload_digest=record.payload_digest,
                state=record.state,
                receipt=record.receipt.model_dump(mode="json"),
                audit_ref=record.receipt.audit_ref,
            )
        )
        self.session.flush()

    def get_principal(self, principal_id: UUID) -> PrincipalRecord | None:
        row = self.session.scalar(
            select(PrincipalModel)
            .where(
                PrincipalModel.tenant_id == self.tenant_id,
                PrincipalModel.principal_id == principal_id,
            )
            .with_for_update()
        )
        if row is None:
            return None
        roles = self.session.scalars(
            select(PrincipalRoleModel.role_id)
            .where(
                PrincipalRoleModel.tenant_id == self.tenant_id,
                PrincipalRoleModel.principal_id == principal_id,
            )
            .order_by(PrincipalRoleModel.role_id)
        ).all()
        return PrincipalRecord.model_validate(
            {
                "tenant_id": row.tenant_id,
                "principal_id": row.principal_id,
                "create_ref": row.create_ref,
                "principal_kind": row.kind,
                "issuer": row.issuer,
                "subject": row.subject,
                "department_scope": row.department_scope,
                "role_ids": list(roles),
                "revision": row.revision,
                "identity_revision": row.identity_revision,
                "policy_revision": row.policy_revision,
                "revoked": row.revoked,
            }
        )

    def principal_by_ref(self, create_ref: str) -> PrincipalRecord | None:
        key = self.session.scalar(
            select(PrincipalModel.principal_id).where(
                PrincipalModel.tenant_id == self.tenant_id,
                PrincipalModel.create_ref == create_ref,
            )
        )
        return None if key is None else self.get_principal(key)

    def save_principal(self, record: PrincipalRecord) -> None:
        record = PrincipalRecord.model_validate(record)
        self._tenant(record.tenant_id)
        values = {
            "create_ref": record.create_ref,
            "kind": record.principal_kind,
            "issuer": record.issuer,
            "subject": record.subject,
            "department_scope": [str(x) for x in record.department_scope],
            "revision": record.revision,
            "identity_revision": record.identity_revision,
            "policy_revision": record.policy_revision,
            "revoked": record.revoked,
        }
        if record.revision == 1:
            self.session.add(
                PrincipalModel(
                    tenant_id=self.tenant_id, principal_id=record.principal_id, **values
                )
            )
            self.session.flush()
        else:
            result = self.session.execute(
                update(PrincipalModel)
                .where(
                    PrincipalModel.tenant_id == self.tenant_id,
                    PrincipalModel.principal_id == record.principal_id,
                    PrincipalModel.revision == record.revision - 1,
                )
                .values(**values)
            )
            if not isinstance(result, CursorResult) or result.rowcount != 1:
                raise ValueError("principal CAS conflict")
        self.session.execute(
            delete(PrincipalRoleModel).where(
                PrincipalRoleModel.tenant_id == self.tenant_id,
                PrincipalRoleModel.principal_id == record.principal_id,
            )
        )
        for role_id in record.role_ids:
            self.session.add(
                PrincipalRoleModel(
                    tenant_id=self.tenant_id,
                    principal_id=record.principal_id,
                    role_id=role_id,
                )
            )
        self.session.flush()

    def get_role(self, role_id: UUID) -> RoleRecord | None:
        row = self.session.scalar(
            select(RoleModel)
            .where(RoleModel.tenant_id == self.tenant_id, RoleModel.role_id == role_id)
            .with_for_update()
        )
        if row is None:
            return None
        grants = self.session.scalars(
            select(GrantModel.payload)
            .where(
                GrantModel.tenant_id == self.tenant_id, GrantModel.role_id == role_id
            )
            .order_by(GrantModel.grant_id)
        ).all()
        return RoleRecord.model_validate(
            {
                "tenant_id": row.tenant_id,
                "role_id": row.role_id,
                "create_ref": row.create_ref,
                "revision": row.revision,
                "revoked": row.revoked,
                "grants": list(grants),
            }
        )

    def role_by_ref(self, create_ref: str) -> RoleRecord | None:
        key = self.session.scalar(
            select(RoleModel.role_id).where(
                RoleModel.tenant_id == self.tenant_id,
                RoleModel.create_ref == create_ref,
            )
        )
        return None if key is None else self.get_role(key)

    def save_role(self, record: RoleRecord) -> None:
        record = RoleRecord.model_validate(record)
        self._tenant(record.tenant_id)
        values = {
            "create_ref": record.create_ref,
            "revision": record.revision,
            "revoked": record.revoked,
        }
        if record.revision == 1:
            self.session.add(
                RoleModel(tenant_id=self.tenant_id, role_id=record.role_id, **values)
            )
            self.session.flush()
        else:
            result = self.session.execute(
                update(RoleModel)
                .where(
                    RoleModel.tenant_id == self.tenant_id,
                    RoleModel.role_id == record.role_id,
                    RoleModel.revision == record.revision - 1,
                )
                .values(**values)
            )
            if not isinstance(result, CursorResult) or result.rowcount != 1:
                raise ValueError("role CAS conflict")
        self.session.execute(
            delete(GrantModel).where(
                GrantModel.tenant_id == self.tenant_id,
                GrantModel.role_id == record.role_id,
            )
        )
        # Revoke/update invalidates current policy revisions of linked subjects.
        affected = select(PrincipalRoleModel.principal_id).where(
            PrincipalRoleModel.tenant_id == self.tenant_id,
            PrincipalRoleModel.role_id == record.role_id,
        )
        self.session.execute(
            update(PrincipalModel)
            .where(
                PrincipalModel.tenant_id == self.tenant_id,
                PrincipalModel.principal_id.in_(affected),
            )
            .values(policy_revision=PrincipalModel.policy_revision + 1)
        )
        for grant in record.grants:
            self.session.add(
                GrantModel(
                    tenant_id=self.tenant_id,
                    grant_id=uuid4(),
                    role_id=record.role_id,
                    principal_id=grant.principal_id,
                    payload=grant.model_dump(mode="json"),
                )
            )
        self.session.flush()

    def _audit_record(self, row: AuditModel) -> AuditRecord:
        self._tenant(row.tenant_id)
        record = AuditRecord.model_validate(
            {
                "audit_ref": row.audit_ref,
                "event": row.payload,
                "payload_digest": row.payload_digest,
            }
        )
        if (
            record.event.tenant_id != row.tenant_id
            or record.event.event_id != row.event_id
            or record.event.action != row.action
            or record.event.occurred_at != row.occurred_at
        ):
            raise ValueError("audit row/event binding mismatch")
        return record

    def get_audit(self, event_id: UUID) -> AuditRecord | None:
        row = self.session.scalar(
            select(AuditModel).where(
                AuditModel.tenant_id == self.tenant_id, AuditModel.event_id == event_id
            )
        )
        if row is None:
            return None
        record = self._audit_record(row)
        if record.event.event_id != event_id:
            raise ValueError("audit lookup mismatch")
        return record

    def add_audit(self, record: AuditRecord) -> None:
        record = AuditRecord.model_validate(record)
        self._tenant(record.event.tenant_id)
        self.session.add(
            AuditModel(
                tenant_id=self.tenant_id,
                event_id=record.event.event_id,
                audit_ref=record.audit_ref,
                action=record.event.action,
                occurred_at=record.event.occurred_at,
                payload_digest=record.payload_digest,
                payload=record.event.model_dump(mode="json"),
            )
        )
        self.session.flush()

    def query_audits(
        self, action: str | None, after_event_id: UUID | None, limit: int
    ) -> Sequence[AuditRecord]:
        if type(limit) is not int or not 1 <= limit <= 201:
            raise ValueError("bounded audit limit required")
        query = select(AuditModel).where(AuditModel.tenant_id == self.tenant_id)
        if action is not None:
            query = query.where(AuditModel.action == action)
        if after_event_id is not None:
            query = query.where(AuditModel.event_id > after_event_id)
        rows = self.session.scalars(
            query.order_by(AuditModel.event_id).limit(limit)
        ).all()
        records = [self._audit_record(row) for row in rows]
        ids = [r.event.event_id.int for r in records]
        if (
            len(records) > limit
            or ids != sorted(set(ids))
            or any(
                (action is not None and r.event.action != action)
                or (
                    after_event_id is not None
                    and r.event.event_id.int <= after_event_id.int
                )
                for r in records
            )
        ):
            raise ValueError("audit page binding mismatch")
        return records

    def get_change(self, change_id: UUID) -> ChangeRecord | None:
        row = self.session.scalar(
            select(ChangeModel).where(
                ChangeModel.tenant_id == self.tenant_id,
                ChangeModel.change_id == change_id,
            )
        )
        if row is None:
            return None
        record = ChangeRecord.model_validate(row.payload)
        if (
            record.tenant_id != self.tenant_id
            or record.tenant_id != row.tenant_id
            or record.change_id != change_id
            or record.change_id != row.change_id
            or record.audit_ref != row.audit_ref
            or record.record_ref != row.record_ref
        ):
            raise ValueError("change row binding mismatch")
        return record

    def add_change(self, record: ChangeRecord) -> None:
        record = ChangeRecord.model_validate(record)
        self._tenant(record.tenant_id)
        self.session.add(
            ChangeModel(
                tenant_id=self.tenant_id,
                change_id=record.change_id,
                record_ref=record.record_ref,
                audit_ref=record.audit_ref,
                payload=record.model_dump(mode="json"),
            )
        )
        self.session.flush()


@dataclass(frozen=True)
class PostgresTransaction:
    tenant_id: UUID
    repository: PostgresSecurityRepository


class PostgresSecurityUnitOfWork:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        admission: DevRuntimeAdmission | None = None,
    ) -> None:
        self._sessions = session_factory
        self._admission = admission

    @contextmanager
    def open(self, context: IdentityContext) -> Iterator[PostgresTransaction]:
        context = IdentityContext.model_validate(context)
        session = self._sessions()
        completed = False
        try:
            if session.get_bind().dialect.name != "postgresql":
                raise ValueError("security persistence requires PostgreSQL")
            try:
                with session.begin():
                    if self._admission is not None:
                        self._admission.verify_session(session)
                    session.execute(
                        select(
                            func.set_config(
                                "ferx.tenant_id", str(context.tenant_id), True
                            )
                        )
                    )
                    yield PostgresTransaction(
                        context.tenant_id,
                        PostgresSecurityRepository(session, context.tenant_id),
                    )
                    completed = True
            except Exception as error:
                if completed:
                    raise CommitOutcomeUnknown(
                        "Recover original key after uncertain commit"
                    ) from error
                raise
        finally:
            session.close()
