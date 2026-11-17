"""Counterexamples for the confirmed P1-E-M1-01 S1 repair."""

from dataclasses import replace

import pytest

from ferx.modules.integration.s1 import (
    DescribeRequest,
    LogicalOperation,
    Observation,
    ReadCode,
    ReadRequest,
    StatusRequest,
    SyntheticRecord,
    TrustedContext,
    WriteCode,
    WriteRequest,
    describe_connector,
    get_connection_status,
    hold_unknown,
    read_external,
    reconcile_external,
    reconcile_synthetic,
    write_external,
)

MARKER = "ZZMARKER99"


class CountingAdapter:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def send(self, operation_id: str) -> None:
        self.calls.append(operation_id)


def _trusted() -> TrustedContext:
    return TrustedContext("ent-a", "caller-1")


def _ready_read(**kwargs: object) -> ReadRequest:
    request = ReadRequest(
        trusted=_trusted(),
        connector_id="sim-1",
        object_ref="obj-1",
        tenant_claim="ent-a",
        permission_decision_ref="d-ref-1",
        credential_ref="d:ent-a:opaque-1",
        object_permitted=True,
        module_enabled=True,
        configured=True,
        isolated=False,
        declaration_only=False,
        scenario_connected=True,
        timed_out=False,
        result_unknown=False,
        records=(SyntheticRecord("r1", (("sku", "A"),)),),
        permitted_fields=("sku",),
    )
    return replace(request, **kwargs)


def _ready_write(**kwargs: object) -> WriteRequest:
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
    )
    return replace(request, **kwargs)


def _operation() -> LogicalOperation:
    return LogicalOperation(
        operation_id="op-1",
        idempotency_key="key-1",
        payload_canonical_hash="hash-1",
        enterprise_id="ent-a",
        state="UNKNOWN",
        object_ref="obj-1",
    )


@pytest.mark.parametrize(
    "field",
    [
        "access_token",
        "refresh_token",
        "client_secret",
        "connectionString",
        "database_url",
        " password ",
    ],
    ids=[
        "E-S1-R1-SECRET-access_token",
        "E-S1-R1-SECRET-refresh_token",
        "E-S1-R1-SECRET-client_secret",
        "E-S1-R1-SECRET-connectionString",
        "E-S1-R1-SECRET-database_url",
        "E-S1-R1-SECRET-password",
    ],
)
def test_e_s1_r1_secret_alias_is_not_projected(field: str) -> None:
    result = read_external(
        _ready_read(records=(SyntheticRecord("r", ((field, MARKER),)),))
    )
    assert result.code == ReadCode.PROJECTION_REFUSED
    assert result.read_success is False
    assert result.records == ()
    assert result.empty_reason is None
    assert MARKER not in repr(result)


def test_e_s1_r1_plain_sku_and_no_records_remain() -> None:
    present = read_external(_ready_read())
    empty = read_external(_ready_read(records=()))
    assert present.code == ReadCode.RECORDS
    assert present.records[0].fields == (("sku", "A"),)
    assert empty.code == ReadCode.NO_RECORDS
    assert empty.empty_reason == "NO_RECORDS"


@pytest.mark.parametrize(
    "field",
    ["object_permitted", "module_enabled", "configured"],
    ids=[
        "E-S1-R1-TYPE-object_permitted",
        "E-S1-R1-TYPE-module_enabled",
        "E-S1-R1-TYPE-configured",
    ],
)
def test_e_s1_r1_string_false_does_not_grant_read(field: str) -> None:
    result = read_external(_ready_read(**{field: "False"}))
    assert result.code == ReadCode.INPUT_REJECTED
    assert result.read_success is False
    assert result.records == ()
    assert MARKER not in repr(result)
    assert "A" not in repr(result)
    if field == "object_permitted":
        return
    described = describe_connector(
        replace(
            DescribeRequest(
                trusted=_trusted(),
                connector_id="sim-1",
                tenant_claim="ent-a",
                permission_decision_ref="d-ref-1",
                visible=True,
                module_enabled=True,
                configured=True,
            ),
            **{field: "False"},
        )
    )
    assert described.declaration is None
    assert described.code == "INPUT_REJECTED"
    status = get_connection_status(
        replace(
            StatusRequest(
                trusted=_trusted(),
                connector_id="sim-1",
                tenant_claim="ent-a",
                module_enabled=True,
                configured=True,
                declaration_only=False,
            ),
            **{field: "False"},
        )
    )
    assert status.status is None
    assert status.connected is False


def test_e_s1_r1_recon_context() -> None:
    adapter = CountingAdapter()
    foreign = LogicalOperation(
        operation_id="op-foreign",
        idempotency_key="key-foreign",
        payload_canonical_hash="hash-b",
        enterprise_id="ent-b",
        state="UNKNOWN",
        object_ref="obj-b",
    )
    public = reconcile_external(
        foreign,
        Observation(http_status=200, fields_match=False),
        adapter,
    )
    assert public.code == "CAPABILITY_UNAVAILABLE"
    assert public.operation_id == ""
    assert public.idempotency_key == ""
    assert public.code != "BUSINESS_RESULT_MISMATCH"
    assert "op-foreign" not in repr(public)
    assert "key-foreign" not in repr(public)
    local = reconcile_synthetic(
        foreign,
        Observation(fields_match=False),
        adapter,
        trusted=_trusted(),
        object_ref="obj-1",
        action_permitted=True,
    )
    assert local.code == "TENANT_FORBIDDEN"
    assert local.operation_id == ""
    assert local.idempotency_key == ""
    assert local.code != "BUSINESS_RESULT_MISMATCH"
    assert "op-foreign" not in repr(local)
    missing = reconcile_synthetic(
        _operation(),
        Observation(),
        adapter,
        trusted=None,
        object_ref=None,
        action_permitted=None,
    )
    assert missing.code == "CAPABILITY_UNAVAILABLE"
    assert missing.operation_id == ""
    assert "op-1" not in repr(missing)
    denied_action = reconcile_synthetic(
        _operation(),
        Observation(fields_match=False),
        adapter,
        trusted=_trusted(),
        object_ref="obj-1",
        action_permitted=False,
    )
    assert denied_action.operation_id == ""
    assert denied_action.code != "BUSINESS_RESULT_MISMATCH"
    assert adapter.calls == []


def test_e_s1_r1_unknown_refusal_keeps_logical_state() -> None:
    adapter = CountingAdapter()
    operation = _operation()
    held = hold_unknown(operation, adapter)
    refused = write_external(
        _ready_write(
            operation_id=operation.operation_id,
            idempotency_key=operation.idempotency_key,
            known_logical_state="UNKNOWN",
            approval_ref=None,
        ),
        adapter,
    )
    plain = write_external(_ready_write(approval_ref=None), adapter)
    assert held.state == "UNKNOWN"
    assert held.operation_id == operation.operation_id
    assert refused.logical_state == "UNKNOWN"
    assert refused.state == "ATTEMPT_NOT_SENT"
    assert refused.state != "FAILED_NOT_SENT"
    assert refused.attempt_not_sent is True
    assert refused.operation_id == operation.operation_id
    assert refused.idempotency_key == operation.idempotency_key
    assert refused.new_operation_created is False
    assert refused.external_request_sent is False
    assert "FAILED_NOT_SENT" not in repr(refused)
    assert plain.logical_state is None
    assert plain.state != "FAILED_NOT_SENT"
    assert plain.attempt_not_sent is True
    assert adapter.calls == []
    assert WriteCode.APPROVAL_REQUIRED == refused.code


class ProbeAdapter:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.points: list[str] = []

    def send(self, operation_id: str) -> None:
        self.calls.append(operation_id)

    def mark_send_point(self, operation_id: str) -> None:
        self.points.append(operation_id)


@pytest.mark.parametrize("ready", [True], ids=["E-S1-R1-05-GATE-REACHABLE"])
def test_e_s1_r1_05_gate_reachable(ready: bool) -> None:
    assert ready is True
    probe = ProbeAdapter()
    result = write_external(_ready_write(), probe)
    assert probe.points == ["op-1"]
    assert probe.calls == []
    assert result.code == WriteCode.CAPABILITY_UNAVAILABLE
    assert result.external_request_sent is False
    assert result.confirmed_succeeded is False
    assert result.business_success is False
    assert result.state != "SUCCEEDED"


@pytest.mark.parametrize("ready", [True], ids=["E-S1-R1-05-ZERO-CALL-FALSIFIABLE"])
def test_e_s1_r1_05_zero_call_falsifiable(ready: bool) -> None:
    assert ready is True
    blocked = ProbeAdapter()
    refusal = write_external(
        _ready_write(approval_ref=None),
        blocked,
        provider_gate_open=True,
    )
    assert blocked.points == []
    assert blocked.calls == []
    assert refusal.code == WriteCode.APPROVAL_REQUIRED
    assert refusal.external_request_sent is False
    opened = ProbeAdapter()
    admitted = write_external(_ready_write(), opened, provider_gate_open=True)
    assert opened.points == ["op-1"]
    assert opened.calls == ["op-1"]
    assert admitted.code == WriteCode.LOCAL_PROBE_SENT
    assert admitted.external_request_sent is True
    assert admitted.confirmed_succeeded is False
    assert admitted.business_success is False
    assert admitted.state != "SUCCEEDED"
    assert admitted.attempt_not_sent is False


@pytest.mark.parametrize(
    "patch",
    [
        {"permission_decision_ref": None},
        {"d_decision": None},
        {"permission_decision_ref": None, "d_decision": "DENY"},
    ],
    ids=[
        "E-S1-R1-06-D-MISSING-CODE",
        "E-S1-R1-06-D-INVALID-CODE",
        "E-S1-R1-06-D-DENY-WITHOUT-REF",
    ],
)
def test_e_s1_r1_06_d_missing_code(patch: dict[str, object]) -> None:
    probe = ProbeAdapter()
    result = write_external(_ready_write(**patch), probe, provider_gate_open=True)
    assert result.code == WriteCode.APPROVAL_REQUIRED
    assert result.code != WriteCode.OBJECT_FORBIDDEN
    assert probe.calls == []
    assert probe.points == []
    assert result.external_request_sent is False


@pytest.mark.parametrize("decision", ["DENY"], ids=["E-S1-R1-06-OBJECT-DENY-CODE"])
def test_e_s1_r1_06_object_deny_code(decision: str) -> None:
    probe = ProbeAdapter()
    result = write_external(
        _ready_write(d_decision=decision),
        probe,
        provider_gate_open=True,
    )
    assert result.code == WriteCode.OBJECT_FORBIDDEN
    assert probe.calls == []
    assert probe.points == []
    assert result.external_request_sent is False


@pytest.mark.parametrize("case", ["missing"], ids=["E-S1-R1-07-CRED-REF-MISSING"])
def test_e_s1_r1_07_credential_ref(case: str) -> None:
    assert case == "missing"
    hidden = read_external(
        _ready_read(
            credential_ref=None,
            records=(SyntheticRecord("r", (("sku", MARKER),)),),
        )
    )
    assert hidden.code == ReadCode.CREDENTIAL_REF_INVALID
    assert hidden.records == ()
    assert hidden.read_success is False
    assert MARKER not in repr(hidden)
    foreign = read_external(_ready_read(credential_ref="d:ent-b:opaque-1"))
    assert foreign.code == ReadCode.CREDENTIAL_REF_INVALID
    assert foreign.records == ()
    assert MARKER not in repr(foreign)
    probe = ProbeAdapter()
    missing = write_external(
        _ready_write(credential_ref=None),
        probe,
        provider_gate_open=True,
    )
    assert missing.code == WriteCode.CREDENTIAL_REF_INVALID
    owned = write_external(
        _ready_write(credential_ref="d:ent-b:opaque-1"),
        probe,
        provider_gate_open=True,
    )
    assert owned.code == WriteCode.CREDENTIAL_REF_INVALID
    assert probe.calls == []
    assert probe.points == []
    assert missing.external_request_sent is False
    assert owned.external_request_sent is False


@pytest.mark.parametrize(
    "field",
    ["access_token"],
    ids=["E-S1-R1-07-SECRET-FIELD-INDEPENDENT-CODE"],
)
def test_e_s1_r1_07_secret_field_code(field: str) -> None:
    result = read_external(
        _ready_read(records=(SyntheticRecord("r", ((field, MARKER),)),))
    )
    assert result.code == ReadCode.PROJECTION_REFUSED
    assert result.code != ReadCode.CREDENTIAL_REF_INVALID
    assert result.records == ()
    assert result.read_success is False
    assert MARKER not in repr(result)
