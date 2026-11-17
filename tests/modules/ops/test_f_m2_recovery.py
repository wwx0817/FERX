"""Offline M2 recovery plan. It does not write a backup or restore a database."""

import hashlib
import uuid
from datetime import UTC, datetime

from ferx.modules.ops.service import (
    AuthorityObservation,
    ConsumerDecision,
    InstalledInputPort,
    ManifestRef,
    ModuleIdentityInput,
    NarrowCallbackPort,
    PhysicalEndpoint,
    RecoveryFieldPort,
    TrustedContext,
    collect_owner_backup_scope,
    describe_restore_acceptance,
    plan_isolated_restore_audit,
    plan_m2_recovery,
    plan_pre_restore_authority,
    plan_public_restore_check,
    product_authority_port,
    product_consumer_port,
    read_trusted_recovery_binding,
)


class FixtureModule:
    """Test double. A bool here is not a product module switch."""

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


FULL = ("B", "C", "D", "G", "L", "AUDIT", "CONFIG")


def asset(name: str, revision: str = "1") -> ManifestRef:
    checksum = hashlib.sha256(name.encode()).hexdigest()
    return ManifestRef(name, f"manifest-{name}", revision, checksum, "sha256")


def assets(*names: str, revision: str = "1") -> tuple[ManifestRef, ...]:
    return tuple(asset(name, revision) for name in names)


class FixtureAuthority:
    """Test double. An observation here is not the product binding."""

    def __init__(
        self,
        approval: str = "CONSUMED",
        lease: str = "CONSUMED",
        config: str = "OFF",
        *,
        readable: object = True,
        source_kind: str = "CURRENT_BINDING",
        source_ref: str = "binding-current",
        tenant_id: str | None = None,
        scope_kind: str | None = None,
    ) -> None:
        self._approval = approval
        self._lease = lease
        self._config = config
        self._readable = readable
        self._source_kind = source_kind
        self._source_ref = source_ref
        self._tenant_id = tenant_id
        self._scope_kind = scope_kind

    def read_current(
        self, *, tenant_id: str, scope_kind: str
    ) -> AuthorityObservation:
        return AuthorityObservation(
            self._readable,
            self._approval,
            self._lease,
            self._config,
            self._source_kind,
            self._source_ref,
            tenant_id if self._tenant_id is None else self._tenant_id,
            scope_kind if self._scope_kind is None else self._scope_kind,
        )


class FixtureConsumer:
    """Test double. It may observe a plan and cannot perform a restore."""

    def __init__(
        self,
        *,
        bound: object = True,
        execute: object = False,
        resend: object = False,
    ) -> None:
        self.decision = ConsumerDecision(bound, execute, resend)
        self.calls: list[tuple[str, str, str, str]] = []

    def consider(
        self, *, tenant_id: str, scope_kind: str, phase: str, digest: str
    ) -> ConsumerDecision:
        self.calls.append((tenant_id, scope_kind, phase, digest))
        return self.decision


def bound_authority(
    approval: str = "CONSUMED",
    lease: str = "CONSUMED",
    config: str = "OFF",
    *,
    readable: object = True,
    source_kind: str = "CURRENT_BINDING",
    source_ref: str = "binding-current",
    tenant_id: str | None = None,
    scope_kind: str | None = None,
) -> FixtureAuthority:
    return FixtureAuthority(
        approval,
        lease,
        config,
        readable=readable,
        source_kind=source_kind,
        source_ref=source_ref,
        tenant_id=tenant_id,
        scope_kind=scope_kind,
    )


def bound_consumer(
    *,
    bound: object = True,
    execute: object = False,
    resend: object = False,
) -> FixtureConsumer:
    return FixtureConsumer(bound=bound, execute=execute, resend=resend)


def endpoint(
    suffix: str,
    *,
    name: str = "ferx",
    original_dev: bool = False,
) -> PhysicalEndpoint:
    return PhysicalEndpoint(
        f"inst-{suffix}",
        f"vol-{suffix}",
        f"ep-{suffix}",
        name,
        original_dev,
    )


def call(refs, phase: object = "t0", caller: TrustedContext | None = None, **kwargs: object):
    return plan_m2_recovery(
        trusted() if caller is None else caller,
        refs,
        phase=phase,
        module=kwargs.pop("module", FixtureModule()),
        tenant_claim=kwargs.pop("tenant_claim", "ent-a"),
        scope_kind=kwargs.pop("scope_kind", "ENTERPRISE"),
        **kwargs,  # type: ignore[arg-type]
    )


def digest_of(
    refs: tuple[ManifestRef, ...],
    tenant: str = "ent-a",
    scope_kind: str = "ENTERPRISE",
) -> str:
    def piece(value: str) -> bytes:
        raw = value.encode()
        return len(raw).to_bytes(4, "big") + raw

    found = {item.owner: item for item in refs}
    parts = [b"ferx-f-m2-manifest-v1", piece(tenant), piece(scope_kind)]
    for name in FULL:
        item = found[name]
        for value in (
            name,
            item.manifest_ref,
            item.revision,
            item.checksum,
            item.checksum_algorithm,
        ):
            parts.append(piece(value))
    return hashlib.sha256(b"".join(parts)).hexdigest()


def test_t0_includes_persisted_b_and_writes_nothing() -> None:
    refs = assets(*FULL)
    result = call(refs)
    assert result.code == "T0_MANIFEST_PLANNED"
    assert result.phase == "t0"
    assert result.assets == FULL
    assert result.digest == digest_of(refs)
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.quarantine is False
    assert result.cleanup_required is False
    assert result.resend is False
    assert result.revived is False
    assert result.covers_original_dev is False
    assert result.same_name_is_same_target is False
    assert result.customer_rpo_rto_claimed is False


def test_missing_duplicate_unknown_and_blank_are_not_partial() -> None:
    missing = call(assets("C", "D", "G", "L", "AUDIT", "CONFIG"))
    assert missing.code == "MANIFEST_INCOMPLETE"
    assert missing.assets == ()
    assert missing.backup_written is False
    duplicate = call(assets(*FULL) + (asset("B"),))
    assert duplicate.code == "MANIFEST_INCOMPLETE"
    unknown = call(assets("A", "C", "D", "G", "L", "AUDIT", "CONFIG"))
    assert unknown.code == "MANIFEST_INCOMPLETE"
    broken = tuple(
        ManifestRef(item.owner, item.manifest_ref, " ", item.checksum, item.checksum_algorithm)
        if item.owner == "L"
        else item
        for item in assets(*FULL)
    )
    assert call(broken).code == "MANIFEST_INCOMPLETE"
    assert call(None).code == "DEPENDENCY_UNAVAILABLE"
    assert call(None).assets == ()


def test_bad_checksum_is_corrupt_not_a_backup() -> None:
    refs = tuple(
        ManifestRef(item.owner, item.manifest_ref, item.revision, "abc123", "sha256")
        if item.owner == "B"
        else item
        for item in assets(*FULL)
    )
    result = call(refs)
    assert result.code == "CORRUPT_CHECKSUM"
    assert result.digest == ""
    assert result.backup_written is False
    assert result.cleanup_required is True
    assert result.restore_performed is False


def test_corruption_flags_reject_and_request_cleanup() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    expected = {
        "missing": "MISSING_BACKUP",
        "damaged": "CORRUPT_DUMP",
        "truncated": "TRUNCATED",
        "wrong_version": "WRONG_VERSION",
        "partial": "PARTIAL_REJECTED",
    }
    for flag, code in expected.items():
        result = call(refs, corruption=flag, expected_digest=digest)
        assert result.code == code
        assert result.restore_performed is False
        assert result.backup_written is False
        assert result.cleanup_required is True
        assert result.quarantine is False
        assert result.digest == ""


def test_same_physical_target_is_refused() -> None:
    refs = assets(*FULL)
    watched = bound_consumer(execute=True, resend=True)
    result = call(
        refs,
        "t2",
        source=endpoint("a"),
        target=endpoint("a", name="other-name"),
        authority=bound_authority(),
        consumer=watched,
        expected_digest=digest_of(refs),
    )
    assert watched.calls == []
    assert result.code == "WRONG_TARGET"
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.same_name_is_same_target is False
    assert result.covers_original_dev is False
    assert result.cleanup_required is False
    assert result.quarantine is False



def test_shared_volume_endpoint_or_instance_is_refused() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    source = endpoint("src")
    targets = (
        PhysicalEndpoint("inst-other", "vol-src", "ep-other", "other-name", False),
        PhysicalEndpoint("inst-other", "vol-other", "ep-src", "other-name", False),
        PhysicalEndpoint("inst-src", "vol-other", "ep-other", "other-name", False),
        PhysicalEndpoint("inst-src", "vol-src", "ep-other", "ferx", False),
    )
    for target in targets:
        result = call(
            refs,
            "t2",
            source=source,
            target=target,
            authority=bound_authority(),
            expected_digest=digest,
        )
        assert result.code == "WRONG_TARGET"
        assert result.backup_written is False
        assert result.restore_performed is False
        assert result.covers_original_dev is False
        assert result.cleanup_required is False
        assert result.quarantine is False
        assert result.same_name_is_same_target is False


def test_same_database_name_is_not_the_same_physical_target() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    watched = bound_consumer()
    result = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
        consumer=watched,
        expected_digest=digest,
    )
    assert result.code == "T2_QUARANTINE_PLANNED"
    assert result.quarantine is True
    assert result.restore_performed is False
    assert result.backup_written is False
    assert result.digest == digest
    assert result.assets == FULL
    assert result.same_name_is_same_target is False
    assert result.covers_original_dev is False
    assert result.customer_rpo_rto_claimed is False
    assert result.resend is False
    assert result.revived is False
    assert result.authority_source == "CURRENT_BINDING"
    assert result.authority_ref == "binding-current"
    assert result.authority_ref != result.digest
    assert result.consumer_bound is True
    assert watched.calls == [("ent-a", "ENTERPRISE", "t2", digest)]


def test_original_dev_is_not_a_restore_target() -> None:
    refs = assets(*FULL)
    result = call(
        refs,
        "t2",
        source=endpoint("src", original_dev=True),
        target=endpoint("dst"),
        authority=bound_authority(),
        expected_digest=digest_of(refs),
    )
    assert result.code == "REFUSE_COVER_DEV"
    assert result.backup_written is False
    assert result.covers_original_dev is False
    assert result.restore_performed is False
    assert result.cleanup_required is False


def test_unreadable_or_unknown_authority_does_not_resend() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    ports = (
        bound_authority(readable=False),
        bound_authority(approval="UNKNOWN"),
        bound_authority(lease="UNKNOWN"),
        bound_authority(config="UNKNOWN"),
    )
    for port in ports:
        result = call(
            refs,
            "t2",
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=port,
            consumer=bound_consumer(),
            expected_digest=digest,
        )
        assert result.code == "AUTHORITY_UNKNOWN"
        assert result.resend is False
        assert result.revived is False
        assert result.restore_performed is False
        assert result.consumer_bound is False


def test_string_true_is_not_authority() -> None:
    refs = assets(*FULL)
    quoted_readable = call(refs, "t1", authority=bound_authority(readable="True"))
    quoted_revive = call(
        refs, "t1", authority=bound_authority(), revive_requested="True"
    )
    assert quoted_readable.code == "VALIDATION_FAILED"
    assert quoted_revive.code == "VALIDATION_FAILED"
    assert quoted_readable.resend is False
    assert quoted_revive.resend is False
    assert quoted_revive.revived is False
    assert quoted_readable.restore_performed is False


def test_consumed_approval_and_old_lease_do_not_revive() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    ports = (
        bound_authority(),
        bound_authority(lease="EXPIRED"),
        bound_authority(lease="ABSENT"),
        bound_authority(approval="ABSENT", lease="EXPIRED"),
    )
    for port in ports:
        result = call(
            refs,
            "t2",
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=port,
            consumer=bound_consumer(execute=True),
            revive_requested=True,
            expected_digest=digest,
        )
        assert result.code == "STALE_AUTHORITY_NOT_REVIVED"
        assert result.revived is False
        assert result.resend is False
        assert result.restore_performed is False
        assert result.cleanup_required is False
        assert result.consumer_bound is False


def test_live_approval_or_config_blocks_the_restore_plan() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    ports = (
        bound_authority(approval="CURRENT"),
        bound_authority(lease="CURRENT"),
        bound_authority(config="ON"),
    )
    for port in ports:
        result = call(
            refs,
            "t2",
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=port,
            expected_digest=digest,
        )
        assert result.code == "QUIESCENCE_REQUIRED"
        assert result.restore_performed is False
        assert result.quarantine is False
        assert result.cleanup_required is False
        assert result.resend is False


def test_absent_approval_is_not_current_authority() -> None:
    result = call(
        assets(*FULL),
        "t1",
        authority=bound_authority(approval="ABSENT", lease="ABSENT"),
    )
    assert result.code == "NO_CURRENT_AUTHORITY"
    assert result.resend is False
    assert result.restore_performed is False
    assert result.cleanup_required is False


def test_t1_describes_quiescence_without_performing_it() -> None:
    refs = assets(*FULL)
    result = call(
        refs, "t1", authority=bound_authority(), expected_digest=digest_of(refs)
    )
    assert result.code == "T1_QUIESCE_DESCRIBED"
    assert result.assets == FULL
    assert result.digest == digest_of(refs)
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.quarantine is False
    assert result.authority_source == "CURRENT_BINDING"
    assert result.authority_ref == "binding-current"
    assert result.consumer_bound is False
    assert result.resend is False
    assert result.revived is False


def test_digest_binds_t0_to_t2() -> None:
    refs = assets(*FULL)
    planned = call(refs)
    changed = assets(*FULL, revision="2")
    mismatch = call(
        changed,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
        expected_digest=planned.digest,
    )
    assert planned.code == "T0_MANIFEST_PLANNED"
    assert mismatch.code == "DIGEST_MISMATCH"
    assert mismatch.restore_performed is False
    assert mismatch.cleanup_required is True
    unbound = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
    )
    assert unbound.code == "VALIDATION_FAILED"
    assert unbound.restore_performed is False
    assert call(assets(*FULL, revision="9")).digest != planned.digest


def test_blank_endpoint_is_not_a_target() -> None:
    refs = assets(*FULL)
    result = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=PhysicalEndpoint(" inst", "vol", "ep", "ferx", False),
        authority=bound_authority(),
        expected_digest=digest_of(refs),
    )
    assert result.code == "VALIDATION_FAILED"
    assert result.restore_performed is False


def test_permission_and_m1_owner_list_stay_in_place() -> None:
    denied = call(assets(*FULL), caller=trusted(maintenance_permitted=False))
    assert denied.code == "PERMISSION_DENIED"
    assert denied.backup_written is False
    caller = trusted()
    m1_refs = tuple(
        ManifestRef(name, f"manifest-{name}", "1", "abc123", "sha256")
        for name in ("A", "C", "D", "G", "L")
    )
    m1 = collect_owner_backup_scope(
        caller,
        m1_refs,
        module=FixtureModule(),
        tenant_claim="ent-a",
        scope_kind="ENTERPRISE",
    )
    assert m1.code == "MANIFEST"
    assert tuple(item.owner for item in m1.entries) == ("A", "C", "D", "G", "L")
    assert m1.backup_written is False
    only_b = collect_owner_backup_scope(
        caller,
        (ManifestRef("B", "manifest-B", "1", "abc123", "sha256"),),
        module=FixtureModule(),
        tenant_claim="ent-a",
        scope_kind="ENTERPRISE",
    )
    assert only_b.code == "MANIFEST_INCOMPLETE"
    assert only_b.backup_written is False
    restore = describe_restore_acceptance(
        caller,
        execute=True,
        module=FixtureModule(),
        tenant_claim="ent-a",
        scope_kind="ENTERPRISE",
    )
    assert restore.code == "RESTORE_NOT_IN_MILESTONE"
    assert restore.performed is False
    quoted = describe_restore_acceptance(
        caller,
        execute="True",
        module=FixtureModule(),
        tenant_claim="ent-a",
        scope_kind="ENTERPRISE",
    )
    assert quoted.code == "CHECKLIST"
    assert quoted.performed is False


def test_unknown_phase_and_corruption_are_validation_failures() -> None:
    refs = assets(*FULL)
    assert call(refs, phase="T0").code == "VALIDATION_FAILED"
    assert call(refs, corruption="nope").code == "VALIDATION_FAILED"
    assert call(refs, phase="t2").code == "AUTHORITY_UNWIRED"


def test_field_separators_do_not_alias_two_manifests() -> None:
    def manifest(reference: str, revision: str) -> tuple[ManifestRef, ...]:
        items = []
        for name in FULL:
            if name == "B":
                checksum = hashlib.sha256(b"B").hexdigest()
                items.append(ManifestRef("B", reference, revision, checksum, "sha256"))
            else:
                items.append(asset(name))
        return tuple(items)

    left_refs = manifest("a|b", "1")
    right_refs = manifest("a", "b|1")
    left = call(left_refs)
    right = call(right_refs)
    assert left.code == "T0_MANIFEST_PLANNED"
    assert right.code == "T0_MANIFEST_PLANNED"
    assert left.digest != right.digest
    moved = call(
        right_refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
        expected_digest=left.digest,
    )
    assert moved.code == "DIGEST_MISMATCH"
    assert moved.quarantine is False
    assert moved.restore_performed is False
    assert moved.cleanup_required is True


def test_digest_does_not_authorize_another_enterprise() -> None:
    refs = assets(*FULL)
    own = call(refs)
    other = plan_m2_recovery(
        trusted(tenant_id="ent-b"),
        refs,
        phase="t2",
        module=FixtureModule(),
        tenant_claim="ent-b",
        scope_kind="ENTERPRISE",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
        expected_digest=own.digest,
    )
    assert other.code == "DIGEST_MISMATCH"
    assert other.quarantine is False
    assert other.restore_performed is False
    assert "ent-a" not in repr(other)
    denied = call(refs, tenant_claim="ent-b")
    assert denied.code == "TENANT_FORBIDDEN"
    assert denied.assets == ()
    assert "ent-b" not in repr(denied)
    platform = plan_m2_recovery(
        trusted(platform_context=True),
        refs,
        phase="t0",
        module=FixtureModule(),
        tenant_claim="ent-a",
        scope_kind="PLATFORM",
    )
    assert platform.code == "T0_MANIFEST_PLANNED"
    assert platform.digest != own.digest


def test_non_digest_values_are_not_a_mismatch() -> None:
    refs = assets(*FULL)
    for value in (True, "True", "abc123"):
        result = call(refs, expected_digest=value)
        assert result.code == "VALIDATION_FAILED"
        assert result.cleanup_required is False
        assert result.backup_written is False


def test_target_original_dev_is_refused() -> None:
    refs = assets(*FULL)
    result = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst", original_dev=True),
        authority=bound_authority(),
        expected_digest=digest_of(refs),
    )
    assert result.code == "REFUSE_COVER_DEV"
    assert result.backup_written is False
    assert result.covers_original_dev is False
    assert result.restore_performed is False
    assert result.cleanup_required is False
    quoted = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=PhysicalEndpoint("inst-dst", "vol-dst", "ep-dst", "ferx", "True"),  # type: ignore[arg-type]
        authority=bound_authority(),
        expected_digest=digest_of(refs),
    )
    assert quoted.code == "VALIDATION_FAILED"
    assert quoted.cleanup_required is False
    assert quoted.restore_performed is False

def test_protected_target_wins_over_cleanup() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    bad_checksum = tuple(
        ManifestRef(
            item.owner, item.manifest_ref, item.revision, "abc123", "sha256"
        )
        if item.owner == "B"
        else item
        for item in refs
    )
    source = endpoint("src")
    protected_targets = (
        PhysicalEndpoint("inst-new", "vol-src", "ep-new", "other-name", False),
        PhysicalEndpoint("inst-new", "vol-new", "ep-src", "other-name", False),
        PhysicalEndpoint("inst-src", "vol-new", "ep-new", "other-name", False),
        endpoint("dst", original_dev=True),
    )
    problems: tuple[tuple[str, object, tuple[ManifestRef, ...], object], ...] = (
        ("damaged", "damaged", refs, digest),
        ("missing", "missing", refs, digest),
        ("truncated", "truncated", refs, digest),
        ("wrong_version", "wrong_version", refs, digest),
        ("partial", "partial", refs, digest),
        ("digest", None, refs, "0" * 64),
        ("checksum", None, bad_checksum, digest),
    )
    for _name, flag, used, expected in problems:
        for target in protected_targets:
            watched = bound_consumer(execute=True, resend=True)
            result = call(
                used,
                "t2",
                source=source,
                target=target,
                authority=bound_authority(),
                consumer=watched,
                corruption=flag,
                expected_digest=expected,
            )
            assert result.code == (
                "REFUSE_COVER_DEV" if target.original_dev else "WRONG_TARGET"
            )
            assert result.cleanup_required is False
            assert result.restore_performed is False
            assert result.backup_written is False
            assert result.covers_original_dev is False
            assert result.quarantine is False
            assert watched.calls == []
        watched = bound_consumer(execute=True, resend=True)
        covered = call(
            used,
            "t2",
            source=endpoint("src", original_dev=True),
            target=endpoint("dst"),
            authority=bound_authority(),
            consumer=watched,
            corruption=flag,
            expected_digest=expected,
        )
        assert covered.code == "REFUSE_COVER_DEV"
        assert covered.cleanup_required is False
        assert covered.restore_performed is False
        assert covered.covers_original_dev is False
        assert watched.calls == []


def test_named_protected_endpoint_blocks_cleanup_on_every_phase() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    source = endpoint("src")
    shared = PhysicalEndpoint(
        "inst-new", "vol-src", "ep-new", "other-name", False
    )
    for phase in ("t0", "t1", "t2"):
        damaged = call(
            refs,
            phase,
            source=source,
            target=shared,
            authority=bound_authority(),
            corruption="damaged",
            expected_digest=digest,
        )
        assert damaged.code == "WRONG_TARGET"
        assert damaged.cleanup_required is False
        assert damaged.phase == phase
        covered = call(
            refs,
            phase,
            source=endpoint("src", original_dev=True),
            target=endpoint("dst"),
            authority=bound_authority(),
            corruption="damaged",
            expected_digest=digest,
        )
        assert covered.code == "REFUSE_COVER_DEV"
        assert covered.cleanup_required is False
        assert covered.restore_performed is False
    lone_dev = call(
        refs,
        "t0",
        target=endpoint("dst", original_dev=True),
        corruption="damaged",
        expected_digest=digest,
    )
    assert lone_dev.code == "REFUSE_COVER_DEV"
    assert lone_dev.cleanup_required is False
    distinct = call(
        refs,
        "t0",
        source=endpoint("src"),
        target=endpoint("dst"),
        corruption="damaged",
        expected_digest=digest,
    )
    assert distinct.code == "CORRUPT_DUMP"
    assert distinct.cleanup_required is True
    assert distinct.restore_performed is False


def test_isolated_damage_still_requests_cleanup() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    watched = bound_consumer(execute=True, resend=True)
    damaged = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
        consumer=watched,
        corruption="damaged",
        expected_digest=digest,
    )
    assert damaged.code == "CORRUPT_DUMP"
    assert damaged.cleanup_required is True
    assert damaged.restore_performed is False
    assert damaged.backup_written is False
    assert damaged.covers_original_dev is False
    assert damaged.quarantine is False
    assert watched.calls == []
    bad_checksum = tuple(
        ManifestRef(
            item.owner, item.manifest_ref, item.revision, "abc123", "sha256"
        )
        if item.owner == "B"
        else item
        for item in refs
    )
    corrupt = call(
        bad_checksum,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
        expected_digest=digest,
    )
    assert corrupt.code == "CORRUPT_CHECKSUM"
    assert corrupt.cleanup_required is True
    assert corrupt.restore_performed is False
    assert corrupt.backup_written is False


def test_product_ports_are_not_wiring() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    unwired = call(refs, "t1", authority=product_authority_port())
    assert unwired.code == "AUTHORITY_UNWIRED"
    assert unwired.resend is False
    assert unwired.revived is False
    assert unwired.restore_performed is False
    assert unwired.authority_source == ""
    omitted = call(refs, "t1")
    assert omitted.code == "AUTHORITY_UNWIRED"
    assert omitted.backup_written is False

    class ManualObject:
        def read_current(self, *, tenant_id: str, scope_kind: str) -> object:
            del tenant_id, scope_kind
            return object()

    manual = call(refs, "t1", authority=ManualObject())
    assert manual.code == "VALIDATION_FAILED"
    assert manual.resend is False
    assert manual.restore_performed is False
    ready = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
        consumer=product_consumer_port(),
        expected_digest=digest,
    )
    assert ready.code == "CONSUMER_NOT_WIRED"
    assert ready.quarantine is False
    assert ready.consumer_bound is False
    assert ready.restore_performed is False
    assert ready.resend is False
    assert ready.backup_written is False


def test_restored_backup_cannot_become_current_authority() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    ports = (
        bound_authority(source_kind="RESTORED_BACKUP", source_ref="backup-snapshot"),
        bound_authority(
            approval="CURRENT",
            lease="CURRENT",
            config="ON",
            source_kind="RESTORED_BACKUP",
            source_ref="backup-snapshot",
        ),
        bound_authority(source_ref=digest),
        bound_authority(source_ref=refs[0].checksum),
    )
    for port in ports:
        result = call(
            refs,
            "t2",
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=port,
            consumer=bound_consumer(execute=True, resend=True),
            revive_requested=True,
            expected_digest=digest,
        )
        assert result.code == "BACKUP_IS_NOT_CURRENT_AUTHORITY"
        assert result.resend is False
        assert result.revived is False
        assert result.restore_performed is False
        assert result.quarantine is False
        assert result.cleanup_required is False
        assert result.consumer_bound is False
        assert result.authority_ref != ""
        assert result.backup_written is False


def test_authority_from_another_scope_is_not_current() -> None:
    result = call(
        assets(*FULL),
        "t1",
        authority=bound_authority(tenant_id="ent-b"),
    )
    assert result.code == "AUTHORITY_SCOPE_MISMATCH"
    assert result.authority_source == "CURRENT_BINDING"
    assert result.resend is False
    assert result.restore_performed is False
    assert result.revived is False
    other_scope = call(
        assets(*FULL),
        "t1",
        authority=bound_authority(scope_kind="PLATFORM"),
    )
    assert other_scope.code == "AUTHORITY_SCOPE_MISMATCH"
    assert other_scope.resend is False


def test_consumer_cannot_execute_or_resend() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    for kwargs in ({"execute": True}, {"resend": True}):
        watched = bound_consumer(**kwargs)
        result = call(
            refs,
            "t2",
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=bound_authority(),
            consumer=watched,
            expected_digest=digest,
        )
        assert result.code == "CONSUMER_CANNOT_EXECUTE"
        assert result.resend is False
        assert result.revived is False
        assert result.restore_performed is False
        assert result.quarantine is False
        assert result.consumer_bound is False
        assert result.backup_written is False
        assert watched.calls == [("ent-a", "ENTERPRISE", "t2", digest)]



def installed_c(*, live_state: str = "NOT_READ") -> ModuleIdentityInput:
    return ModuleIdentityInput(
        "C",
        "0a1561805cb9234bbee6e01cfd77a3ff733bf5e1",
        "4a201fbf80d616928e89295be32a3ce68d7848cd",
        "1a0e45d498d629762bf960818c97593941fed756",
        live_state,
    )


def test_installed_c_input_is_not_current_authority() -> None:
    binding = read_trusted_recovery_binding(installed_c())
    assert binding.code == "AUTHORITY_NOT_BOUND"
    assert binding.c_approval == "INSTALLED_NOT_READ"
    assert binding.l_lease == "NOT_BOUND"
    assert binding.g_config == "NOT_BOUND"
    assert binding.current_authority == "NOT_BOUND"
    refs = assets(*FULL)
    digest = digest_of(refs)
    for phase in ("t1", "t2"):
        result = call(
            refs,
            phase,
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=InstalledInputPort(installed_c()),
            consumer=bound_consumer(),
            expected_digest=digest,
        )
        assert result.code == "AUTHORITY_NOT_BOUND"
        assert result.authority_source == ""
        assert result.authority_ref == ""
        assert result.cleanup_required is False
        assert result.quarantine is False
        assert result.resend is False
        assert result.restore_performed is False
        assert result.backup_written is False
        assert result.consumer_bound is False


def test_boolean_true_is_not_a_module_binding() -> None:
    for value in (True, "True"):
        binding = read_trusted_recovery_binding(value)
        assert binding.code == "VALIDATION_FAILED"
        assert binding.current_authority == "NOT_BOUND"
        result = call(assets(*FULL), "t1", authority=InstalledInputPort(value))
        assert result.code == "VALIDATION_FAILED"
        assert result.restore_performed is False
        assert result.resend is False
        assert result.cleanup_required is False
    claimed = call(
        assets(*FULL),
        "t1",
        authority=InstalledInputPort(installed_c(live_state="CONSUMED")),
    )
    assert claimed.code == "VALIDATION_FAILED"
    assert claimed.restore_performed is False
    lease = ModuleIdentityInput("L", "a"*40, "b"*40, "c"*40, "CURRENT")
    assert read_trusted_recovery_binding(installed_c(), lease).code == "VALIDATION_FAILED"
    config = ModuleIdentityInput("G", "d"*40, "e"*40, "f"*40, "OFF")
    assert read_trusted_recovery_binding(installed_c(), None, config).code == "VALIDATION_FAILED"


def test_named_c_input_does_not_wire_the_consumer() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    absent = ModuleIdentityInput("L", "1"*40, "2"*40, "3"*40, "NOT_BOUND")
    result = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=bound_authority(),
        consumer=InstalledInputPort(installed_c(), absent),
        expected_digest=digest,
    )
    assert result.code == "CONSUMER_NOT_WIRED"
    assert result.consumer_bound is False
    assert result.quarantine is False
    assert result.restore_performed is False
    assert result.resend is False
    bare = call(refs, "t1", authority=True)
    assert bare.code == "VALIDATION_FAILED"
    assert bare.restore_performed is False


class CycleFields:
    def __init__(
        self,
        approval: str = "CONSUMED",
        claim: str = "CONSUMED",
        epoch: object = None,
        expires: object = None,
        operation: object = "op-1",
    ) -> None:
        self.approval_state = approval
        self.claim_state = claim
        self.lease_epoch = epoch
        self.lease_expires_at = expires
        self.operation_id = operation


class ModuleStateFields:
    def __init__(self, state: object = "DISABLED", tenant: object = None) -> None:
        self.state = state
        if tenant is not None:
            self.tenant_id = tenant


class OutcomeFields:
    def __init__(self, code: object = "COMMITTED") -> None:
        self.code = code


def test_real_fields_can_plan_without_writing() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    result = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=RecoveryFieldPort(CycleFields(), ModuleStateFields(), OutcomeFields()),
        consumer=RecoveryFieldPort(CycleFields(), ModuleStateFields(), OutcomeFields()),
        expected_digest=digest,
    )
    assert result.code == "T2_QUARANTINE_PLANNED"
    assert result.quarantine is True
    assert result.consumer_bound is True
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert result.cleanup_required is False
    assert result.authority_source == "CURRENT_BINDING"
    assert result.authority_ref == "op-1"


def test_live_cycle_or_enabled_module_stays_unquiesced() -> None:
    refs = assets(*FULL)
    cases = (
        CycleFields(approval="APPROVED"),
        CycleFields(approval="PENDING"),
        CycleFields(claim="CLAIMED"),
        CycleFields(),
    )
    modules = (
        ModuleStateFields(),
        ModuleStateFields(),
        ModuleStateFields(),
        ModuleStateFields("ENABLED"),
    )
    for cycle, module in zip(cases, modules, strict=True):
        result = call(
            refs,
            "t1",
            authority=RecoveryFieldPort(cycle, module, OutcomeFields()),
        )
        assert result.code == "QUIESCENCE_REQUIRED"
        assert result.restore_performed is False
        assert result.cleanup_required is False
        assert result.resend is False


def test_consumed_historical_epoch_can_plan() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    expiries = (
        "2099-01-01T00:00:00+00:00",
        "2000-01-01T00:00:00+00:00",
        datetime(2099, 1, 1, tzinfo=UTC),
        datetime(2000, 1, 1, tzinfo=UTC),
    )
    for expires in expiries:
        cycle = CycleFields(epoch=1, expires=expires)
        result = call(
            refs,
            "t2",
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=RecoveryFieldPort(cycle, ModuleStateFields(), OutcomeFields()),
            consumer=RecoveryFieldPort(cycle, ModuleStateFields(), OutcomeFields()),
            expected_digest=digest,
        )
        assert result.code == "T2_QUARANTINE_PLANNED"
        assert result.quarantine is True
        assert result.backup_written is False
        assert result.restore_performed is False
        assert result.resend is False
        assert result.cleanup_required is False


def test_active_claim_epoch_stays_unknown() -> None:
    unknown = call(
        assets(*FULL),
        "t1",
        authority=RecoveryFieldPort(
            CycleFields(claim="CLAIMED", epoch=1, expires="2099-01-01T00:00:00+00:00"),
            ModuleStateFields(),
            OutcomeFields(),
        ),
    )
    assert unknown.code == "AUTHORITY_UNKNOWN"
    assert unknown.restore_performed is False
    assert unknown.resend is False
    assert unknown.cleanup_required is False
    enabled = call(
        assets(*FULL),
        "t1",
        authority=RecoveryFieldPort(
            CycleFields(epoch=1, expires=datetime(2099, 1, 1, tzinfo=UTC)),
            ModuleStateFields("ENABLED"),
            OutcomeFields(),
        ),
    )
    assert enabled.code == "QUIESCENCE_REQUIRED"
    assert enabled.restore_performed is False
    assert enabled.cleanup_required is False
    blank = call(
        assets(*FULL),
        "t1",
        authority=RecoveryFieldPort(
            CycleFields(expires="2099-01-01T00:00:00+00:00"),
            ModuleStateFields(),
            OutcomeFields(),
        ),
    )
    assert blank.code == "VALIDATION_FAILED"
    assert blank.restore_performed is False
    closed = call(
        assets(*FULL),
        "t1",
        authority=RecoveryFieldPort(
            CycleFields(approval="REVOKED"),
            ModuleStateFields(),
            OutcomeFields(),
        ),
    )
    assert closed.code == "NO_CURRENT_AUTHORITY"
    assert closed.restore_performed is False


def test_uncommitted_l_outcome_does_not_open_quarantine() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    for code in ("ABSENT", "UNKNOWN", "PENDING", "DEPENDENCY_UNAVAILABLE"):
        result = call(
            refs,
            "t2",
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=RecoveryFieldPort(CycleFields(), ModuleStateFields(), OutcomeFields(code)),
            consumer=RecoveryFieldPort(CycleFields(), ModuleStateFields(), OutcomeFields(code)),
            expected_digest=digest,
        )
        assert result.code == "CONSUMER_NOT_BOUND"
        assert result.quarantine is False
        assert result.consumer_bound is False
        assert result.restore_performed is False
        assert result.resend is False
    refused = call(
        refs,
        "t1",
        authority=RecoveryFieldPort(True, ModuleStateFields(), OutcomeFields()),
    )
    assert refused.code == "VALIDATION_FAILED"
    assert refused.restore_performed is False


class BoundState:
    def __init__(
        self, state: str = "DISABLED", module: str = "G", tenant: str = "ent-a"
    ) -> None:
        self.state = state
        self.module_id = module
        self.tenant_id = tenant


class BoundOutcome:
    def __init__(self, code: str = "COMMITTED", key: str = "req-1", **extra: object) -> None:
        self.code = code
        self.request_key = key
        for name, value in extra.items():
            setattr(self, name, value)


class Sequence:
    def __init__(self, values: list[object]) -> None:
        self.values = list(values)
        self.calls: list[object] = []

    def read_cycle(self, *, tenant_id: object, operation_id: object) -> object:
        self.calls.append((tenant_id, operation_id))
        return self.values.pop(0)

    def module_state(self, module_id: object) -> object:
        self.calls.append(module_id)
        return self.values.pop(0)

    def __call__(self, key: object) -> object:
        self.calls.append(key)
        return self.values.pop(0)


def narrow(
    cycles: list[object], states: list[object], outcomes: list[object]
) -> tuple[NarrowCallbackPort, Sequence, Sequence, Sequence]:
    cycle_reader = Sequence(cycles)
    state_reader = Sequence(states)
    outcome_reader = Sequence(outcomes)
    port = NarrowCallbackPort(
        tenant_id="ent-a",
        operation_id="op-1",
        module_id="G",
        original_key="req-1",
        c_reader=cycle_reader,
        g_reader=state_reader,
        l_reader=outcome_reader,
    )
    return port, cycle_reader, state_reader, outcome_reader


def test_narrow_reread_requires_the_same_binding() -> None:
    import inspect

    import ferx.modules.ops.service as ops

    source = inspect.getsource(ops)
    assert "ferx.modules.workflow" not in source
    assert "ferx.modules.configuration" not in source
    assert "ferx.modules.instances" not in source
    refs = assets(*FULL)
    digest = digest_of(refs)
    quiet = CycleFields(operation="op-1")
    port, cycles, states, outcomes = narrow(
        [quiet, quiet],
        [BoundState(), BoundState()],
        [BoundOutcome(), BoundOutcome()],
    )
    result = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=port,
        consumer=port,
        expected_digest=digest,
    )
    assert result.code == "T2_QUARANTINE_PLANNED"
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert result.revived is False
    assert cycles.calls == [("ent-a", "op-1"), ("ent-a", "op-1")]
    assert states.calls == ["G", "G"]
    assert outcomes.calls == ["req-1", "req-1"]
    assert type(product_authority_port()).__name__ == "UnwiredAuthorityPort"
    assert type(product_consumer_port()).__name__ == "UnwiredConsumerPort"


def test_narrow_reread_rejects_a_changed_or_unbound_view() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    changed, _cycles, _states, _outcomes = narrow(
        [
            CycleFields(operation="op-1"),
            CycleFields(approval="APPROVED", operation="op-1"),
        ],
        [BoundState(), BoundState()],
        [],
    )
    refused = call(refs, "t1", authority=changed)
    assert refused.code == "AUTHORITY_UNKNOWN"
    assert refused.resend is False
    assert refused.restore_performed is False
    unknown, _cycles, _states, _outcomes = narrow(
        [CycleFields(operation="op-1"), CycleFields(operation="op-1")],
        [BoundState(), BoundState()],
        [BoundOutcome("UNKNOWN"), BoundOutcome("UNKNOWN")],
    )
    unsent = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=unknown,
        consumer=unknown,
        expected_digest=digest,
    )
    assert unsent.code == "CONSUMER_NOT_BOUND"
    assert unsent.resend is False
    assert unsent.quarantine is False
    assert unsent.restore_performed is False
    wrong_key, _cycles, _states, _outcomes = narrow(
        [CycleFields(operation="op-1"), CycleFields(operation="op-1")],
        [BoundState(), BoundState()],
        [BoundOutcome(key="other"), BoundOutcome(key="other")],
    )
    mismatched = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=wrong_key,
        consumer=wrong_key,
        expected_digest=digest,
    )
    assert mismatched.code == "VALIDATION_FAILED"
    assert mismatched.resend is False
    assert mismatched.restore_performed is False
    wrong_module, _cycles, _states, _outcomes = narrow(
        [CycleFields(operation="op-1"), CycleFields(operation="op-1")],
        [BoundState(module="L"), BoundState(module="L")],
        [],
    )
    module = call(refs, "t1", authority=wrong_module)
    assert module.code == "VALIDATION_FAILED"
    assert module.restore_performed is False
    enabled, _cycles, _states, _outcomes = narrow(
        [CycleFields(operation="op-1"), CycleFields(operation="op-1")],
        [BoundState("ENABLED"), BoundState("ENABLED")],
        [],
    )
    live = call(refs, "t1", authority=enabled)
    assert live.code == "QUIESCENCE_REQUIRED"
    assert live.restore_performed is False
    historical, _cycles, _states, _outcomes = narrow(
        [
            CycleFields(
                operation="op-1",
                epoch=1,
                expires=datetime(2000, 1, 1, tzinfo=UTC),
            ),
            CycleFields(
                operation="op-1",
                epoch=1,
                expires=datetime(2000, 1, 1, tzinfo=UTC),
            ),
        ],
        [BoundState(), BoundState()],
        [],
    )
    stale = call(refs, "t1", authority=historical, revive_requested=True)
    assert stale.code == "STALE_AUTHORITY_NOT_REVIVED"
    assert stale.revived is False
    assert stale.resend is False


def test_narrow_consider_checks_scope_phase_and_digest() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    quiet = CycleFields(operation="op-1")
    matched, _cycles, _states, _outcomes = narrow(
        [quiet, quiet],
        [BoundState(), BoundState()],
        [BoundOutcome(digest=digest), BoundOutcome(digest=digest)],
    )
    planned = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=matched,
        consumer=matched,
        expected_digest=digest,
    )
    assert planned.code == "T2_QUARANTINE_PLANNED"
    assert planned.restore_performed is False
    assert planned.resend is False
    foreign, _cycles, _states, _outcomes = narrow(
        [quiet, quiet],
        [BoundState(), BoundState()],
        [BoundOutcome(digest="b" * 64), BoundOutcome(digest="b" * 64)],
    )
    refused = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=foreign,
        consumer=foreign,
        expected_digest=digest,
    )
    assert refused.code == "VALIDATION_FAILED"
    assert refused.restore_performed is False
    assert refused.resend is False
    direct, _cycles, _states, outcomes = narrow(
        [quiet, quiet],
        [BoundState(), BoundState()],
        [BoundOutcome(), BoundOutcome()],
    )
    seen = direct.read_current(tenant_id="ent-a", scope_kind="ENTERPRISE")
    assert getattr(seen, "code", None) != "VALIDATION_FAILED"
    wrong = direct.consider(
        tenant_id="ent-a",
        scope_kind="OTHER",
        phase="t2",
        digest=digest,
    )
    assert not isinstance(wrong, ConsumerDecision)
    assert outcomes.calls == []


def test_field_port_can_use_the_narrow_callback_binding() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    quiet = CycleFields(operation="op-1")
    port, cycles, states, outcomes = narrow(
        [quiet, quiet],
        [BoundState(), BoundState()],
        [BoundOutcome(), BoundOutcome()],
    )
    delegated = RecoveryFieldPort(
        cycles,
        states,
        outcomes,
        tenant_id="ent-a",
        operation_id="op-1",
        module_id="G",
        original_key="req-1",
    )
    result = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=delegated,
        consumer=delegated,
        expected_digest=digest,
    )
    assert result.code == "T2_QUARANTINE_PLANNED"
    assert result.restore_performed is False
    assert result.backup_written is False
    assert result.resend is False
    assert cycles.calls == [("ent-a", "op-1"), ("ent-a", "op-1")]
    assert states.calls == ["G", "G"]
    assert outcomes.calls == ["req-1", "req-1"]
    assert (
        delegated.reread_after_restore(
            tenant_id="ent-a",
            scope_kind="ENTERPRISE",
            phase="t2",
            digest=digest,
        )
        == "POST_RESTORE_REREAD_NOT_RUN"
    )
    assert outcomes.calls == ["req-1", "req-1"]
    mismatch = delegated.reread_after_restore(
        tenant_id="ent-a",
        scope_kind="OTHER",
        phase="t2",
        digest=digest,
    )
    assert mismatch == "VALIDATION_FAILED"
    assert outcomes.calls == ["req-1", "req-1"]
    assert (
        port.reread_after_restore(
            tenant_id="ent-a",
            scope_kind="ENTERPRISE",
            phase="t2",
            digest=digest,
        )
        == "VALIDATION_FAILED"
    )


def test_static_field_reread_keeps_the_seen_enterprise() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    consumer = RecoveryFieldPort(
        CycleFields(), ModuleStateFields(), OutcomeFields()
    )
    result = call(
        refs,
        "t2",
        source=endpoint("src"),
        target=endpoint("dst"),
        authority=RecoveryFieldPort(
            CycleFields(), ModuleStateFields(), OutcomeFields()
        ),
        consumer=consumer,
        expected_digest=digest,
    )
    assert result.code == "T2_QUARANTINE_PLANNED"
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert result.customer_rpo_rto_claimed is False
    same = consumer.reread_after_restore(
        tenant_id="ent-a",
        scope_kind="ENTERPRISE",
        phase="t2",
        digest=digest,
    )
    other = consumer.reread_after_restore(
        tenant_id="ent-b",
        scope_kind="ENTERPRISE",
        phase="t2",
        digest=digest,
    )
    assert same == "POST_RESTORE_REREAD_NOT_RUN"
    assert other == "VALIDATION_FAILED"
    assert result.backup_written is False
    assert result.restore_performed is False




def test_same_original_key_with_a_changed_receipt_does_not_open_quarantine() -> None:
    refs = assets(*FULL)
    digest = digest_of(refs)
    profile = "33333333-3333-3333-3333-333333333333"
    other = "44444444-4444-4444-4444-444444444444"
    canonical = "a" * 64
    quiet = CycleFields(operation="op-1")

    def plan(first: BoundOutcome, second: BoundOutcome):
        port, _cycles, _states, _outcomes = narrow(
            [quiet, quiet],
            [BoundState(), BoundState()],
            [first, second],
        )
        return call(
            refs,
            "t2",
            source=endpoint("src"),
            target=endpoint("dst"),
            authority=port,
            consumer=port,
            expected_digest=digest,
        )

    same = plan(
        BoundOutcome(profile_id=profile, revision=1, canonical_sha256=canonical),
        BoundOutcome(profile_id=profile, revision=1, canonical_sha256=canonical),
    )
    assert same.code == "T2_QUARANTINE_PLANNED"
    assert same.quarantine is True
    assert same.consumer_bound is True
    assert same.backup_written is False
    assert same.restore_performed is False
    assert same.resend is False
    rendered = plan(
        BoundOutcome(profile_id=uuid.UUID(profile), revision=1, canonical_sha256=canonical),
        BoundOutcome(profile_id=profile, revision=1, canonical_sha256=canonical),
    )
    assert rendered.code == "T2_QUARANTINE_PLANNED"
    assert rendered.backup_written is False
    assert rendered.restore_performed is False
    assert rendered.resend is False
    changed_canonical = plan(
        BoundOutcome(profile_id=profile, revision=1, canonical_sha256=canonical),
        BoundOutcome(profile_id=profile, revision=1, canonical_sha256="b" * 64),
    )
    changed_profile = plan(
        BoundOutcome(profile_id=profile, revision=1, canonical_sha256=canonical),
        BoundOutcome(profile_id=other, revision=2, canonical_sha256=canonical),
    )
    changed_revision = plan(
        BoundOutcome(profile_id=profile, revision=1, canonical_sha256=canonical),
        BoundOutcome(profile_id=profile, revision=2, canonical_sha256=canonical),
    )
    for refused in (changed_canonical, changed_profile, changed_revision):
        assert refused.code == "CONSUMER_NOT_BOUND"
        assert refused.quarantine is False
        assert refused.consumer_bound is False
        assert refused.backup_written is False
        assert refused.restore_performed is False
        assert refused.resend is False


_DIGEST = "ab" * 32


class _Material:
    def __init__(self, value: str) -> None:
        self._value = value

    def get_secret_value(self) -> str:
        return self._value


class _Credentials:
    def __init__(self, material: str = "admitted-material", scope: str = "TENANT") -> None:
        self.authentication_material = _Material(material)
        self.issuer_audience_policy_ref = "policy-a"
        self.scope_kind = scope


class _Cycle:
    def __init__(
        self,
        operation_id: uuid.UUID,
        approval: str = "CONSUMED",
        claim: str = "CONSUMED",
        epoch: int | None = 1,
    ) -> None:
        self.operation_id = operation_id
        self.approval_state = approval
        self.claim_state = claim
        self.lease_epoch = epoch
        self.lease_expires_at = None


class _Gateway:
    def __init__(self, views: list[object]) -> None:
        self.views = views
        self.calls = 0

    def read_cycle(self, *, tenant_id: uuid.UUID, operation_id: uuid.UUID) -> object:
        self.calls += 1
        self.seen = (tenant_id, operation_id)
        return self.views.pop(0)


class _GResult:
    def __init__(self, state: str, module_id: str, tenant_id: str) -> None:
        self.data = {
            "state": state,
            "module_id": module_id,
            "tenant_id": tenant_id,
        }


class Error:
    def __init__(self) -> None:
        self.operation = "read"
        self.code = "DENIED"
        self.status = 403
        self.reason = "late-revocation"


class _GPort:
    def __init__(self, results: list[object]) -> None:
        self.results = results
        self.binds = 0
        self.calls = 0

    def bind(self, credentials: object) -> "_GPort":
        self.binds += 1
        self.credentials = credentials
        return self

    def module_state(self, module_id: str) -> object:
        self.calls += 1
        self.module_id = module_id
        return self.results.pop(0)


class _Permission:
    def available(self) -> bool:
        return True


class _Store:
    pass


class _Outcome:
    def __init__(self, code: str, request_key: str) -> None:
        self.code = code
        self.request_key = request_key


def _public_kwargs(**overrides: object) -> dict[str, object]:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    values: dict[str, object] = {
        "source": endpoint("src"),
        "target": endpoint("dst"),
        "manifest_digest": _DIGEST,
        "expected_digest": _DIGEST,
        "restore_claimed": True,
        "scope_kind": "ENTERPRISE",
        "phase": "t2",
        "tenant_id": tenant,
        "operation_id": operation,
        "module_id": "ops",
        "original_key": "req-1",
        "g_credentials": _Credentials(),
        "c_gateway": _Gateway([_Cycle(operation), _Cycle(operation)]),
        "g_port": _GPort(
            [
                _GResult("DISABLED", "ops", str(tenant)),
                _GResult("DISABLED", "ops", str(tenant)),
            ]
        ),
        "l_request_outcome": None,
        "l_trusted": object(),
        "l_store": _Store(),
        "l_permission": _Permission(),
    }
    values.update(overrides)
    return values


def _outcome_reader(items: list[object], seen: list[object]) -> object:
    def request_outcome(
        trusted: object, key: object, *, store: object, permission: object
    ) -> object:
        seen.append((trusted, key, store, permission))
        return items.pop(0)

    return request_outcome


def test_public_restore_check_stays_not_run_without_a_claim() -> None:
    seen: list[object] = []
    gateway = _Gateway([])
    result = plan_public_restore_check(
        **_public_kwargs(
            restore_claimed="True",
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert result.code == "POST_RESTORE_REREAD_NOT_RUN"
    assert result.inspection == "POST_RESTORE_REREAD_NOT_RUN"
    assert "restore_claimed" in result.missing
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert gateway.calls == 0
    assert seen == []


def test_public_restore_check_names_each_missing_input() -> None:
    seen: list[object] = []
    gateway = _Gateway([])
    result = plan_public_restore_check(
        **_public_kwargs(
            l_store=None,
            l_permission=None,
            g_credentials=object(),
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert result.inspection == "POST_RESTORE_REREAD_NOT_RUN"
    assert result.missing == (
        "g_credentials",
        "l_committed_store",
        "l_permission",
    )
    assert gateway.calls == 0
    assert seen == []
    assert result.restore_performed is False


def test_public_restore_check_refuses_a_shared_endpoint() -> None:
    seen: list[object] = []
    gateway = _Gateway([])
    result = plan_public_restore_check(
        **_public_kwargs(
            target=endpoint("src"),
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert result.code == "WRONG_TARGET"
    assert result.inspection == "POST_RESTORE_REREAD_NOT_RUN"
    assert gateway.calls == 0
    assert seen == []
    assert result.restore_performed is False


def test_g_error_is_not_treated_as_disabled() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    seen: list[object] = []
    result = plan_public_restore_check(
        **_public_kwargs(
            tenant_id=tenant,
            operation_id=operation,
            c_gateway=_Gateway([_Cycle(operation), _Cycle(operation)]),
            g_port=_GPort([Error(), Error()]),
            l_request_outcome=_outcome_reader(
                [_Outcome("COMMITTED", "req-1"), _Outcome("COMMITTED", "req-1")],
                seen,
            ),
        )
    )
    assert result.inspection == "POST_RESTORE_AUTHORITY_REREAD"
    assert result.authority_code == "VALIDATION_FAILED"
    assert result.code == "VALIDATION_FAILED"
    assert result.restore_performed is False
    assert result.resend is False
    assert len(seen) == 2


def test_late_revocation_stays_unknown_and_does_not_resend() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    seen: list[object] = []
    result = plan_public_restore_check(
        **_public_kwargs(
            c_gateway=_Gateway(
                [
                    _Cycle(operation),
                    _Cycle(operation, approval="REVOKED", claim="RELEASED", epoch=None),
                ]
            ),
            g_port=_GPort(
                [
                    _GResult("DISABLED", "ops", str(tenant)),
                    _GResult("DISABLED", "ops", str(tenant)),
                ]
            ),
            l_request_outcome=_outcome_reader(
                [_Outcome("COMMITTED", "req-1"), _Outcome("COMMITTED", "req-1")],
                seen,
            ),
        )
    )
    assert result.inspection == "POST_RESTORE_AUTHORITY_REREAD"
    assert result.authority_code == "AUTHORITY_UNKNOWN"
    assert result.code == "AUTHORITY_UNKNOWN"
    assert result.resend is False
    assert result.restore_performed is False
    assert result.backup_written is False


def test_operation_mismatch_fails_closed() -> None:
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    other = uuid.UUID("33333333-3333-3333-3333-333333333333")
    seen: list[object] = []
    result = plan_public_restore_check(
        **_public_kwargs(
            operation_id=operation,
            c_gateway=_Gateway([_Cycle(other), _Cycle(other)]),
            l_request_outcome=_outcome_reader(
                [_Outcome("COMMITTED", "req-1"), _Outcome("COMMITTED", "req-1")],
                seen,
            ),
        )
    )
    assert result.code == "VALIDATION_FAILED"
    assert result.inspection == "POST_RESTORE_AUTHORITY_REREAD"
    assert result.restore_performed is False


def test_static_provider_words_are_not_authority() -> None:
    seen: list[object] = []
    result = plan_public_restore_check(
        **_public_kwargs(
            c_gateway=_Gateway(["CONSUMED", "CONSUMED"]),
            g_port=_GPort(["DISABLED", "DISABLED"]),
            l_request_outcome=_outcome_reader(["COMMITTED", "COMMITTED"], seen),
        )
    )
    assert result.inspection == "POST_RESTORE_AUTHORITY_REREAD"
    assert result.authority_code == "VALIDATION_FAILED"
    assert result.consumer_bound is False
    assert result.restore_performed is False
    assert result.resend is False


def test_legal_public_inputs_reread_without_performing_restore() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    seen: list[object] = []
    gateway = _Gateway(
        [_Cycle(operation), _Cycle(operation), _Cycle(operation), _Cycle(operation)]
    )
    g_port = _GPort(
        [
            _GResult("DISABLED", "ops", str(tenant)),
            _GResult("DISABLED", "ops", str(tenant)),
            _GResult("DISABLED", "ops", str(tenant)),
            _GResult("DISABLED", "ops", str(tenant)),
        ]
    )
    result = plan_public_restore_check(
        **_public_kwargs(
            tenant_id=tenant,
            operation_id=operation,
            c_gateway=gateway,
            g_port=g_port,
            l_request_outcome=_outcome_reader(
                [_Outcome("COMMITTED", "req-1"), _Outcome("COMMITTED", "req-1")],
                seen,
            ),
        )
    )
    assert result.code == "POST_RESTORE_AUTHORITY_REREAD"
    assert result.inspection == "POST_RESTORE_AUTHORITY_REREAD"
    assert result.authority_code == "FIELDS_OBSERVED_NOT_A_RESTORE"
    assert result.consumer_bound is True
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert result.missing == ()
    assert gateway.calls == 4
    assert g_port.binds == 4
    assert g_port.calls == 4
    assert len(seen) == 2
    assert product_authority_port().read_current(tenant_id="ent-a", scope_kind="ENTERPRISE") is None
    assert product_consumer_port().consider(
        tenant_id="ent-a", scope_kind="ENTERPRISE", phase="t2", digest=_DIGEST
    ) is None

def test_public_restore_check_refuses_a_changed_receipt() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    profile = "33333333-3333-3333-3333-333333333333"
    seen: list[object] = []
    result = plan_public_restore_check(
        **_public_kwargs(
            tenant_id=tenant,
            operation_id=operation,
            c_gateway=_Gateway([_Cycle(operation), _Cycle(operation)]),
            g_port=_GPort(
                [
                    _GResult("DISABLED", "ops", str(tenant)),
                    _GResult("DISABLED", "ops", str(tenant)),
                ]
            ),
            l_request_outcome=_outcome_reader(
                [
                    BoundOutcome(
                        key="req-1",
                        profile_id=profile,
                        revision=1,
                        canonical_sha256="a" * 64,
                    ),
                    BoundOutcome(
                        key="req-1",
                        profile_id=profile,
                        revision=1,
                        canonical_sha256="b" * 64,
                    ),
                ],
                seen,
            ),
        )
    )
    assert result.code == "CONSUMER_NOT_BOUND"
    assert result.consumer_bound is False
    assert result.inspection == "POST_RESTORE_AUTHORITY_REREAD"
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert len(seen) == 2

def test_public_restore_check_rechecks_authority_after_the_l_boundary() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")

    def run(
        *,
        approval: str,
        claim: str,
        epoch: int | None,
        module_state: str,
    ):
        state = {
            "approval": "CONSUMED",
            "claim": "CONSUMED",
            "epoch": 1,
            "module": "DISABLED",
        }
        calls: list[str] = []

        class Cycling:
            def read_cycle(
                self, *, tenant_id: uuid.UUID, operation_id: uuid.UUID
            ) -> object:
                del tenant_id, operation_id
                calls.append("C:" + str(state["approval"]))
                found = state["epoch"]
                return _Cycle(
                    operation,
                    approval=str(state["approval"]),
                    claim=str(state["claim"]),
                    epoch=found if isinstance(found, int) else None,
                )

        class Gating:
            def bind(self, credentials: object) -> "Gating":
                del credentials
                return self

            def module_state(self, module_id: str) -> object:
                calls.append("G:" + str(state["module"]))
                return _GResult(str(state["module"]), module_id, str(tenant))

        def late(
            trusted: object, key: object, *, store: object, permission: object
        ) -> object:
            del trusted, store, permission
            calls.append("L:COMMITTED")
            state["approval"] = approval
            state["claim"] = claim
            state["epoch"] = epoch
            state["module"] = module_state
            return _Outcome("COMMITTED", str(key))

        result = plan_public_restore_check(
            **_public_kwargs(
                tenant_id=tenant,
                operation_id=operation,
                c_gateway=Cycling(),
                g_port=Gating(),
                l_request_outcome=late,
            )
        )
        return result, calls

    both, both_calls = run(
        approval="REVOKED", claim="RELEASED", epoch=None, module_state="ENABLED"
    )
    assert both_calls[:6] == [
        "C:CONSUMED",
        "G:DISABLED",
        "C:CONSUMED",
        "G:DISABLED",
        "L:COMMITTED",
        "L:COMMITTED",
    ]
    assert both_calls[6:] == [
        "C:REVOKED",
        "G:ENABLED",
        "C:REVOKED",
        "G:ENABLED",
    ]
    assert both.code == "QUIESCENCE_REQUIRED"
    assert both.authority_code == "QUIESCENCE_REQUIRED"
    assert both.consumer_bound is False
    assert both.backup_written is False
    assert both.restore_performed is False
    assert both.resend is False
    revoked, _calls = run(
        approval="REVOKED", claim="RELEASED", epoch=None, module_state="DISABLED"
    )
    assert revoked.code == "NO_CURRENT_AUTHORITY"
    assert revoked.consumer_bound is False
    assert revoked.restore_performed is False
    assert revoked.resend is False
    enabled, _calls = run(
        approval="CONSUMED", claim="CONSUMED", epoch=1, module_state="ENABLED"
    )
    assert enabled.code == "QUIESCENCE_REQUIRED"
    assert enabled.consumer_bound is False
    assert enabled.backup_written is False
    assert enabled.restore_performed is False
    assert enabled.resend is False

def _audit_kwargs(refs: tuple[ManifestRef, ...], **overrides: object) -> dict[str, object]:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    digest = digest_of(refs, str(tenant), "ENTERPRISE")
    values = _public_kwargs(
        tenant_id=tenant,
        operation_id=operation,
        manifest_digest=digest,
        expected_digest=digest,
        c_gateway=_Gateway(
            [_Cycle(operation), _Cycle(operation), _Cycle(operation), _Cycle(operation)]
        ),
        g_port=_GPort(
            [
                _GResult("DISABLED", "ops", str(tenant)),
                _GResult("DISABLED", "ops", str(tenant)),
                _GResult("DISABLED", "ops", str(tenant)),
                _GResult("DISABLED", "ops", str(tenant)),
            ]
        ),
        l_request_outcome=_outcome_reader(
            [_Outcome("COMMITTED", "req-1"), _Outcome("COMMITTED", "req-1")],
            [],
        ),
    )
    values.update(
        planned_refs=refs,
        observed_refs=refs,
        audit_digest=digest,
        task_id="P1-F-M2-01",
    )
    values.update(overrides)
    return values


def test_isolated_restore_audit_names_missing_inputs_without_calls() -> None:
    refs = assets(*FULL)
    seen: list[object] = []
    gateway = _Gateway([])
    result = plan_isolated_restore_audit(
        **_audit_kwargs(
            refs,
            observed_refs=None,
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert result.code == "POST_RESTORE_REREAD_NOT_RUN"
    assert result.inspection == "POST_RESTORE_REREAD_NOT_RUN"
    assert result.missing == ("observed_refs",)
    assert result.asset_match is False
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert gateway.calls == 0
    assert seen == []


def test_isolated_restore_audit_refuses_before_reading_providers() -> None:
    refs = assets(*FULL)
    seen: list[object] = []
    gateway = _Gateway([])
    shared = plan_isolated_restore_audit(
        **_audit_kwargs(
            refs,
            target=endpoint("src"),
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert shared.code == "WRONG_TARGET"
    assert shared.inspection == "POST_RESTORE_REREAD_NOT_RUN"
    assert gateway.calls == 0
    assert seen == []
    changed = tuple(
        ManifestRef(item.owner, item.manifest_ref, item.revision, "b" * 64, "sha256")
        if item.owner == "AUDIT"
        else item
        for item in refs
    )
    mismatch = plan_isolated_restore_audit(
        **_audit_kwargs(
            refs,
            observed_refs=changed,
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert mismatch.code == "ASSET_REREAD_MISMATCH"
    assert mismatch.mismatched == ("AUDIT",)
    assert mismatch.asset_match is False
    assert mismatch.restore_performed is False
    foreign = plan_isolated_restore_audit(
        **_audit_kwargs(
            refs,
            audit_digest="c" * 64,
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert foreign.code == "AUDIT_NOT_BOUND"
    assert foreign.restore_performed is False
    other_task = plan_isolated_restore_audit(
        **_audit_kwargs(
            refs,
            task_id="P1-L-M2-01",
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert other_task.code == "TASK_NOT_CURRENT"
    assert other_task.resend is False
    assert gateway.calls == 0
    assert seen == []


def test_isolated_restore_audit_observes_a_matching_reread_without_restoring() -> None:
    refs = assets(*FULL)
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    seen: list[object] = []
    gateway = _Gateway(
        [_Cycle(operation), _Cycle(operation), _Cycle(operation), _Cycle(operation)]
    )
    g_port = _GPort(
        [
            _GResult("DISABLED", "ops", str(tenant)),
            _GResult("DISABLED", "ops", str(tenant)),
            _GResult("DISABLED", "ops", str(tenant)),
            _GResult("DISABLED", "ops", str(tenant)),
        ]
    )
    result = plan_isolated_restore_audit(
        **_audit_kwargs(
            refs,
            c_gateway=gateway,
            g_port=g_port,
            l_request_outcome=_outcome_reader(
                [_Outcome("COMMITTED", "req-1"), _Outcome("COMMITTED", "req-1")],
                seen,
            ),
        )
    )
    assert result.code == "POST_RESTORE_ASSET_AUDIT_OBSERVED"
    assert result.inspection == "POST_RESTORE_ASSET_AUDIT_OBSERVED"
    assert result.asset_match is True
    assert result.mismatched == ()
    assert result.authority_code == "FIELDS_OBSERVED_NOT_A_RESTORE"
    assert result.consumer_bound is True
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert result.missing == ()
    assert gateway.calls == 4
    assert g_port.binds == 4
    assert len(seen) == 2
    assert type(product_authority_port()).__name__ == "UnwiredAuthorityPort"
    assert type(product_consumer_port()).__name__ == "UnwiredConsumerPort"


def _pre_kwargs(**overrides: object) -> dict[str, object]:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    original = uuid.UUID("33333333-3333-3333-3333-333333333333")
    values: dict[str, object] = {
        "manifest_digest": _DIGEST,
        "scope_kind": "ENTERPRISE",
        "tenant_id": tenant,
        "operation_id": operation,
        "module_id": "F",
        "original_key": original,
        "g_credentials": _Credentials(),
        "c_gateway": _Gateway([_Cycle(operation), _Cycle(operation)]),
        "g_port": _GPort(
            [
                _GResult("DISABLED", "F", str(tenant)),
                _GResult("DISABLED", "F", str(tenant)),
            ]
        ),
        "l_request_outcome": _outcome_reader([], []),
        "l_trusted": object(),
        "l_store": _Store(),
        "l_permission": _Permission(),
    }
    values.update(overrides)
    return values


def test_pre_restore_authority_names_missing_uuids_without_calls() -> None:
    seen: list[object] = []
    gateway = _Gateway([])
    g_port = _GPort([])
    result = plan_pre_restore_authority(
        **_pre_kwargs(
            original_key="req-1",
            manifest_digest=None,
            c_gateway=gateway,
            g_port=g_port,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert result.code == "PRE_RESTORE_AUTHORITY_NOT_RUN"
    assert result.inspection == "PRE_RESTORE_AUTHORITY_NOT_RUN"
    assert result.missing == ("original_key", "manifest_digest")
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert result.consumer_bound is False
    assert gateway.calls == 0
    assert g_port.binds == 0
    assert seen == []


def test_pre_restore_authority_refuses_nil_uuid_or_bad_digest() -> None:
    seen: list[object] = []
    gateway = _Gateway([])
    nil = plan_pre_restore_authority(
        **_pre_kwargs(
            operation_id=uuid.UUID(int=0),
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert nil.code == "VALIDATION_FAILED"
    assert nil.inspection == "PRE_RESTORE_AUTHORITY_NOT_RUN"
    assert nil.missing == ()
    assert nil.restore_performed is False
    digest = plan_pre_restore_authority(
        **_pre_kwargs(
            manifest_digest="not-a-digest",
            c_gateway=gateway,
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert digest.code == "VALIDATION_FAILED"
    assert digest.inspection == "PRE_RESTORE_AUTHORITY_NOT_RUN"
    assert digest.backup_written is False
    assert digest.resend is False
    assert gateway.calls == 0
    assert seen == []


def test_pre_restore_authority_current_refusal_does_not_read_l() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    seen: list[object] = []
    revoked = plan_pre_restore_authority(
        **_pre_kwargs(
            c_gateway=_Gateway(
                [
                    _Cycle(operation, approval="REVOKED", claim="RELEASED", epoch=None),
                    _Cycle(operation, approval="REVOKED", claim="RELEASED", epoch=None),
                ]
            ),
            g_port=_GPort(
                [
                    _GResult("DISABLED", "F", str(tenant)),
                    _GResult("DISABLED", "F", str(tenant)),
                ]
            ),
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert revoked.code == "NO_CURRENT_AUTHORITY"
    assert revoked.inspection == "PRE_RESTORE_AUTHORITY_OBSERVED"
    assert revoked.consumer_bound is False
    assert revoked.restore_performed is False
    assert revoked.resend is False
    enabled_gateway = _Gateway(
        [_Cycle(operation), _Cycle(operation)]
    )
    enabled = plan_pre_restore_authority(
        **_pre_kwargs(
            c_gateway=enabled_gateway,
            g_port=_GPort(
                [
                    _GResult("ENABLED", "F", str(tenant)),
                    _GResult("ENABLED", "F", str(tenant)),
                ]
            ),
            l_request_outcome=_outcome_reader([], seen),
        )
    )
    assert enabled.code == "QUIESCENCE_REQUIRED"
    assert enabled.consumer_bound is False
    assert enabled.backup_written is False
    assert enabled.restore_performed is False
    assert seen == []
    assert enabled_gateway.calls == 2


def test_pre_restore_authority_observes_current_owners_without_a_target() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    original = uuid.UUID("33333333-3333-3333-3333-333333333333")
    seen: list[object] = []
    gateway = _Gateway(
        [_Cycle(operation), _Cycle(operation), _Cycle(operation), _Cycle(operation)]
    )
    g_port = _GPort(
        [
            _GResult("DISABLED", "F", str(tenant)),
            _GResult("DISABLED", "F", str(tenant)),
            _GResult("DISABLED", "F", str(tenant)),
            _GResult("DISABLED", "F", str(tenant)),
        ]
    )
    result = plan_pre_restore_authority(
        **_pre_kwargs(
            tenant_id=tenant,
            operation_id=operation,
            original_key=original,
            c_gateway=gateway,
            g_port=g_port,
            l_request_outcome=_outcome_reader(
                [
                    _Outcome("COMMITTED", str(original)),
                    _Outcome("COMMITTED", str(original)),
                ],
                seen,
            ),
        )
    )
    assert result.code == "PRE_RESTORE_AUTHORITY_OBSERVED"
    assert result.inspection == "PRE_RESTORE_AUTHORITY_OBSERVED"
    assert result.authority_code == "FIELDS_OBSERVED_NOT_A_RESTORE"
    assert result.consumer_bound is True
    assert result.missing == ()
    assert result.backup_written is False
    assert result.restore_performed is False
    assert result.resend is False
    assert gateway.calls == 4
    assert g_port.binds == 4
    assert gateway.seen == (tenant, operation)
    assert len(seen) == 2
    assert seen[0][1] == original
    assert type(seen[0][1]).__name__ == "UUID"
    assert type(product_authority_port()).__name__ == "UnwiredAuthorityPort"
    assert type(product_consumer_port()).__name__ == "UnwiredConsumerPort"


def test_pre_restore_authority_rechecks_after_l_and_a_changed_receipt() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    original = uuid.UUID("33333333-3333-3333-3333-333333333333")
    state = {
        "approval": "CONSUMED",
        "claim": "CONSUMED",
        "epoch": 1,
        "module": "DISABLED",
    }
    calls: list[str] = []

    class Cycling:
        def read_cycle(
            self, *, tenant_id: uuid.UUID, operation_id: uuid.UUID
        ) -> object:
            del tenant_id, operation_id
            calls.append("C:" + str(state["approval"]))
            found = state["epoch"]
            return _Cycle(
                operation,
                approval=str(state["approval"]),
                claim=str(state["claim"]),
                epoch=found if isinstance(found, int) else None,
            )

    class Gating:
        def bind(self, credentials: object) -> "Gating":
            del credentials
            calls.append("G:" + str(state["module"]))
            return self

        def module_state(self, module_id: str) -> object:
            return _GResult(str(state["module"]), module_id, str(tenant))

    def late(
        trusted: object, key: object, *, store: object, permission: object
    ) -> object:
        del trusted, store, permission
        calls.append("L:COMMITTED")
        state["approval"] = "REVOKED"
        state["claim"] = "RELEASED"
        state["epoch"] = None
        state["module"] = "ENABLED"
        return _Outcome("COMMITTED", str(key))

    late_result = plan_pre_restore_authority(
        **_pre_kwargs(
            tenant_id=tenant,
            operation_id=operation,
            original_key=original,
            c_gateway=Cycling(),
            g_port=Gating(),
            l_request_outcome=late,
        )
    )
    assert calls == [
        "C:CONSUMED",
        "G:DISABLED",
        "C:CONSUMED",
        "G:DISABLED",
        "L:COMMITTED",
        "L:COMMITTED",
        "C:REVOKED",
        "G:ENABLED",
        "C:REVOKED",
        "G:ENABLED",
    ]
    assert late_result.code == "QUIESCENCE_REQUIRED"
    assert late_result.inspection == "PRE_RESTORE_AUTHORITY_OBSERVED"
    assert late_result.consumer_bound is False
    assert late_result.restore_performed is False
    assert late_result.resend is False
    receipt_gateway = _Gateway([_Cycle(operation), _Cycle(operation)])
    receipt = plan_pre_restore_authority(
        **_pre_kwargs(
            original_key=original,
            c_gateway=receipt_gateway,
            g_port=_GPort(
                [
                    _GResult("DISABLED", "F", str(tenant)),
                    _GResult("DISABLED", "F", str(tenant)),
                ]
            ),
            l_request_outcome=_outcome_reader(
                [
                    BoundOutcome(
                        "COMMITTED",
                        str(original),
                        profile_id="one",
                        revision=1,
                        canonical_sha256=_DIGEST,
                    ),
                    BoundOutcome(
                        "COMMITTED",
                        str(original),
                        profile_id="two",
                        revision=1,
                        canonical_sha256=_DIGEST,
                    ),
                ],
                [],
            ),
        )
    )
    assert receipt.code == "CONSUMER_NOT_BOUND"
    assert receipt.consumer_bound is False
    assert receipt.backup_written is False
    assert receipt.restore_performed is False
    assert receipt.resend is False
    assert receipt_gateway.calls == 2


class _GPublicResult:
    """Installed G Result shape. This test double is not the G product."""

    def __init__(
        self,
        operation: str,
        registration: str,
        data_operation: str | None = None,
        **extra: object,
    ) -> None:
        payload: dict[str, object] = {
            "registration_state": registration,
            "state": "DISABLED",
        }
        if data_operation is not None:
            payload["operation"] = data_operation
        payload.update(extra)
        self.operation = operation
        self.data = payload


def test_pre_restore_authority_rejects_wrong_g_operation_and_registration() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    original = uuid.UUID("33333333-3333-3333-3333-333333333333")
    seen: list[object] = []
    gateway = _Gateway([_Cycle(operation) for _ in range(4)])
    g_port = _GPort(
        [
            _GPublicResult("get_module_state", "REGISTERED")
            for _ in range(4)
        ]
    )
    observed = plan_pre_restore_authority(
        **_pre_kwargs(
            tenant_id=tenant,
            operation_id=operation,
            original_key=original,
            c_gateway=gateway,
            g_port=g_port,
            l_request_outcome=_outcome_reader(
                [
                    _Outcome("COMMITTED", str(original)),
                    _Outcome("COMMITTED", str(original)),
                ],
                seen,
            ),
        )
    )
    assert observed.code == "PRE_RESTORE_AUTHORITY_OBSERVED"
    assert observed.consumer_bound is True
    assert observed.restore_performed is False
    assert len(seen) == 2
    assert gateway.calls == 4

    def refused(operation_name: str, registration: str, **extra: object) -> object:
        calls: list[object] = []
        result = plan_pre_restore_authority(
            **_pre_kwargs(
                c_gateway=_Gateway([_Cycle(operation), _Cycle(operation)]),
                g_port=_GPort(
                    [
                        _GPublicResult(operation_name, registration, **extra),
                        _GPublicResult(operation_name, registration, **extra),
                    ]
                ),
                l_request_outcome=_outcome_reader([], calls),
            )
        )
        assert calls == []
        assert result.consumer_bound is False
        assert result.backup_written is False
        assert result.restore_performed is False
        assert result.resend is False
        assert result.code != "PRE_RESTORE_AUTHORITY_OBSERVED"
        return result

    wrong = refused("describe_modules", "REGISTERED")
    assert wrong.code == "VALIDATION_FAILED"
    assert wrong.inspection == "PRE_RESTORE_AUTHORITY_OBSERVED"
    unregistered = refused("get_module_state", "UNREGISTERED")
    assert unregistered.code == "VALIDATION_FAILED"
    conflict = refused(
        "describe_modules", "REGISTERED", data_operation="get_module_state"
    )
    assert conflict.code == "VALIDATION_FAILED"
    assert conflict.inspection == "PRE_RESTORE_AUTHORITY_OBSERVED"
    mismatched = refused("get_module_state", "REGISTERED", module_id="G")
    assert mismatched.code == "VALIDATION_FAILED"
    other_tenant = refused(
        "get_module_state",
        "REGISTERED",
        tenant_id="99999999-9999-9999-9999-999999999999",
    )
    assert other_tenant.code == "AUTHORITY_UNKNOWN"

def test_pre_restore_authority_accepts_agreeing_g_operations() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    original = uuid.UUID("33333333-3333-3333-3333-333333333333")
    seen: list[object] = []
    result = plan_pre_restore_authority(
        **_pre_kwargs(
            tenant_id=tenant,
            operation_id=operation,
            original_key=original,
            c_gateway=_Gateway([_Cycle(operation) for _ in range(4)]),
            g_port=_GPort(
                [
                    _GPublicResult(
                        "get_module_state",
                        "REGISTERED",
                        data_operation="get_module_state",
                    )
                    for _ in range(4)
                ]
            ),
            l_request_outcome=_outcome_reader(
                [
                    _Outcome("COMMITTED", str(original)),
                    _Outcome("COMMITTED", str(original)),
                ],
                seen,
            ),
        )
    )
    assert result.code == "PRE_RESTORE_AUTHORITY_OBSERVED"
    assert result.consumer_bound is True
    assert result.restore_performed is False
    assert len(seen) == 2


def test_pre_restore_authority_refuses_explicit_malformed_g_ids() -> None:
    tenant = uuid.UUID("11111111-1111-1111-1111-111111111111")
    operation = uuid.UUID("22222222-2222-2222-2222-222222222222")
    original = uuid.UUID("33333333-3333-3333-3333-333333333333")

    def refused(**extra: object) -> object:
        calls: list[object] = []
        result = plan_pre_restore_authority(
            **_pre_kwargs(
                c_gateway=_Gateway([_Cycle(operation), _Cycle(operation)]),
                g_port=_GPort(
                    [
                        _GPublicResult("get_module_state", "REGISTERED", **extra),
                        _GPublicResult("get_module_state", "REGISTERED", **extra),
                    ]
                ),
                l_request_outcome=_outcome_reader([], calls),
            )
        )
        assert calls == []
        assert result.consumer_bound is False
        assert result.backup_written is False
        assert result.restore_performed is False
        assert result.resend is False
        assert result.code == "VALIDATION_FAILED"
        return result

    for value in (None, "", " ", False):
        refused(module_id=value)
        refused(tenant_id=value)

    seen: list[object] = []
    stated = plan_pre_restore_authority(
        **_pre_kwargs(
            tenant_id=tenant,
            operation_id=operation,
            original_key=original,
            c_gateway=_Gateway([_Cycle(operation) for _ in range(4)]),
            g_port=_GPort(
                [
                    _GPublicResult(
                        "get_module_state",
                        "REGISTERED",
                        module_id="F",
                        tenant_id=str(tenant),
                    )
                    for _ in range(4)
                ]
            ),
            l_request_outcome=_outcome_reader(
                [
                    _Outcome("COMMITTED", str(original)),
                    _Outcome("COMMITTED", str(original)),
                ],
                seen,
            ),
        )
    )
    assert stated.code == "PRE_RESTORE_AUTHORITY_OBSERVED"
    assert stated.consumer_bound is True
    assert stated.restore_performed is False
    assert len(seen) == 2
