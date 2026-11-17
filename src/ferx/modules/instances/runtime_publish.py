"""Real PostgreSQL publish chain for module L (restricted DEV runtime role).

One transaction holds: tenant GUC, G module switch read, D principal fence,
C approval/claim/lease fence, L revision + pointer + routes + terms, the
publish request row and one D audit event. Any refusal or error before COMMIT
rolls everything back. The module never runs DDL and never prints the URL.

Provider status (2026-10-09, epoch2): the L workspace base carries no fixed
D permission port and no fixed C approval/claim port. Product wiring therefore
returns explicit missing-provider refusals. A caller-supplied bool is never a
D permission and a caller-supplied proof is never accepted without a C port.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast

import psycopg
from psycopg.types.json import Jsonb

from ferx.modules.instances.runtime_store import (
    StoreUnreadable,
    _enter_tenant,
    _hash,
    _one,
    _uuid_text,
    _view_at,
    normalize_runtime_url,
)
from ferx.modules.instances.service import (
    ABSENT,
    MODULES,
    ProfileDraft,
    ProfileView,
    Route,
    TrustedContext,
    _create_flag,
    _draft_code,
    _draft_json,
    _expected,
    _payload_hash,
    _recipients,
    _request_key,
    _tenant,
    parse_profile,
)

READ_ACTION = "l.instance_profile.read"
PUBLISH_ACTION = "l.instance_profile.publish"
AUDIT_SCHEMA = "d.audit.v1-proposed"
MISSING_D = "D_PERMISSION_PROVIDER_MISSING"
MISSING_C = "C_APPROVAL_PROVIDER_MISSING"
MISSING_STORE = "L_RUNTIME_STORE_UNAVAILABLE"

# Commit binding (GAP-L-PUB-01). 0003 allows only PENDING/UNKNOWN inserts, so the
# product model writes PENDING in the publish transaction. The agreed fix is a
# future 0004_l_publish_commit that lets the same L transaction append the
# request row as COMMITTED with tenant/profile/revision/canonical FK; no UPDATE
# or DELETE grant. That path is prepared below but is not product wiring and is
# NOT_RUN until 0004 is installed: on 0003 the RLS WITH CHECK rejects it and the
# whole publish rolls back.
COMMIT_MODEL_0003 = "PENDING_ROW_0003"
COMMIT_MODEL_0004 = "COMMITTED_ROW_0004_PENDING_INSTALL"
COMMIT_MODELS = frozenset({COMMIT_MODEL_0003, COMMIT_MODEL_0004})


class _Cursor(Protocol):
    def execute(self, query: str, params: Sequence[object] = ()) -> object: ...

    def fetchone(self) -> tuple[object, ...] | None: ...

    def fetchall(self) -> list[tuple[object, ...]]: ...

    def close(self) -> None: ...

    @property
    def rowcount(self) -> int: ...


# ---------------------------------------------------------------- ports


@dataclass(frozen=True, slots=True)
class PermissionDecision:
    """What a D provider returns. L re-checks the principal row in-transaction."""

    decision: str
    tenant_id: str
    principal_id: str
    action: str
    identity_revision: int
    policy_revision: int
    source: str


class PermissionPort(Protocol):
    def available(self) -> bool: ...

    def decide(
        self, tenant_id: str, principal_id: str, action: str, resource_ref: str
    ) -> object: ...


class MissingPermissionProvider:
    """Product D port for L until D fixed-delivers a consumer decision port."""

    def available(self) -> bool:
        return False

    def decide(
        self, tenant_id: str, principal_id: str, action: str, resource_ref: str
    ) -> object:
        del tenant_id, principal_id, action, resource_ref
        return None


@dataclass(frozen=True, slots=True)
class ClaimProof:
    """Reference to a C operation claim. It proves nothing until C rows match."""

    operation_id: str
    claim_proof_id: str
    holder_id: str
    lease_epoch: int


class ApprovalPort(Protocol):
    def available(self) -> bool: ...

    def source(self) -> str: ...

    def verify_in_transaction(
        self,
        cursor: _Cursor,
        tenant_id: str,
        proof: ClaimProof,
        target_ref: str,
        bound_digest: str,
    ) -> bool: ...


class MissingApprovalProvider:
    """Product C port for L: C approval/claim/consume is not fixed-delivered."""

    def available(self) -> bool:
        return False

    def source(self) -> str:
        return MISSING_C

    def verify_in_transaction(
        self,
        cursor: _Cursor,
        tenant_id: str,
        proof: ClaimProof,
        target_ref: str,
        bound_digest: str,
    ) -> bool:
        del cursor, tenant_id, proof, target_ref, bound_digest
        return False


_C_FENCE_SQL = (
    "SELECT o.state, o.action, o.target_ref, o.bound_digest, o.approval_state, "
    "o.approval_expires_at > now(), o.claim_state, o.intent_state, o.holder_id, "
    "o.lease_epoch, o.lease_expires_at > now(), c.state, c.external_request_sent "
    "FROM public.c_operation o JOIN public.c_claim c "
    "ON c.tenant_id = o.tenant_id AND c.operation_id = o.operation_id "
    "AND c.claim_proof_id = o.claim_proof_id "
    "WHERE o.tenant_id = %s::uuid AND o.operation_id = %s::uuid "
    "AND o.claim_proof_id = %s::uuid FOR SHARE OF o"
)


class PgCApprovalFence:
    """Read-only check of installed C rows inside the L transaction.

    It never inserts or updates C rows and never consumes an approval. A
    missing, expired, foreign or differently bound claim is a refusal.
    """

    def available(self) -> bool:
        return True

    def source(self) -> str:
        return "C_TABLES_READ_ONLY_FENCE"

    def verify_in_transaction(
        self,
        cursor: _Cursor,
        tenant_id: str,
        proof: ClaimProof,
        target_ref: str,
        bound_digest: str,
    ) -> bool:
        ids = (
            _uuid_text(tenant_id),
            _uuid_text(proof.operation_id),
            _uuid_text(proof.claim_proof_id),
        )
        if any(item is None for item in ids):
            return False
        cursor.execute(_C_FENCE_SQL, ids)
        row = cursor.fetchone()
        if row is None or len(row) != 13:
            return False
        return (
            row[0] == "CLAIMED"
            and row[1] == "record"
            and row[2] == target_ref
            and row[3] == bound_digest
            and row[4] == "APPROVED"
            and row[5] is True
            and row[6] == "CLAIMED"
            and row[7] == "PERSISTED"
            and row[8] == proof.holder_id
            and row[9] == proof.lease_epoch
            and row[10] is True
            and row[11] == "CLAIMED"
            and row[12] is False
        )


class AuditAppender(Protocol):
    def append(self, cursor: _Cursor, event: dict[str, object]) -> str: ...


def canonical_digest(value: object) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class PgDAuditAppender:
    """Append one d.audit.v1-proposed event row in the caller's transaction."""

    def append(self, cursor: _Cursor, event: dict[str, object]) -> str:
        audit_ref = str(uuid.uuid4())
        cursor.execute(
            "INSERT INTO public.d_audit_events (tenant_id, event_id, audit_ref, "
            "action, occurred_at, payload_digest, payload) "
            "VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s)",
            (
                event["tenant_id"],
                event["event_id"],
                audit_ref,
                event["action"],
                event["_occurred_at"],
                canonical_digest(_public_event(event)),
                Jsonb(_public_event(event)),
            ),
        )
        return audit_ref


def _public_event(event: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in event.items() if not key.startswith("_")}


def _utc_text(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def audit_event(
    tenant_id: str,
    principal_id: str,
    profile_id: str,
    result: str,
    parameter_digest: str,
    before_digest: str | None,
    after_digest: str | None,
    event_type: str = "l.instance_profile.published",
) -> dict[str, object]:
    moment = datetime.now(UTC)
    if moment.microsecond == 0:
        moment = moment.replace(microsecond=1)
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "tenant_id": tenant_id,
        "entity_id": profile_id,
        "occurred_at": _utc_text(moment),
        "schema_version": AUDIT_SCHEMA,
        "trace_id": str(uuid.uuid4()),
        "correlation_id": str(uuid.uuid4()),
        "actor_id": principal_id,
        "action": PUBLISH_ACTION,
        "result": result,
        "payload": {
            "parameter_digest": parameter_digest,
            "before_digest": before_digest,
            "after_digest": after_digest,
            "reason_ref": None,
            "change_ref": None,
            "attempt_ref": None,
        },
        "_occurred_at": moment,
    }


# ---------------------------------------------------------------- results


@dataclass(frozen=True, slots=True)
class RuntimePublishResult:
    code: str
    detail: str | None
    request_key: str
    profile: ProfileView | None
    canonical_sha256: str | None
    real_commit: bool
    replayed: bool
    new_revision_created: bool
    revision_unchanged_claimed: bool
    audit_ref: str | None
    approval_source: str | None
    permission_source: str | None
    recipients: tuple[str, ...]
    broadcast: bool
    c_approval_consumed: bool


@dataclass(frozen=True, slots=True)
class RuntimeReadResult:
    code: str
    detail: str | None
    profile: ProfileView | None
    canonical_sha256: str | None


def _refused(
    code: str, key: str = "", detail: str | None = None, *, unchanged: bool = False
) -> RuntimePublishResult:
    return RuntimePublishResult(
        code,
        detail,
        key,
        None,
        None,
        False,
        False,
        False,
        unchanged,
        None,
        None,
        None,
        (),
        False,
        False,
    )


class _Refuse(Exception):
    def __init__(self, code: str, detail: str | None, unchanged: bool) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.unchanged = unchanged


@dataclass(frozen=True, slots=True)
class _Replay:
    view: ProfileView
    canonical: str


# ---------------------------------------------------------------- store

_G_STATE_SQL = (
    "SELECT state FROM public.g_module_states "
    "WHERE tenant_id = %s::uuid AND module_id = 'L'"
)
_D_PRINCIPAL_SQL = (
    "SELECT identity_revision, policy_revision, revoked FROM public.d_principals "
    "WHERE tenant_id = %s::uuid AND principal_id = %s::uuid"
)
_KEY_SQL = (
    "SELECT state, payload_hash, profile_id::text, revision, canonical_sha256 "
    "FROM public.l_publish_request WHERE tenant_id = %s AND request_key = %s"
)
_BY_PAYLOAD_SQL = (
    "SELECT profile_id::text, revision, canonical_sha256 "
    "FROM public.l_instance_profile_revision "
    "WHERE tenant_id = %s AND payload_hash = %s ORDER BY revision"
)
_POINTER_LOCK_SQL = (
    "SELECT profile_id::text, revision, canonical_sha256 "
    "FROM public.l_instance_profile WHERE tenant_id = %s FOR UPDATE"
)
_POINTER_SQL = (
    "SELECT profile_id::text, revision, canonical_sha256 "
    "FROM public.l_instance_profile WHERE tenant_id = %s"
)
_BODY_SQL = (
    "SELECT canonical_body, canonical_sha256 FROM public.l_instance_profile_revision "
    "WHERE tenant_id = %s AND profile_id = %s::uuid AND revision = %s"
)
_INSERT_REVISION = (
    "INSERT INTO public.l_instance_profile_revision (tenant_id, profile_id, revision, "
    "deployment_class, data_origin, display_name, mode, "
    + ", ".join(f"module_{name.lower()}" for name in MODULES)
    + ", effective_enablement, payload_hash, canonical_sha256, canonical_body, "
    "committed_at) VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, "
    + ", ".join("%s" for _ in MODULES)
    + ", 'NOT_EVALUATED', %s, %s, %s, now())"
)
_INSERT_POINTER = (
    "INSERT INTO public.l_instance_profile (tenant_id, profile_id, revision, "
    "canonical_sha256) VALUES (%s, %s::uuid, %s, %s)"
)
_UPDATE_POINTER = (
    "UPDATE public.l_instance_profile SET revision = %s, canonical_sha256 = %s "
    "WHERE tenant_id = %s AND profile_id = %s::uuid AND revision = %s"
)
_INSERT_ROUTE = (
    "INSERT INTO public.l_instance_route (tenant_id, profile_id, revision, route_id, "
    "subject_kind, principal_ref, post_ref, status) "
    "VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s)"
)
_INSERT_TERM = (
    "INSERT INTO public.l_instance_term_example (tenant_id, profile_id, revision, "
    "term_id, source_label, example_text, confirmation, data_origin) "
    "VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s)"
)
_INSERT_REQUEST = (
    "INSERT INTO public.l_publish_request (tenant_id, request_key, payload_hash, "
    "state) VALUES (%s, %s, %s, %s)"
)
_INSERT_COMMITTED = (
    "INSERT INTO public.l_publish_request (tenant_id, request_key, payload_hash, "
    "state, profile_id, revision, canonical_sha256) "
    "VALUES (%s, %s, %s, 'COMMITTED', %s::uuid, %s, %s)"
)
_LOCK_SQL = "SELECT pg_advisory_xact_lock(%s)"


def _lock_number(tenant_id: str) -> int:
    digest = hashlib.sha256(f"l.instance_profile:{tenant_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def runtime_url_from_access() -> str | None:
    """Read the private DEV access file in-process. Never echo the value."""

    for name in ("FERX_RUNTIME_DATABASE_URL", "FERX_DATABASE_URL"):
        value = os.environ.get(name)
        if isinstance(value, str) and value.strip() != "":
            return value
    path = os.environ.get("FERX_DEV_RUNTIME_ACCESS")
    if not path:
        return None
    try:
        access = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(access, dict):
        return None
    url = cast(dict[str, object], access).get("database_url")
    return url if isinstance(url, str) and url.strip() != "" else None


def canonical_body(
    draft: ProfileDraft, profile_id: str, revision: int
) -> dict[str, object]:
    body = _draft_json(draft)
    body["tenant_id"] = draft.tenant_id
    body["profile_id"] = profile_id
    body["revision"] = revision
    return body


def _target_ref(tenant_id: str, profile_id: str, revision: int) -> str:
    return f"l.instance_profile:{tenant_id}:{profile_id}:{revision}"


def publish_target_ref(tenant_id: str, profile_id: str, revision: int) -> str:
    """Exact C target_ref an L publish approval must be bound to."""

    return _target_ref(tenant_id, profile_id, revision)


Connector = Callable[[str], "psycopg.Connection[tuple[object, ...]]"]


def _default_connect(url: str) -> psycopg.Connection[tuple[object, ...]]:
    return psycopg.connect(normalize_runtime_url(url), connect_timeout=5)


class RuntimePublishStore:
    """Real L store. One connection per call, one transaction per publish."""

    def __init__(
        self,
        url: str,
        connector: Connector | None = None,
        commit_model: str = COMMIT_MODEL_0003,
    ) -> None:
        if commit_model not in COMMIT_MODELS:
            raise ValueError("unknown L commit model")
        self._url = url
        self._connect: Connector = connector or _default_connect
        self._commit_model = commit_model

    @property
    def commit_model(self) -> str:
        return self._commit_model

    @classmethod
    def from_environment(cls) -> RuntimePublishStore | None:
        url = runtime_url_from_access()
        return None if url is None else cls(url)

    @contextmanager
    def _connection(self) -> Iterator[psycopg.Connection[tuple[object, ...]]]:
        try:
            connection = self._connect(self._url)
        except psycopg.Error:
            raise StoreUnreadable("L runtime store could not read") from None
        try:
            yield connection
        finally:
            connection.close()

    # ---------------------------------------------------------- gates

    @staticmethod
    def _gates(
        cursor: _Cursor, tenant_id: str, principal_id: str, decision: PermissionDecision
    ) -> None:
        _enter_tenant(cursor, tenant_id)
        cursor.execute(_G_STATE_SQL, (tenant_id,))
        state = cursor.fetchone()
        if state is None:
            raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_MODULE_STATE_MISSING", False)
        if state != ("ENABLED",):
            if state == ("DISABLED",):
                raise _Refuse("MODULE_DISABLED", "G_MODULE_L_DISABLED", False)
            raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_MODULE_STATE_UNREADABLE", False)
        cursor.execute(_D_PRINCIPAL_SQL, (tenant_id, principal_id))
        row = cursor.fetchone()
        if (
            row is None
            or row[2] is not False
            or row[0] != decision.identity_revision
            or row[1] != decision.policy_revision
        ):
            raise _Refuse("PERMISSION_DENIED", "D_PRINCIPAL_FENCE", False)

    @staticmethod
    def _assigned_refs(
        cursor: _Cursor, tenant_id: str, routes: Sequence[Route]
    ) -> None:
        for route in routes:
            if route.status != "ASSIGNED":
                continue
            principal = _uuid_text(route.principal_ref)
            if principal is None:
                raise _Refuse("REFERENCE_INVALID", "ASSIGNED_PRINCIPAL_NOT_UUID", True)
            cursor.execute(_D_PRINCIPAL_SQL, (tenant_id, principal))
            row = cursor.fetchone()
            if row is None or row[2] is not False:
                raise _Refuse(
                    "REFERENCE_INVALID", "ASSIGNED_PRINCIPAL_NOT_ACTIVE", True
                )

    @staticmethod
    def _view(
        cursor: _Cursor, tenant_id: str, profile_id: str, revision: int
    ) -> tuple[ProfileView, str]:
        cursor.execute(_BODY_SQL, (tenant_id, profile_id, revision))
        row = _one(cursor)
        body, stored = row[0], _hash(row[1])
        if canonical_digest(body) != stored:
            raise StoreUnreadable("L runtime store could not read")
        view = _view_at(cursor, tenant_id, profile_id, revision)
        return view, stored

    def _replay(
        self, cursor: _Cursor, tenant_id: str, key: str, digest: str
    ) -> _Replay | None:
        cursor.execute(_KEY_SQL, (tenant_id, key))
        row = cursor.fetchone()
        if row is None:
            return None
        state, payload = row[0], row[1]
        if state == "UNKNOWN":
            raise _Refuse("OUTCOME_UNKNOWN", "REQUEST_KEY_RECORDED_UNKNOWN", False)
        if payload != digest:
            raise _Refuse("IDEMPOTENCY_CONFLICT", None, True)
        if state == "COMMITTED" and isinstance(row[2], str) and type(row[3]) is int:
            view, canonical = self._view(cursor, tenant_id, row[2], row[3])
            return _Replay(view, canonical)
        cursor.execute(_BY_PAYLOAD_SQL, (tenant_id, digest))
        found = cursor.fetchall()
        if (
            len(found) != 1
            or not isinstance(found[0][0], str)
            or type(found[0][1]) is not int
        ):
            raise _Refuse("OUTCOME_UNKNOWN", "PENDING_WITHOUT_LINKED_REVISION", False)
        view, canonical = self._view(cursor, tenant_id, found[0][0], found[0][1])
        return _Replay(view, canonical)

    # ---------------------------------------------------------- publish

    def publish(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        decision: PermissionDecision,
        draft: ProfileDraft,
        creating: bool,
        expected: int | None,
        digest: str,
        request_key: str,
        approval: ApprovalPort,
        proof: ClaimProof,
        audit: AuditAppender | None = None,
        profile_id_factory: Callable[[], str] | None = None,
    ) -> RuntimePublishResult:
        appender: AuditAppender = audit or PgDAuditAppender()
        reached_commit = False
        outcome: RuntimePublishResult | None = None
        try:
            with self._connection() as connection:
                try:
                    with connection.transaction():
                        cursor = cast(_Cursor, connection.cursor())
                        self._gates(cursor, tenant_id, principal_id, decision)
                        cursor.execute(_LOCK_SQL, (_lock_number(tenant_id),))
                        cursor.fetchone()
                        replay = self._replay(cursor, tenant_id, request_key, digest)
                        if replay is not None:
                            outcome = RuntimePublishResult(
                                "PUBLISHED",
                                "IDEMPOTENT_REPLAY",
                                request_key,
                                replay.view,
                                replay.canonical,
                                False,
                                True,
                                False,
                                True,
                                None,
                                approval.source(),
                                decision.source,
                                _recipients(replay.view.routes),
                                False,
                                False,
                            )
                            raise _Refuse("REPLAY", None, True)
                        outcome = self._write(
                            cursor,
                            tenant_id,
                            principal_id,
                            decision,
                            draft,
                            creating,
                            expected,
                            digest,
                            request_key,
                            approval,
                            proof,
                            appender,
                            profile_id_factory,
                        )
                        reached_commit = True
                except _Refuse as refusal:
                    if refusal.code == "REPLAY" and outcome is not None:
                        return outcome
                    return _refused(
                        refusal.code,
                        request_key,
                        refusal.detail,
                        unchanged=refusal.unchanged,
                    )
                except psycopg.errors.UniqueViolation:
                    return _refused(
                        "CONCURRENT_CONFLICT",
                        request_key,
                        "ROLLED_BACK",
                        unchanged=True,
                    )
        except psycopg.OperationalError:
            if reached_commit:
                self._record_unknown(tenant_id, request_key, digest)
                return _refused("OUTCOME_UNKNOWN", request_key, "COMMIT_ACK_LOST")
            return _refused("DEPENDENCY_UNAVAILABLE", request_key, MISSING_STORE)
        except psycopg.Error:
            # The server answered with a refusal; the transaction is rolled back.
            return _refused("STORE_REJECTED", request_key, "ROLLED_BACK")
        except StoreUnreadable:
            return _refused("DEPENDENCY_UNAVAILABLE", request_key, MISSING_STORE)
        if outcome is None:
            return _refused("OUTCOME_UNKNOWN", request_key, "NO_OUTCOME")
        return outcome

    def _write(
        self,
        cursor: _Cursor,
        tenant_id: str,
        principal_id: str,
        decision: PermissionDecision,
        draft: ProfileDraft,
        creating: bool,
        expected: int | None,
        digest: str,
        request_key: str,
        approval: ApprovalPort,
        proof: ClaimProof,
        appender: AuditAppender,
        profile_id_factory: Callable[[], str] | None,
    ) -> RuntimePublishResult:
        cursor.execute(_POINTER_LOCK_SQL, (tenant_id,))
        current = cursor.fetchone()
        before: str | None = None
        if creating:
            if current is not None:
                raise _Refuse("TARGET_EXISTS", None, True)
            raw = (
                str(uuid.uuid4())
                if profile_id_factory is None
                else profile_id_factory()
            )
            profile_id = _uuid_text(raw)
            if profile_id is None:
                raise _Refuse("VALIDATION_FAILED", "PROFILE_ID", True)
            revision = 1
        else:
            if current is None:
                raise _Refuse("NO_PROFILE", None, True)
            if type(current[1]) is not int or current[1] != expected:
                raise _Refuse("STALE_REVISION", None, True)
            if draft.profile_id != current[0]:
                raise _Refuse("VALIDATION_FAILED", "PROFILE_ID_MISMATCH", True)
            profile_id = cast(str, current[0])
            revision = current[1] + 1
            before = _hash(current[2])
        self._assigned_refs(cursor, tenant_id, draft.responsibility_routes)
        if not approval.available() or not approval.verify_in_transaction(
            cursor,
            tenant_id,
            proof,
            _target_ref(tenant_id, profile_id, revision),
            digest,
        ):
            raise _Refuse("APPROVAL_REJECTED", "C_FENCE_NOT_SATISFIED", True)
        body = canonical_body(draft, profile_id, revision)
        canonical = canonical_digest(body)
        selection = dict(draft.module_selection)
        cursor.execute(
            _INSERT_REVISION,
            (
                tenant_id,
                profile_id,
                revision,
                draft.deployment_class,
                draft.data_origin,
                draft.display_name,
                draft.mode,
                *(selection[name] for name in MODULES),
                digest,
                canonical,
                Jsonb(body),
            ),
        )
        if creating:
            cursor.execute(
                _INSERT_POINTER, (tenant_id, profile_id, revision, canonical)
            )
        else:
            cursor.execute(
                _UPDATE_POINTER, (revision, canonical, tenant_id, profile_id, expected)
            )
            if cursor.rowcount != 1:
                raise _Refuse("STALE_REVISION", "POINTER_MOVED", True)
        for route in draft.responsibility_routes:
            cursor.execute(
                _INSERT_ROUTE,
                (
                    tenant_id,
                    profile_id,
                    revision,
                    route.route_id,
                    route.subject_kind,
                    route.principal_ref,
                    route.post_ref,
                    route.status,
                ),
            )
        for term in draft.term_examples:
            cursor.execute(
                _INSERT_TERM,
                (
                    tenant_id,
                    profile_id,
                    revision,
                    term.term_id,
                    term.source_label,
                    term.example_text,
                    term.confirmation,
                    term.data_origin,
                ),
            )
        if self._commit_model == COMMIT_MODEL_0004:
            cursor.execute(
                _INSERT_COMMITTED,
                (tenant_id, request_key, digest, profile_id, revision, canonical),
            )
        else:
            cursor.execute(_INSERT_REQUEST, (tenant_id, request_key, digest, "PENDING"))
        event = audit_event(
            tenant_id,
            principal_id,
            profile_id,
            "CREATED" if creating else "UPDATED",
            digest,
            before,
            canonical,
        )
        audit_ref = appender.append(cursor, event)
        view, stored = self._view(cursor, tenant_id, profile_id, revision)
        return RuntimePublishResult(
            "PUBLISHED",
            None,
            request_key,
            view,
            stored,
            True,
            False,
            True,
            False,
            audit_ref,
            approval.source(),
            decision.source,
            _recipients(view.routes),
            False,
            getattr(approval, "consumes_in_transaction", False) is True,
        )

    def _record_unknown(self, tenant_id: str, request_key: str, digest: str) -> None:
        """After a lost COMMIT ack keep the key as UNKNOWN; never re-publish."""

        try:
            with self._connection() as connection, connection.transaction():
                cursor = cast(_Cursor, connection.cursor())
                _enter_tenant(cursor, tenant_id)
                cursor.execute(
                    _INSERT_REQUEST, (tenant_id, request_key, digest, "UNKNOWN")
                )
        except (psycopg.Error, StoreUnreadable):
            return

    # ---------------------------------------------------------- read

    def load(
        self, tenant_id: str, principal_id: str, decision: PermissionDecision
    ) -> RuntimeReadResult:
        try:
            with self._connection() as connection, connection.transaction():
                cursor = cast(_Cursor, connection.cursor())
                try:
                    self._gates(cursor, tenant_id, principal_id, decision)
                except _Refuse as refusal:
                    return RuntimeReadResult(refusal.code, refusal.detail, None, None)
                cursor.execute(_POINTER_SQL, (tenant_id,))
                row = cursor.fetchone()
                if row is None:
                    return RuntimeReadResult("NO_PROFILE", None, None, None)
                if not isinstance(row[0], str) or type(row[1]) is not int:
                    raise StoreUnreadable("L runtime store could not read")
                view, stored = self._view(cursor, tenant_id, row[0], row[1])
                if stored != row[2]:
                    raise StoreUnreadable("L runtime store could not read")
                return RuntimeReadResult("PROFILE", None, view, stored)
        except (psycopg.Error, StoreUnreadable):
            return RuntimeReadResult(
                "DEPENDENCY_UNAVAILABLE", MISSING_STORE, None, None
            )


# ---------------------------------------------------------------- service


def _caller(trusted: TrustedContext | None) -> tuple[str, str] | None:
    if trusted is None:
        return None
    tenant = _uuid_text(trusted.tenant_id)
    caller = _uuid_text(trusted.caller_id)
    if tenant is None or caller is None or tenant != trusted.tenant_id:
        return None
    return tenant, caller


def _decision(
    port: PermissionPort | None, tenant_id: str, caller: str, action: str
) -> tuple[PermissionDecision | None, RuntimePublishResult | None]:
    if port is None or not port.available():
        return None, _refused("DEPENDENCY_UNAVAILABLE", "", MISSING_D)
    decided = port.decide(tenant_id, caller, action, f"l.instance_profile:{tenant_id}")
    if (
        not isinstance(decided, PermissionDecision)
        or decided.decision != "ALLOW"
        or decided.tenant_id != tenant_id
        or decided.principal_id != caller
        or decided.action != action
        or type(decided.identity_revision) is not int
        or type(decided.policy_revision) is not int
    ):
        return None, _refused("PERMISSION_DENIED", "", "D_DECISION_NOT_ALLOW")
    return decided, None


class _DeferredPrincipals:
    """ASSIGNED principal refs are checked against d_principals in-transaction."""

    def available(self) -> bool:
        return True

    def resolves(self, ref: str) -> object:
        return _uuid_text(ref) is not None


def publish_profile_runtime(
    trusted: TrustedContext | None,
    profile: object,
    *,
    store: RuntimePublishStore | None,
    permission: PermissionPort | None,
    approval: ApprovalPort | None,
    request_key: object,
    create: object,
    expected_revision: object,
    approval_proof: object,
    tenant_claim: object = ABSENT,
    audit: AuditAppender | None = None,
    profile_id_factory: Callable[[], str] | None = None,
) -> RuntimePublishResult:
    """Publish through the real chain. TrustedContext bools are ignored."""

    identity = _caller(trusted)
    if identity is None or trusted is None:
        return _refused("UNAUTHENTICATED")
    tenant_id, caller = identity
    claimed, tenant_code = _tenant(trusted, tenant_claim)
    if tenant_code is not None or claimed is None:
        return _refused(tenant_code or "VALIDATION_FAILED")
    key, key_code = _request_key(request_key)
    if key_code is not None or key is None:
        return _refused(key_code or "VALIDATION_FAILED")
    creating, create_code = _create_flag(create)
    if create_code is not None or creating is None:
        return _refused(create_code or "VALIDATION_FAILED", key, unchanged=True)
    expected, expected_code = _expected(expected_revision, creating)
    if expected_code is not None:
        return _refused(expected_code, key, unchanged=True)
    draft, parsed = parse_profile(profile)
    if parsed is not None or draft is None:
        return _refused(parsed or "VALIDATION_FAILED", key, unchanged=True)
    draft_code = _draft_code(draft, tenant_id, _DeferredPrincipals(), None)
    if draft_code is not None:
        return _refused(draft_code, key, unchanged=draft_code != "TENANT_FORBIDDEN")
    if creating and (draft.profile_id is not None or draft.revision is not None):
        return _refused("VALIDATION_FAILED", key, unchanged=True)
    if not creating and draft.revision != expected:
        return _refused("VALIDATION_FAILED", key, unchanged=True)
    decision, denied = _decision(permission, tenant_id, caller, PUBLISH_ACTION)
    if denied is not None or decision is None:
        base = denied or _refused("PERMISSION_DENIED")
        return _refused(base.code, key, base.detail)
    if approval is None or not approval.available():
        return _refused("DEPENDENCY_UNAVAILABLE", key, MISSING_C)
    if not isinstance(approval_proof, ClaimProof):
        return _refused("APPROVAL_REJECTED", key, "NO_C_CLAIM_PROOF", unchanged=True)
    if store is None:
        return _refused("DEPENDENCY_UNAVAILABLE", key, MISSING_STORE)
    digest = _payload_hash(tenant_id, creating, expected, draft)
    return store.publish(
        tenant_id=tenant_id,
        principal_id=caller,
        decision=decision,
        draft=draft,
        creating=creating,
        expected=expected,
        digest=digest,
        request_key=key,
        approval=approval,
        proof=approval_proof,
        audit=audit,
        profile_id_factory=profile_id_factory,
    )


def get_profile_runtime(
    trusted: TrustedContext | None,
    *,
    store: RuntimePublishStore | None,
    permission: PermissionPort | None,
    tenant_claim: object = ABSENT,
) -> RuntimeReadResult:
    identity = _caller(trusted)
    if identity is None or trusted is None:
        return RuntimeReadResult("UNAUTHENTICATED", None, None, None)
    tenant_id, caller = identity
    claimed, tenant_code = _tenant(trusted, tenant_claim)
    if tenant_code is not None or claimed is None:
        return RuntimeReadResult(tenant_code or "VALIDATION_FAILED", None, None, None)
    decision, denied = _decision(permission, tenant_id, caller, READ_ACTION)
    if denied is not None or decision is None:
        base = denied or _refused("PERMISSION_DENIED")
        return RuntimeReadResult(base.code, base.detail, None, None)
    if store is None:
        return RuntimeReadResult("DEPENDENCY_UNAVAILABLE", MISSING_STORE, None, None)
    return store.load(tenant_id, caller, decision)


def product_permission_port() -> PermissionPort:
    return MissingPermissionProvider()


def product_approval_port() -> ApprovalPort:
    return MissingApprovalProvider()


def product_store() -> RuntimePublishStore | None:
    return RuntimePublishStore.from_environment()
