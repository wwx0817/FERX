"""Synthetic owning-session probes prevent an accidental second pool checkout."""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from ferx.modules.security.identity import AuthenticationRequest
from ferx.modules.security.identity_directory import (
    PostgresIdentityDirectory,
    TrustedRealmBinding,
)
from ferx.modules.security.postgres import PostgresSecurityRepository
from ferx.modules.security.types import SecurityFailure
from tests.modules.security import test_management as fixture
from tests.modules.security.test_s1_security import OTHER_TENANT, TENANT

system = fixture.system


@pytest.mark.parametrize(
    "fault", [None, "wrong_tenant", "missing", "revoked", "revision", "inactive"]
)
def test_d_m2_identity_recheck_reuses_owning_session_and_current_row(system, fault):
    app, providers, _, _ = system
    context = app._context(AuthenticationRequest.model_validate(fixture.credentials()))
    record = fixture.principal()
    factory = Mock(side_effect=AssertionError("second pool checkout attempted"))
    realms = SimpleNamespace(
        read_binding=lambda *_: TrustedRealmBinding(
            tenant_id=TENANT, tenant_active=True, instance_binding_confirmed=True
        )
    )
    directory = PostgresIdentityDirectory(factory, realms, providers)
    app._identity._directory = directory
    session = Mock(spec=Session)
    session.get_bind.return_value = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql")
    )
    session.in_transaction.return_value = fault != "inactive"
    session.is_active = True
    row = SimpleNamespace(
        issuer=record.issuer,
        subject=record.subject,
        tenant_id=record.tenant_id,
        principal_id=record.principal_id,
        kind=record.principal_kind,
        department_scope=[str(x) for x in record.department_scope],
        identity_revision=record.identity_revision,
        policy_revision=record.policy_revision,
        revoked=record.revoked,
    )
    if fault == "revoked":
        row.revoked = True
    elif fault == "revision":
        row.policy_revision += 1
    tenant = OTHER_TENANT if fault == "wrong_tenant" else TENANT
    session.scalar.side_effect = [tenant, None if fault == "missing" else row]
    repository = PostgresSecurityRepository(session, UUID(TENANT))
    repository.get_principal = lambda _key: record
    result = app._execution_identity(
        AuthenticationRequest.model_validate(fixture.credentials()), repository, context
    )
    factory.assert_not_called()
    if fault is None:
        assert result is None
        statement = session.scalar.call_args_list[1].args[0]
        assert statement.get_execution_options()["populate_existing"] is True
    else:
        assert isinstance(result, SecurityFailure)


def test_m2_identity_cursor_does_not_open_another_connection(system):
    from psycopg.pq import TransactionStatus

    from ferx.modules.security.identity_directory import TrustedRealmBinding

    _app, providers, _, _ = system
    record = fixture.principal()
    factory = Mock(side_effect=AssertionError("second connection attempted"))
    checked = []
    admission = SimpleNamespace(verify_cursor=lambda cursor: checked.append(cursor))
    realms = SimpleNamespace(
        read_binding=lambda *_: TrustedRealmBinding(
            tenant_id=TENANT, tenant_active=True, instance_binding_confirmed=True
        )
    )
    directory = PostgresIdentityDirectory(
        factory, realms, providers, admission=admission
    )
    row = (
        record.issuer,
        record.subject,
        record.tenant_id,
        record.principal_id,
        record.principal_kind,
        [str(x) for x in record.department_scope],
        record.identity_revision,
        record.policy_revision,
        False,
    )
    cursor = Mock()
    cursor.closed = False
    cursor.connection.closed = cursor.connection.autocommit = False
    cursor.connection.info.transaction_status = TransactionStatus.INTRANS
    cursor.fetchone.side_effect = [(TENANT,), row]
    result = directory.lookup_subject_in_cursor(cursor, record.issuer, record.subject)
    assert result.principal_id == record.principal_id and checked == [cursor]
    factory.assert_not_called()
    assert len(cursor.execute.call_args_list) == 2


@pytest.mark.parametrize(
    "fault", ["owner", "foreign", "superuser", "forced_rls", "autocommit"]
)
def test_m2_physical_cursor_guard_is_independent_of_registration(fault):
    from psycopg.pq import TransactionStatus

    from ferx.modules.security.dev import DevAdmissionUnavailable, DevRuntimeAdmission

    admission = DevRuntimeAdmission.__new__(DevRuntimeAdmission)
    admission.require_current = lambda: (
        None
    )  # Only test the physical connection predicate.
    cursor = Mock()
    cursor.closed = False
    cursor.connection.closed = cursor.connection.autocommit = False
    cursor.connection.info.transaction_status = TransactionStatus.INTRANS
    row = [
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
    ]
    if fault == "owner":
        row[1] = "ferx_business_owner"
    elif fault == "foreign":
        row[0] = "foreign"
    elif fault == "superuser":
        row[4] = True
    elif fault == "autocommit":
        cursor.connection.autocommit = True
    cursor.fetchone.return_value = tuple(row)
    rows = [("d_" + str(i), True, True, "ferx_business_owner") for i in range(7)]
    if fault == "forced_rls":
        rows[0] = ("d_0", True, False, "ferx_business_owner")
    cursor.fetchall.return_value = rows
    with pytest.raises(DevAdmissionUnavailable):
        admission.verify_cursor(cursor)
    assert cursor.execute.call_count == (
        0 if fault == "autocommit" else 2 if fault == "forced_rls" else 1
    )
