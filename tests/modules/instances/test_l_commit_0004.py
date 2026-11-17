"""L COMMITTED publish on the admitted DEV head 0004 (COMMON 441c0d79).

Labels:
- REAL_PG_0004: real DEV PostgreSQL 17 through the restricted runtime role;
  head 0004 is the coordinator's last-admitted head (05:30 CST notice), L does
  not read alembic_version.
- REAL_PG_REAL_D_PROVIDER: real self-verified D c765951b admission /
  ``BoundConsumer.decide`` (RESTRICTED_DEV, P1-L-M1-01) and real
  ``BoundConsumer.append`` inside the L publish transaction (synthetic parts in
  ``real_d.SYNTHETIC_PARTS``).
- SYNTHETIC_TEST_FIXTURE_C_ROWS: c_task / c_operation / c_approval / c_claim
  rows are inserted by this test through the runtime role. They are NOT
  C-issued; C 0689a5e is incomplete. ``PgCApprovalFence`` reads them read-only
  in the L transaction; no real C approval is claimed and no C approval is
  consumed.
- SYNTHETIC_FAULT: the lost COMMIT acknowledgement is injected by a connector
  wrapper around the real connection.
- SYNTHETIC_TEST_FIXTURE_PERMISSION_CHILD: the independent child process gets
  the parent's real D decision revisions as a fixed decision; L still fences
  the d_principals row in the child's own transaction.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from ferx.modules.instances.commit_0004 import (
    ADMITTED_HEAD,
    INSTALLED_COMMIT_MODEL,
    committed_product_store,
    committed_store,
    request_outcome,
)
from ferx.modules.instances.consumer_bridge import (
    L_PROFILE_FIELDS,
    DConsumerPermissionAdapterV2,
)
from ferx.modules.instances.d_consumer import DConsumerAuditAppender
from ferx.modules.instances.d_owner_resource import LProfilePolicyResource
from ferx.modules.instances.provider_ports import PgLValuesSource
from ferx.modules.instances.runtime_publish import (
    COMMIT_MODEL_0004,
    PUBLISH_ACTION,
    READ_ACTION,
    ClaimProof,
    PgCApprovalFence,
    get_profile_runtime,
    publish_profile_runtime,
    publish_target_ref,
)
from ferx.modules.instances.service import _payload_hash
from tests.modules.instances import peer_self_verified as sv
from tests.modules.instances.current_providers import TASK as _CURRENT_TASK
from tests.modules.instances.real_d import Grant, real_d
from tests.modules.instances.test_l_runtime_pg import (
    URL,
    _as_tenant,
    _connect,
    _count,
    _ctx,
    _seed,
    draft_a,
    draft_b,
)

TASK = _CURRENT_TASK  # M2: admitted task (FERX_TASK_ID), not M1
HOLDER = "l-m1-synthetic-fixture-holder"
C_FIXTURE = "SYNTHETIC_TEST_FIXTURE_C_ROWS"
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


# ---------------------------------------------------------------- helpers


@dataclasses.dataclass
class World:
    ent: object
    rd: object
    permission: DConsumerPermissionAdapterV2
    audit: DConsumerAuditAppender


@contextmanager
def _world() -> Iterator[World]:
    assert URL is not None
    ent = dataclasses.replace(_seed(), principal=str(uuid.uuid4()))
    owner = LProfilePolicyResource(PgLValuesSource(URL).current_reference)
    rd = real_d(
        URL,
        ent.tenant,
        ent.principal,
        owner,
        [
            Grant("instance_profile", ent.tenant, PUBLISH_ACTION, L_PROFILE_FIELDS),
            Grant("instance_profile", ent.tenant, READ_ACTION, L_PROFILE_FIELDS),
        ],
    )
    if rd is None:
        pytest.skip("NOT_RUN: self-verified D c765 input or L D admission unavailable")
    try:
        yield World(
            ent,
            rd,
            DConsumerPermissionAdapterV2(
                rd.bound, L_PROFILE_FIELDS, require_runtime=True, expected_task_id=TASK
            ),
            DConsumerAuditAppender(rd.bound),
        )
    finally:
        rd.dispose()


def _c_fixture(tenant: str, principal: str, target: str, bound: str) -> ClaimProof:
    """SYNTHETIC_TEST_FIXTURE_C_ROWS bound to one exact L target and digest."""

    operation, proof_id, approval, intent, task, audit = (
        str(uuid.uuid4()) for _ in range(6)
    )
    later = datetime.now(UTC) + timedelta(hours=1)
    with _connect() as connection, connection.transaction():
        cur = connection.cursor()
        _as_tenant(cur, tenant)
        cur.execute(
            "INSERT INTO public.d_audit_events VALUES (%s, %s, %s, 'fixture.seed', "
            "now(), %s, %s)",
            (tenant, str(uuid.uuid4()), audit, "f" * 64, Jsonb({"fixture": C_FIXTURE})),
        )
        cur.execute(
            "INSERT INTO public.c_task VALUES (%s, %s, %s, 'fixed.record-only', "
            "'OPEN', %s)",
            (tenant, task, principal, audit),
        )
        cur.execute(
            "INSERT INTO public.c_operation (tenant_id, operation_id, task_id, state, "
            "target_ref, action, param_digest, quantity, revision, bound_digest, "
            "origin_idempotency_key, approval_id, approval_state, approval_expires_at, "
            "claim_proof_id, claim_state, holder_id, lease_epoch, lease_expires_at, "
            "intent_id, intent_state, audit_ref) VALUES (%s, %s, %s, 'CLAIMED', %s, "
            "'record', %s, 1, 1, %s, %s, %s, 'APPROVED', %s, %s, 'CLAIMED', %s, 1, %s, "
            "%s, 'PERSISTED', %s)",
            (
                tenant,
                operation,
                task,
                target,
                bound,
                bound,
                str(uuid.uuid4()),
                approval,
                later,
                proof_id,
                HOLDER,
                later,
                intent,
                audit,
            ),
        )
        cur.execute(
            "INSERT INTO public.c_approval (tenant_id, operation_id, approval_id, "
            "target_ref, action, param_digest, quantity, revision, bound_digest, "
            "expires_at, state, audit_ref) VALUES (%s, %s, %s, %s, 'record', %s, 1, 1, "
            "%s, %s, 'APPROVED', %s)",
            (tenant, operation, approval, target, bound, bound, later, audit),
        )
        cur.execute(
            "INSERT INTO public.c_claim (tenant_id, operation_id, claim_proof_id, "
            "intent_id, holder_id, lease_epoch, lease_expires_at, state, intent_state, "
            "audit_ref) VALUES (%s, %s, %s, %s, %s, 1, %s, 'CLAIMED', 'PERSISTED', %s)",
            (tenant, operation, proof_id, intent, HOLDER, later, audit),
        )
    return ClaimProof(operation, proof_id, HOLDER, 1)


def _create(w: World, draft, *, key: str, store=None, pid: str | None = None):  # type: ignore[no-untyped-def]
    assert URL is not None
    ent = w.ent
    pid = pid or str(uuid.uuid4())
    proof = _c_fixture(
        ent.tenant,
        ent.principal,
        publish_target_ref(ent.tenant, pid, 1),
        _payload_hash(ent.tenant, True, None, draft),
    )
    return publish_profile_runtime(
        _ctx(ent),
        draft,
        store=store or committed_store(URL),
        permission=w.permission,
        approval=PgCApprovalFence(),
        request_key=key,
        create=True,
        expected_revision=None,
        approval_proof=proof,
        audit=w.audit,
        profile_id_factory=lambda: pid,
    ), pid


def _update(w: World, draft, *, key: str, expected: int, pid: str, store=None):  # type: ignore[no-untyped-def]
    assert URL is not None
    ent = w.ent
    proof = _c_fixture(
        ent.tenant,
        ent.principal,
        publish_target_ref(ent.tenant, pid, expected + 1),
        _payload_hash(ent.tenant, False, expected, draft),
    )
    return publish_profile_runtime(
        _ctx(ent),
        draft,
        store=store or committed_store(URL),
        permission=w.permission,
        approval=PgCApprovalFence(),
        request_key=key,
        create=False,
        expected_revision=expected,
        approval_proof=proof,
        audit=w.audit,
    )


def _request_rows(tenant: str) -> list[tuple[object, ...]]:
    with _connect() as connection, connection.transaction():
        cur = connection.cursor()
        _as_tenant(cur, tenant)
        cur.execute(
            "SELECT request_key, state, profile_id::text, revision, canonical_sha256 "
            "FROM public.l_publish_request WHERE tenant_id = %s ORDER BY revision",
            (tenant,),
        )
        return cur.fetchall()


def _publish_audits(tenant: str) -> int:
    return _count(tenant, "d_audit_events", "AND action = %s", (PUBLISH_ACTION,))


class _LostAck:
    """SYNTHETIC_FAULT: real connection whose transaction exit raises
    OperationalError after (``committed=True``) or instead of the COMMIT."""

    def __init__(self, real: psycopg.Connection, committed: bool) -> None:  # type: ignore[type-arg]
        self._real = real
        self._committed = committed

    def cursor(self):  # type: ignore[no-untyped-def]
        return self._real.cursor()

    def close(self) -> None:
        self._real.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._committed:
            with self._real.transaction():
                yield
            raise psycopg.OperationalError("SYNTHETIC_FAULT: commit ack lost")
        with self._real.transaction():
            yield
            raise psycopg.OperationalError("SYNTHETIC_FAULT: connection lost")


def _lossy_connector(committed: bool):  # type: ignore[no-untyped-def]
    calls = {"n": 0}

    def connect(url: str):  # type: ignore[no-untyped-def]
        del url
        calls["n"] += 1
        real = _connect()
        return _LostAck(real, committed) if calls["n"] == 1 else real

    return connect


# ---------------------------------------------------------------- offline


def test_offline_installed_model_is_the_pinned_committed_append() -> None:
    """OFFLINE: the composition selects the pinned COMMITTED model; no pinned
    L byte changed (COMMON 441 pin check)."""

    assert INSTALLED_COMMIT_MODEL == COMMIT_MODEL_0004
    assert ADMITTED_HEAD == "0004_l_publish_commit"
    store = committed_store("unused")
    assert store.commit_model == COMMIT_MODEL_0004
    with pytest.raises(ValueError):
        committed_store("unused", lambda t, m: "ENABLED")
    pins = sv.common_pins()
    if pins is None:
        pytest.skip("NOT_RUN: self-verified COMMON 441 input unavailable")
    pinned = pins.get("FIXED_READONLY_FILES", {}).get("L", {})  # type: ignore[union-attr]
    name = "ferx/modules/instances/commit_0004.py"
    if name in pinned:
        # M2 current COMMON pins commit_0004.py: its byte must stay unchanged.
        import hashlib
        import pathlib

        body = (pathlib.Path(__file__).resolve().parents[3] / "src" / name).read_bytes()
        assert hashlib.sha256(body).hexdigest() == pinned[name]


# ---------------------------------------------------------------- REAL_PG_0004


@needs_pg
def test_real_pg_0004_committed_insert_real_d_audit_same_transaction() -> None:
    """REAL_PG_0004 + REAL_PG_REAL_D_PROVIDER + SYNTHETIC_TEST_FIXTURE_C_ROWS:
    create and update each append exactly one COMMITTED request row bound to
    the new profile/revision/canonical digest, with one real D audit row, in the
    same transaction; an audit failure leaves neither."""

    with _world() as w:
        ent = w.ent
        key1, key2 = f"req-{uuid.uuid4()}", f"req-{uuid.uuid4()}"
        first, pid = _create(w, draft_a(ent), key=key1)
        assert first.code == "PUBLISHED", first
        assert first.real_commit and first.audit_ref is not None
        assert first.approval_source == "C_TABLES_READ_ONLY_FENCE"
        assert first.c_approval_consumed is False
        uuid.UUID(first.audit_ref)
        assert _request_rows(ent.tenant) == [
            (key1, "COMMITTED", pid, 1, first.canonical_sha256)
        ]
        assert _publish_audits(ent.tenant) == 1
        nxt = dataclasses.replace(
            draft_a(ent),
            profile_id=pid,
            revision=1,
            display_name="synthetic-enterprise-a-r2",
        )
        second = _update(w, nxt, key=key2, expected=1, pid=pid)
        assert second.code == "PUBLISHED", second
        assert second.profile is not None and second.profile.revision == 2
        assert _request_rows(ent.tenant) == [
            (key1, "COMMITTED", pid, 1, first.canonical_sha256),
            (key2, "COMMITTED", pid, 2, second.canonical_sha256),
        ]
        assert _publish_audits(ent.tenant) == 2
        assert (
            _count(ent.tenant, "l_publish_request", "AND state <> %s", ("COMMITTED",))
            == 0
        )

        class Exploding(DConsumerAuditAppender):
            def append(self, cursor, event):  # type: ignore[no-untyped-def]
                super().append(cursor, event)
                raise RuntimeError("SYNTHETIC_FAULT: audit sink failed after insert")

        third = dataclasses.replace(nxt, revision=2, display_name="x-r3")
        proof = _c_fixture(
            ent.tenant,
            ent.principal,
            publish_target_ref(ent.tenant, pid, 3),
            _payload_hash(ent.tenant, False, 2, third),
        )
        assert URL is not None
        with pytest.raises(RuntimeError):
            publish_profile_runtime(
                _ctx(ent),
                third,
                store=committed_store(URL),
                permission=w.permission,
                approval=PgCApprovalFence(),
                request_key=f"req-{uuid.uuid4()}",
                create=False,
                expected_revision=2,
                approval_proof=proof,
                audit=Exploding(w.rd.bound),
            )
        assert len(_request_rows(ent.tenant)) == 2
        assert _publish_audits(ent.tenant) == 2
        assert _count(ent.tenant, "l_instance_profile_revision") == 2


@needs_pg
def test_real_pg_0004_c_fixture_mismatch_refuses_without_committed_row() -> None:
    """REAL_PG_0004 + SYNTHETIC_TEST_FIXTURE_C_ROWS: C rows bound to another
    digest are refused by the read-only fence; no request/audit row."""

    with _world() as w:
        ent = w.ent
        pid = str(uuid.uuid4())
        proof = _c_fixture(
            ent.tenant, ent.principal, publish_target_ref(ent.tenant, pid, 1), "e" * 64
        )
        assert URL is not None
        result = publish_profile_runtime(
            _ctx(ent),
            draft_a(ent),
            store=committed_store(URL),
            permission=w.permission,
            approval=PgCApprovalFence(),
            request_key=f"req-{uuid.uuid4()}",
            create=True,
            expected_revision=None,
            approval_proof=proof,
            audit=w.audit,
            profile_id_factory=lambda: pid,
        )
        assert (result.code, result.detail) == (
            "APPROVAL_REJECTED",
            "C_FENCE_NOT_SATISFIED",
        )
        assert _request_rows(ent.tenant) == []
        assert _publish_audits(ent.tenant) == 0


@needs_pg
def test_real_pg_0004_unknown_recovery_with_original_request_key() -> None:
    """REAL_PG_0004 + REAL_PG_REAL_D_PROVIDER + SYNTHETIC_FAULT: (a) COMMIT
    landed but its ack was lost -> OUTCOME_UNKNOWN; the original key reads back
    COMMITTED and the same-key retry replays it (no second revision/audit);
    (b) COMMIT never landed -> key recorded UNKNOWN, the same-key retry stays
    OUTCOME_UNKNOWN and nothing is re-published."""

    assert URL is not None
    with _world() as w:
        ent = w.ent
        key = f"req-{uuid.uuid4()}"
        lost, pid = _create(
            w,
            draft_a(ent),
            key=key,
            store=committed_store(URL, connector=_lossy_connector(True)),
        )
        assert (lost.code, lost.detail) == ("OUTCOME_UNKNOWN", "COMMIT_ACK_LOST")
        assert lost.request_key == key
        seen = request_outcome(
            _ctx(ent), key, store=committed_store(URL), permission=w.permission
        )
        assert seen.code == "COMMITTED", seen
        assert (seen.profile_id, seen.revision) == (pid, 1)
        retry, _ = _create(w, draft_a(ent), key=key, pid=pid)
        assert retry.code == "PUBLISHED" and retry.replayed and not retry.real_commit
        assert retry.canonical_sha256 == seen.canonical_sha256
        assert _request_rows(ent.tenant) == [
            (key, "COMMITTED", pid, 1, seen.canonical_sha256)
        ]
        assert _publish_audits(ent.tenant) == 1
        assert _count(ent.tenant, "l_instance_profile_revision") == 1
        # (b) the COMMIT itself is lost.
        key_b = f"req-{uuid.uuid4()}"
        nxt = dataclasses.replace(
            draft_a(ent),
            profile_id=pid,
            revision=1,
            display_name="synthetic-enterprise-a-lost",
        )
        gone = _update(
            w,
            nxt,
            key=key_b,
            expected=1,
            pid=pid,
            store=committed_store(URL, connector=_lossy_connector(False)),
        )
        assert (gone.code, gone.detail) == ("OUTCOME_UNKNOWN", "COMMIT_ACK_LOST")
        held = request_outcome(
            _ctx(ent), key_b, store=committed_store(URL), permission=w.permission
        )
        assert held.code == "UNKNOWN" and held.revision is None
        again = _update(w, nxt, key=key_b, expected=1, pid=pid)
        assert (again.code, again.detail) == (
            "OUTCOME_UNKNOWN",
            "REQUEST_KEY_RECORDED_UNKNOWN",
        )
        assert _count(ent.tenant, "l_instance_profile_revision") == 1
        assert _publish_audits(ent.tenant) == 1
        absent = request_outcome(
            _ctx(ent),
            f"req-{uuid.uuid4()}",
            store=committed_store(URL),
            permission=w.permission,
        )
        assert absent.code == "ABSENT"


_CHILD = (
    "import json,os\n"
    "from ferx.modules.instances.commit_0004 import committed_product_store, store_outcome\n"
    "from ferx.modules.instances.runtime_publish import PermissionDecision\n"
    "store=committed_product_store()\n"
    "out={'pid':os.getpid(),'model':store.commit_model}\n"
    "for t,(p,k,i,r) in json.loads(os.environ['L_READBACK']).items():\n"
    "  d=PermissionDecision('ALLOW',t,p,'l.instance_profile.read',i,r,"
    "'SYNTHETIC_TEST_FIXTURE_PERMISSION_CHILD')\n"
    "  o=store_outcome(store,t,p,d,k)\n"
    "  v=store.load(t,p,d)\n"
    "  out[t]=[o.code,o.revision,o.canonical_sha256,v.code,"
    "v.profile.revision if v.profile else None,v.canonical_sha256,"
    "v.profile.mode if v.profile else None]\n"
    "print(json.dumps(out))\n"
)


@needs_pg
def test_real_pg_0004_two_enterprises_independent_process_readback() -> None:
    """REAL_PG_0004 + REAL_PG_REAL_D_PROVIDER (publish) +
    SYNTHETIC_TEST_FIXTURE_PERMISSION_CHILD (read): two enterprises publish
    COMMITTED; a new OS process with its own connection reads both request
    keys and current profiles back."""

    assert URL is not None
    with _world() as wa, _world() as wb:
        a, b = wa.ent, wb.ent
        ka, kb = f"req-{uuid.uuid4()}", f"req-{uuid.uuid4()}"
        ra, _pa = _create(wa, draft_a(a), key=ka)
        rb, _pb = _create(wb, draft_b(b), key=kb)
        assert (ra.code, rb.code) == ("PUBLISHED", "PUBLISHED")
        da = wa.permission.decide(
            a.tenant, a.principal, READ_ACTION, f"l.instance_profile:{a.tenant}"
        )
        db = wb.permission.decide(
            b.tenant, b.principal, READ_ACTION, f"l.instance_profile:{b.tenant}"
        )
        assert da is not None and db is not None
        env = dict(os.environ)
        env["L_READBACK"] = json.dumps(
            {
                a.tenant: [a.principal, ka, da.identity_revision, da.policy_revision],
                b.tenant: [b.principal, kb, db.identity_revision, db.policy_revision],
            }
        )
        env["PYTHONPATH"] = os.pathsep.join(["src", env.get("PYTHONPATH", "")])
        done = subprocess.run(
            [sys.executable, "-c", _CHILD],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-400:]
        seen = json.loads(done.stdout)
        assert seen["pid"] != os.getpid()
        assert seen["model"] == COMMIT_MODEL_0004
        assert seen[a.tenant] == [
            "COMMITTED",
            1,
            ra.canonical_sha256,
            "PROFILE",
            1,
            ra.canonical_sha256,
            "AGENT_PLACEHOLDER",
        ]
        assert seen[b.tenant] == [
            "COMMITTED",
            1,
            rb.canonical_sha256,
            "PROFILE",
            1,
            rb.canonical_sha256,
            "BOT_PLACEHOLDER",
        ]
        assert committed_product_store() is not None


@needs_pg
def test_real_pg_0004_cross_enterprise_old_revision_and_no_update_delete() -> None:
    """REAL_PG_0004 + REAL_PG_REAL_D_PROVIDER: cross-enterprise draft / claim /
    key and stale revision are refused with no new COMMITTED row; RLS WITH CHECK
    refuses a foreign-tenant COMMITTED row; FK refuses COMMITTED rows naming a
    missing revision or wrong canonical digest; the runtime role has no UPDATE
    or DELETE on l_publish_request (0004 opened INSERT only)."""

    assert URL is not None
    with _world() as wa, _world() as wb:
        a, b = wa.ent, wb.ent
        ka, kb = f"req-{uuid.uuid4()}", f"req-{uuid.uuid4()}"
        ra, pa = _create(wa, draft_a(a), key=ka)
        rb, pb = _create(wb, draft_b(b), key=kb)
        assert (ra.code, rb.code) == ("PUBLISHED", "PUBLISHED")
        r2 = _update(
            wa,
            dataclasses.replace(
                draft_a(a), profile_id=pa, revision=1, display_name="a-r2"
            ),
            key=f"req-{uuid.uuid4()}",
            expected=1,
            pid=pa,
        )
        assert r2.code == "PUBLISHED"
        before_a, before_b = _request_rows(a.tenant), _request_rows(b.tenant)
        foreign, _ = _create(wa, draft_b(b), key=f"req-{uuid.uuid4()}")
        assert foreign.code == "TENANT_FORBIDDEN"
        claim = request_outcome(
            _ctx(a),
            kb,
            store=committed_store(URL),
            permission=wa.permission,
            tenant_claim=b.tenant,
        )
        assert claim.code == "TENANT_FORBIDDEN"
        hidden = request_outcome(
            _ctx(a), kb, store=committed_store(URL), permission=wa.permission
        )
        assert hidden.code == "ABSENT"
        read = get_profile_runtime(
            _ctx(a),
            store=committed_store(URL),
            permission=wa.permission,
            tenant_claim=b.tenant,
        )
        assert read.code == "TENANT_FORBIDDEN" and read.profile is None
        stale = _update(
            wa,
            dataclasses.replace(
                draft_a(a), profile_id=pa, revision=1, display_name="a-stale"
            ),
            key=f"req-{uuid.uuid4()}",
            expected=1,
            pid=pa,
        )
        assert stale.code == "STALE_REVISION" and stale.revision_unchanged_claimed
        assert _request_rows(a.tenant) == before_a
        assert _request_rows(b.tenant) == before_b
        with _connect() as connection, connection.transaction():
            cur = connection.cursor()
            _as_tenant(cur, a.tenant)
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                connection.transaction(),
            ):
                cur.execute(
                    "INSERT INTO public.l_publish_request (tenant_id, request_key, "
                    "payload_hash, state, profile_id, revision, canonical_sha256) "
                    "VALUES (%s, 'x-foreign', %s, 'COMMITTED', %s::uuid, 1, %s)",
                    (b.tenant, "0" * 64, pb, rb.canonical_sha256),
                )
            for revision, digest in ((9, ra.canonical_sha256), (1, "0" * 64)):
                with (
                    pytest.raises(psycopg.errors.IntegrityError),
                    connection.transaction(),
                ):
                    cur.execute(
                        "INSERT INTO public.l_publish_request (tenant_id, request_key, "
                        "payload_hash, state, profile_id, revision, canonical_sha256) "
                        "VALUES (%s, %s, %s, 'COMMITTED', %s::uuid, %s, %s)",
                        (a.tenant, f"x-{uuid.uuid4()}", "0" * 64, pa, revision, digest),
                    )
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                connection.transaction(),
            ):
                cur.execute(
                    "UPDATE public.l_publish_request SET state = 'UNKNOWN' "
                    "WHERE tenant_id = %s AND request_key = %s",
                    (a.tenant, ka),
                )
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                connection.transaction(),
            ):
                cur.execute(
                    "DELETE FROM public.l_publish_request WHERE tenant_id = %s "
                    "AND request_key = %s",
                    (a.tenant, ka),
                )
        assert _request_rows(a.tenant) == before_a
