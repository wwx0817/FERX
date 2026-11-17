"""P1-G-M2-01 Core systemic boundary and fault injection test suite.

Covers:
- G-M2-INVALID (Illegal types, bounds, type coercion, unknown keys, schema mismatch)
- G-M2-MISSING (Missing required fields, explicit denial, default-deny)
- G-M2-DISABLED (Module switch OFF zero-calls, clear effective cut point)
- G-M2-DEPENDENCY (Dependency down, unavailable, timeout surfaces explicit error, no mock success)
- G-M2-VERSION (Immutable version, CAS concurrency conflict, audit key preservation)
- G-M2-RECOVERY (Atomic rollback on commit failure, CommitUnknown, C approval enforcement)
- G-M2-CONSUMER (Tenant isolation, bounded consumer reads)
"""

from ferx.modules.configuration.types import Error
from tests.modules.configuration.test_application import (
    OTHER,
    configured,
    credentials,
    rejected,
    replaced,
    runtime,
    service,
    stage_request,
    state_request,
    successful,
    transition,
)

# ---------------------------------------------------------------------------
# 1. G-M2-INVALID: Illegal types, bounds, unknown keys, schema mismatch
# ---------------------------------------------------------------------------


def test_g_m2_invalid_types_and_incompatible_keys_rejected() -> None:
    """G-M2-INVALID: Schema validation rejects bounds violations, type coercion, and unknown keys."""
    app, _p, _s = service()
    base_req = {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "schema_version": "1.0",
    }

    # 1.1 Bounds violation: count > maximum (10)
    res_bounds = successful(
        app.validate_configuration(
            {
                **base_req,
                "candidate": {"count": 999, "label": "exceeds_max"},
            }
        )
    )
    assert res_bounds["decision"] == "INVALID"
    assert any("range" in v or "count" in v for v in res_bounds["violations"])

    # 1.2 Lower bound violation: count < minimum (1)
    res_lower = successful(
        app.validate_configuration(
            {
                **base_req,
                "candidate": {"count": 0, "label": "below_min"},
            }
        )
    )
    assert res_lower["decision"] == "INVALID"
    assert any("range" in v for v in res_lower["violations"])

    # 1.3 Illegal type coercion: boolean True must not coerce to integer count
    res_type = successful(
        app.validate_configuration(
            {
                **base_req,
                "candidate": {"count": True, "label": "bool_coercion"},
            }
        )
    )
    assert res_type["decision"] == "INVALID"
    assert any("type" in v for v in res_type["violations"])

    # 1.4 Unknown property rejection when additionalProperties is False
    res_unknown = successful(
        app.validate_configuration(
            {
                **base_req,
                "candidate": {
                    "count": 5,
                    "label": "valid",
                    "extra_bad_property": True,
                },
            }
        )
    )
    assert res_unknown["decision"] == "INVALID"
    assert any("additional" in v or "extra" in v for v in res_unknown["violations"])

    # 1.5 Unsupported / Non-existent schema version
    res_unsupported = app.validate_configuration(
        {
            **base_req,
            "schema_version": "99.0-unsupported",
            "candidate": {"count": 2, "label": "test"},
        }
    )
    rejected(res_unsupported, "CONFIG_MISSING")


# ---------------------------------------------------------------------------
# 2. G-M2-MISSING: Missing required configurations and Default-Deny
# ---------------------------------------------------------------------------


def test_g_m2_missing_required_fields_and_default_deny() -> None:
    """G-M2-MISSING: Required field missing and permission default denial."""
    app, p, _s = service()
    base_req = {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "schema_version": "1.0",
    }

    # 2.1 Required field 'label' missing (only 'count' provided)
    res_missing = successful(
        app.validate_configuration(
            {
                **base_req,
                "candidate": {"count": 3},
            }
        )
    )
    assert res_missing["decision"] == "INVALID"
    assert any("required" in v or "label" in v for v in res_missing["violations"])

    # 2.2 Default-Deny when Permission provider explicitly returns DENIED
    p.denied = True
    req = stage_request(p)
    res_deny = app.stage_configuration(req)
    rejected(res_deny, "PERMISSION_DENIED")
    assert res_deny.status == 403


# ---------------------------------------------------------------------------
# 3. G-M2-DISABLED: Consumer zero-calls when module is DISABLED
# ---------------------------------------------------------------------------


def test_g_m2_disabled_module_enforces_zero_underlying_calls() -> None:
    """G-M2-DISABLED: When module switch is DISABLED, runtime dispatch is blocked with zero underlying calls."""
    app, p, _s = service()
    # Configure and activate the configuration version
    configured(app, p)

    # Enable module first to obtain valid runtime packet
    enable_req = state_request()
    successful(app.set_module_state(enable_req))
    packet = successful(app.resolve_runtime_snapshot(runtime()))

    # Dispatch succeeds when ENABLED
    calls: list[object] = []
    successful(
        app.dispatch_for_dev_tests(
            runtime(expected_versions=packet),
            lambda data: calls.append(data) or "SYNTHETIC",
        )
    )
    assert len(calls) == 1

    # Now switch to DISABLED
    disable_req = state_request(desired_state="DISABLED", expected_revision=2)
    successful(app.set_module_state(disable_req))

    # Verify underlying L calls before blocked dispatch
    calls_count_before = len(calls)

    # Calling dispatch on DISABLED module is rejected
    blocked = app.dispatch_for_dev_tests(
        runtime(expected_versions=packet),
        lambda data: calls.append(data) or "SYNTHETIC",
    )
    rejected(blocked, "MODULE_DISABLED")

    # Underlying consumer callback was NEVER invoked (zero calls)
    assert len(calls) == calls_count_before


# ---------------------------------------------------------------------------
# 4. G-M2-DEPENDENCY: Dependency failures never silently simulate success
# ---------------------------------------------------------------------------


def test_g_m2_dependency_failure_does_not_silently_simulate_success() -> None:
    """G-M2-DEPENDENCY: Upstream dependency down, unavailable, or timeout surfaces explicit error, no mock success."""
    app, p, _s = service()

    # 4.1 Dependency fault: unconfirmed evidence surfaces validation failure
    p.permission_fault = {"confirmed": False}
    req = stage_request(p)
    res = app.stage_configuration(req)
    rejected(res, "VALIDATION_FAILED")
    assert res.status == 422

    # 4.2 Upstream dependency explicitly UNAVAILABLE surfaces DEPENDENCY_UNAVAILABLE (503)
    p.permission_fault = {"decision": "UNAVAILABLE"}
    req_unavail = stage_request(p)
    res_unavail = app.stage_configuration(req_unavail)
    rejected(res_unavail, "DEPENDENCY_UNAVAILABLE")
    assert res_unavail.status == 503

    # 4.3 Upstream dependency timeout surfaces TIMEOUT (504, retryable=True)
    p.permission_fault = {}
    p.authorize = lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError())
    req_timeout = stage_request(p)
    res_timeout = app.stage_configuration(req_timeout)
    assert isinstance(res_timeout, Error)
    assert res_timeout.code == "TIMEOUT"
    assert res_timeout.status == 504
    assert res_timeout.retryable is True


# ---------------------------------------------------------------------------
# 5. G-M2-VERSION: Immutable version, CAS concurrency conflict, and audit
# ---------------------------------------------------------------------------


def test_g_m2_version_cas_concurrency_conflict_and_audit() -> None:
    """G-M2-VERSION: Concurrent activations from same prior revision trigger CAS conflict, audits preserve origin key."""
    app, p, s = service()

    req1 = stage_request(p)
    staged = successful(app.stage_configuration(req1))
    receipt = staged["receipt"]

    # Both concurrent operators observe initial revision 1
    # Operator 1 activates with expected_revision=1
    act1 = transition(receipt, expected_revision=1)
    successful(app.activate_configuration(act1))

    # Operator 2 attempts concurrent activation with its originally read expected_revision=1.
    # Because Operator 1 has already bumped revision to 2, Operator 2 encounters CAS REVISION_CONFLICT.
    concurrent_act2 = transition(receipt, expected_revision=1)
    res_conflict = app.activate_configuration(concurrent_act2)
    rejected(res_conflict, "REVISION_CONFLICT")
    assert res_conflict.status == 412

    # Audit events verify target contains original key 'settings'
    assert len(s.audit_events) > 0
    assert any("settings" in e.target for e in s.audit_events)


# ---------------------------------------------------------------------------
# 6. G-M2-RECOVERY: Atomic rollback on failure, CommitUnknown, and C approval
# ---------------------------------------------------------------------------


def test_g_m2_recovery_atomic_rollback_and_c_approval_boundary() -> None:
    """G-M2-RECOVERY: Failed commit rolls back state atomically; approval mode enforced."""
    app, p, s = service()

    # 6.1 Audit failure triggers atomic rollback
    s.fail_audit = True
    req = stage_request(p)
    res = app.stage_configuration(req)
    rejected(res, "AUDIT_UNAVAILABLE")

    # Verify rollback: no version staged, store configs intact
    assert len(s.versions) == 0

    # 6.2 Approval mode UNKNOWN requires C proof
    s.fail_audit = False
    p.mode = "UNKNOWN"
    req_c = stage_request(p)
    res_c = app.stage_configuration(req_c)
    rejected(res_c, "APPROVAL_REQUIRED")

    # 6.3 Commit failure (CommitUnknown) triggers RESULT_UNKNOWN (503) and atomic rollback
    p.mode = "NOT_REQUIRED"
    s.fail_commit = True
    req_commit = stage_request(p)
    res_commit = app.stage_configuration(req_commit)
    rejected(res_commit, "RESULT_UNKNOWN")
    assert res_commit.status == 503
    assert "rollback" in s.calls
    assert len(s.versions) == 0


# ---------------------------------------------------------------------------
# 7. G-M2-CONSUMER: Multi-tenant boundary isolation
# ---------------------------------------------------------------------------


def test_g_m2_consumer_multi_tenant_isolation() -> None:
    """G-M2-CONSUMER: Other tenant cannot read tenant's configuration."""
    app, p, _s = service()

    # Stage and activate for TENANT
    staged = successful(app.stage_configuration(stage_request(p)))
    receipt = staged["receipt"]
    successful(app.activate_configuration(transition(receipt)))

    # Switch identity context to OTHER (different tenant)
    p.context = replaced(p.context, tenant_id=OTHER)

    # Read configuration of TENANT from OTHER context
    res = app.read_configuration(
        {
            **credentials(),
            "module_id": "A",
            "config_key": "settings",
            "config_id": receipt["config_id"],
            "view": "VERSION",
            "version_id": receipt["version_id"],
        }
    )
    # Must conceal or return RESOURCE_NOT_VISIBLE
    rejected(res, "RESOURCE_NOT_VISIBLE")
