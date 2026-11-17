"""Tests for Module A complete M1 application services, domain models, and acceptance cases.

Phase P1 / Milestone M1:
- A-M1-RESULT: FOUND, NO_RECORD, NOT_CONNECTED, TIMEOUT, and prerequisite error mutual exclusion
- A-M1-TENANT: Multi-tenant boundary, cross-tenant concealment, and client enterprise tampering
- A-M1-META: Metadata validation, checksum algorithms, classification claims, and lineage traversal
- A-M1-REPLAY: Idempotency payload digest, replay, conflict, and revocation boundaries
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
    ChecksumState,
    ClassificationType,
    ErrorCode,
    FetchStatus,
    ResultKind,
    TrustedContext,
)

SYNTHETIC_TENANT = "tenant-synthetic-a"
FOREIGN_TENANT = "tenant-synthetic-b"
TEST_CLOCK = datetime(2026, 10, 6, 12, 0, 0, tzinfo=UTC)


def make_context(
    tenant_id: str = SYNTHETIC_TENANT,
    principal_id: str = "user-001",
    roles: list[str] | None = None,
    is_platform_admin: bool = False,
    platform_scope_ref: str | None = None,
) -> TrustedContext:
    return TrustedContext(
        tenant_id=tenant_id,
        principal_id=principal_id,
        roles=roles or ["data_operator"],
        is_platform_admin=is_platform_admin,
        platform_scope_ref=platform_scope_ref,
    )


def make_service(**kwargs: object) -> DataModuleService:
    defaults: dict[str, object] = {
        "d_available": True,
        "g_available": True,
        "g_module_enabled": True,
        "l_available": True,
        "l_configured_tenants": {SYNTHETIC_TENANT, FOREIGN_TENANT},
        "e_available": True,
        "e_connected": True,
        "d_auth_decision": "ALLOW",
        "clock_now": TEST_CLOCK,
    }
    defaults.update(kwargs)
    return DataModuleService(**defaults)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# A-M1-RESULT: Result Mutual Exclusion (FOUND / NO_RECORD / NOT_CONNECTED / TIMEOUT)
# ---------------------------------------------------------------------------


def test_a_m1_result_found() -> None:
    """A-M1-RESULT (FOUND): Matching record in E with secret stripping."""
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    lineage_id = str(uuid.uuid4())
    context = make_context()

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": {"temperature": 25.0, "pwd": "secret-pass-123"},
                "lineage_id": lineage_id,
                "revision": 1,
            }
        },
    )

    res, err = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )

    assert err is None
    assert res is not None
    assert res.status == FetchStatus.FOUND
    assert res.data == {"temperature": 25.0}
    assert "pwd" not in res.data
    assert res.lineage_id == lineage_id
    assert res.revision == 1


def test_a_m1_result_nested_secret_projection() -> None:
    """A-AG03-05: Recursive secret filtering across nested dictionaries and lists."""
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    lineage_id = str(uuid.uuid4())
    context = make_context()

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": {
                    "normal_field": "public_info",
                    "nested_config": {
                        "password": "leak-password",
                        "auth_token": "leak-token",
                        "api_key": "leak-key",
                        "safe_port": 8080,
                    },
                    "nested_list": [
                        {"client_secret": "leak-secret", "item_id": "item-1"},
                        {"conn_str": "postgres://leak", "item_id": "item-2"},
                    ],
                },
                "lineage_id": lineage_id,
                "revision": 1,
            }
        },
    )

    res, err = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )

    assert err is None
    assert res is not None
    assert res.status == FetchStatus.FOUND
    assert res.data == {
        "normal_field": "public_info",
        "nested_config": {
            "safe_port": 8080,
        },
        "nested_list": [
            {"item_id": "item-1"},
            {"item_id": "item-2"},
        ],
    }


def test_a_m1_result_no_record() -> None:
    """A-M1-RESULT (NO_RECORD): Valid asset in A, but upstream E has no record."""
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    context = make_context()

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        e_read_records={},  # No records in E
    )

    res, err = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )

    assert err is None
    assert res is not None
    assert res.status == FetchStatus.NO_RECORD
    assert res.data is None
    assert res.lineage_id is None
    assert res.revision is None


def test_a_m1_result_not_connected() -> None:
    """A-M1-RESULT (NOT_CONNECTED): Upstream E connector is not connected."""
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    context = make_context()

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        e_connected=False,  # Connector offline
    )

    res, err = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )

    assert err is None
    assert res is not None
    assert res.status == FetchStatus.NOT_CONNECTED
    assert res.data is None
    assert res.lineage_id is None
    assert res.revision is None


def test_a_m1_result_timeout_and_errors() -> None:
    """A-M1-RESULT (TIMEOUT / ERRORS): Upstream timeout or prerequisite failures."""
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    context = make_context()

    # 1. Upstream E timeout -> ErrorCode.TIMEOUT (not NO_RECORD)
    srv_timeout = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        e_timeout=True,
    )
    _, err_timeout = srv_timeout.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )
    assert err_timeout is not None
    assert err_timeout.code == ErrorCode.TIMEOUT
    assert err_timeout.dependency == "E"

    # 2. Module disabled in G -> ErrorCode.MODULE_DISABLED
    srv_disabled = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        g_module_enabled=False,
    )
    _, err_disabled = srv_disabled.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )
    assert err_disabled is not None
    assert err_disabled.code == ErrorCode.MODULE_DISABLED

    # 3. Enterprise config missing in L -> ErrorCode.CONFIG_MISSING
    srv_noconfig = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        l_configured_tenants={"other_tenant"},
    )
    _, err_noconfig = srv_noconfig.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )
    assert err_noconfig is not None
    assert err_noconfig.code == ErrorCode.CONFIG_MISSING


# ---------------------------------------------------------------------------
# A-M1-TENANT: Multi-tenant Boundary & Concealment (TC02 / TC04)
# ---------------------------------------------------------------------------


def test_a_m1_tenant_cross_access_concealment() -> None:
    """A-M1-TENANT: Foreign tenant source, asset, and parent references return RESOURCE_NOT_VISIBLE."""
    src_a = str(uuid.uuid4())
    src_b = str(uuid.uuid4())
    asset_a = str(uuid.uuid4())
    asset_b = str(uuid.uuid4())
    nonexistent = str(uuid.uuid4())

    ctx_a = make_context(tenant_id=SYNTHETIC_TENANT)

    service = make_service(
        known_sources={
            src_a: KnownSourceRecord(
                src_a, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            ),
            src_b: KnownSourceRecord(
                src_b, FOREIGN_TENANT, ClassificationType.SYNTHETIC
            ),
        },
        known_assets={
            asset_a: KnownAssetRecord(asset_a, SYNTHETIC_TENANT, src_a),
            asset_b: KnownAssetRecord(asset_b, FOREIGN_TENANT, src_b),
        },
    )

    # 1. Tenant A accesses Tenant B source -> RESOURCE_NOT_VISIBLE
    _, err_src_b = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_b,
            "query": {"asset_id": asset_a},
        },
        ctx_a,
    )
    assert err_src_b is not None
    assert err_src_b.code == ErrorCode.RESOURCE_NOT_VISIBLE

    # 2. Tenant A accesses Nonexistent source -> identical RESOURCE_NOT_VISIBLE
    _, err_nonexist = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": nonexistent,
            "query": {"asset_id": asset_a},
        },
        ctx_a,
    )
    assert err_nonexist is not None
    assert err_nonexist.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_nonexist.code == err_src_b.code

    # 3. Tenant A accesses Tenant B asset -> RESOURCE_NOT_VISIBLE
    _, err_asset_b = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_a,
            "query": {"asset_id": asset_b},
        },
        ctx_a,
    )
    assert err_asset_b is not None
    assert err_asset_b.code == ErrorCode.RESOURCE_NOT_VISIBLE

    # 4. Import referencing Tenant B parent asset -> RESOURCE_NOT_VISIBLE(field="parent_asset_id")
    _, err_parent_b = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_a,
            "asset_metadata": {
                "origin_reference": "synthetic://origin/raw.json",
                "origin_time": "2026-10-06T11:59:00Z",
                "original_version": "1.0.0",
                "processed_version": "2.0.0",
                "checksum": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                "checksum_algorithm": "sha256",
                "parent_asset_id": asset_b,
            },
        },
        ctx_a,
    )
    assert err_parent_b is not None
    assert err_parent_b.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_parent_b.field == "parent_asset_id"

    # 5. Client attempts enterprise tampering in payload -> PERMISSION_DENIED
    _, err_tamper = service.fetch_data(
        {
            "enterprise_id": FOREIGN_TENANT,  # Tampered
            "source_id": src_b,
            "query": {"asset_id": asset_b},
        },
        ctx_a,
    )
    assert err_tamper is not None
    assert err_tamper.code == ErrorCode.PERMISSION_DENIED
    assert err_tamper.field == "enterprise_id"


# ---------------------------------------------------------------------------
# A-M1-META: Metadata Validation, Classification, and Lineage (TC23)
# ---------------------------------------------------------------------------


def test_a_m1_meta_validation_and_classification() -> None:
    """A-M1-META: Checksum algorithms, classification conflict, and metadata validity."""
    src_id = str(uuid.uuid4())
    context = make_context()

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
    )

    base_import: dict[str, object] = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "asset_metadata": {
            "origin_reference": "synthetic://dataset/batch-001.json",
            "origin_time": "2026-10-06T11:59:00Z",
            "original_version": "1.0.0",
            "processed_version": None,
            "checksum": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "checksum_algorithm": "sha256",
            "parent_asset_id": None,
        },
    }

    # 1. Unsupported checksum algorithm -> CHECKSUM_ALGORITHM_UNSUPPORTED
    bad_algo = dict(base_import)
    bad_algo["asset_metadata"] = dict(base_import["asset_metadata"])  # type: ignore[arg-type]
    bad_algo["asset_metadata"]["checksum_algorithm"] = "md5"  # type: ignore[index]
    _, err_algo = service.import_asset(bad_algo, context)
    assert err_algo is not None
    assert err_algo.code == ErrorCode.VALIDATION_FAILED
    assert err_algo.reason == "CHECKSUM_ALGORITHM_UNSUPPORTED"

    # 2. Malformed checksum (uppercase / invalid length) -> METADATA_INVALID
    bad_cksum = dict(base_import)
    bad_cksum["asset_metadata"] = dict(base_import["asset_metadata"])  # type: ignore[arg-type]
    bad_cksum["asset_metadata"]["checksum"] = "E3B0C442"  # type: ignore[index]
    _, err_cksum = service.import_asset(bad_cksum, context)
    assert err_cksum is not None
    assert err_cksum.code == ErrorCode.VALIDATION_FAILED
    assert err_cksum.reason == "METADATA_INVALID"

    # 3. Future origin_time -> METADATA_INVALID
    future_time = dict(base_import)
    future_time["asset_metadata"] = dict(base_import["asset_metadata"])  # type: ignore[arg-type]
    future_time["asset_metadata"]["origin_time"] = "2099-01-01T00:00:00Z"  # type: ignore[index]
    _, err_time = service.import_asset(future_time, context)
    assert err_time is not None
    assert err_time.code == ErrorCode.VALIDATION_FAILED
    assert err_time.reason == "METADATA_INVALID"

    # 4. Classification conflict (claim != source type) -> CLASSIFICATION_CONFLICT
    conflicting = dict(base_import)
    conflicting["classification_claim"] = (
        ClassificationType.PUBLIC_REFERENCE
    )  # Source is SYNTHETIC
    _, err_conflict = service.import_asset(conflicting, context)
    assert err_conflict is not None
    assert err_conflict.code == ErrorCode.VALIDATION_FAILED
    assert err_conflict.reason == "CLASSIFICATION_CONFLICT"


def test_a_m1_meta_lineage_traversal() -> None:
    """A-M1-META: Immutable lineage chain traversal from child to root."""
    src_id = str(uuid.uuid4())
    root_id = str(uuid.uuid4())
    child_id = str(uuid.uuid4())
    grandchild_id = str(uuid.uuid4())
    lineage_root = str(uuid.uuid4())
    context = make_context()

    root_asset = KnownAssetRecord(
        asset_id=root_id,
        tenant_id=SYNTHETIC_TENANT,
        source_id=src_id,
        lineage_id=lineage_root,
        origin_reference="synthetic://datasets/root-v1.json",
        original_version="1.0.0",
        processed_version=None,
        parent_asset_id=None,
    )
    child_asset = KnownAssetRecord(
        asset_id=child_id,
        tenant_id=SYNTHETIC_TENANT,
        source_id=src_id,
        lineage_id=lineage_root,
        origin_reference="synthetic://datasets/root-v1.json",
        original_version="1.0.0",
        processed_version="1.1.0-cleaned",
        parent_asset_id=root_id,
    )
    grandchild_asset = KnownAssetRecord(
        asset_id=grandchild_id,
        tenant_id=SYNTHETIC_TENANT,
        source_id=src_id,
        lineage_id=lineage_root,
        origin_reference="synthetic://datasets/root-v1.json",
        original_version="1.0.0",
        processed_version="1.2.0-normalized",
        parent_asset_id=child_id,
    )

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            root_id: root_asset,
            child_id: child_asset,
            grandchild_id: grandchild_asset,
        },
    )

    chain, err = service.get_asset_lineage(SYNTHETIC_TENANT, grandchild_id, context)
    assert err is None
    assert chain is not None
    assert len(chain) == 3
    assert [a.asset_id for a in chain] == [grandchild_id, child_id, root_id]
    assert all(a.lineage_id == lineage_root for a in chain)


def test_a_m1_meta_lineage_unauthorized_parent_truncation() -> None:
    """A-AG03-01 / A-AG02-01: Lineage traversal checks per-parent D authorization and truncates if unauthorized."""
    src_id = str(uuid.uuid4())
    root_id = str(uuid.uuid4())
    child_id = str(uuid.uuid4())
    grandchild_id = str(uuid.uuid4())
    lineage_root = str(uuid.uuid4())
    context = make_context()

    root_asset = KnownAssetRecord(
        asset_id=root_id,
        tenant_id=SYNTHETIC_TENANT,
        source_id=src_id,
        lineage_id=lineage_root,
        origin_reference="synthetic://datasets/root-v1.json",
        original_version="1.0.0",
        processed_version=None,
        parent_asset_id=None,
    )
    child_asset = KnownAssetRecord(
        asset_id=child_id,
        tenant_id=SYNTHETIC_TENANT,
        source_id=src_id,
        lineage_id=lineage_root,
        origin_reference="synthetic://datasets/root-v1.json",
        original_version="1.0.0",
        processed_version="1.1.0-cleaned",
        parent_asset_id=root_id,
    )
    grandchild_asset = KnownAssetRecord(
        asset_id=grandchild_id,
        tenant_id=SYNTHETIC_TENANT,
        source_id=src_id,
        lineage_id=lineage_root,
        origin_reference="synthetic://datasets/root-v1.json",
        original_version="1.0.0",
        processed_version="1.2.0-normalized",
        parent_asset_id=child_id,
    )

    # Callback allows grandchild and child, but DENIES root_id
    def auth_callback(ctx: TrustedContext, action: str, obj_ref: str) -> str:
        if obj_ref == root_id:
            return "DENY"
        return "ALLOW"

    service = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            root_id: root_asset,
            child_id: child_asset,
            grandchild_id: grandchild_asset,
        },
        d_decision_callback=auth_callback,
    )

    chain, err = service.get_asset_lineage(SYNTHETIC_TENANT, grandchild_id, context)
    assert err is None
    assert chain is not None
    # Root asset is DENIED by D, so chain is truncated to [grandchild, child]
    assert len(chain) == 2
    assert [a.asset_id for a in chain] == [grandchild_id, child_id]


# ---------------------------------------------------------------------------
# A-M1-REPLAY: Idempotency Replay & Revocation Boundary (TC07)
# ---------------------------------------------------------------------------


def test_a_m1_replay_revocation_boundary() -> None:
    """A-M1-REPLAY: Replay re-checks current permission; revoked permission blocks replay."""
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    context = make_context()

    # 1. Explicit ALLOW -> can read
    srv_allow = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        d_auth_decision="ALLOW",
    )
    ast, err_allow = srv_allow.get_asset(SYNTHETIC_TENANT, asset_id, context)
    assert err_allow is None
    assert ast is not None
    assert ast.asset_id == asset_id

    # 2. Permission revoked to DENY -> replay / subsequent access blocked with PERMISSION_DENIED
    srv_revoked = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        d_auth_decision="DENY",
    )
    _, err_revoked = srv_revoked.get_asset(SYNTHETIC_TENANT, asset_id, context)
    assert err_revoked is not None
    assert err_revoked.code == ErrorCode.PERMISSION_DENIED

    # 3. Permission revoked to UNAVAILABLE -> blocked with DEPENDENCY_UNAVAILABLE
    srv_unavail = make_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        d_auth_decision="UNAVAILABLE",
    )
    _, err_unavail = srv_unavail.get_asset(SYNTHETIC_TENANT, asset_id, context)
    assert err_unavail is not None
    assert err_unavail.code == ErrorCode.DEPENDENCY_UNAVAILABLE


# ---------------------------------------------------------------------------
# AG-03: Repository, Idempotency Replay, Conflict, and Uniqueness
# ---------------------------------------------------------------------------


class InMemoryDataRepository:
    """In-memory test implementation of DataRepositoryPort."""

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


def test_a_m1_unadmitted_persistence_isolation() -> None:
    """Without repository injection (S1 slice), write ops return CAPABILITY_UNAVAILABLE."""
    context = make_context()
    service = make_service(repository=None)

    req_id = str(uuid.uuid4())
    src_payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "source_name": "src-unadmitted",
        "connector_type": "mysql",
        "classification_type": ClassificationType.SYNTHETIC,
    }
    res_src, err_src = service.register_source(src_payload, context)
    assert res_src is None
    assert err_src is not None
    assert err_src.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert err_src.reason == "PERSISTENCE_NOT_ADMITTED"

    src_id = str(uuid.uuid4())
    service.known_sources[src_id] = KnownSourceRecord(
        src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
    )
    asset_payload = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "asset_metadata": {
            "checksum_algorithm": "sha256",
            "checksum": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "origin_reference": "synthetic://datasets/asset-01.json",
            "origin_time": "2026-10-06T12:00:00Z",
            "original_version": "1.0.0",
            "processed_version": None,
            "parent_asset_id": None,
        },
    }
    res_ast, err_ast = service.import_asset(asset_payload, context)
    assert res_ast is None
    assert err_ast is not None
    assert err_ast.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert err_ast.reason == "PERSISTENCE_NOT_ADMITTED"


def test_a_m1_idempotency_source_lifecycle() -> None:
    """AG-03: Register source with idempotency replay, uniqueness, and conflict checks."""
    repo = InMemoryDataRepository()
    tx = MockTransaction()
    context = make_context()
    service = make_service(repository=repo, transaction=tx)

    req_id = str(uuid.uuid4())
    payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "source_name": "source-lifecycle-01",
        "connector_type": "postgres",
        "classification_type": ClassificationType.PUBLIC_REFERENCE,
    }

    # 1. First execution: CREATED
    res1, err1 = service.register_source(payload, context)
    assert err1 is None
    assert res1 is not None
    assert res1.result_kind == ResultKind.CREATED
    assert res1.revision == 1
    assert tx.committed is True
    src_id = res1.source_id

    # Verify repository state
    persisted_src = repo.get_source(SYNTHETIC_TENANT, src_id)
    assert persisted_src is not None
    assert persisted_src.source_name == "source-lifecycle-01"

    # Verify source is fetchable via get_source
    fetched_src, err_fetch = service.get_source(SYNTHETIC_TENANT, src_id, context)
    assert err_fetch is None
    assert fetched_src is not None
    assert fetched_src.source_id == src_id

    # 2. Replay with exact same request_id & payload: REPLAYED
    res2, err2 = service.register_source(payload, context)
    assert err2 is None
    assert res2 is not None
    assert res2.result_kind == ResultKind.REPLAYED
    assert res2.source_id == src_id
    assert res2.revision == 1

    # 3. New request_id with duplicate source_name: DUPLICATE_SOURCE
    dup_payload = dict(payload)
    dup_payload["request_id"] = str(uuid.uuid4())
    res3, err3 = service.register_source(dup_payload, context)
    assert res3 is None
    assert err3 is not None
    assert err3.code == ErrorCode.DUPLICATE_SOURCE
    assert err3.field == "source_name"

    # 4. Same request_id with different payload: IDEMPOTENCY_CONFLICT
    conflict_payload = dict(payload)
    conflict_payload["connector_type"] = "mysql"
    res4, err4 = service.register_source(conflict_payload, context)
    assert res4 is None
    assert err4 is not None
    assert err4.code == ErrorCode.IDEMPOTENCY_CONFLICT

    # 5. Same request_id, but authorization revoked: PERMISSION_DENIED
    service.d_auth_decision = "DENY"
    res5, err5 = service.register_source(payload, context)
    assert res5 is None
    assert err5 is not None
    assert err5.code == ErrorCode.PERMISSION_DENIED


def test_a_m1_idempotency_asset_lifecycle() -> None:
    """AG-03: Import asset with idempotency replay, uniqueness, and conflict checks."""
    repo = InMemoryDataRepository()
    tx = MockTransaction()
    context = make_context()
    service = make_service(repository=repo, transaction=tx)

    src_id = str(uuid.uuid4())
    service.known_sources[src_id] = KnownSourceRecord(
        src_id, SYNTHETIC_TENANT, ClassificationType.ENTERPRISE_PRIVATE
    )

    req_id = str(uuid.uuid4())
    payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "asset_metadata": {
            "checksum_algorithm": "sha256",
            "checksum": "a" * 64,
            "origin_reference": "synthetic://datasets/asset-01.json",
            "origin_time": "2026-10-06T12:00:00Z",
            "original_version": "1.0.0",
            "processed_version": None,
            "parent_asset_id": None,
        },
    }

    # 1. First execution: CREATED
    res1, err1 = service.import_asset(payload, context)
    assert err1 is None
    assert res1 is not None
    assert res1.result_kind == ResultKind.CREATED
    assert res1.checksum_state == ChecksumState.DECLARED_UNVERIFIED
    assert res1.revision == 1
    asset_id = res1.asset_id
    lineage_id = res1.lineage_id

    # Verify repository state
    persisted_ast = repo.get_asset(SYNTHETIC_TENANT, asset_id)
    assert persisted_ast is not None
    assert persisted_ast.checksum == "a" * 64

    # Verify asset is fetchable via get_asset
    fetched_ast, err_fetch = service.get_asset(SYNTHETIC_TENANT, asset_id, context)
    assert err_fetch is None
    assert fetched_ast is not None
    assert fetched_ast.asset_id == asset_id

    # 2. Replay with exact same request_id & payload: REPLAYED
    res2, err2 = service.import_asset(payload, context)
    assert err2 is None
    assert res2 is not None
    assert res2.result_kind == ResultKind.REPLAYED
    assert res2.asset_id == asset_id
    assert res2.lineage_id == lineage_id

    # 3. New request_id with duplicate uniqueness tuple: DUPLICATE_ASSET
    dup_payload = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "asset_metadata": {
            "checksum_algorithm": "sha256",
            "checksum": "a" * 64,
            "origin_reference": "synthetic://datasets/asset-01.json",
            "origin_time": "2026-10-06T12:00:00Z",
            "original_version": "1.0.0",
            "processed_version": None,
            "parent_asset_id": None,
        },
    }
    res3, err3 = service.import_asset(dup_payload, context)
    assert res3 is None
    assert err3 is not None
    assert err3.code == ErrorCode.DUPLICATE_ASSET

    # 4. Same request_id with different payload (modified checksum): IDEMPOTENCY_CONFLICT
    conflict_payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "asset_metadata": {
            "checksum_algorithm": "sha256",
            "checksum": "b" * 64,
            "origin_reference": "synthetic://datasets/asset-01.json",
            "origin_time": "2026-10-06T12:00:00Z",
            "original_version": "1.0.0",
            "processed_version": None,
            "parent_asset_id": None,
        },
    }
    res4, err4 = service.import_asset(conflict_payload, context)
    assert res4 is None
    assert err4 is not None
    assert err4.code == ErrorCode.IDEMPOTENCY_CONFLICT

    # 5. Same request_id, but authorization revoked: PERMISSION_DENIED
    service.d_auth_decision = "DENY"
    res5, err5 = service.import_asset(payload, context)
    assert res5 is None
    assert err5 is not None
    assert err5.code == ErrorCode.PERMISSION_DENIED
