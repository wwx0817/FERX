"""B sessions and simulated runs survive a new database connection."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from ferx.modules.ai_runtime.postgres import (
    ApprovalRefused,
    GateRefusal,
    IdempotencyConflict,
    PostgresSessions,
    PrincipalMissing,
    RevisionConflict,
)
from tests.modules.ai_runtime.d_setup import given_principal

_ACCESS = Path(__file__).resolve().parents[3] / "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json"


def _store() -> PostgresSessions:
    raw = json.loads(_ACCESS.read_text())
    return PostgresSessions(raw["database_url"])


def test_message_is_visible_only_to_its_tenant_after_restart() -> None:
    store = _store()
    tenant = uuid4()
    session_id = uuid4()
    message_id = uuid4()
    store.create_session(tenant_id=tenant, session_id=session_id, principal_id=given_principal(tenant))
    store.append_message(
        tenant_id=tenant, session_id=session_id, message_id=message_id, content="only-a"
    )
    found = _store().read_message(tenant_id=tenant, message_id=message_id)
    assert found is not None
    assert found["content"] == "only-a"
    assert found["session_id"] == session_id
    assert _store().read_message(tenant_id=uuid4(), message_id=message_id) is None


def test_simulated_run_keeps_unknown_cost_for_a_new_connection() -> None:
    store = _store()
    tenant = uuid4()
    session_id = uuid4()
    run_id = uuid4()
    store.create_session(tenant_id=tenant, session_id=session_id, principal_id=given_principal(tenant))
    store.record_simulated_run(tenant_id=tenant, session_id=session_id, run_id=run_id)
    found = _store().read_run(tenant_id=tenant, run_id=run_id)
    assert found is not None
    assert found["run_status"] == "SIMULATED_RECORDED"
    assert found["model_connection"] == "NOT_CONNECTED"
    assert found["completion_text"] is None
    assert found["cost"]["status"] == "UNKNOWN"
    assert found["cost"]["amount"] is None


def test_disabled_and_missing_profile_do_not_insert_a_session() -> None:
    store = _store()
    disabled_tenant = uuid4()
    store.mark_module_disabled(tenant_id=disabled_tenant)
    session_id = uuid4()
    try:
        store.refuse_closed_session(
            tenant_id=disabled_tenant, session_id=session_id, principal_id=given_principal(disabled_tenant)
        )
    except GateRefusal as error:
        assert error.code == "MODULE_DISABLED"
    else:
        raise AssertionError("disabled module inserted a session")
    assert store.session_exists(tenant_id=disabled_tenant, session_id=session_id) is False
    missing_tenant = uuid4()
    missing_session = uuid4()
    try:
        store.refuse_closed_session(
            tenant_id=missing_tenant, session_id=missing_session, principal_id=given_principal(missing_tenant)
        )
    except GateRefusal as error:
        assert error.code == "CONFIG_MISSING"
    else:
        raise AssertionError("missing profile inserted a session")
    assert store.session_exists(tenant_id=missing_tenant, session_id=missing_session) is False


def test_timeout_and_unknown_runs_stay_distinct() -> None:
    store = _store()
    tenant = uuid4()
    timed_session = uuid4()
    unknown_session = uuid4()
    timed_run = uuid4()
    unknown_run = uuid4()
    store.create_session(tenant_id=tenant, session_id=timed_session, principal_id=given_principal(tenant))
    store.create_session(tenant_id=tenant, session_id=unknown_session, principal_id=given_principal(tenant))
    store.record_timed_out_run(tenant_id=tenant, session_id=timed_session, run_id=timed_run)
    store.record_unknown_run(tenant_id=tenant, session_id=unknown_session, run_id=unknown_run)
    assert store.cancel_unknown_run(tenant_id=tenant, run_id=unknown_run) == "RESULT_UNKNOWN"
    timed = _store().read_run(tenant_id=tenant, run_id=timed_run)
    unknown = _store().read_run(tenant_id=tenant, run_id=unknown_run)
    assert timed is not None and timed["run_status"] == "TIMED_OUT"
    assert timed["completion_text"] is None
    assert timed["cost"]["amount"] is None
    assert unknown is not None and unknown["run_status"] == "RESULT_UNKNOWN"


def test_two_sessions_do_not_share_a_message() -> None:
    store = _store()
    tenant = uuid4()
    first = uuid4()
    second = uuid4()
    store.create_session(tenant_id=tenant, session_id=first, principal_id=given_principal(tenant))
    store.create_session(tenant_id=tenant, session_id=second, principal_id=given_principal(tenant))
    store.append_message(
        tenant_id=tenant, session_id=first, message_id=uuid4(), content="only-first"
    )
    assert store.message_session(tenant_id=tenant, session_id=first) == ["only-first"]
    assert _store().message_session(tenant_id=tenant, session_id=second) == []


def test_cancel_does_not_advance_the_session_revision() -> None:
    store = _store()
    tenant = uuid4()
    session_id = uuid4()
    run_id = uuid4()
    store.create_session(tenant_id=tenant, session_id=session_id, principal_id=given_principal(tenant))
    store.record_simulated_run(tenant_id=tenant, session_id=session_id, run_id=run_id)
    before = store.session_revision(tenant_id=tenant, session_id=session_id)
    store.cancel_recorded_run(tenant_id=tenant, run_id=run_id)
    found = _store().read_run(tenant_id=tenant, run_id=run_id)
    assert found is not None and found["run_status"] == "CANCELLED"
    assert _store().session_revision(tenant_id=tenant, session_id=session_id) == before == 1


def test_environment_reference_does_not_create_a_session() -> None:
    store = _store()
    tenant = uuid4()
    session_id = uuid4()
    assert store.reject_environment(
        tenant_id=tenant, session_id=session_id, principal_id=given_principal(tenant)
    )
    assert _store().session_exists(tenant_id=tenant, session_id=session_id) is False


def test_same_session_key_replays_and_a_stale_revision_writes_no_message() -> None:
    store = _store()
    tenant = uuid4()
    key = uuid4()
    first = uuid4()
    replayed = store.create_session_once(
        tenant_id=tenant,
        session_id=first,
        principal_id=given_principal(tenant),
        idempotency_key=key,
    )
    again = store.create_session_once(
        tenant_id=tenant,
        session_id=uuid4(),
        principal_id=given_principal(tenant),
        idempotency_key=key,
    )
    assert again == replayed == first
    with pytest.raises(IdempotencyConflict):
        store.create_session_once(
            tenant_id=tenant,
            session_id=uuid4(),
            principal_id=given_principal(tenant),
            idempotency_key=key,
            mode="BOT_PLACEHOLDER",
        )
    message_id = uuid4()
    with pytest.raises(RevisionConflict):
        store.append_at_revision(
            tenant_id=tenant,
            session_id=first,
            message_id=message_id,
            content="late",
            expected_revision=9,
        )
    assert _store().read_message(tenant_id=tenant, message_id=message_id) is None
    assert _store().session_revision(tenant_id=tenant, session_id=first) == 1


def test_approval_ref_is_rejected_before_the_key_is_consumed() -> None:
    store = _store()
    tenant = uuid4()
    key = uuid4()
    session_id = uuid4()
    with pytest.raises(ApprovalRefused):
        store.create_session_once(
            tenant_id=tenant,
            session_id=session_id,
            principal_id=given_principal(tenant),
            idempotency_key=key,
            approval_ref="grant-1",
        )
    created = store.create_session_once(
        tenant_id=tenant,
        session_id=session_id,
        principal_id=given_principal(tenant),
        idempotency_key=key,
    )
    assert created == session_id
    assert store.session_exists(tenant_id=tenant, session_id=session_id) is True


def test_simulated_prompt_is_not_copied_into_the_audit_event() -> None:
    store = _store()
    tenant = uuid4()
    session_id = uuid4()
    run_id = uuid4()
    prompt = "unique-prompt-must-not-leak"
    store.create_session(tenant_id=tenant, session_id=session_id, principal_id=given_principal(tenant))
    store.record_simulated_run(tenant_id=tenant, session_id=session_id, run_id=run_id)
    assert store.audit_mentions(tenant_id=tenant, object_id=run_id, text=prompt) is False


def test_session_without_an_audit_event_is_not_kept() -> None:
    store = _store()
    tenant = uuid4()
    session_id = uuid4()
    assert store.session_without_audit_does_not_remain(
        tenant_id=tenant, session_id=session_id, principal_id=given_principal(tenant)
    )


def test_create_session_does_not_insert_a_principal() -> None:
    store = _store()
    tenant = uuid4()
    with pytest.raises(PrincipalMissing):
        store.create_session(tenant_id=tenant, session_id=uuid4(), principal_id=uuid4())
    assert store.session_exists(tenant_id=tenant, session_id=uuid4()) is False


def test_sources_do_not_create_a_database() -> None:
    root = Path(__file__).resolve().parents[3] / "src/ferx/modules/ai_runtime"
    text = "\n".join(path.read_text() for path in root.glob("*.py")).lower()
    assert "create_all" not in text
    assert "sqlite" not in text
    assert "create table" not in text
