"""P1-J-M3-01 J-02 offline slice: department task tally over C + J members.

Per 2138/05: C owns the visible-task set (port symbol still pending from C);
J joins its own trusted member principal_ids to C ``owner_principal_id``,
dedupes by ``task_id`` and never treats one page as the full denominator.
Missing provider, truncation, snapshot drift or malformed rows -> UNKNOWN with
null counts. Completion counts only from an explicit C authoritative boolean;
otherwise ``completed`` is null. The C port here is a J-side Protocol only;
the real C provider is NOT_RUN until C publishes its contract.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from ferx.modules.departments.types import C_NATIVE_TASK_STATES, TrustedContext

MAX_PAGES = 1000


class TallyStatus(str, Enum):
    MEASURED = "MEASURED"
    UNKNOWN = "UNKNOWN"
    DENIED = "DENIED"


@dataclass(frozen=True)
class DepartmentTaskTally:
    status: TallyStatus
    total: int | None = None
    completed: int | None = None
    source_snapshot: str | None = None
    revision_kind: str = "NON_MONOTONIC_SNAPSHOT"
    filter_applied: bool = False
    filtered_total: int | None = None
    filtered_completed: int | None = None


@dataclass(frozen=True)
class TaskFilter:
    """RPT-03 J-view filter (GT 0530/06). ``None`` field = no filter on it.

    Only C native ``task_state`` and ``authoritative_completion`` (True/False/
    None). Applied on the full consistent joined set; never replaces ``total``.
    """

    task_states: frozenset[str] | None = None
    completions: tuple[bool | None, ...] | None = None

    @property
    def active(self) -> bool:
        return self.task_states is not None or self.completions is not None


class CVisibleTaskPort(Protocol):
    def list_visible_tasks(self, context: TrustedContext, cursor: str | None) -> Any: ...


class JMemberPort(Protocol):
    def list_department_members(
        self, tenant_id: str, department_id: str, cursor: str | None
    ) -> Any: ...


_UNKNOWN = DepartmentTaskTally(status=TallyStatus.UNKNOWN)
_DENIED = DepartmentTaskTally(status=TallyStatus.DENIED)
PROGRESS_ACTION = "j.progress.view"


def _id(v: object) -> str | None:
    return v if type(v) is str and v.strip() and len(v) <= 128 else None


def _pages(fetch: Callable[[str | None], Any]) -> tuple[list[Any], str] | None:
    """Drain cursor pages; require one consistent snapshot. None = UNKNOWN."""
    items: list[Any] = []
    snapshot: str | None = None
    cursor: str | None = None
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        page = fetch(cursor)
        page_items = page.items
        snap = _id(page.source_snapshot)
        nxt = page.next_cursor
        if snap is None or (snapshot is not None and snap != snapshot):
            return None
        if page.truncated is not False or type(page_items) not in (list, tuple):
            return None
        snapshot = snap
        items.extend(page_items)
        if nxt is None:
            return items, snapshot
        if _id(nxt) is None or nxt in seen:
            return None
        seen.add(nxt)
        cursor = nxt
    return None


def tally_department_tasks(
    context: TrustedContext | None,
    department_id: str | None,
    *,
    members: JMemberPort | None,
    tasks: CVisibleTaskPort | None,
    d_auth: Any,
    task_filter: TaskFilter | None = None,
) -> DepartmentTaskTally:
    """D identity + ``j.progress.view`` on the department gate every call.

    Absent D or any non-``True`` answer is DENIED before any J/C read; a raising
    D is UNKNOWN (dependency failure), never a count.
    """
    if type(context) is not TrustedContext or context.is_authenticated is not True:
        return _UNKNOWN
    if d_auth is None:
        return _DENIED
    try:
        identity = d_auth.verify_identity(context)
        allowed = (
            d_auth.authorize_action(context, PROGRESS_ACTION, department_id)
            if identity is True
            else False
        )
    except Exception:  # noqa: BLE001 -- D failure is UNKNOWN, never a count
        return _UNKNOWN
    if type(identity) is not bool or identity is not True:
        return _DENIED
    if type(allowed) is not bool or allowed is not True:
        return _DENIED
    try:
        if type(context) is not TrustedContext or context.is_authenticated is not True:
            return _UNKNOWN
        tenant = _id(context.tenant_id)
        dept = _id(department_id)
        if tenant is None or dept is None or members is None or tasks is None:
            return _UNKNOWN
        m_port, t_port, ctx = members, tasks, context
        m = _pages(lambda c: m_port.list_department_members(tenant, dept, c))
        if m is None:
            return _UNKNOWN
        principals: set[str] = set()
        for p in m[0]:
            pid = _id(p)
            if pid is None:
                return _UNKNOWN
            principals.add(pid)
        t = _pages(lambda c: t_port.list_visible_tasks(ctx, c))
        if t is None:
            return _UNKNOWN
        if task_filter is not None and type(task_filter) is not TaskFilter:
            return _UNKNOWN
        by_task: dict[str, tuple[str, object, object]] = {}
        for row in t[0]:
            tid, owner, done = _id(row.task_id), _id(row.owner_principal_id), row.completed
            state = getattr(row, "task_state", None)
            if tid is None or owner is None or _id(row.tenant_id) != tenant:
                return _UNKNOWN
            if tid in by_task and by_task[tid][:2] != (owner, done):
                return _UNKNOWN
            if tid in by_task and by_task[tid][2] != state:
                return _UNKNOWN
            by_task[tid] = (owner, done, state)
    except Exception:  # noqa: BLE001 -- provider failure is UNKNOWN, never 0
        return _UNKNOWN
    rows = [(done, state) for owner, done, state in by_task.values() if owner in principals]
    mine = [done for done, _ in rows]
    completed = _completed(mine)
    snapshot = f"j:{m[1]}|c:{t[1]}"
    if task_filter is None or not task_filter.active:
        return DepartmentTaskTally(
            status=TallyStatus.MEASURED,
            total=len(mine),
            completed=completed,
            source_snapshot=snapshot,
        )
    # Filtered view: every in-department row must carry a known C state and a
    # strict completion value, otherwise the whole result is UNKNOWN.
    for done, state in rows:
        if type(state) is not str or state not in C_NATIVE_TASK_STATES:
            return _UNKNOWN
        if done is not None and type(done) is not bool:
            return _UNKNOWN
    states, wanted = task_filter.task_states, task_filter.completions
    picked = [
        done
        for done, state in rows
        if (states is None or state in states)
        and (wanted is None or any(done is w for w in wanted))
    ]
    return DepartmentTaskTally(
        status=TallyStatus.MEASURED,
        total=len(mine),
        completed=completed,
        source_snapshot=snapshot,
        filter_applied=True,
        filtered_total=len(picked),
        filtered_completed=_completed(picked),
    )


def _completed(values: list[object]) -> int | None:
    """Completed count only if every value is a strict C authoritative bool."""
    if all(type(d) is bool for d in values):
        return sum(1 for d in values if d is True)
    return None
