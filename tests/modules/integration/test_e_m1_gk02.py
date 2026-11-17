"""GK-02 simulated write/readback and the public no-C gate."""

from dataclasses import replace

import pytest

from ferx.modules.integration.s1 import (
    LogicalOperation,
    Observation,
    TrustedContext,
    WriteCode,
    WriteRequest,
    hold_unknown,
    reconcile_external,
    reconcile_synthetic,
    write_external,
)
from ferx.modules.integration.write_sim import (
    SimOutcome,
    TransactionPort,
    bind_module_transaction,
    simulate_write_readback,
)

MARKER = "GK02-SECRET"


class CountingAdapter:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def send(self, operation_id: str) -> None:
        self.calls.append(operation_id)


def _trusted() -> TrustedContext:
    return TrustedContext("ent-a", "caller-1")


def _write(**kwargs: object) -> WriteRequest:
    request = WriteRequest(
        trusted=_trusted(),
        connector_id="sim-1",
        object_ref="obj-1",
        idempotency_key="key-1",
        payload_canonical_hash="hash-1",
        operation_id="op-1",
        tenant_claim="ent-a",
        permission_decision_ref="d-1",
        credential_ref="d:ent-a:opaque-1",
        d_decision="ALLOW",
        approval_ref="c-approval",
        claim_proof_ref="c-claim",
        persistent_intent=True,
        expected_revision="2",
        current_revision="2",
        known_hash_for_key="hash-1",
        known_logical_state="UNKNOWN",
    )
    return replace(request, **kwargs)  # type: ignore[arg-type]


def _sim(**kwargs: object) -> SimOutcome:
    values: dict[str, object] = {
        "trusted": _trusted(),
        "operation_id": "op-1",
        "idempotency_key": "key-1",
        "payload_canonical_hash": "hash-1",
        "enterprise_id": "ent-a",
        "object_ref": "obj-1",
        "action_permitted": True,
        "payload_fields": (("sku", "A"),),
        "known_hash_for_key": "hash-1",
        "observation": Observation(fields_match=True),
    }
    values.update(kwargs)
    return simulate_write_readback(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("case", ["public"], ids=["E-M1-NO-C"])
def test_e_m1_no_c_public_write_stays_unsent(case: str) -> None:
    assert case == "public"
    adapter = CountingAdapter()
    missing = (
        {"approval_ref": None},
        {"claim_proof_ref": None},
        {"persistent_intent": False},
        {"permission_decision_ref": None},
        {"d_decision": "DENY"},
    )
    for patch in missing:
        result = write_external(_write(**patch), adapter, provider_gate_open=True)
        assert result.external_request_sent is False
        assert result.confirmed_succeeded is False
        assert result.business_success is False
        assert result.state != "SUCCEEDED"
        assert result.operation_id == "op-1"
        assert result.idempotency_key == "key-1"
    assert adapter.calls == []
    complete = write_external(_write(), adapter)
    assert complete.code == WriteCode.CAPABILITY_UNAVAILABLE
    assert complete.external_request_sent is False
    assert complete.logical_state == "UNKNOWN"
    assert complete.operation_id == "op-1"
    assert complete.idempotency_key == "key-1"
    assert adapter.calls == []
    probe = CountingAdapter()
    opened = write_external(_write(), probe, provider_gate_open=True)
    assert opened.code == WriteCode.LOCAL_PROBE_SENT
    assert opened.external_request_sent is True
    assert opened.confirmed_succeeded is False
    assert opened.business_success is False
    assert opened.state != "SUCCEEDED"
    assert probe.calls == ["op-1"]


def test_e_m1_simulated_readback_binds_operation_and_hides_secrets() -> None:
    matched = _sim()
    assert matched.code == "SIMULATED_READBACK"
    assert matched.execution == "SIMULATED"
    assert matched.data_origin == "SIMULATED"
    assert matched.operation_id == "op-1"
    assert matched.idempotency_key == "key-1"
    assert matched.external_request_sent is False
    assert matched.confirmed_succeeded is False
    assert matched.business_success is False
    assert matched.stored is False
    assert matched.new_operation_created is False
    assert matched.key_changed is False
    mismatch = _sim(observation=Observation(http_status=200, fields_match=False))
    assert mismatch.code == "BUSINESS_RESULT_MISMATCH"
    assert mismatch.confirmed_succeeded is False
    assert mismatch.business_success is False
    undecided = _sim(observation=Observation(http_status=200, fields_match=None))
    assert undecided.code == "RESULT_UNKNOWN"
    assert undecided.operation_id == "op-1"
    assert undecided.idempotency_key == "key-1"
    assert undecided.key_changed is False
    unknown = _sim(observation=None)
    assert unknown.code == "RESULT_UNKNOWN"
    assert unknown.operation_id == "op-1"
    assert unknown.key_changed is False
    conflict = _sim(known_hash_for_key="hash-old")
    assert conflict.code == "IDEMPOTENCY_CONFLICT"
    assert conflict.operation_id == "op-1"
    assert conflict.idempotency_key == "key-1"
    assert conflict.new_operation_created is False
    foreign = _sim(enterprise_id="ent-b", object_ref=MARKER)
    assert foreign.code == "TENANT_FORBIDDEN"
    assert foreign.operation_id == ""
    assert foreign.idempotency_key == ""
    assert MARKER not in repr(foreign)
    denied = _sim(action_permitted="True")
    assert denied.code == "OBJECT_FORBIDDEN"
    assert denied.operation_id == ""
    secret = _sim(payload_fields=(("password", MARKER),))
    assert secret.code == "PROJECTION_REFUSED"
    assert secret.stored is False
    assert secret.external_request_sent is False
    assert MARKER not in repr(secret)
    assert bind_module_transaction(TransactionPort()) == "DEPENDENCY_UNAVAILABLE"
    assert bind_module_transaction(None) == "DEPENDENCY_UNAVAILABLE"


def test_e_m1_unknown_reconcile_keeps_the_original_key() -> None:
    adapter = CountingAdapter()
    operation = LogicalOperation(
        operation_id="op-1",
        idempotency_key="key-1",
        payload_canonical_hash="hash-1",
        enterprise_id="ent-a",
        state="UNKNOWN",
        object_ref="obj-1",
    )
    held = hold_unknown(operation, adapter)
    assert held.code == "RESULT_UNKNOWN"
    assert held.operation_id == "op-1"
    assert held.idempotency_key == "key-1"
    assert held.key_changed is False
    assert held.new_operation_created is False
    assert held.external_resent is False
    assert held.confirmed_succeeded is False
    public = reconcile_external(
        operation,
        Observation(http_status=200, fields_match=True),
        adapter,
    )
    assert public.code == "CAPABILITY_UNAVAILABLE"
    assert public.operation_id == ""
    assert public.idempotency_key == ""
    assert public.confirmed_succeeded is False
    synthetic = reconcile_synthetic(
        operation,
        Observation(http_status=200, fields_match=True),
        adapter,
        trusted=_trusted(),
        object_ref="obj-1",
        action_permitted=True,
    )
    assert synthetic.code == "RESULT_UNKNOWN"
    assert synthetic.operation_id == "op-1"
    assert synthetic.idempotency_key == "key-1"
    assert synthetic.key_changed is False
    assert synthetic.confirmed_succeeded is False
    assert synthetic.business_success is False
    assert adapter.calls == []


class MarkingAdapter(CountingAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.marks: list[str] = []

    def mark_send_point(self, operation_id: str) -> None:
        self.marks.append(operation_id)


def test_e_m1_write_gate_stops_before_the_send_point() -> None:
    holes = (
        {"expected_revision": None, "current_revision": None},
        {"expected_revision": None, "current_revision": "2"},
        {"expected_revision": "", "current_revision": ""},
        {"expected_revision": " ", "current_revision": " "},
        {"object_ref": ""},
        {"object_ref": "   "},
        {"object_ref": None},
    )
    for patch in holes:
        adapter = MarkingAdapter()
        result = write_external(
            _write(**patch),
            adapter,
            provider_gate_open=True,
        )
        assert result.external_request_sent is False
        assert result.attempt_not_sent is True
        assert result.confirmed_succeeded is False
        assert result.business_success is False
        assert adapter.calls == []
        assert adapter.marks == []
        if "object_ref" in patch:
            assert result.code == WriteCode.INPUT_REJECTED
        else:
            assert result.code == WriteCode.REVISION_CONFLICT


def test_e_m1_simulated_readback_requires_a_bool_and_an_object() -> None:
    for match in ("True", 1, "yes"):
        outcome = _sim(observation=Observation(fields_match=match))
        assert outcome.code == "RESULT_UNKNOWN"
        assert outcome.confirmed_succeeded is False
        assert outcome.business_success is False
        assert outcome.external_request_sent is False
        assert outcome.operation_id == "op-1"
        assert outcome.key_changed is False
    for object_ref in ("", "   "):
        missing = _sim(object_ref=object_ref)
        assert missing.code == "OBJECT_FORBIDDEN"
        assert missing.operation_id == ""
        assert missing.idempotency_key == ""
        assert missing.external_request_sent is False
    kept = _sim()
    assert kept.code == "SIMULATED_READBACK"
    assert kept.confirmed_succeeded is False
