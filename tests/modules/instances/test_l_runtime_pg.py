"""L-M1 real PostgreSQL chain. Every test is labelled REAL_PG or SYNTHETIC.

REAL_PG tests use the restricted DEV runtime role read in-process from
FERX_DEV_RUNTIME_ACCESS; the URL is never printed. Without that access they
are skipped and report NOT_RUN, never PASS.

Fixture labels:
- SYNTHETIC_TEST_FIXTURE_PERMISSION: stands in for the missing D decision
  port. L still checks the d_principals row (revoked/revisions) in the same
  transaction, so the fixture cannot pass a revoked or stale principal.
- SYNTHETIC_TEST_FIXTURE_APPROVAL: stands in for the missing C approval/claim
  port. It writes no C row and claims no C proof; product wiring keeps
  MissingApprovalProvider. Results carry approval_source with this label.
- Seed rows for fresh synthetic tenants (d_principals, g_module_states) are
  inserted through the restricted runtime role as test fixtures, not via the
  D/G providers (not present in this base).
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import cast

import psycopg
import pytest
from psycopg.types.json import Jsonb

from ferx.modules.instances.c_gateway import (
    GATEWAY_INCOMPATIBLE,
    GatewayApprovalAdapter,
)
from ferx.modules.instances.d_consumer import DConsumerAuditAppender, d_shape_problems
from ferx.modules.instances.provider_ports import (
    L_VALUES_CONFIG_KEY,
    L_VALUES_MODULE,
    L_VALUES_SCHEMA_VERSION,
    VALUES_DIGEST_MISMATCH,
    VALUES_INPUT_INVALID,
    VALUES_NOT_FOUND,
    VALUES_SCOPE_MISMATCH,
    VALUES_STORE_UNAVAILABLE,
    LValuesRefused,
    PgLValuesSource,
)
from ferx.modules.instances.runtime_publish import (
    COMMIT_MODEL_0003,
    COMMIT_MODEL_0004,
    MISSING_C,
    MISSING_D,
    ClaimProof,
    PermissionDecision,
    PgCApprovalFence,
    PgDAuditAppender,
    RuntimePublishStore,
    canonical_digest,
    get_profile_runtime,
    product_approval_port,
    product_permission_port,
    product_store,
    publish_profile_runtime,
)
from ferx.modules.instances.runtime_store import normalize_runtime_url
from ferx.modules.instances.service import (
    MODULES,
    ProfileDraft,
    Route,
    TermExample,
    TrustedContext,
)

FIXTURE_PERMISSION = "SYNTHETIC_TEST_FIXTURE_PERMISSION"
FIXTURE_APPROVAL = "SYNTHETIC_TEST_FIXTURE_APPROVAL"


def _url() -> str | None:
    path = os.environ.get("FERX_DEV_RUNTIME_ACCESS")
    if not path or not pathlib.Path(path).is_file():
        return None
    access = json.loads(pathlib.Path(path).read_text())
    value = access.get("database_url")
    return value if isinstance(value, str) and value else None


URL = _url()
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


# ---------------------------------------------------------------- fixtures


class FixturePermission:
    """SYNTHETIC_TEST_FIXTURE_PERMISSION; never product wiring."""

    def __init__(self, allow: bool = True, policy_revision: int = 1) -> None:
        self.allow = allow
        self.policy_revision = policy_revision
        self.calls: list[tuple[str, str, str]] = []

    def available(self) -> bool:
        return True

    def decide(
        self, tenant_id: str, principal_id: str, action: str, resource_ref: str
    ) -> object:
        del resource_ref
        self.calls.append((tenant_id, principal_id, action))
        return PermissionDecision(
            "ALLOW" if self.allow else "DENY",
            tenant_id,
            principal_id,
            action,
            1,
            self.policy_revision,
            FIXTURE_PERMISSION,
        )


class FixtureApproval:
    """SYNTHETIC_TEST_FIXTURE_APPROVAL; writes no C row, claims no C proof."""

    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.seen: list[tuple[str, str]] = []

    def available(self) -> bool:
        return True

    def source(self) -> str:
        return FIXTURE_APPROVAL

    def verify_in_transaction(
        self,
        cursor: object,
        tenant_id: str,
        proof: ClaimProof,
        target_ref: str,
        bound_digest: str,
    ) -> bool:
        del cursor, tenant_id, proof
        self.seen.append((target_ref, bound_digest))
        return self.ok


PROOF = ClaimProof(str(uuid.uuid4()), str(uuid.uuid4()), "fixture-holder", 1)


@dataclass
class Enterprise:
    tenant: str
    principal: str
    assignee: str


def _connect() -> psycopg.Connection[tuple[object, ...]]:
    assert URL is not None
    return psycopg.connect(normalize_runtime_url(URL), connect_timeout=5)


def _as_tenant(cursor: psycopg.Cursor[tuple[object, ...]], tenant: str) -> None:
    cursor.execute("SELECT set_config('ferx.tenant_id', %s, true)", (tenant,))


def _seed(state: str | None = "ENABLED") -> Enterprise:
    """Fresh synthetic tenant + two principals + G module state row."""

    tenant, principal, assignee = (str(uuid.uuid4()) for _ in range(3))
    with _connect() as connection, connection.transaction():
        cursor = connection.cursor()
        _as_tenant(cursor, tenant)
        for who in (principal, assignee):
            cursor.execute(
                "INSERT INTO public.d_principals (tenant_id, principal_id, create_ref, "
                "kind, issuer, subject, department_scope, revision, identity_revision, "
                "policy_revision, revoked) VALUES (%s::uuid, %s::uuid, %s, 'SERVICE', "
                "NULL, NULL, '[]'::jsonb, 1, 1, 1, false)",
                (tenant, who, f"l-m1-synthetic-fixture-{who}"),
            )
        if state is not None:
            cursor.execute(
                "INSERT INTO public.g_module_states (tenant_id, module_id, state, "
                "revision, manifest_version) VALUES (%s::uuid, 'L', %s, 1, "
                "'l-m1-synthetic-fixture')",
                (tenant, state),
            )
    return Enterprise(tenant, principal, assignee)


def _count(
    tenant: str, table: str, extra: str = "", params: Sequence[object] = ()
) -> int:
    allowed = {
        "l_instance_profile",
        "l_instance_profile_revision",
        "l_instance_route",
        "l_instance_term_example",
        "l_publish_request",
        "d_audit_events",
    }
    assert table in allowed
    column = "tenant_id::text" if table == "d_audit_events" else "tenant_id"
    with _connect() as connection, connection.transaction():
        cursor = connection.cursor()
        _as_tenant(cursor, tenant)
        cursor.execute(
            f"SELECT count(*) FROM public.{table} WHERE {column} = %s {extra}",
            (tenant, *params),
        )
        row = cursor.fetchone()
    assert row is not None
    return int(str(row[0]))


def _selection(selected: str) -> tuple[tuple[str, str], ...]:
    return tuple(
        (name, "SELECTED" if name in selected else "NOT_SELECTED") for name in MODULES
    )


def draft_a(ent: Enterprise) -> ProfileDraft:
    return ProfileDraft(
        ent.tenant,
        None,
        None,
        "SYNTHETIC_DEV",
        "SYNTHETIC",
        "synthetic-enterprise-a",
        "AGENT_PLACEHOLDER",
        _selection("ACDEFGJL"),
        (
            Route(
                "instance_admin", "instance_profile", None, None, "PENDING_ASSIGNMENT"
            ),
        ),
        (
            TermExample(
                "sample_term_a",
                "synthetic-label",
                "synthetic-term-alpha",
                "EXAMPLE_UNCONFIRMED",
                "SYNTHETIC",
            ),
        ),
    )


def draft_b(ent: Enterprise) -> ProfileDraft:
    return ProfileDraft(
        ent.tenant,
        None,
        None,
        "SYNTHETIC_DEV",
        "SYNTHETIC",
        "synthetic-enterprise-b",
        "BOT_PLACEHOLDER",
        _selection("ACDEFGL"),
        (
            Route(
                "instance_admin",
                "instance_profile",
                "principal_synthetic_b",
                None,
                "REFERENCE_UNCONFIRMED",
            ),
        ),
        (
            TermExample(
                "sample_term_b",
                "public-marker-label",
                "public-reference-marker",
                "EXAMPLE_UNCONFIRMED",
                "PUBLIC_REFERENCE",
            ),
        ),
    )


def _ctx(ent: Enterprise, **flags: object) -> TrustedContext:
    return TrustedContext(ent.tenant, ent.principal, **flags)


def _publish(
    ent: Enterprise,
    draft: ProfileDraft,
    *,
    key: str | None = None,
    create: bool = True,
    expected: int | None = None,
    permission: FixturePermission | None = None,
    approval: object | None = None,
    store: RuntimePublishStore | None = None,
    **extra: object,
):  # type: ignore[no-untyped-def]
    assert URL is not None
    return publish_profile_runtime(
        _ctx(ent),
        draft,
        store=store or RuntimePublishStore(URL),
        permission=permission or FixturePermission(),
        approval=approval or FixtureApproval(),  # type: ignore[arg-type]
        request_key=key or f"req-{uuid.uuid4()}",
        create=create,
        expected_revision=expected,
        approval_proof=PROOF,
        **extra,  # type: ignore[arg-type]
    )


@pytest.fixture(scope="module")
def pair() -> Iterator[tuple[Enterprise, Enterprise]]:
    if URL is None:
        pytest.skip("NOT_RUN: no DEV runtime access")
    yield _seed(), _seed()


# ---------------------------------------------------------------- REAL_PG


@needs_pg
def test_real_pg_l_m1_instances_two_enterprises_persist_and_restart(
    pair: tuple[Enterprise, Enterprise],
) -> None:
    """REAL_PG L-M1-INSTANCES: write both, update A, independent process read-back."""

    a, b = pair
    first = _publish(a, draft_a(a))
    second = _publish(b, draft_b(b))
    assert (first.code, second.code) == ("PUBLISHED", "PUBLISHED")
    assert first.real_commit and second.real_commit
    assert first.profile is not None and second.profile is not None
    assert first.profile.mode == "AGENT_PLACEHOLDER"
    assert second.profile.mode == "BOT_PLACEHOLDER"
    assert dict(first.profile.module_selection)["J"] == "SELECTED"
    assert dict(second.profile.module_selection)["J"] == "NOT_SELECTED"
    # Missing responsible person stays pending: no recipients, no broadcast.
    assert first.profile.routes[0].status == "PENDING_ASSIGNMENT"
    assert first.recipients == () and first.broadcast is False
    assert first.approval_source == FIXTURE_APPROVAL
    assert first.permission_source == FIXTURE_PERMISSION
    assert first.c_approval_consumed is False
    # Assigning a real D principal in revision 2 of A.
    assigned = replace(
        draft_a(a),
        profile_id=first.profile.profile_id,
        revision=1,
        responsibility_routes=(
            Route("instance_admin", "instance_profile", a.assignee, None, "ASSIGNED"),
        ),
    )
    update = _publish(a, assigned, create=False, expected=1)
    assert update.code == "PUBLISHED" and update.profile is not None
    assert update.profile.revision == 2
    assert update.recipients == (a.assignee,) and update.broadcast is False
    assert _count(a.tenant, "l_instance_profile_revision") == 2
    assert (
        _count(
            a.tenant,
            "d_audit_events",
            "AND action = %s",
            ("l.instance_profile.publish",),
        )
        == 2
    )
    expected = {
        a.tenant: (2, update.canonical_sha256, "AGENT_PLACEHOLDER"),
        b.tenant: (1, second.canonical_sha256, "BOT_PLACEHOLDER"),
    }
    child = (
        "import json,os,sys\n"
        "from ferx.modules.instances.runtime_publish import RuntimePublishStore, PermissionDecision\n"
        "store=RuntimePublishStore.from_environment()\n"
        "out={'pid':os.getpid()}\n"
        "for t,p in json.loads(os.environ['L_READBACK']).items():\n"
        "  d=PermissionDecision('ALLOW',t,p,'l.instance_profile.read',1,1,'SYNTHETIC_TEST_FIXTURE_PERMISSION')\n"
        "  r=store.load(t,p,d)\n"
        "  out[t]=[r.code, r.profile.revision if r.profile else None, r.canonical_sha256,"
        " r.profile.mode if r.profile else None]\n"
        "print(json.dumps(out))\n"
    )
    env = dict(os.environ)
    env["L_READBACK"] = json.dumps({a.tenant: a.principal, b.tenant: b.principal})
    env["PYTHONPATH"] = os.pathsep.join(["src", env.get("PYTHONPATH", "")])
    done = subprocess.run(
        [sys.executable, "-c", child],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-400:]
    seen = json.loads(done.stdout)
    assert seen["pid"] != os.getpid()
    for tenant, (revision, digest, mode) in expected.items():
        assert seen[tenant] == ["PROFILE", revision, digest, mode]


@needs_pg
def test_real_pg_l_m1_denial_cross_tenant_and_stale(
    pair: tuple[Enterprise, Enterprise],
) -> None:
    """REAL_PG L-M1-DENIAL: cross-enterprise and old revision refused, no overwrite."""

    a, b = pair
    assert URL is not None
    store = RuntimePublishStore(URL)
    before_b = get_profile_runtime(_ctx(b), store=store, permission=FixturePermission())
    before_a = get_profile_runtime(_ctx(a), store=store, permission=FixturePermission())
    assert before_a.code == before_b.code == "PROFILE"
    assert before_a.profile is not None and before_b.profile is not None
    # A writes a draft naming B's tenant.
    foreign = _publish(a, draft_b(b))
    assert foreign.code == "TENANT_FORBIDDEN" and not foreign.revision_unchanged_claimed
    # A reads with B's tenant claim.
    claim = get_profile_runtime(
        _ctx(a), store=store, permission=FixturePermission(), tenant_claim=b.tenant
    )
    assert claim.code == "TENANT_FORBIDDEN" and claim.profile is None
    # RLS: under A's tenant GUC no B row is visible at all.
    with _connect() as connection, connection.transaction():
        cursor = connection.cursor()
        _as_tenant(cursor, a.tenant)
        cursor.execute(
            "SELECT count(*) FROM public.l_instance_profile_revision WHERE tenant_id = %s",
            (b.tenant,),
        )
        assert cursor.fetchone() == (0,)
        # RLS WITH CHECK: A's session cannot insert a row tagged with B.
        with (
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            connection.transaction(),
        ):
            cursor.execute(
                "INSERT INTO public.l_publish_request (tenant_id, request_key, "
                "payload_hash, state) VALUES (%s, 'x', %s, 'PENDING')",
                (b.tenant, "0" * 64),
            )
    # Stale expected revision on A (current is 2).
    stale = replace(draft_a(a), profile_id=before_a.profile.profile_id, revision=1)
    refused = _publish(a, stale, create=False, expected=1)
    assert refused.code == "STALE_REVISION" and refused.revision_unchanged_claimed
    # Second create for an existing tenant.
    again = _publish(b, draft_b(b))
    assert again.code == "TARGET_EXISTS"
    after_a = get_profile_runtime(_ctx(a), store=store, permission=FixturePermission())
    after_b = get_profile_runtime(_ctx(b), store=store, permission=FixturePermission())
    assert after_a.canonical_sha256 == before_a.canonical_sha256
    assert after_b.canonical_sha256 == before_b.canonical_sha256
    assert _count(a.tenant, "l_instance_profile_revision") == 2
    assert _count(b.tenant, "l_instance_profile_revision") == 1


@needs_pg
def test_real_pg_idempotent_replay_conflict_and_unknown() -> None:
    """REAL_PG: same key replays, different payload conflicts, UNKNOWN keeps key."""

    ent = _seed()
    key = f"req-{uuid.uuid4()}"
    first = _publish(ent, draft_a(ent), key=key)
    assert first.code == "PUBLISHED" and first.new_revision_created
    replay = _publish(ent, draft_a(ent), key=key)
    assert replay.code == "PUBLISHED" and replay.replayed and not replay.real_commit
    assert replay.canonical_sha256 == first.canonical_sha256
    changed = replace(draft_a(ent), display_name="synthetic-enterprise-a2")
    conflict = _publish(ent, changed, key=key)
    assert conflict.code == "IDEMPOTENCY_CONFLICT"
    assert _count(ent.tenant, "l_instance_profile_revision") == 1
    # A key recorded UNKNOWN (lost commit ack) is never re-published or re-keyed.
    unknown_key = f"req-{uuid.uuid4()}"
    with _connect() as connection, connection.transaction():
        cursor = connection.cursor()
        _as_tenant(cursor, ent.tenant)
        cursor.execute(
            "INSERT INTO public.l_publish_request (tenant_id, request_key, payload_hash, "
            "state) VALUES (%s, %s, %s, 'UNKNOWN')",
            (ent.tenant, unknown_key, "1" * 64),
        )
    assert first.profile is not None
    update = replace(draft_a(ent), profile_id=first.profile.profile_id, revision=1)
    held = _publish(ent, update, key=unknown_key, create=False, expected=1)
    assert held.code == "OUTCOME_UNKNOWN" and held.request_key == unknown_key
    assert _count(ent.tenant, "l_instance_profile_revision") == 1
    assert (
        _count(ent.tenant, "l_publish_request", "AND request_key = %s", (unknown_key,))
        == 1
    )


@needs_pg
def test_real_pg_single_transaction_rollback_on_audit_failure() -> None:
    """REAL_PG: an audit failure after the L inserts leaves no L row and no audit row."""

    ent = _seed()

    class Exploding(PgDAuditAppender):
        def append(self, cursor, event):  # type: ignore[no-untyped-def]
            super().append(cursor, event)
            raise RuntimeError("audit sink failed after insert")

    with pytest.raises(RuntimeError):
        _publish(ent, draft_a(ent), audit=Exploding())
    for table in (
        "l_instance_profile",
        "l_instance_profile_revision",
        "l_instance_route",
        "l_instance_term_example",
        "l_publish_request",
        "d_audit_events",
    ):
        assert _count(ent.tenant, table) == 0, table


@needs_pg
def test_real_pg_g_switch_and_missing_config_refuse_without_writes() -> None:
    """REAL_PG: G module L DISABLED or absent refuses; nothing is written."""

    disabled = _seed("DISABLED")
    missing = _seed(None)
    off = _publish(disabled, draft_a(disabled))
    absent = _publish(missing, draft_a(missing))
    assert off.code == "MODULE_DISABLED"
    assert (absent.code, absent.detail) == (
        "DEPENDENCY_UNAVAILABLE",
        "G_MODULE_STATE_MISSING",
    )
    assert URL is not None
    read = get_profile_runtime(
        _ctx(disabled), store=RuntimePublishStore(URL), permission=FixturePermission()
    )
    assert read.code == "MODULE_DISABLED" and read.profile is None
    for ent in (disabled, missing):
        assert _count(ent.tenant, "l_instance_profile_revision") == 0
        assert _count(ent.tenant, "d_audit_events") == 0


@needs_pg
def test_real_pg_d_fence_revoked_stale_policy_and_bad_assignee() -> None:
    """REAL_PG: a fixture ALLOW cannot pass a revoked principal or stale policy."""

    ent = _seed()
    stale = _publish(ent, draft_a(ent), permission=FixturePermission(policy_revision=7))
    assert (stale.code, stale.detail) == ("PERMISSION_DENIED", "D_PRINCIPAL_FENCE")
    deny = _publish(ent, draft_a(ent), permission=FixturePermission(allow=False))
    assert deny.code == "PERMISSION_DENIED"
    ghost = replace(
        draft_a(ent),
        responsibility_routes=(
            Route(
                "instance_admin",
                "instance_profile",
                str(uuid.uuid4()),
                None,
                "ASSIGNED",
            ),
        ),
    )
    bad = _publish(ent, ghost)
    assert (bad.code, bad.detail) == (
        "REFERENCE_INVALID",
        "ASSIGNED_PRINCIPAL_NOT_ACTIVE",
    )
    with _connect() as connection, connection.transaction():
        cursor = connection.cursor()
        _as_tenant(cursor, ent.tenant)
        cursor.execute(
            "UPDATE public.d_principals SET revoked = true WHERE tenant_id = %s::uuid "
            "AND principal_id = %s::uuid",
            (ent.tenant, ent.principal),
        )
    revoked = _publish(ent, draft_a(ent))
    assert revoked.code == "PERMISSION_DENIED"
    assert _count(ent.tenant, "l_instance_profile_revision") == 0


@needs_pg
def test_real_pg_c_fence_rejects_unknown_claim_without_writes() -> None:
    """REAL_PG: the read-only C fence finds no matching C claim and refuses."""

    ent = _seed()
    refused = _publish(ent, draft_a(ent), approval=PgCApprovalFence())
    assert (refused.code, refused.detail) == (
        "APPROVAL_REJECTED",
        "C_FENCE_NOT_SATISFIED",
    )
    assert _count(ent.tenant, "l_instance_profile_revision") == 0
    assert _count(ent.tenant, "l_publish_request") == 0


@needs_pg
def test_real_pg_audit_row_matches_d_event_shape() -> None:
    """REAL_PG: the audit row digest equals the canonical digest of its event."""

    ent = _seed()
    done = _publish(ent, draft_a(ent))
    assert done.audit_ref is not None
    with _connect() as connection, connection.transaction():
        cursor = connection.cursor()
        _as_tenant(cursor, ent.tenant)
        cursor.execute(
            "SELECT payload, payload_digest, action, event_id::text FROM "
            "public.d_audit_events WHERE tenant_id = %s::uuid AND audit_ref = %s::uuid",
            (ent.tenant, done.audit_ref),
        )
        row = cursor.fetchone()
    assert row is not None
    payload = row[0]
    assert isinstance(payload, dict)
    assert canonical_digest(payload) == row[1]
    assert row[2] == "l.instance_profile.publish" and payload["event_id"] == row[3]
    assert payload["actor_id"] == ent.principal and payload["result"] == "CREATED"
    assert payload["payload"]["after_digest"] == done.canonical_sha256


# ---------------------------------------------------------------- SYNTHETIC


def test_synthetic_product_wiring_rejects_missing_d_and_c_providers() -> None:
    """SYNTHETIC: product ports are explicit missing-provider refusals; no DB."""

    ent = Enterprise(str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()))
    ctx = TrustedContext(
        ent.tenant, ent.principal, read_permitted=True, publish_permitted=True
    )
    no_d = publish_profile_runtime(
        ctx,
        draft_a(ent),
        store=None,
        permission=product_permission_port(),
        approval=product_approval_port(),
        request_key="k",
        create=True,
        expected_revision=None,
        approval_proof=PROOF,
    )
    assert (no_d.code, no_d.detail) == ("DEPENDENCY_UNAVAILABLE", MISSING_D)
    no_c = publish_profile_runtime(
        ctx,
        draft_a(ent),
        store=None,
        permission=FixturePermission(),
        approval=product_approval_port(),
        request_key="k",
        create=True,
        expected_revision=None,
        approval_proof=PROOF,
    )
    assert (no_c.code, no_c.detail) == ("DEPENDENCY_UNAVAILABLE", MISSING_C)
    read = get_profile_runtime(ctx, store=None, permission=product_permission_port())
    assert (read.code, read.detail) == ("DEPENDENCY_UNAVAILABLE", MISSING_D)
    assert not no_d.real_commit and not no_c.real_commit


def test_synthetic_self_reported_bools_and_bad_proof_are_not_authority() -> None:
    """SYNTHETIC: TrustedContext bools never replace D; a non-proof never passes C."""

    ent = Enterprise(str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()))
    ctx = TrustedContext(ent.tenant, ent.principal, publish_permitted=True)
    result = publish_profile_runtime(
        ctx,
        draft_a(ent),
        store=None,
        permission=None,
        approval=FixtureApproval(),
        request_key="k",
        create=True,
        expected_revision=None,
        approval_proof=PROOF,
    )
    assert (result.code, result.detail) == ("DEPENDENCY_UNAVAILABLE", MISSING_D)
    fake = publish_profile_runtime(
        ctx,
        draft_a(ent),
        store=None,
        permission=FixturePermission(),
        approval=FixtureApproval(),
        request_key="k",
        create=True,
        expected_revision=None,
        approval_proof={"claim": True},
    )
    assert fake.code == "APPROVAL_REJECTED"
    bad_tenant = publish_profile_runtime(
        TrustedContext("tenant_synthetic_a", ent.principal),
        draft_a(ent),
        store=None,
        permission=FixturePermission(),
        approval=FixtureApproval(),
        request_key="k",
        create=True,
        expected_revision=None,
        approval_proof=PROOF,
    )
    assert bad_tenant.code == "UNAUTHENTICATED"


# ---------------------------------------------------------------- provider ports
# L as a provider: G ValuesPort-shaped immutable values + current binding.


def _ports() -> PgLValuesSource:
    assert URL is not None
    return PgLValuesSource(URL)


def _l_rows(tenant: str) -> tuple[int, ...]:
    return tuple(
        _count(tenant, name)
        for name in (
            "l_instance_profile",
            "l_instance_profile_revision",
            "l_publish_request",
            "d_audit_events",
        )
    )


@needs_pg
def test_real_pg_values_port_immutable_revisions_and_current_binding() -> None:
    """REAL_PG: G ValuesPort shape; old revision stays readable, current moves."""

    ent = _seed()
    ports = _ports()
    assert ports.current_reference(ent.tenant) is None
    first = _publish(ent, draft_a(ent))
    assert first.code == "PUBLISHED" and first.profile is not None
    ref1 = ports.current_reference(ent.tenant)
    assert ref1 == {
        "values_ref": first.profile.profile_id,
        "values_revision": 1,
        "payload_digest": first.canonical_sha256,
    }
    snap1 = ports.read(
        {"tenant_id": ent.tenant},
        L_VALUES_MODULE,
        L_VALUES_CONFIG_KEY,
        L_VALUES_SCHEMA_VERSION,
        ref1,
    )
    assert snap1["source_kind"] == "SYNTHETIC_L_IMMUTABLE_VALUES"
    assert snap1["current"] is True and snap1["reference"] == ref1
    values1 = snap1["values"]
    assert isinstance(values1, dict)
    assert canonical_digest(values1) == ref1["payload_digest"]
    assert values1["display_name"] == "synthetic-enterprise-a"
    second = _publish(
        ent,
        replace(
            draft_a(ent),
            profile_id=first.profile.profile_id,
            revision=1,
            display_name="synthetic-enterprise-a2",
        ),
        create=False,
        expected=1,
    )
    assert second.code == "PUBLISHED"
    ref2 = ports.current_reference(ent.tenant)
    assert ref2 is not None and ref2["values_revision"] == 2
    before = _l_rows(ent.tenant)
    old = ports.read(
        {"tenant_id": ent.tenant},
        L_VALUES_MODULE,
        L_VALUES_CONFIG_KEY,
        L_VALUES_SCHEMA_VERSION,
        ref1,
    )
    assert old["current"] is False and old["values"] == values1
    new = ports.read(
        {"tenant_id": ent.tenant},
        L_VALUES_MODULE,
        L_VALUES_CONFIG_KEY,
        L_VALUES_SCHEMA_VERSION,
        ref2,
    )
    assert new["current"] is True
    assert cast(dict[str, object], new["values"])["display_name"] == (
        "synthetic-enterprise-a2"
    )
    # Read-only: no L, publish-request or audit row was added by the reads.
    assert _l_rows(ent.tenant) == before


@needs_pg
def test_real_pg_values_port_cross_tenant_and_digest_refused() -> None:
    """REAL_PG: another tenant's reference is invisible; a wrong digest refuses."""

    a, b = _seed(), _seed()
    published = _publish(a, draft_a(a))
    assert published.code == "PUBLISHED"
    ports = _ports()
    ref = ports.current_reference(a.tenant)
    assert ref is not None
    with pytest.raises(LValuesRefused) as cross:
        ports.read(
            {"tenant_id": b.tenant},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            ref,
        )
    assert cross.value.code == VALUES_NOT_FOUND
    wrong = dict(ref, payload_digest="0" * 64)
    with pytest.raises(LValuesRefused) as digest:
        ports.read(
            {"tenant_id": a.tenant},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            wrong,
        )
    assert digest.value.code == VALUES_DIGEST_MISMATCH
    missing = dict(ref, values_revision=99)
    with pytest.raises(LValuesRefused) as absent:
        ports.read(
            {"tenant_id": a.tenant},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            missing,
        )
    assert absent.value.code == VALUES_NOT_FOUND
    assert ports.current_reference(b.tenant) is None


def test_synthetic_values_port_rejects_bad_scope_and_input_before_db() -> None:
    """SYNTHETIC: scope/input refusals happen before any connection; no DB."""

    def _no_db(url: str) -> psycopg.Connection[tuple[object, ...]]:
        raise AssertionError("must not connect")

    ports = PgLValuesSource("unused", connector=_no_db)
    tenant = str(uuid.uuid4())
    good = {
        "values_ref": str(uuid.uuid4()),
        "values_revision": 1,
        "payload_digest": "a" * 64,
    }
    cases: list[tuple[object, str, str, str, object, str]] = [
        (
            {"tenant_id": tenant},
            "G",
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            good,
            VALUES_SCOPE_MISMATCH,
        ),
        (
            {"tenant_id": tenant},
            L_VALUES_MODULE,
            "other.key",
            L_VALUES_SCHEMA_VERSION,
            good,
            VALUES_SCOPE_MISMATCH,
        ),
        (
            {"tenant_id": tenant},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            "v0",
            good,
            VALUES_SCOPE_MISMATCH,
        ),
        (
            {"tenant_id": "not-a-uuid"},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            good,
            VALUES_INPUT_INVALID,
        ),
        (
            {},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            good,
            VALUES_INPUT_INVALID,
        ),
        (
            {"tenant_id": tenant},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            dict(good, values_revision=True),
            VALUES_INPUT_INVALID,
        ),
        (
            {"tenant_id": tenant},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            dict(good, values_revision=0),
            VALUES_INPUT_INVALID,
        ),
        (
            {"tenant_id": tenant},
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
            dict(good, payload_digest="A" * 64),
            VALUES_INPUT_INVALID,
        ),
    ]
    for context, module, key, version, reference, code in cases:
        with pytest.raises(LValuesRefused) as refused:
            ports.read(context, module, key, version, reference)
        assert refused.value.code == code
    with pytest.raises(LValuesRefused) as bad_tenant:
        ports.current_reference("x")
    assert bad_tenant.value.code == VALUES_INPUT_INVALID


def test_synthetic_values_port_unreachable_store_is_unavailable() -> None:
    """SYNTHETIC: a connection failure is L_RUNTIME_STORE_UNAVAILABLE, not empty."""

    def _down(url: str) -> psycopg.Connection[tuple[object, ...]]:
        raise psycopg.OperationalError("down")

    ports = PgLValuesSource("unused", connector=_down)
    with pytest.raises(LValuesRefused) as refused:
        ports.current_reference(str(uuid.uuid4()))
    assert refused.value.code == VALUES_STORE_UNAVAILABLE


# ---------------------------------------------------------------- 0004 / C gateway


class _Gateway08d78a0Shape:
    """SYNTHETIC_TEST_FIXTURE: structural double of Cursor 08d78a0 (not C code)."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def issue_record_approval(self, **kwargs: object) -> object:
        self.calls.append("issue")
        return None

    def claim(self, **kwargs: object) -> object:
        self.calls.append("claim")
        return None

    def consume(self, **kwargs: object) -> str:
        self.calls.append("consume")
        return "SIMULATED_RECORDED"

    def mark_unknown(self, **kwargs: object) -> None:
        self.calls.append("mark_unknown")

    def mark_not_sent(self, **kwargs: object) -> None:
        self.calls.append("mark_not_sent")

    def read_cycle(self, **kwargs: object) -> object | None:
        self.calls.append("read_cycle")
        return None


class _GatewayWithSameTxConsume(_Gateway08d78a0Shape):
    """SYNTHETIC_TEST_FIXTURE: the shape L asks C for (GAP-L-C-01 item 3)."""

    def consume_in_transaction(self, cursor: object, **kwargs: object) -> str:
        self.calls.append("consume_in_transaction")
        return "SIMULATED_RECORDED"


def _no_connect(url: str) -> psycopg.Connection[tuple[object, ...]]:
    raise AssertionError("must not connect")


def test_synthetic_c_gateway_08d78a0_shape_is_unavailable() -> None:
    """SYNTHETIC: 08d78a0 has no same-transaction consume; publish stays refused."""

    gateway = _Gateway08d78a0Shape()
    adapter = GatewayApprovalAdapter(gateway)
    assert adapter.available() is False
    assert adapter.incompatibility() == GATEWAY_INCOMPATIBLE
    assert isinstance(product_approval_port(), type(product_approval_port()))
    assert product_approval_port().available() is False
    ent = Enterprise(str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()))
    result = publish_profile_runtime(
        _ctx(ent),
        draft_a(ent),
        store=RuntimePublishStore("unused", connector=_no_connect),
        permission=FixturePermission(),
        approval=adapter,
        request_key=f"req-{uuid.uuid4()}",
        create=True,
        expected_revision=None,
        approval_proof=PROOF,
    )
    assert (result.code, result.detail) == ("DEPENDENCY_UNAVAILABLE", MISSING_C)
    assert result.c_approval_consumed is False
    assert gateway.calls == []
    with pytest.raises(ValueError):
        RuntimePublishStore("unused", commit_model="UPDATE_TO_COMMITTED")


@needs_pg
def test_real_pg_c_gateway_adapter_fences_before_consume() -> None:
    """REAL_PG: an unknown claim fails the C fence; C consume is never called."""

    ent = _seed()
    gateway = _GatewayWithSameTxConsume()
    adapter = GatewayApprovalAdapter(gateway)
    assert adapter.available() is True
    result = _publish(ent, draft_a(ent), approval=adapter)
    assert (result.code, result.detail) == (
        "APPROVAL_REJECTED",
        "C_FENCE_NOT_SATISFIED",
    )
    assert gateway.calls == []
    assert _count(ent.tenant, "l_instance_profile_revision") == 0
    assert _count(ent.tenant, "l_publish_request") == 0


@needs_pg
def test_real_pg_commit_model_0004_accepted_on_admitted_0004() -> None:
    """REAL_PG_0004: on the admitted head 0004 the same-transaction COMMITTED
    append succeeds (history: on 0003 it was refused by RLS and rolled back,
    kept in the a778e32f delivery logs). The pinned default product_store stays
    the PENDING model; commit_0004.committed_store selects COMMITTED."""

    ent = _seed()
    assert URL is not None
    store = RuntimePublishStore(URL, commit_model=COMMIT_MODEL_0004)
    assert store.commit_model == COMMIT_MODEL_0004
    default = product_store()
    assert default is None or default.commit_model == COMMIT_MODEL_0003
    result = _publish(ent, draft_a(ent), store=store)
    assert result.code == "PUBLISHED" and result.real_commit
    assert _count(ent.tenant, "l_publish_request") == 1
    assert (
        _count(ent.tenant, "l_publish_request", "AND state = %s", ("COMMITTED",)) == 1
    )
    for table in (
        "l_instance_profile",
        "l_instance_profile_revision",
        "d_audit_events",
    ):
        assert _count(ent.tenant, table) == 1


class FixtureDConsumer:
    """SYNTHETIC_TEST_FIXTURE_D_CONSUMER: stands in for Codex D b39a76d
    ``BoundConsumer.append`` (local commit, NOT fixed-delivered). It inserts the
    received public event in the caller's transaction and does NOT perform D's
    principal / evidence-authority re-check. Product wiring is unchanged."""

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    def append(self, transaction: object, event: object) -> str:
        assert isinstance(transaction, psycopg.Cursor)
        assert isinstance(event, dict)
        self.events.append(dict(event))
        reference = str(uuid.uuid4())
        transaction.execute(
            "INSERT INTO public.d_audit_events (tenant_id, event_id, audit_ref, "
            "action, occurred_at, payload_digest, payload) VALUES (%s::uuid, "
            "%s::uuid, %s::uuid, %s, %s::timestamptz, %s, %s)",
            (
                event["tenant_id"],
                event["event_id"],
                reference,
                event["action"],
                event["occurred_at"],
                _d_digest(event),
                Jsonb(event),
            ),
        )
        return reference


def _d_digest(value: object) -> str:
    import hashlib

    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@needs_pg
def test_real_pg_d_consumer_audit_adapter_strips_helper_and_fails_closed() -> None:
    """REAL_PG: D-shaped audit adapter (b39a76d shape) in the L transaction.

    The fixture D consumer receives only the public D fields; a missing D port
    raises DAuditRefused (a psycopg.Error) and L rolls everything back.
    """

    ent = _seed()
    bound = FixtureDConsumer()
    done = _publish(ent, draft_a(ent), audit=DConsumerAuditAppender(bound))
    assert done.code == "PUBLISHED" and done.audit_ref is not None
    assert len(bound.events) == 1
    event = bound.events[0]
    assert not any(key.startswith("_") for key in event)
    assert d_shape_problems(event) == ()
    with _connect() as connection, connection.transaction():
        cursor = connection.cursor()
        _as_tenant(cursor, ent.tenant)
        cursor.execute(
            "SELECT payload, payload_digest FROM public.d_audit_events "
            "WHERE tenant_id = %s::uuid AND audit_ref = %s::uuid",
            (ent.tenant, done.audit_ref),
        )
        row = cursor.fetchone()
    assert row is not None and row[0] == event and row[1] == canonical_digest(event)

    other = _seed()
    refused = _publish(other, draft_a(other), audit=DConsumerAuditAppender(None))
    assert (refused.code, refused.detail) == ("STORE_REJECTED", "ROLLED_BACK")
    assert refused.audit_ref is None
    for table in (
        "l_instance_profile",
        "l_instance_profile_revision",
        "l_publish_request",
        "d_audit_events",
    ):
        assert _count(other.tenant, table) == 0, table
