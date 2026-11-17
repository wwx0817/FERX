"""B-M1-SIMULATION: fixed simulated results, distinct failures, unknown cost."""

from __future__ import annotations

import json

from ferx.modules.ai_runtime.simulation import (
    CALL_TIMEOUT,
    RESULT_UNKNOWN,
    STEP_TIMED_OUT,
)
from tests.modules.ai_runtime.support import build, new_key, presented


def _session(bundle):
    created = bundle.service.create_session(
        {"idempotency_key": new_key()}, presented=presented()
    )
    return created["output"]["session_id"]


def _start(bundle, session_id, **extra):
    body = {
        "session_id": session_id,
        "idempotency_key": new_key(),
        "expected_revision": extra.pop("expected_revision", 1),
        "provider_intent": "SIMULATED_ONLY",
        "execution_environment_ref": extra.pop("execution_environment_ref", None),
        "prompt_text": extra.pop("prompt_text", "fixed-simulated-prompt"),
    }
    body.update(extra)
    return bundle.service.start_simulated_run(body, presented=presented())


def test_simulated_record_is_marked_and_cost_is_unknown() -> None:
    bundle = build()
    session_id = _session(bundle)
    started = _start(bundle, session_id, prompt_text="unique-prompt-must-not-leak")
    output = started["output"]
    assert output["result_kind"] == "SIMULATED_RECORDED"
    assert output["output_origin"] == "SIMULATED"
    assert output["data_origin"] == "SYNTHETIC"
    assert output["model_connection"] == "NOT_CONNECTED"
    assert output["completion_text"] is None
    assert output["versions"]["model_version"] is None
    assert output["versions"]["prompt_version"] is None
    assert output["versions"]["agent_version"] is None
    assert output["versions"]["status"] == "NOT_CONNECTED"
    assert output["versions"]["adapter_key"] == "SIMULATED_PLACEHOLDER"
    assert output["usage"]["status"] == "UNKNOWN"
    assert output["usage"]["input_tokens"] is None
    assert output["cost"]["status"] == "UNKNOWN"
    assert output["cost"]["amount"] is None
    assert output["cost"]["currency"] is None
    assert output["cost"]["amount"] != 0
    fetched = bundle.service.get_run({"run_id": output["run_id"]}, presented=presented())
    assert fetched["output"]["run"]["run_status"] == "SIMULATED_RECORDED"
    assert "unique-prompt-must-not-leak" not in json.dumps(bundle.service.events)
    assert "unique-prompt-must-not-leak" not in json.dumps(fetched)


def test_disabled_missing_config_and_timeout_are_not_a_normal_reply() -> None:
    disabled = build(enabled=False)
    refused = disabled.service.create_session(
        {"idempotency_key": new_key()}, presented=presented()
    )
    assert refused["error"]["code"] == "MODULE_DISABLED"
    assert "output" not in refused

    missing = build(present=False)
    refused = missing.service.create_session(
        {"idempotency_key": new_key()}, presented=presented()
    )
    assert refused["error"]["code"] == "CONFIG_MISSING"

    timed = build(directive=CALL_TIMEOUT, operations={"get_run"})
    session_id = _session(timed)
    started = _start(timed, session_id)
    run_id = started["output"]["run_id"]
    timeout = timed.service.get_run({"run_id": run_id}, presented=presented())
    assert timeout["error"]["code"] == "TIMEOUT"
    assert timeout["error"]["retryable"] is True
    assert "output" not in timeout
    assert "amount" not in json.dumps(timeout)
    assert timeout["error"]["code"] != "MODULE_DISABLED"


def test_step_timeout_and_unknown_stay_distinct_from_a_simulated_reply() -> None:
    timed = build(directive=STEP_TIMED_OUT, operations={"start_simulated_run"})
    session_id = _session(timed)
    refused = _start(timed, session_id)
    assert refused["error"]["code"] == "TIMEOUT"
    assert refused["error"]["reason"] == "SIMULATED_STEP_TIMED_OUT"
    assert "output" not in refused
    run_id = timed.audit.events[-1]["object_id"]
    fetched = timed.service.get_run({"run_id": run_id}, presented=presented())
    run = fetched["output"]["run"]
    assert run["run_status"] == "TIMED_OUT"
    assert run["completion_text"] is None
    assert run["cost"]["amount"] is None
    assert "result_kind" not in run

    unknown = build(directive=RESULT_UNKNOWN, operations={"start_simulated_run"})
    session_id = _session(unknown)
    refused = _start(unknown, session_id)
    assert refused["error"]["code"] == "RESULT_UNKNOWN"
    run_id = unknown.audit.events[-1]["object_id"]
    cancelled = unknown.service.cancel_run(
        {"run_id": run_id, "idempotency_key": new_key()},
        presented=presented(),
    )
    assert cancelled["error"]["code"] == "RESULT_UNKNOWN"
    still = unknown.service.get_run({"run_id": run_id}, presented=presented())
    assert still["output"]["run"]["run_status"] == "RESULT_UNKNOWN"


def test_environment_ref_and_bot_mode_do_not_start_a_real_agent() -> None:
    bundle = build(mode="BOT_PLACEHOLDER")
    session_id = _session(bundle)
    refused = _start(bundle, session_id, execution_environment_ref="cloud-computer")
    assert refused["error"]["code"] == "NOT_CONNECTED"
    assert bundle.repository.unit.runs == {}
    viewed = bundle.service.get_session({"session_id": session_id}, presented=presented())
    declaration = viewed["output"]["adapter_declaration"]
    assert declaration["mode"] == "BOT_PLACEHOLDER"
    assert declaration["execution_environment_ref"] is None
    assert declaration["adapter_key"] == "SIMULATED_PLACEHOLDER"


def test_cancel_does_not_advance_session_revision_or_call_out() -> None:
    bundle = build()
    session_id = _session(bundle)
    started = _start(bundle, session_id)
    before = bundle.service.get_session({"session_id": session_id}, presented=presented())
    key = new_key()
    cancelled = bundle.service.cancel_run(
        {"run_id": started["output"]["run_id"], "idempotency_key": key},
        presented=presented(),
    )
    assert cancelled["output"]["external_request_sent"] is False
    replay = bundle.service.cancel_run(
        {"run_id": started["output"]["run_id"], "idempotency_key": key},
        presented=presented(),
    )
    assert replay["output"]["result_kind"] == "REPLAYED"
    after = bundle.service.get_session({"session_id": session_id}, presented=presented())
    assert after["output"]["session"]["revision"] == before["output"]["session"]["revision"]


def test_audit_failure_writes_no_session() -> None:
    bundle = build(audit_ok=False)
    refused = bundle.service.create_session(
        {"idempotency_key": new_key()}, presented=presented()
    )
    assert refused["error"]["code"] == "AUDIT_UNAVAILABLE"
    assert bundle.repository.unit.sessions == {}
    assert bundle.audit.events == []


def test_approval_ref_is_rejected_before_idempotency() -> None:
    bundle = build()
    key = new_key()
    refused = bundle.service.create_session(
        {"idempotency_key": key, "approval_ref": "grant-1"},
        presented=presented(),
    )
    assert refused["error"]["reason"] == "APPROVAL_NOT_ACCEPTED"
    created = bundle.service.create_session(
        {"idempotency_key": key}, presented=presented()
    )
    assert created["output"]["result_kind"] == "CREATED"
