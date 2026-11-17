"""Current D principal lookup behind a trusted, tenant-bound realm provider.

This adapter never trusts a token tenant claim, provisions a principal, or reads
L/C tables. Missing realm/revocation providers fail closed at IdentityApplication.
"""

from collections.abc import Callable
from typing import Protocol

import psycopg
from psycopg.pq import TransactionStatus
from pydantic import StrictBool
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .dev import DevRuntimeAdmission
from .identity import PrincipalBinding
from .models import PrincipalModel
from .types import InternalId, ValueModel


class TrustedRealmBinding(ValueModel):
    tenant_id: InternalId
    tenant_active: StrictBool
    instance_binding_confirmed: StrictBool


class RealmBindingProvider(Protocol):
    def read_binding(self, issuer: str, subject: str) -> TrustedRealmBinding | None: ...


class TokenRevocationProvider(Protocol):
    def token_revoked(self, issuer: str, token_ref: str) -> bool: ...


class PostgresIdentityDirectory:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        realms: RealmBindingProvider | None,
        revocations: TokenRevocationProvider | None,
        *,
        admission: DevRuntimeAdmission | None = None,
    ) -> None:
        self._sessions = session_factory
        self._admission = admission
        self._realms, self._revocations = realms, revocations

    def lookup_subject(self, issuer: str, subject: str) -> PrincipalBinding | None:
        if self._realms is None:
            raise ValueError("Trusted realm provider unavailable")
        raw = self._realms.read_binding(issuer, subject)
        if raw is None:
            return None
        realm = TrustedRealmBinding.model_validate(raw)
        if not realm.tenant_active or not realm.instance_binding_confirmed:
            return None
        with self._sessions() as session:
            if session.get_bind().dialect.name != "postgresql":
                raise ValueError("Identity directory requires PostgreSQL")
            with session.begin():
                if self._admission is not None:
                    self._admission.verify_session(session)
                session.execute(
                    select(
                        func.set_config("ferx.tenant_id", str(realm.tenant_id), True)
                    )
                )
                row = session.scalar(
                    select(PrincipalModel).where(
                        PrincipalModel.tenant_id == realm.tenant_id,
                        PrincipalModel.issuer == issuer,
                        PrincipalModel.subject == subject,
                    )
                )
                if row is None:
                    return None
                return PrincipalBinding.model_validate(
                    {
                        "issuer": row.issuer,
                        "subject": row.subject,
                        "tenant_id": row.tenant_id,
                        "principal_id": row.principal_id,
                        "principal_kind": row.kind,
                        "department_scope": row.department_scope,
                        "identity_revision": row.identity_revision,
                        "policy_revision": row.policy_revision,
                        "revoked": row.revoked,
                        "tenant_active": realm.tenant_active,
                        "instance_binding_confirmed": realm.instance_binding_confirmed,
                    }
                )

    def lookup_subject_in_session(
        self, session: Session, issuer: str, subject: str
    ) -> PrincipalBinding | None:
        """Reverify in the caller transaction without a second pool checkout."""
        if not session.in_transaction() or not session.is_active:
            raise ValueError("active identity transaction required")
        if session.get_bind().dialect.name != "postgresql":
            raise ValueError("identity transaction requires PostgreSQL")
        if self._admission is not None:
            self._admission.verify_session(session)
        if self._realms is None:
            raise ValueError("Trusted realm provider unavailable")
        raw = self._realms.read_binding(issuer, subject)
        if raw is None:
            return None
        realm = TrustedRealmBinding.model_validate(raw)
        if not realm.tenant_active or not realm.instance_binding_confirmed:
            return None
        if session.scalar(select(func.current_setting("ferx.tenant_id", True))) != str(
            realm.tenant_id
        ):
            raise ValueError("identity transaction tenant differs")
        row = session.scalar(
            select(PrincipalModel)
            .where(
                PrincipalModel.tenant_id == realm.tenant_id,
                PrincipalModel.issuer == issuer,
                PrincipalModel.subject == subject,
            )
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return PrincipalBinding.model_validate(
            {
                "issuer": row.issuer,
                "subject": row.subject,
                "tenant_id": row.tenant_id,
                "principal_id": row.principal_id,
                "principal_kind": row.kind,
                "department_scope": row.department_scope,
                "identity_revision": row.identity_revision,
                "policy_revision": row.policy_revision,
                "revoked": row.revoked,
                "tenant_active": realm.tenant_active,
                "instance_binding_confirmed": realm.instance_binding_confirmed,
            }
        )

    def lookup_subject_in_cursor(
        self, cursor: psycopg.Cursor[tuple[object, ...]], issuer: str, subject: str
    ) -> PrincipalBinding | None:
        connection = cursor.connection
        if (
            cursor.closed
            or connection.closed
            or connection.autocommit
            or connection.info.transaction_status != TransactionStatus.INTRANS
        ):
            raise ValueError("active identity cursor required")
        if self._admission is None:
            raise ValueError("admitted identity cursor required")
        self._admission.verify_cursor(cursor)
        if self._realms is None:
            raise ValueError("Trusted realm provider unavailable")
        raw = self._realms.read_binding(issuer, subject)
        if raw is None:
            return None
        realm = TrustedRealmBinding.model_validate(raw)
        if not realm.tenant_active or not realm.instance_binding_confirmed:
            return None
        cursor.execute("SELECT current_setting('ferx.tenant_id',true)")
        if cursor.fetchone() != (str(realm.tenant_id),):
            raise ValueError("identity cursor tenant differs")
        cursor.execute(
            "SELECT issuer,subject,tenant_id,principal_id,kind,department_scope,"
            "identity_revision,policy_revision,revoked FROM d_principals "
            "WHERE tenant_id=%s AND issuer=%s AND subject=%s",
            (realm.tenant_id, issuer, subject),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        keys = (
            "issuer",
            "subject",
            "tenant_id",
            "principal_id",
            "principal_kind",
            "department_scope",
            "identity_revision",
            "policy_revision",
            "revoked",
        )
        data = dict(zip(keys, row, strict=True))
        data.update(
            tenant_active=realm.tenant_active,
            instance_binding_confirmed=realm.instance_binding_confirmed,
        )
        return PrincipalBinding.model_validate(data)

    def token_revoked(self, issuer: str, token_ref: str) -> bool:
        if self._revocations is None:
            raise ValueError("Current token revocation provider unavailable")
        value = self._revocations.token_revoked(issuer, token_ref)
        if type(value) is not bool:
            raise ValueError("Current revocation decision must be bool")
        return value
