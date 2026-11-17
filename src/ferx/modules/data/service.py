"""Module A (data) service layer and 7-step evaluation pipeline.

Phase P1 / Milestone M1 slice S1: non-persistent independent slice.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from ferx.modules.data.models import (
    DataAssetRecord,
    DataSourceRecord,
    IdempotencyRecord,
)
from ferx.modules.data.repository import DataRepositoryPort, TransactionPort
from ferx.modules.data.types import (
    ChecksumState,
    ClassificationType,
    ErrorCode,
    ErrorEnvelope,
    FetchDataInput,
    FetchDataOutput,
    FetchStatus,
    ImportAssetInput,
    ImportAssetOutput,
    PrepareBackupManifestInput,
    PrepareBackupManifestOutput,
    RegisterSourceInput,
    RegisterSourceOutput,
    ResultKind,
    ScopeKind,
    SearchKnowledgeInput,
    SearchKnowledgeOutput,
    TrustedContext,
    make_error_envelope,
)
from ferx.modules.data.validation import (
    is_valid_uuidv4,
    parse_rfc3339_utc,
    validate_classification,
    validate_payload_size,
    validate_raw_asset_metadata,
    validate_source_name,
)


class KnownSourceRecord:
    def __init__(
        self, source_id: str, tenant_id: str, classification_type: str
    ) -> None:
        self.source_id = source_id
        self.tenant_id = tenant_id
        self.classification_type = classification_type


class KnownAssetRecord:
    def __init__(
        self,
        asset_id: str,
        tenant_id: str,
        source_id: str,
        lineage_id: str | None = None,
        classification_type: str = ClassificationType.SYNTHETIC,
        checksum_algorithm: str = "sha256",
        checksum: str = "",
        checksum_state: str = ChecksumState.DECLARED_UNVERIFIED,
        origin_reference: str = "",
        origin_time: str = "",
        original_version: str = "1.0.0",
        processed_version: str | None = None,
        parent_asset_id: str | None = None,
        revision: int = 1,
    ) -> None:
        self.asset_id = asset_id
        self.tenant_id = tenant_id
        self.source_id = source_id
        self.lineage_id = lineage_id or str(uuid.uuid4())
        self.classification_type = classification_type
        self.checksum_algorithm = checksum_algorithm
        self.checksum = checksum
        self.checksum_state = checksum_state
        self.origin_reference = origin_reference
        self.origin_time = origin_time
        self.original_version = original_version
        self.processed_version = processed_version
        self.parent_asset_id = parent_asset_id
        self.revision = revision


def _compute_canonical_digest(payload: dict[str, Any]) -> str:
    """Compute SHA-256 hex digest of sorted canonical JSON payload.

    Excludes ephemeral fields such as trace_id.
    """
    clean_dict = {
        k: v for k, v in payload.items() if k not in ("trace_id", "timestamp")
    }
    canonical_json = json.dumps(
        clean_dict, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


class DataModuleService:
    """Core service for Module A operations following the canonical 7-step evaluation order."""

    def __init__(
        self,
        d_available: bool = False,
        g_available: bool = False,
        g_module_enabled: bool = False,
        l_available: bool = False,
        l_configured_tenants: set[str] | None = None,
        e_available: bool = False,
        e_timeout: bool = False,
        e_source_error: bool = False,
        e_connected: bool = False,
        d_auth_decision: str
        | None = None,  # Explicit ALLOW required; None defaults to UNAVAILABLE
        d_decision_callback: Callable[[TrustedContext, str, str], str] | None = None,
        known_sources: dict[str, KnownSourceRecord] | None = None,
        known_assets: dict[str, KnownAssetRecord] | None = None,
        e_read_records: dict[tuple[str, str, str], dict[str, Any]] | None = None,
        clock_now: datetime | None = None,
        allowed_data_fields: set[str] | None = None,
        repository: DataRepositoryPort | None = None,
        transaction: TransactionPort | None = None,
    ) -> None:
        # Ports are default unavailable unless explicitly injected
        self.d_available = d_available
        self.g_available = g_available
        self.g_module_enabled = g_module_enabled
        self.l_available = l_available
        self.l_configured_tenants = (
            l_configured_tenants if l_configured_tenants is not None else set()
        )
        self.e_available = e_available
        self.e_timeout = e_timeout
        self.e_source_error = e_source_error
        self.e_connected = e_connected
        self.d_auth_decision = d_auth_decision
        self.d_decision_callback = d_decision_callback
        self.known_sources = known_sources or {}
        self.known_assets = known_assets or {}
        self.e_read_records = e_read_records or {}
        self.clock_now = clock_now or datetime.now(UTC)
        self.allowed_data_fields = allowed_data_fields
        self.repository = repository
        self.transaction = transaction

    def _generate_trace_id(self) -> str:
        return f"trace-{uuid.uuid4()}"

    @staticmethod
    def _is_secret_field(key: str) -> bool:
        """Screen out secret/credential field aliases and patterns.

        Normalizes case and delimiters to catch:
        - pwd, passwd, password (exact, prefix, suffix, delimiter)
        - apikey, api_key, secret_key, private_key, access_key, auth_key, master_key
        - token, authtoken, access_token, bearer
        - secret, client_secret
        - credential, credentials
        - connectionstring, connection_string, conn_str, connstr, dsn
        """
        k_lower = key.lower()
        norm = re.sub(r"[_\-\s\.]+", "", k_lower)

        # 1. Password / pwd variations
        if norm in ("pwd", "passwd", "password"):
            return True
        if any(sub in norm for sub in ("password", "passwd")):
            return True
        if any(term in k_lower for term in ("_pwd", "pwd_", "-pwd", "pwd-")):
            return True
        if norm.endswith("pwd") or norm.startswith("pwd"):
            return True

        # 2. Token / auth variations
        if any(sub in norm for sub in ("token", "authtoken", "bearer")):
            return True

        # 3. Secret variations
        if "secret" in norm:
            return True

        # 4. Credential variations
        if "credential" in norm:
            return True

        # 5. Connection string / DSN variations
        if any(sub in norm for sub in ("connectionstring", "connstr", "dsn")):
            return True
        if "connection_string" in k_lower or "conn_str" in k_lower:
            return True

        # 6. Specific secret key patterns
        if any(
            sub in norm
            for sub in (
                "apikey",
                "privatekey",
                "secretkey",
                "accesskey",
                "authkey",
                "masterkey",
            )
        ):
            return True
        return any(
            sub in k_lower
            for sub in (
                "api_key",
                "private_key",
                "secret_key",
                "access_key",
                "auth_key",
            )
        )

    def _project_data(self, data: dict[str, Any]) -> dict[str, Any]:
        """Screen out secret/credential fields recursively and apply projection whitelist if configured."""
        return self._sanitize_dict(data, is_top_level=True)

    def _sanitize_value(self, val: Any) -> Any:
        if isinstance(val, dict):
            return self._sanitize_dict(val, is_top_level=False)
        if isinstance(val, list):
            return [self._sanitize_value(item) for item in val]
        if isinstance(val, tuple):
            return tuple(self._sanitize_value(item) for item in val)
        return val

    def _sanitize_dict(
        self, d: dict[str, Any], is_top_level: bool = False
    ) -> dict[str, Any]:
        sanitized: dict[str, Any] = {}
        for k, v in d.items():
            if self._is_secret_field(k):
                continue
            if (
                is_top_level
                and self.allowed_data_fields is not None
                and k not in self.allowed_data_fields
            ):
                continue
            sanitized[k] = self._sanitize_value(v)
        return sanitized

    def _check_system_prerequisites(
        self,
        enterprise_id: str,
        context: TrustedContext | None,
        trace_id: str,
        is_platform_scope: bool = False,
    ) -> ErrorEnvelope | None:
        """Evaluation steps 2, 3, 4: Identity, Module Switch, and Enterprise Config."""
        # Step 2: Trusted context & identity port check
        if context is None:
            return make_error_envelope(
                code=ErrorCode.UNAUTHENTICATED,
                trace_id=trace_id,
            )
        if not self.d_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="D",
                reason="D_PORT_UNAVAILABLE",
                trace_id=trace_id,
                retryable=True,
            )
        if not is_platform_scope and enterprise_id != context.tenant_id:
            return make_error_envelope(
                code=ErrorCode.PERMISSION_DENIED,
                field="enterprise_id",
                trace_id=trace_id,
            )

        # Step 3: Module switch (G)
        if not self.g_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="G",
                reason="G_PORT_UNAVAILABLE",
                trace_id=trace_id,
                retryable=True,
            )
        if not self.g_module_enabled:
            return make_error_envelope(
                code=ErrorCode.MODULE_DISABLED,
                dependency="G",
                trace_id=trace_id,
            )

        # Step 4: Enterprise config (L)
        if not self.l_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="L",
                reason="L_PORT_UNAVAILABLE",
                trace_id=trace_id,
                retryable=True,
            )
        if (
            not is_platform_scope
            and "*" not in self.l_configured_tenants
            and enterprise_id not in self.l_configured_tenants
        ):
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
        object_ref: str,
        trace_id: str,
    ) -> ErrorEnvelope | None:
        """Check D authorize_action decision for action and object.

        Enforces default UNAVAILABLE / DENY principle:
        - Only explicit and applicable 'ALLOW' grants authorization (returns None).
        - Explicit 'DENY' returns PERMISSION_DENIED.
        - Missing/None, 'UNAVAILABLE', 'UNKNOWN', callback garbage or exceptions
          return controlled DEPENDENCY_UNAVAILABLE (reason='D_AUTHORIZATION_UNAVAILABLE', retryable=True).
        """
        if self.d_decision_callback is not None:
            try:
                decision: str | None = self.d_decision_callback(
                    context, action, object_ref
                )
            except Exception:  # noqa: BLE001
                return make_error_envelope(
                    code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                    dependency="D",
                    reason="D_AUTHORIZATION_UNAVAILABLE",
                    trace_id=trace_id,
                    retryable=True,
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
        # Any other value: UNAVAILABLE, None, UNKNOWN, garbage string
        return make_error_envelope(
            code=ErrorCode.DEPENDENCY_UNAVAILABLE,
            dependency="D",
            reason="D_AUTHORIZATION_UNAVAILABLE",
            trace_id=trace_id,
            retryable=True,
        )

    def validate_register_source_input(
        self,
        data: dict[str, Any],
        trace_id: str | None = None,
    ) -> tuple[RegisterSourceInput | None, ErrorEnvelope | None]:
        tid = trace_id or self._generate_trace_id()

        if not isinstance(data, dict):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=tid,
            )

        # Size check
        size_ok, size_err = validate_payload_size(data, tid)
        if not size_ok and size_err:
            return None, size_err

        # Check unknown extra keys
        allowed_keys = {
            "request_id",
            "enterprise_id",
            "source_name",
            "connector_type",
            "classification_type",
        }
        extra_keys = data.keys() - allowed_keys
        if extra_keys:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="EXTRA_FIELD_UNSUPPORTED",
                field=min(extra_keys),
                trace_id=tid,
            )

        req_id = data.get("request_id")
        if not req_id or not is_valid_uuidv4(req_id):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="REQUEST_ID_INVALID",
                field="request_id",
                trace_id=tid,
            )

        ent_id = data.get("enterprise_id")
        if not ent_id or not isinstance(ent_id, str):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="ENTERPRISE_ID_INVALID",
                field="enterprise_id",
                trace_id=tid,
            )

        src_name = data.get("source_name")
        valid_name, clean_name = validate_source_name(src_name)
        if not valid_name or clean_name is None:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="METADATA_INVALID",
                field="source_name",
                trace_id=tid,
            )

        conn_type = data.get("connector_type")
        if not conn_type or not isinstance(conn_type, str):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="CONNECTOR_TYPE_INVALID",
                field="connector_type",
                trace_id=tid,
            )

        class_type = data.get("classification_type")
        valid_class, class_err = validate_classification(class_type, trace_id=tid)
        if not valid_class and class_err:
            return None, class_err

        try:
            inp = RegisterSourceInput(
                request_id=str(req_id),
                enterprise_id=ent_id,
                source_name=clean_name,
                connector_type=conn_type,
                classification_type=str(class_type),
            )
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=tid,
            )

        return inp, None

    def register_source(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[RegisterSourceOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()
        inp, err = self.validate_register_source_input(raw_data, trace_id=trace_id)
        if err:
            return None, err
        assert inp is not None

        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        # Check D authorization
        auth_err = self._check_d_authorization(
            context, "a.source.register", inp.source_name, trace_id
        )
        if auth_err:
            return None, auth_err

        # Check idempotency and persistence if repository is provided
        digest = _compute_canonical_digest(raw_data)
        if self.repository is not None:
            idemp_rec = self.repository.get_idempotency_record(
                tenant_id=context.tenant_id,
                operation="register_source",
                request_id=inp.request_id,
            )
            if idemp_rec is not None:
                # Same-key replay: first re-check current D authorization!
                auth_recheck = self._check_d_authorization(
                    context, "a.source.register", inp.source_name, trace_id
                )
                if auth_recheck:
                    return None, auth_recheck
                # Check digest match
                if idemp_rec.payload_digest != digest:
                    return None, make_error_envelope(
                        code=ErrorCode.IDEMPOTENCY_CONFLICT,
                        trace_id=trace_id,
                    )
                # Replay original result
                return RegisterSourceOutput(
                    result_kind=ResultKind.REPLAYED,
                    source_id=idemp_rec.response_payload["source_id"],
                    revision=idemp_rec.response_payload.get("revision", 1),
                ), None

            # Check target uniqueness
            existing_src = self.repository.get_source_by_name(
                context.tenant_id, inp.source_name
            )
            if existing_src is not None:
                return None, make_error_envelope(
                    code=ErrorCode.DUPLICATE_SOURCE,
                    field="source_name",
                    trace_id=trace_id,
                )

            # Persist new source
            new_id = str(uuid.uuid4())
            src_record = DataSourceRecord(
                id=new_id,
                tenant_id=context.tenant_id,
                source_name=inp.source_name,
                connector_type=inp.connector_type,
                classification_type=inp.classification_type,
                revision=1,
                created_at=self.clock_now,
            )
            self.repository.save_source(src_record)

            out_payload = {"source_id": new_id, "revision": 1}
            self.repository.save_idempotency_record(
                IdempotencyRecord(
                    id=str(uuid.uuid4()),
                    tenant_id=context.tenant_id,
                    operation="register_source",
                    request_id=inp.request_id,
                    payload_digest=digest,
                    response_payload=out_payload,
                    created_at=self.clock_now,
                )
            )
            if self.transaction is not None:
                self.transaction.commit()

            # Cache in known_sources
            self.known_sources[new_id] = KnownSourceRecord(
                new_id, context.tenant_id, inp.classification_type
            )

            return RegisterSourceOutput(
                result_kind=ResultKind.CREATED,
                source_id=new_id,
                revision=1,
            ), None

        # In Slice S1 / unadmitted persistence, always returns CAPABILITY_UNAVAILABLE.
        return None, make_error_envelope(
            code=ErrorCode.CAPABILITY_UNAVAILABLE,
            reason="PERSISTENCE_NOT_ADMITTED",
            trace_id=trace_id,
        )

    def validate_import_asset_input(
        self,
        raw_data: dict[str, Any],
        trace_id: str | None = None,
    ) -> tuple[ImportAssetInput | None, ErrorEnvelope | None]:
        tid = trace_id or self._generate_trace_id()

        if not isinstance(raw_data, dict):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=tid,
            )

        # Size check
        size_ok, size_err = validate_payload_size(raw_data, tid)
        if not size_ok and size_err:
            return None, size_err

        # Check unknown extra keys
        allowed_keys = {
            "request_id",
            "enterprise_id",
            "source_id",
            "classification_claim",
            "asset_metadata",
        }
        extra_keys = raw_data.keys() - allowed_keys
        if extra_keys:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="EXTRA_FIELD_UNSUPPORTED",
                field=min(extra_keys),
                trace_id=tid,
            )

        req_id = raw_data.get("request_id")
        if not req_id or not is_valid_uuidv4(req_id):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="REQUEST_ID_INVALID",
                field="request_id",
                trace_id=tid,
            )

        ent_id = raw_data.get("enterprise_id")
        if not ent_id or not isinstance(ent_id, str):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="ENTERPRISE_ID_INVALID",
                field="enterprise_id",
                trace_id=tid,
            )

        source_id = raw_data.get("source_id")
        if not source_id or not is_valid_uuidv4(source_id):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SOURCE_ID_INVALID",
                field="source_id",
                trace_id=tid,
            )

        raw_meta = raw_data.get("asset_metadata")
        if not isinstance(raw_meta, dict):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="METADATA_MISSING",
                field="asset_metadata",
                trace_id=tid,
            )

        valid_meta, meta_err = validate_raw_asset_metadata(
            raw_meta, clock_now=self.clock_now, trace_id=tid
        )
        if not valid_meta and meta_err:
            return None, meta_err

        # classification_claim: omitted is allowed; explicit null is rejected
        if "classification_claim" in raw_data:
            claim = raw_data["classification_claim"]
            if claim is None:
                return None, make_error_envelope(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="FIELD_CANNOT_BE_NULL",
                    field="classification_claim",
                    trace_id=tid,
                )
            if not isinstance(claim, str):
                return None, make_error_envelope(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="CLASSIFICATION_INVALID",
                    field="classification_claim",
                    trace_id=tid,
                )

        try:
            parsed_meta = ImportAssetInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=tid,
            )

        return parsed_meta, None

    def import_asset(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[ImportAssetOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()
        inp, err = self.validate_import_asset_input(raw_data, trace_id=trace_id)
        if err:
            return None, err
        assert inp is not None

        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        # Step 6: Object resolution for source_id and parent_asset_id
        src = self.known_sources.get(inp.source_id)
        if src is None or src.tenant_id != context.tenant_id:
            # Concealment principle: external source or not found are strictly identical RESOURCE_NOT_VISIBLE
            return None, make_error_envelope(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                field="source_id",
                trace_id=trace_id,
            )

        # Classification conflict check
        if (
            inp.classification_claim is not None
            and inp.classification_claim != src.classification_type
        ):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="CLASSIFICATION_CONFLICT",
                field="classification_claim",
                trace_id=trace_id,
            )

        # Parent asset resolution
        parent_id = inp.asset_metadata.parent_asset_id
        if parent_id is not None:
            parent = self.known_assets.get(parent_id)
            if parent is None or parent.tenant_id != context.tenant_id:
                # Concealment principle for parent asset
                return None, make_error_envelope(
                    code=ErrorCode.RESOURCE_NOT_VISIBLE,
                    field="parent_asset_id",
                    trace_id=trace_id,
                )

        # D authorization checks
        auth_err = self._check_d_authorization(
            context, "a.asset.import", inp.source_id, trace_id
        )
        if auth_err:
            return None, auth_err
        if parent_id is not None:
            auth_parent_err = self._check_d_authorization(
                context, "a.asset.read", parent_id, trace_id
            )
            if auth_parent_err:
                return None, auth_parent_err

        # Check idempotency and persistence if repository is provided
        digest = _compute_canonical_digest(raw_data)
        if self.repository is not None:
            idemp_rec = self.repository.get_idempotency_record(
                tenant_id=context.tenant_id,
                operation="import_asset",
                request_id=inp.request_id,
            )
            if idemp_rec is not None:
                # Same-key replay: first re-check current D authorization!
                auth_recheck = self._check_d_authorization(
                    context, "a.asset.import", inp.source_id, trace_id
                )
                if auth_recheck:
                    return None, auth_recheck
                if idemp_rec.payload_digest != digest:
                    return None, make_error_envelope(
                        code=ErrorCode.IDEMPOTENCY_CONFLICT,
                        trace_id=trace_id,
                    )
                return ImportAssetOutput(
                    result_kind=ResultKind.REPLAYED,
                    asset_id=idemp_rec.response_payload["asset_id"],
                    lineage_id=idemp_rec.response_payload["lineage_id"],
                    classification_type=idemp_rec.response_payload[
                        "classification_type"
                    ],
                    checksum_state=ChecksumState(
                        idemp_rec.response_payload["checksum_state"]
                    ),
                    revision=idemp_rec.response_payload.get("revision", 1),
                ), None

            # Check asset uniqueness tuple
            meta = inp.asset_metadata
            existing_asset = self.repository.find_asset_by_uniqueness(
                tenant_id=context.tenant_id,
                source_id=inp.source_id,
                checksum_algorithm=meta.checksum_algorithm,
                checksum=meta.checksum,
                origin_reference=meta.origin_reference,
                original_version=meta.original_version,
                processed_version=meta.processed_version,
            )
            if existing_asset is not None:
                return None, make_error_envelope(
                    code=ErrorCode.DUPLICATE_ASSET,
                    trace_id=trace_id,
                )

            # Determine lineage_id: inherit from parent or generate new
            if parent_id is not None:
                parent_ast = self.known_assets.get(parent_id)
                new_lineage = parent_ast.lineage_id if parent_ast else str(uuid.uuid4())
            else:
                new_lineage = str(uuid.uuid4())

            new_asset_id = str(uuid.uuid4())
            _, parsed_dt = parse_rfc3339_utc(meta.origin_time, clock_now=self.clock_now)
            orig_time_dt = parsed_dt or self.clock_now

            asset_record = DataAssetRecord(
                id=new_asset_id,
                tenant_id=context.tenant_id,
                source_id=inp.source_id,
                lineage_id=new_lineage,
                classification_type=src.classification_type,
                checksum_algorithm=meta.checksum_algorithm,
                checksum=meta.checksum,
                checksum_state=ChecksumState.DECLARED_UNVERIFIED,
                origin_reference=meta.origin_reference,
                origin_time=orig_time_dt,
                original_version=meta.original_version,
                processed_version=meta.processed_version,
                parent_asset_id=meta.parent_asset_id,
                revision=1,
                created_at=self.clock_now,
            )
            self.repository.save_asset(asset_record)

            out_payload = {
                "asset_id": new_asset_id,
                "lineage_id": new_lineage,
                "classification_type": src.classification_type,
                "checksum_state": ChecksumState.DECLARED_UNVERIFIED,
                "revision": 1,
            }
            self.repository.save_idempotency_record(
                IdempotencyRecord(
                    id=str(uuid.uuid4()),
                    tenant_id=context.tenant_id,
                    operation="import_asset",
                    request_id=inp.request_id,
                    payload_digest=digest,
                    response_payload=out_payload,
                    created_at=self.clock_now,
                )
            )
            if self.transaction is not None:
                self.transaction.commit()

            # Cache in known_assets
            self.known_assets[new_asset_id] = KnownAssetRecord(
                asset_id=new_asset_id,
                tenant_id=context.tenant_id,
                source_id=inp.source_id,
                lineage_id=new_lineage,
                classification_type=src.classification_type,
                checksum_algorithm=meta.checksum_algorithm,
                checksum=meta.checksum,
                checksum_state=ChecksumState.DECLARED_UNVERIFIED,
                origin_reference=meta.origin_reference,
                origin_time=meta.origin_time,
                original_version=meta.original_version,
                processed_version=meta.processed_version,
                parent_asset_id=meta.parent_asset_id,
                revision=1,
            )

            return ImportAssetOutput(
                result_kind=ResultKind.CREATED,
                asset_id=new_asset_id,
                lineage_id=new_lineage,
                classification_type=src.classification_type,
                checksum_state=ChecksumState.DECLARED_UNVERIFIED,
                revision=1,
            ), None

        # In Slice S1 / unadmitted persistence, always returns CAPABILITY_UNAVAILABLE.
        return None, make_error_envelope(
            code=ErrorCode.CAPABILITY_UNAVAILABLE,
            reason="PERSISTENCE_NOT_ADMITTED",
            trace_id=trace_id,
        )

    def fetch_data(
        self,
        raw_data: FetchDataInput | dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[FetchDataOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        # Parse and check size
        if isinstance(raw_data, FetchDataInput):
            input_dict = raw_data.model_dump()
            input_data = raw_data
        else:
            size_ok, size_err = validate_payload_size(raw_data, trace_id)
            if not size_ok and size_err:
                return None, size_err
            try:
                input_data = FetchDataInput.model_validate(raw_data)
                input_dict = raw_data
            except ValidationError:
                return None, make_error_envelope(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="SCHEMA_VALIDATION_ERROR",
                    trace_id=trace_id,
                )

        size_ok, size_err = validate_payload_size(input_dict, trace_id)
        if not size_ok and size_err:
            return None, size_err

        # Step 1: Input validation
        if not is_valid_uuidv4(input_data.source_id):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SOURCE_ID_INVALID",
                field="source_id",
                trace_id=trace_id,
            )
        if not input_data.query or not isinstance(input_data.query, dict):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="QUERY_EMPTY",
                field="query",
                trace_id=trace_id,
            )

        extra_query_keys = input_data.query.keys() - {"asset_id"}
        if extra_query_keys:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="EXTRA_FIELD_UNSUPPORTED",
                field=f"query.{min(extra_query_keys)}",
                trace_id=trace_id,
            )

        if "asset_id" not in input_data.query:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="METADATA_MISSING",
                field="query.asset_id",
                trace_id=trace_id,
            )

        raw_query_asset = input_data.query["asset_id"]
        if (
            not isinstance(raw_query_asset, str)
            or isinstance(raw_query_asset, bool)
            or not raw_query_asset.strip()
        ):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="METADATA_INVALID",
                field="query.asset_id",
                trace_id=trace_id,
            )
        stripped_asset = raw_query_asset.strip()
        for char in stripped_asset:
            code = ord(char)
            if code < 32 or code == 127:
                return None, make_error_envelope(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="METADATA_INVALID",
                    field="query.asset_id",
                    trace_id=trace_id,
                )
        if "/" in stripped_asset or "\\" in stripped_asset or ".." in stripped_asset:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="METADATA_INVALID",
                field="query.asset_id",
                trace_id=trace_id,
            )
        query_asset_id = stripped_asset

        # Steps 2-4: Prerequisites
        sys_err = self._check_system_prerequisites(
            input_data.enterprise_id, context, trace_id
        )
        if sys_err:
            return None, sys_err
        assert context is not None

        # Step 6: Object resolution for source_id
        src = self.known_sources.get(input_data.source_id)
        if src is None or src.tenant_id != context.tenant_id:
            return None, make_error_envelope(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                field="source_id",
                trace_id=trace_id,
            )

        # Asset resolution inside tenant and requested source
        target_asset = self.known_assets.get(query_asset_id)
        if (
            target_asset is None
            or target_asset.tenant_id != context.tenant_id
            or target_asset.source_id != input_data.source_id
        ):
            # Concealment: foreign tenant, foreign source, or nonexistent asset return identical RESOURCE_NOT_VISIBLE
            return None, make_error_envelope(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                field="query.asset_id",
                trace_id=trace_id,
            )

        # Check D authorization
        auth_err = self._check_d_authorization(
            context,
            "a.asset.read",
            f"{input_data.source_id}:{query_asset_id}",
            trace_id,
        )
        if auth_err:
            return None, auth_err

        # Step 7: E Read mapping
        if not self.e_available:
            return None, make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="E",
                reason="E_PORT_UNAVAILABLE",
                trace_id=trace_id,
                retryable=True,
            )
        if self.e_timeout:
            return None, make_error_envelope(
                code=ErrorCode.TIMEOUT,
                dependency="E",
                trace_id=trace_id,
                retryable=True,
            )
        if self.e_source_error:
            return None, make_error_envelope(
                code=ErrorCode.SOURCE_ERROR,
                dependency="E",
                trace_id=trace_id,
            )
        if not self.e_connected:
            return FetchDataOutput(
                status=FetchStatus.NOT_CONNECTED,
                data=None,
                lineage_id=None,
                revision=None,
            ), None

        # Lookup bounded by (tenant_id, source_id, asset_id)
        record_key = (context.tenant_id, input_data.source_id, query_asset_id)
        record = self.e_read_records.get(record_key)
        if record is None:
            return FetchDataOutput(
                status=FetchStatus.NO_RECORD,
                data=None,
                lineage_id=None,
                revision=None,
            ), None

        # Validate upstream provider evidence strictly
        rec_data = record.get("data")
        rec_lineage = record.get("lineage_id")
        rec_rev = record.get("revision")

        if (
            not isinstance(rec_data, dict)
            or not isinstance(rec_lineage, str)
            or not is_valid_uuidv4(rec_lineage)
            or not isinstance(rec_rev, int)
            or isinstance(rec_rev, bool)
            or rec_rev <= 0
        ):
            # Missing or malformed evidence from source -> SOURCE_ERROR
            return None, make_error_envelope(
                code=ErrorCode.SOURCE_ERROR,
                dependency="E",
                trace_id=trace_id,
            )

        return FetchDataOutput(
            status=FetchStatus.FOUND,
            data=self._project_data(rec_data),
            lineage_id=rec_lineage,
            revision=rec_rev,
        ), None

    def search_knowledge(
        self,
        raw_data: SearchKnowledgeInput | dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[SearchKnowledgeOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        if isinstance(raw_data, SearchKnowledgeInput):
            input_data = raw_data
        else:
            size_ok, size_err = validate_payload_size(raw_data, trace_id)
            if not size_ok and size_err:
                return None, size_err
            try:
                input_data = SearchKnowledgeInput.model_validate(raw_data)
            except ValidationError:
                return None, make_error_envelope(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="SCHEMA_VALIDATION_ERROR",
                    trace_id=trace_id,
                )

        # Step 1: Input validation
        if not input_data.query_text or not input_data.query_text.strip():
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="QUERY_TEXT_EMPTY",
                field="query_text",
                trace_id=trace_id,
            )

        # Steps 2-4: Prerequisites
        sys_err = self._check_system_prerequisites(
            input_data.enterprise_id, context, trace_id
        )
        if sys_err:
            return None, sys_err
        assert context is not None

        # Check D authorization
        auth_err = self._check_d_authorization(
            context, "a.knowledge.search", input_data.enterprise_id, trace_id
        )
        if auth_err:
            return None, auth_err

        # Step 5: Knowledge search capability is UNAVAILABLE in P1/S1
        return None, make_error_envelope(
            code=ErrorCode.CAPABILITY_UNAVAILABLE,
            reason="SEARCH_CAPABILITY_NOT_ENABLED",
            trace_id=trace_id,
        )

    def prepare_backup_manifest(
        self,
        raw_data: PrepareBackupManifestInput | dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[PrepareBackupManifestOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        if isinstance(raw_data, PrepareBackupManifestInput):
            input_data = raw_data
        else:
            size_ok, size_err = validate_payload_size(raw_data, trace_id)
            if not size_ok and size_err:
                return None, size_err
            try:
                input_data = PrepareBackupManifestInput.model_validate(raw_data)
            except ValidationError:
                return None, make_error_envelope(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="SCHEMA_VALIDATION_ERROR",
                    trace_id=trace_id,
                )

        # Step 2: Context check
        if context is None:
            return None, make_error_envelope(
                code=ErrorCode.UNAUTHENTICATED,
                trace_id=trace_id,
            )

        # Scope validation
        if input_data.scope_kind == ScopeKind.ENTERPRISE:
            if (
                not input_data.enterprise_id
                or input_data.enterprise_id != context.tenant_id
            ):
                return None, make_error_envelope(
                    code=ErrorCode.PERMISSION_DENIED,
                    field="enterprise_id",
                    trace_id=trace_id,
                )
            target_tenant = input_data.enterprise_id
        elif input_data.scope_kind == ScopeKind.PLATFORM:
            if input_data.enterprise_id is not None:
                return None, make_error_envelope(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="PLATFORM_SCOPE_REQUIRES_NULL_ENTERPRISE",
                    field="enterprise_id",
                    trace_id=trace_id,
                )
            if not context.is_platform_admin or not context.platform_scope_ref:
                return None, make_error_envelope(
                    code=ErrorCode.PERMISSION_DENIED,
                    trace_id=trace_id,
                )
            target_tenant = context.platform_scope_ref
        else:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCOPE_KIND_INVALID",
                field="scope_kind",
                trace_id=trace_id,
            )

        # Steps 2-4: Prerequisites check
        is_platform = input_data.scope_kind == ScopeKind.PLATFORM
        sys_err = self._check_system_prerequisites(
            target_tenant, context, trace_id, is_platform_scope=is_platform
        )
        if sys_err:
            return None, sys_err

        # Check D authorization
        auth_err = self._check_d_authorization(
            context, "a.backup.manifest", target_tenant, trace_id
        )
        if auth_err:
            return None, auth_err

        # Step 5: Backup snapshot engine is not admitted in Slice S1
        return None, make_error_envelope(
            code=ErrorCode.CAPABILITY_UNAVAILABLE,
            reason="BACKUP_ENGINE_NOT_ADMITTED",
            trace_id=trace_id,
        )

    def get_source(
        self,
        enterprise_id: str,
        source_id: str,
        context: TrustedContext | None,
    ) -> tuple[KnownSourceRecord | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()
        if not is_valid_uuidv4(source_id):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SOURCE_ID_INVALID",
                field="source_id",
                trace_id=trace_id,
            )
        sys_err = self._check_system_prerequisites(enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        src = self.known_sources.get(source_id)
        if src is None and self.repository is not None:
            db_src = self.repository.get_source(context.tenant_id, source_id)
            if db_src is not None:
                src = KnownSourceRecord(
                    source_id=db_src.id,
                    tenant_id=db_src.tenant_id,
                    classification_type=db_src.classification_type,
                )
        if src is None or src.tenant_id != context.tenant_id:
            return None, make_error_envelope(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                trace_id=trace_id,
            )

        auth_err = self._check_d_authorization(
            context, "a.source.read", source_id, trace_id
        )
        if auth_err:
            return None, auth_err

        return src, None

    def get_asset(
        self,
        enterprise_id: str,
        asset_id: str,
        context: TrustedContext | None,
    ) -> tuple[KnownAssetRecord | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()
        if not is_valid_uuidv4(asset_id):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="METADATA_INVALID",
                field="asset_id",
                trace_id=trace_id,
            )
        sys_err = self._check_system_prerequisites(enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        ast = self.known_assets.get(asset_id)
        if ast is None and self.repository is not None:
            db_ast = self.repository.get_asset(context.tenant_id, asset_id)
            if db_ast is not None:
                ast = KnownAssetRecord(
                    asset_id=db_ast.id,
                    tenant_id=db_ast.tenant_id,
                    source_id=db_ast.source_id,
                    lineage_id=db_ast.lineage_id,
                    classification_type=db_ast.classification_type,
                    checksum_algorithm=db_ast.checksum_algorithm,
                    checksum=db_ast.checksum,
                    checksum_state=db_ast.checksum_state,
                    origin_reference=db_ast.origin_reference,
                    origin_time=db_ast.origin_time.isoformat()
                    if db_ast.origin_time
                    else "",
                    original_version=db_ast.original_version,
                    processed_version=db_ast.processed_version,
                    parent_asset_id=db_ast.parent_asset_id,
                    revision=db_ast.revision,
                )
        if ast is None or ast.tenant_id != context.tenant_id:
            return None, make_error_envelope(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                trace_id=trace_id,
            )

        auth_err = self._check_d_authorization(
            context, "a.asset.read", asset_id, trace_id
        )
        if auth_err:
            return None, auth_err

        return ast, None

    def get_asset_lineage(
        self,
        enterprise_id: str,
        asset_id: str,
        context: TrustedContext | None,
    ) -> tuple[list[KnownAssetRecord] | None, ErrorEnvelope | None]:
        """Traverse lineage chain backwards from target asset to root origin reference.

        Per A-AG03-01 / A-AG02-01:
        Each parent node MUST be independently authorized by D before disclosure!
        Permission on child asset does NOT grant permission on parent asset.
        If parent authorization is DENY or UNAVAILABLE, conceal/default-deny and truncate lineage chain.
        """
        ast, err = self.get_asset(enterprise_id, asset_id, context)
        if err or ast is None:
            return None, err

        trace_id = self._generate_trace_id()
        lineage: list[KnownAssetRecord] = [ast]
        curr = ast
        visited = {ast.asset_id}
        while curr.parent_asset_id is not None:
            parent_id = curr.parent_asset_id
            if parent_id in visited:
                break
            visited.add(parent_id)
            parent = self.known_assets.get(parent_id)
            if parent is None and self.repository is not None and context is not None:
                db_parent = self.repository.get_asset(context.tenant_id, parent_id)
                if db_parent is not None:
                    parent = KnownAssetRecord(
                        asset_id=db_parent.id,
                        tenant_id=db_parent.tenant_id,
                        source_id=db_parent.source_id,
                        lineage_id=db_parent.lineage_id,
                        classification_type=db_parent.classification_type,
                        checksum_algorithm=db_parent.checksum_algorithm,
                        checksum=db_parent.checksum,
                        checksum_state=db_parent.checksum_state,
                        origin_reference=db_parent.origin_reference,
                        origin_time=db_parent.origin_time.isoformat()
                        if db_parent.origin_time
                        else "",
                        original_version=db_parent.original_version,
                        processed_version=db_parent.processed_version,
                        parent_asset_id=db_parent.parent_asset_id,
                        revision=db_parent.revision,
                    )
            if parent is None or parent.tenant_id != ast.tenant_id:
                break

            # A-AG03-01 / A-AG02-01: Check D authorization explicitly for each parent node
            if context is not None:
                auth_parent_err = self._check_d_authorization(
                    context, "a.asset.read", parent_id, trace_id
                )
                if auth_parent_err is not None:
                    # Concealment / default-deny: caller cannot access parent asset, truncate chain
                    break

            lineage.append(parent)
            curr = parent

        return lineage, None
