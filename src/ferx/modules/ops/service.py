"""Local operations signals for module F.

Returning from this process is not business readiness. Unmeasured numbers stay
null. Maintenance, restore, and upgrade do not run in this milestone.
M2 planning records a persisted-asset manifest and a t0/t1/t2 refusal plan.
Approval, lease, and module-off state come only from an authority port.
A restored backup is not current authority. An installed module identity is
not a live approval. These functions still do not write a backup or perform
a restore.
"""

import hashlib
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, cast

_OWNERS = ("A", "C", "D", "G", "L")
_STATUSES = frozenset({"UP", "DEGRADED", "UNAVAILABLE", "NOT_CHECKED"})
_SOURCES = frozenset({"NOT_MEASURED", "SIMULATED", "SYNTHETIC"})
_SECRET_WORDS = frozenset(
    {
        "password",
        "passwd",
        "token",
        "secret",
        "credential",
        "connection",
        "connectionstring",
        "apikey",
        "authorization",
        "accesstoken",
        "refreshtoken",
        "clientsecret",
        "databaseurl",
    }
)
_DB_NAME = re.compile(r"^ferx_test_[a-z0-9_]{1,32}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")


class _AbsentType:
    pass


ABSENT = _AbsentType()


@dataclass(frozen=True, slots=True)
class TrustedContext:
    tenant_id: str
    caller_id: str
    platform_context: object = False
    telemetry_permitted: object = False
    diagnostic_permitted: object = False
    maintenance_permitted: object = False


class ModulePort(Protocol):
    def available(self) -> bool: ...

    def module_enabled(self) -> object: ...


class UnavailableModulePort:
    """Product switch. Offline admission has no live module answer."""

    def available(self) -> bool:
        return False

    def module_enabled(self) -> object:
        return None


def product_module_port() -> ModulePort:
    return UnavailableModulePort()


@dataclass(frozen=True, slots=True)
class Liveness:
    code: str
    alive: bool
    checked_at: str | None
    business_ready_included: bool


@dataclass(frozen=True, slots=True)
class Readiness:
    code: str
    business_ready: bool
    reasons: tuple[str, ...]
    live_runtime_proven: bool


@dataclass(frozen=True, slots=True)
class DependencyEntry:
    name: str
    status: str


@dataclass(frozen=True, slots=True)
class DependencyStatus:
    code: str
    entries: tuple[DependencyEntry, ...]


@dataclass(frozen=True, slots=True)
class MetricPoint:
    metric_id: str
    numerator: int | None
    denominator: int | None
    source: str
    window: str


@dataclass(frozen=True, slots=True)
class Metrics:
    code: str
    points: tuple[MetricPoint, ...]
    invokes_b: bool
    load_dependency: bool


@dataclass(frozen=True, slots=True)
class DiagnosticPackage:
    code: str
    layer: str
    tenant_id: str
    payload: bytes | None
    session_id: None
    upgraded: bool
    event_time: str | None
    event_code: str


@dataclass(frozen=True, slots=True)
class LogRecord:
    event_id: str
    event_time: str
    tenant_id: str
    event_code: str
    detail_redacted: str


@dataclass(frozen=True, slots=True)
class LogResult:
    code: str
    records: tuple[LogRecord, ...]


@dataclass(frozen=True, slots=True)
class RemotePort:
    code: str
    remote_status: str
    remote_diagnosis: str
    remote_maintenance: str
    session_id: None


@dataclass(frozen=True, slots=True)
class ManifestRef:
    owner: str
    manifest_ref: str
    revision: str
    checksum: str
    checksum_algorithm: str


@dataclass(frozen=True, slots=True)
class BackupScope:
    code: str
    entries: tuple[ManifestRef, ...]
    business_rows: tuple[str, ...]
    backup_written: bool
    partial_success: bool


@dataclass(frozen=True, slots=True)
class RestoreDescription:
    code: str
    checklist: tuple[str, ...]
    performed: bool


@dataclass(frozen=True, slots=True)
class UpgradePolicy:
    code: str
    compatible_sets: tuple[str, ...]
    hot_swap_promised: bool
    executed: bool


@dataclass(frozen=True, slots=True)
class TestDatabaseBoundary:
    code: str
    logical_name: str
    data_class: str
    production_use: str
    database_created: bool
    connected: bool
    migrated: bool


@dataclass(frozen=True, slots=True)
class BaselineReceipt:
    code: str
    stored: bool
    customer_compared: bool
    milestone_approval: bool


def _permit(value: object) -> str | None:
    if type(value) is not bool or value is not True:
        return "PERMISSION_DENIED"
    return None


def _module(port: ModulePort | None) -> str | None:
    if port is None or not port.available():
        return "DEPENDENCY_UNAVAILABLE"
    enabled = port.module_enabled()
    if enabled is False:
        return "MODULE_DISABLED"
    if enabled is not True:
        return "DEPENDENCY_UNAVAILABLE"
    return None


def _clock(value: object) -> str | None:
    if (
        isinstance(value, str)
        and len(value) >= 20
        and "T" in value
        and value.endswith("Z")
    ):
        return value
    return None


def _window(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if "/" not in value:
        return _clock(value)
    left, right = value.split("/", 1)
    if _clock(left) is None or _clock(right) is None or left > right:
        return None
    return value


_RESTORE_CHECKS = (
    "tenant_or_platform_scope",
    "profile_revision",
    "manifest_checksum",
    "audit_head_ref",
    "configuration_revision",
    "task_approval_manifest_ref",
    "no_customer_rpo_rto",
)


def _prepare(
    trusted: TrustedContext | None,
    tenant_claim: object,
    scope_kind: object,
    module: ModulePort | None,
    permitted: object,
) -> tuple[str | None, str | None]:
    if (
        trusted is None
        or trusted.tenant_id.strip() == ""
        or trusted.caller_id.strip() == ""
    ):
        return None, "UNAUTHENTICATED"
    if tenant_claim is ABSENT:
        return None, "VALIDATION_FAILED"
    if tenant_claim is None:
        tenant = trusted.tenant_id
    elif isinstance(tenant_claim, str) and tenant_claim.strip() != "":
        if tenant_claim != trusted.tenant_id:
            return None, "TENANT_FORBIDDEN"
        tenant = tenant_claim
    else:
        return None, "VALIDATION_FAILED"
    if scope_kind == "PLATFORM":
        if trusted.platform_context is not True:
            return None, "PERMISSION_DENIED"
    elif scope_kind != "ENTERPRISE":
        return None, "VALIDATION_FAILED"
    module_code = _module(module)
    if module_code is not None:
        return None, module_code
    permission = _permit(permitted)
    if permission is not None:
        return None, permission
    return tenant, None


def _unsafe(text: str, redaction_proven: object) -> bool:
    if redaction_proven is not True:
        return True
    normalized = "".join(ch for ch in text.casefold() if ch.isalnum())
    return any(word in normalized for word in _SECRET_WORDS)


def get_liveness(
    trusted: TrustedContext | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    checked_at: object,
) -> Liveness:
    """Report that this call returned. This does not report business readiness."""

    tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.telemetry_permitted,
    )
    del tenant
    if code is not None:
        return Liveness(code, False, None, False)
    clock = _clock(checked_at)
    if clock is None:
        return Liveness("VALIDATION_FAILED", False, None, False)
    return Liveness("LIVENESS", True, clock, False)


def get_business_readiness(
    trusted: TrustedContext | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    config_present: object = False,
    required_checks_complete: object = False,
    audit_unwritable: object = False,
    test_identity_in_production: object = False,
    dependency_degraded: object = False,
    dependency_unavailable: object = False,
) -> Readiness:
    """Combine explicit observations. A live process is not one of the inputs."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.telemetry_permitted,
    )
    del _tenant
    if code is not None:
        return Readiness(code, False, (code,), False)
    if config_present is not True:
        return Readiness("CONFIG_MISSING", False, ("CONFIG_MISSING",), False)
    reasons: list[str] = []
    if dependency_unavailable is True:
        reasons.append("DEPENDENCY_UNAVAILABLE")
    if dependency_degraded is True:
        reasons.append("DEPENDENCY_DEGRADED")
    if required_checks_complete is not True:
        reasons.append("REQUIRED_CHECK_NOT_RUN")
    if test_identity_in_production is True:
        reasons.append("TEST_IDENTITY_IN_PRODUCTION")
    if audit_unwritable is True:
        reasons.append("AUDIT_UNWRITABLE")
    frozen = tuple(reasons)
    return Readiness("READINESS", frozen == (), frozen, False)


def get_dependency_status(
    trusted: TrustedContext | None,
    observations: tuple[tuple[str, object], ...] | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
) -> DependencyStatus:
    """Copy each declared port. One bad status does not rewrite its neighbors."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.telemetry_permitted,
    )
    del _tenant
    if code is not None:
        return DependencyStatus(code, ())
    if observations is None:
        return DependencyStatus("DEPENDENCY_UNAVAILABLE", ())
    entries: list[DependencyEntry] = []
    saw_network = False
    for name, status in observations:
        if not isinstance(name, str) or name.strip() == "":
            return DependencyStatus("VALIDATION_FAILED", ())
        if name == "b.usage":
            continue
        if name == "customer_network":
            entries.append(DependencyEntry(name, "NOT_CHECKED"))
            saw_network = True
            continue
        if isinstance(status, str) and status in _STATUSES:
            entries.append(DependencyEntry(name, status))
        else:
            entries.append(DependencyEntry(name, "NOT_CHECKED"))
    if not saw_network:
        entries.append(DependencyEntry("customer_network", "NOT_CHECKED"))
    return DependencyStatus("DEPENDENCIES", tuple(entries))


def _metric(
    metric_id: str, numerator: object, denominator: object, source: str, window: str
) -> MetricPoint | None:
    if source not in _SOURCES or metric_id.strip() == "":
        return None
    if source == "NOT_MEASURED":
        number: int | None = None
    elif isinstance(numerator, int) and not isinstance(numerator, bool):
        number = numerator
    else:
        return None
    if denominator is None:
        bottom: int | None = None
    elif isinstance(denominator, int) and not isinstance(denominator, bool):
        bottom = denominator
    else:
        return None
    return MetricPoint(metric_id, number, bottom, source, window)


def get_basic_metrics(
    trusted: TrustedContext | None,
    points: tuple[tuple[str, object, object, str], ...],
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    window: object,
) -> Metrics:
    """Keep an unmeasured numerator null. b.usage is not a call to B."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.telemetry_permitted,
    )
    del _tenant
    if code is not None:
        return Metrics(code, (), False, False)
    clock = _window(window)
    if clock is None:
        return Metrics("VALIDATION_FAILED", (), False, False)
    built: list[MetricPoint] = []
    for metric_id, numerator, denominator, source in points:
        if metric_id == "b.usage":
            continue
        point = _metric(metric_id, numerator, denominator, source, clock)
        if point is None:
            return Metrics("VALIDATION_FAILED", (), False, False)
        built.append(point)
    built.append(MetricPoint("b.usage", None, None, "NOT_MEASURED", clock))
    return Metrics("METRICS", tuple(built), False, False)


def _empty_package(code: str, layer: str = "") -> DiagnosticPackage:
    return DiagnosticPackage(code, layer, "", None, None, False, None, "")


def build_local_diagnostic_package(
    trusted: TrustedContext | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    layer: object,
    detail: object,
    redaction_proven: object,
    checked_at: object,
) -> DiagnosticPackage:
    """One layer, one permission. Maintenance still does not open a session."""

    if not isinstance(layer, str) or layer not in {
        "TELEMETRY",
        "DIAGNOSTIC",
        "MAINTENANCE",
    }:
        return _empty_package("VALIDATION_FAILED")
    if layer == "TELEMETRY":
        permitted = None if trusted is None else trusted.telemetry_permitted
    elif layer == "DIAGNOSTIC":
        permitted = None if trusted is None else trusted.diagnostic_permitted
    else:
        permitted = None if trusted is None else trusted.maintenance_permitted
    tenant, code = _prepare(trusted, tenant_claim, scope_kind, module, permitted)
    if code is not None or tenant is None:
        return _empty_package(code or "UNAUTHENTICATED")
    if layer == "MAINTENANCE":
        return _empty_package("CAPABILITY_UNAVAILABLE", layer)
    if not isinstance(detail, str) or _unsafe(detail, redaction_proven):
        return _empty_package("DIAGNOSTIC_UNSAFE", layer)
    clock = _clock(checked_at)
    if clock is None:
        return _empty_package("VALIDATION_FAILED", layer)
    return DiagnosticPackage(
        "PACKAGE",
        layer,
        tenant,
        detail.encode("utf-8"),
        None,
        False,
        clock,
        "LOCAL_DIAGNOSTIC",
    )


def read_local_logs(
    trusted: TrustedContext | None,
    details: tuple[object, ...],
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    layer: object,
    checked_at: object,
    redaction_proven: object,
) -> LogResult:
    """Local runtime lines are not D's audit ledger and cannot grant maintenance."""

    if layer == "MAINTENANCE" or layer not in {"TELEMETRY", "DIAGNOSTIC"}:
        return LogResult("VALIDATION_FAILED", ())
    permitted = (
        None
        if trusted is None
        else (
            trusted.telemetry_permitted
            if layer == "TELEMETRY"
            else trusted.diagnostic_permitted
        )
    )
    tenant, code = _prepare(trusted, tenant_claim, scope_kind, module, permitted)
    if code is not None or tenant is None:
        return LogResult(code or "UNAUTHENTICATED", ())
    if len(details) == 0:
        return LogResult("NO_LOG_RECORDS", ())
    clock = _clock(checked_at)
    if clock is None:
        return LogResult("VALIDATION_FAILED", ())
    lines: list[str] = []
    for item in details:
        if not isinstance(item, str) or _unsafe(item, redaction_proven):
            return LogResult("DIAGNOSTIC_UNSAFE", ())
        lines.append(item)
    records = tuple(
        LogRecord(f"log-{index}", clock, tenant, "LOCAL_LOG", line)
        for index, line in enumerate(lines, start=1)
    )
    return LogResult("LOGS", records)


def describe_remote_maintenance_port(
    trusted: TrustedContext | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
) -> RemotePort:
    """Permission does not create a remote session."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.maintenance_permitted,
    )
    del _tenant
    if code is not None:
        return RemotePort(code, "UNAVAILABLE", "UNAVAILABLE", "UNAVAILABLE", None)
    return RemotePort("REMOTE_PORT", "UNAVAILABLE", "UNAVAILABLE", "UNAVAILABLE", None)


def _ref_text(value: str) -> bool:
    return isinstance(value, str) and value.strip() != ""


def collect_owner_backup_scope(
    trusted: TrustedContext | None,
    refs: tuple[ManifestRef, ...] | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
) -> BackupScope:
    """Collect references only. Missing owners are not a partial backup."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.maintenance_permitted,
    )
    del _tenant
    if code is not None:
        return BackupScope(code, (), (), False, False)
    if refs is None:
        return BackupScope("DEPENDENCY_UNAVAILABLE", (), (), False, False)
    found: dict[str, ManifestRef] = {}
    for item in refs:
        if item.owner in found or item.owner not in _OWNERS:
            return BackupScope("MANIFEST_INCOMPLETE", (), (), False, False)
        if not (
            _ref_text(item.manifest_ref)
            and _ref_text(item.revision)
            and _ref_text(item.checksum)
            and _ref_text(item.checksum_algorithm)
        ):
            return BackupScope("MANIFEST_INCOMPLETE", (), (), False, False)
        found[item.owner] = item
    if set(found) != set(_OWNERS):
        return BackupScope("MANIFEST_INCOMPLETE", (), (), False, False)
    ordered = tuple(found[owner] for owner in _OWNERS)
    return BackupScope("MANIFEST", ordered, (), False, False)


def describe_restore_acceptance(
    trusted: TrustedContext | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    execute: object = False,
) -> RestoreDescription:
    """List checks. Executing a restore is outside this milestone."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.maintenance_permitted,
    )
    del _tenant
    if code is not None:
        return RestoreDescription(code, (), False)
    if execute is True:
        return RestoreDescription("RESTORE_NOT_IN_MILESTONE", (), False)
    return RestoreDescription("CHECKLIST", _RESTORE_CHECKS, False)


def describe_upgrade_rollback_policy(
    trusted: TrustedContext | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    execute: object = False,
) -> UpgradePolicy:
    """An empty compatible set is not permission to upgrade."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.maintenance_permitted,
    )
    del _tenant
    if code is not None:
        return UpgradePolicy(code, (), False, False)
    if execute is True:
        return UpgradePolicy("UPGRADE_NOT_IN_MILESTONE", (), False, False)
    return UpgradePolicy("POLICY", (), False, False)


def describe_test_database_boundary(
    trusted: TrustedContext | None,
    logical_name: object,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
) -> TestDatabaseBoundary:
    """Name the boundary. This function does not create or connect a database."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.telemetry_permitted,
    )
    del _tenant
    refused = TestDatabaseBoundary(
        code or "VALIDATION_FAILED", "", "", "FORBIDDEN", False, False, False
    )
    if code is not None:
        return refused
    if not isinstance(logical_name, str) or logical_name == "ferx_m0_probe":
        return TestDatabaseBoundary(
            "VALIDATION_FAILED", "", "", "FORBIDDEN", False, False, False
        )
    if _DB_NAME.fullmatch(logical_name) is None:
        return TestDatabaseBoundary(
            "VALIDATION_FAILED", "", "", "FORBIDDEN", False, False, False
        )
    return TestDatabaseBoundary(
        "BOUNDARY", logical_name, "SYNTHETIC_TEST", "FORBIDDEN", False, False, False
    )


def _versions(value: object) -> bool:
    if value is None:
        return True
    if not isinstance(value, dict):
        return False
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            return False
        if key.strip() == "" or item.strip() == "":
            return False
    return True


def record_engineering_baseline(
    trusted: TrustedContext | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    baseline_id: object,
    source_commit: object,
    data_class: object,
    contract_versions: object = None,
) -> BaselineReceipt:
    """Accept a shape and store nothing. Customer comparison stays deferred."""

    _tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.maintenance_permitted,
    )
    del _tenant
    if code is not None:
        return BaselineReceipt(code, False, False, False)
    if not isinstance(baseline_id, str) or not isinstance(source_commit, str):
        return BaselineReceipt("VALIDATION_FAILED", False, False, False)
    if data_class not in {"SYNTHETIC_ENGINEERING", "CUSTOMER_COMPARISON_DEFERRED"}:
        return BaselineReceipt("VALIDATION_FAILED", False, False, False)
    if not _versions(contract_versions):
        return BaselineReceipt("VALIDATION_FAILED", False, False, False)
    if _COMMIT.fullmatch(source_commit) is None:
        return BaselineReceipt("VALIDATION_FAILED", False, False, False)
    try:
        parsed = uuid.UUID(baseline_id)
    except ValueError:
        return BaselineReceipt("VALIDATION_FAILED", False, False, False)
    if parsed.version != 4:
        return BaselineReceipt("VALIDATION_FAILED", False, False, False)
    return BaselineReceipt("NOT_RECORDED", False, False, False)


_M2_ASSETS = ("B", "C", "D", "G", "L", "AUDIT", "CONFIG")
_M2_APPROVAL = frozenset({"CURRENT", "CONSUMED", "ABSENT", "UNKNOWN"})
_M2_LEASE = frozenset({"CURRENT", "CONSUMED", "EXPIRED", "ABSENT", "UNKNOWN"})
_M2_CONFIG = frozenset({"ON", "OFF", "UNKNOWN"})
_M2_CORRUPTION = {
    "missing": "MISSING_BACKUP",
    "damaged": "CORRUPT_DUMP",
    "truncated": "TRUNCATED",
    "wrong_version": "WRONG_VERSION",
    "partial": "PARTIAL_REJECTED",
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class PhysicalEndpoint:
    instance_id: str
    volume_id: str
    endpoint_id: str
    database_name: str
    original_dev: bool


@dataclass(frozen=True, slots=True)
class AuthorityObservation:
    readable: object
    approval_state: str
    lease_state: str
    config_state: str
    source_kind: str
    source_ref: str
    tenant_id: str
    scope_kind: str


class AuthorityPort(Protocol):
    def read_current(self, *, tenant_id: str, scope_kind: str) -> object: ...


class UnwiredAuthorityPort:
    """No current approval, lease, or module-off binding is connected."""

    def read_current(self, *, tenant_id: str, scope_kind: str) -> None:
        del tenant_id, scope_kind


def product_authority_port() -> AuthorityPort:
    return UnwiredAuthorityPort()


@dataclass(frozen=True, slots=True)
class ConsumerDecision:
    bound: object
    execute: object
    resend: object


class ConsumerPort(Protocol):
    def consider(
        self, *, tenant_id: str, scope_kind: str, phase: str, digest: str
    ) -> object: ...


class UnwiredConsumerPort:
    """No bounded consumer is connected. Absence is a refusal, not success."""

    def consider(
        self, *, tenant_id: str, scope_kind: str, phase: str, digest: str
    ) -> None:
        del tenant_id, scope_kind, phase, digest


def product_consumer_port() -> ConsumerPort:
    return UnwiredConsumerPort()


_INSTALLED_C_SOURCE = "0a1561805cb9234bbee6e01cfd77a3ff733bf5e1"
_INSTALLED_C_TREE = "4a201fbf80d616928e89295be32a3ce68d7848cd"
_INSTALLED_C_MAIN = "1a0e45d498d629762bf960818c97593941fed756"


@dataclass(frozen=True, slots=True)
class ModuleIdentityInput:
    """Read-only module identity. It does not read a live approval or lease."""

    module_id: str
    source_commit: str
    source_tree: str
    install_commit: str
    live_state: str


@dataclass(frozen=True, slots=True)
class TrustedBinding:
    """Partial inputs stay unbound. This object is not current authority."""

    code: str
    c_approval: str
    l_lease: str
    g_config: str
    current_authority: str


def _m2_commit(value: object) -> bool:
    return isinstance(value, str) and _COMMIT.fullmatch(value) is not None


def _m2_identity(value: object, module_id: str, live_state: str) -> str | None:
    if type(value) is bool or value == "True":
        return "VALIDATION_FAILED"
    if not isinstance(value, ModuleIdentityInput):
        return "VALIDATION_FAILED"
    if (
        value.module_id != module_id
        or value.live_state != live_state
        or not _m2_commit(value.source_commit)
        or not _m2_commit(value.source_tree)
        or not _m2_commit(value.install_commit)
    ):
        return "VALIDATION_FAILED"
    return None


def read_trusted_recovery_binding(
    c_input: object = None,
    l_input: object = None,
    g_input: object = None,
) -> TrustedBinding:
    """Name the installed C module without treating it as current authority."""

    if type(c_input) is bool or c_input == "True":
        return TrustedBinding(
            "VALIDATION_FAILED",
            "VALIDATION_FAILED",
            "NOT_BOUND",
            "NOT_BOUND",
            "NOT_BOUND",
        )
    if c_input is None:
        c_approval = "ABSENT"
    elif (
        not isinstance(c_input, ModuleIdentityInput)
        or _m2_identity(c_input, "C", "NOT_READ") is not None
    ):
        return TrustedBinding(
            "VALIDATION_FAILED",
            "VALIDATION_FAILED",
            "NOT_BOUND",
            "NOT_BOUND",
            "NOT_BOUND",
        )
    elif (
        c_input.source_commit != _INSTALLED_C_SOURCE
        or c_input.source_tree != _INSTALLED_C_TREE
        or c_input.install_commit != _INSTALLED_C_MAIN
    ):
        c_approval = "C_INPUT_MISMATCH"
    else:
        c_approval = "INSTALLED_NOT_READ"
    for value, module_id in ((l_input, "L"), (g_input, "G")):
        if value is None:
            continue
        if _m2_identity(value, module_id, "NOT_BOUND") is not None:
            return TrustedBinding(
                "VALIDATION_FAILED",
                c_approval,
                "NOT_BOUND",
                "NOT_BOUND",
                "NOT_BOUND",
            )
    return TrustedBinding(
        "AUTHORITY_NOT_BOUND",
        c_approval,
        "NOT_BOUND",
        "NOT_BOUND",
        "NOT_BOUND",
    )


class InstalledInputPort:
    """C may be named. L and G are not bound, so neither product port opens."""

    def __init__(
        self,
        c_input: object = None,
        l_input: object = None,
        g_input: object = None,
    ) -> None:
        self.binding = read_trusted_recovery_binding(c_input, l_input, g_input)

    def read_current(self, *, tenant_id: str, scope_kind: str) -> TrustedBinding:
        del tenant_id, scope_kind
        return self.binding

    def consider(
        self, *, tenant_id: str, scope_kind: str, phase: str, digest: str
    ) -> None:
        del tenant_id, scope_kind, phase, digest


_C_APPROVAL_LIVE = frozenset({"APPROVED", "PENDING"})
_C_APPROVAL_CLOSED = frozenset({"REJECTED", "REVOKED"})
_C_CLAIM_QUIET = frozenset({"UNCLAIMED", "CONSUMED", "RELEASED_NOT_SENT"})
_L_OUTCOME_CODES = frozenset(
    {
        "COMMITTED",
        "UNKNOWN",
        "PENDING",
        "ABSENT",
        "DEPENDENCY_UNAVAILABLE",
        "UNAUTHENTICATED",
        "PERMISSION_DENIED",
        "VALIDATION_FAILED",
    }
)
_WIRE_CODES = frozenset(
    {
        "AUTHORITY_NOT_BOUND",
        "AUTHORITY_UNKNOWN",
        "QUIESCENCE_REQUIRED",
        "NO_CURRENT_AUTHORITY",
        "VALIDATION_FAILED",
    }
)


def _wire_binding(code: str) -> TrustedBinding:
    return TrustedBinding(code, "NOT_READ", "NOT_BOUND", "NOT_BOUND", "NOT_BOUND")


def _public_text(value: object) -> str | None:
    if type(value) is str and value != "" and value == value.strip():
        return value
    if type(value).__name__ == "UUID":
        rendered = str(value)
        if rendered != "" and rendered == rendered.strip():
            return rendered
    return None


def _recovery_authority(
    c_cycle: object,
    g_state: object,
    tenant_id: str,
    scope_kind: str,
) -> object:
    """Map real C and G fields. A consumed cycle may keep a historical epoch."""

    if c_cycle is None or g_state is None:
        return None
    if (
        type(c_cycle) is bool
        or c_cycle == "True"
        or type(g_state) is bool
        or g_state == "True"
    ):
        return _wire_binding("VALIDATION_FAILED")
    approval = getattr(c_cycle, "approval_state", None)
    claim = getattr(c_cycle, "claim_state", None)
    epoch = getattr(c_cycle, "lease_epoch", None)
    expires = getattr(c_cycle, "lease_expires_at", None)
    operation = _public_text(getattr(c_cycle, "operation_id", None))
    state = getattr(g_state, "state", None)
    if (
        type(approval) is not str
        or type(claim) is not str
        or operation is None
        or type(state) is not str
        or type(epoch) is bool
        or (epoch is not None and type(epoch) is not int)
    ):
        return _wire_binding("VALIDATION_FAILED")
    if expires is not None and epoch is None:
        return _wire_binding("VALIDATION_FAILED")
    consumed_history = (
        epoch is not None and approval == "CONSUMED" and claim == "CONSUMED"
    )
    g_tenant = getattr(g_state, "tenant_id", None)
    if g_tenant is not None:
        rendered = _public_text(g_tenant)
        if rendered is None:
            return _wire_binding("VALIDATION_FAILED")
        if rendered != tenant_id:
            return AuthorityObservation(
                True,
                "CONSUMED",
                "ABSENT",
                "OFF",
                "CURRENT_BINDING",
                operation,
                rendered,
                scope_kind,
            )
    if epoch is not None and not consumed_history:
        return _wire_binding("AUTHORITY_UNKNOWN")
    if claim == "CLAIMED" or state == "ENABLED" or approval in _C_APPROVAL_LIVE:
        return _wire_binding("QUIESCENCE_REQUIRED")
    if approval in _C_APPROVAL_CLOSED:
        return _wire_binding("NO_CURRENT_AUTHORITY")
    if approval != "CONSUMED" or claim not in _C_CLAIM_QUIET or state != "DISABLED":
        return _wire_binding("VALIDATION_FAILED")
    return AuthorityObservation(
        True,
        "CONSUMED",
        "ABSENT",
        "OFF",
        "CURRENT_BINDING",
        operation,
        tenant_id,
        scope_kind,
    )


def _recovery_consumer(outcome: object) -> object:
    if outcome is None:
        return None
    if type(outcome) is bool or outcome == "True":
        return object()
    code = getattr(outcome, "code", None)
    if type(code) is not str or code not in _L_OUTCOME_CODES:
        return object()
    if code == "COMMITTED":
        return ConsumerDecision(True, False, False)
    return ConsumerDecision(False, False, False)


class RecoveryFieldPort:
    """Read one C cycle, one G module state, and one L request outcome."""

    def __init__(
        self,
        c_cycle: object,
        g_state: object,
        l_outcome: object,
        *,
        tenant_id: object = None,
        operation_id: object = None,
        module_id: object = None,
        original_key: object = None,
    ) -> None:
        self._c_cycle = c_cycle
        self._g_state = g_state
        self._l_outcome = l_outcome
        supplied = (tenant_id, operation_id, module_id, original_key)
        self._binding_incomplete = any(item is not None for item in supplied) and any(
            item is None for item in supplied
        )
        self._delegate = None
        self._seen_tenant: str | None = None
        self._seen_scope: str | None = None
        self._seen_phase: str | None = None
        self._seen_digest: str | None = None
        if all(item is not None for item in supplied):
            self._delegate = NarrowCallbackPort(
                tenant_id=tenant_id,
                operation_id=operation_id,
                module_id=module_id,
                original_key=original_key,
                c_reader=c_cycle,
                g_reader=g_state,
                l_reader=l_outcome,
            )

    def read_current(self, *, tenant_id: str, scope_kind: str) -> object:
        if self._binding_incomplete:
            return _wire_binding("VALIDATION_FAILED")
        if self._delegate is not None:
            return self._delegate.read_current(
                tenant_id=tenant_id, scope_kind=scope_kind
            )
        if _public_text(scope_kind) is None or _public_text(tenant_id) is None:
            return _wire_binding("VALIDATION_FAILED")
        self._seen_tenant = tenant_id
        self._seen_scope = scope_kind
        return _recovery_authority(
            self._c_cycle, self._g_state, tenant_id, scope_kind
        )

    def consider(
        self, *, tenant_id: str, scope_kind: str, phase: str, digest: str
    ) -> object:
        if self._binding_incomplete:
            return object()
        if self._delegate is not None:
            return self._delegate.consider(
                tenant_id=tenant_id,
                scope_kind=scope_kind,
                phase=phase,
                digest=digest,
            )
        tenant = _public_text(tenant_id)
        if tenant is None or (
            self._seen_tenant is not None and tenant != self._seen_tenant
        ):
            return object()
        if not _callback_view_ok(scope_kind, phase, digest, self._seen_scope):
            return object()
        if not _outcome_view_matches(self._l_outcome, scope_kind, phase, digest):
            return object()
        decision = _recovery_consumer(self._l_outcome)
        if isinstance(decision, ConsumerDecision) and decision.bound is True:
            self._seen_tenant = tenant
            self._seen_scope = scope_kind
            self._seen_phase = phase
            self._seen_digest = digest
        return decision

    def reread_after_restore(
        self, *, tenant_id: str, scope_kind: str, phase: str, digest: str
    ) -> str:
        if self._delegate is not None:
            return self._delegate.reread_after_restore(
                tenant_id=tenant_id,
                scope_kind=scope_kind,
                phase=phase,
                digest=digest,
            )
        return _after_restore_mark(
            self._seen_scope,
            self._seen_phase,
            self._seen_digest,
            tenant_id if tenant_id == self._seen_tenant else "",
            scope_kind,
            phase,
            digest,
        )


def _expiry_mark(value: object) -> object:
    if type(value).__name__ != "datetime":
        return value
    isoformat = getattr(value, "isoformat", None)
    if not callable(isoformat):
        return value
    rendered = cast(Callable[[], object], isoformat)()
    if type(rendered) is not str:
        return value
    return rendered


def _authority_mark(cycle: object, state: object) -> tuple[object, ...]:
    return (
        getattr(cycle, "approval_state", None),
        getattr(cycle, "claim_state", None),
        getattr(cycle, "lease_epoch", None),
        _expiry_mark(getattr(cycle, "lease_expires_at", None)),
        _public_text(getattr(cycle, "operation_id", None)),
        getattr(state, "state", None),
        _public_text(getattr(state, "tenant_id", None)),
        _public_text(getattr(state, "module_id", None)),
    )


class _CallbackOutcome:
    def __init__(self, code: str, request_key: object) -> None:
        self.code = code
        self.request_key = request_key


class NarrowCallbackPort:
    """Re-read injected C, G, and L results. This does not open a database."""

    def __init__(
        self,
        *,
        tenant_id: object,
        operation_id: object,
        module_id: object,
        original_key: object,
        c_reader: object,
        g_reader: object,
        l_reader: object,
    ) -> None:
        self._tenant = tenant_id
        self._operation = operation_id
        self._module = module_id
        self._key = original_key
        self._c = c_reader
        self._g = g_reader
        self._l = l_reader
        self._seen_scope: str | None = None
        self._seen_phase: str | None = None
        self._seen_digest: str | None = None

    def read_current(self, *, tenant_id: str, scope_kind: str) -> object:
        if (
            not self._keys_ok()
            or _public_text(self._tenant) != tenant_id
            or _public_text(scope_kind) is None
        ):
            return _wire_binding("VALIDATION_FAILED")
        self._seen_scope = scope_kind
        first, first_mark = self._authority_once(tenant_id, scope_kind)
        _second, second_mark = self._authority_once(tenant_id, scope_kind)
        if first_mark != second_mark:
            return _wire_binding("AUTHORITY_UNKNOWN")
        return first

    def consider(
        self, *, tenant_id: str, scope_kind: str, phase: str, digest: str
    ) -> object:
        if not self._keys_ok() or _public_text(self._tenant) != tenant_id:
            return ConsumerDecision(False, False, False)
        if not _callback_view_ok(
            scope_kind, phase, digest, self._seen_scope
        ):
            return object()
        first = self._outcome_once()
        second = self._outcome_once()
        if first is None and second is None:
            return None
        if not _outcome_same(first, second):
            return ConsumerDecision(False, False, False)
        if not _outcome_view_matches(
            first, scope_kind, phase, digest
        ) or not _outcome_view_matches(second, scope_kind, phase, digest):
            return object()
        decision = _recovery_consumer(first)
        if isinstance(decision, ConsumerDecision) and decision.bound is True:
            self._seen_phase = phase
            self._seen_digest = digest
        return decision

    def reread_after_restore(
        self, *, tenant_id: str, scope_kind: str, phase: str, digest: str
    ) -> str:
        """No restore has run, so this cannot read a restored target."""

        return _after_restore_mark(
            self._seen_scope,
            self._seen_phase,
            self._seen_digest,
            tenant_id if _public_text(self._tenant) == tenant_id else "",
            scope_kind,
            phase,
            digest,
        )

    def _keys_ok(self) -> bool:
        return all(
            _public_text(value) is not None
            for value in (self._tenant, self._operation, self._module, self._key)
        )

    def _authority_once(
        self, tenant_id: str, scope_kind: str
    ) -> tuple[object, tuple[object, ...]]:
        read_cycle = getattr(self._c, "read_cycle", None)
        module_state = getattr(self._g, "module_state", None)
        if not callable(read_cycle) or not callable(module_state):
            return None, ("UNWIRED",)
        try:
            cycle = cast(Callable[..., object], read_cycle)(
                tenant_id=self._tenant, operation_id=self._operation
            )
            state = cast(Callable[[object], object], module_state)(self._module)
        except Exception:  # noqa: BLE001 -- a provider failure is not authority
            return _wire_binding("AUTHORITY_UNKNOWN"), ("FAILED",)
        operation = _public_text(getattr(cycle, "operation_id", None))
        module = _public_text(getattr(state, "module_id", None))
        if operation != _public_text(self._operation):
            return _wire_binding("VALIDATION_FAILED"), ("OPERATION",)
        if module != _public_text(self._module):
            return _wire_binding("VALIDATION_FAILED"), ("MODULE",)
        return (
            _recovery_authority(cycle, state, tenant_id, scope_kind),
            _authority_mark(cycle, state),
        )

    def _outcome_once(self) -> object:
        if not callable(self._l):
            return None
        try:
            outcome = cast(Callable[[object], object], self._l)(self._key)
        except Exception:  # noqa: BLE001 -- a provider failure is not a commit
            return _CallbackOutcome("DEPENDENCY_UNAVAILABLE", self._key)
        if _public_text(getattr(outcome, "request_key", None)) != _public_text(
            self._key
        ):
            return object()
        return outcome


def _outcome_same(first: object, second: object) -> bool:
    if type(first) is not type(second):
        return False
    if getattr(first, "code", None) != getattr(second, "code", None):
        return False
    if _public_text(getattr(first, "request_key", None)) != _public_text(
        getattr(second, "request_key", None)
    ):
        return False
    for name in ("profile_id", "revision", "canonical_sha256"):
        if not _receipt_field_same(first, second, name):
            return False
    return True


def _receipt_field_same(first: object, second: object, name: str) -> bool:
    """Older outcomes omit these fields. A present field must still match."""

    has_first = hasattr(first, name)
    has_second = hasattr(second, name)
    if not has_first and not has_second:
        return True
    left = getattr(first, name, None)
    right = getattr(second, name, None)
    left_text = _public_text(left)
    right_text = _public_text(right)
    if left_text is not None or right_text is not None:
        return left_text == right_text
    return left == right


def _after_restore_mark(
    seen_scope: str | None,
    seen_phase: str | None,
    seen_digest: str | None,
    tenant_id: str,
    scope_kind: str,
    phase: str,
    digest: str,
) -> str:
    if (
        seen_scope is None
        or seen_phase is None
        or seen_digest is None
        or tenant_id == ""
        or scope_kind != seen_scope
        or phase != seen_phase
        or digest != seen_digest
    ):
        return "VALIDATION_FAILED"
    return "POST_RESTORE_REREAD_NOT_RUN"


def _callback_view_ok(
    scope_kind: object, phase: object, digest: object, seen_scope: str | None
) -> bool:
    if _public_text(scope_kind) is None or phase not in {"t0", "t1", "t2"}:
        return False
    if type(digest) is not str or _SHA256.fullmatch(digest) is None:
        return False
    return seen_scope is None or scope_kind == seen_scope


def _outcome_view_matches(
    outcome: object, scope_kind: str, phase: str, digest: str
) -> bool:
    for name, expected in (
        ("scope_kind", scope_kind),
        ("phase", phase),
        ("digest", digest),
    ):
        if hasattr(outcome, name) and getattr(outcome, name) != expected:
            return False
    return True


@dataclass(frozen=True, slots=True)
class M2RecoveryPlan:
    code: str
    phase: str
    assets: tuple[str, ...]
    digest: str
    backup_written: bool
    restore_performed: bool
    quarantine: bool
    cleanup_required: bool
    resend: bool
    revived: bool
    covers_original_dev: bool
    same_name_is_same_target: bool
    customer_rpo_rto_claimed: bool
    authority_source: str = ""
    authority_ref: str = ""
    consumer_bound: bool = False


def _m2_result(
    code: str,
    phase: str = "",
    assets: tuple[str, ...] = (),
    digest: str = "",
    *,
    quarantine: bool = False,
    cleanup_required: bool = False,
    authority_source: str = "",
    authority_ref: str = "",
    consumer_bound: bool = False,
) -> M2RecoveryPlan:
    return M2RecoveryPlan(
        code,
        phase,
        assets,
        digest,
        False,
        False,
        quarantine,
        cleanup_required,
        False,
        False,
        False,
        False,
        False,
        authority_source,
        authority_ref,
        consumer_bound,
    )


def _m2_piece(value: str) -> bytes:
    raw = value.encode()
    return len(raw).to_bytes(4, "big") + raw


def _m2_digest(
    found: dict[str, ManifestRef],
    tenant: str,
    scope_kind: str,
) -> str:
    """Bind one enterprise and scope. Length prefixes stop field aliasing."""

    parts = [b"ferx-f-m2-manifest-v1", _m2_piece(tenant), _m2_piece(scope_kind)]
    for asset in _M2_ASSETS:
        item = found[asset]
        for value in (
            asset,
            item.manifest_ref,
            item.revision,
            item.checksum,
            item.checksum_algorithm,
        ):
            parts.append(_m2_piece(value))
    return hashlib.sha256(b"".join(parts)).hexdigest()


def _m2_manifest(
    refs: tuple[ManifestRef, ...] | None,
) -> tuple[dict[str, ManifestRef] | None, str | None]:
    if refs is None:
        return None, "DEPENDENCY_UNAVAILABLE"
    found: dict[str, ManifestRef] = {}
    for item in refs:
        if not isinstance(item, ManifestRef):
            return None, "MANIFEST_INCOMPLETE"
        if item.owner in found or item.owner not in _M2_ASSETS:
            return None, "MANIFEST_INCOMPLETE"
        if not (
            _ref_text(item.manifest_ref)
            and _ref_text(item.revision)
            and _ref_text(item.checksum)
            and _ref_text(item.checksum_algorithm)
        ):
            return None, "MANIFEST_INCOMPLETE"
        if (
            item.checksum_algorithm != "sha256"
            or _SHA256.fullmatch(item.checksum) is None
        ):
            return None, "CORRUPT_CHECKSUM"
        found[item.owner] = item
    if set(found) != set(_M2_ASSETS):
        return None, "MANIFEST_INCOMPLETE"
    return found, None


_M2_AUTHORITY_SOURCES = frozenset({"CURRENT_BINDING", "RESTORED_BACKUP"})


def _m2_binding_text(value: object) -> bool:
    return isinstance(value, str) and value != "" and value == value.strip()


def _m2_backup_cited(
    source_ref: str, digest: str, found: dict[str, ManifestRef]
) -> bool:
    if source_ref == digest:
        return True
    return any(source_ref == item.checksum for item in found.values())


def _m2_authority(
    port: AuthorityPort | None,
    tenant: str,
    scope_kind: str,
    found: dict[str, ManifestRef],
    digest: str,
    revive_requested: object,
) -> tuple[str | None, str, str]:
    """Read one current binding. Caller-filled facts and backups are not it."""

    if type(revive_requested) is not bool:
        return "VALIDATION_FAILED", "", ""
    if port is None:
        return "AUTHORITY_UNWIRED", "", ""
    read_current = getattr(port, "read_current", None)
    if not callable(read_current):
        return "VALIDATION_FAILED", "", ""
    observed = read_current(tenant_id=tenant, scope_kind=scope_kind)
    if observed is None:
        return "AUTHORITY_UNWIRED", "", ""
    if isinstance(observed, TrustedBinding):
        if (
            observed.current_authority != "NOT_BOUND"
            or observed.code not in _WIRE_CODES
        ):
            return "VALIDATION_FAILED", "", ""
        return observed.code, "", ""
    if not isinstance(observed, AuthorityObservation):
        return "VALIDATION_FAILED", "", ""
    source = observed.source_kind if isinstance(observed.source_kind, str) else ""
    ref = observed.source_ref if isinstance(observed.source_ref, str) else ""
    if (
        type(observed.readable) is not bool
        or not _m2_binding_text(observed.source_kind)
        or not _m2_binding_text(observed.source_ref)
        or not _m2_binding_text(observed.tenant_id)
        or not _m2_binding_text(observed.scope_kind)
        or observed.approval_state not in _M2_APPROVAL
        or observed.lease_state not in _M2_LEASE
        or observed.config_state not in _M2_CONFIG
        or observed.source_kind not in _M2_AUTHORITY_SOURCES
    ):
        return "VALIDATION_FAILED", "", ""
    if observed.tenant_id != tenant or observed.scope_kind != scope_kind:
        return "AUTHORITY_SCOPE_MISMATCH", source, ref
    if observed.source_kind == "RESTORED_BACKUP" or _m2_backup_cited(
        observed.source_ref, digest, found
    ):
        return "BACKUP_IS_NOT_CURRENT_AUTHORITY", source, ref
    if observed.readable is not True:
        return "AUTHORITY_UNKNOWN", source, ref
    if (
        observed.approval_state == "UNKNOWN"
        or observed.lease_state == "UNKNOWN"
        or observed.config_state == "UNKNOWN"
    ):
        return "AUTHORITY_UNKNOWN", source, ref
    if revive_requested is True and (
        observed.approval_state in {"CONSUMED", "ABSENT"}
        or observed.lease_state in {"CONSUMED", "EXPIRED", "ABSENT"}
    ):
        return "STALE_AUTHORITY_NOT_REVIVED", source, ref
    if observed.approval_state == "ABSENT":
        return "NO_CURRENT_AUTHORITY", source, ref
    if (
        observed.config_state != "OFF"
        or observed.approval_state == "CURRENT"
        or observed.lease_state == "CURRENT"
    ):
        return "QUIESCENCE_REQUIRED", source, ref
    if observed.approval_state != "CONSUMED":
        return "NO_CURRENT_AUTHORITY", source, ref
    if observed.lease_state not in {"CONSUMED", "EXPIRED", "ABSENT"}:
        return "NO_CURRENT_AUTHORITY", source, ref
    return None, source, ref


def _m2_consumer(
    port: ConsumerPort | None,
    tenant: str,
    scope_kind: str,
    phase: str,
    digest: str,
) -> tuple[str | None, bool]:
    if port is None:
        return "CONSUMER_NOT_WIRED", False
    consider = getattr(port, "consider", None)
    if not callable(consider):
        return "VALIDATION_FAILED", False
    decision = consider(
        tenant_id=tenant, scope_kind=scope_kind, phase=phase, digest=digest
    )
    if decision is None:
        return "CONSUMER_NOT_WIRED", False
    if not isinstance(decision, ConsumerDecision):
        return "VALIDATION_FAILED", False
    if (
        type(decision.bound) is not bool
        or type(decision.execute) is not bool
        or type(decision.resend) is not bool
    ):
        return "VALIDATION_FAILED", False
    if decision.bound is not True:
        if decision.execute is True or decision.resend is True:
            return "CONSUMER_CANNOT_EXECUTE", False
        return "CONSUMER_NOT_BOUND", False
    if decision.execute is True or decision.resend is True:
        return "CONSUMER_CANNOT_EXECUTE", False
    return None, True


def _m2_endpoint(value: object) -> str | None:
    if not isinstance(value, PhysicalEndpoint):
        return "VALIDATION_FAILED"
    if type(value.original_dev) is not bool:
        return "VALIDATION_FAILED"
    fields = (
        value.instance_id,
        value.volume_id,
        value.endpoint_id,
        value.database_name,
    )
    if any(
        not isinstance(field, str) or field == "" or field != field.strip()
        for field in fields
    ):
        return "VALIDATION_FAILED"
    if value.original_dev is True:
        return "REFUSE_COVER_DEV"
    return None


def _m2_target_gate(
    source: PhysicalEndpoint | None,
    target: PhysicalEndpoint | None,
) -> str | None:
    """Refuse a named endpoint that is original DEV or shares an identity."""

    if source is not None:
        source_code = _m2_endpoint(source)
        if source_code is not None:
            return source_code
    if target is not None:
        target_code = _m2_endpoint(target)
        if target_code is not None:
            return target_code
    if not isinstance(source, PhysicalEndpoint) or not isinstance(
        target, PhysicalEndpoint
    ):
        return "VALIDATION_FAILED"
    if (
        source.instance_id == target.instance_id
        or source.volume_id == target.volume_id
        or source.endpoint_id == target.endpoint_id
    ):
        return "WRONG_TARGET"
    return None


def _m2_corrupt_plan(
    phase: object,
    source: PhysicalEndpoint | None,
    target: PhysicalEndpoint | None,
    code: str,
) -> M2RecoveryPlan:
    """Request cleanup only when no named endpoint is protected."""

    if phase == "t2" or source is not None or target is not None:
        protected = _m2_target_gate(source, target)
        if protected is not None:
            phase_text = phase if isinstance(phase, str) else ""
            return _m2_result(protected, phase_text)
    phase_text = phase if isinstance(phase, str) else ""
    return _m2_result(code, phase_text, cleanup_required=True)



_L_READ_ACTION = "l.instance_profile.read"


@dataclass(frozen=True, slots=True)
class PublicRestoreCheck:
    """A coordinator-callable inspection. F still has not restored anything."""

    code: str
    inspection: str
    missing: tuple[str, ...]
    backup_written: bool
    restore_performed: bool
    resend: bool
    authority_code: str
    consumer_bound: bool


class _PublicGView:
    def __init__(self, state: str, module_id: str, tenant_id: str) -> None:
        self.state = state
        self.module_id = module_id
        self.tenant_id = tenant_id


class _PublicGReader:
    """Bind admitted G credentials, then read module_state. Error is not off."""

    def __init__(self, port: object, credentials: object, tenant_id: str) -> None:
        self._port = port
        self._credentials = credentials
        self._tenant = tenant_id

    def module_state(self, module_id: object) -> object:
        bind = getattr(self._port, "bind", None)
        if not callable(bind):
            return _PublicGView("ERROR", "", "")
        bound = bind(self._credentials)
        read = getattr(bound, "module_state", None)
        if not callable(read):
            return _PublicGView("ERROR", "", "")
        return _public_g_view(
            read(module_id), module_id, self._tenant
        )


def _public_check(
    code: str,
    inspection: str,
    missing: tuple[str, ...],
    authority_code: str = "",
    consumer_bound: bool = False,
) -> PublicRestoreCheck:
    return PublicRestoreCheck(
        code,
        inspection,
        missing,
        False,
        False,
        False,
        authority_code,
        consumer_bound,
    )


def _credential_ok(value: object) -> bool:
    material = getattr(value, "authentication_material", None)
    if material is None:
        return False
    secret = material
    getter = getattr(material, "get_secret_value", None)
    if callable(getter):
        try:
            secret = cast(Callable[[], object], getter)()
        except Exception:  # noqa: BLE001 -- a bad credential is not admitted
            return False
    if type(secret) is not str or secret == "":
        return False
    ref = _public_text(getattr(value, "issuer_audience_policy_ref", None))
    scope = getattr(value, "scope_kind", None)
    return ref is not None and scope in {"TENANT", "PLATFORM"}


def _g_field(value: object, name: str) -> tuple[bool, object]:
    """Return whether a public G field was stated. Omission is not a mismatch."""

    if isinstance(value, dict):
        if name not in value:
            return False, None
        return True, value[name]
    if hasattr(value, name):
        return True, getattr(value, name)
    return False, None


def _public_g_view(result: object, module_id: object, tenant_id: str) -> _PublicGView:
    """Map a G Result. Only get_module_state on a registered module can be off.

    An Error, an unknown state, a stated operation other than get_module_state,
    or a stated registration other than REGISTERED is not DISABLED. When both
    the result and its data state an operation, the two values must agree.
    A result may omit tenant and module ids; those then follow the bound call.
    A stated id that differs is kept so the caller can refuse it. A stated id
    that is empty, blank, or not text is refused instead of using that fallback.
    """

    module = _public_text(module_id) or ""
    if type(result).__name__ == "Error" or type(getattr(result, "status", None)) is int:
        return _PublicGView("ERROR", module, tenant_id)
    data = getattr(result, "data", None)
    if data is None:
        data = result
    outer_stated, outer_operation = _g_field(result, "operation")
    inner_stated, inner_operation = _g_field(data, "operation")
    if outer_stated and inner_stated and outer_operation != inner_operation:
        return _PublicGView("ERROR", module, tenant_id)
    if inner_stated:
        operation_stated, operation = True, inner_operation
    else:
        operation_stated, operation = outer_stated, outer_operation
    registration_stated, registration = _g_field(data, "registration_state")
    if operation_stated and operation != "get_module_state":
        return _PublicGView("ERROR", module, tenant_id)
    if registration_stated and registration != "REGISTERED":
        return _PublicGView("ERROR", module, tenant_id)
    if isinstance(data, dict):
        state = data.get("state")
    else:
        state = getattr(data, "state", None)
    if state not in {"ENABLED", "DISABLED"}:
        return _PublicGView("ERROR", module, tenant_id)
    module_stated, found_module = _g_field(data, "module_id")
    tenant_stated, found_tenant = _g_field(data, "tenant_id")
    rendered_module = _public_text(found_module) if module_stated else module
    rendered_tenant = _public_text(found_tenant) if tenant_stated else tenant_id
    if rendered_module is None or rendered_tenant is None:
        return _PublicGView("ERROR", module, tenant_id)
    return _PublicGView(str(state), rendered_module, rendered_tenant)


def _permission_admitted(value: object) -> bool:
    if value is None:
        return False
    available = getattr(value, "available", None)
    if not callable(available):
        return False
    try:
        return available() is True
    except Exception:  # noqa: BLE001 -- an unreadable permission is not admitted
        return False


def _public_missing(
    *,
    restore_claimed: object,
    scope_kind: object,
    phase: object,
    tenant_id: object,
    operation_id: object,
    module_id: object,
    original_key: object,
    g_credentials: object,
    c_gateway: object,
    g_port: object,
    l_request_outcome: object,
    l_trusted: object,
    l_store: object,
    l_permission: object,
) -> tuple[str, ...]:
    missing: list[str] = []
    if restore_claimed is not True:
        missing.append("restore_claimed")
    if _public_text(scope_kind) is None:
        missing.append("scope_kind")
    if phase != "t2":
        missing.append("phase")
    if type(tenant_id).__name__ != "UUID":
        missing.append("tenant_id")
    if type(operation_id).__name__ != "UUID":
        missing.append("operation_id")
    if _public_text(module_id) is None:
        missing.append("module_id")
    if _public_text(original_key) is None:
        missing.append("original_key")
    if not _credential_ok(g_credentials):
        missing.append("g_credentials")
    if not callable(getattr(c_gateway, "read_cycle", None)):
        missing.append("c_read_cycle")
    if not callable(getattr(g_port, "bind", None)):
        missing.append("g_bind")
    if not callable(l_request_outcome):
        missing.append("l_request_outcome")
    if l_trusted is None:
        missing.append("l_trusted")
    if l_store is None:
        missing.append("l_committed_store")
    if not _permission_admitted(l_permission):
        missing.append("l_permission")
    return tuple(missing)



def _public_authority_code(binding: object) -> str:
    if isinstance(binding, TrustedBinding):
        return binding.code
    if isinstance(binding, AuthorityObservation):
        return "FIELDS_OBSERVED_NOT_A_RESTORE"
    return "AUTHORITY_UNKNOWN"


def _same_quiet_observation(before: object, after: object) -> bool:
    """The C/G view after L must be the same consumed and disabled observation."""

    if not isinstance(before, AuthorityObservation):
        return False
    if not isinstance(after, AuthorityObservation):
        return False
    return (
        before.readable is True
        and after.readable is True
        and before.approval_state == "CONSUMED"
        and after.approval_state == "CONSUMED"
        and before.lease_state == "ABSENT"
        and after.lease_state == "ABSENT"
        and before.config_state == "OFF"
        and after.config_state == "OFF"
        and before.source_kind == "CURRENT_BINDING"
        and after.source_kind == "CURRENT_BINDING"
        and before.source_ref == after.source_ref
        and before.tenant_id == after.tenant_id
        and before.scope_kind == after.scope_kind
    )


def plan_public_restore_check(
    *,
    source: PhysicalEndpoint | None,
    target: PhysicalEndpoint | None,
    manifest_digest: object,
    expected_digest: object,
    restore_claimed: object = False,
    scope_kind: object = "",
    phase: object = "",
    tenant_id: object = None,
    operation_id: object = None,
    module_id: object = None,
    original_key: object = None,
    g_credentials: object = None,
    c_gateway: object = None,
    g_port: object = None,
    l_request_outcome: object = None,
    l_trusted: object = None,
    l_store: object = None,
    l_permission: object = None,
) -> PublicRestoreCheck:
    """Inspect a restored target only when the operator claim and inputs match.

    F does not restore. Without a real claim, an isolated target, the same
    manifest digest, and the legal C/G/L inputs, this stays
    POST_RESTORE_REREAD_NOT_RUN and does not call the providers. A static
    CONSUMED, DISABLED, or COMMITTED word is not authority. G Error is not
    DISABLED. After the L reads, C and G are read again. A revoked cycle, an
    enabled module, or a different observation is not a quiet snapshot. The L
    call is read-only and uses action l.instance_profile.read inside the
    admitted L reader; this function does not publish.
    """

    missing = _public_missing(
        restore_claimed=restore_claimed,
        scope_kind=scope_kind,
        phase=phase,
        tenant_id=tenant_id,
        operation_id=operation_id,
        module_id=module_id,
        original_key=original_key,
        g_credentials=g_credentials,
        c_gateway=c_gateway,
        g_port=g_port,
        l_request_outcome=l_request_outcome,
        l_trusted=l_trusted,
        l_store=l_store,
        l_permission=l_permission,
    )
    if restore_claimed is not True:
        return _public_check(
            "POST_RESTORE_REREAD_NOT_RUN",
            "POST_RESTORE_REREAD_NOT_RUN",
            missing,
        )
    target_code = _m2_target_gate(source, target)
    if target_code is not None:
        return _public_check(target_code, "POST_RESTORE_REREAD_NOT_RUN", missing)
    if (
        type(manifest_digest) is not str
        or type(expected_digest) is not str
        or _SHA256.fullmatch(manifest_digest) is None
        or manifest_digest != expected_digest
    ):
        return _public_check(
            "VALIDATION_FAILED", "POST_RESTORE_REREAD_NOT_RUN", missing
        )
    if missing:
        return _public_check(
            "POST_RESTORE_REREAD_NOT_RUN",
            "POST_RESTORE_REREAD_NOT_RUN",
            missing,
        )
    tenant = _public_text(tenant_id)
    if not isinstance(tenant, str) or not isinstance(scope_kind, str):
        return _public_check(
            "VALIDATION_FAILED", "POST_RESTORE_REREAD_NOT_RUN", missing
        )
    if not isinstance(phase, str):
        return _public_check(
            "VALIDATION_FAILED", "POST_RESTORE_REREAD_NOT_RUN", missing
        )

    def read_outcome(key: object) -> object:
        return cast(Callable[..., object], l_request_outcome)(
            l_trusted, key, store=l_store, permission=l_permission
        )

    port = NarrowCallbackPort(
        tenant_id=tenant_id,
        operation_id=operation_id,
        module_id=module_id,
        original_key=original_key,
        c_reader=c_gateway,
        g_reader=_PublicGReader(g_port, g_credentials, tenant),
        l_reader=read_outcome,
    )
    binding = port.read_current(tenant_id=tenant, scope_kind=scope_kind)
    decision = port.consider(
        tenant_id=tenant, scope_kind=scope_kind, phase=phase, digest=manifest_digest
    )
    authority_code = _public_authority_code(binding)
    consumer_bound = (
        isinstance(decision, ConsumerDecision)
        and decision.bound is True
        and decision.execute is False
        and decision.resend is False
    )
    if authority_code == "FIELDS_OBSERVED_NOT_A_RESTORE" and consumer_bound:
        later = port.read_current(tenant_id=tenant, scope_kind=scope_kind)
        if not _same_quiet_observation(binding, later):
            authority_code = _public_authority_code(later)
            if authority_code == "FIELDS_OBSERVED_NOT_A_RESTORE":
                authority_code = "AUTHORITY_UNKNOWN"
            consumer_bound = False
    if authority_code != "FIELDS_OBSERVED_NOT_A_RESTORE":
        code = authority_code
    elif not consumer_bound:
        code = "CONSUMER_NOT_BOUND"
    else:
        code = "POST_RESTORE_AUTHORITY_REREAD"
    return _public_check(
        code,
        "POST_RESTORE_AUTHORITY_REREAD",
        (),
        authority_code,
        consumer_bound,
    )



@dataclass(frozen=True, slots=True)
class IsolatedRestoreAudit:
    """Operator asset and audit check. F has not restored the target."""

    code: str
    inspection: str
    missing: tuple[str, ...]
    mismatched: tuple[str, ...]
    asset_match: bool
    authority_code: str
    consumer_bound: bool
    backup_written: bool
    restore_performed: bool
    resend: bool


def _isolated_audit(
    code: str,
    inspection: str = "POST_RESTORE_REREAD_NOT_RUN",
    missing: tuple[str, ...] = (),
    mismatched: tuple[str, ...] = (),
    asset_match: bool = False,
    authority_code: str = "",
    consumer_bound: bool = False,
) -> IsolatedRestoreAudit:
    return IsolatedRestoreAudit(
        code,
        inspection,
        missing,
        mismatched,
        asset_match,
        authority_code,
        consumer_bound,
        False,
        False,
        False,
    )


def _audit_inputs_missing(
    *,
    planned_refs: object,
    observed_refs: object,
    audit_digest: object,
    task_id: object,
    restore_claimed: object,
    scope_kind: object,
    phase: object,
    tenant_id: object,
    operation_id: object,
    module_id: object,
    original_key: object,
    g_credentials: object,
    c_gateway: object,
    g_port: object,
    l_request_outcome: object,
    l_trusted: object,
    l_store: object,
    l_permission: object,
) -> tuple[str, ...]:
    missing: list[str] = []
    if planned_refs is None:
        missing.append("planned_refs")
    if observed_refs is None:
        missing.append("observed_refs")
    if type(audit_digest) is not str or _SHA256.fullmatch(audit_digest) is None:
        missing.append("audit_digest")
    if type(task_id) is not str or task_id == "" or task_id != task_id.strip():
        missing.append("task_id")
    missing.extend(
        _public_missing(
            restore_claimed=restore_claimed,
            scope_kind=scope_kind,
            phase=phase,
            tenant_id=tenant_id,
            operation_id=operation_id,
            module_id=module_id,
            original_key=original_key,
            g_credentials=g_credentials,
            c_gateway=c_gateway,
            g_port=g_port,
            l_request_outcome=l_request_outcome,
            l_trusted=l_trusted,
            l_store=l_store,
            l_permission=l_permission,
        )
    )
    return tuple(missing)


def _asset_mismatch(
    planned: dict[str, ManifestRef], observed: dict[str, ManifestRef]
) -> tuple[str, ...]:
    mismatched: list[str] = []
    for owner in _M2_ASSETS:
        left = planned[owner]
        right = observed[owner]
        if (
            left.manifest_ref != right.manifest_ref
            or left.revision != right.revision
            or left.checksum != right.checksum
            or left.checksum_algorithm != right.checksum_algorithm
        ):
            mismatched.append(owner)
    return tuple(mismatched)


def plan_isolated_restore_audit(
    *,
    source: PhysicalEndpoint | None,
    target: PhysicalEndpoint | None,
    manifest_digest: object,
    expected_digest: object,
    planned_refs: tuple[ManifestRef, ...] | None,
    observed_refs: tuple[ManifestRef, ...] | None,
    audit_digest: object,
    task_id: object,
    restore_claimed: object = False,
    scope_kind: object = "",
    phase: object = "",
    tenant_id: object = None,
    operation_id: object = None,
    module_id: object = None,
    original_key: object = None,
    g_credentials: object = None,
    c_gateway: object = None,
    g_port: object = None,
    l_request_outcome: object = None,
    l_trusted: object = None,
    l_store: object = None,
    l_permission: object = None,
) -> IsolatedRestoreAudit:
    """Compare an operator reread with the plan, then recheck current C, G, and L.

    F does not restore and does not connect. The observed refs, audit digest,
    and task id are supplied by the operator for the isolated target. A match
    is POST_RESTORE_ASSET_AUDIT_OBSERVED. backup_written, restore_performed,
    and resend stay false.
    """

    missing = _audit_inputs_missing(
        planned_refs=planned_refs,
        observed_refs=observed_refs,
        audit_digest=audit_digest,
        task_id=task_id,
        restore_claimed=restore_claimed,
        scope_kind=scope_kind,
        phase=phase,
        tenant_id=tenant_id,
        operation_id=operation_id,
        module_id=module_id,
        original_key=original_key,
        g_credentials=g_credentials,
        c_gateway=c_gateway,
        g_port=g_port,
        l_request_outcome=l_request_outcome,
        l_trusted=l_trusted,
        l_store=l_store,
        l_permission=l_permission,
    )
    if restore_claimed is not True:
        return _isolated_audit("POST_RESTORE_REREAD_NOT_RUN", missing=missing)
    target_code = _m2_target_gate(source, target)
    if target_code is not None:
        return _isolated_audit(target_code, missing=missing)
    if (
        type(manifest_digest) is not str
        or type(expected_digest) is not str
        or _SHA256.fullmatch(manifest_digest) is None
        or manifest_digest != expected_digest
    ):
        return _isolated_audit("VALIDATION_FAILED", missing=missing)
    if missing:
        return _isolated_audit("POST_RESTORE_REREAD_NOT_RUN", missing=missing)
    found, planned_code = _m2_manifest(planned_refs)
    if planned_code is not None or found is None:
        return _isolated_audit(planned_code or "MANIFEST_INCOMPLETE")
    tenant = _public_text(tenant_id)
    if not isinstance(tenant, str) or not isinstance(scope_kind, str):
        return _isolated_audit("VALIDATION_FAILED")
    digest = _m2_digest(found, tenant, scope_kind)
    if digest != manifest_digest:
        return _isolated_audit("DIGEST_MISMATCH")
    seen, observed_code = _m2_manifest(observed_refs)
    if observed_code is not None or seen is None:
        return _isolated_audit(observed_code or "MANIFEST_INCOMPLETE")
    mismatched = _asset_mismatch(found, seen)
    if mismatched:
        return _isolated_audit("ASSET_REREAD_MISMATCH", mismatched=mismatched)
    if audit_digest != digest:
        return _isolated_audit("AUDIT_NOT_BOUND")
    if task_id != "P1-F-M2-01":
        return _isolated_audit("TASK_NOT_CURRENT")
    checked = plan_public_restore_check(
        source=source,
        target=target,
        manifest_digest=manifest_digest,
        expected_digest=expected_digest,
        restore_claimed=True,
        scope_kind=scope_kind,
        phase=phase,
        tenant_id=tenant_id,
        operation_id=operation_id,
        module_id=module_id,
        original_key=original_key,
        g_credentials=g_credentials,
        c_gateway=c_gateway,
        g_port=g_port,
        l_request_outcome=l_request_outcome,
        l_trusted=l_trusted,
        l_store=l_store,
        l_permission=l_permission,
    )
    if (
        checked.code != "POST_RESTORE_AUTHORITY_REREAD"
        or checked.consumer_bound is not True
    ):
        return _isolated_audit(
            checked.code,
            checked.inspection,
            asset_match=True,
            authority_code=checked.authority_code,
            consumer_bound=False,
        )
    return _isolated_audit(
        "POST_RESTORE_ASSET_AUDIT_OBSERVED",
        "POST_RESTORE_ASSET_AUDIT_OBSERVED",
        asset_match=True,
        authority_code=checked.authority_code,
        consumer_bound=True,
    )


def _accurate_uuid(value: object) -> bool:
    """A real UUID binding. The nil UUID is not an enterprise, operation, or key."""

    if type(value).__name__ != "UUID":
        return False
    identifier = getattr(value, "int", None)
    if type(identifier) is not int:
        return False
    return identifier != 0


def _pre_restore_missing(
    *,
    manifest_digest: object,
    scope_kind: object,
    tenant_id: object,
    operation_id: object,
    module_id: object,
    original_key: object,
    g_credentials: object,
    c_gateway: object,
    g_port: object,
    l_request_outcome: object,
    l_trusted: object,
    l_store: object,
    l_permission: object,
) -> tuple[str, ...]:
    missing: list[str] = []
    if _public_text(scope_kind) is None:
        missing.append("scope_kind")
    if type(tenant_id).__name__ != "UUID":
        missing.append("tenant_id")
    if type(operation_id).__name__ != "UUID":
        missing.append("operation_id")
    if _public_text(module_id) is None:
        missing.append("module_id")
    if type(original_key).__name__ != "UUID":
        missing.append("original_key")
    if type(manifest_digest) is not str or manifest_digest.strip() == "":
        missing.append("manifest_digest")
    if not _credential_ok(g_credentials):
        missing.append("g_credentials")
    if not callable(getattr(c_gateway, "read_cycle", None)):
        missing.append("c_read_cycle")
    if not callable(getattr(g_port, "bind", None)):
        missing.append("g_bind")
    if not callable(l_request_outcome):
        missing.append("l_request_outcome")
    if l_trusted is None:
        missing.append("l_trusted")
    if l_store is None:
        missing.append("l_committed_store")
    if not _permission_admitted(l_permission):
        missing.append("l_permission")
    return tuple(missing)


@dataclass(frozen=True, slots=True)
class PreRestoreAuthority:
    """Current C/G/L observation before a restore. F has not restored anything."""

    code: str
    inspection: str
    missing: tuple[str, ...]
    backup_written: bool
    restore_performed: bool
    resend: bool
    authority_code: str
    consumer_bound: bool


def _pre_restore(
    code: str,
    inspection: str,
    missing: tuple[str, ...],
    authority_code: str = "",
    consumer_bound: bool = False,
) -> PreRestoreAuthority:
    return PreRestoreAuthority(
        code,
        inspection,
        missing,
        False,
        False,
        False,
        authority_code,
        consumer_bound,
    )


def _pre_restore_quiet(
    binding: object, tenant: str, operation: str, scope_kind: str
) -> bool:
    """The observation must already be quiet for this exact tenant and operation."""

    if not isinstance(binding, AuthorityObservation):
        return False
    return (
        _same_quiet_observation(binding, binding)
        and binding.tenant_id == tenant
        and binding.scope_kind == scope_kind
        and binding.source_ref == operation
    )


def plan_pre_restore_authority(
    *,
    manifest_digest: object = None,
    scope_kind: object = "",
    tenant_id: object = None,
    operation_id: object = None,
    module_id: object = None,
    original_key: object = None,
    g_credentials: object = None,
    c_gateway: object = None,
    g_port: object = None,
    l_request_outcome: object = None,
    l_trusted: object = None,
    l_store: object = None,
    l_permission: object = None,
) -> PreRestoreAuthority:
    """Read current C, G, and L before any restore.

    No target, asset reread, or restore claim is required. A missing input
    stays PRE_RESTORE_AUTHORITY_NOT_RUN and does not call the providers. The
    tenant, operation, and original key must be UUIDs other than the nil UUID.
    A string key is not this binding. Current C/G that is already refused does
    not read L. A quiet observation then reads the original-key consumer at
    phase t1 and reads C and G again. This does not restore, publish, or resend.
    """

    missing = _pre_restore_missing(
        manifest_digest=manifest_digest,
        scope_kind=scope_kind,
        tenant_id=tenant_id,
        operation_id=operation_id,
        module_id=module_id,
        original_key=original_key,
        g_credentials=g_credentials,
        c_gateway=c_gateway,
        g_port=g_port,
        l_request_outcome=l_request_outcome,
        l_trusted=l_trusted,
        l_store=l_store,
        l_permission=l_permission,
    )
    if missing:
        return _pre_restore(
            "PRE_RESTORE_AUTHORITY_NOT_RUN",
            "PRE_RESTORE_AUTHORITY_NOT_RUN",
            missing,
        )
    if (
        not _accurate_uuid(tenant_id)
        or not _accurate_uuid(operation_id)
        or not _accurate_uuid(original_key)
    ):
        return _pre_restore(
            "VALIDATION_FAILED", "PRE_RESTORE_AUTHORITY_NOT_RUN", ()
        )
    tenant = _public_text(tenant_id)
    operation = _public_text(operation_id)
    module = _public_text(module_id)
    if (
        not isinstance(tenant, str)
        or not isinstance(operation, str)
        or not isinstance(scope_kind, str)
        or not isinstance(module, str)
        or not isinstance(manifest_digest, str)
        or _SHA256.fullmatch(manifest_digest) is None
    ):
        return _pre_restore(
            "VALIDATION_FAILED", "PRE_RESTORE_AUTHORITY_NOT_RUN", ()
        )

    def read_outcome(key: object) -> object:
        return cast(Callable[..., object], l_request_outcome)(
            l_trusted, key, store=l_store, permission=l_permission
        )

    port = NarrowCallbackPort(
        tenant_id=tenant_id,
        operation_id=operation_id,
        module_id=module_id,
        original_key=original_key,
        c_reader=c_gateway,
        g_reader=_PublicGReader(g_port, g_credentials, tenant),
        l_reader=read_outcome,
    )
    binding = port.read_current(tenant_id=tenant, scope_kind=scope_kind)
    if not _pre_restore_quiet(binding, tenant, operation, scope_kind):
        authority_code = _public_authority_code(binding)
        if authority_code == "FIELDS_OBSERVED_NOT_A_RESTORE":
            authority_code = "AUTHORITY_UNKNOWN"
        return _pre_restore(
            authority_code,
            "PRE_RESTORE_AUTHORITY_OBSERVED",
            (),
            authority_code,
            False,
        )
    decision = port.consider(
        tenant_id=tenant,
        scope_kind=scope_kind,
        phase="t1",
        digest=manifest_digest,
    )
    authority_code = "FIELDS_OBSERVED_NOT_A_RESTORE"
    consumer_bound = (
        isinstance(decision, ConsumerDecision)
        and decision.bound is True
        and decision.execute is False
        and decision.resend is False
    )
    if consumer_bound:
        later = port.read_current(tenant_id=tenant, scope_kind=scope_kind)
        if not _same_quiet_observation(binding, later) or not _pre_restore_quiet(
            later, tenant, operation, scope_kind
        ):
            authority_code = _public_authority_code(later)
            if authority_code == "FIELDS_OBSERVED_NOT_A_RESTORE":
                authority_code = "AUTHORITY_UNKNOWN"
            consumer_bound = False
    if authority_code != "FIELDS_OBSERVED_NOT_A_RESTORE":
        code = authority_code
    elif not consumer_bound:
        code = "CONSUMER_NOT_BOUND"
    else:
        code = "PRE_RESTORE_AUTHORITY_OBSERVED"
    return _pre_restore(
        code,
        "PRE_RESTORE_AUTHORITY_OBSERVED",
        (),
        authority_code,
        consumer_bound,
    )


def plan_m2_recovery(
    trusted: TrustedContext | None,
    refs: tuple[ManifestRef, ...] | None,
    *,
    module: ModulePort | None,
    tenant_claim: object,
    scope_kind: object,
    phase: object,
    source: PhysicalEndpoint | None = None,
    target: PhysicalEndpoint | None = None,
    authority: AuthorityPort | None = None,
    consumer: ConsumerPort | None = None,
    revive_requested: object = False,
    corruption: object = None,
    expected_digest: object = None,
) -> M2RecoveryPlan:
    """Plan a persisted B/C/D/G/L recovery. This does not write or restore."""

    tenant, code = _prepare(
        trusted,
        tenant_claim,
        scope_kind,
        module,
        None if trusted is None else trusted.maintenance_permitted,
    )
    if code is not None:
        return _m2_result(code)
    if not isinstance(tenant, str) or not isinstance(scope_kind, str):
        return _m2_result("VALIDATION_FAILED")
    if phase not in {"t0", "t1", "t2"}:
        return _m2_result("VALIDATION_FAILED")
    if corruption is not None and (
        not isinstance(corruption, str) or corruption not in _M2_CORRUPTION
    ):
        return _m2_result("VALIDATION_FAILED", phase)
    found, manifest_code = _m2_manifest(refs)
    if manifest_code is not None or found is None:
        if manifest_code == "CORRUPT_CHECKSUM":
            return _m2_corrupt_plan(phase, source, target, "CORRUPT_CHECKSUM")
        return _m2_result(manifest_code or "MANIFEST_INCOMPLETE", phase)
    digest = _m2_digest(found, tenant, scope_kind)
    if isinstance(corruption, str):
        return _m2_corrupt_plan(
            phase, source, target, _M2_CORRUPTION[corruption]
        )
    if expected_digest is not None:
        if (
            not isinstance(expected_digest, str)
            or _SHA256.fullmatch(expected_digest) is None
        ):
            return _m2_result("VALIDATION_FAILED", phase)
        if expected_digest != digest:
            return _m2_corrupt_plan(phase, source, target, "DIGEST_MISMATCH")
    if phase == "t0":
        return _m2_result("T0_MANIFEST_PLANNED", phase, _M2_ASSETS, digest)
    if not isinstance(tenant, str) or not isinstance(scope_kind, str):
        return _m2_result("VALIDATION_FAILED")
    authority_code, authority_source, authority_ref = _m2_authority(
        authority, tenant, scope_kind, found, digest, revive_requested
    )
    if authority_code is not None:
        return _m2_result(
            authority_code,
            phase,
            authority_source=authority_source,
            authority_ref=authority_ref,
        )
    if phase == "t1":
        return _m2_result(
            "T1_QUIESCE_DESCRIBED",
            phase,
            _M2_ASSETS,
            digest,
            authority_source=authority_source,
            authority_ref=authority_ref,
        )
    if expected_digest is None:
        return _m2_result("VALIDATION_FAILED", phase)
    target_code = _m2_target_gate(source, target)
    if target_code is not None:
        return _m2_result(target_code, phase)
    consumer_code, consumer_bound = _m2_consumer(
        consumer, tenant, scope_kind, phase, digest
    )
    if consumer_code is not None:
        return _m2_result(
            consumer_code,
            phase,
            authority_source=authority_source,
            authority_ref=authority_ref,
        )
    after = getattr(consumer, "reread_after_restore", None)
    if callable(after):
        mark = after(
            tenant_id=tenant, scope_kind=scope_kind, phase=phase, digest=digest
        )
        if mark != "POST_RESTORE_REREAD_NOT_RUN":
            return _m2_result(
                "VALIDATION_FAILED",
                phase,
                authority_source=authority_source,
                authority_ref=authority_ref,
            )
    return _m2_result(
        "T2_QUARANTINE_PLANNED",
        phase,
        _M2_ASSETS,
        digest,
        quarantine=True,
        authority_source=authority_source,
        authority_ref=authority_ref,
        consumer_bound=consumer_bound,
    )
