"""L-M2 offline recovery/publish-chain cases with a scripted connection.

The fake connection is a test double: it is not PostgreSQL, not RLS and not a
real COMMIT. Real-PG coverage of the same paths stays NOT_RUN until GPT opens
the restricted window.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

import psycopg
import pytest

from ferx.modules.instances import runtime_publish as rp
from ferx.modules.instances import runtime_store as rs
from ferx.modules.instances.service import (
    ProfileView,
    TrustedContext,
    _payload_hash,
    unseeded_examples,
)

TENANT = str(uuid.UUID(int=0xA, version=4))
CALLER = str(uuid.UUID(int=0xB, version=4))
_DDL = ("CREATE ", "ALTER ", "DROP ", "GRANT ", "REVOKE ", "TRUNCATE ", "DELETE ")


@dataclass
class World:
    g_state: tuple[object, ...] | None = ("ENABLED",)
    key_row: tuple[object, ...] | None = None
    commit_fails: bool = False
    statements: list[str] = field(default_factory=list)
    committed: list[list[str]] = field(default_factory=list)
    connections: int = 0


class Cursor:
    def __init__(self, world: World, log: list[str]) -> None:
        self.world = world
        self.log = log
        self._next: object = None
        self.rowcount = 1

    def execute(self, query: str, params: object = ()) -> object:
        self.world.statements.append(query)
        self.log.append(query)
        if query == rs._TENANT_READ:
            self._next = (TENANT,)
        elif query == rp._G_STATE_SQL:
            self._next = self.world.g_state
        elif query == rp._D_PRINCIPAL_SQL:
            self._next = (1, 1, False)
        elif query == rp._KEY_SQL:
            self._next = self.world.key_row
        elif query == rp._POINTER_LOCK_SQL:
            self._next = None
        else:
            self._next = (None,)
        return None

    def fetchone(self) -> object:
        return self._next

    def fetchall(self) -> list[tuple[object, ...]]:
        return []

    def close(self) -> None:
        return None


class Connection:
    def __init__(self, world: World) -> None:
        self.world = world
        self.log: list[str] = []
        world.connections += 1

    def cursor(self) -> Cursor:
        return Cursor(self.world, self.log)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        start = len(self.log)
        yield
        if self.world.commit_fails and any(
            "INSERT INTO public.l_instance_profile_revision" in q
            for q in self.log[start:]
        ):
            raise psycopg.OperationalError("ack lost")
        self.world.committed.append(self.log[start:])

    def close(self) -> None:
        return None


class Approval:
    consumes_in_transaction = True

    def __init__(self) -> None:
        self.calls = 0

    def available(self) -> bool:
        return True

    def source(self) -> str:
        return "TEST_DOUBLE_C"

    def verify_in_transaction(self, *args: object) -> bool:
        self.calls += 1
        return True


class Permission:
    def available(self) -> bool:
        return True

    def decide(
        self, tenant_id: str, principal_id: str, action: str, ref: str
    ) -> object:
        return rp.PermissionDecision(
            "ALLOW", tenant_id, principal_id, action, 1, 1, "TEST_DOUBLE_D"
        )


class Audit:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    def append(self, cursor: object, event: dict[str, object]) -> str:
        self.events.append(event)
        return str(uuid.uuid4())


DRAFT = replace(unseeded_examples()[0], tenant_id=TENANT)
PROOF = rp.ClaimProof(str(uuid.uuid4()), str(uuid.uuid4()), CALLER, 1)


def _store(world: World) -> rp.RuntimePublishStore:
    return rp.RuntimePublishStore(
        "postgresql://offline.invalid/none",
        connector=lambda url: Connection(world),  # type: ignore[arg-type,return-value,unused-ignore]
        commit_model=rp.COMMIT_MODEL_0004,
    )


def _publish(world: World, approval: Approval, audit: Audit) -> rp.RuntimePublishResult:
    trusted = TrustedContext(TENANT, CALLER)
    return rp.publish_profile_runtime(
        trusted,
        DRAFT,
        store=_store(world),
        permission=Permission(),
        approval=approval,
        request_key="key-m2",
        create=True,
        expected_revision=None,
        approval_proof=PROOF,
        audit=audit,
    )


@pytest.fixture(autouse=True)
def _fake_view(monkeypatch: pytest.MonkeyPatch) -> None:
    def view(
        cursor: object, tenant: str, pid: str, rev: int
    ) -> tuple[ProfileView, str]:
        return (
            ProfileView(
                tenant,
                pid,
                rev,
                "SYNTHETIC_DEV",
                "SYNTHETIC",
                "x",
                "AGENT_PLACEHOLDER",
                DRAFT.module_selection,
                DRAFT.responsibility_routes,
                DRAFT.term_examples,
                "NOT_EVALUATED",
            ),
            "0" * 64,
        )

    monkeypatch.setattr(rp.RuntimePublishStore, "_view", staticmethod(view))


def _inserts(statements: list[str]) -> list[str]:
    return [q for q in statements if q.lstrip().upper().startswith("INSERT")]


def test_m2_publish_one_transaction_c_l_request_d() -> None:
    world, approval, audit = World(), Approval(), Audit()
    out = _publish(world, approval, audit)
    assert out.code == "PUBLISHED" and out.real_commit and out.c_approval_consumed
    assert approval.calls == 1 and len(audit.events) == 1
    assert len(world.committed) == 1
    tx = world.committed[0]
    assert any("l_instance_profile_revision" in q for q in tx)
    assert any("'COMMITTED'" in q for q in tx)


def test_m2_recovery_commit_ack_lost_records_unknown_same_key() -> None:
    world, approval, audit = World(commit_fails=True), Approval(), Audit()
    out = _publish(world, approval, audit)
    assert out.code == "OUTCOME_UNKNOWN" and out.detail == "COMMIT_ACK_LOST"
    assert out.request_key == "key-m2" and out.real_commit is False
    assert len(world.committed) == 1  # only the UNKNOWN marker transaction
    assert any("INSERT INTO public.l_publish_request" in q for q in world.committed[0])


def test_m2_recovery_recorded_unknown_is_not_resent() -> None:
    digest = _payload_hash(TENANT, True, None, DRAFT)
    world = World(key_row=("UNKNOWN", digest, None, None, None))
    approval, audit = Approval(), Audit()
    out = _publish(world, approval, audit)
    assert out.code == "OUTCOME_UNKNOWN"
    assert (
        _inserts(world.statements) == [] and approval.calls == 0 and audit.events == []
    )


def test_m2_publish_key_reuse_other_payload_conflicts_without_write() -> None:
    world = World(key_row=("COMMITTED", "f" * 64, str(uuid.uuid4()), 1, "0" * 64))
    approval, audit = Approval(), Audit()
    out = _publish(world, approval, audit)
    assert out.code == "IDEMPOTENCY_CONFLICT" and out.revision_unchanged_claimed
    assert _inserts(world.statements) == [] and approval.calls == 0


def test_m2_publish_committed_replay_does_not_reconsume() -> None:
    digest = _payload_hash(TENANT, True, None, DRAFT)
    world = World(key_row=("COMMITTED", digest, str(uuid.uuid4()), 1, "0" * 64))
    approval, audit = Approval(), Audit()
    out = _publish(world, approval, audit)
    assert out.code == "PUBLISHED" and out.replayed and not out.new_revision_created
    assert out.c_approval_consumed is False and approval.calls == 0
    assert _inserts(world.statements) == [] and audit.events == []


@pytest.mark.parametrize(
    ("state", "code"),
    [
        (("DISABLED",), "MODULE_DISABLED"),
        (None, "DEPENDENCY_UNAVAILABLE"),
        (("WEIRD",), "DEPENDENCY_UNAVAILABLE"),
    ],
)
def test_m2_config_g_switch_default_deny_rolls_back(
    state: tuple[object, ...] | None, code: str
) -> None:
    world, approval, audit = World(g_state=state), Approval(), Audit()
    out = _publish(world, approval, audit)
    assert out.code == code and _inserts(world.statements) == []


def test_m2_recovery_no_ddl_ever() -> None:
    for world in (World(), World(commit_fails=True)):
        _publish(world, Approval(), Audit())
        assert not [q for q in world.statements if q.lstrip().upper().startswith(_DDL)]


def test_m2_missing_providers_are_explicit_refusals() -> None:
    trusted = TrustedContext(TENANT, CALLER)
    common: dict[str, object] = {
        "request_key": "k",
        "create": True,
        "expected_revision": None,
        "approval_proof": PROOF,
    }
    out = rp.publish_profile_runtime(
        trusted,
        DRAFT,
        store=None,
        permission=rp.product_permission_port(),
        approval=Approval(),
        **common,
    )  # type: ignore[arg-type,unused-ignore]
    assert out.detail == rp.MISSING_D
    out = rp.publish_profile_runtime(
        trusted,
        DRAFT,
        store=None,
        permission=Permission(),
        approval=rp.product_approval_port(),
        **common,
    )  # type: ignore[arg-type,unused-ignore]
    assert out.detail == rp.MISSING_C
