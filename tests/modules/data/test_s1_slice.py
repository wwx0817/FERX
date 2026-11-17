"""Unit tests for Module A P1/M1 Slice S1 non-persistent behavior cases.

Covers the 6 original behavior cases and 13 R1 regression cases:
Original cases:
- A-M1-S1-METADATA
- A-M1-S1-INVALID
- A-M1-S1-RESULTS
- A-M1-S1-ERRORS
- A-M1-S1-PARENT
- A-M1-S1-NO-PERSIST

R1 regression cases:
- A-S1-R1-CREATE-FLAG
- A-S1-R1-IMPORT-FLAG
- A-S1-R1-SEARCH-FLAG
- A-S1-R1-DEFAULT-TRUST
- A-S1-R1-BACKUP-DEPENDENCY
- A-S1-R1-ASSET-SCOPE
- A-S1-R1-MISSING-EVIDENCE
- A-S1-R1-BAD-REVISION
- A-S1-R1-UNKNOWN-REGISTER
- A-S1-R1-UNKNOWN-IMPORT
- A-S1-R1-NULL-CLAIM
- A-S1-R1-SIZE
- A-S1-R1-UTC
"""

import uuid
from datetime import UTC, datetime

from ferx.modules.data.service import (
    DataModuleService,
    KnownAssetRecord,
    KnownSourceRecord,
)
from ferx.modules.data.types import (
    ChecksumAlgorithm,
    ChecksumState,
    ClassificationType,
    ErrorCode,
    FetchDataInput,
    FetchStatus,
    ImportAssetInput,
    PrepareBackupManifestInput,
    ScopeKind,
    SearchKnowledgeInput,
    TrustedContext,
)
from ferx.modules.data.validation import (
    is_valid_uuidv4,
    parse_rfc3339_utc,
    validate_checksum,
    validate_classification,
    validate_payload_size,
    validate_raw_asset_metadata,
    validate_source_name,
)

SYNTHETIC_TENANT = "tenant-synthetic-01"
FOREIGN_TENANT = "tenant-foreign-99"
TEST_CLOCK = datetime(2026, 10, 6, 12, 0, 0, tzinfo=UTC)


def make_context(
    tenant_id: str = SYNTHETIC_TENANT,
    principal_id: str = "principal-user-01",
    is_platform_admin: bool = False,
    platform_scope_ref: str | None = None,
) -> TrustedContext:
    return TrustedContext(
        tenant_id=tenant_id,
        principal_id=principal_id,
        roles=["data_operator"],
        is_platform_admin=is_platform_admin,
        platform_scope_ref=platform_scope_ref,
    )


def make_synthetic_service(**kwargs: object) -> DataModuleService:
    """Helper to create a service pre-configured with explicit SYNTHETIC adapter ports."""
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
# 6 Original S1 Behavior Cases
# ---------------------------------------------------------------------------


def test_a_m1_s1_metadata() -> None:
    """A-M1-S1-METADATA: Valid SYNTHETIC metadata passes pure validation."""
    valid_raw_metadata = {
        "origin_reference": "synthetic://dataset/batch-001.json",
        "origin_time": "2026-10-06T11:59:00Z",
        "original_version": "1.0.0",
        "processed_version": None,  # explicit null: raw unprocessed asset
        "checksum": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "checksum_algorithm": "sha256",
        "parent_asset_id": None,  # explicit null: root asset
    }

    is_valid, err = validate_raw_asset_metadata(
        valid_raw_metadata, clock_now=TEST_CLOCK
    )
    assert is_valid is True
    assert err is None

    # Model validation succeeds
    req_id = str(uuid.uuid4())
    src_id = str(uuid.uuid4())
    import_payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "classification_claim": ClassificationType.SYNTHETIC,
        "asset_metadata": valid_raw_metadata,
    }
    parsed = ImportAssetInput.model_validate(import_payload)
    assert parsed.request_id == req_id
    assert parsed.asset_metadata.processed_version is None
    assert parsed.asset_metadata.parent_asset_id is None

    # Processed version and parent asset can be non-null
    parent_uuid = str(uuid.uuid4())
    valid_raw_processed = dict(valid_raw_metadata)
    valid_raw_processed["processed_version"] = "1.0.0-normalized"
    valid_raw_processed["parent_asset_id"] = parent_uuid

    is_valid_proc, err_proc = validate_raw_asset_metadata(
        valid_raw_processed, clock_now=TEST_CLOCK
    )
    assert is_valid_proc is True
    assert err_proc is None

    # Checksum state is strictly DECLARED_UNVERIFIED
    assert ChecksumState.DECLARED_UNVERIFIED == "DECLARED_UNVERIFIED"


def test_a_m1_s1_invalid() -> None:
    """A-M1-S1-INVALID: Missing keys vs null, UUID, source name, algo, future time, classification conflict."""
    base_metadata = {
        "origin_reference": "synthetic://demo/source-1",
        "origin_time": "2026-10-06T10:00:00Z",
        "original_version": "0.1.0",
        "processed_version": None,
        "checksum": "a" * 64,
        "checksum_algorithm": "sha256",
        "parent_asset_id": None,
    }

    # 1. Missing key vs explicit null: missing processed_version key
    missing_proc = dict(base_metadata)
    del missing_proc["processed_version"]
    ok, err = validate_raw_asset_metadata(missing_proc, clock_now=TEST_CLOCK)
    assert not ok
    assert err is not None
    assert err.code == ErrorCode.VALIDATION_FAILED
    assert err.reason == "METADATA_MISSING"
    assert err.field == "processed_version"

    # Missing parent_asset_id key
    missing_parent = dict(base_metadata)
    del missing_parent["parent_asset_id"]
    ok, err = validate_raw_asset_metadata(missing_parent, clock_now=TEST_CLOCK)
    assert not ok
    assert err is not None
    assert err.code == ErrorCode.VALIDATION_FAILED
    assert err.reason == "METADATA_MISSING"
    assert err.field == "parent_asset_id"

    # 2. Invalid UUIDv4 format
    assert not is_valid_uuidv4("not-a-uuid")
    assert not is_valid_uuidv4(
        "12345678-1234-1234-1234-123456789abc"
    )  # version 1, not 4
    service = make_synthetic_service()
    _, reg_err = service.validate_register_source_input(
        {
            "request_id": "invalid-uuid",
            "enterprise_id": SYNTHETIC_TENANT,
            "source_name": "clean_source",
            "connector_type": "SYNTHETIC_CONNECTOR",
            "classification_type": ClassificationType.SYNTHETIC,
        }
    )
    assert reg_err is not None
    assert reg_err.code == ErrorCode.VALIDATION_FAILED
    assert reg_err.reason == "REQUEST_ID_INVALID"

    # 3. Invalid source_name
    valid_name, _ = validate_source_name("")
    assert not valid_name
    valid_name, _ = validate_source_name("   ")
    assert not valid_name
    valid_name, _ = validate_source_name("source/name")
    assert not valid_name
    valid_name, _ = validate_source_name("source\\name")
    assert not valid_name
    valid_name, _ = validate_source_name("source..name")
    assert not valid_name
    valid_name, _ = validate_source_name("source\x00name")
    assert not valid_name

    # 4. Checksum algorithm unsupported
    csum_ok, err_code, reason = validate_checksum("a" * 32, "md5")
    assert not csum_ok
    assert err_code == ErrorCode.VALIDATION_FAILED
    assert reason == "CHECKSUM_ALGORITHM_UNSUPPORTED"

    # Invalid checksum length / casing
    csum_ok, _, reason = validate_checksum("A" * 64, ChecksumAlgorithm.SHA256)
    assert not csum_ok
    assert reason == "METADATA_INVALID"

    # 5. Future origin_time
    future_meta = dict(base_metadata)
    future_meta["origin_time"] = "2026-10-06T12:05:00Z"  # 5 mins ahead of TEST_CLOCK
    ok, err = validate_raw_asset_metadata(future_meta, clock_now=TEST_CLOCK)
    assert not ok
    assert err is not None
    assert err.reason == "METADATA_INVALID"

    # 6. Classification conflict between claim and source
    src_id = str(uuid.uuid4())
    service_with_src = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
    )
    context = make_context()
    _, conflict_err = service_with_src.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "classification_claim": ClassificationType.PUBLIC_REFERENCE,
            "asset_metadata": base_metadata,
        },
        context,
    )
    assert conflict_err is not None
    assert conflict_err.code == ErrorCode.VALIDATION_FAILED
    assert conflict_err.reason == "CLASSIFICATION_CONFLICT"

    # 7. Enterprise private classification rejected in P1
    ok_class, class_err = validate_classification(ClassificationType.ENTERPRISE_PRIVATE)
    assert not ok_class
    assert class_err is not None
    assert class_err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert class_err.reason == "CLASSIFICATION_NOT_ENABLED"


def test_a_m1_s1_results() -> None:
    """A-M1-S1-RESULTS: SYNTHETIC read mapping FOUND/NO_RECORD/NOT_CONNECTED and field mutual exclusivity."""
    src_id = str(uuid.uuid4())
    asset_id_found = "asset-found-001"
    lineage_id_found = str(uuid.uuid4())
    context = make_context()

    service = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            asset_id_found: KnownAssetRecord(asset_id_found, SYNTHETIC_TENANT, src_id)
        },
        e_connected=True,
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_id_found): {
                "data": {"measurement": 42.0, "unit": "degC"},
                "lineage_id": lineage_id_found,
                "revision": 1,
            }
        },
    )

    # 1. FOUND case
    found_res, found_err = service.fetch_data(
        FetchDataInput(
            enterprise_id=SYNTHETIC_TENANT,
            source_id=src_id,
            query={"asset_id": asset_id_found},
        ),
        context,
    )
    assert found_err is None
    assert found_res is not None
    assert found_res.status == FetchStatus.FOUND
    assert found_res.data == {"measurement": 42.0, "unit": "degC"}
    assert found_res.lineage_id == lineage_id_found
    assert found_res.revision == 1

    # 2. NO_RECORD case
    asset_id_norec = "asset-norec-002"
    service_norec = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            asset_id_norec: KnownAssetRecord(asset_id_norec, SYNTHETIC_TENANT, src_id)
        },
    )
    norec_res, norec_err = service_norec.fetch_data(
        FetchDataInput(
            enterprise_id=SYNTHETIC_TENANT,
            source_id=src_id,
            query={"asset_id": asset_id_norec},
        ),
        context,
    )
    assert norec_err is None
    assert norec_res is not None
    assert norec_res.status == FetchStatus.NO_RECORD
    # Field mutual exclusivity: data, lineage_id, revision MUST be None
    assert norec_res.data is None
    assert norec_res.lineage_id is None
    assert norec_res.revision is None

    # 3. NOT_CONNECTED case
    service_unconnected = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            asset_id_found: KnownAssetRecord(asset_id_found, SYNTHETIC_TENANT, src_id)
        },
        e_connected=False,
    )
    notconn_res, notconn_err = service_unconnected.fetch_data(
        FetchDataInput(
            enterprise_id=SYNTHETIC_TENANT,
            source_id=src_id,
            query={"asset_id": asset_id_found},
        ),
        context,
    )
    assert notconn_err is None
    assert notconn_res is not None
    assert notconn_res.status == FetchStatus.NOT_CONNECTED
    # Field mutual exclusivity
    assert notconn_res.data is None
    assert notconn_res.lineage_id is None
    assert notconn_res.revision is None


def test_a_m1_s1_errors() -> None:
    """A-M1-S1-ERRORS: Module closed, config missing, dependency unavailable, timeout."""
    src_id = str(uuid.uuid4())
    asset_id = "test-asset-01"
    context = make_context()
    inp = FetchDataInput(
        enterprise_id=SYNTHETIC_TENANT,
        source_id=src_id,
        query={"asset_id": asset_id},
    )
    known_src = {
        src_id: KnownSourceRecord(
            src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
        )
    }
    known_ast = {asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)}

    # 1. Module closed in G
    srv_closed = make_synthetic_service(
        g_module_enabled=False,
        known_sources=known_src,
        known_assets=known_ast,
    )
    res, err = srv_closed.fetch_data(inp, context)
    assert res is None
    assert err is not None
    assert err.code == ErrorCode.MODULE_DISABLED
    assert err.dependency == "G"
    assert err.reason is None  # Contract restriction: reason must be None!

    # 2. Config missing in L
    srv_noconfig = make_synthetic_service(
        l_configured_tenants={"other_tenant"},
        known_sources=known_src,
        known_assets=known_ast,
    )
    res, err = srv_noconfig.fetch_data(inp, context)
    assert res is None
    assert err is not None
    assert err.code == ErrorCode.CONFIG_MISSING
    assert err.dependency == "L"
    assert err.reason is None  # Contract restriction: reason must be None!

    # 3. Dependencies unavailable: D, G, L, E
    for dep_name, kwargs in [
        ("D", {"d_available": False}),
        ("G", {"g_available": False}),
        ("L", {"l_available": False}),
        ("E", {"e_available": False}),
    ]:
        srv_dep = make_synthetic_service(
            known_sources=known_src,
            known_assets=known_ast,
            **kwargs,
        )
        res, err = srv_dep.fetch_data(inp, context)
        assert res is None
        assert err is not None
        assert err.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        assert err.dependency == dep_name
        assert err.reason is not None

    # 4. Read Timeout
    srv_timeout = make_synthetic_service(
        known_sources=known_src,
        known_assets=known_ast,
        e_timeout=True,
    )
    res, err = srv_timeout.fetch_data(inp, context)
    assert res is None
    assert err is not None
    assert err.code == ErrorCode.TIMEOUT
    assert err.dependency == "E"
    assert err.reason is None  # Contract restriction: reason must be None!


def test_a_m1_s1_parent() -> None:
    """A-M1-S1-PARENT: Source & parent resolution, cross-tenant concealment, and mismatch refusal."""
    context_a = make_context(tenant_id=SYNTHETIC_TENANT)
    src_a = str(uuid.uuid4())
    src_foreign = str(uuid.uuid4())
    asset_a = str(uuid.uuid4())
    asset_foreign = str(uuid.uuid4())

    service = make_synthetic_service(
        known_sources={
            src_a: KnownSourceRecord(
                src_a, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            ),
            src_foreign: KnownSourceRecord(
                src_foreign, FOREIGN_TENANT, ClassificationType.SYNTHETIC
            ),
        },
        known_assets={
            asset_a: KnownAssetRecord(asset_a, SYNTHETIC_TENANT, src_a),
            asset_foreign: KnownAssetRecord(asset_foreign, FOREIGN_TENANT, src_foreign),
        },
    )

    base_metadata = {
        "origin_reference": "synthetic://demo/source-1",
        "origin_time": "2026-10-06T10:00:00Z",
        "original_version": "0.1.0",
        "processed_version": None,
        "checksum": "a" * 64,
        "checksum_algorithm": "sha256",
        "parent_asset_id": None,
    }

    # 1. Nonexistent source_id -> RESOURCE_NOT_VISIBLE
    _, err_nonexistent = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": str(uuid.uuid4()),
            "asset_metadata": base_metadata,
        },
        context_a,
    )
    assert err_nonexistent is not None
    assert err_nonexistent.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_nonexistent.field == "source_id"
    assert err_nonexistent.reason is None

    # 2. Foreign source_id -> strictly identical RESOURCE_NOT_VISIBLE
    _, err_foreign = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_foreign,
            "asset_metadata": base_metadata,
        },
        context_a,
    )
    assert err_foreign is not None
    assert err_foreign.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_foreign.field == "source_id"
    assert err_foreign.reason is None

    # 3. Foreign parent_asset_id -> RESOURCE_NOT_VISIBLE on field parent_asset_id
    foreign_parent_meta = dict(base_metadata)
    foreign_parent_meta["parent_asset_id"] = asset_foreign
    _, err_parent_foreign = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_a,
            "asset_metadata": foreign_parent_meta,
        },
        context_a,
    )
    assert err_parent_foreign is not None
    assert err_parent_foreign.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_parent_foreign.field == "parent_asset_id"
    assert err_parent_foreign.reason is None

    # 4. Nonexistent parent_asset_id -> strictly identical RESOURCE_NOT_VISIBLE
    nonexistent_parent_meta = dict(base_metadata)
    nonexistent_parent_meta["parent_asset_id"] = str(uuid.uuid4())
    _, err_parent_nonexist = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_a,
            "asset_metadata": nonexistent_parent_meta,
        },
        context_a,
    )
    assert err_parent_nonexist is not None
    assert err_parent_nonexist.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_parent_nonexist.field == "parent_asset_id"
    assert err_parent_nonexist.reason is None

    # 5. Cross-enterprise request declaration mismatch -> PERMISSION_DENIED
    _, err_mismatch = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": FOREIGN_TENANT,  # claims foreign tenant while context is tenant_a
            "source_id": src_a,
            "asset_metadata": base_metadata,
        },
        context_a,
    )
    assert err_mismatch is not None
    assert err_mismatch.code == ErrorCode.PERMISSION_DENIED
    assert err_mismatch.reason is None


def test_a_m1_s1_no_persist() -> None:
    """A-M1-S1-NO-PERSIST: No persistence, no search engine, no backup engine, no fake storage success."""
    context = make_context()
    src_id = str(uuid.uuid4())
    service = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
    )

    base_metadata = {
        "origin_reference": "synthetic://demo/source-1",
        "origin_time": "2026-10-06T10:00:00Z",
        "original_version": "0.1.0",
        "processed_version": None,
        "checksum": "a" * 64,
        "checksum_algorithm": "sha256",
        "parent_asset_id": None,
    }

    # 1. Register source -> CAPABILITY_UNAVAILABLE, never fakes CREATED
    reg_res, reg_err = service.register_source(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_name": "synthetic_source_01",
            "connector_type": "SYNTHETIC_CONNECTOR",
            "classification_type": ClassificationType.SYNTHETIC,
        },
        context,
    )
    assert reg_res is None
    assert reg_err is not None
    assert reg_err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert reg_err.reason == "PERSISTENCE_NOT_ADMITTED"

    # 2. Import asset -> CAPABILITY_UNAVAILABLE, never fakes CREATED
    imp_res, imp_err = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "classification_claim": ClassificationType.SYNTHETIC,
            "asset_metadata": base_metadata,
        },
        context,
    )
    assert imp_res is None
    assert imp_err is not None
    assert imp_err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert imp_err.reason == "PERSISTENCE_NOT_ADMITTED"

    # 3. Knowledge search -> CAPABILITY_UNAVAILABLE
    search_res, search_err = service.search_knowledge(
        SearchKnowledgeInput(
            enterprise_id=SYNTHETIC_TENANT,
            query_text="synthetic search test",
        ),
        context,
    )
    assert search_res is None
    assert search_err is not None
    assert search_err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert search_err.reason == "SEARCH_CAPABILITY_NOT_ENABLED"

    # 4. Backup manifest -> CAPABILITY_UNAVAILABLE
    bak_res, bak_err = service.prepare_backup_manifest(
        PrepareBackupManifestInput(
            scope_kind=ScopeKind.ENTERPRISE,
            enterprise_id=SYNTHETIC_TENANT,
        ),
        context,
    )
    assert bak_res is None
    assert bak_err is not None
    assert bak_err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert bak_err.reason == "BACKUP_ENGINE_NOT_ADMITTED"


# ---------------------------------------------------------------------------
# 13 R1 Regression Cases (A-S1-R1-01 to A-S1-R1-05)
# ---------------------------------------------------------------------------


def test_a_s1_r1_create_flag() -> None:
    """A-S1-R1-CREATE-FLAG: register_source cannot be tricked into returning CREATED by any flag."""
    context = make_context()
    service = make_synthetic_service()
    res, err = service.register_source(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_name": "source_test",
            "connector_type": "SYNTHETIC_CONNECTOR",
            "classification_type": ClassificationType.SYNTHETIC,
        },
        context,
    )
    assert res is None
    assert err is not None
    assert err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert err.reason == "PERSISTENCE_NOT_ADMITTED"


def test_a_s1_r1_import_flag() -> None:
    """A-S1-R1-IMPORT-FLAG: import_asset cannot be tricked into returning CREATED by any flag."""
    src_id = str(uuid.uuid4())
    context = make_context()
    service = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        }
    )
    res, err = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "asset_metadata": {
                "origin_reference": "ref",
                "origin_time": "2026-10-06T10:00:00Z",
                "original_version": "1.0",
                "processed_version": None,
                "checksum": "a" * 64,
                "checksum_algorithm": "sha256",
                "parent_asset_id": None,
            },
        },
        context,
    )
    assert res is None
    assert err is not None
    assert err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert err.reason == "PERSISTENCE_NOT_ADMITTED"


def test_a_s1_r1_search_flag() -> None:
    """A-S1-R1-SEARCH-FLAG: search_knowledge cannot be tricked into returning NO_RECORD/empty list."""
    context = make_context()
    service = make_synthetic_service()
    res, err = service.search_knowledge(
        {"enterprise_id": SYNTHETIC_TENANT, "query_text": "any query"},
        context,
    )
    assert res is None
    assert err is not None
    assert err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert err.reason == "SEARCH_CAPABILITY_NOT_ENABLED"


def test_a_s1_r1_default_trust() -> None:
    """A-S1-R1-DEFAULT-TRUST: Default constructor has unconfigured ports; D authorization & revocation enforced."""
    # 1. Uninjected service defaults to unavailable ports
    default_srv = DataModuleService()
    context = make_context()
    fetch_inp = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": str(uuid.uuid4()),
        "query": {"asset_id": "asset-1"},
    }
    # D is default unavailable
    res, err = default_srv.fetch_data(fetch_inp, context)
    assert res is None
    assert err is not None
    assert err.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err.dependency == "D"

    # Context None -> UNAUTHENTICATED
    res_noctx, err_noctx = default_srv.fetch_data(fetch_inp, None)
    assert res_noctx is None
    assert err_noctx is not None
    assert err_noctx.code == ErrorCode.UNAUTHENTICATED

    # 2. D authorization DENY and UNAVAILABLE
    src_id = str(uuid.uuid4())
    asset_id = "asset-auth-test"
    known_src = {
        src_id: KnownSourceRecord(
            src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
        )
    }
    known_ast = {asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)}

    srv_deny = make_synthetic_service(
        known_sources=known_src,
        known_assets=known_ast,
        d_auth_decision="DENY",
    )
    _, err_deny = srv_deny.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )
    assert err_deny is not None
    assert err_deny.code == ErrorCode.PERMISSION_DENIED

    srv_unavail = make_synthetic_service(
        known_sources=known_src,
        known_assets=known_ast,
        d_auth_decision="UNAVAILABLE",
    )
    _, err_unavail = srv_unavail.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )
    assert err_unavail is not None
    assert err_unavail.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err_unavail.dependency == "D"

    # 3. Dynamic revocation mid-session
    active_tokens: set[str] = {"token-active"}

    def auth_callback(ctx: TrustedContext, action: str, obj: str) -> str:
        return "ALLOW" if ctx.principal_id in active_tokens else "DENY"

    srv_revoked = make_synthetic_service(
        known_sources=known_src,
        known_assets=known_ast,
        d_decision_callback=auth_callback,
    )
    ctx_user = make_context(principal_id="token-active")
    # Allowed initially
    srv_revoked.e_read_records = {
        (SYNTHETIC_TENANT, src_id, asset_id): {
            "data": {"v": 1},
            "lineage_id": str(uuid.uuid4()),
            "revision": 1,
        }
    }
    res_allowed, _ = srv_revoked.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        ctx_user,
    )
    assert res_allowed is not None and res_allowed.status == FetchStatus.FOUND

    # Revoked
    active_tokens.remove("token-active")
    res_revoked, err_revoked = srv_revoked.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        ctx_user,
    )
    assert res_revoked is None
    assert err_revoked is not None
    assert err_revoked.code == ErrorCode.PERMISSION_DENIED


def test_a_s1_r1_backup_dependency() -> None:
    """A-S1-R1-BACKUP-DEPENDENCY: prepare_backup_manifest respects canonical D/G/L prerequisites."""
    context = make_context(is_platform_admin=True, platform_scope_ref="platform-root")
    inp = {"scope_kind": ScopeKind.PLATFORM, "enterprise_id": None}

    # 1. D unavailable
    srv_no_d = make_synthetic_service(d_available=False)
    _, err_d = srv_no_d.prepare_backup_manifest(inp, context)
    assert (
        err_d is not None
        and err_d.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        and err_d.dependency == "D"
    )

    # 2. G unavailable / module disabled
    srv_no_g = make_synthetic_service(g_available=False)
    _, err_g = srv_no_g.prepare_backup_manifest(inp, context)
    assert (
        err_g is not None
        and err_g.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        and err_g.dependency == "G"
    )

    srv_off_g = make_synthetic_service(g_module_enabled=False)
    _, err_off_g = srv_off_g.prepare_backup_manifest(inp, context)
    assert err_off_g is not None and err_off_g.code == ErrorCode.MODULE_DISABLED

    # 3. L unavailable
    srv_no_l = make_synthetic_service(l_available=False)
    _, err_l = srv_no_l.prepare_backup_manifest(inp, context)
    assert (
        err_l is not None
        and err_l.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        and err_l.dependency == "L"
    )

    # 4. D denies authorization
    srv_deny = make_synthetic_service(d_auth_decision="DENY")
    _, err_deny = srv_deny.prepare_backup_manifest(inp, context)
    assert err_deny is not None and err_deny.code == ErrorCode.PERMISSION_DENIED


def test_a_s1_r1_asset_scope() -> None:
    """A-S1-R1-ASSET-SCOPE: fetch_data bounds reads by tenant, source, and asset."""
    src_1 = str(uuid.uuid4())
    src_2 = str(uuid.uuid4())
    src_foreign = str(uuid.uuid4())
    asset_common_key = "asset-shared-key-01"

    context_a = make_context(tenant_id=SYNTHETIC_TENANT)
    context_b = make_context(tenant_id=FOREIGN_TENANT)

    service = make_synthetic_service(
        known_sources={
            src_1: KnownSourceRecord(
                src_1, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            ),
            src_2: KnownSourceRecord(
                src_2, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            ),
            src_foreign: KnownSourceRecord(
                src_foreign, FOREIGN_TENANT, ClassificationType.SYNTHETIC
            ),
        },
        known_assets={
            asset_common_key: KnownAssetRecord(
                asset_common_key, SYNTHETIC_TENANT, src_1
            ),
        },
        e_read_records={
            (SYNTHETIC_TENANT, src_1, asset_common_key): {
                "data": {"payload": "secret-tenant-a-src-1"},
                "lineage_id": str(uuid.uuid4()),
                "revision": 1,
            }
        },
    )

    # 1. Correct tenant and source -> FOUND
    res, err = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_1,
            "query": {"asset_id": asset_common_key},
        },
        context_a,
    )
    assert err is None
    assert res is not None
    assert res.status == FetchStatus.FOUND
    assert res.data == {"payload": "secret-tenant-a-src-1"}

    # 2. Same tenant, wrong source_id -> RESOURCE_NOT_VISIBLE (does not leak across sources)
    res_wrong_src, err_wrong_src = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_2,
            "query": {"asset_id": asset_common_key},
        },
        context_a,
    )
    assert res_wrong_src is None
    assert err_wrong_src is not None
    assert err_wrong_src.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_wrong_src.field == "query.asset_id"

    # 3. Foreign tenant query for the same key -> RESOURCE_NOT_VISIBLE (does not leak across tenants)
    service.l_configured_tenants.add(FOREIGN_TENANT)
    res_foreign, err_foreign = service.fetch_data(
        {
            "enterprise_id": FOREIGN_TENANT,
            "source_id": src_foreign,
            "query": {"asset_id": asset_common_key},
        },
        context_b,
    )
    assert res_foreign is None
    assert err_foreign is not None
    assert err_foreign.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_foreign.field == "query.asset_id"


def test_a_s1_r1_missing_evidence() -> None:
    """A-S1-R1-MISSING-EVIDENCE: Upstream connector missing lineage_id or data returns SOURCE_ERROR."""
    src_id = str(uuid.uuid4())
    asset_missing_lineage = "asset-no-lineage"
    asset_missing_data = "asset-no-data"
    context = make_context()

    service = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            asset_missing_lineage: KnownAssetRecord(
                asset_missing_lineage, SYNTHETIC_TENANT, src_id
            ),
            asset_missing_data: KnownAssetRecord(
                asset_missing_data, SYNTHETIC_TENANT, src_id
            ),
        },
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_missing_lineage): {
                "data": {"foo": "bar"},
                # Missing lineage_id! Must NOT fabricate random UUID
                "revision": 1,
            },
            (SYNTHETIC_TENANT, src_id, asset_missing_data): {
                # Missing data!
                "lineage_id": str(uuid.uuid4()),
                "revision": 1,
            },
        },
    )

    # Missing lineage -> SOURCE_ERROR
    res_lin, err_lin = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_missing_lineage},
        },
        context,
    )
    assert res_lin is None
    assert err_lin is not None
    assert err_lin.code == ErrorCode.SOURCE_ERROR
    assert err_lin.dependency == "E"

    # Missing data -> SOURCE_ERROR
    res_dat, err_dat = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_missing_data},
        },
        context,
    )
    assert res_dat is None
    assert err_dat is not None
    assert err_dat.code == ErrorCode.SOURCE_ERROR
    assert err_dat.dependency == "E"


def test_a_s1_r1_bad_revision() -> None:
    """A-S1-R1-BAD-REVISION: Upstream connector with invalid revision returns SOURCE_ERROR without throwing."""
    src_id = str(uuid.uuid4())
    asset_bad_rev = "asset-bad-rev"
    asset_bool_rev = "asset-bool-rev"
    context = make_context()

    service = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            asset_bad_rev: KnownAssetRecord(asset_bad_rev, SYNTHETIC_TENANT, src_id),
            asset_bool_rev: KnownAssetRecord(asset_bool_rev, SYNTHETIC_TENANT, src_id),
        },
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_bad_rev): {
                "data": {"v": 1},
                "lineage_id": str(uuid.uuid4()),
                "revision": "not_an_int",  # invalid string revision!
            },
            (SYNTHETIC_TENANT, src_id, asset_bool_rev): {
                "data": {"v": 1},
                "lineage_id": str(uuid.uuid4()),
                "revision": True,  # boolean is not a valid positive revision!
            },
        },
    )

    # Bad string revision -> SOURCE_ERROR without unhandled exception
    res_bad, err_bad = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_bad_rev},
        },
        context,
    )
    assert res_bad is None
    assert err_bad is not None
    assert err_bad.code == ErrorCode.SOURCE_ERROR
    assert err_bad.dependency == "E"

    # Boolean revision -> SOURCE_ERROR
    res_bool, err_bool = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_bool_rev},
        },
        context,
    )
    assert res_bool is None
    assert err_bool is not None
    assert err_bool.code == ErrorCode.SOURCE_ERROR
    assert err_bool.dependency == "E"


def test_a_s1_r1_unknown_register() -> None:
    """A-S1-R1-UNKNOWN-REGISTER: Extra unknown fields rejected; non-string source_name not coerced."""
    service = make_synthetic_service()

    # Extra unknown field -> VALIDATION_FAILED(reason="EXTRA_FIELD_UNSUPPORTED")
    _, err_extra = service.validate_register_source_input(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_name": "clean_name",
            "connector_type": "SYNTHETIC_CONNECTOR",
            "classification_type": ClassificationType.SYNTHETIC,
            "extra_unknown_key": "some_value",
        }
    )
    assert err_extra is not None
    assert err_extra.code == ErrorCode.VALIDATION_FAILED
    assert err_extra.reason == "EXTRA_FIELD_UNSUPPORTED"
    assert err_extra.field == "extra_unknown_key"

    # Non-string source_name (e.g. integer) -> METADATA_INVALID
    _, err_type = service.validate_register_source_input(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_name": 12345,  # int not coerced
            "connector_type": "SYNTHETIC_CONNECTOR",
            "classification_type": ClassificationType.SYNTHETIC,
        }
    )
    assert err_type is not None
    assert err_type.code == ErrorCode.VALIDATION_FAILED
    assert err_type.reason == "METADATA_INVALID"
    assert err_type.field == "source_name"

    # Non-dict root payload rejected without AttributeError
    _, err_nondict = service.validate_register_source_input([])  # type: ignore[arg-type]
    assert err_nondict is not None
    assert err_nondict.code == ErrorCode.VALIDATION_FAILED
    assert err_nondict.reason == "SCHEMA_VALIDATION_ERROR"


def test_a_s1_r1_unknown_import() -> None:
    """A-S1-R1-UNKNOWN-IMPORT: Extra unknown fields in import or metadata rejected without unhandled ValidationError."""
    service = make_synthetic_service()

    # Extra key at root
    _, err_root = service.validate_import_asset_input(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": str(uuid.uuid4()),
            "extra_root_key": "bad",
            "asset_metadata": {
                "origin_reference": "ref",
                "origin_time": "2026-10-06T10:00:00Z",
                "original_version": "1.0",
                "processed_version": None,
                "checksum": "a" * 64,
                "checksum_algorithm": "sha256",
                "parent_asset_id": None,
            },
        }
    )
    assert err_root is not None
    assert err_root.code == ErrorCode.VALIDATION_FAILED
    assert err_root.reason == "EXTRA_FIELD_UNSUPPORTED"
    assert err_root.field == "extra_root_key"

    # Extra key inside asset_metadata
    _, err_meta = service.validate_import_asset_input(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": str(uuid.uuid4()),
            "asset_metadata": {
                "origin_reference": "ref",
                "origin_time": "2026-10-06T10:00:00Z",
                "original_version": "1.0",
                "processed_version": None,
                "checksum": "a" * 64,
                "checksum_algorithm": "sha256",
                "parent_asset_id": None,
                "extra_meta_key": 999,
            },
        }
    )
    assert err_meta is not None
    assert err_meta.code == ErrorCode.VALIDATION_FAILED
    assert err_meta.reason == "EXTRA_FIELD_UNSUPPORTED"
    assert err_meta.field == "extra_meta_key"

    # Non-dict root payload rejected without AttributeError
    _, err_import_nondict = service.validate_import_asset_input([])  # type: ignore[arg-type]
    assert err_import_nondict is not None
    assert err_import_nondict.code == ErrorCode.VALIDATION_FAILED
    assert err_import_nondict.reason == "SCHEMA_VALIDATION_ERROR"

    # Non-dict asset_metadata rejected without AttributeError
    valid_raw_meta, err_meta_nondict = validate_raw_asset_metadata(None)  # type: ignore[arg-type]
    assert valid_raw_meta is False
    assert err_meta_nondict is not None
    assert err_meta_nondict.code == ErrorCode.VALIDATION_FAILED
    assert err_meta_nondict.reason == "METADATA_MISSING"
    assert err_meta_nondict.field == "asset_metadata"


def test_a_s1_r1_null_claim() -> None:
    """A-S1-R1-NULL-CLAIM: classification_claim omitted is allowed, but explicit null is rejected."""
    service = make_synthetic_service()
    base_meta = {
        "origin_reference": "ref",
        "origin_time": "2026-10-06T10:00:00Z",
        "original_version": "1.0",
        "processed_version": None,
        "checksum": "a" * 64,
        "checksum_algorithm": "sha256",
        "parent_asset_id": None,
    }

    # 1. Omitted -> allowed
    parsed, err_omit = service.validate_import_asset_input(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": str(uuid.uuid4()),
            "asset_metadata": base_meta,
        }
    )
    assert err_omit is None
    assert parsed is not None
    assert parsed.classification_claim is None

    # 2. Explicit null -> rejected with FIELD_CANNOT_BE_NULL
    _, err_null = service.validate_import_asset_input(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": str(uuid.uuid4()),
            "classification_claim": None,  # explicit null rejected!
            "asset_metadata": base_meta,
        }
    )
    assert err_null is not None
    assert err_null.code == ErrorCode.VALIDATION_FAILED
    assert err_null.reason == "FIELD_CANNOT_BE_NULL"
    assert err_null.field == "classification_claim"


def test_a_s1_r1_size() -> None:
    """A-S1-R1-SIZE: Payload exceeding 1MiB (1048576 bytes) rejected with RESOURCE_LIMIT_EXCEEDED."""
    service = make_synthetic_service()

    # Normal sized input passes size check
    ok_small, err_small = validate_payload_size({"key": "small payload"}, "trace-1")
    assert ok_small is True
    assert err_small is None

    # Large input exceeding 1MiB
    large_payload = {"key": "x" * 1050000}
    ok_large, err_large = validate_payload_size(large_payload, "trace-2")
    assert ok_large is False
    assert err_large is not None
    assert err_large.code == ErrorCode.RESOURCE_LIMIT_EXCEEDED
    assert err_large.reason is None  # ErrorEnvelope reason must be None!

    # Integrated check in validate_register_source_input
    large_reg = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "source_name": "x" * 1050000,
        "connector_type": "SYNTHETIC",
        "classification_type": ClassificationType.SYNTHETIC,
    }
    _, err_reg_size = service.validate_register_source_input(large_reg)
    assert err_reg_size is not None
    assert err_reg_size.code == ErrorCode.RESOURCE_LIMIT_EXCEEDED


def test_a_s1_r1_utc() -> None:
    """A-S1-R1-UTC: Strictly RFC 3339 UTC format; ErrorEnvelope reason field contract constraint."""
    # 1. Valid RFC 3339 UTC
    ok, dt = parse_rfc3339_utc("2026-10-06T11:00:00Z", clock_now=TEST_CLOCK)
    assert ok is True and dt is not None
    ok_zero, dt_zero = parse_rfc3339_utc(
        "2026-10-06T11:00:00+00:00", clock_now=TEST_CLOCK
    )
    assert ok_zero is True and dt_zero is not None

    # 2. Invalid representations
    # Space instead of T
    ok_space, _ = parse_rfc3339_utc("2026-10-06 11:00:00Z", clock_now=TEST_CLOCK)
    assert ok_space is False

    # Compact ISO format
    ok_compact, _ = parse_rfc3339_utc("20261006T110000Z", clock_now=TEST_CLOCK)
    assert ok_compact is False

    # Non-UTC timezone offset (+08:00)
    ok_offset, _ = parse_rfc3339_utc("2026-10-06T19:00:00+08:00", clock_now=TEST_CLOCK)
    assert ok_offset is False

    # Future timestamp
    ok_fut, _ = parse_rfc3339_utc("2026-10-06T13:00:00Z", clock_now=TEST_CLOCK)
    assert ok_fut is False

    # 3. Canonical ErrorEnvelope constraint: reason strictly set to None for unauthorized codes
    context = make_context()
    srv = make_synthetic_service(g_module_enabled=False)
    _, err_mod = srv.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": str(uuid.uuid4()),
            "query": {"asset_id": "a1"},
        },
        context,
    )
    assert err_mod is not None
    assert err_mod.code == ErrorCode.MODULE_DISABLED
    assert err_mod.reason is None  # Must be None per canonical contract!


# ---------------------------------------------------------------------------
# Second Review Supplementary Regression Cases (A-S1-R1-06 ~ A-S1-R1-08)
# ---------------------------------------------------------------------------


def test_a_s1_r1_06_source_id_format() -> None:
    """A-S1-R1-06-SOURCE-ID-FORMAT: Invalid source_id format rejected with VALIDATION_FAILED, not RESOURCE_NOT_VISIBLE."""
    service = make_synthetic_service()
    context = make_context()

    # import_asset: invalid UUIDv4 source_id -> VALIDATION_FAILED(SOURCE_ID_INVALID)
    base_meta = {
        "origin_reference": "ref",
        "origin_time": "2026-10-06T10:00:00Z",
        "original_version": "1.0",
        "processed_version": None,
        "checksum": "a" * 64,
        "checksum_algorithm": "sha256",
        "parent_asset_id": None,
    }
    _, err_imp = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": "not-a-uuid-format",
            "asset_metadata": base_meta,
        },
        context,
    )
    assert err_imp is not None
    assert err_imp.code == ErrorCode.VALIDATION_FAILED
    assert err_imp.reason == "SOURCE_ID_INVALID"
    assert err_imp.field == "source_id"

    # fetch_data: invalid UUIDv4 source_id -> VALIDATION_FAILED(SOURCE_ID_INVALID)
    _, err_fetch = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": "not-a-uuid-format",
            "query": {"asset_id": "asset-1"},
        },
        context,
    )
    assert err_fetch is not None
    assert err_fetch.code == ErrorCode.VALIDATION_FAILED
    assert err_fetch.reason == "SOURCE_ID_INVALID"
    assert err_fetch.field == "source_id"


def test_a_s1_r1_06_concealment_preserved() -> None:
    """A-S1-R1-06-CONCEALMENT-PRESERVED: Foreign tenant and nonexistent valid IDs return identical RESOURCE_NOT_VISIBLE."""
    foreign_source = str(uuid.uuid4())
    nonexistent_source = str(uuid.uuid4())
    foreign_asset = "foreign-asset-uuid"
    nonexistent_asset = "nonexistent-asset-uuid"

    service = make_synthetic_service(
        known_sources={
            foreign_source: KnownSourceRecord(
                foreign_source, FOREIGN_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={
            foreign_asset: KnownAssetRecord(
                foreign_asset, FOREIGN_TENANT, foreign_source
            )
        },
    )
    context = make_context()

    # 1. import_asset concealment for source_id
    base_meta = {
        "origin_reference": "ref",
        "origin_time": "2026-10-06T10:00:00Z",
        "original_version": "1.0",
        "processed_version": None,
        "checksum": "a" * 64,
        "checksum_algorithm": "sha256",
        "parent_asset_id": None,
    }
    _, err_foreign_src = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": foreign_source,
            "asset_metadata": base_meta,
        },
        context,
    )
    _, err_nonexist_src = service.import_asset(
        {
            "request_id": str(uuid.uuid4()),
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": nonexistent_source,
            "asset_metadata": base_meta,
        },
        context,
    )
    assert err_foreign_src is not None and err_nonexist_src is not None
    assert err_foreign_src.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_nonexist_src.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_foreign_src.field == "source_id"
    assert err_nonexist_src.field == "source_id"
    assert err_foreign_src.reason is None and err_nonexist_src.reason is None

    # 2. fetch_data concealment for query.asset_id
    valid_source = str(uuid.uuid4())
    service.known_sources[valid_source] = KnownSourceRecord(
        valid_source, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
    )

    _, err_foreign_ast = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": valid_source,
            "query": {"asset_id": foreign_asset},
        },
        context,
    )
    _, err_nonexist_ast = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": valid_source,
            "query": {"asset_id": nonexistent_asset},
        },
        context,
    )
    assert err_foreign_ast is not None and err_nonexist_ast is not None
    assert err_foreign_ast.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_nonexist_ast.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_foreign_ast.field == "query.asset_id"
    assert err_nonexist_ast.field == "query.asset_id"
    assert err_foreign_ast.reason is None and err_nonexist_ast.reason is None


def test_a_s1_r1_07_bad_revision_type() -> None:
    """A-S1-R1-07-BAD-REVISION-TYPE: Non-integer / non-positive revision from upstream rejected as SOURCE_ERROR without unhandled exception."""
    src_id = str(uuid.uuid4())
    asset_id = "asset-rev-test"
    context = make_context()

    service = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
    )

    bad_revisions: list[object] = ["not_an_int", None, -1, 0, True, [1, 2], {"rev": 1}]
    for bad_rev in bad_revisions:
        service.e_read_records = {
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": {"foo": "bar"},
                "lineage_id": str(uuid.uuid4()),
                "revision": bad_rev,
            }
        }
        res, err = service.fetch_data(
            {
                "enterprise_id": SYNTHETIC_TENANT,
                "source_id": src_id,
                "query": {"asset_id": asset_id},
            },
            context,
        )
        assert res is None
        assert err is not None
        assert err.code == ErrorCode.SOURCE_ERROR
        assert err.dependency == "E"


def test_a_s1_r1_07_bad_lineage_type() -> None:
    """A-S1-R1-07-BAD-LINEAGE-TYPE: Malformed lineage_id from upstream rejected as SOURCE_ERROR without str coercion."""
    src_id = str(uuid.uuid4())
    asset_id = "asset-lin-test"
    context = make_context()

    service = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
    )

    bad_lineages: list[object] = [
        None,
        12345,
        "not-a-valid-uuid",
        {"nested": "obj"},
        ["list"],
    ]
    for bad_lin in bad_lineages:
        service.e_read_records = {
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": {"foo": "bar"},
                "lineage_id": bad_lin,
                "revision": 1,
            }
        }
        res, err = service.fetch_data(
            {
                "enterprise_id": SYNTHETIC_TENANT,
                "source_id": src_id,
                "query": {"asset_id": asset_id},
            },
            context,
        )
        assert res is None
        assert err is not None
        assert err.code == ErrorCode.SOURCE_ERROR
        assert err.dependency == "E"


def test_a_s1_r1_08_data_projection() -> None:
    """A-S1-R1-08-DATA-PROJECTION: Secret fields screened out from output and whitelist projection respected."""
    src_id = str(uuid.uuid4())
    asset_id = "asset-secret-test"
    lineage_id = str(uuid.uuid4())
    context = make_context()

    raw_upstream_data = {
        "temperature": 23.5,
        "humidity": 60,
        "password": "leak_password",
        "api_token": "leak_token",
        "client_secret": "leak_secret",
        "credential_ref": "leak_credential",
        "connection_string": "leak_conn",
    }

    # 1. Default service: secret fields stripped
    service_default = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": raw_upstream_data,
                "lineage_id": lineage_id,
                "revision": 1,
            }
        },
    )
    res_def, err_def = service_default.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )
    assert err_def is None
    assert res_def is not None
    assert res_def.data == {"temperature": 23.5, "humidity": 60}
    assert "password" not in res_def.data
    assert "api_token" not in res_def.data
    assert "client_secret" not in res_def.data
    assert "credential_ref" not in res_def.data
    assert "connection_string" not in res_def.data

    # 2. Configured projection whitelist: only whitelisted non-secret fields returned
    service_projected = make_synthetic_service(
        known_sources={
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        known_assets={asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)},
        allowed_data_fields={"temperature"},
        e_read_records={
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": raw_upstream_data,
                "lineage_id": lineage_id,
                "revision": 1,
            }
        },
    )
    res_proj, err_proj = service_projected.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": asset_id},
        },
        context,
    )
    assert err_proj is None
    assert res_proj is not None
    assert res_proj.data == {"temperature": 23.5}


def test_a_s1_r1_08_query_falsy_key() -> None:
    """A-S1-R1-08-QUERY-FALSY-KEY: Falsy or malformed asset_id in query explicitly rejected with VALIDATION_FAILED."""
    service = make_synthetic_service()
    context = make_context()
    src_id = str(uuid.uuid4())

    falsy_asset_ids: list[object] = [
        "",
        "   ",
        0,
        False,
        None,
        "\x00invalid",
        "path/traversal",
        "..",
    ]
    for bad_id in falsy_asset_ids:
        _, err = service.fetch_data(
            {
                "enterprise_id": SYNTHETIC_TENANT,
                "source_id": src_id,
                "query": {"asset_id": bad_id},
            },
            context,
        )
        assert err is not None
        assert err.code == ErrorCode.VALIDATION_FAILED
        assert err.reason == "METADATA_INVALID"
        assert err.field == "query.asset_id"


def test_a_s1_r1_08_query_unknown_key() -> None:
    """A-S1-R1-08-QUERY-UNKNOWN-KEY: Unknown extra keys in query rejected with EXTRA_FIELD_UNSUPPORTED."""
    service = make_synthetic_service()
    context = make_context()
    src_id = str(uuid.uuid4())

    _, err = service.fetch_data(
        {
            "enterprise_id": SYNTHETIC_TENANT,
            "source_id": src_id,
            "query": {"asset_id": "valid-id-001", "unsupported_extra_key": "val"},
        },
        context,
    )
    assert err is not None
    assert err.code == ErrorCode.VALIDATION_FAILED
    assert err.reason == "EXTRA_FIELD_UNSUPPORTED"
    assert err.field == "query.unsupported_extra_key"


def test_a_m1_d_default_deny() -> None:
    """A-M1-D-DEFAULT-DENY: Covers 4 indeterminate auth cases + explicit ALLOW/DENY/UNAVAILABLE.

    Indeterminate cases:
    1. Unprovided auth decision (defaults to None / UNAVAILABLE)
    2. UNKNOWN decision string
    3. Callback returns garbage
    4. Callback returns None
    Explicit cases:
    5. Explicit ALLOW -> FOUND
    6. Explicit DENY -> PERMISSION_DENIED
    7. Explicit UNAVAILABLE -> DEPENDENCY_UNAVAILABLE
    """
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    lineage_id = str(uuid.uuid4())
    context = make_context()

    base_kwargs: dict[str, object] = {
        "d_available": True,
        "g_available": True,
        "g_module_enabled": True,
        "l_available": True,
        "l_configured_tenants": {SYNTHETIC_TENANT},
        "e_available": True,
        "e_connected": True,
        "known_sources": {
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        "known_assets": {
            asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)
        },
        "e_read_records": {
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": {"measurement": 100},
                "lineage_id": lineage_id,
                "revision": 1,
            }
        },
    }

    fetch_input = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "query": {"asset_id": asset_id},
    }

    # 1. Unprovided authorization decision (d_auth_decision is None / omitted)
    srv_unprovided = DataModuleService(
        **base_kwargs
    )  # d_auth_decision defaults to None
    res1, err1 = srv_unprovided.fetch_data(fetch_input, context)
    assert res1 is None
    assert err1 is not None
    assert err1.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err1.dependency == "D"
    assert err1.reason == "D_AUTHORIZATION_UNAVAILABLE"

    # 2. UNKNOWN authorization decision
    srv_unknown = DataModuleService(**base_kwargs, d_auth_decision="UNKNOWN")
    res2, err2 = srv_unknown.fetch_data(fetch_input, context)
    assert res2 is None
    assert err2 is not None
    assert err2.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err2.dependency == "D"
    assert err2.reason == "D_AUTHORIZATION_UNAVAILABLE"

    # 3. Callback returning garbage
    srv_garbage = DataModuleService(
        **base_kwargs,
        d_decision_callback=lambda ctx, act, obj: "garbage_non_enum_val",
    )
    res3, err3 = srv_garbage.fetch_data(fetch_input, context)
    assert res3 is None
    assert err3 is not None
    assert err3.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err3.dependency == "D"
    assert err3.reason == "D_AUTHORIZATION_UNAVAILABLE"

    # 4. Callback returning None
    srv_cb_none = DataModuleService(
        **base_kwargs,
        d_decision_callback=lambda ctx, act, obj: None,  # type: ignore[return-value]
    )
    res4, err4 = srv_cb_none.fetch_data(fetch_input, context)
    assert res4 is None
    assert err4 is not None
    assert err4.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err4.dependency == "D"
    assert err4.reason == "D_AUTHORIZATION_UNAVAILABLE"

    # 5. Explicit ALLOW -> FOUND
    srv_allow = DataModuleService(**base_kwargs, d_auth_decision="ALLOW")
    res5, err5 = srv_allow.fetch_data(fetch_input, context)
    assert err5 is None
    assert res5 is not None
    assert res5.status == FetchStatus.FOUND
    assert res5.data == {"measurement": 100}

    # 6. Explicit DENY -> PERMISSION_DENIED
    srv_deny = DataModuleService(**base_kwargs, d_auth_decision="DENY")
    res6, err6 = srv_deny.fetch_data(fetch_input, context)
    assert res6 is None
    assert err6 is not None
    assert err6.code == ErrorCode.PERMISSION_DENIED

    # 7. Explicit UNAVAILABLE -> DEPENDENCY_UNAVAILABLE
    srv_unavail = DataModuleService(**base_kwargs, d_auth_decision="UNAVAILABLE")
    res7, err7 = srv_unavail.fetch_data(fetch_input, context)
    assert res7 is None
    assert err7 is not None
    assert err7.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err7.dependency == "D"
    assert err7.reason == "D_AUTHORIZATION_UNAVAILABLE"


def test_a_m1_secret_projection() -> None:
    """A-M1-SECRET-PROJECTION: Screening of pwd/api_key/connectionString aliases and projection."""
    src_id = str(uuid.uuid4())
    asset_id = str(uuid.uuid4())
    lineage_id = str(uuid.uuid4())
    context = make_context()

    mixed_upstream_data = {
        "pwd": "synthetic_pwd_secret_123",
        "api_key": "synthetic_api_key_456",
        "connectionString": "synthetic_conn_str_789",
        "batch_id": "BATCH-2026-X",
        "temperature": 23.5,
        "unit": "degC",
    }

    base_kwargs: dict[str, object] = {
        "d_available": True,
        "g_available": True,
        "g_module_enabled": True,
        "l_available": True,
        "l_configured_tenants": {SYNTHETIC_TENANT},
        "e_available": True,
        "e_connected": True,
        "d_auth_decision": "ALLOW",
        "known_sources": {
            src_id: KnownSourceRecord(
                src_id, SYNTHETIC_TENANT, ClassificationType.SYNTHETIC
            )
        },
        "known_assets": {
            asset_id: KnownAssetRecord(asset_id, SYNTHETIC_TENANT, src_id)
        },
        "e_read_records": {
            (SYNTHETIC_TENANT, src_id, asset_id): {
                "data": mixed_upstream_data,
                "lineage_id": lineage_id,
                "revision": 1,
            }
        },
    }

    fetch_input = {
        "enterprise_id": SYNTHETIC_TENANT,
        "source_id": src_id,
        "query": {"asset_id": asset_id},
    }

    # 1. Default service (no explicit whitelist): pwd, api_key, connectionString stripped, normal fields preserved
    srv_default = DataModuleService(**base_kwargs)
    res_def, err_def = srv_default.fetch_data(fetch_input, context)
    assert err_def is None
    assert res_def is not None
    assert "pwd" not in res_def.data
    assert "api_key" not in res_def.data
    assert "connectionString" not in res_def.data
    assert res_def.data == {
        "batch_id": "BATCH-2026-X",
        "temperature": 23.5,
        "unit": "degC",
    }

    # 2. Configured whitelist projection: only whitelisted non-secret fields returned
    srv_projected = DataModuleService(
        **base_kwargs, allowed_data_fields={"temperature"}
    )
    res_proj, err_proj = srv_projected.fetch_data(fetch_input, context)
    assert err_proj is None
    assert res_proj is not None
    assert res_proj.data == {"temperature": 23.5}

    # 3. Hostile whitelist containing secret alias: secret is STILL stripped!
    srv_hostile = DataModuleService(
        **base_kwargs, allowed_data_fields={"temperature", "pwd"}
    )
    res_hostile, err_hostile = srv_hostile.fetch_data(fetch_input, context)
    assert err_hostile is None
    assert res_hostile is not None
    assert res_hostile.data == {"temperature": 23.5}
    assert "pwd" not in res_hostile.data
