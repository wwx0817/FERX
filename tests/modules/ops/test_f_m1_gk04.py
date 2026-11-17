"""GK-04 local operations signals and the denial matrix."""

from pathlib import Path

import pytest

from ferx.modules.ops import service
from ferx.modules.ops.service import (
    ABSENT,
    ManifestRef,
    TrustedContext,
    build_local_diagnostic_package,
    collect_owner_backup_scope,
    describe_remote_maintenance_port,
    describe_restore_acceptance,
    describe_test_database_boundary,
    describe_upgrade_rollback_policy,
    get_basic_metrics,
    get_business_readiness,
    get_dependency_status,
    get_liveness,
    product_module_port,
    read_local_logs,
    record_engineering_baseline,
)

CLOCK = "2026-10-06T12:00:00Z"
WINDOW = "2026-10-06T12:00:00Z/2026-10-06T12:05:00Z"
COMMIT = "9fff210d3d6403f05c34dfa02aad2ac7fc0acf12"
BASELINE = "12345678-1234-4234-8234-123456789abc"
_MANIFEST = (
    b'{\n  "module_id": "F",\n  "name": "ops",\n  "version": "0.1.0",\n'
    b'  "contract_version": "0.1.0-proposed",\n  "dependencies": [],\n'
    b'  "capability_state": "CONTRACT_ONLY",\n  "enabled_by_default": false,\n'
    b'  "disabled_behavior": "UNAVAILABLE"\n}\n'
)


class FixtureModule:
    """Test double. A bool here is not a G sign-off and not the product port."""

    def __init__(self, enabled: object = True) -> None:
        self._enabled = enabled

    def available(self) -> bool:
        return True

    def module_enabled(self) -> object:
        return self._enabled


def trusted(**kwargs: object) -> TrustedContext:
    values: dict[str, object] = {
        "tenant_id": "ent-a",
        "caller_id": "caller-a",
        "platform_context": False,
        "telemetry_permitted": True,
        "diagnostic_permitted": True,
        "maintenance_permitted": True,
    }
    values.update(kwargs)
    return TrustedContext(**values)  # type: ignore[arg-type]


def gate(**kwargs: object) -> dict[str, object]:
    values: dict[str, object] = {
        "module": FixtureModule(),
        "tenant_claim": "ent-a",
        "scope_kind": "ENTERPRISE",
    }
    values.update(kwargs)
    return values


def ready(**kwargs: object) -> dict[str, object]:
    values = gate(
        config_present=True,
        required_checks_complete=True,
        audit_unwritable=False,
        test_identity_in_production=False,
        dependency_degraded=False,
        dependency_unavailable=False,
    )
    values.update(kwargs)
    return values


def ref(owner: str, checksum: str = "abc123") -> ManifestRef:
    return ManifestRef(owner, f"manifest-{owner}", "1", checksum, "sha256")


def owners(*names: str) -> tuple[ManifestRef, ...]:
    return tuple(ref(name) for name in names)


@pytest.mark.parametrize("case", ["diag"], ids=["F-M1-DIAG"])
def test_f_m1_diag(case: str) -> None:
    del case
    caller = trusted()
    live = get_liveness(caller, checked_at=CLOCK, **gate())  # type: ignore[arg-type]
    assert live.code == "LIVENESS"
    assert live.alive is True
    assert live.business_ready_included is False
    assert live.checked_at == CLOCK
    default_ready = get_business_readiness(caller, **gate())  # type: ignore[arg-type]
    assert default_ready.code == "CONFIG_MISSING"
    assert default_ready.business_ready is False
    assert live.alive is True
    checks = get_business_readiness(
        caller,
        **ready(required_checks_complete=False),  # type: ignore[arg-type]
    )
    assert checks.code == "READINESS"
    assert checks.reasons == ("REQUIRED_CHECK_NOT_RUN",)
    assert checks.business_ready is False
    audit = get_business_readiness(caller, **ready(audit_unwritable=True))  # type: ignore[arg-type]
    assert audit.reasons == ("AUDIT_UNWRITABLE",)
    assert audit.business_ready is False
    assert audit.live_runtime_proven is False
    identity = get_business_readiness(
        caller,
        **ready(test_identity_in_production=True),  # type: ignore[arg-type]
    )
    assert identity.reasons == ("TEST_IDENTITY_IN_PRODUCTION",)
    assert identity.business_ready is False
    clear = get_business_readiness(caller, **ready())  # type: ignore[arg-type]
    assert clear.code == "READINESS"
    assert clear.business_ready is True
    assert clear.reasons == ()
    assert clear.live_runtime_proven is False
    ignored = get_business_readiness(
        caller,
        **ready(audit_unwritable="True", dependency_degraded="True"),  # type: ignore[arg-type]
    )
    assert ignored.business_ready is True
    combined = get_business_readiness(
        caller,
        **ready(  # type: ignore[arg-type]
            dependency_unavailable=True,
            dependency_degraded=True,
            required_checks_complete=False,
            test_identity_in_production=True,
            audit_unwritable=True,
        ),
    )
    assert combined.business_ready is False
    assert combined.reasons == (
        "DEPENDENCY_UNAVAILABLE",
        "DEPENDENCY_DEGRADED",
        "REQUIRED_CHECK_NOT_RUN",
        "TEST_IDENTITY_IN_PRODUCTION",
        "AUDIT_UNWRITABLE",
    )
    deps = get_dependency_status(
        caller,
        (
            ("e.connector", "DEGRADED"),
            ("a.port", "UP"),
            ("customer_network", "UP"),
            ("b.usage", "UP"),
        ),
        **gate(),  # type: ignore[arg-type]
    )
    assert deps.code == "DEPENDENCIES"
    assert tuple((item.name, item.status) for item in deps.entries) == (
        ("e.connector", "DEGRADED"),
        ("a.port", "UP"),
        ("customer_network", "NOT_CHECKED"),
    )
    invalid = get_dependency_status(
        caller,
        (("e.connector", "MAYBE"), ("a.port", "UP")),
        **gate(),  # type: ignore[arg-type]
    )
    assert tuple((item.name, item.status) for item in invalid.entries) == (
        ("e.connector", "NOT_CHECKED"),
        ("a.port", "UP"),
        ("customer_network", "NOT_CHECKED"),
    )
    empty = get_dependency_status(caller, (), **gate())  # type: ignore[arg-type]
    assert empty.code == "DEPENDENCIES"
    assert tuple((item.name, item.status) for item in empty.entries) == (
        ("customer_network", "NOT_CHECKED"),
    )
    metrics = get_basic_metrics(
        caller,
        (
            ("queue.depth", 0, 4, "NOT_MEASURED"),
            ("samples", 3, 10, "SIMULATED"),
            ("b.usage", 99, 1, "SYNTHETIC"),
        ),
        window=WINDOW,
        **gate(),  # type: ignore[arg-type]
    )
    assert metrics.code == "METRICS"
    assert metrics.invokes_b is False
    assert metrics.load_dependency is False
    assert [point.metric_id for point in metrics.points] == [
        "queue.depth",
        "samples",
        "b.usage",
    ]
    assert metrics.points[0].numerator is None
    assert metrics.points[0].denominator == 4
    assert metrics.points[0].source == "NOT_MEASURED"
    assert metrics.points[1].numerator == 3
    assert metrics.points[1].denominator == 10
    assert metrics.points[2].numerator is None
    assert metrics.points[2].denominator is None
    assert metrics.points[2].source == "NOT_MEASURED"
    assert metrics.points[2].window == WINDOW
    point_window = get_basic_metrics(caller, (), window=CLOCK, **gate())  # type: ignore[arg-type]
    assert point_window.code == "METRICS"
    assert point_window.points[0].window == CLOCK
    package = build_local_diagnostic_package(
        caller,
        layer="DIAGNOSTIC",
        detail="pump cycle nominal",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert package.code == "PACKAGE"
    assert package.payload == b"pump cycle nominal"
    assert package.tenant_id == "ent-a"
    assert package.event_code == "LOCAL_DIAGNOSTIC"
    assert package.event_time == CLOCK
    assert package.session_id is None
    assert package.upgraded is False
    other = build_local_diagnostic_package(
        trusted(tenant_id="ent-b", caller_id="caller-b"),
        layer="DIAGNOSTIC",
        detail="marker-beta",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(tenant_claim="ent-b"),  # type: ignore[arg-type]
    )
    assert other.tenant_id == "ent-b"
    assert other.payload == b"marker-beta"
    assert b"marker-beta" not in (package.payload or b"")
    assert "marker-beta" not in repr(package)
    maintenance = build_local_diagnostic_package(
        caller,
        layer="MAINTENANCE",
        detail="GK04-SECRET-password",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert maintenance.code == "CAPABILITY_UNAVAILABLE"
    assert maintenance.payload is None
    assert maintenance.session_id is None
    assert maintenance.upgraded is False
    assert "GK04-SECRET" not in repr(maintenance)
    remote = describe_remote_maintenance_port(caller, **gate())  # type: ignore[arg-type]
    assert remote.code == "REMOTE_PORT"
    assert remote.remote_status == "UNAVAILABLE"
    assert remote.remote_diagnosis == "UNAVAILABLE"
    assert remote.remote_maintenance == "UNAVAILABLE"
    assert remote.session_id is None
    checklist = describe_restore_acceptance(caller, execute=False, **gate())  # type: ignore[arg-type]
    assert checklist.code == "CHECKLIST"
    assert checklist.performed is False
    assert checklist.checklist == (
        "tenant_or_platform_scope",
        "profile_revision",
        "manifest_checksum",
        "audit_head_ref",
        "configuration_revision",
        "task_approval_manifest_ref",
        "no_customer_rpo_rto",
    )
    restore = describe_restore_acceptance(caller, execute=True, **gate())  # type: ignore[arg-type]
    assert restore.code == "RESTORE_NOT_IN_MILESTONE"
    assert restore.performed is False
    assert restore.checklist == ()
    quoted = describe_restore_acceptance(caller, execute="True", **gate())  # type: ignore[arg-type]
    assert quoted.code == "CHECKLIST"
    assert quoted.performed is False
    policy = describe_upgrade_rollback_policy(caller, execute=False, **gate())  # type: ignore[arg-type]
    assert policy.code == "POLICY"
    assert policy.compatible_sets == ()
    assert policy.hot_swap_promised is False
    assert policy.executed is False
    upgrade = describe_upgrade_rollback_policy(caller, execute=True, **gate())  # type: ignore[arg-type]
    assert upgrade.code == "UPGRADE_NOT_IN_MILESTONE"
    assert upgrade.compatible_sets == ()
    assert upgrade.hot_swap_promised is False
    assert upgrade.executed is False
    quoted_upgrade = describe_upgrade_rollback_policy(caller, execute="True", **gate())  # type: ignore[arg-type]
    assert quoted_upgrade.code == "POLICY"
    boundary = describe_test_database_boundary(caller, "ferx_test_alpha", **gate())  # type: ignore[arg-type]
    assert boundary.code == "BOUNDARY"
    assert boundary.logical_name == "ferx_test_alpha"
    assert boundary.data_class == "SYNTHETIC_TEST"
    assert boundary.production_use == "FORBIDDEN"
    assert boundary.database_created is False
    assert boundary.connected is False
    assert boundary.migrated is False
    long_name = "ferx_test_" + ("a" * 32)
    assert (
        describe_test_database_boundary(caller, long_name, **gate()).code == "BOUNDARY"
    )  # type: ignore[arg-type]
    probe = describe_test_database_boundary(caller, "ferx_m0_probe", **gate())  # type: ignore[arg-type]
    assert probe.code == "VALIDATION_FAILED"
    assert probe.logical_name == ""
    assert probe.database_created is False
    assert (
        describe_test_database_boundary(caller, "ferx_test_", **gate()).code
        == "VALIDATION_FAILED"
    )  # type: ignore[arg-type]
    assert (
        describe_test_database_boundary(
            caller, "ferx_test_" + ("a" * 33), **gate()
        ).code
        == "VALIDATION_FAILED"
    )  # type: ignore[arg-type]
    backup = collect_owner_backup_scope(
        caller,
        owners("A", "C", "D", "G", "L"),
        **gate(),  # type: ignore[arg-type]
    )
    assert backup.code == "MANIFEST"
    assert tuple(item.owner for item in backup.entries) == ("A", "C", "D", "G", "L")
    assert backup.business_rows == ()
    assert backup.backup_written is False
    assert backup.partial_success is False
    missing = collect_owner_backup_scope(caller, owners("A", "C", "D", "G"), **gate())  # type: ignore[arg-type]
    assert missing.code == "MANIFEST_INCOMPLETE"
    assert missing.entries == ()
    assert missing.business_rows == ()
    assert missing.partial_success is False
    assert missing.backup_written is False
    versions = {"F": "0.1.0-proposed"}
    baseline = record_engineering_baseline(
        caller,
        baseline_id=BASELINE,
        source_commit=COMMIT,
        data_class="SYNTHETIC_ENGINEERING",
        contract_versions=versions,
        **gate(),  # type: ignore[arg-type]
    )
    assert baseline.code == "NOT_RECORDED"
    assert baseline.stored is False
    assert baseline.customer_compared is False
    assert baseline.milestone_approval is False
    deferred = record_engineering_baseline(
        caller,
        baseline_id=BASELINE,
        source_commit=COMMIT,
        data_class="CUSTOMER_COMPARISON_DEFERRED",
        contract_versions={"F": "other-unconfirmed"},
        **gate(),  # type: ignore[arg-type]
    )
    assert deferred.code == "NOT_RECORDED"
    assert deferred.customer_compared is False
    assert deferred.stored is False
    still_clear = get_business_readiness(caller, **ready())  # type: ignore[arg-type]
    assert still_clear == clear
    assert "b.usage" not in still_clear.reasons
    manifest = Path(service.__file__).with_name("manifest.json").read_bytes()
    assert manifest == _MANIFEST
    assert "create_all" not in Path(service.__file__).read_text()


@pytest.mark.parametrize("case", ["denial"], ids=["F-M1-DENIAL"])
def test_f_m1_denial(case: str) -> None:
    del case
    caller = trusted()
    foreign = build_local_diagnostic_package(
        caller,
        layer="DIAGNOSTIC",
        detail="ent-b-FOREIGN-DIAG-9f3a",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(tenant_claim="ent-b"),  # type: ignore[arg-type]
    )
    assert foreign.code == "TENANT_FORBIDDEN"
    assert foreign.payload is None
    assert foreign.tenant_id == ""
    assert "ent-b-FOREIGN-DIAG-9f3a" not in repr(foreign)
    assert "ent-b" not in repr(foreign)
    telemetry_only = trusted(diagnostic_permitted=False, maintenance_permitted=False)
    denied_diag = build_local_diagnostic_package(
        telemetry_only,
        layer="DIAGNOSTIC",
        detail="pump cycle nominal",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert denied_diag.code == "PERMISSION_DENIED"
    assert denied_diag.payload is None
    allowed_telemetry = build_local_diagnostic_package(
        telemetry_only,
        layer="TELEMETRY",
        detail="pump cycle nominal",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert allowed_telemetry.code == "PACKAGE"
    diagnostic_only = trusted(telemetry_permitted=False, maintenance_permitted=True)
    assert (
        build_local_diagnostic_package(
            diagnostic_only,
            layer="TELEMETRY",
            detail="pump cycle nominal",
            redaction_proven=True,
            checked_at=CLOCK,
            **gate(),  # type: ignore[arg-type]
        ).code
        == "PERMISSION_DENIED"
    )
    maintenance = build_local_diagnostic_package(
        diagnostic_only,
        layer="MAINTENANCE",
        detail="session-marker",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert maintenance.code == "CAPABILITY_UNAVAILABLE"
    assert maintenance.session_id is None
    assert maintenance.payload is None
    assert "session-marker" not in repr(maintenance)
    unsafe = build_local_diagnostic_package(
        caller,
        layer="DIAGNOSTIC",
        detail="GK04-SECRET-password",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert unsafe.code == "DIAGNOSTIC_UNSAFE"
    assert unsafe.payload is None
    assert "GK04-SECRET" not in repr(unsafe)
    for detail in (
        "ALIAS-MARKER-passwd",
        "ALIAS-MARKER-api_key",
        "ALIAS-MARKER-database_url",
        "ALIAS-MARKER-credential",
        "ALIAS-MARKER-pass word",
    ):
        leaked = build_local_diagnostic_package(
            caller,
            layer="DIAGNOSTIC",
            detail=detail,
            redaction_proven=True,
            checked_at=CLOCK,
            **gate(),  # type: ignore[arg-type]
        )
        assert leaked.code == "DIAGNOSTIC_UNSAFE"
        assert leaked.payload is None
        assert "ALIAS-MARKER" not in repr(leaked)
    safe_detail = build_local_diagnostic_package(
        caller,
        layer="DIAGNOSTIC",
        detail="pump cycle nominal",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert safe_detail.code == "PACKAGE"
    assert safe_detail.payload == b"pump cycle nominal"
    unproven = build_local_diagnostic_package(
        caller,
        layer="DIAGNOSTIC",
        detail="plain-text",
        redaction_proven=False,
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert unproven.code == "DIAGNOSTIC_UNSAFE"
    assert unproven.payload is None
    assert "plain-text" not in repr(unproven)
    assert (
        build_local_diagnostic_package(
            caller,
            layer="AUDIT",
            detail="pump cycle nominal",
            redaction_proven=True,
            checked_at=CLOCK,
            **gate(),  # type: ignore[arg-type]
        ).code
        == "VALIDATION_FAILED"
    )
    logs = read_local_logs(
        caller,
        ("pump cycle nominal",),
        layer="MAINTENANCE",
        checked_at=CLOCK,
        redaction_proven=True,
        **gate(),  # type: ignore[arg-type]
    )
    assert logs.code == "VALIDATION_FAILED"
    assert logs.records == ()
    empty_logs = read_local_logs(
        caller,
        (),
        layer="DIAGNOSTIC",
        checked_at=CLOCK,
        redaction_proven=True,
        **gate(),  # type: ignore[arg-type]
    )
    assert empty_logs.code == "NO_LOG_RECORDS"
    assert empty_logs.records == ()
    secret_logs = read_local_logs(
        caller,
        ("pump cycle nominal", "GK04-SECRET-password"),
        layer="DIAGNOSTIC",
        checked_at=CLOCK,
        redaction_proven=True,
        **gate(),  # type: ignore[arg-type]
    )
    assert secret_logs.code == "DIAGNOSTIC_UNSAFE"
    assert secret_logs.records == ()
    assert "GK04-SECRET" not in repr(secret_logs)
    safe_logs = read_local_logs(
        caller,
        ("pump cycle nominal",),
        layer="DIAGNOSTIC",
        checked_at=CLOCK,
        redaction_proven=True,
        **gate(),  # type: ignore[arg-type]
    )
    assert safe_logs.code == "LOGS"
    assert len(safe_logs.records) == 1
    record = safe_logs.records[0]
    assert record.event_id == "log-1"
    assert record.event_time == CLOCK
    assert record.tenant_id == "ent-a"
    assert record.event_code == "LOCAL_LOG"
    assert record.detail_redacted == "pump cycle nominal"
    assert "GK04-SECRET" not in repr(safe_logs)
    foreign_logs = read_local_logs(
        caller,
        ("ent-b-LOG-MARKER",),
        layer="DIAGNOSTIC",
        checked_at=CLOCK,
        redaction_proven=True,
        **gate(tenant_claim="ent-b"),  # type: ignore[arg-type]
    )
    assert foreign_logs.code == "TENANT_FORBIDDEN"
    assert foreign_logs.records == ()
    assert "ent-b-LOG-MARKER" not in repr(foreign_logs)
    assert "ent-b-LOG-MARKER" not in repr(safe_logs)
    assert (
        read_local_logs(
            trusted(diagnostic_permitted=False),
            ("pump cycle nominal",),
            layer="DIAGNOSTIC",
            checked_at=CLOCK,
            redaction_proven=True,
            **gate(),  # type: ignore[arg-type]
        ).code
        == "PERMISSION_DENIED"
    )
    disabled = get_liveness(
        caller, checked_at=CLOCK, **gate(module=FixtureModule(False))
    )  # type: ignore[arg-type]
    assert disabled.code == "MODULE_DISABLED"
    assert disabled.alive is False
    assert disabled.business_ready_included is False
    disabled_ready = get_business_readiness(
        caller, **ready(module=FixtureModule(False))
    )  # type: ignore[arg-type]
    assert disabled_ready.code == "MODULE_DISABLED"
    assert disabled_ready.business_ready is False
    missing_config = get_business_readiness(caller, **ready(config_present="True"))  # type: ignore[arg-type]
    assert missing_config.code == "CONFIG_MISSING"
    assert missing_config.business_ready is False
    platform = get_liveness(caller, checked_at=CLOCK, **gate(scope_kind="PLATFORM"))  # type: ignore[arg-type]
    assert platform.code == "PERMISSION_DENIED"
    assert platform.alive is False
    quoted_platform = get_liveness(
        trusted(platform_context="True"),
        checked_at=CLOCK,
        **gate(scope_kind="PLATFORM"),  # type: ignore[arg-type]
    )
    assert quoted_platform.code == "PERMISSION_DENIED"
    real_platform = get_liveness(
        trusted(platform_context=True),
        checked_at=CLOCK,
        **gate(scope_kind="PLATFORM"),  # type: ignore[arg-type]
    )
    assert real_platform.code == "LIVENESS"
    assert real_platform.business_ready_included is False
    quoted_permission = get_liveness(
        trusted(telemetry_permitted="True"),
        checked_at=CLOCK,
        **gate(),  # type: ignore[arg-type]
    )
    assert quoted_permission.code == "PERMISSION_DENIED"
    assert (
        get_liveness(caller, checked_at=CLOCK, **gate(tenant_claim=ABSENT)).code
        == "VALIDATION_FAILED"
    )  # type: ignore[arg-type]
    assert (
        get_liveness(caller, checked_at=CLOCK, **gate(tenant_claim="")).code
        == "VALIDATION_FAILED"
    )  # type: ignore[arg-type]
    assert (
        get_liveness(caller, checked_at="yesterday", **gate()).code
        == "VALIDATION_FAILED"
    )  # type: ignore[arg-type]
    inherited = build_local_diagnostic_package(
        caller,
        layer="DIAGNOSTIC",
        detail="pump cycle nominal",
        redaction_proven=True,
        checked_at=CLOCK,
        **gate(tenant_claim=None),  # type: ignore[arg-type]
    )
    assert inherited.code == "PACKAGE"
    assert inherited.tenant_id == "ent-a"
    assert get_liveness(None, checked_at=CLOCK, **gate()).code == "UNAUTHENTICATED"  # type: ignore[arg-type]
    assert (
        get_liveness(trusted(caller_id="  "), checked_at=CLOCK, **gate()).code
        == "UNAUTHENTICATED"
    )  # type: ignore[arg-type]
    assert (
        get_liveness(caller, checked_at=CLOCK, **gate(scope_kind="enterprise")).code
        == "VALIDATION_FAILED"
    )  # type: ignore[arg-type]
    product = product_module_port()
    assert product.available() is False
    assert (
        get_liveness(caller, checked_at=CLOCK, **gate(module=product)).code
        == "DEPENDENCY_UNAVAILABLE"
    )  # type: ignore[arg-type]
    assert (
        get_liveness(caller, checked_at=CLOCK, **gate(module=FixtureModule(None))).code
        == "DEPENDENCY_UNAVAILABLE"
    )  # type: ignore[arg-type]
    assert (
        get_liveness(
            caller, checked_at=CLOCK, **gate(module=FixtureModule("True"))
        ).code
        == "DEPENDENCY_UNAVAILABLE"
    )  # type: ignore[arg-type]
    alive = get_liveness(caller, checked_at=CLOCK, **gate())  # type: ignore[arg-type]
    bad_metrics = get_basic_metrics(caller, (), window="today", **gate())  # type: ignore[arg-type]
    assert bad_metrics.code == "VALIDATION_FAILED"
    assert bad_metrics.points == ()
    assert get_liveness(caller, checked_at=CLOCK, **gate()).code == "LIVENESS"  # type: ignore[arg-type]
    assert alive.alive is True
    reversed_window = get_basic_metrics(
        caller,
        (),
        window="2026-10-06T12:05:00Z/2026-10-06T12:00:00Z",
        **gate(),  # type: ignore[arg-type]
    )
    assert reversed_window.code == "VALIDATION_FAILED"
    boolean_metric = get_basic_metrics(
        caller,
        (("samples", True, 1, "SIMULATED"),),
        window=WINDOW,
        **gate(),  # type: ignore[arg-type]
    )
    assert boolean_metric.code == "VALIDATION_FAILED"
    assert boolean_metric.points == ()
    assert boolean_metric.invokes_b is False
    assert (
        get_dependency_status(caller, None, **gate()).code == "DEPENDENCY_UNAVAILABLE"
    )  # type: ignore[arg-type]
    hidden = get_dependency_status(
        caller,
        (("FOREIGN-DEP-9f3a", "UP"),),
        **gate(tenant_claim="ent-b"),  # type: ignore[arg-type]
    )
    assert hidden.code == "TENANT_FORBIDDEN"
    assert hidden.entries == ()
    assert "FOREIGN-DEP-9f3a" not in repr(hidden)
    duplicate = collect_owner_backup_scope(
        caller,
        owners("A", "A", "C", "D", "G", "L"),
        **gate(),  # type: ignore[arg-type]
    )
    assert duplicate.code == "MANIFEST_INCOMPLETE"
    assert duplicate.entries == ()
    unknown = collect_owner_backup_scope(caller, owners("B"), **gate())  # type: ignore[arg-type]
    assert unknown.code == "MANIFEST_INCOMPLETE"
    blank = collect_owner_backup_scope(
        caller,
        owners("A", "C", "D", "G", "L")[:-1] + (ref("L", checksum="  "),),
        **gate(),  # type: ignore[arg-type]
    )
    assert blank.code == "MANIFEST_INCOMPLETE"
    assert blank.backup_written is False
    unanswered = collect_owner_backup_scope(caller, None, **gate())  # type: ignore[arg-type]
    assert unanswered.code == "DEPENDENCY_UNAVAILABLE"
    assert unanswered.entries == ()
    denied_remote = describe_remote_maintenance_port(
        trusted(maintenance_permitted=False),
        **gate(),  # type: ignore[arg-type]
    )
    assert denied_remote.code == "PERMISSION_DENIED"
    assert denied_remote.session_id is None
    assert (
        record_engineering_baseline(
            caller,
            baseline_id="12345678-1234-1234-8234-123456789abc",
            source_commit=COMMIT,
            data_class="SYNTHETIC_ENGINEERING",
            **gate(),  # type: ignore[arg-type]
        ).code
        == "VALIDATION_FAILED"
    )
    assert (
        record_engineering_baseline(
            caller,
            baseline_id=BASELINE,
            source_commit="A" * 40,
            data_class="SYNTHETIC_ENGINEERING",
            **gate(),  # type: ignore[arg-type]
        ).code
        == "VALIDATION_FAILED"
    )
    assert (
        record_engineering_baseline(
            caller,
            baseline_id=BASELINE,
            source_commit=COMMIT,
            data_class="PRODUCTION",
            **gate(),  # type: ignore[arg-type]
        ).code
        == "VALIDATION_FAILED"
    )
    assert (
        record_engineering_baseline(
            trusted(maintenance_permitted=False),
            baseline_id=BASELINE,
            source_commit=COMMIT,
            data_class="SYNTHETIC_ENGINEERING",
            **gate(),  # type: ignore[arg-type]
        ).stored
        is False
    )
