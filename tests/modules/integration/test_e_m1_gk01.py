"""GK-01 matrix for the replaceable E read port.

These cases exercise the synthetic adapter and the read service.
They do not prove a live ERP session, a D confirmation, or a C claim.
"""

import logging
from dataclasses import dataclass

import pytest

from ferx.modules.integration.protocol import ConnectorProbe, SyntheticConnector
from ferx.modules.integration.s1 import (
    LogicalOperation,
    Observation,
    ReadCode,
    ReadRequest,
    SyntheticRecord,
    TrustedContext,
    WriteCode,
    hold_unknown,
    read_external,
    reconcile_synthetic,
    write_external,
)

MARKER = "GK01-MARKER"
SECRET = "gk01-secret-value"


class CountingAdapter:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def send(self, operation_id: str) -> None:
        self.calls.append(operation_id)


@dataclass
class ScriptedConnector:
    probe_value: ConnectorProbe
    records: tuple[SyntheticRecord, ...]
    probes: int = 0
    fetches: int = 0

    def probe(self) -> ConnectorProbe:
        self.probes += 1
        return self.probe_value

    def fetch_records(self) -> tuple[object, ...]:
        self.fetches += 1
        return self.records


def _trusted() -> TrustedContext:
    return TrustedContext("ent-a", "caller-1")


def _ready(**kwargs: object) -> ReadRequest:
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
    from dataclasses import replace

    return replace(request, **kwargs)


def _open_probe(**kwargs: object) -> ConnectorProbe:
    probe = ConnectorProbe(
        module_enabled=True,
        configured=True,
        isolated=False,
        declaration_only=False,
        scenario_connected=True,
        timed_out=False,
        result_unknown=False,
    )
    from dataclasses import replace

    return replace(probe, **kwargs)


def _operation() -> LogicalOperation:
    return LogicalOperation(
        operation_id="op-1",
        idempotency_key="key-1",
        payload_canonical_hash="hash-1",
        enterprise_id="ent-a",
        state="UNKNOWN",
        object_ref="obj-1",
    )


def _ready_write():
    from ferx.modules.integration.s1 import WriteRequest

    return WriteRequest(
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


@pytest.mark.parametrize("case", ["records"], ids=["E-M1-READ"])
def test_e_m1_read_synthetic_records_and_empty(case: str) -> None:
    assert case == "records"
    present = read_external(_ready())
    empty = read_external(_ready(records=()))
    disabled = read_external(_ready(module_enabled=False))
    missing = read_external(_ready(configured=False))
    closed = read_external(_ready(scenario_connected=False))
    assert present.code == ReadCode.RECORDS
    assert present.data_origin == "SYNTHETIC"
    assert present.live_connection_success is False
    assert present.records[0].fields == (("sku", "A"),)
    assert empty.code == ReadCode.NO_RECORDS
    assert empty.empty_reason == "NO_RECORDS"
    assert empty.read_success is True
    assert disabled.code == ReadCode.MODULE_DISABLED
    assert disabled.empty_reason is None
    assert disabled.read_success is False
    assert missing.code == ReadCode.CONFIG_MISSING
    assert missing.code != ReadCode.NO_RECORDS
    assert closed.code == ReadCode.CONNECTOR_NOT_CONNECTED
    assert closed.live_connection_success is False
    assert present.business_success is False


@pytest.mark.parametrize("case", ["boundary"], ids=["E-M1-AUTH"])
def test_e_m1_auth_tenant_credential_and_fields(
    case: str, caplog: pytest.LogCaptureFixture
) -> None:
    assert case == "boundary"
    foreign = SyntheticConnector(
        _ready(records=(SyntheticRecord("b", (("sku", MARKER),)),))
    )
    denied = read_external(_ready(tenant_claim="ent-b", object_ref=MARKER), foreign)
    assert denied.code == ReadCode.TENANT_FORBIDDEN
    assert denied.records == ()
    assert foreign.probe_calls == 0
    assert foreign.fetch_calls == 0
    assert MARKER not in repr(denied)
    credential = read_external(_ready(credential_ref="d:ent-b:opaque-1"))
    assert credential.code == ReadCode.CREDENTIAL_REF_INVALID
    assert credential.records == ()
    hidden = read_external(
        _ready(
            permitted_fields=None,
            records=(SyntheticRecord("r", (("sku", MARKER),)),),
        )
    )
    assert hidden.code == ReadCode.OBJECT_FORBIDDEN
    assert hidden.records == ()
    assert MARKER not in repr(hidden)
    narrowed = read_external(_ready(permitted_fields=("other",)))
    assert narrowed.code == ReadCode.OBJECT_FORBIDDEN
    assert narrowed.records == ()
    with caplog.at_level(logging.DEBUG):
        secret = read_external(
            _ready(
                permitted_fields=("password",),
                records=(SyntheticRecord("r", (("password", SECRET),)),),
            )
        )
    assert secret.code == ReadCode.PROJECTION_REFUSED
    assert secret.records == ()
    assert SECRET not in repr(secret)
    assert SECRET not in caplog.text


@pytest.mark.parametrize("case", ["fault"], ids=["E-M1-FAULT"])
def test_e_m1_fault_unknown_mismatch_and_isolation(case: str) -> None:
    assert case == "fault"
    adapter = CountingAdapter()
    operation = _operation()
    held = hold_unknown(operation, adapter)
    refused = write_external(_ready_write(), adapter)
    assert held.state == "UNKNOWN"
    assert held.operation_id == operation.operation_id
    assert held.external_resent is False
    assert refused.logical_state == "UNKNOWN"
    assert refused.external_request_sent is False
    assert adapter.calls == []
    mismatched = reconcile_synthetic(
        operation,
        Observation(http_status=200, fields_match=False),
        adapter,
        trusted=_trusted(),
        object_ref="obj-1",
        action_permitted=True,
    )
    assert mismatched.code == "BUSINESS_RESULT_MISMATCH"
    assert mismatched.business_success is False
    assert mismatched.confirmed_succeeded is False
    assert mismatched.external_resent is False
    assert adapter.calls == []
    blocked = ScriptedConnector(
        _open_probe(isolated=True),
        (SyntheticRecord("iso", (("sku", MARKER),)),),
    )
    other = ScriptedConnector(
        _open_probe(),
        (SyntheticRecord("ok", (("sku", "ALT"),)),),
    )
    isolated = read_external(_ready(connector_id="sim-iso"), blocked)
    healthy = read_external(_ready(connector_id="sim-ok"), other)
    assert isolated.code == ReadCode.DEPENDENCY_ISOLATED
    assert isolated.records == ()
    assert blocked.fetches == 0
    assert MARKER not in repr(isolated)
    assert healthy.code == ReadCode.RECORDS
    assert healthy.records[0].fields == (("sku", "ALT"),)
    assert healthy.data_origin == "SYNTHETIC"
    assert other.fetches == 1
    assert other.probes == 1


def test_e_m1_read_timeout_does_not_fetch() -> None:
    port = SyntheticConnector(_ready(timed_out=True))
    result = read_external(_ready(timed_out=True), port)
    assert result.code == ReadCode.TIMEOUT
    assert result.read_success is False
    assert result.records == ()
    assert port.probe_calls == 1
    assert port.fetch_calls == 0
    exhausted = SyntheticConnector(_ready())
    budget = read_external(_ready(timeout_budget_ms=0), exhausted)
    assert budget.code == ReadCode.TIMEOUT
    assert exhausted.fetch_calls == 0


def test_e_m1_read_codes_stay_exclusive() -> None:
    samples = (
        (_ready(), ReadCode.RECORDS, True),
        (_ready(records=()), ReadCode.NO_RECORDS, True),
        (_ready(module_enabled=False), ReadCode.MODULE_DISABLED, False),
        (_ready(configured=False), ReadCode.CONFIG_MISSING, False),
        (_ready(isolated=True), ReadCode.DEPENDENCY_ISOLATED, False),
        (_ready(timed_out=True), ReadCode.TIMEOUT, False),
        (_ready(result_unknown=True), ReadCode.RESULT_UNKNOWN, False),
        (_ready(declaration_only=True), ReadCode.CONNECTOR_NOT_CONNECTED, False),
        (_ready(isolated=True, timed_out=True), ReadCode.DEPENDENCY_ISOLATED, False),
    )
    seen: set[str] = set()
    for request, code, success in samples:
        result = read_external(request)
        assert result.code == code
        assert result.read_success is success
        assert (result.code == ReadCode.NO_RECORDS) is (
            result.empty_reason == "NO_RECORDS"
        )
        if success:
            assert result.data_origin == "SYNTHETIC"
        else:
            assert result.records == ()
            assert result.data_origin is None
        seen.add(result.code)
    assert ReadCode.RECORDS in seen
    assert ReadCode.TIMEOUT in seen
    assert WriteCode.CAPABILITY_UNAVAILABLE != ReadCode.RECORDS
