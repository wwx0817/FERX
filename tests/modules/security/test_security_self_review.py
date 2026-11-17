"""Self-review fault injection: synthetic providers, no database."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from ferx.modules.security.management import (
    AuditRecord,
    MutationReceipt,
    copy_validated,
)
from ferx.modules.security.types import SecurityFailure
from tests.modules.security.test_management import (
    Repository,
    audit_request,
    create_request,
    credentials,
    update_request,
)
from tests.modules.security.test_management import system as system  # noqa: PLC0414
from tests.modules.security.test_s1_security import OTHER_TENANT, PRINCIPAL, TENANT, uid


@pytest.mark.parametrize(
    "change",
    [
        {"tenant_id": OTHER_TENANT},
        {"principal_id": uid(888)},
        {"principal_kind": "SERVICE"},
        {"department_scope": []},
    ],
)
def test_current_actor_must_match_tenant_and_principal(system, monkeypatch, change):
    app, _providers, store, _authority = system
    original = Repository.get_principal

    def corrupted(self, key):
        value = original(self, key)
        return (
            copy_validated(value, **change)
            if key == UUID(PRINCIPAL) and value
            else value
        )

    monkeypatch.setattr(Repository, "get_principal", corrupted)
    result = app.revise_security_principal(create_request())
    assert isinstance(result, SecurityFailure), result
    assert (
        not store.requests and not store.audits and "save_principal" not in store.calls
    )


def test_mutation_target_id_must_match_lookup(system, monkeypatch):
    app, _providers, store, _authority = system
    first = app.revise_security_principal(create_request())
    old = store.principals[(UUID(TENANT), first.resource_id)]
    wrong = copy_validated(old, principal_id=uid(889))
    original = Repository.get_principal
    monkeypatch.setattr(
        Repository,
        "get_principal",
        lambda self, key: wrong if key == first.resource_id else original(self, key),
    )
    before = len(store.requests)
    result = app.revise_security_principal(update_request(first))
    assert isinstance(result, SecurityFailure), result
    assert len(store.requests) == before


def test_audit_record_digest_must_match_event():
    event = audit_request()["event"]
    with pytest.raises(ValidationError):
        AuditRecord(audit_ref=uid(890), event=event, payload_digest="0" * 64)


def test_audit_commit_uncertainty_must_be_unknown(system):
    app, _providers, store, _authority = system
    store.fail_commit = True
    result = app.append_audit(audit_request())
    assert isinstance(result, MutationReceipt) and result.status == "UNKNOWN", result
    assert result.audit_ref is None and not store.audits


def test_change_commit_uncertainty_must_be_unknown(system):
    app, _providers, store, _authority = system
    store.fail_commit = True
    result = app.record_change(
        {
            **credentials(),
            "change_id": uid(891),
            "change_scope": "TENANT",
            "reason_ref": "change.fixture",
            "requirements": [33],
            "base_commit": "a" * 40,
            "source_commit": "b" * 40,
            "approval_ref": "approval.fixture",
        }
    )
    assert isinstance(result, MutationReceipt) and result.status == "UNKNOWN", result
    assert result.audit_ref is None and not store.changes


@pytest.mark.parametrize(
    "fault", ["role_id", "create_ref", "request_key", "receipt_target"]
)
def test_management_lookup_bindings_fail_closed(system, monkeypatch, fault):
    app, _providers, store, _authority = system
    first = app.revise_security_principal(create_request())
    assert isinstance(first, MutationReceipt) and first.status == "CREATED"
    if fault == "create_ref":
        original = Repository.principal_by_ref
        monkeypatch.setattr(
            Repository,
            "principal_by_ref",
            lambda self, ref: copy_validated(
                original(self, ref), create_ref="another.ref"
            ),
        )
    elif fault in ("request_key", "receipt_target"):
        key = next(iter(store.requests))
        old = store.requests[key]
        store.requests[key] = (
            copy_validated(old, idempotency_key=uid(899))
            if fault == "request_key"
            else copy_validated(
                old, receipt=copy_validated(old.receipt, resource_id=uid(899))
            )
        )
    else:
        from ferx.modules.security.management import RoleRecord

        role = RoleRecord(
            tenant_id=TENANT,
            role_id=uid(901),
            create_ref="fixture.role",
            revision=1,
            revoked=False,
            grants=[],
        )
        _authority.allowed_role_ids = [UUID(uid(900))]
        monkeypatch.setattr(Repository, "get_role", lambda self, key: role)
        raw = create_request(key=uid(902), ref="fixture.next")
        raw["patch"]["role_ids"] = [uid(900)]
        result = app.revise_security_principal(raw)
        assert isinstance(result, SecurityFailure) and len(store.requests) == 1
        return
    result = app.revise_security_principal(create_request())
    assert isinstance(result, SecurityFailure) and len(store.requests) == 1


@pytest.mark.parametrize("fault", ["action", "cursor", "duplicate", "order", "limit"])
def test_audit_page_checks_actual_filter_and_bounds(system, monkeypatch, fault):
    app, _providers, _store, _authority = system
    records = [app.append_audit(audit_request(n)) for n in [910, 911]]
    raw = {**credentials(), "limit": 1}
    if fault == "action":
        raw["action"] = "other.action"
    elif fault == "cursor":
        raw["after_event_id"] = uid(920)
    elif fault == "duplicate":
        records = [records[0], records[0]]
    elif fault == "order":
        records = list(reversed(records))
    else:
        records = records + [records[1]]
    monkeypatch.setattr(Repository, "query_audits", lambda *args: records)
    result = app.query_audit(raw)
    assert (
        isinstance(result, SecurityFailure) and result.code == "DEPENDENCY_UNAVAILABLE"
    )


@pytest.mark.parametrize("fault", ["tenant_id", "event_id", "action", "occurred_at"])
def test_postgres_audit_row_must_match_event(fault):
    from datetime import timedelta
    from types import SimpleNamespace

    from ferx.modules.security.management import AuditEvent, canonical_digest
    from ferx.modules.security.postgres import PostgresSecurityRepository
    from tests.modules.security.test_postgres_boundary import SessionSpy

    event = AuditEvent.model_validate(audit_request()["event"])
    row = SimpleNamespace(
        tenant_id=event.tenant_id,
        event_id=event.event_id,
        action=event.action,
        occurred_at=event.occurred_at,
        audit_ref=UUID(uid(930)),
        payload=event.model_dump(mode="json"),
        payload_digest=canonical_digest(event.model_dump(mode="json")),
    )
    setattr(
        row,
        fault,
        UUID(OTHER_TENANT)
        if fault == "tenant_id"
        else UUID(uid(931))
        if fault == "event_id"
        else "other.action"
        if fault == "action"
        else event.occurred_at + timedelta(seconds=1),
    )
    spy = SessionSpy()
    spy.scalar = lambda statement: row
    with pytest.raises(ValueError):
        PostgresSecurityRepository(spy, UUID(TENANT)).get_audit(event.event_id)


def test_unknown_audit_may_have_committed_and_original_event_recovers(system):
    from contextlib import contextmanager

    from ferx.modules.security.repository import CommitOutcomeUnknown

    app, _providers, store, _authority = system
    normal = store.open

    @contextmanager
    def uncertain(context):
        with normal(context) as tx:
            yield tx
        raise CommitOutcomeUnknown("synthetic lost commit response")

    store.open = uncertain
    result = app.append_audit(audit_request())
    assert (
        isinstance(result, MutationReceipt)
        and result.status == "UNKNOWN"
        and len(store.audits) == 1
    )
    store.open = normal
    recovered = app.append_audit(audit_request())
    assert isinstance(recovered, AuditRecord) and len(store.audits) == 1


@pytest.mark.parametrize("mutation", ["REVOKE", "PATCH"])
def test_disabled_role_cannot_block_principal_revocation_or_unrelated_patch(
    system, mutation
):
    from ferx.modules.security.management import RoleRecord

    app, _providers, store, authority = system
    role = RoleRecord(
        tenant_id=TENANT,
        role_id=uid(940),
        create_ref="fixture.role",
        revision=1,
        revoked=False,
        grants=[],
    )
    store.roles[UUID(TENANT), role.role_id] = role
    authority.allowed_role_ids = [role.role_id]
    raw = create_request()
    raw["patch"]["role_ids"] = [str(role.role_id)]
    first = app.revise_security_principal(raw)
    assert isinstance(first, MutationReceipt)
    store.roles[UUID(TENANT), role.role_id] = copy_validated(role, revoked=True)
    result = app.revise_security_principal(update_request(first, mutation=mutation))
    assert isinstance(result, MutationReceipt) and result.status == (
        "REVOKED" if mutation == "REVOKE" else "UPDATED"
    ), result
