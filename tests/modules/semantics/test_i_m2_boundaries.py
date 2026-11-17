"""Module I (semantics) M2 systemic boundary and fault tolerance tests.

Tests verify:
- I-M2-UNKNOWN: Unknown terms/standards/versions never guessed, honest NO_RECORD
- I-M2-AMBIGUITY: Ambiguous terms explicit retain candidates, pending manual review, no auto-pick
- I-M2-VERSION: Version lock, exact match, reject unsupported version without silent substitution
- I-M2-TENANT: Private term isolation, cross-tenant neutral concealment
- I-M2-INPUT: ASCII control chars, empty/whitespace, 1 MiB payload limit, honest compliance draft scope
- I-M2-FAULT: External provider timeout soft degradation (TIMEOUT), network error degradation
- I-M2-CONSUMER: Fail-closed authorization default deny
"""

from typing import Any

from ferx.modules.semantics.service import SemanticsModuleService
from ferx.modules.semantics.types import (
    DomainType,
    ErrorCode,
    FieldDefinition,
    QueryStatus,
    TrustedContext,
)

SYNTHETIC_TENANT = "tenant-smt-prod-001"
FOREIGN_TENANT = "tenant-foreign-999"


def make_context(
    tenant_id: str = SYNTHETIC_TENANT,
    principal_id: str = "user-engineer-01",
    roles: list[str] | None = None,
) -> TrustedContext:
    return TrustedContext(
        tenant_id=tenant_id,
        principal_id=principal_id,
        roles=roles if roles is not None else ["operator"],
        is_platform_admin=False,
    )


def make_service(
    d_available: bool = True,
    g_available: bool = True,
    g_module_enabled: bool = True,
    l_available: bool = True,
    l_configured_tenants: set[str] | None = None,
    d_auth_decision: str = "ALLOW",
    private_terms: dict[tuple[str, str, str, str], dict[str, Any]] | None = None,
    ambiguous_terms: dict[tuple[str, str, str], list[str]] | None = None,
    external_provider: Any = None,
) -> SemanticsModuleService:
    tenants = l_configured_tenants if l_configured_tenants is not None else {SYNTHETIC_TENANT, FOREIGN_TENANT}
    return SemanticsModuleService(
        d_available=d_available,
        g_available=g_available,
        g_module_enabled=g_module_enabled,
        l_available=l_available,
        l_configured_tenants=tenants,
        d_auth_decision=d_auth_decision,
        private_terms=private_terms,
        ambiguous_terms=ambiguous_terms,
        external_provider=external_provider,
    )


# ---------------------------------------------------------------------------
# 1. I-M2-UNKNOWN: Unknown terms/standards never guessed
# ---------------------------------------------------------------------------


def test_i_m2_unknown_term_never_guessed() -> None:
    """I-M2-UNKNOWN: Querying completely unknown term returns NO_RECORD without guessing."""
    service = make_service()
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "completely_invented_sensor_metric_xyz",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None
    assert res.candidates == []
    assert res.pending_manual_review is False


def test_i_m2_unknown_standard_returns_no_record() -> None:
    """I-M2-UNKNOWN: Querying unknown standard name returns NO_RECORD."""
    service = make_service()
    ctx = make_context()

    res, err = service.get_standard_mapping({
        "enterprise_id": SYNTHETIC_TENANT,
        "standard_name": "NON_EXISTENT_STANDARD_999",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.standard is None


# ---------------------------------------------------------------------------
# 2. I-M2-AMBIGUITY: Ambiguous mapping explicitly preserved
# ---------------------------------------------------------------------------


def test_i_m2_ambiguous_term_returns_candidates_and_requires_manual_review() -> None:
    """I-M2-AMBIGUITY: Term with multiple possible mappings returns AMBIGUOUS status."""
    service = make_service()
    ctx = make_context()

    # "paste" in SMT has multiple candidate interpretations: SolderPasteThickness vs FluxPasteViscosity
    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "paste",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.AMBIGUOUS
    assert res.pending_manual_review is True
    assert len(res.candidates) >= 2
    assert "SolderPasteThickness" in res.candidates
    assert "FluxPasteViscosity" in res.candidates

    assert res.translation is not None
    assert res.translation.is_ambiguous is True
    assert res.translation.pending_manual_review is True
    assert res.translation.candidates == res.candidates
    # Crucial: target_term must not arbitrarily pick one!
    assert res.translation.target_term == ""


def test_i_m2_custom_injected_ambiguity() -> None:
    """I-M2-AMBIGUITY: Custom enterprise ambiguous term accurately caught."""
    custom_ambig = {
        ("PCB", "IPC-2581", "trace"): ["SignalTraceWidth", "PowerTraceClearance"],
    }
    service = make_service(ambiguous_terms=custom_ambig)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "trace",
        "domain": DomainType.PCB,
        "target_standard": "IPC-2581",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.AMBIGUOUS
    assert res.candidates == ["SignalTraceWidth", "PowerTraceClearance"]
    assert res.pending_manual_review is True


# ---------------------------------------------------------------------------
# 3. I-M2-VERSION: Version lock, exact match, reject unsupported
# ---------------------------------------------------------------------------


def test_i_m2_version_unsupported_rejected_without_silent_substitution() -> None:
    """I-M2-VERSION: Requesting unsupported standard_version in translate_term fails explicitly."""
    service = make_service()
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": "99.0.0-unsupported-version",
    }, ctx)

    assert res is None
    assert err is not None
    assert err.code == ErrorCode.VALIDATION_FAILED
    assert err.reason == "UNSUPPORTED_STANDARD_VERSION"
    assert err.field == "standard_version"


def test_i_m2_version_exact_match_success() -> None:
    """I-M2-VERSION: Requesting exact supported standard_version succeeds."""
    service = make_service()
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": "0.1.0-example-draft",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.FOUND
    assert res.translation is not None
    assert res.translation.target_term == "PeakReflowTemperature"
    assert res.translation.standard_version == "0.1.0-example-draft"


# ---------------------------------------------------------------------------
# 4. I-M2-TENANT: Private term isolation & neutral concealment
# ---------------------------------------------------------------------------


def test_i_m2_cross_tenant_private_term_neutral_concealment() -> None:
    """I-M2-TENANT: Tenant B querying Tenant A's private term returns NO_RECORD neutrally."""
    priv = {
        (SYNTHETIC_TENANT, "SMT", "IPC-CFX-2591", "proprietary_flux_heat"): {
            "target_term": "ProprietaryFluxTemp",
            "standard_version": "0.1.0-example-draft",
            "confidence_tag": "HIGH",
        }
    }
    service = make_service(private_terms=priv)

    # 1. Tenant A (owner) queries -> FOUND
    ctx_owner = make_context(tenant_id=SYNTHETIC_TENANT)
    res_owner, err_owner = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "proprietary_flux_heat",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx_owner)
    assert err_owner is None
    assert res_owner is not None
    assert res_owner.status == QueryStatus.FOUND

    # 2. Tenant B (foreign) queries -> NO_RECORD (neutral, no leak of existence!)
    ctx_foreign = make_context(tenant_id=FOREIGN_TENANT)
    res_foreign, err_foreign = service.translate_term({
        "enterprise_id": FOREIGN_TENANT,
        "source_term": "proprietary_flux_heat",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx_foreign)
    assert err_foreign is None
    assert res_foreign is not None
    assert res_foreign.status == QueryStatus.NO_RECORD
    assert res_foreign.translation is None


def test_i_m2_tenant_id_tampering_rejected() -> None:
    """I-M2-TENANT: Mismatched enterprise_id vs context.tenant_id denied with PERMISSION_DENIED."""
    service = make_service()
    ctx = make_context(tenant_id=SYNTHETIC_TENANT)

    res, err = service.translate_term({
        "enterprise_id": FOREIGN_TENANT,  # Tampered!
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert res is None
    assert err is not None
    assert err.code == ErrorCode.PERMISSION_DENIED
    assert err.field == "enterprise_id"


# ---------------------------------------------------------------------------
# 5. I-M2-INPUT: Input boundaries & control character screening
# ---------------------------------------------------------------------------


def test_i_m2_control_character_injection_denied() -> None:
    """I-M2-INPUT: Injection of null byte or ASCII control characters rejected."""
    service = make_service()
    ctx = make_context()

    for bad_term in ["reflow\x00temp", "paste\x1bheight", "\x07bell_signal"]:
        res, err = service.translate_term({
            "enterprise_id": SYNTHETIC_TENANT,
            "source_term": bad_term,
            "domain": DomainType.SMT,
            "target_standard": "IPC-CFX-2591",
        }, ctx)
        assert res is None
        assert err is not None
        assert err.code == ErrorCode.VALIDATION_FAILED
        assert err.reason == "SOURCE_TERM_CONTAINS_CONTROL_CHARS"


def test_i_m2_empty_or_whitespace_term_denied() -> None:
    """I-M2-INPUT: Empty string or pure whitespace rejected."""
    service = make_service()
    ctx = make_context()

    for bad_term in ["", "   ", "\t  \r"]:
        res, err = service.translate_term({
            "enterprise_id": SYNTHETIC_TENANT,
            "source_term": bad_term,
            "domain": DomainType.SMT,
            "target_standard": "IPC-CFX-2591",
        }, ctx)
        assert res is None
        assert err is not None
        assert err.code == ErrorCode.VALIDATION_FAILED


def test_i_m2_payload_size_limit_exceeded() -> None:
    """I-M2-INPUT: Payload exceeding 1 MiB rejected with RESOURCE_LIMIT_EXCEEDED."""
    service = make_service()
    ctx = make_context()

    huge_term = "a" * (1024 * 1024 + 100)
    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": huge_term,
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert res is None
    assert err is not None
    assert err.code == ErrorCode.RESOURCE_LIMIT_EXCEEDED
    assert err.reason == "PAYLOAD_EXCEEDS_1MIB"


# ---------------------------------------------------------------------------
# 6. I-M2-FAULT: External provider soft degradation & timeout
# ---------------------------------------------------------------------------


def test_i_m2_external_provider_timeout_soft_degradation() -> None:
    """I-M2-FAULT: External provider TimeoutError gracefully converted to TIMEOUT error envelope."""
    def timeout_provider(*args: Any, **kwargs: Any) -> Any:
        raise TimeoutError("External provider timed out after 3000ms")

    service = make_service(external_provider=timeout_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "any_term_triggering_remote",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert res is None
    assert err is not None
    assert err.code == ErrorCode.TIMEOUT
    assert err.reason == "SEMANTIC_PROVIDER_TIMEOUT"
    assert err.retryable is True


def test_i_m2_external_provider_connection_failure() -> None:
    """I-M2-FAULT: External provider connection error downgraded to DEPENDENCY_UNAVAILABLE."""
    def error_provider(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionResetError("Remote model endpoint connection reset")

    service = make_service(external_provider=error_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "any_term_triggering_remote",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert res is None
    assert err is not None
    assert err.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert "SEMANTIC_PROVIDER_ERROR" in (err.reason or "")
    assert err.retryable is False


def test_i_m2_external_provider_ambiguity_passthrough() -> None:
    """I-M2-FAULT: External provider returning multiple candidates correctly triggers AMBIGUOUS."""
    def multi_candidate_provider(*args: Any, **kwargs: Any) -> tuple[None, list[str]]:
        return None, ["RemoteCandidate1", "RemoteCandidate2"]

    service = make_service(external_provider=multi_candidate_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "novel_term",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.AMBIGUOUS
    assert res.candidates == ["RemoteCandidate1", "RemoteCandidate2"]
    assert res.pending_manual_review is True


# ---------------------------------------------------------------------------
# 7. I-M2-CONSUMER: Bounded consumer & default deny authorization
# ---------------------------------------------------------------------------


def test_i_m2_d_authorization_default_deny() -> None:
    """I-M2-CONSUMER: If D decision is DENY, fail-closed with PERMISSION_DENIED."""
    service = make_service(d_auth_decision="DENY")
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert res is None
    assert err is not None
    assert err.code == ErrorCode.PERMISSION_DENIED


def test_i_m2_compliance_report_honest_draft_scope() -> None:
    """I-M2-INPUT: Compliance validation report honestly labels example and draft scope."""
    service = make_service()
    ctx = make_context()

    res, err = service.validate_semantic_compliance({
        "enterprise_id": SYNTHETIC_TENANT,
        "target_standard": "IPC-CFX-2591",
        "fields_payload": [
            FieldDefinition(field_name="reflow_temp", data_type="float").model_dump()
        ],
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.COMPLETED
    assert res.report.is_example is True
    assert res.report.is_draft is True
    assert "not formal legal or industry certification" in res.report.scope_note


def test_i_m2_provider_version_mismatch_rejected() -> None:
    """I-M2-PROVIDER-VERSION-01: Provider returning mismatched version must not be accepted as FOUND."""
    requested_version = "0.1.0-example-draft"
    mismatched_version = "9.9-synthetic-other-version"

    def mismatched_provider(*args: Any) -> tuple[dict[str, Any], None]:
        return {"target_term": "synthetic_mapping", "standard_version": mismatched_version}, None

    service = make_service(external_provider=mismatched_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": requested_version,
    }, ctx)

    assert err is None
    assert res is not None
    # Must NOT return FOUND with mismatched version!
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


def test_i_m2_provider_version_missing_rejected() -> None:
    """I-M2-PROVIDER-VERSION-01: Provider returning no standard_version field must not claim requested version."""
    requested_version = "0.1.0-example-draft"

    def missing_version_provider(*args: Any) -> tuple[dict[str, Any], None]:
        # Missing standard_version key entirely
        return {"target_term": "synthetic_mapping"}, None

    service = make_service(external_provider=missing_version_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": requested_version,
    }, ctx)

    assert err is None
    assert res is not None
    # Must NOT claim FOUND matching the requested version if provider omitted version!
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


def test_i_m2_provider_version_null_rejected() -> None:
    """I-M2-PROVIDER-VERSION-01: Provider returning standard_version=None must not claim requested version."""
    requested_version = "0.1.0-example-draft"

    def null_version_provider(*args: Any) -> tuple[dict[str, Any], None]:
        return {"target_term": "synthetic_mapping", "standard_version": None}, None

    service = make_service(external_provider=null_version_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": requested_version,
    }, ctx)

    assert err is None
    assert res is not None
    # Must cleanly return NO_RECORD without crashing or returning FOUND
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


def test_i_m2_provider_matching_version_accepted() -> None:
    """I-M2-PROVIDER-VERSION-01: Provider returning matching version is accepted as FOUND."""
    requested_version = "0.1.0-example-draft"

    def matching_version_provider(*args: Any) -> tuple[dict[str, Any], None]:
        return {"target_term": "synthetic_mapping", "standard_version": requested_version}, None

    service = make_service(external_provider=matching_version_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": requested_version,
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.FOUND
    assert res.translation is not None
    assert res.translation.target_term == "synthetic_mapping"
    assert res.translation.standard_version == requested_version


def test_i_m2_provider_exception_sanitized() -> None:
    """I-M2-PROVIDER-ERROR-01: Provider internal exception detail must never leak into public ErrorEnvelope.reason."""
    secret_marker = "SYNTHETIC_INTERNAL_DETAIL_DO_NOT_DISCLOSE"

    def leaking_provider(*args: Any) -> Any:
        raise RuntimeError(secret_marker)

    service = make_service(external_provider=leaking_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert res is None
    assert err is not None
    assert err.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err.reason == "SEMANTIC_PROVIDER_ERROR"
    assert secret_marker not in (err.reason or "")


# --- I-M2-VERSION-02 Regressions: Unattested versions without explicit request ---


def test_i_m2_provider_unspecified_version_missing_rejected() -> None:
    """I-M2-VERSION-02 (CASE1): Provider omits standard_version and caller requested none -> honest NO_RECORD."""
    def provider_without_version(*args: Any) -> Any:
        return {"target_term": "synthetic_mapping"}, None

    service = make_service(external_provider=provider_without_version)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


def test_i_m2_provider_unspecified_version_null_rejected() -> None:
    """I-M2-VERSION-02 (CASE1b): Provider returns standard_version=None and caller requested none -> honest NO_RECORD."""
    def provider_with_null_version(*args: Any) -> Any:
        return {"target_term": "synthetic_mapping", "standard_version": None}, None

    service = make_service(external_provider=provider_with_null_version)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


def test_i_m2_provider_unspecified_version_empty_rejected() -> None:
    """I-M2-VERSION-02 (CASE1c): Provider returns empty standard_version and caller requested none -> honest NO_RECORD."""
    def provider_with_empty_version(*args: Any) -> Any:
        return {"target_term": "synthetic_mapping", "standard_version": ""}, None

    service = make_service(external_provider=provider_with_empty_version)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


def test_i_m2_provider_unspecified_version_valid_string_accepted() -> None:
    """I-M2-VERSION-02: Provider returns valid non-empty standard_version and caller requested none -> accepted with provider version."""
    def provider_with_valid_version(*args: Any) -> Any:
        return {"target_term": "synthetic_mapping", "standard_version": "2.0.0-valid-version"}, None

    service = make_service(external_provider=provider_with_valid_version)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_provider_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.FOUND
    assert res.translation is not None
    assert res.translation.standard_version == "2.0.0-valid-version"
    assert res.translation.target_term == "synthetic_mapping"


def test_i_m2_private_term_unspecified_version_unknown_standard_rejected() -> None:
    """I-M2-VERSION-02: Private term on unknown standard without version and caller requested none -> honest NO_RECORD."""
    ctx = make_context()
    unknown_standard = "UNKNOWN-NONEXISTENT-STANDARD"
    service = make_service(
        private_terms={
            (SYNTHETIC_TENANT, DomainType.SMT.value, unknown_standard, "probe_term"): {
                "target_term": "PrivTarget"
            }
        }
    )

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "probe_term",
        "domain": DomainType.SMT,
        "target_standard": unknown_standard,
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


# ---------------------------------------------------------------------------
# 8. I-M2-UNATTESTED-AMBIG-VERSION-01 & I-M2-INVALID-CONFIDENCE-CONTRACT-01 Tests
# ---------------------------------------------------------------------------


def test_i_m2_unattested_ambiguous_unknown_standard_version_unknown() -> None:
    """I-M2-UNATTESTED-AMBIG-VERSION-01 (Negative/Refusal):
    Unrequested version + unknown non-builtin standard + multi-candidate ambiguous output
    must NOT fabricate '0.1.0-example-draft'; it must honestly return 'UNKNOWN'.
    """
    def multi_candidate_provider(*args: Any) -> tuple[None, list[str]]:
        return None, ["RemoteCandidate1", "RemoteCandidate2"]

    service = make_service(external_provider=multi_candidate_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_probe",
        "domain": DomainType.SMT,
        "target_standard": "SYN-STD",  # Unknown / non-builtin standard
        "standard_version": None,      # Unrequested version
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.AMBIGUOUS
    assert res.translation is not None
    # Must NOT be 0.1.0-example-draft!
    assert res.translation.standard_version == "UNKNOWN"
    assert res.translation.is_ambiguous is True
    assert res.translation.pending_manual_review is True
    assert res.candidates == ["RemoteCandidate1", "RemoteCandidate2"]
    assert res.pending_manual_review is True


def test_i_m2_unattested_ambiguous_registered_terms_unknown_standard() -> None:
    """I-M2-UNATTESTED-AMBIG-VERSION-01:
    Ambiguous terms registered for non-builtin standard without requested version
    honestly report 'UNKNOWN'.
    """
    ctx = make_context()
    service = make_service(
        ambiguous_terms={
            (DomainType.SMT.value, "SYN-STD", "probe"): ["CandA", "CandB"]
        }
    )

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "probe",
        "domain": DomainType.SMT,
        "target_standard": "SYN-STD",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.AMBIGUOUS
    assert res.translation is not None
    assert res.translation.standard_version == "UNKNOWN"
    assert res.candidates == ["CandA", "CandB"]


def test_i_m2_ambiguous_builtin_standard_preserves_attested_version() -> None:
    """I-M2-UNATTESTED-AMBIG-VERSION-01 (Positive counterpart):
    Known built-in standard without requested version legitimately inherits authoritative draft version.
    """
    def multi_candidate_provider(*args: Any) -> tuple[None, list[str]]:
        return None, ["RemoteCandidate1", "RemoteCandidate2"]

    service = make_service(external_provider=multi_candidate_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",  # Known built-in standard
        "standard_version": None,
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.AMBIGUOUS
    assert res.translation is not None
    assert res.translation.standard_version == "0.1.0-example-draft"
    assert res.candidates == ["RemoteCandidate1", "RemoteCandidate2"]


def test_i_m2_ambiguous_explicit_requested_version_preserved() -> None:
    """I-M2-UNATTESTED-AMBIG-VERSION-01 (Positive counterpart):
    Explicitly requested standard_version is preserved in ambiguous translation.
    """
    def multi_candidate_provider(*args: Any) -> tuple[None, list[str]]:
        return None, ["RemoteCandidate1", "RemoteCandidate2"]

    service = make_service(external_provider=multi_candidate_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_probe",
        "domain": DomainType.SMT,
        "target_standard": "SYN-STD",
        "standard_version": "2.5.0-custom",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.AMBIGUOUS
    assert res.translation is not None
    assert res.translation.standard_version == "2.5.0-custom"


def test_i_m2_ambiguous_provider_attested_version_preserved() -> None:
    """I-M2-UNATTESTED-AMBIG-VERSION-01 (Positive counterpart):
    When external provider returns attested version alongside candidates, use provider's attested version.
    """
    def multi_candidate_with_version(*args: Any) -> tuple[dict[str, Any], list[str]]:
        return {"target_term": "synthetic_cand", "standard_version": "3.1.4-attested"}, ["Remote1", "Remote2"]

    service = make_service(external_provider=multi_candidate_with_version)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_probe",
        "domain": DomainType.SMT,
        "target_standard": "SYN-STD",
        "standard_version": None,
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.AMBIGUOUS
    assert res.translation is not None
    assert res.translation.standard_version == "3.1.4-attested"
    assert res.candidates == ["Remote1", "Remote2"]


def test_i_m2_provider_invalid_confidence_tag_degraded_to_low() -> None:
    """I-M2-INVALID-CONFIDENCE-CONTRACT-01 (Negative/Degradation):
    External provider returning illegal confidence_tag (e.g. 'BOGUS') must NOT violate machine contract.
    Must safely degrade to lowest contract-permitted enum 'LOW'.
    """
    def bogus_confidence_provider(*args: Any) -> tuple[dict[str, Any], None]:
        return {
            "target_term": "PeakReflowTemperature",
            "standard_version": "2.0.0-valid",
            "confidence_tag": "BOGUS",
        }, None

    service = make_service(external_provider=bogus_confidence_provider)
    ctx = make_context()

    # Case A: Unspecified version in request; provider supplies valid version but BOGUS confidence
    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": None,
    }, ctx)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.FOUND
    assert res.translation is not None
    assert res.translation.target_term == "PeakReflowTemperature"
    assert res.translation.standard_version == "2.0.0-valid"
    # Safely degraded to contract enum 'LOW'
    assert res.translation.confidence_tag == "LOW"
    assert res.translation.confidence_tag in {"EXAMPLE_RULE", "SYNTHETIC", "HIGH", "LOW"}

    # Case B: Explicitly requested matching version; provider supplies BOGUS confidence
    def bogus_matching_provider(*args: Any) -> tuple[dict[str, Any], None]:
        return {
            "target_term": "PeakReflowTemperature",
            "standard_version": "0.1.0-example-draft",
            "confidence_tag": "BOGUS",
        }, None

    service_b = make_service(external_provider=bogus_matching_provider)
    res_b, err_b = service_b.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": "0.1.0-example-draft",
    }, ctx)

    assert err_b is None
    assert res_b is not None
    assert res_b.status == QueryStatus.FOUND
    assert res_b.translation is not None
    assert res_b.translation.confidence_tag == "LOW"


def test_i_m2_provider_valid_confidence_tags_preserved() -> None:
    """I-M2-INVALID-CONFIDENCE-CONTRACT-01 (Positive counterpart):
    Provider returning legal contract confidence tags preserves them faithfully.
    """
    for legal_tag in ["HIGH", "LOW", "SYNTHETIC", "EXAMPLE_RULE"]:
        def legal_provider(*args: Any, tag: str = legal_tag) -> tuple[dict[str, Any], None]:
            return {
                "target_term": "PeakReflowTemperature",
                "standard_version": "0.1.0-example-draft",
                "confidence_tag": tag,
            }, None

        service = make_service(external_provider=legal_provider)
        ctx = make_context()

        res, err = service.translate_term({
            "enterprise_id": SYNTHETIC_TENANT,
            "source_term": "reflow_temp",
            "domain": DomainType.SMT,
            "target_standard": "IPC-CFX-2591",
            "standard_version": "0.1.0-example-draft",
        }, ctx)

        assert err is None
        assert res is not None
        assert res.translation is not None
        assert res.translation.confidence_tag == legal_tag


def test_i_m2_provider_omitted_confidence_tag_defaults_to_high() -> None:
    """I-M2-INVALID-CONFIDENCE-CONTRACT-01 (Positive counterpart):
    Provider omitting confidence_tag key defaults cleanly to valid contract enum 'HIGH'.
    """
    def no_confidence_provider(*args: Any) -> tuple[dict[str, Any], None]:
        return {
            "target_term": "PeakReflowTemperature",
            "standard_version": "0.1.0-example-draft",
        }, None

    service = make_service(external_provider=no_confidence_provider)
    ctx = make_context()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
        "standard_version": "0.1.0-example-draft",
    }, ctx)

    assert err is None
    assert res is not None
    assert res.translation is not None
    assert res.translation.confidence_tag == "HIGH"



