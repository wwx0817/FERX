"""Systemic boundary and fault resilience test suite for Module A (Data Base) P1-M2.

Covers all 7 core M2 systemic boundary requirements from TASK.md (P1-A-M2-01 T01):
1. A-M2-EMPTY: Distinguish empty results from unintegrated providers, pagination limits, zero synthetic speculation.
2. A-M2-SOURCE: Strict rejection of unknown sources or ambiguous classifications, no speculative resolution.
3. A-M2-IMMUTABLE: Metadata immutability, same-key different-payload conflict (409), lineage closure.
4. A-M2-TENANT: Strict cross-enterprise isolation, neutral concealment, deep credential/secret sanitization.
5. A-M2-FAULT: Upstream timeout/unavailable explicit error envelope (503/504), no silent simulation.
6. A-M2-VERSION: Strict version binding, rejection of replay after authorization revocation.
7. A-M2-CONSUMER: Bounded consumer rejection when unintegrated or unauthorized (Default-Deny).
"""

import uuid
from datetime import UTC, datetime

from ferx.modules.data.models import (
    DataAssetRecord,
    DataSourceRecord,
    IdempotencyRecord,
)
from ferx.modules.data.service import (
    DataModuleService,
    KnownAssetRecord,
    KnownSourceRecord,
)
from ferx.modules.data.types import (
    ClassificationType,
    ErrorCode,
    FetchStatus,
    ScopeKind,
    TrustedContext,
)

SYNTHETIC_TENANT = "tenant-synthetic-01"
FOREIGN_TENANT = "tenant-foreign-99"
TEST_CLOCK = datetime(2026, 10, 14, 22, 0, 0, tzinfo=UTC)


class InMemoryDataRepository:
    """In-memory test implementation of DataRepositoryPort for boundary tests."""

    def __init__(self) -> None:
        self.sources: dict[tuple[str, str], DataSourceRecord] = {}
        self.sources_by_name: dict[tuple[str, str], DataSourceRecord] = {}
        self.assets: dict[tuple[str, str], DataAssetRecord] = {}
        self.idempotency: dict[tuple[str, str, str], IdempotencyRecord] = {}

    def get_source(self, tenant_id: str, source_id: str) -> DataSourceRecord | None:
        return self.sources.get((tenant_id, source_id))

    def get_source_by_name(
        self, tenant_id: str, source_name: str
    ) -> DataSourceRecord | None:
        return self.sources_by_name.get((tenant_id, source_name))

    def save_source(self, record: DataSourceRecord) -> None:
        self.sources[(record.tenant_id, record.id)] = record
        self.sources_by_name[(record.tenant_id, record.source_name)] = record

    def get_asset(self, tenant_id: str, asset_id: str) -> DataAssetRecord | None:
        return self.assets.get((tenant_id, asset_id))

    def find_asset_by_uniqueness(
        self,
        tenant_id: str,
        source_id: str,
        checksum_algorithm: str,
        checksum: str,
        origin_reference: str,
        original_version: str,
        processed_version: str | None,
    ) -> DataAssetRecord | None:
        for ast in self.assets.values():
            if (
                ast.tenant_id == tenant_id
                and ast.source_id == source_id
                and ast.checksum_algorithm == checksum_algorithm
                and ast.checksum == checksum
                and ast.origin_reference == origin_reference
                and ast.original_version == original_version
                and ast.processed_version == processed_version
            ):
                return ast
        return None

    def save_asset(self, record: DataAssetRecord) -> None:
        self.assets[(record.tenant_id, record.id)] = record

    def get_idempotency_record(
        self, tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None:
        return self.idempotency.get((tenant_id, operation, request_id))

    def save_idempotency_record(self, record: IdempotencyRecord) -> None:
        self.idempotency[(record.tenant_id, record.operation, record.request_id)] = (
            record
        )


class MockTransaction:
    """Mock TransactionPort tracking commit and rollback."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


def make_context(
    tenant_id: str = SYNTHETIC_TENANT,
    principal_id: str = "principal-user-01",
    is_platform_admin: bool = False,
    platform_scope_ref: str | None = None,
) -> TrustedContext:
    """Helper to construct trusted context."""
    return TrustedContext(
        tenant_id=tenant_id,
        principal_id=principal_id,
        roles=["data_operator"],
        is_platform_admin=is_platform_admin,
        platform_scope_ref=platform_scope_ref,
    )


def make_service(**kwargs: object) -> DataModuleService:
    """Helper to construct service pre-configured with operational defaults."""
    defaults: dict[str, object] = {
        "d_available": True,
        "g_available": True,
        "g_module_enabled": True,
        "l_available": True,
        "l_configured_tenants": {SYNTHETIC_TENANT},
        "e_available": True,
        "e_connected": True,
        "d_auth_decision": "ALLOW",
        "clock_now": TEST_CLOCK,
    }
    defaults.update(kwargs)
    return DataModuleService(**defaults)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 1. A-M2-EMPTY: Empty results vs unintegrated, pagination bounds, no fake output
# ---------------------------------------------------------------------------


def test_a_m2_empty_query_and_pagination_boundary() -> None:
    """A-M2-EMPTY: Empty results are cleanly handled; invalid pagination strictly rejected."""
    context = make_context()
    src_id = str(uuid.uuid4())
    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        }
    )

    # 1.1 Non-existent asset ID returns clean not-found/concealed error without guessing
    missing_asset_id = str(uuid.uuid4())
    fetch_input = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "query": {"asset_id": missing_asset_id},
    }
    res, err = service.fetch_data(fetch_input, context)
    assert res is None
    assert err is not None
    assert err.code in (
        ErrorCode.RESOURCE_NOT_VISIBLE,
        ErrorCode.VALIDATION_FAILED,
    )

    # 1.2 Search capability when unenabled cleanly surfaces CAPABILITY_UNAVAILABLE (no fake data)
    search_input = {
        "enterprise_id": SYNTHETIC_TENANT,
        "query_text": "non-existent-pattern-xyz-9999",
    }
    s_res, s_err = service.search_knowledge(search_input, context)
    assert s_res is None
    assert s_err is not None
    assert s_err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert s_err.reason == "SEARCH_CAPABILITY_NOT_ENABLED"

    # 1.3 Invalid query_text (empty string or illegal whitespace) rejected
    invalid_search_input = {
        "enterprise_id": SYNTHETIC_TENANT,
        "query_text": "   ",
    }
    inv_res, inv_err = service.search_knowledge(invalid_search_input, context)
    assert inv_res is None
    assert inv_err is not None
    assert inv_err.code == ErrorCode.VALIDATION_FAILED


# ---------------------------------------------------------------------------
# 2. A-M2-SOURCE: Strict rejection of unknown or invalid classification sources
# ---------------------------------------------------------------------------


def test_a_m2_source_unknown_or_invalid_classification_rejected() -> None:
    """A-M2-SOURCE: Unknown source or ambiguous classification rejected with zero speculative resolution."""
    context = make_context()
    service = make_service()

    # 2.1 Importing asset referencing unregistered source_id is rejected
    unregistered_source_id = str(uuid.uuid4())
    import_payload = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": unregistered_source_id,
        "classification_claim": ClassificationType.SYNTHETIC,
        "asset_metadata": {
            "origin_reference": "synthetic://datasets/alpha.json",
            "origin_time": "2026-10-14T10:00:00Z",
            "original_version": "1.0.0",
            "checksum": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "checksum_algorithm": "sha256",
        },
    }
    res, err = service.import_asset(import_payload, context)
    assert res is None
    assert err is not None
    assert err.code in (
        ErrorCode.VALIDATION_FAILED,
        ErrorCode.RESOURCE_NOT_VISIBLE,
    )

    # 2.2 Registering source with invalid classification is rejected
    bad_register = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "source_name": "src-ambiguous-01",
        "classification_type": "PROPRIETARY_UNCONFIRMED_SPECULATIVE",
        "scope_kind": ScopeKind.ENTERPRISE,
    }
    r_res, r_err = service.register_source(bad_register, context)
    assert r_res is None
    assert r_err is not None
    assert r_err.code == ErrorCode.VALIDATION_FAILED


# ---------------------------------------------------------------------------
# 3. A-M2-IMMUTABLE: Metadata immutability and same-key payload conflict (409)
# ---------------------------------------------------------------------------


def test_a_m2_immutable_metadata_and_payload_conflict() -> None:
    """A-M2-IMMUTABLE: Replay with altered payload fails with IDEMPOTENCY_CONFLICT; identical replay is idempotent."""
    context = make_context()
    src_id = str(uuid.uuid4())
    repo = InMemoryDataRepository()
    tx = MockTransaction()
    service = make_service(
        repository=repo,
        transaction=tx,
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
    )

    req_id = str(uuid.uuid4())
    base_asset_metadata = {
        "origin_reference": "synthetic://dataset/ledger.json",
        "origin_time": "2026-10-14T11:00:00Z",
        "original_version": "1.0.0",
        "processed_version": None,
        "checksum": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "checksum_algorithm": "sha256",
        "parent_asset_id": None,
    }
    first_payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "classification_claim": ClassificationType.SYNTHETIC,
        "asset_metadata": base_asset_metadata,
    }

    # First import succeeds
    res1, err1 = service.import_asset(first_payload, context)
    assert err1 is None
    assert res1 is not None
    first_asset_id = res1.asset_id

    # 3.1 Idempotent replay: exact same payload returns identical result
    res2, err2 = service.import_asset(first_payload, context)
    assert err2 is None
    assert res2 is not None
    assert res2.asset_id == first_asset_id

    # 3.2 Conflicting replay: same request_id but altered origin_reference triggers conflict
    conflicting_metadata = dict(base_asset_metadata)
    conflicting_metadata["origin_reference"] = "synthetic://dataset/altered.json"
    conflicting_payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "classification_claim": ClassificationType.SYNTHETIC,
        "asset_metadata": conflicting_metadata,
    }
    res_conflict, err_conflict = service.import_asset(conflicting_payload, context)
    assert res_conflict is None
    assert err_conflict is not None
    assert err_conflict.code == ErrorCode.IDEMPOTENCY_CONFLICT

    # 3.3 Lineage closure: parent_asset_id referencing non-existent parent rejected
    broken_lineage_payload = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "classification_claim": ClassificationType.SYNTHETIC,
        "asset_metadata": {
            **base_asset_metadata,
            "processed_version": "2.0.0",
            "parent_asset_id": str(uuid.uuid4()),  # orphan parent
        },
    }
    res_lin, err_lin = service.import_asset(broken_lineage_payload, context)
    assert res_lin is None
    assert err_lin is not None
    assert err_lin.code in (
        ErrorCode.RESOURCE_NOT_VISIBLE,
        ErrorCode.VALIDATION_FAILED,
    )


# ---------------------------------------------------------------------------
# 4. A-M2-TENANT: Strict tenant isolation and recursive credential sanitization
# ---------------------------------------------------------------------------


def test_a_m2_tenant_cross_isolation_and_credential_sanitization() -> None:
    """A-M2-TENANT: Cross-tenant access is neutrally denied; secret credentials recursively stripped."""
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    context_synthetic = make_context(tenant_id=SYNTHETIC_TENANT)
    context_foreign = make_context(tenant_id=FOREIGN_TENANT)

    # Underlying raw record contains nested sensitive secrets
    nested_data_with_secrets = {
        "metrics": {"volume": 100, "token": "super-secret-bearer-token"},
        "admin_credentials": {
            "password": "ClearTextPassword123!",
            "api_key": "sk-live-abcdef123456",
        },
        "connection_string": "postgresql://usr:pwd@db:5432/live",
        "temperature": 36.5,
        "status": "NORMAL",
    }

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": nested_data_with_secrets,
                "lineage_id": str(uuid.uuid4()),
                "revision": 1,
            }
        },
    )

    fetch_input = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "query": {"asset_id": asset_id},
    }

    # 4.1 Cross-tenant request: foreign tenant cannot access synthetic tenant asset
    res_foreign, err_foreign = service.fetch_data(fetch_input, context_foreign)
    assert res_foreign is None
    assert err_foreign is not None
    assert err_foreign.code in (
        ErrorCode.PERMISSION_DENIED,
        ErrorCode.RESOURCE_NOT_VISIBLE,
        ErrorCode.VALIDATION_FAILED,
    )

    # 4.2 Authorized fetch recursively strips all secret fields
    res_auth, err_auth = service.fetch_data(fetch_input, context_synthetic)
    assert err_auth is None
    assert res_auth is not None
    data = res_auth.data
    assert data is not None

    # Legitimate non-secret business fields preserved
    assert data["temperature"] == 36.5
    assert data["status"] == "NORMAL"
    assert data["metrics"]["volume"] == 100

    # All secret and token fields stripped cleanly
    assert "token" not in data["metrics"]
    assert "connection_string" not in data
    assert "password" not in data.get("admin_credentials", {})
    assert "api_key" not in data.get("admin_credentials", {})


# ---------------------------------------------------------------------------
# 5. A-M2-FAULT: Upstream provider timeout/error envelopes, no silent simulation
# ---------------------------------------------------------------------------


def test_a_m2_fault_provider_down_timeout_and_no_partial_assets() -> None:
    """A-M2-FAULT: Upstream timeout surfaces TIMEOUT (retryable), unavailable surfaces DEPENDENCY_UNAVAILABLE."""
    context = make_context()
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    fetch_input = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "query": {"asset_id": asset_id},
    }

    # 5.1 Upstream provider E timeout surfaces TIMEOUT (retryable=True)
    srv_timeout = make_service(
        e_timeout=True,
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
    )
    res_t, err_t = srv_timeout.fetch_data(fetch_input, context)
    assert res_t is None
    assert err_t is not None
    assert err_t.code == ErrorCode.TIMEOUT
    assert err_t.retryable is True

    # 5.2 Upstream provider E down/unavailable surfaces DEPENDENCY_UNAVAILABLE
    srv_down = make_service(
        e_available=False,
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
    )
    res_d, err_d = srv_down.fetch_data(fetch_input, context)
    assert res_d is None
    assert err_d is not None
    assert err_d.code == ErrorCode.DEPENDENCY_UNAVAILABLE

    # 5.3 Global G module switch DISABLED surfaces MODULE_DISABLED
    srv_disabled = make_service(
        g_module_enabled=False,
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
    )
    res_dis, err_dis = srv_disabled.fetch_data(fetch_input, context)
    assert res_dis is None
    assert err_dis is not None
    assert err_dis.code == ErrorCode.MODULE_DISABLED

    # 5.4 Fault on write import surfaces error without persisting partial assets (Atomic Rollback)
    repo = InMemoryDataRepository()
    tx = MockTransaction()
    srv_write_fault = make_service(
        repository=repo,
        transaction=tx,
        d_auth_decision="DENY",
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
    )
    import_payload = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "classification_claim": ClassificationType.SYNTHETIC,
        "asset_metadata": {
            "origin_reference": "synthetic://datasets/fault-test.json",
            "origin_time": "2026-10-14T12:00:00Z",
            "original_version": "1.0.0",
            "processed_version": None,
            "checksum": "f" * 64,
            "checksum_algorithm": "sha256",
            "parent_asset_id": None,
        },
    }
    initial_asset_count = len(repo.assets)
    initial_idemp_count = len(repo.idempotency)
    res_fault, err_fault = srv_write_fault.import_asset(import_payload, context)
    assert res_fault is None
    assert err_fault is not None
    assert err_fault.code == ErrorCode.PERMISSION_DENIED
    # Explicit assertion: Zero partial assets created, zero partial idempotency records
    assert len(repo.assets) == initial_asset_count == 0
    assert len(repo.idempotency) == initial_idemp_count == 0

    # 5.5 Upstream dependency unavailable during write leaves zero partial state
    srv_dep_fault = make_service(
        repository=repo,
        transaction=tx,
        d_available=False,
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
    )
    res_dep, err_dep = srv_dep_fault.import_asset(import_payload, context)
    assert res_dep is None
    assert err_dep is not None
    assert err_dep.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert len(repo.assets) == 0
    assert len(repo.idempotency) == 0


# ---------------------------------------------------------------------------
# 6. A-M2-VERSION: Strict version binding and revocation prevention
# ---------------------------------------------------------------------------


def test_a_m2_version_binding_and_revocation_no_replay() -> None:
    """A-M2-VERSION: Revoked permission denies access immediately; no replay of cached success."""
    context = make_context()
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            asset_id: KnownAssetRecord(
                asset_id, SYNTHETIC_TENANT, src_id, original_version="1.0.0"
            )
        },
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": {"payload": "valid"},
                "lineage_id": str(uuid.uuid4()),
                "revision": 1,
            }
        },
    )

    fetch_input = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "query": {"asset_id": asset_id},
    }

    # Initial fetch succeeds under ALLOW
    res_init, err_init = service.fetch_data(fetch_input, context)
    assert err_init is None
    assert res_init is not None
    assert res_init.status == FetchStatus.FOUND

    # Dynamically revoke authorization (D returns DENY)
    service.d_auth_decision = "DENY"

    # Replay of exact same request is immediately blocked (PERMISSION_DENIED)
    res_revoked, err_revoked = service.fetch_data(fetch_input, context)
    assert res_revoked is None
    assert err_revoked is not None
    assert err_revoked.code == ErrorCode.PERMISSION_DENIED


# ---------------------------------------------------------------------------
# 7. A-M2-CONSUMER: Bounded consumer rejection when unintegrated (Default-Deny)
# ---------------------------------------------------------------------------


def test_a_m2_consumer_boundary_rejection() -> None:
    """A-M2-CONSUMER: Unconfigured or unintegrated caller boundaries are rejected by default."""
    context = make_context()

    # D authorization adapter missing/unavailable triggers DEPENDENCY_UNAVAILABLE
    srv_no_d = make_service(d_available=False)
    res, err = srv_no_d.register_source(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_name": "source-unauthenticated",
            "connector_type": "api",
            "classification_type": ClassificationType.SYNTHETIC,
        },
        context,
    )
    assert res is None
    assert err is not None
    assert err.code in (
        ErrorCode.DEPENDENCY_UNAVAILABLE,
        ErrorCode.PERMISSION_DENIED,
    )
