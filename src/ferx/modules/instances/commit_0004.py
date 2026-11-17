"""L publish on the admitted head ``0004_l_publish_commit`` (COMMON 441c0d79).

Status (2026-10-10 05:30 CST coordinator notice): the coordinator applied the
exact COMMON 441c0d79 0004 bytes on the dedicated DEV PostgreSQL 17
(0003 -> 0004, six VERIFY cases PASS). 0004 only widens the
``l_publish_request`` RLS WITH CHECK so the same L transaction may INSERT the
request row as ``COMMITTED``; tenant / profile / revision / canonical digest /
request key / payload hash constraints stay, and there is no UPDATE or DELETE
grant. L never reads ``alembic_version``: ``ADMITTED_HEAD`` is the
coordinator's last-admitted head, not a live physical observation.

The pinned ``RuntimePublishStore`` (COMMON 441 pins L dfb37c01) already carries
the same-transaction COMMITTED append as ``COMMIT_MODEL_0004``; its constant
name and two docstrings predate the install. Those bytes are kept unchanged so
the COMMON pin still matches. This non-pinned module is the L composition
that selects the COMMITTED model and the read-only request-key outcome used
for UNKNOWN recovery:

* ``committed_store`` / ``committed_product_store`` build the L store with the
  COMMITTED model (optionally G-switched through G ``module_state``).
* ``request_outcome`` answers, read-only and behind D READ + the same G/D
  fences, what the original request key recorded: ``COMMITTED`` (with the
  verified revision and canonical digest), ``UNKNOWN``, legacy ``PENDING`` or
  ``ABSENT``. After ``COMMIT_ACK_LOST`` the caller asks with the original key
  and, if COMMITTED, retries the publish with the same key, which replays the
  committed revision; it never re-publishes under a new key and an UNKNOWN key
  is never turned into a write.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

import psycopg

from ferx.modules.instances.consumer_bridge import GSwitchedRuntimePublishStore
from ferx.modules.instances.runtime_publish import (
    _KEY_SQL,
    COMMIT_MODEL_0004,
    MISSING_STORE,
    READ_ACTION,
    PermissionDecision,
    PermissionPort,
    RuntimePublishStore,
    _caller,
    _Cursor,
    _decision,
    _Refuse,
    runtime_url_from_access,
)
from ferx.modules.instances.runtime_store import StoreUnreadable, _hash
from ferx.modules.instances.service import (
    ABSENT,
    ProfileView,
    TrustedContext,
    _request_key,
    _tenant,
)

ADMITTED_HEAD = "0004_l_publish_commit"
HEAD_SOURCE = "COORDINATOR_LAST_ADMITTED_HEAD_NOT_LIVE_QUERY"
INSTALLED_COMMIT_MODEL = COMMIT_MODEL_0004
REQUEST_STATES = frozenset({"COMMITTED", "UNKNOWN", "PENDING"})

ModuleState = Callable[[str, str], str | None]


def committed_store(
    url: str,
    module_state: ModuleState | None = None,
    *,
    g_switched: bool = False,
    connector: Any = None,
) -> RuntimePublishStore:
    """L store writing the request row COMMITTED in the publish transaction.

    ``g_switched=True`` takes the L module switch from G ``module_state``
    (missing port refuses); otherwise the pinned table read is used.
    """

    if g_switched:
        return GSwitchedRuntimePublishStore(
            url, module_state, connector=connector, commit_model=INSTALLED_COMMIT_MODEL
        )
    if module_state is not None:
        raise ValueError("module_state requires g_switched=True")
    return RuntimePublishStore(
        url, connector=connector, commit_model=INSTALLED_COMMIT_MODEL
    )


def committed_product_store(
    module_state: ModuleState | None = None, *, g_switched: bool = False
) -> RuntimePublishStore | None:
    url = runtime_url_from_access()
    if url is None:
        return None
    return committed_store(url, module_state, g_switched=g_switched)


@dataclass(frozen=True, slots=True)
class RequestOutcome:
    code: str
    detail: str | None
    request_key: str
    profile_id: str | None
    revision: int | None
    canonical_sha256: str | None
    profile: ProfileView | None


def _out(code: str, key: str = "", detail: str | None = None) -> RequestOutcome:
    return RequestOutcome(code, detail, key, None, None, None, None)


def store_outcome(
    store: RuntimePublishStore,
    tenant_id: str,
    principal_id: str,
    decision: PermissionDecision,
    request_key: str,
) -> RequestOutcome:
    """Read-only outcome of one request key under the store's G/D fences."""

    try:
        with store._connection() as connection, connection.transaction():
            cursor = cast(_Cursor, connection.cursor())
            try:
                store._gates(cursor, tenant_id, principal_id, decision)
            except _Refuse as refusal:
                return _out(refusal.code, request_key, refusal.detail)
            cursor.execute(_KEY_SQL, (tenant_id, request_key))
            row = cursor.fetchone()
            if row is None:
                return _out("ABSENT", request_key)
            state = row[0]
            if state not in REQUEST_STATES:
                raise StoreUnreadable("L runtime store could not read")
            if state != "COMMITTED":
                return _out(state, request_key)
            profile_id, revision, canonical = row[2], row[3], _hash(row[4])
            if not isinstance(profile_id, str) or type(revision) is not int:
                raise StoreUnreadable("L runtime store could not read")
            view, stored = store._view(cursor, tenant_id, profile_id, revision)
            if stored != canonical:
                raise StoreUnreadable("L runtime store could not read")
            return RequestOutcome(
                "COMMITTED", None, request_key, profile_id, revision, stored, view
            )
    except (psycopg.Error, StoreUnreadable):
        return _out("DEPENDENCY_UNAVAILABLE", request_key, MISSING_STORE)


def request_outcome(
    trusted: TrustedContext | None,
    request_key: object,
    *,
    store: RuntimePublishStore | None,
    permission: PermissionPort | None,
    tenant_claim: object = ABSENT,
) -> RequestOutcome:
    """Recovery read for the original request key. Never writes."""

    identity = _caller(trusted)
    if identity is None or trusted is None:
        return _out("UNAUTHENTICATED")
    tenant_id, caller = identity
    claimed, tenant_code = _tenant(trusted, tenant_claim)
    if tenant_code is not None or claimed is None:
        return _out(tenant_code or "VALIDATION_FAILED")
    key, key_code = _request_key(request_key)
    if key_code is not None or key is None:
        return _out(key_code or "VALIDATION_FAILED")
    decision, denied = _decision(permission, tenant_id, caller, READ_ACTION)
    if denied is not None or decision is None:
        return _out(
            denied.code if denied else "PERMISSION_DENIED",
            key,
            denied.detail if denied else None,
        )
    if store is None:
        return _out("DEPENDENCY_UNAVAILABLE", key, MISSING_STORE)
    return store_outcome(store, tenant_id, caller, decision, key)
