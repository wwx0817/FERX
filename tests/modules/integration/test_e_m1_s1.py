"""Behavior checks for the non-persistent P1-E-M1-01 S1 slice."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ferx.modules.integration.s1 import (
    AuthorizationLedger,
    DescribeRequest,
    FieldExample,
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
    describe_public_api_candidate,
    dry_run_external,
    get_connection_status,
    hold_unknown,
    local_software_dry_run,
    propose_protocol_mapping,
    read_external,
    reconcile_synthetic,
    write_external,
)

ROOT = Path(__file__).parents[3]
FOREIGN = "FOREIGN-MARKER-B"
SECRET = "super-secret-value"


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


def test_e_m1_s1_read_returns_records() -> None:
    result = read_external(_ready_read())
    assert result.code == ReadCode.RECORDS
    assert result.read_success is True
    assert result.records[0].fields == (("sku", "A"),)
    assert result.data_origin == "SYNTHETIC"
    assert result.connection_scope == "SYNTHETIC_FIXTURE"
    assert result.empty_reason is None
    assert result.live_connection_success is False
    assert result.customer_session_created is False
    assert result.authorization_claimed is False
    assert result.authorization_consumed is False
    assert result.business_success is False


def test_e_m1_s1_read_no_records() -> None:
    result = read_external(_ready_read(records=()))
    assert result.code == ReadCode.NO_RECORDS
    assert result.empty_reason == "NO_RECORDS"
    assert result.records == ()
    assert result.read_success is True
    assert result.data_origin == "SYNTHETIC"
    assert result.live_connection_success is False
    assert result.customer_session_created is False


def test_e_m1_s1_read_does_not_return_secrets() -> None:
    result = read_external(
        _ready_read(records=(SyntheticRecord("r", (("password", SECRET),)),))
    )
    assert result.code == ReadCode.PROJECTION_REFUSED
    assert result.records == ()
    assert result.read_success is False
    assert SECRET not in repr(result)


def test_e_m1_s1_state_declaration_is_not_connected() -> None:
    described = describe_connector(
        DescribeRequest(
            trusted=_trusted(),
            connector_id="sim-1",
            tenant_claim="ent-a",
            permission_decision_ref="d-ref-1",
            visible=True,
            module_enabled=True,
            configured=True,
        )
    )
    assert described.declaration is not None
    declaration = described.declaration
    assert declaration.connected is False
    assert declaration.healthy is False
    assert declaration.simulator_running is False
    assert declaration.customer_session_created is False
    assert declaration.capability_state == "CONTRACT_ONLY"
    assert declaration.enabled_by_default is False
    status = get_connection_status(
        StatusRequest(
            trusted=_trusted(),
            connector_id="sim-1",
            tenant_claim="ent-a",
            module_enabled=True,
            configured=True,
            declaration_only=True,
        )
    )
    assert status.status == "DECLARATION_ONLY"
    assert status.connected is False
    assert status.healthy is False
    read = read_external(_ready_read(declaration_only=True, scenario_connected=True))
    assert read.code == ReadCode.CONNECTOR_NOT_CONNECTED
    assert read.read_success is False
    assert read.empty_reason is None
    assert read.live_connection_success is False


@pytest.mark.parametrize(
    ("read_patch", "status_patch", "read_code", "status_name"),
    [
        (
            {"module_enabled": False},
            {"module_enabled": False},
            ReadCode.MODULE_DISABLED,
            "MODULE_DISABLED",
        ),
        (
            {"configured": False},
            {"configured": False},
            ReadCode.CONFIG_MISSING,
            "CONFIG_MISSING",
        ),
        (
            {"isolated": True},
            {"isolated": True},
            ReadCode.DEPENDENCY_ISOLATED,
            "ISOLATED",
        ),
        (
            {"scenario_connected": False},
            {"declaration_only": False},
            ReadCode.CONNECTOR_NOT_CONNECTED,
            "NOT_CONNECTED",
        ),
        (
            {"timed_out": True},
            {"probe_timed_out": True, "declaration_only": False},
            ReadCode.TIMEOUT,
            "NOT_CONNECTED",
        ),
        (
            {"result_unknown": True},
            {"probe_unknown": True, "declaration_only": False},
            ReadCode.RESULT_UNKNOWN,
            "UNAVAILABLE",
        ),
    ],
)
def test_e_m1_s1_state_unavailable_is_not_empty_or_connected(
    read_patch: dict[str, object],
    status_patch: dict[str, object],
    read_code: ReadCode,
    status_name: str,
) -> None:
    read = read_external(_ready_read(**read_patch))
    assert read.code == read_code
    assert read.read_success is False
    assert read.empty_reason is None
    assert read.records == ()
    assert read.live_connection_success is False
    assert read.customer_session_created is False
    status = get_connection_status(
        replace(
            StatusRequest(
                trusted=_trusted(),
                connector_id="sim-1",
                tenant_claim="ent-a",
                module_enabled=True,
                configured=True,
                isolated=False,
                declaration_only=False,
            ),
            **status_patch,
        )
    )
    assert status.status == status_name
    if read_code is ReadCode.CONNECTOR_NOT_CONNECTED:
        assert status.code == ReadCode.CONNECTOR_NOT_CONNECTED
    assert status.connected is False
    assert status.healthy is False
    assert status.simulator_running is False
    assert status.credential_ref is None


def test_e_m1_s1_state_manifest_stays_disabled() -> None:
    manifest = json.loads(
        (ROOT / "src/ferx/modules/integration/manifest.json").read_text()
    )
    assert manifest["capability_state"] == "CONTRACT_ONLY"
    assert manifest["enabled_by_default"] is False


def test_e_m1_s1_tenant_mismatch_hides_foreign_fields() -> None:
    result = read_external(
        _ready_read(
            tenant_claim="ent-b",
            records=(SyntheticRecord("foreign", (("sku", FOREIGN),)),),
        )
    )
    assert result.code == ReadCode.TENANT_FORBIDDEN
    assert result.records == ()
    assert result.empty_reason is None
    assert FOREIGN not in repr(result)
    status = get_connection_status(
        StatusRequest(
            trusted=_trusted(),
            connector_id="sim-1",
            tenant_claim="ent-b",
            module_enabled=True,
            configured=True,
        )
    )
    assert status.code == ReadCode.TENANT_FORBIDDEN
    assert status.status is None
    assert status.connected is False
    adapter = CountingAdapter()
    written = write_external(
        _ready_write(tenant_claim="ent-b", object_ref=FOREIGN),
        adapter,
    )
    assert written.code == WriteCode.TENANT_FORBIDDEN
    assert written.object_echo is None
    assert adapter.calls == []
    assert FOREIGN not in repr(written)


def test_e_m1_s1_tenant_object_denied_is_not_no_records() -> None:
    missing = read_external(_ready_read(permission_decision_ref=None))
    denied = read_external(_ready_read(object_permitted=False))
    for result in (missing, denied):
        assert result.code == ReadCode.OBJECT_FORBIDDEN
        assert result.code != ReadCode.NO_RECORDS
        assert result.records == ()
        assert result.empty_reason is None
        assert result.read_success is False


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        ({"permission_decision_ref": None}, WriteCode.APPROVAL_REQUIRED),
        ({"d_decision": "DENY"}, WriteCode.OBJECT_FORBIDDEN),
        ({"d_decision": None}, WriteCode.APPROVAL_REQUIRED),
        ({"approval_ref": None}, WriteCode.APPROVAL_REQUIRED),
        ({"claim_proof_ref": None}, WriteCode.APPROVAL_REQUIRED),
        ({"persistent_intent": False}, WriteCode.APPROVAL_REQUIRED),
    ],
)
def test_e_m1_s1_no_c_each_missing_proof_sends_nothing(
    patch: dict[str, object],
    code: WriteCode,
) -> None:
    adapter = CountingAdapter()
    result = write_external(_ready_write(**patch), adapter)
    assert result.code == code
    assert adapter.calls == []
    assert result.external_request_sent is False
    assert result.confirmed_succeeded is False
    assert result.business_success is False
    assert result.state != "SUCCEEDED"
    assert result.resend_permitted is False
    assert result.authorization_claimed is False
    assert result.authorization_consumed is False
    assert result.object_echo is None
    assert result.new_operation_created is False
    assert result.operation_id == "op-1"
    assert result.idempotency_key == "key-1"


def test_e_m1_s1_no_c_d_allow_does_not_replace_c() -> None:
    adapter = CountingAdapter()
    result = write_external(
        _ready_write(approval_ref=None, claim_proof_ref=None, persistent_intent=False),
        adapter,
    )
    assert result.code == WriteCode.APPROVAL_REQUIRED
    assert adapter.calls == []
    assert result.external_request_sent is False
    assert result.confirmed_succeeded is False


def test_e_m1_s1_no_c_complete_syntax_stays_unverified() -> None:
    adapter = CountingAdapter()
    result = write_external(_ready_write(), adapter)
    assert adapter.calls == []
    assert result.code == WriteCode.CAPABILITY_UNAVAILABLE
    assert result.external_request_sent is False
    assert result.confirmed_succeeded is False
    assert result.business_success is False
    assert result.state != "SUCCEEDED"
    assert result.resend_permitted is False
    assert result.operation_id == "op-1"


def test_e_m1_s1_no_c_revision_mismatch_sends_nothing() -> None:
    adapter = CountingAdapter()
    result = write_external(
        _ready_write(expected_revision="3", current_revision="2"),
        adapter,
    )
    assert adapter.calls == []
    assert result.code == WriteCode.REVISION_CONFLICT
    assert result.external_request_sent is False
    assert result.operation_id == "op-1"
    assert result.new_operation_created is False


def test_e_m1_s1_unknown_keeps_operation_and_does_not_resend() -> None:
    adapter = CountingAdapter()
    operation = _operation()
    held = hold_unknown(operation, adapter)
    assert held.operation_id == operation.operation_id
    assert held.idempotency_key == operation.idempotency_key
    assert held.key_changed is False
    assert held.new_operation_created is False
    assert held.external_resent is False
    assert held.business_success is False
    assert held.confirmed_succeeded is False
    assert held.state == "UNKNOWN"
    assert held.authorization_claimed is False
    assert held.authorization_consumed is False
    reconciled = reconcile_synthetic(
        operation,
        Observation(),
        adapter,
        trusted=_trusted(),
        object_ref="obj-1",
        action_permitted=True,
    )
    assert reconciled.operation_id == operation.operation_id
    assert reconciled.idempotency_key == operation.idempotency_key
    assert reconciled.external_resent is False
    assert reconciled.code == "RESULT_UNKNOWN"
    assert reconciled.business_success is False
    conflict = write_external(
        _ready_write(known_hash_for_key="hash-old"),
        adapter,
    )
    assert conflict.code == WriteCode.IDEMPOTENCY_CONFLICT
    assert conflict.operation_id == "op-1"
    assert conflict.idempotency_key == "key-1"
    assert conflict.key_changed is False
    assert conflict.new_operation_created is False
    assert adapter.calls == []


def test_e_m1_s1_unknown_http_success_is_not_business_success() -> None:
    adapter = CountingAdapter()
    operation = _operation()
    matched = reconcile_synthetic(
        operation,
        Observation(http_status=200, fields_match=True),
        adapter,
        trusted=_trusted(),
        object_ref="obj-1",
        action_permitted=True,
    )
    assert matched.http_is_business_success is False
    assert matched.business_success is False
    assert matched.confirmed_succeeded is False
    assert matched.state != "SUCCEEDED"
    assert matched.external_resent is False
    mismatched = reconcile_synthetic(
        operation,
        Observation(http_status=200, fields_match=False),
        adapter,
        trusted=_trusted(),
        object_ref="obj-1",
        action_permitted=True,
    )
    assert mismatched.code == "BUSINESS_RESULT_MISMATCH"
    assert mismatched.confirmed_succeeded is False
    assert mismatched.business_success is False
    assert mismatched.state != "SUCCEEDED"
    assert adapter.calls == []


def test_e_m1_s1_dry_run_public_port_unavailable() -> None:
    ledger = AuthorizationLedger()
    result = dry_run_external(ledger, idempotency_key="key-1")
    candidate = describe_public_api_candidate()
    assert result.code == "CAPABILITY_UNAVAILABLE"
    assert result.available is False
    assert result.is_public_preview is False
    assert result.c_preview_contract == "E-Q-C-DRY-RUN"
    assert result.c_preview_state == "OPEN"
    assert result.business_state_changed is False
    assert result.authorization_claimed is False
    assert result.authorization_consumed is False
    assert result.external_request_sent is False
    assert result.occupies_write_ledger is False
    assert ledger.claims == 0
    assert ledger.consumptions == 0
    assert ledger.occupied_keys == []
    assert candidate.contract_version == "0.1.0-proposed"
    assert candidate.sdk_delivered is False
    assert candidate.openapi_delivered is False
    assert candidate.grants_dry_run is False
    assert candidate.grants_write is False
    assert candidate.capability_state == "CONTRACT_ONLY"


def test_e_m1_s1_dry_run_local_computation_does_not_consume() -> None:
    ledger = AuthorizationLedger()
    result = local_software_dry_run(ledger)
    assert result.code == "LOCAL_ONLY"
    assert result.available is False
    assert result.is_public_preview is False
    assert result.business_state_changed is False
    assert result.authorization_claimed is False
    assert result.authorization_consumed is False
    assert result.external_request_sent is False
    assert result.occupies_write_ledger is False
    assert ledger.claims == 0
    assert ledger.consumptions == 0
    assert ledger.occupied_keys == []


def test_e_m1_s1_mapping_stays_unconfirmed() -> None:
    synthetic = FieldExample("qty", "1", "SYNTHETIC")
    public = FieldExample("qty", "1", "PUBLIC_REFERENCE")
    first = propose_protocol_mapping((synthetic,))
    second = propose_protocol_mapping((synthetic,))
    assert first == second
    assert first.disposition == "EXAMPLE_ONLY"
    assert first.industry_meaning == "UNCONFIRMED"
    assert first.confirmed_by_I is False
    assert first.official_mapping_created is False
    assert first.authoritative_version is None
    published = propose_protocol_mapping((public,))
    assert published.disposition == "EXAMPLE_ONLY"
    assert published.confirmed_by_I is False
    assert published.industry_meaning == "UNCONFIRMED"
    rejected = propose_protocol_mapping((FieldExample("qty", "1", "FACTORY_FACT"),))
    assert rejected.disposition == "REJECTED"
    assert rejected.confirmed_by_I is False
    assert rejected.industry_meaning == "UNCONFIRMED"
    assert rejected.official_mapping_created is False
    assert rejected.authoritative_version is None
