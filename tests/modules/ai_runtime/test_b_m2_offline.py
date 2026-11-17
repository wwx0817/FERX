"""B-M2 offline boundaries. These fixtures are not a PostgreSQL run."""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from ferx.modules.ai_runtime.simulation import (
    CALL_TIMEOUT,
    STEP_TIMED_OUT,
    ConstantSimulation,
    consumer_boundary,
)
from tests.modules.ai_runtime.support import build, new_key, presented


def _session(bundle, token="a", role_id=None):
    body = {"idempotency_key": new_key()}
    if role_id is not None:
        body["role_id"] = role_id
        body["department_id"] = "dept-1"
    created = bundle.service.create_session(body, presented=presented(token))
    return created["output"]["session_id"]


def _start(bundle, session_id, **extra):
    body = {
        "session_id": session_id,
        "idempotency_key": extra.pop("idempotency_key", new_key()),
        "expected_revision": extra.pop("expected_revision", 1),
        "provider_intent": "SIMULATED_ONLY",
        "execution_environment_ref": None,
        "prompt_text": "fixed-simulated-prompt",
    }
    body.update(extra)
    return bundle.service.start_simulated_run(body, presented=presented())


def test_role_binding_stays_inside_the_enterprise() -> None:
    bundle = build()
    session_id = _session(bundle, role_id="role-1")
    own = bundle.service.resolve_role_session_binding({"role_id": "role-1"}, presented=presented())
    other = bundle.service.resolve_role_session_binding(
        {"role_id": "role-1"}, presented=presented("b")
    )
    assert own["output"]["session_id"] == session_id
    assert own["output"]["binding_scope"] == "ROLE_DEDICATED"
    assert other["error"]["code"] == "NO_RECORD"
    assert session_id not in str(other)


def test_stale_message_revision_does_not_write() -> None:
    bundle = build()
    session_id = _session(bundle)
    refused = bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": new_key(),
            "expected_revision": 9,
            "source_label": "USER_TEXT",
            "content": "not-written",
        },
        presented=presented(),
    )
    assert refused["error"]["code"] == "STALE_REVISION"
    listed = bundle.service.list_messages(
        {"session_id": session_id, "limit": 20, "offset": 0}, presented=presented()
    )
    assert listed["output"]["items"] == []


def test_passed_deadline_does_not_turn_a_timeout_into_success() -> None:
    bundle = build(directive=STEP_TIMED_OUT)
    session_id = _session(bundle)
    timed = _start(bundle, session_id)
    assert timed["error"]["reason"] == "SIMULATED_STEP_TIMED_OUT"
    run_id = next(iter(bundle.repository.unit.runs))
    before = len(bundle.repository.unit.runs)
    late = _start(bundle, session_id, expected_revision=2, deadline_at="2026-10-13T00:00:00Z")
    assert late["error"]["code"] == "TIMEOUT"
    assert late["error"]["reason"] == "DEADLINE_PASSED"
    assert len(bundle.repository.unit.runs) == before
    fetched = bundle.service.get_run({"run_id": run_id}, presented=presented())
    assert fetched["output"]["run"]["run_status"] == "TIMED_OUT"
    assert fetched["output"]["run"]["completion_text"] is None
    assert fetched["output"]["run"]["cost"]["amount"] is None


def test_cancel_keeps_unknown_and_does_not_start_another_run() -> None:
    unknown = build(directive="RESULT_UNKNOWN")
    session_id = _session(unknown)
    started = _start(unknown, session_id)
    assert started["error"]["code"] == "RESULT_UNKNOWN"
    run_id = next(iter(unknown.repository.unit.runs))
    cancelled = unknown.service.cancel_run(
        {"run_id": run_id, "idempotency_key": new_key()}, presented=presented()
    )
    assert cancelled["error"]["code"] == "RESULT_UNKNOWN"
    assert unknown.repository.unit.runs[run_id].run_status == "RESULT_UNKNOWN"
    assert len(unknown.repository.unit.runs) == 1

    recorded = build()
    session_id = _session(recorded)
    started = _start(recorded, session_id)
    run_id = started["output"]["run_id"]
    before = len(recorded.repository.unit.runs)
    first = recorded.service.cancel_run(
        {"run_id": run_id, "idempotency_key": new_key()}, presented=presented()
    )
    second = recorded.service.cancel_run(
        {"run_id": run_id, "idempotency_key": new_key()}, presented=presented()
    )
    assert first["output"]["external_request_sent"] is False
    assert first["output"]["new_steps_started"] is False
    assert second["output"]["run_status"] == "CANCELLED"
    assert second["output"]["new_steps_started"] is False
    assert len(recorded.repository.unit.runs) == before
    assert recorded.repository.unit.runs[run_id].run_status == "CANCELLED"


def test_revoked_permission_does_not_replay_the_old_body() -> None:
    bundle = build()
    session_id = _session(bundle)
    key = new_key()
    started = _start(bundle, session_id, idempotency_key=key)
    assert started["output"]["result_kind"] == "SIMULATED_RECORDED"
    bundle.identity.decisions[("principal-a", "b.run.simulate")] = "DENY"
    replay = _start(bundle, session_id, idempotency_key=key)
    assert replay["error"]["code"] == "PERMISSION_DENIED"
    assert "run_id" not in replay.get("output", {})
    assert bundle.repository.unit.runs[started["output"]["run_id"]].run_status == "SIMULATED_RECORDED"


def test_consumer_boundary_starts_nothing() -> None:
    boundary = consumer_boundary()
    assert boundary["status"] == "NOT_CONNECTED"
    assert boundary["calls"] == 0
    assert boundary["new_principal_created"] is False
    assert boundary["new_steps_started"] is False
    assert boundary["completion_text"] is None


def test_lost_start_does_not_record_success_after_the_revision_moves() -> None:
    bundle = build()
    session_id = _session(bundle)
    real_lock = bundle.repository._lock
    caller = threading.current_thread()
    holder: dict[str, dict[str, object]] = {}
    armed = True

    class Interleave:
        def __enter__(self) -> object:
            nonlocal armed
            if armed and threading.current_thread() is caller:
                armed = False
                holder["append"] = bundle.service.append_message(
                    {
                        "session_id": session_id,
                        "idempotency_key": new_key(),
                        "expected_revision": 1,
                        "source_label": "USER_TEXT",
                        "content": "moves-revision",
                    },
                    presented=presented(),
                )
            return real_lock.__enter__()

        def __exit__(self, exc_type, exc, tb) -> bool | None:
            return real_lock.__exit__(exc_type, exc, tb)

    bundle.repository._lock = Interleave()
    started = _start(bundle, session_id)
    assert holder["append"]["ok"] is True
    assert started["error"]["code"] == "STALE_REVISION"
    assert bundle.repository.unit.runs == {}
    assert not any(event["outcome"] == "SIMULATED_RECORDED" for event in bundle.audit.events)


def test_missing_cancel_and_call_timeout_create_no_run() -> None:
    bundle = build()
    missing = bundle.service.cancel_run(
        {"run_id": new_key(), "idempotency_key": new_key()},
        presented=presented(),
    )
    assert missing["error"]["code"] == "RESOURCE_NOT_VISIBLE"
    assert bundle.repository.unit.runs == {}

    timed = build(directive=CALL_TIMEOUT, operations={"start_simulated_run"})
    session_id = _session(timed)
    refused = _start(timed, session_id)
    assert refused["error"]["code"] == "TIMEOUT"
    assert refused["error"]["reason"] == "CALL_TIMEOUT"
    assert timed.repository.unit.runs == {}
    assert "amount" not in str(refused)


def test_future_deadline_still_records_without_a_completion() -> None:
    bundle = build()
    session_id = _session(bundle)
    started = _start(bundle, session_id, deadline_at="2026-10-15T00:00:00Z")
    assert started["output"]["result_kind"] == "SIMULATED_RECORDED"
    assert started["output"]["completion_text"] is None
    assert started["output"]["cost"]["amount"] is None


def test_failed_run_keeps_the_session_revision_and_survives_a_later_success() -> None:
    bundle = build(directive=STEP_TIMED_OUT, operations={"start_simulated_run"})
    session_id = _session(bundle)
    timed = _start(bundle, session_id)
    assert timed["error"]["reason"] == "SIMULATED_STEP_TIMED_OUT"
    viewed = bundle.service.get_session({"session_id": session_id}, presented=presented())
    assert viewed["output"]["session"]["revision"] == 1
    run_id = next(iter(bundle.repository.unit.runs))
    bundle.service.simulation = ConstantSimulation()
    recorded = _start(bundle, session_id)
    assert recorded["output"]["result_kind"] == "SIMULATED_RECORDED"
    assert recorded["output"]["run_id"] != run_id
    assert bundle.repository.unit.runs[run_id].run_status == "TIMED_OUT"
    assert bundle.repository.unit.runs[run_id].completion_text is None
    assert bundle.repository.unit.runs[run_id].cost["amount"] is None


def test_closed_module_does_not_replay_a_session_body() -> None:
    bundle = build()
    key = new_key()
    created = bundle.service.create_session({"idempotency_key": key}, presented=presented())
    session_id = created["output"]["session_id"]
    bundle.gate.enabled = False
    replay = bundle.service.create_session({"idempotency_key": key}, presented=presented())
    assert replay["error"]["code"] == "MODULE_DISABLED"
    assert "output" not in replay
    assert session_id not in str(replay)
    assert bundle.repository.unit.sessions[session_id].principal_id == "principal-a"
    assert not hasattr(bundle.repository.unit, "principals")


def test_other_enterprise_cannot_append_or_read_the_run() -> None:
    bundle = build()
    session_id = _session(bundle)
    started = _start(bundle, session_id)
    run_id = started["output"]["run_id"]
    before = len(bundle.repository.unit.messages)
    appended = bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": new_key(),
            "expected_revision": 2,
            "source_label": "USER_TEXT",
            "content": "cross-enterprise-text",
        },
        presented=presented("b"),
    )
    hidden = bundle.service.get_run({"run_id": run_id}, presented=presented("b"))
    assert appended["error"]["code"] == "RESOURCE_NOT_VISIBLE"
    assert hidden["error"]["code"] == "RESOURCE_NOT_VISIBLE"
    assert "output" not in hidden
    assert run_id not in str(hidden)
    assert len(bundle.repository.unit.messages) == before
    assert bundle.repository.unit.runs[run_id].run_status == "SIMULATED_RECORDED"


def test_cancel_leaves_the_old_run_when_a_new_one_starts() -> None:
    bundle = build()
    session_id = _session(bundle)
    started = _start(bundle, session_id)
    run_id = started["output"]["run_id"]
    cancelled = bundle.service.cancel_run(
        {"run_id": run_id, "idempotency_key": new_key()},
        presented=presented(),
    )
    assert cancelled["output"]["new_steps_started"] is False
    nxt = _start(bundle, session_id, expected_revision=2)
    assert nxt["output"]["external_request_sent"] is False
    assert nxt["output"]["consumer_status"] == "NOT_CONNECTED"
    assert nxt["output"]["run_id"] != run_id
    assert bundle.repository.unit.runs[run_id].run_status == "CANCELLED"
    assert bundle.repository.unit.runs[nxt["output"]["run_id"]].run_status == "SIMULATED_RECORDED"


def test_current_denial_hides_session_message_and_profile_replays() -> None:
    bundle = build()
    session_key = new_key()
    created = bundle.service.create_session(
        {"idempotency_key": session_key}, presented=presented()
    )
    session_id = created["output"]["session_id"]
    message_key = new_key()
    appended = bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": message_key,
            "expected_revision": 1,
            "source_label": "USER_TEXT",
            "content": "keep-private",
        },
        presented=presented(),
    )
    assert appended["output"]["effect"] == "NONE"
    bundle.identity.decisions[("principal-a", "b.session.create")] = "DENY"
    bundle.identity.decisions[("principal-a", "b.message.append")] = "DENY"
    hidden_session = bundle.service.create_session(
        {"idempotency_key": session_key}, presented=presented()
    )
    hidden_message = bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": message_key,
            "expected_revision": 1,
            "source_label": "USER_TEXT",
            "content": "keep-private",
        },
        presented=presented(),
    )
    assert hidden_session["error"]["code"] == "PERMISSION_DENIED"
    assert hidden_message["error"]["code"] == "PERMISSION_DENIED"
    assert "keep-private" not in str(hidden_message)
    assert session_id not in str(hidden_session)
    assert len(bundle.repository.unit.messages) == 1

    bundle.identity.decisions.clear()
    bundle.profiles.profile = type(bundle.profiles.profile)(
        present=True, module_b_selected=False, mode="AGENT_PLACEHOLDER"
    )
    missing = bundle.service.create_session(
        {"idempotency_key": session_key}, presented=presented()
    )
    assert missing["error"]["code"] == "CONFIG_MISSING"
    assert missing["error"]["reason"] == "MODULE_NOT_SELECTED"
    assert "output" not in missing
    assert len(bundle.repository.unit.sessions) == 1


def test_deadline_that_passes_during_the_step_does_not_succeed() -> None:
    bundle = build()
    session_id = _session(bundle)

    class Late:
        def __init__(self) -> None:
            self.calls = 0

        def directive(self, operation: str) -> str:
            del operation
            self.calls += 1
            if self.calls == 2:
                bundle.service.clock.moment = datetime(2026, 10, 14, 0, 0, 2, tzinfo=UTC)
            return "RECORDED"

    bundle.service.simulation = Late()
    started = _start(bundle, session_id, deadline_at="2026-10-14T00:00:01Z")
    assert bundle.service.clock.now() > datetime(2026, 10, 14, 0, 0, 1, tzinfo=UTC)
    assert started["error"]["code"] == "TIMEOUT"
    assert started["error"]["reason"] == "DEADLINE_PASSED"
    assert bundle.repository.unit.runs == {}
    viewed = bundle.service.get_session({"session_id": session_id}, presented=presented())
    assert viewed["output"]["session"]["revision"] == 1
    assert not any(event["outcome"] == "SIMULATED_RECORDED" for event in bundle.audit.events)


def test_permission_revoked_before_commit_does_not_record_a_run() -> None:
    bundle = build()
    session_id = _session(bundle)
    ready = threading.Event()
    release = threading.Event()
    real = bundle.repository.commit_run
    holder: dict[str, dict[str, object]] = {}

    def intercepted(*args, **kwargs):
        ready.set()
        assert release.wait(2)
        return real(*args, **kwargs)

    bundle.repository.commit_run = intercepted

    def caller() -> None:
        holder["result"] = _start(bundle, session_id)

    worker = threading.Thread(target=caller)
    worker.start()
    assert ready.wait(2)
    bundle.identity.decisions[("principal-a", "b.run.simulate")] = "DENY"
    release.set()
    worker.join(2)
    assert not worker.is_alive()
    started = holder["result"]
    assert started["error"]["code"] == "PERMISSION_DENIED"
    assert bundle.repository.unit.runs == {}
    viewed = bundle.service.get_session({"session_id": session_id}, presented=presented())
    assert viewed["output"]["session"]["revision"] == 1
    assert not any(event["outcome"] == "SIMULATED_RECORDED" for event in bundle.audit.events)


def _deny_at_commit(bundle, method_name: str, action: str, caller):
    ready = threading.Event()
    release = threading.Event()
    real = getattr(bundle.repository, method_name)

    def intercepted(*args, **kwargs):
        ready.set()
        assert release.wait(2)
        return real(*args, **kwargs)

    setattr(bundle.repository, method_name, intercepted)
    holder: dict[str, dict[str, object]] = {}

    def run() -> None:
        holder["result"] = caller()

    worker = threading.Thread(target=run)
    worker.start()
    assert ready.wait(2)
    bundle.identity.decisions[("principal-a", action)] = "DENY"
    release.set()
    worker.join(2)
    assert not worker.is_alive()
    return holder["result"]


def test_permission_revoked_before_session_message_or_cancel_commit() -> None:
    created = build()
    refused = _deny_at_commit(
        created,
        "commit_session",
        "b.session.create",
        lambda: created.service.create_session(
            {"idempotency_key": new_key()}, presented=presented()
        ),
    )
    assert refused["error"]["code"] == "PERMISSION_DENIED"
    assert created.repository.unit.sessions == {}
    assert not any(event["outcome"] == "CREATED" for event in created.audit.events)

    appended = build()
    session_id = _session(appended)
    before = len(appended.repository.unit.messages)
    refused = _deny_at_commit(
        appended,
        "commit_message",
        "b.message.append",
        lambda: appended.service.append_message(
            {
                "session_id": session_id,
                "idempotency_key": new_key(),
                "expected_revision": 1,
                "source_label": "USER_TEXT",
                "content": "not-committed",
            },
            presented=presented(),
        ),
    )
    assert refused["error"]["code"] == "PERMISSION_DENIED"
    assert len(appended.repository.unit.messages) == before
    assert appended.repository.unit.sessions[session_id].revision == 1
    assert not any(event["outcome"] == "APPENDED" for event in appended.audit.events)

    cancelled = build()
    session_id = _session(cancelled)
    started = _start(cancelled, session_id)
    run_id = started["output"]["run_id"]
    refused = _deny_at_commit(
        cancelled,
        "commit_cancel",
        "b.run.cancel",
        lambda: cancelled.service.cancel_run(
            {"run_id": run_id, "idempotency_key": new_key()},
            presented=presented(),
        ),
    )
    assert refused["error"]["code"] == "PERMISSION_DENIED"
    assert cancelled.repository.unit.runs[run_id].run_status == "SIMULATED_RECORDED"
    assert not any(event["outcome"] == "CANCELLED" for event in cancelled.audit.events)


def test_module_and_role_are_rechecked_before_session_commit() -> None:
    disabled = build()
    ready = threading.Event()
    release = threading.Event()
    real = disabled.repository.commit_session

    def intercepted(*args, **kwargs):
        ready.set()
        assert release.wait(2)
        return real(*args, **kwargs)

    disabled.repository.commit_session = intercepted
    holder: dict[str, dict[str, object]] = {}

    def create() -> None:
        holder["result"] = disabled.service.create_session(
            {"idempotency_key": new_key(), "role_id": "role-1", "department_id": "dept-1"},
            presented=presented(),
        )

    worker = threading.Thread(target=create)
    worker.start()
    assert ready.wait(2)
    disabled.gate.enabled = False
    release.set()
    worker.join(2)
    assert holder["result"]["error"]["code"] == "MODULE_DISABLED"
    assert disabled.repository.unit.sessions == {}
    assert not any(event["outcome"] == "CREATED" for event in disabled.audit.events)

    inactive = build()
    ready = threading.Event()
    release = threading.Event()
    real = inactive.repository.commit_session

    def intercepted_role(*args, **kwargs):
        ready.set()
        assert release.wait(2)
        return real(*args, **kwargs)

    inactive.repository.commit_session = intercepted_role
    holder = {}

    def create_role() -> None:
        holder["result"] = inactive.service.create_session(
            {"idempotency_key": new_key(), "role_id": "role-1", "department_id": "dept-1"},
            presented=presented(),
        )

    worker = threading.Thread(target=create_role)
    worker.start()
    assert ready.wait(2)
    inactive.roles.rows[("tenant-a", "role-1")] = type(inactive.roles.rows[("tenant-a", "role-1")])(
        status="FOUND", department_id="dept-1", is_active=False
    )
    release.set()
    worker.join(2)
    assert holder["result"]["error"]["code"] == "NO_RECORD"
    assert inactive.repository.unit.sessions == {}

