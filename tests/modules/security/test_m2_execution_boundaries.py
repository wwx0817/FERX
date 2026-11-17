"""D-M2 execution-point revocation uses explicit synthetic transactions, no PG."""

import copy
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace

import pytest

from ferx.modules.security.types import SecurityFailure
from tests.modules.security import test_management as fixture
from tests.modules.security.test_s1_security import NOW

system = fixture.system


def delay_at_open(app, store, callback):
    original = store.open

    @contextmanager
    def delayed(context):
        callback()
        with original(context) as transaction:
            yield transaction

    app._uow = SimpleNamespace(open=delayed)


def state(store):
    return copy.deepcopy(
        (store.principals, store.roles, store.requests, store.audits, store.changes)
    )


def revoke(app, providers, authority, fault):
    if fault == "permission":
        authority.decision = "DENY"
    elif fault == "token":
        providers.revoked = True
    else:
        app._identity._clock = lambda: NOW + timedelta(minutes=10)
        app._clock = lambda: NOW + timedelta(minutes=10)


@pytest.mark.parametrize("fault", ["permission", "token", "expiry"])
@pytest.mark.parametrize("replay", [False, True])
def test_d_m2_management_rechecks_current_authority_at_execution_and_replay(
    system, fault, replay
):
    app, providers, store, authority = system
    request = fixture.create_request()
    if replay:
        assert app.revise_security_principal(request).status == "CREATED"
    saved = state(store)
    lookups = store.calls.count("get_request")
    delay_at_open(app, store, lambda: revoke(app, providers, authority, fault))
    result = app.revise_security_principal(request)
    assert isinstance(result, SecurityFailure)
    assert result.code == (
        "PERMISSION_DENIED" if fault == "permission" else "IDENTITY_INVALID"
    )
    assert state(store) == saved
    assert store.calls.count("get_request") == lookups
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()


@pytest.mark.parametrize("operation", ["append_audit", "record_change", "query_audit"])
@pytest.mark.parametrize("fault", ["permission", "token", "expiry"])
def test_d_m2_evidence_rechecks_current_authority_inside_transaction(
    system, operation, fault
):
    app, providers, store, authority = system
    requests = {
        "append_audit": fixture.audit_request(),
        "record_change": fixture.change_request(),
        "query_audit": {**fixture.credentials(), "limit": 2},
    }
    saved = state(store)
    delay_at_open(app, store, lambda: revoke(app, providers, authority, fault))
    result = getattr(app, operation)(requests[operation])
    assert isinstance(result, SecurityFailure)
    assert result.code == (
        "PERMISSION_DENIED" if fault == "permission" else "IDENTITY_INVALID"
    )
    assert state(store) == saved
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()


@pytest.mark.parametrize("operation", ["append_audit", "record_change"])
def test_d_m2_revocation_after_request_lock_still_hides_replay(system, operation):
    app, _providers, store, authority = system
    request = (
        fixture.audit_request()
        if operation == "append_audit"
        else fixture.change_request()
    )
    assert not isinstance(getattr(app, operation)(request), SecurityFailure)
    saved = state(store)
    original = store.open

    @contextmanager
    def wait_at_lock(context):
        with original(context) as tx:
            repository = tx.repository
            lock = repository.lock_request_target

            def delayed_lock(*args):
                lock(*args)
                authority.decision = "DENY"

            repository.lock_request_target = delayed_lock
            yield tx

    app._uow = SimpleNamespace(open=wait_at_lock)
    result = getattr(app, operation)(request)
    assert isinstance(result, SecurityFailure) and result.code == "PERMISSION_DENIED"
    assert state(store) == saved


def test_d_m2_committed_response_loss_recovers_original_key_without_duplicate_effect(
    system,
):
    from ferx.modules.security.repository import CommitOutcomeUnknown

    app, _, store, _ = system
    once = [True]

    @contextmanager
    def committed_but_ack_lost(context):
        with store.open(context) as tx:
            yield tx
        if once[0]:
            once[0] = False
            raise CommitOutcomeUnknown("SYNTHETIC_SECRET_MARKER")

    app._uow = SimpleNamespace(open=committed_but_ack_lost)
    request = fixture.create_request()
    first = app.revise_security_principal(request)
    assert (
        first.status == "UNKNOWN"
        and first.resource_id is None
        and first.audit_ref is None
    )
    committed = state(store)
    recovered = app.revise_security_principal(request)
    assert recovered.status == "CREATED" and recovered.replayed is True
    assert state(store) == committed and store.calls.count("save_principal") == 1
    assert "SYNTHETIC_SECRET_MARKER" not in first.model_dump_json()
    assert len(store.audits) == len(store.requests) == 1


def test_d_m2_late_request_failure_rolls_back_entity_audit_and_ledger(system):
    app, _, store, _ = system
    original = store.open
    saved = state(store)

    @contextmanager
    def fail_last_insert(context):
        with original(context) as tx:

            def late_failure(record):
                raise RuntimeError("SYNTHETIC_SECRET_MARKER")

            tx.repository.add_request = late_failure
            yield tx

    app._uow = SimpleNamespace(open=fail_last_insert)
    result = app.revise_security_principal(fixture.create_request())
    assert isinstance(result, SecurityFailure) and result.code == "AUDIT_UNAVAILABLE"
    assert state(store) == saved and "rollback" in store.calls
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()


@pytest.mark.parametrize(
    "scenario", ["same_key", "distinct_create_keys", "competing_cas"]
)
def test_d_m2_two_synthetic_transactions_serialize_replay_and_revision(
    system, scenario
):
    # This is the application algorithm under a synthetic serializable store.
    # Real independent PG connections are still mandatory and NOT_RUN.
    import threading
    from concurrent.futures import ThreadPoolExecutor

    app, _, store, authority = system
    request = fixture.create_request()
    if scenario == "competing_cas":
        created = app.revise_security_principal(request)
        first = fixture.update_request(created, key=fixture.uid(700))
        second = fixture.update_request(created, key=fixture.uid(701))
    else:
        first = request
        second = copy.deepcopy(request)
        if scenario == "distinct_create_keys":
            second["intent"]["idempotency_key"] = fixture.uid(701)
    original_open = store.open
    mutex = threading.RLock()

    @contextmanager
    def serialized(context):
        with mutex, original_open(context) as tx:
            yield tx

    app._uow = SimpleNamespace(open=serialized)
    original_authorize = authority.authorize_management
    barrier = threading.Barrier(2)
    entered = threading.local()

    def overlap(context, command, target, digest):
        if not getattr(entered, "first", False):
            entered.first = True
            barrier.wait(timeout=5)
        return original_authorize(context, command, target, digest)

    authority.authorize_management = overlap
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(app.revise_security_principal, [first, second]))
    if scenario == "same_key":
        assert all(result.status == "CREATED" for result in results)
        assert sorted(result.replayed for result in results) == [False, True]
        assert results[0].resource_id == results[1].resource_id
        assert store.calls.count("save_principal") == 1
    else:
        successes = [
            result for result in results if not isinstance(result, SecurityFailure)
        ]
        failures = [result for result in results if isinstance(result, SecurityFailure)]
        assert len(successes) == len(failures) == 1
        assert failures[0].code == (
            "REVISION_CONFLICT"
            if scenario == "competing_cas"
            else "IDEMPOTENCY_CONFLICT"
        )
        assert successes[0].revision == (2 if scenario == "competing_cas" else 1)
    assert (
        len(store.audits)
        == len(store.requests)
        == (2 if scenario == "competing_cas" else 1)
    )


@pytest.mark.parametrize(
    "operation",
    ["revise_security_principal", "append_audit", "record_change", "query_audit"],
)
def test_m2_runtime_without_same_transaction_authority_is_closed(system, operation, monkeypatch):
    monkeypatch.setenv("FERX_TASK_ID", "P1-D-M2-01")
    app, _, store, _ = system
    # SYNTHETIC admission marker exercises capability dispatch only, not actual PG.
    app._identity._admission = SimpleNamespace(require_current=lambda: None)
    requests = {
        "revise_security_principal": fixture.create_request(),
        "append_audit": fixture.audit_request(),
        "record_change": fixture.change_request(),
        "query_audit": {**fixture.credentials(), "limit": 2},
    }
    before = state(store)
    result = getattr(app, operation)(requests[operation])
    assert (
        isinstance(result, SecurityFailure) and result.code == "DEPENDENCY_UNAVAILABLE"
    )
    assert state(store) == before


@pytest.mark.parametrize(
    "operation",
    ["revise_security_principal", "append_audit", "record_change", "query_audit"],
)
def test_m2_same_transaction_authority_receives_owning_transaction(system, operation):
    app, _, store, authority = system
    app._identity._admission = SimpleNamespace(require_current=lambda: None)
    seen = []

    def management(tx, context, command, target, digest):
        assert store.active == 1 and tx.tenant_id == context.tenant_id
        seen.append(tx)
        return authority.authorize_management(context, command, target, digest)

    def evidence(tx, context, action, entity, digest):
        assert store.active == 1 and tx.tenant_id == context.tenant_id
        seen.append(tx)
        return authority.authorize_evidence(context, action, entity, digest)

    authority.authorize_management_in_transaction = management
    authority.authorize_evidence_in_transaction = evidence
    requests = {
        "revise_security_principal": fixture.create_request(),
        "append_audit": fixture.audit_request(),
        "record_change": fixture.change_request(),
        "query_audit": {**fixture.credentials(), "limit": 2},
    }
    result = getattr(app, operation)(requests[operation])
    assert not isinstance(result, SecurityFailure) and len(seen) == 1
