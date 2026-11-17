"""P1-J-M3-01 J-02: adapters feeding ``tally_department_tasks``.

``CWorkflowVisibleTaskAdapter`` consumes C's trusted public
``WorkflowService.list_tasks(body, presented=...)`` (C a1f500c contract):
envelope ``{"ok": True, "output": {result_kind: TASK_COLLECTION, tenant_id,
has_more, next_offset, snapshot_id, tasks[...authoritative_completion]}}``.
J never calls C's storage gateway and never sends a caller tenant: the body's
``enterprise_id`` is J's D-verified tenant, and the credential comes from a
server-side ``presented_for(context)`` supplier. Pages after the first carry
``snapshot_id`` so C rejects drift (``SNAPSHOT_INVALIDATED``); any error
envelope, malformed output or raising call surfaces as an exception, which the
tally maps to UNKNOWN. The pinned C review source hashes task and operation
states, completion, and completion reason into the snapshot; changes to those
inputs invalidate a later page. This adapter intentionally fails closed if the
connected public response drifts from that pinned shape.

``RepositoryMemberPort`` pages J's own member set taken from ONE consistent
repository snapshot with a content (SHA-256) label; count/page numbers are
never the version (GT 0047 J-M3-MEMBER-SNAPSHOT-02).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ferx.modules.departments.types import TrustedContext

C_PAGE_LIMIT = 200
MEMBER_PAGE_LIMIT = 500
MEMBER_SNAPSHOT_MAX = MEMBER_PAGE_LIMIT * 1000
MEMBER_SNAPSHOT_PREFIX = "j-members-sha256-"
_SEP = "|"


class ProviderShapeError(Exception):
    """A provider answer that J must not interpret."""


@dataclass(frozen=True)
class _Page:
    items: list[Any]
    next_cursor: str | None
    source_snapshot: str
    truncated: bool = False


@dataclass(frozen=True)
class _Task:
    task_id: object
    owner_principal_id: object
    completed: object
    tenant_id: object
    task_state: object = None


def _cursor(cursor: str | None) -> tuple[int, str | None]:
    if cursor is None:
        return 0, None
    head, sep, snap = cursor.partition(_SEP)
    if not sep or not head.isdigit() or not snap:
        raise ProviderShapeError("bad cursor")
    return int(head), snap


class CWorkflowVisibleTaskAdapter:
    def __init__(
        self,
        list_tasks: Callable[..., Any],
        presented_for: Callable[[TrustedContext], Any] | None,
    ) -> None:
        self._list_tasks = list_tasks
        self._presented_for = presented_for

    def list_visible_tasks(self, context: TrustedContext, cursor: str | None) -> _Page:
        if self._presented_for is None:
            raise ProviderShapeError("no server credential supplier")
        offset, snapshot = _cursor(cursor)
        presented = self._presented_for(context)
        if not isinstance(presented, dict):
            raise ProviderShapeError("no server credential")
        body: dict[str, object] = {
            "enterprise_id": context.tenant_id,
            "limit": C_PAGE_LIMIT,
            "offset": offset,
        }
        if snapshot is not None:
            body["snapshot_id"] = snapshot
        envelope = self._list_tasks(body, presented=presented)
        if type(envelope) is not dict or envelope.get("ok") is not True:
            raise ProviderShapeError("C refused or failed")
        out = envelope.get("output")
        if type(out) is not dict or out.get("result_kind") != "TASK_COLLECTION":
            raise ProviderShapeError("not a task collection")
        if out.get("tenant_id") != context.tenant_id or out.get("offset") != offset:
            raise ProviderShapeError("tenant/offset mismatch")
        snap = out.get("snapshot_id")
        if type(snap) is not str or not snap or _SEP in snap:
            raise ProviderShapeError("bad snapshot")
        if snapshot is not None and snap != snapshot:
            raise ProviderShapeError("snapshot drift")
        has_more, nxt, tasks = out.get("has_more"), out.get("next_offset"), out.get("tasks")
        if type(has_more) is not bool or type(tasks) is not list:
            raise ProviderShapeError("bad page")
        if has_more:
            if type(nxt) is not int or nxt != offset + len(tasks) or not tasks:
                raise ProviderShapeError("bad next_offset")
            next_cursor: str | None = f"{nxt}{_SEP}{snap}"
        else:
            if nxt is not None:
                raise ProviderShapeError("next_offset without has_more")
            next_cursor = None
        items: list[Any] = []
        for row in tasks:
            if type(row) is not dict:
                raise ProviderShapeError("bad row")
            done = row.get("authoritative_completion", "MISSING")
            if done is not None and type(done) is not bool:
                raise ProviderShapeError("bad completion")
            items.append(_Task(row.get("task_id"), row.get("owner_principal_id"),
                               done, row.get("tenant_id"), row.get("task_state")))
        return _Page(items=items, next_cursor=next_cursor, source_snapshot=snap)


class MemberSnapshotSource(Protocol):
    """J repository capability: the full department member set in ONE consistent read.

    Implementations must return every committed member row of the department as
    seen by a single statement/transaction snapshot (in-memory: one read; PG:
    one SELECT, NOT_RUN). Paged ``list_department_members`` + total is NOT a
    consistent source (same-count replacement passes it, GT
    J-M3-MEMBER-SNAPSHOT-02).
    """

    def snapshot_department_members(self, tenant_id: str, department_id: str) -> Any: ...


def _member_field(v: object) -> str:
    if type(v) is not str or not v.strip() or len(v) > 128:
        raise ProviderShapeError("bad member field")
    return v


def member_set_digest(tenant_id: str, department_id: str, rows: Any) -> tuple[list[str], str]:
    """Validate one consistent member read; return sorted principals + content label.

    The label is a SHA-256 over the canonical sorted (principal_id, member_id,
    role_id) rows of this tenant/department: order-insensitive, but any
    replacement, role change, move to another department, add or delete changes
    it. Count and page numbers never act as the version. Foreign/malformed rows
    or a duplicated member_id raise (-> UNKNOWN).
    """
    if type(rows) not in (list, tuple):
        raise ProviderShapeError("bad member snapshot")
    if len(rows) > MEMBER_SNAPSHOT_MAX:
        raise ProviderShapeError("member snapshot too large")
    entries: list[tuple[str, str, str]] = []
    member_ids: set[str] = set()
    for r in rows:
        t, d = r.tenant_id, r.department_id
        if type(t) is not str or t != tenant_id or type(d) is not str or d != department_id:
            raise ProviderShapeError("foreign member row")
        mid = _member_field(r.member_id)
        pid = _member_field(r.principal_id)
        rid = _member_field(r.role_id)
        if mid in member_ids:
            raise ProviderShapeError("duplicate member row")
        member_ids.add(mid)
        entries.append((pid, mid, rid))
    entries.sort()
    canon = json.dumps([tenant_id, department_id, entries], separators=(",", ":"))
    label = MEMBER_SNAPSHOT_PREFIX + hashlib.sha256(canon.encode("utf-8")).hexdigest()
    return sorted({pid for pid, _, _ in entries}), label


class RepositoryMemberPort:
    """J's own member set from ONE consistent repository snapshot, paged in J.

    The first page reads ``snapshot_department_members`` once and materialises
    it; later pages of the same port are served from that one read (stable
    paging). A cursor arriving at a port without that materialisation re-reads
    and must match the content label exactly. A repository without the
    snapshot capability is "no consistent source" -> exception -> UNKNOWN/null.
    """

    def __init__(self, repository: Any) -> None:
        self._repo = repository
        self._held: tuple[str, str, list[str], str] | None = None

    def _read(self, tenant_id: str, department_id: str) -> tuple[list[str], str]:
        fn = getattr(self._repo, "snapshot_department_members", None)
        if fn is None or not callable(fn):
            raise ProviderShapeError("no consistent member source")
        principals, label = member_set_digest(
            tenant_id, department_id, fn(tenant_id, department_id))
        self._held = (tenant_id, department_id, principals, label)
        return principals, label

    def list_department_members(
        self, tenant_id: str, department_id: str, cursor: str | None
    ) -> _Page:
        offset, snapshot = _cursor(cursor)
        held = self._held
        if (
            snapshot is not None
            and held is not None
            and held[0] == tenant_id
            and held[1] == department_id
            and held[3] == snapshot
        ):
            principals, label = held[2], held[3]
        else:
            principals, label = self._read(tenant_id, department_id)
        if snapshot is not None and label != snapshot:
            raise ProviderShapeError("member set changed")
        if snapshot is not None and offset >= len(principals):
            raise ProviderShapeError("bad member cursor")
        end = min(offset + MEMBER_PAGE_LIMIT, len(principals))
        ids = principals[offset:end]
        if end < len(principals):
            return _Page(items=ids, next_cursor=f"{end}{_SEP}{label}", source_snapshot=label)
        return _Page(items=ids, next_cursor=None, source_snapshot=label)
