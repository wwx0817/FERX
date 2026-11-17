"""Non-persistent S1 slice for module E.

Local deterministic computation only. No customer session, no C claim,
and no statement that module M1 is approved.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from ferx.modules.integration.protocol import ConnectorProtocol, SyntheticConnector

SLICE_ID = "P1-E-M1-01-S1"
CONTRACT_VERSION = "0.1.0-proposed"
CAPABILITY_STATE = "CONTRACT_ONLY"
DATA_ORIGIN_SYNTHETIC = "SYNTHETIC"
CONNECTION_SCOPE_FIXTURE = "SYNTHETIC_FIXTURE"
INDUSTRY_UNCONFIRMED = "UNCONFIRMED"
C_PREVIEW_QUESTION = "E-Q-C-DRY-RUN"

# Confirmed aliases after case, separator, and edge whitespace are removed.
# A finite name list does not certify that arbitrary free text has no secret.
_SECRET_NORMALIZED = frozenset(
    {
        "password",
        "passwd",
        "token",
        "secret",
        "credential",
        "connectionstring",
        "apikey",
        "authorization",
        "accesstoken",
        "refreshtoken",
        "clientsecret",
        "databaseurl",
    }
)
_ALLOWED_SAMPLES = frozenset({"SYNTHETIC", "PUBLIC_REFERENCE"})


class ReadCode(StrEnum):
    RECORDS = "RECORDS"
    NO_RECORDS = "NO_RECORDS"
    TENANT_FORBIDDEN = "TENANT_FORBIDDEN"
    OBJECT_FORBIDDEN = "OBJECT_FORBIDDEN"
    MODULE_DISABLED = "MODULE_DISABLED"
    CONFIG_MISSING = "CONFIG_MISSING"
    DEPENDENCY_ISOLATED = "DEPENDENCY_ISOLATED"
    TIMEOUT = "TIMEOUT"
    RESULT_UNKNOWN = "RESULT_UNKNOWN"
    CONNECTOR_NOT_CONNECTED = "CONNECTOR_NOT_CONNECTED"
    CREDENTIAL_REF_INVALID = "CREDENTIAL_REF_INVALID"
    PROJECTION_REFUSED = "PROJECTION_REFUSED"
    INPUT_REJECTED = "INPUT_REJECTED"


class DescribeCode(StrEnum):
    DECLARATION_ONLY = "DECLARATION_ONLY"
    TENANT_FORBIDDEN = "TENANT_FORBIDDEN"
    OBJECT_FORBIDDEN = "OBJECT_FORBIDDEN"
    MODULE_DISABLED = "MODULE_DISABLED"
    CONFIG_MISSING = "CONFIG_MISSING"
    INPUT_REJECTED = "INPUT_REJECTED"


class StatusName(StrEnum):
    NOT_CONNECTED = "NOT_CONNECTED"
    MODULE_DISABLED = "MODULE_DISABLED"
    CONFIG_MISSING = "CONFIG_MISSING"
    ISOLATED = "ISOLATED"
    DECLARATION_ONLY = "DECLARATION_ONLY"
    UNAVAILABLE = "UNAVAILABLE"


class WriteCode(StrEnum):
    TENANT_FORBIDDEN = "TENANT_FORBIDDEN"
    OBJECT_FORBIDDEN = "OBJECT_FORBIDDEN"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    REVISION_CONFLICT = "REVISION_CONFLICT"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    CAPABILITY_UNAVAILABLE = "CAPABILITY_UNAVAILABLE"
    CREDENTIAL_REF_INVALID = "CREDENTIAL_REF_INVALID"
    LOCAL_PROBE_SENT = "LOCAL_PROBE_SENT"
    INPUT_REJECTED = "INPUT_REJECTED"


class RefusalState(StrEnum):
    """Public results are not SUCCEEDED. LOCAL_PROBE is only an injected counter."""

    ATTEMPT_NOT_SENT = "ATTEMPT_NOT_SENT"
    UNKNOWN = "UNKNOWN"
    LOCAL_PROBE = "LOCAL_PROBE"


class WriteAdapter(Protocol):
    def send(self, operation_id: str) -> None:
        """Count one local probe. The default write path does not call this."""


@dataclass(frozen=True, slots=True)
class TrustedContext:
    enterprise_id: str
    caller_id: str


@dataclass(frozen=True, slots=True)
class SyntheticRecord:
    record_id: str
    fields: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ReadRequest:
    trusted: TrustedContext
    connector_id: str
    object_ref: str
    tenant_claim: str | None = None
    permission_decision_ref: str | None = None
    credential_ref: str | None = None
    object_permitted: bool = False
    module_enabled: bool = False
    configured: bool = False
    isolated: bool = False
    declaration_only: bool = True
    scenario_connected: bool = False
    timed_out: bool = False
    result_unknown: bool = False
    records: tuple[SyntheticRecord, ...] = ()
    permitted_fields: tuple[str, ...] | None = None
    timeout_budget_ms: int | None = None


@dataclass(frozen=True, slots=True)
class ReadResult:
    code: ReadCode
    records: tuple[SyntheticRecord, ...]
    empty_reason: str | None
    data_origin: str | None
    read_success: bool
    live_connection_success: bool
    connection_scope: str | None
    customer_session_created: bool
    authorization_claimed: bool
    authorization_consumed: bool
    business_success: bool


@dataclass(frozen=True, slots=True)
class DescribeRequest:
    trusted: TrustedContext
    connector_id: str
    tenant_claim: str | None = None
    permission_decision_ref: str | None = None
    visible: bool = False
    module_enabled: bool = False
    configured: bool = False


@dataclass(frozen=True, slots=True)
class ConnectorDeclaration:
    connector_id: str
    protocol_candidate: str
    capability_state: str
    enabled_by_default: bool
    connected: bool
    healthy: bool
    simulator_running: bool
    customer_session_created: bool


@dataclass(frozen=True, slots=True)
class DescribeResult:
    code: DescribeCode
    declaration: ConnectorDeclaration | None


@dataclass(frozen=True, slots=True)
class StatusRequest:
    trusted: TrustedContext
    connector_id: str
    tenant_claim: str | None = None
    module_enabled: bool = False
    configured: bool = False
    isolated: bool = False
    declaration_only: bool = True
    probe_timed_out: bool = False
    probe_unknown: bool = False


@dataclass(frozen=True, slots=True)
class StatusResult:
    code: str
    status: str | None
    connected: bool
    healthy: bool
    simulator_running: bool
    customer_session_created: bool
    credential_ref: None


@dataclass(frozen=True, slots=True)
class WriteRequest:
    trusted: TrustedContext
    connector_id: str
    object_ref: str
    idempotency_key: str
    payload_canonical_hash: str
    operation_id: str
    tenant_claim: str | None = None
    permission_decision_ref: str | None = None
    credential_ref: str | None = None
    d_decision: str | None = None
    approval_ref: str | None = None
    claim_proof_ref: str | None = None
    persistent_intent: bool = False
    expected_revision: str | None = None
    current_revision: str | None = None
    known_hash_for_key: str | None = None
    known_logical_state: str | None = None


@dataclass(frozen=True, slots=True)
class WriteResult:
    code: WriteCode
    state: RefusalState
    operation_id: str
    idempotency_key: str
    external_request_sent: bool
    business_success: bool
    confirmed_succeeded: bool
    new_operation_created: bool
    key_changed: bool
    resend_permitted: bool
    authorization_claimed: bool
    authorization_consumed: bool
    object_echo: None
    logical_state: str | None
    attempt_not_sent: bool


@dataclass(frozen=True, slots=True)
class LogicalOperation:
    operation_id: str
    idempotency_key: str
    payload_canonical_hash: str
    enterprise_id: str
    state: str
    object_ref: str | None = None


@dataclass(frozen=True, slots=True)
class Observation:
    http_status: int | None = None
    fields_match: bool | None = None


@dataclass(frozen=True, slots=True)
class OutcomeResult:
    operation_id: str
    idempotency_key: str
    state: str | None
    code: str
    external_resent: bool
    new_operation_created: bool
    key_changed: bool
    business_success: bool
    confirmed_succeeded: bool
    authorization_claimed: bool
    authorization_consumed: bool
    http_is_business_success: bool


@dataclass(slots=True)
class AuthorizationLedger:
    claims: int = 0
    consumptions: int = 0
    occupied_keys: list[str] | None = None

    def __post_init__(self) -> None:
        if self.occupied_keys is None:
            self.occupied_keys = []


@dataclass(frozen=True, slots=True)
class DryRunResult:
    code: str
    available: bool
    is_public_preview: bool
    business_state_changed: bool
    authorization_claimed: bool
    authorization_consumed: bool
    external_request_sent: bool
    occupies_write_ledger: bool
    c_preview_contract: str
    c_preview_state: str


@dataclass(frozen=True, slots=True)
class FieldExample:
    protocol_field: str
    example_value: str
    sample_classification: str


@dataclass(frozen=True, slots=True)
class MappingProposal:
    disposition: str
    industry_meaning: str
    confirmed_by_I: bool
    official_mapping_created: bool
    authoritative_version: str | None
    code: str


@dataclass(frozen=True, slots=True)
class PublicApiCandidate:
    contract_version: str
    sdk_delivered: bool
    openapi_delivered: bool
    grants_read: bool
    grants_write: bool
    grants_dry_run: bool
    grants_reconcile: bool
    capability_state: str


def _present(value: str | None) -> bool:
    return value is not None and bool(value.strip())


def _revision_token(value: object) -> str | None:
    """A blank revision is not evidence that the object was checked."""
    if type(value) is not str or value.strip() == "":
        return None
    return value


def _tenant_conflict(trusted: TrustedContext, claim: str | None) -> bool:
    return claim is not None and claim != trusted.enterprise_id


def _bools_invalid(*values: object) -> bool:
    return any(type(value) is not bool for value in values)


def _normalize_field_name(name: str) -> str:
    return "".join(ch for ch in name.strip().casefold() if ch.isalnum())


def _is_secret_name(name: str) -> bool:
    return _normalize_field_name(name) in _SECRET_NORMALIZED


def _credential_invalid(enterprise_id: str, ref: object) -> bool:
    """Local shape only. A match does not mean D has confirmed the credential."""
    if type(enterprise_id) is not str or type(ref) is not str:
        return True
    prefix = f"d:{enterprise_id}:"
    if not ref.startswith(prefix):
        return True
    token = ref[len(prefix) :]
    if token == "" or any(character.isspace() for character in token):
        return True
    return _is_secret_name(token)


def _blank_read(code: ReadCode) -> ReadResult:
    return ReadResult(
        code=code,
        records=(),
        empty_reason=None,
        data_origin=None,
        read_success=False,
        live_connection_success=False,
        connection_scope=None,
        customer_session_created=False,
        authorization_claimed=False,
        authorization_consumed=False,
        business_success=False,
    )


def _exposes_secret(records: tuple[SyntheticRecord, ...]) -> bool:
    for record in records:
        for key, _value in record.fields:
            if type(key) is not str or _is_secret_name(key):
                return True
    return False


def _field_decision_invalid(fields: object) -> bool:
    if fields is None:
        return False
    if type(fields) is not tuple:
        return True
    return any(type(item) is not str for item in fields)


def _budget_invalid(budget: object) -> bool:
    return budget is not None and type(budget) is not int


def _budget_exhausted(budget: object) -> bool:
    """Local substitute: an int below 1 means the budget flag is spent.

    This is not a deadline. A live connector adds one after it is admitted.
    """
    return type(budget) is int and budget < 1


def _fields_outside_allow_list(
    records: tuple[SyntheticRecord, ...],
    permitted_fields: tuple[str, ...] | None,
) -> bool:
    """Records need an explicit field allow-list. None does not mean every field."""
    if not records:
        return False
    if permitted_fields is None:
        return True
    allowed = {_normalize_field_name(name) for name in permitted_fields}
    for record in records:
        for key, _value in record.fields:
            if type(key) is not str or _normalize_field_name(key) not in allowed:
                return True
    return False


def _synthetic_success(
    code: ReadCode, records: tuple[SyntheticRecord, ...]
) -> ReadResult:
    empty = code == ReadCode.NO_RECORDS
    return ReadResult(
        code=code,
        records=records,
        empty_reason="NO_RECORDS" if empty else None,
        data_origin=DATA_ORIGIN_SYNTHETIC,
        read_success=True,
        live_connection_success=False,
        connection_scope=CONNECTION_SCOPE_FIXTURE,
        customer_session_created=False,
        authorization_claimed=False,
        authorization_consumed=False,
        business_success=False,
    )


def _checked_records(raw: tuple[object, ...]) -> tuple[SyntheticRecord, ...] | None:
    checked: list[SyntheticRecord] = []
    for item in raw:
        if type(item) is not SyntheticRecord:
            return None
        checked.append(item)
    return tuple(checked)


def read_external(
    request: ReadRequest,
    connector: ConnectorProtocol | None = None,
) -> ReadResult:
    """Read through a replaceable port. One call returns one code.

    Precedence after a valid request is tenant, credential, object permission,
    module, configuration, isolation, timeout, unknown, not connected, secret
    projection, field allow-list, then NO_RECORDS or RECORDS. Auth failures do
    not probe or fetch. Business rows stay with A; this result only projects a
    synthetic scenario.
    """
    if _bools_invalid(
        request.object_permitted,
        request.module_enabled,
        request.configured,
        request.isolated,
        request.declaration_only,
        request.scenario_connected,
        request.timed_out,
        request.result_unknown,
    ):
        return _blank_read(ReadCode.INPUT_REJECTED)
    if _field_decision_invalid(request.permitted_fields) or _budget_invalid(
        request.timeout_budget_ms
    ):
        return _blank_read(ReadCode.INPUT_REJECTED)
    if _tenant_conflict(request.trusted, request.tenant_claim):
        return _blank_read(ReadCode.TENANT_FORBIDDEN)
    if _credential_invalid(request.trusted.enterprise_id, request.credential_ref):
        return _blank_read(ReadCode.CREDENTIAL_REF_INVALID)
    if not request.object_permitted or not _present(request.permission_decision_ref):
        return _blank_read(ReadCode.OBJECT_FORBIDDEN)
    port = connector if connector is not None else SyntheticConnector(request)
    probe = port.probe()
    if _bools_invalid(
        probe.module_enabled,
        probe.configured,
        probe.isolated,
        probe.declaration_only,
        probe.scenario_connected,
        probe.timed_out,
        probe.result_unknown,
    ):
        return _blank_read(ReadCode.INPUT_REJECTED)
    if not probe.module_enabled:
        return _blank_read(ReadCode.MODULE_DISABLED)
    if not probe.configured:
        return _blank_read(ReadCode.CONFIG_MISSING)
    if probe.isolated:
        return _blank_read(ReadCode.DEPENDENCY_ISOLATED)
    if probe.timed_out or _budget_exhausted(request.timeout_budget_ms):
        return _blank_read(ReadCode.TIMEOUT)
    if probe.result_unknown:
        return _blank_read(ReadCode.RESULT_UNKNOWN)
    if probe.declaration_only or not probe.scenario_connected:
        return _blank_read(ReadCode.CONNECTOR_NOT_CONNECTED)
    fetched = _checked_records(port.fetch_records())
    if fetched is None:
        return _blank_read(ReadCode.INPUT_REJECTED)
    if _exposes_secret(fetched):
        return _blank_read(ReadCode.PROJECTION_REFUSED)
    if _fields_outside_allow_list(fetched, request.permitted_fields):
        return _blank_read(ReadCode.OBJECT_FORBIDDEN)
    if not fetched:
        return _synthetic_success(ReadCode.NO_RECORDS, ())
    return _synthetic_success(ReadCode.RECORDS, fetched)


def describe_connector(request: DescribeRequest) -> DescribeResult:
    """Return a declaration. A declaration is not a connection."""
    if _bools_invalid(request.visible, request.module_enabled, request.configured):
        return DescribeResult(DescribeCode.INPUT_REJECTED, None)
    if _tenant_conflict(request.trusted, request.tenant_claim):
        return DescribeResult(DescribeCode.TENANT_FORBIDDEN, None)
    if not request.visible or not _present(request.permission_decision_ref):
        return DescribeResult(DescribeCode.OBJECT_FORBIDDEN, None)
    if not request.module_enabled:
        return DescribeResult(DescribeCode.MODULE_DISABLED, None)
    if not request.configured:
        return DescribeResult(DescribeCode.CONFIG_MISSING, None)
    declaration = ConnectorDeclaration(
        connector_id=request.connector_id,
        protocol_candidate="SYNTHETIC_DECLARATION",
        capability_state=CAPABILITY_STATE,
        enabled_by_default=False,
        connected=False,
        healthy=False,
        simulator_running=False,
        customer_session_created=False,
    )
    return DescribeResult(DescribeCode.DECLARATION_ONLY, declaration)


def _status(code: str, status: str | None) -> StatusResult:
    return StatusResult(
        code=code,
        status=status,
        connected=False,
        healthy=False,
        simulator_running=False,
        customer_session_created=False,
        credential_ref=None,
    )


def get_connection_status(request: StatusRequest) -> StatusResult:
    """Report declaration state. This slice never opens a live session."""
    if _bools_invalid(
        request.module_enabled,
        request.configured,
        request.isolated,
        request.declaration_only,
        request.probe_timed_out,
        request.probe_unknown,
    ):
        return _status(ReadCode.INPUT_REJECTED, None)
    if _tenant_conflict(request.trusted, request.tenant_claim):
        return _status(ReadCode.TENANT_FORBIDDEN, None)
    if not request.module_enabled:
        return _status(ReadCode.MODULE_DISABLED, StatusName.MODULE_DISABLED)
    if not request.configured:
        return _status(ReadCode.CONFIG_MISSING, StatusName.CONFIG_MISSING)
    if request.isolated:
        return _status(ReadCode.DEPENDENCY_ISOLATED, StatusName.ISOLATED)
    if request.probe_timed_out:
        return _status(ReadCode.TIMEOUT, StatusName.NOT_CONNECTED)
    if request.probe_unknown:
        return _status(ReadCode.RESULT_UNKNOWN, StatusName.UNAVAILABLE)
    if request.declaration_only:
        return _status(DescribeCode.DECLARATION_ONLY, StatusName.DECLARATION_ONLY)
    return _status(ReadCode.CONNECTOR_NOT_CONNECTED, StatusName.NOT_CONNECTED)


def _d_decision_code(request: WriteRequest) -> WriteCode | None:
    """Explicit DENY is object denial. A missing or invalid decision is not."""
    if _present(request.permission_decision_ref) and request.d_decision == "DENY":
        return WriteCode.OBJECT_FORBIDDEN
    if _present(request.permission_decision_ref) and request.d_decision == "ALLOW":
        return None
    return WriteCode.APPROVAL_REQUIRED


def _refused(request: WriteRequest, code: WriteCode) -> WriteResult:
    return WriteResult(
        code=code,
        state=RefusalState.ATTEMPT_NOT_SENT,
        operation_id=request.operation_id,
        idempotency_key=request.idempotency_key,
        external_request_sent=False,
        business_success=False,
        confirmed_succeeded=False,
        new_operation_created=False,
        key_changed=False,
        resend_permitted=False,
        authorization_claimed=False,
        authorization_consumed=False,
        object_echo=None,
        logical_state="UNKNOWN" if request.known_logical_state == "UNKNOWN" else None,
        attempt_not_sent=True,
    )


def _write_block(request: WriteRequest) -> WriteCode | None:
    """Return the first failing item. None means the send point is reachable."""
    if type(request.persistent_intent) is not bool:
        return WriteCode.INPUT_REJECTED
    if _tenant_conflict(request.trusted, request.tenant_claim):
        return WriteCode.TENANT_FORBIDDEN
    if _credential_invalid(request.trusted.enterprise_id, request.credential_ref):
        return WriteCode.CREDENTIAL_REF_INVALID
    decision = _d_decision_code(request)
    if decision is not None:
        return decision
    known = request.known_hash_for_key
    if known is not None and known != request.payload_canonical_hash:
        return WriteCode.IDEMPOTENCY_CONFLICT
    if type(request.object_ref) is not str or request.object_ref.strip() == "":
        return WriteCode.INPUT_REJECTED
    expected = _revision_token(request.expected_revision)
    current = _revision_token(request.current_revision)
    if expected is None or current is None or expected != current:
        return WriteCode.REVISION_CONFLICT
    if not _present(request.approval_ref):
        return WriteCode.APPROVAL_REQUIRED
    if not _present(request.claim_proof_ref):
        return WriteCode.APPROVAL_REQUIRED
    if not request.persistent_intent:
        return WriteCode.APPROVAL_REQUIRED
    return None


def _probe_sent(request: WriteRequest) -> WriteResult:
    """Local counter only. This is not a customer send and not SUCCEEDED."""
    return WriteResult(
        code=WriteCode.LOCAL_PROBE_SENT,
        state=RefusalState.LOCAL_PROBE,
        operation_id=request.operation_id,
        idempotency_key=request.idempotency_key,
        external_request_sent=True,
        business_success=False,
        confirmed_succeeded=False,
        new_operation_created=False,
        key_changed=False,
        resend_permitted=False,
        authorization_claimed=False,
        authorization_consumed=False,
        object_echo=None,
        logical_state="UNKNOWN" if request.known_logical_state == "UNKNOWN" else None,
        attempt_not_sent=False,
    )


def write_external(
    request: WriteRequest,
    adapter: WriteAdapter,
    *,
    provider_gate_open: bool = False,
) -> WriteResult:
    """Item failures stop before the send point. The provider gate stays shut."""
    block = _write_block(request)
    if block is not None:
        return _refused(request, block)
    mark_send_point = getattr(adapter, "mark_send_point", None)
    if mark_send_point is not None:
        mark_send_point(request.operation_id)
    # C's claim provider is unverified. Opening the gate is a local counterexample.
    if provider_gate_open is not True:
        return _refused(request, WriteCode.CAPABILITY_UNAVAILABLE)
    adapter.send(request.operation_id)
    return _probe_sent(request)


def _outcome(operation: LogicalOperation, code: str) -> OutcomeResult:
    return OutcomeResult(
        operation_id=operation.operation_id,
        idempotency_key=operation.idempotency_key,
        state=RefusalState.UNKNOWN,
        code=code,
        external_resent=False,
        new_operation_created=False,
        key_changed=False,
        business_success=False,
        confirmed_succeeded=False,
        authorization_claimed=False,
        authorization_consumed=False,
        http_is_business_success=False,
    )


def hold_unknown(operation: LogicalOperation, adapter: WriteAdapter) -> OutcomeResult:
    """Keep the original operation. This path has no send branch."""
    _ = adapter
    if operation.state == "UNKNOWN":
        code = "RESULT_UNKNOWN"
    else:
        code = "CAPABILITY_UNAVAILABLE"
    return _outcome(operation, code)


def _hidden(code: str) -> OutcomeResult:
    return OutcomeResult(
        operation_id="",
        idempotency_key="",
        state=None,
        code=code,
        external_resent=False,
        new_operation_created=False,
        key_changed=False,
        business_success=False,
        confirmed_succeeded=False,
        authorization_claimed=False,
        authorization_consumed=False,
        http_is_business_success=False,
    )


def reconcile_external(
    operation: LogicalOperation | None = None,
    observation: Observation | None = None,
    adapter: WriteAdapter | None = None,
) -> OutcomeResult:
    """Contract entry. D/C are not connected, so the public path stays closed."""
    _ = (operation, observation, adapter)
    return _hidden("CAPABILITY_UNAVAILABLE")


def reconcile_synthetic(
    operation: LogicalOperation,
    observation: Observation,
    adapter: WriteAdapter,
    *,
    trusted: TrustedContext | None,
    object_ref: str | None,
    action_permitted: object,
) -> OutcomeResult:
    """Local fixture only. It does not attest a real D or C decision."""
    _ = adapter
    context_ready = (
        trusted is not None
        and type(action_permitted) is bool
        and isinstance(object_ref, str)
        and bool(object_ref.strip())
        and isinstance(operation.enterprise_id, str)
        and bool(operation.enterprise_id.strip())
    )
    if not context_ready:
        return _hidden("CAPABILITY_UNAVAILABLE")
    if trusted is None or operation.enterprise_id != trusted.enterprise_id:
        return _hidden("TENANT_FORBIDDEN")
    if action_permitted is not True:
        return _hidden("OBJECT_FORBIDDEN")
    if operation.object_ref is not None and operation.object_ref != object_ref:
        return _hidden("OBJECT_FORBIDDEN")
    _ = observation.http_status
    if observation.fields_match is False:
        code = "BUSINESS_RESULT_MISMATCH"
    else:
        code = "RESULT_UNKNOWN"
    return _outcome(operation, code)


def _dry_run(code: str) -> DryRunResult:
    return DryRunResult(
        code=code,
        available=False,
        is_public_preview=False,
        business_state_changed=False,
        authorization_claimed=False,
        authorization_consumed=False,
        external_request_sent=False,
        occupies_write_ledger=False,
        c_preview_contract=C_PREVIEW_QUESTION,
        c_preview_state="OPEN",
    )


def dry_run_external(
    ledger: AuthorizationLedger,
    idempotency_key: str | None = None,
) -> DryRunResult:
    """Public preview stays unavailable while E-Q-C-DRY-RUN is OPEN."""
    _ = (ledger.claims, ledger.consumptions, ledger.occupied_keys, idempotency_key)
    return _dry_run("CAPABILITY_UNAVAILABLE")


def local_software_dry_run(ledger: AuthorizationLedger) -> DryRunResult:
    """Pure local computation. It is not the public C preview port."""
    _ = (ledger.claims, ledger.consumptions, ledger.occupied_keys)
    return _dry_run("LOCAL_ONLY")


def propose_protocol_mapping(examples: tuple[FieldExample, ...]) -> MappingProposal:
    """Classify examples only. Industry meaning stays unconfirmed."""
    classified = bool(examples) and all(
        item.sample_classification in _ALLOWED_SAMPLES for item in examples
    )
    if classified:
        disposition = "EXAMPLE_ONLY"
        code = "MAPPING_UNCONFIRMED"
    else:
        disposition = "REJECTED"
        code = "REJECTED"
    return MappingProposal(
        disposition=disposition,
        industry_meaning=INDUSTRY_UNCONFIRMED,
        confirmed_by_I=False,
        official_mapping_created=False,
        authoritative_version=None,
        code=code,
    )


def describe_public_api_candidate() -> PublicApiCandidate:
    """Echo the draft contract. Reading it grants no operation."""
    return PublicApiCandidate(
        contract_version=CONTRACT_VERSION,
        sdk_delivered=False,
        openapi_delivered=False,
        grants_read=False,
        grants_write=False,
        grants_dry_run=False,
        grants_reconcile=False,
        capability_state=CAPABILITY_STATE,
    )
