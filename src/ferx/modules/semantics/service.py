"""Module I (semantics) service layer and 7-step evaluation pipeline.

Phase P1 / Milestone M1:
- translate_term: example term translation, multi-tenant concealment, NO_RECORD on unknown
- get_standard_mapping: draft standard mapping definition retrieval
- validate_semantic_compliance: strict fields_payload validation, STANDARD_NOT_SUPPORTED error,
  explicit is_example=True / is_draft=True / scope_note compliance reporting
- list_supported_standards: supported example standards listing with domain filter
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from ferx.modules.semantics.repository import (
    SemanticsRepositoryPort,
    TransactionPort,
)
from ferx.modules.semantics.types import (
    ComplianceIssue,
    ComplianceReport,
    ErrorCode,
    ErrorEnvelope,
    GetStandardMappingInput,
    GetStandardMappingOutput,
    IssueSeverity,
    ListSupportedStandardsInput,
    ListSupportedStandardsOutput,
    MappingEntry,
    QueryStatus,
    StandardInfo,
    StandardMapping,
    TermTranslation,
    TranslateTermInput,
    TranslateTermOutput,
    TrustedContext,
    ValidateSemanticComplianceInput,
    ValidateSemanticComplianceOutput,
    make_error_envelope,
)
from ferx.modules.semantics.validation import (
    validate_fields_payload,
    validate_payload_size,
    validate_source_term,
)

# Built-in research example standards
BUILTIN_STANDARDS: dict[str, dict[str, Any]] = {
    "IPC-CFX-2591": {
        "standard_name": "IPC-CFX-2591",
        "version": "0.1.0-example-draft",
        "domain": "SMT",
        "is_draft": True,
        "mapping_entries": [
            {
                "field_name": "reflow_temp",
                "standard_term": "PeakReflowTemperature",
                "data_type": "float",
                "description": "Peak reflow zone temperature in Celsius",
            },
            {
                "field_name": "solder_paste_height",
                "standard_term": "SolderPasteThickness",
                "data_type": "float",
                "description": "Measured solder paste deposit height in microns",
            },
            {
                "field_name": "pick_and_place_x",
                "standard_term": "ComponentPositionX",
                "data_type": "float",
                "description": "Component placement X coordinate in mm",
            },
        ],
    },
    "SEMI-E142": {
        "standard_name": "SEMI-E142",
        "version": "0.1.0-example-draft",
        "domain": "SEMICONDUCTOR",
        "is_draft": True,
        "mapping_entries": [
            {
                "field_name": "wafer_id",
                "standard_term": "SubstrateIdentifier",
                "data_type": "string",
                "description": "Unique substrate or wafer identifier",
            },
            {
                "field_name": "die_x",
                "standard_term": "DieCoordinateX",
                "data_type": "integer",
                "description": "Die grid column index on wafer map",
            },
        ],
    },
    "IPC-2581": {
        "standard_name": "IPC-2581",
        "version": "0.1.0-example-draft",
        "domain": "PCB",
        "is_draft": True,
        "mapping_entries": [
            {
                "field_name": "layer_count",
                "standard_term": "TotalLayerCount",
                "data_type": "integer",
                "description": "Total copper layer count of PCB stackup",
            },
            {
                "field_name": "copper_weight",
                "standard_term": "BaseCopperWeight",
                "data_type": "float",
                "description": "Outer layer copper weight in oz",
            },
        ],
    },
}

# Built-in public example term dictionary
BUILTIN_TERMS: dict[tuple[str, str, str], dict[str, Any]] = {
    ("SMT", "IPC-CFX-2591", "reflow_temp"): {
        "target_term": "PeakReflowTemperature",
        "standard_version": "0.1.0-example-draft",
        "confidence_tag": "HIGH",
    },
    ("SMT", "IPC-CFX-2591", "solder_paste_height"): {
        "target_term": "SolderPasteThickness",
        "standard_version": "0.1.0-example-draft",
        "confidence_tag": "HIGH",
    },
    ("SMT", "IPC-CFX-2591", "pick_and_place_x"): {
        "target_term": "ComponentPositionX",
        "standard_version": "0.1.0-example-draft",
        "confidence_tag": "HIGH",
    },
    ("SEMICONDUCTOR", "SEMI-E142", "wafer_id"): {
        "target_term": "SubstrateIdentifier",
        "standard_version": "0.1.0-example-draft",
        "confidence_tag": "HIGH",
    },
    ("SEMICONDUCTOR", "SEMI-E142", "die_x"): {
        "target_term": "DieCoordinateX",
        "standard_version": "0.1.0-example-draft",
        "confidence_tag": "HIGH",
    },
    ("PCB", "IPC-2581", "layer_count"): {
        "target_term": "TotalLayerCount",
        "standard_version": "0.1.0-example-draft",
        "confidence_tag": "HIGH",
    },
}

# Built-in public ambiguous term dictionary (domain, standard, term) -> candidates
BUILTIN_AMBIGUOUS_TERMS: dict[tuple[str, str, str], list[str]] = {
    ("SMT", "IPC-CFX-2591", "paste"): ["SolderPasteThickness", "FluxPasteViscosity"],
    ("PCB", "IPC-2581", "via"): ["ThroughHoleVia", "BlindBuriedVia"],
    ("SEMICONDUCTOR", "SEMI-E142", "probe"): ["WaferProbeCard", "ElectricalTestPin"],
}

# Legal confidence tags permitted by contracts/I/contract.json
VALID_CONFIDENCE_TAGS: frozenset[str] = frozenset(
    {"EXAMPLE_RULE", "SYNTHETIC", "HIGH", "LOW"}
)


class SemanticsModuleService:
    """Core service for Module I operations following the canonical 7-step evaluation order."""

    def __init__(
        self,
        d_available: bool = False,
        g_available: bool = False,
        g_module_enabled: bool = False,
        l_available: bool = False,
        l_configured_tenants: set[str] | None = None,
        d_auth_decision: str | None = None,  # Explicit ALLOW required
        d_decision_callback: Callable[[TrustedContext, str, str], str] | None = None,
        private_terms: dict[tuple[str, str, str, str], dict[str, Any]] | None = None,
        # (tenant_id, domain, standard, term) -> data
        ambiguous_terms: dict[tuple[str, str, str], list[str]] | None = None,
        external_provider: (
            Callable[
                [str, str, str, str | None],
                tuple[dict[str, Any] | None, list[str] | None],
            ]
            | None
        ) = None,
        repository: SemanticsRepositoryPort | None = None,
        transaction: TransactionPort | None = None,
        clock_now: datetime | None = None,
    ) -> None:
        self.d_available = d_available
        self.g_available = g_available
        self.g_module_enabled = g_module_enabled
        self.l_available = l_available
        self.l_configured_tenants = (
            l_configured_tenants if l_configured_tenants is not None else set()
        )
        self.d_auth_decision = d_auth_decision
        self.d_decision_callback = d_decision_callback
        self.private_terms = private_terms or {}
        self.ambiguous_terms = ambiguous_terms or {}
        self.external_provider = external_provider
        self.repository = repository
        self.transaction = transaction
        self.clock_now = clock_now or datetime.now(UTC)

    @staticmethod
    def _normalize_confidence_tag(raw_tag: Any, default: str = "HIGH") -> str:
        """I-M2-INVALID-CONFIDENCE-CONTRACT-01: Ensure confidence_tag strictly satisfies contract enum.

        If provider returns an illegal or unrecognized confidence tag, safely degrade to lowest
        contract-permitted enum 'LOW' to prevent machine contract violations while preserving availability.
        """
        if raw_tag in VALID_CONFIDENCE_TAGS:
            return str(raw_tag)
        if raw_tag is None:
            return default if default in VALID_CONFIDENCE_TAGS else "LOW"
        return "LOW"

    def _resolve_ambiguous_standard_version(
        self,
        inp_target_standard: str,
        inp_standard_version: str | None,
        attested_version: str | None = None,
    ) -> str:
        """I-M2-UNATTESTED-AMBIG-VERSION-01: Resolve standard_version for ambiguous outputs.

        When standard_version is not requested, unknown/non-builtin standards must NOT silently
        report a fabricated '0.1.0-example-draft'; they must honestly declare 'UNKNOWN'.
        Known builtin standards with authoritative evidence keep their known version.
        """
        if inp_standard_version is not None:
            return inp_standard_version
        if inp_target_standard in BUILTIN_STANDARDS:
            return str(BUILTIN_STANDARDS[inp_target_standard]["version"])
        if self.repository is not None:
            db_std = self.repository.get_standard_definition(inp_target_standard, None)
            if db_std is not None and db_std.version:
                return str(db_std.version)
        if attested_version and isinstance(attested_version, str) and attested_version.strip():
            return attested_version.strip()
        return "UNKNOWN"

    def _generate_trace_id(self) -> str:
        return f"trace-{uuid.uuid4()}"

    def _check_system_prerequisites(
        self,
        enterprise_id: str,
        context: TrustedContext | None,
        trace_id: str,
    ) -> ErrorEnvelope | None:
        """Evaluate Steps 2-4: Context & Tenant, Module G switch, Instance L config."""
        if context is None:
            return make_error_envelope(
                code=ErrorCode.UNAUTHENTICATED,
                trace_id=trace_id,
            )
        if not self.d_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="D",
                trace_id=trace_id,
            )
        if enterprise_id != context.tenant_id:
            return make_error_envelope(
                code=ErrorCode.PERMISSION_DENIED,
                field="enterprise_id",
                trace_id=trace_id,
            )

        if not self.g_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="G",
                trace_id=trace_id,
            )
        if not self.g_module_enabled:
            return make_error_envelope(
                code=ErrorCode.MODULE_DISABLED,
                dependency="G",
                trace_id=trace_id,
            )

        if not self.l_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="L",
                trace_id=trace_id,
            )
        if context.tenant_id not in self.l_configured_tenants:
            return make_error_envelope(
                code=ErrorCode.CONFIG_MISSING,
                dependency="L",
                trace_id=trace_id,
            )

        return None

    def _check_d_authorization(
        self,
        context: TrustedContext,
        action: str,
        resource: str,
        trace_id: str,
    ) -> ErrorEnvelope | None:
        """Evaluate Step 6 D authorization with strict default-deny."""
        if not self.d_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="D",
                trace_id=trace_id,
            )

        decision: str | None = None
        if self.d_decision_callback is not None:
            try:
                decision = self.d_decision_callback(context, action, resource)
            except Exception:  # noqa: BLE001
                return make_error_envelope(
                    code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                    dependency="D",
                    trace_id=trace_id,
                )
        else:
            decision = self.d_auth_decision

        if decision == "ALLOW":
            return None
        if decision == "DENY":
            return make_error_envelope(
                code=ErrorCode.PERMISSION_DENIED,
                trace_id=trace_id,
            )

        return make_error_envelope(
            code=ErrorCode.DEPENDENCY_UNAVAILABLE,
            dependency="D",
            trace_id=trace_id,
        )

    # ---------------------------------------------------------------------------
    # Operation 1: translate_term
    # ---------------------------------------------------------------------------

    def translate_term(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[TranslateTermOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        # Step 1: Input size & validation
        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        if not isinstance(raw_data, dict):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="INVALID_INPUT_TYPE",
                trace_id=trace_id,
            )

        valid_term, clean_term, term_err = validate_source_term(raw_data.get("source_term"), trace_id)
        if not valid_term and term_err:
            return None, term_err

        try:
            inp = TranslateTermInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        # Steps 2-4: Prerequisites
        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        # Step 6: D Authorization
        auth_err = self._check_d_authorization(
            context, "i.term.translate", inp.source_term, trace_id
        )
        if auth_err:
            return None, auth_err

        # M2-I-VERSION: Strict version validation if standard_version is supplied
        if inp.standard_version is not None:
            known_standard_versions: set[str] = set()
            if inp.target_standard in BUILTIN_STANDARDS:
                known_standard_versions.add(
                    BUILTIN_STANDARDS[inp.target_standard]["version"]
                )
            if self.repository is not None:
                db_std = self.repository.get_standard_definition(
                    inp.target_standard, inp.standard_version
                )
                if db_std is not None:
                    known_standard_versions.add(db_std.version)
            if known_standard_versions and inp.standard_version not in known_standard_versions:
                return None, make_error_envelope(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="UNSUPPORTED_STANDARD_VERSION",
                    field="standard_version",
                    trace_id=trace_id,
                )

        # M2-I-AMBIGUITY: Detect ambiguous terms and retain ambiguity without guessing
        ambig_key = (inp.domain.value, inp.target_standard, clean_term)
        candidates = self.ambiguous_terms.get(ambig_key) or BUILTIN_AMBIGUOUS_TERMS.get(
            ambig_key
        )
        if candidates:
            ambig_ver = self._resolve_ambiguous_standard_version(
                inp.target_standard, inp.standard_version
            )
            return (
                TranslateTermOutput(
                    status=QueryStatus.AMBIGUOUS,
                    translation=TermTranslation(
                        source_term=clean_term,
                        target_term="",
                        target_standard=inp.target_standard,
                        standard_version=ambig_ver,
                        confidence_tag="LOW",
                        is_example=True,
                        is_ambiguous=True,
                        candidates=list(candidates),
                        pending_manual_review=True,
                    ),
                    candidates=list(candidates),
                    pending_manual_review=True,
                ),
                None,
            )

        # M2-I-FAULT: External provider query with soft degradation
        if self.external_provider is not None:
            try:
                ext_term, ext_candidates = self.external_provider(
                    inp.domain.value,
                    inp.target_standard,
                    clean_term,
                    inp.standard_version,
                )
                # M2-I-FAULT-OBS-01: When ext_candidates has > 1 items, preserve AMBIGUOUS;
                # when ext_candidates has == 1 item, intentional design relies on ext_term as authoritative.
                if ext_candidates and len(ext_candidates) > 1:
                    prov_ver = (
                        ext_term.get("standard_version")
                        if isinstance(ext_term, dict)
                        else None
                    )
                    ambig_ver = self._resolve_ambiguous_standard_version(
                        inp.target_standard, inp.standard_version, prov_ver
                    )
                    return (
                        TranslateTermOutput(
                            status=QueryStatus.AMBIGUOUS,
                            translation=TermTranslation(
                                source_term=clean_term,
                                target_term="",
                                target_standard=inp.target_standard,
                                standard_version=ambig_ver,
                                confidence_tag="LOW",
                                is_example=True,
                                is_ambiguous=True,
                                candidates=list(ext_candidates),
                                pending_manual_review=True,
                            ),
                            candidates=list(ext_candidates),
                            pending_manual_review=True,
                        ),
                        None,
                    )
                if ext_term is not None and isinstance(ext_term, dict) and "target_term" in ext_term:
                    ret_version = ext_term.get("standard_version")
                    # M2-I-VERSION: Provider version validation (I-M2-PROVIDER-VERSION-01 & I-M2-VERSION-02)
                    if inp.standard_version is not None:
                        # 1. When standard_version is explicitly requested: provider MUST provide matching standard_version
                        if ret_version is None or ret_version != inp.standard_version:
                            ext_term = None
                    else:
                        # 2. When standard_version is NOT requested: provider MUST provide a valid, non-empty string version;
                        # unattested (missing/null/empty/non-str) version from external provider must NOT be attributed to a default version!
                        if ret_version is None or not isinstance(ret_version, str) or not ret_version.strip():
                            ext_term = None
                else:
                    ext_term = None

                if ext_term is not None:
                    assert isinstance(ret_version, str)
                    final_version: str = ret_version
                    conf_tag = self._normalize_confidence_tag(
                        ext_term.get("confidence_tag")
                    )
                    return (
                        TranslateTermOutput(
                            status=QueryStatus.FOUND,
                            translation=TermTranslation(
                                source_term=clean_term,
                                target_term=ext_term["target_term"],
                                target_standard=inp.target_standard,
                                standard_version=final_version,
                                confidence_tag=conf_tag,
                                is_example=True,
                                is_ambiguous=False,
                                candidates=[],
                                pending_manual_review=False,
                            ),
                            candidates=[],
                            pending_manual_review=False,
                        ),
                        None,
                    )
            except TimeoutError:
                return None, make_error_envelope(
                    code=ErrorCode.TIMEOUT,
                    reason="SEMANTIC_PROVIDER_TIMEOUT",
                    dependency="EXTERNAL_SEMANTICS_PROVIDER",
                    trace_id=trace_id,
                    retryable=True,
                )
            except Exception:  # noqa: BLE001
                return None, make_error_envelope(
                    code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                    reason="SEMANTIC_PROVIDER_ERROR",
                    dependency="EXTERNAL_SEMANTICS_PROVIDER",
                    trace_id=trace_id,
                    retryable=False,
                )

        # Step 7: Resolution in repository, private dictionary, or builtin dictionary
        term_data: dict[str, Any] | None = None

        if self.repository is not None:
            db_term = self.repository.get_term_translation(
                tenant_id=context.tenant_id,
                domain=inp.domain.value,
                target_standard=inp.target_standard,
                source_term=clean_term,
            )
            if db_term is not None and (
                inp.standard_version is None
                or db_term.standard_version == inp.standard_version
            ):
                term_data = {
                    "target_term": db_term.target_term,
                    "standard_version": db_term.standard_version,
                    "confidence_tag": db_term.confidence_tag,
                }

        if term_data is None:
            # Check tenant-private terms in memory
            priv_key = (
                context.tenant_id,
                inp.domain.value,
                inp.target_standard,
                clean_term,
            )
            if priv_key in self.private_terms:
                cand_priv = self.private_terms[priv_key]
                priv_version = cand_priv.get("standard_version")
                # When standard_version is requested: must match.
                # When not requested: private term must have an attestable version, or inherit from known builtin standard.
                if inp.standard_version is not None:
                    if priv_version == inp.standard_version:
                        term_data = cand_priv
                else:
                    if priv_version and isinstance(priv_version, str) and priv_version.strip():
                        term_data = cand_priv
                    elif inp.target_standard in BUILTIN_STANDARDS:
                        # Legitimate builtin standard version inheritance (preserves M1 baseline test_i_m1_r1_01)
                        term_data = dict(cand_priv)
                        term_data["standard_version"] = BUILTIN_STANDARDS[inp.target_standard]["version"]

        if term_data is None:
            # Check public built-in dictionary
            pub_key = (inp.domain.value, inp.target_standard, clean_term)
            if pub_key in BUILTIN_TERMS:
                cand_pub = BUILTIN_TERMS[pub_key]
                if (
                    inp.standard_version is None
                    or cand_pub.get("standard_version") == inp.standard_version
                ):
                    term_data = cand_pub

        if term_data is None:
            # UNKNOWN term -> return NO_RECORD (honest empty, never fake translation!)
            return (
                TranslateTermOutput(
                    status=QueryStatus.NO_RECORD,
                    translation=None,
                    candidates=[],
                    pending_manual_review=False,
                ),
                None,
            )

        return (
            TranslateTermOutput(
                status=QueryStatus.FOUND,
                translation=TermTranslation(
                    source_term=clean_term,
                    target_term=term_data["target_term"],
                    target_standard=inp.target_standard,
                    standard_version=term_data["standard_version"],
                    confidence_tag=self._normalize_confidence_tag(
                        term_data.get("confidence_tag")
                    ),
                    is_example=True,
                    is_ambiguous=False,
                    candidates=[],
                    pending_manual_review=False,
                ),
                candidates=[],
                pending_manual_review=False,
            ),
            None,
        )

    # ---------------------------------------------------------------------------
    # Operation 2: get_standard_mapping
    # ---------------------------------------------------------------------------

    def get_standard_mapping(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[GetStandardMappingOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        try:
            inp = GetStandardMappingInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        auth_err = self._check_d_authorization(context, "i.standard.view", inp.standard_name, trace_id)
        if auth_err:
            return None, auth_err

        std_dict: dict[str, Any] | None = None

        if self.repository is not None:
            db_std = self.repository.get_standard_definition(
                inp.standard_name, inp.version
            )
            if db_std is not None:
                std_dict = {
                    "standard_name": db_std.standard_name,
                    "version": db_std.version,
                    "domain": db_std.domain,
                    "is_draft": db_std.is_draft,
                    "mapping_entries": db_std.mapping_entries,
                }

        if std_dict is None and inp.standard_name in BUILTIN_STANDARDS:
            builtin = BUILTIN_STANDARDS[inp.standard_name]
            if inp.version is None or inp.version == builtin["version"]:
                std_dict = builtin

        if std_dict is None:
            return (
                GetStandardMappingOutput(
                    status=QueryStatus.NO_RECORD,
                    standard=None,
                ),
                None,
            )

        entries = [MappingEntry.model_validate(e) for e in std_dict["mapping_entries"]]
        return GetStandardMappingOutput(
            status=QueryStatus.FOUND,
            standard=StandardMapping(
                standard_name=std_dict["standard_name"],
                version=std_dict["version"],
                domain=std_dict["domain"],
                is_draft=True,
                mapping_entries=entries,
            ),
        ), None

    # ---------------------------------------------------------------------------
    # Operation 3: validate_semantic_compliance
    # ---------------------------------------------------------------------------

    def validate_semantic_compliance(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[ValidateSemanticComplianceOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        if not isinstance(raw_data, dict):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="INVALID_INPUT_TYPE",
                trace_id=trace_id,
            )

        valid_fields, _, fields_err = validate_fields_payload(
            raw_data.get("fields_payload"), trace_id
        )
        if not valid_fields and fields_err:
            return None, fields_err

        try:
            inp = ValidateSemanticComplianceInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        # Check if target_standard is supported
        is_supported = (
            inp.target_standard in BUILTIN_STANDARDS
            or (self.repository is not None and self.repository.get_standard_definition(inp.target_standard, None) is not None)
        )
        if not is_supported:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="STANDARD_NOT_SUPPORTED",
                field="target_standard",
                trace_id=trace_id,
            )

        auth_err = self._check_d_authorization(
            context, "i.compliance.validate", inp.target_standard, trace_id
        )
        if auth_err:
            return None, auth_err

        # Get standard definition entries
        std_info = BUILTIN_STANDARDS.get(inp.target_standard)
        known_entries = std_info["mapping_entries"] if std_info else []
        known_names = {e["field_name"]: e for e in known_entries}

        issues: list[ComplianceIssue] = []
        for field in inp.fields_payload:
            if field.field_name not in known_names:
                issues.append(
                    ComplianceIssue(
                        field_name=field.field_name,
                        severity=IssueSeverity.WARNING,
                        message=f"Field '{field.field_name}' does not match standard naming conventions in {inp.target_standard}.",
                    )
                )
            else:
                expected_type = known_names[field.field_name]["data_type"]
                if field.data_type.lower() != expected_type.lower():
                    issues.append(
                        ComplianceIssue(
                            field_name=field.field_name,
                            severity=IssueSeverity.WARNING,
                            message=f"Data type '{field.data_type}' differs from recommended '{expected_type}'.",
                        )
                    )

        is_compliant = len(issues) == 0
        report = ComplianceReport(
            target_standard=inp.target_standard,
            is_example=True,
            is_draft=True,
            rule_version="0.1.0-example-draft",
            scope_note="Research prototype example draft rules; not formal legal or industry certification.",
            is_compliant=is_compliant,
            total_checked=len(inp.fields_payload),
            issues=issues,
        )

        return ValidateSemanticComplianceOutput(
            status=QueryStatus.COMPLETED,
            report=report,
        ), None

    # ---------------------------------------------------------------------------
    # Operation 4: list_supported_standards
    # ---------------------------------------------------------------------------

    def list_supported_standards(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[ListSupportedStandardsOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        try:
            inp = ListSupportedStandardsInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        auth_err = self._check_d_authorization(
            context, "i.standard.list", inp.enterprise_id, trace_id
        )
        if auth_err:
            return None, auth_err

        standards_list: list[StandardInfo] = []
        for std_val in BUILTIN_STANDARDS.values():
            if inp.domain is None or std_val["domain"] == inp.domain:
                standards_list.append(
                    StandardInfo(
                        standard_name=std_val["standard_name"],
                        version=std_val["version"],
                        domain=std_val["domain"],
                        status_note="Draft example mapping rules for R&D phase.",
                        is_example=True,
                    )
                )

        return ListSupportedStandardsOutput(standards=standards_list), None
