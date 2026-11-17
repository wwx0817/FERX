"""Tests for Module I (semantics) complete M1 application services and acceptance cases.

Phase P1 / Milestone M1:
- I-M1-BOUNDARY: Term translation (is_example=True), unknown term NO_RECORD (honest empty),
  standard mapping (is_draft=True), semantic compliance reporting (scope_note, rule_version)
- I-M1-DENIAL: Tenant tampering (PERMISSION_DENIED), private term concealment (RESOURCE_NOT_VISIBLE),
  unsupported standard (STANDARD_NOT_SUPPORTED), empty fields (EMPTY_NOT_ALLOWED), D default-deny
"""

from datetime import UTC, datetime
from typing import Any

from ferx.modules.semantics.models import (
    StandardDefinitionRecord,
    TermMappingRecord,
)
from ferx.modules.semantics.service import SemanticsModuleService
from ferx.modules.semantics.types import (
    DomainType,
    ErrorCode,
    IssueSeverity,
    QueryStatus,
    TrustedContext,
)

SYNTHETIC_TENANT = "tenant-synthetic-i"
FOREIGN_TENANT = "tenant-foreign-i"
TEST_CLOCK = datetime(2026, 10, 6, 12, 0, 0, tzinfo=UTC)


class InMemorySemanticsRepository:
    """In-memory test implementation of SemanticsRepositoryPort."""

    def __init__(self) -> None:
        self.terms: list[TermMappingRecord] = []
        self.standards: dict[tuple[str, str | None], StandardDefinitionRecord] = {}

    def get_term_translation(
        self, tenant_id: str | None, domain: str, target_standard: str, source_term: str
    ) -> TermMappingRecord | None:
        for t in self.terms:
            if (
                t.domain == domain
                and t.target_standard == target_standard
                and t.source_term == source_term
                and (t.tenant_id == tenant_id or t.tenant_id is None)
            ):
                return t
        return None

    def get_standard_definition(
        self, standard_name: str, version: str | None
    ) -> StandardDefinitionRecord | None:
        for (s_name, s_ver), record in self.standards.items():
            if s_name == standard_name and (version is None or s_ver == version):
                return record
        return None

    def list_supported_standards(
        self, domain: str | None
    ) -> list[StandardDefinitionRecord]:
        if domain is None:
            return list(self.standards.values())
        return [s for s in self.standards.values() if s.domain == domain]

    def save_term_mapping(self, record: TermMappingRecord) -> None:
        self.terms.append(record)

    def save_standard_definition(self, record: StandardDefinitionRecord) -> None:
        self.standards[(record.standard_name, record.version)] = record


def make_context(
    tenant_id: str = SYNTHETIC_TENANT,
    principal_id: str = "user-i-001",
    roles: list[str] | None = None,
    is_platform_admin: bool = False,
    platform_scope_ref: str | None = None,
) -> TrustedContext:
    return TrustedContext(
        tenant_id=tenant_id,
        principal_id=principal_id,
        roles=roles or ["engineer"],
        is_platform_admin=is_platform_admin,
        platform_scope_ref=platform_scope_ref,
    )


def make_service(**kwargs: Any) -> SemanticsModuleService:
    defaults: dict[str, Any] = {
        "d_available": True,
        "g_available": True,
        "g_module_enabled": True,
        "l_available": True,
        "l_configured_tenants": {SYNTHETIC_TENANT, FOREIGN_TENANT},
        "d_auth_decision": "ALLOW",
        "clock_now": TEST_CLOCK,
    }
    defaults.update(kwargs)
    return SemanticsModuleService(**defaults)


# ---------------------------------------------------------------------------
# I-M1-BOUNDARY: Boundary & Success Cases
# ---------------------------------------------------------------------------


def test_i_m1_translate_term_known() -> None:
    """I-M1-BOUNDARY: Known term translation returns FOUND with is_example=True."""
    context = make_context()
    service = make_service()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, context)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.FOUND
    assert res.translation is not None
    assert res.translation.source_term == "reflow_temp"
    assert res.translation.target_term == "PeakReflowTemperature"
    assert res.translation.target_standard == "IPC-CFX-2591"
    assert res.translation.standard_version == "0.1.0-example-draft"
    assert res.translation.is_example is True


def test_i_m1_translate_term_unknown_returns_no_record() -> None:
    """I-M1-BOUNDARY: Unknown term returns NO_RECORD with translation=None (no hallucination)."""
    context = make_context()
    service = make_service()

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "unknown_sensor_voltage_xyz",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, context)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


def test_i_m1_get_standard_mapping_found() -> None:
    """I-M1-BOUNDARY: get_standard_mapping returns standard definition with is_draft=True."""
    context = make_context()
    service = make_service()

    res, err = service.get_standard_mapping({
        "enterprise_id": SYNTHETIC_TENANT,
        "standard_name": "IPC-CFX-2591",
    }, context)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.FOUND
    assert res.standard is not None
    assert res.standard.standard_name == "IPC-CFX-2591"
    assert res.standard.is_draft is True
    assert len(res.standard.mapping_entries) >= 3


def test_i_m1_get_standard_mapping_unknown_returns_no_record() -> None:
    """I-M1-BOUNDARY: Unknown standard returns NO_RECORD."""
    context = make_context()
    service = make_service()

    res, err = service.get_standard_mapping({
        "enterprise_id": SYNTHETIC_TENANT,
        "standard_name": "NON-EXISTENT-STANDARD-9999",
    }, context)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.standard is None


def test_i_m1_validate_semantic_compliance_completed() -> None:
    """I-M1-BOUNDARY: validate_semantic_compliance returns report with draft and example flags."""
    context = make_context()
    service = make_service()

    fields_payload = [
        {"field_name": "reflow_temp", "data_type": "float", "description": "Temperature in C"},
        {"field_name": "custom_temp", "data_type": "float", "description": "Custom parameter"},
    ]

    res, err = service.validate_semantic_compliance({
        "enterprise_id": SYNTHETIC_TENANT,
        "target_standard": "IPC-CFX-2591",
        "fields_payload": fields_payload,
    }, context)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.COMPLETED
    assert res.report is not None
    assert res.report.target_standard == "IPC-CFX-2591"
    assert res.report.is_example is True
    assert res.report.is_draft is True
    assert res.report.rule_version == "0.1.0-example-draft"
    assert "Research prototype" in res.report.scope_note
    assert res.report.total_checked == 2
    # custom_temp should be flagged with a warning
    assert len(res.report.issues) == 1
    assert res.report.issues[0].field_name == "custom_temp"
    assert res.report.issues[0].severity == IssueSeverity.WARNING


def test_i_m1_list_supported_standards() -> None:
    """I-M1-BOUNDARY: list_supported_standards returns supported example standards."""
    context = make_context()
    service = make_service()

    # 1. Unfiltered query
    res, err = service.list_supported_standards({
        "enterprise_id": SYNTHETIC_TENANT,
    }, context)
    assert err is None
    assert res is not None
    assert len(res.standards) >= 3
    assert all(s.is_example is True for s in res.standards)

    # 2. Filtered by domain SMT
    res_smt, err_smt = service.list_supported_standards({
        "enterprise_id": SYNTHETIC_TENANT,
        "domain": DomainType.SMT,
    }, context)
    assert err_smt is None
    assert res_smt is not None
    assert len(res_smt.standards) == 1
    assert res_smt.standards[0].standard_name == "IPC-CFX-2591"


def test_i_m1_repository_integration() -> None:
    """I-M1-BOUNDARY: Custom repository term and standard definition queries."""
    repo = InMemorySemanticsRepository()
    context = make_context()
    service = make_service(repository=repo)

    # Save custom term in repo
    repo.save_term_mapping(
        TermMappingRecord(
            id="term-01",
            tenant_id=SYNTHETIC_TENANT,
            source_term="custom_viscosity",
            target_term="PasteViscosityCentipoise",
            domain="SMT",
            target_standard="IPC-CFX-2591",
            standard_version="0.1.0-example-draft",
            confidence_tag="MEDIUM",
            is_example=True,
        )
    )

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "custom_viscosity",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, context)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.FOUND
    assert res.translation is not None
    assert res.translation.target_term == "PasteViscosityCentipoise"


# ---------------------------------------------------------------------------
# I-M1-DENIAL: Multi-Tenant Concealment, D Authorization & Input Denial
# ---------------------------------------------------------------------------


def test_i_m1_tenant_tampering_denied() -> None:
    """I-M1-DENIAL: Client tampering with enterprise_id in payload is rejected with PERMISSION_DENIED."""
    context = make_context(tenant_id=SYNTHETIC_TENANT)
    service = make_service()

    _, err = service.translate_term({
        "enterprise_id": FOREIGN_TENANT,  # Tampered!
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, context)

    assert err is not None
    assert err.code == ErrorCode.PERMISSION_DENIED
    assert err.field == "enterprise_id"


def test_i_m1_cross_tenant_private_term_concealed() -> None:
    """I-M1-DENIAL: Querying another tenant's private term returns NO_RECORD (zero-oracle concealment)."""
    context = make_context(tenant_id=SYNTHETIC_TENANT)
    service = make_service(
        private_terms={
            (FOREIGN_TENANT, DomainType.SMT, "IPC-CFX-2591", "proprietary_flux_code"): {
                "target_term": "ForeignFluxClassification",
            }
        }
    )

    res, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "proprietary_flux_code",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, context)

    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.translation is None


def test_i_m1_validate_compliance_unsupported_standard() -> None:
    """I-M1-DENIAL: Unsupported standard returns VALIDATION_FAILED(STANDARD_NOT_SUPPORTED)."""
    context = make_context()
    service = make_service()

    _, err = service.validate_semantic_compliance({
        "enterprise_id": SYNTHETIC_TENANT,
        "target_standard": "UNSUPPORTED_STANDARD_V99",
        "fields_payload": [{"field_name": "test_f", "data_type": "string"}],
    }, context)

    assert err is not None
    assert err.code == ErrorCode.VALIDATION_FAILED
    assert err.reason == "STANDARD_NOT_SUPPORTED"
    assert err.field == "target_standard"


def test_i_m1_validate_compliance_empty_fields_payload() -> None:
    """I-M1-DENIAL: Empty fields_payload returns VALIDATION_FAILED(EMPTY_NOT_ALLOWED)."""
    context = make_context()
    service = make_service()

    # Empty list
    _, err_empty = service.validate_semantic_compliance({
        "enterprise_id": SYNTHETIC_TENANT,
        "target_standard": "IPC-CFX-2591",
        "fields_payload": [],
    }, context)
    assert err_empty is not None
    assert err_empty.code == ErrorCode.VALIDATION_FAILED
    assert err_empty.reason == "EMPTY_NOT_ALLOWED"
    assert err_empty.field == "fields_payload"


def test_i_m1_source_term_control_characters_denied() -> None:
    """I-M1-DENIAL: Source term containing control characters is rejected with VALIDATION_FAILED."""
    context = make_context()
    service = make_service()

    _, err = service.translate_term({
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "bad_term\x00with_null",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }, context)

    assert err is not None
    assert err.code == ErrorCode.VALIDATION_FAILED
    assert err.reason == "SOURCE_TERM_CONTAINS_CONTROL_CHARS"
    assert err.field == "source_term"


def test_i_m1_d_authorization_default_deny() -> None:
    """I-M1-DENIAL: D authorization default-deny (None -> UNAVAILABLE, DENY -> PERMISSION_DENIED)."""
    context = make_context()
    base_payload = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "reflow_temp",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }

    # 1. d_auth_decision is None -> DEPENDENCY_UNAVAILABLE
    srv_none = make_service(d_auth_decision=None)
    _, err_none = srv_none.translate_term(base_payload, context)
    assert err_none is not None
    assert err_none.code == ErrorCode.DEPENDENCY_UNAVAILABLE

    # 2. d_auth_decision is "DENY" -> PERMISSION_DENIED
    srv_deny = make_service(d_auth_decision="DENY")
    _, err_deny = srv_deny.translate_term(base_payload, context)
    assert err_deny is not None
    assert err_deny.code == ErrorCode.PERMISSION_DENIED


def test_i_m1_r1_01_tenant_oracle_and_foreign_shadow() -> None:
    """I-M1-R1-01: Foreign private entries do not leak existence oracle or shadow own terms."""
    ctx = make_context()
    request = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_term": "synthetic_private_probe",
        "domain": DomainType.SMT,
        "target_standard": "IPC-CFX-2591",
    }
    absent = make_service().translate_term(request, ctx)
    foreign = make_service(
        private_terms={(FOREIGN_TENANT, DomainType.SMT, "IPC-CFX-2591", "synthetic_private_probe"): {"target_term": "PrivateForeign"}}
    ).translate_term(request, ctx)
    own = make_service(
        private_terms={(SYNTHETIC_TENANT, DomainType.SMT, "IPC-CFX-2591", "synthetic_private_probe"): {"target_term": "PrivateOwn"}}
    ).translate_term(request, ctx)
    both = make_service(
        private_terms={
            (SYNTHETIC_TENANT, DomainType.SMT, "IPC-CFX-2591", "synthetic_private_probe"): {"target_term": "PrivateOwn"},
            (FOREIGN_TENANT, DomainType.SMT, "IPC-CFX-2591", "synthetic_private_probe"): {"target_term": "PrivateForeign"},
        }
    ).translate_term(request, ctx)

    # absent == foreign (no oracle)
    assert absent[0] is not None and foreign[0] is not None
    assert absent[0].status == foreign[0].status == QueryStatus.NO_RECORD

    # own == both (no shadow)
    assert own[0] is not None and both[0] is not None
    assert own[0].status == both[0].status == QueryStatus.FOUND
    assert own[0].translation is not None and both[0].translation is not None
    assert own[0].translation.target_term == both[0].translation.target_term == "PrivateOwn"


def test_i_m1_r1_02_explicit_unsupported_version() -> None:
    """I-M1-R1-02: Explicit unsupported version returns NO_RECORD, not silent version substitution."""
    ctx = make_context()
    res, err = make_service().get_standard_mapping({
        "enterprise_id": SYNTHETIC_TENANT,
        "standard_name": "IPC-CFX-2591",
        "version": "999.0-synthetic",
    }, ctx)
    assert err is None
    assert res is not None
    assert res.status == QueryStatus.NO_RECORD
    assert res.standard is None

