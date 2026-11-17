"""L adapters for Codex's D consumer ports (prepared, not product wiring).

Shape mirrors Codex's local, NOT fixed-delivered commit b39a76d
(``security.consumer_ports.ConsumerPorts(...).bind(credentials)`` ->
``BoundConsumer.decide/append``). L imports no D code; everything here is
structural. Product defaults are unchanged: ``PgDAuditAppender`` and ``MissingPermissionProvider``. Formal wiring waits for
D's fixed delivery and an admitted read-only input.

The concrete incompatibility closed here: L audit events carry a private
``_occurred_at`` helper key, which D's ``AuditEvent`` (strict, extra=forbid)
rejects. ``DConsumerAuditAppender`` hands D only the public fields.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Protocol

import psycopg

from .runtime_publish import PermissionDecision

D_AUDIT_SCHEMA = "d.audit.v1-proposed"
D_AUDIT_FIELDS = frozenset(
    {
        "event_id",
        "event_type",
        "tenant_id",
        "entity_id",
        "occurred_at",
        "schema_version",
        "trace_id",
        "correlation_id",
        "actor_id",
        "action",
        "result",
        "payload",
    }
)
D_PAYLOAD_FIELDS = frozenset(
    {
        "parameter_digest",
        "before_digest",
        "after_digest",
        "reason_ref",
        "change_ref",
        "attempt_ref",
    }
)
D_AUDIT_RESULTS = frozenset(
    {"CREATED", "UPDATED", "REVOKED", "RECORDED", "DENIED", "UNKNOWN"}
)
D_PORT_MISSING = "D_CONSUMER_PORT_MISSING"


class DAuditRefused(psycopg.Error):
    """Raised for a missing D port, a shape mismatch or a D-side refusal.

    It subclasses ``psycopg.Error`` so the module's existing audit-failure path
    (rollback / RESULT_UNKNOWN / refusal) handles it unchanged. The message is
    a fixed code; no identity, token or provider detail is carried.
    """


_SYMBOL = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_REFERENCE = re.compile(r"^[a-z][a-z0-9_.:-]*$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")


class DBoundAuditConsumer(Protocol):
    def append(self, transaction: object, event: object) -> str: ...


def _uuid4(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == value


def _utc(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return False
    return moment.utcoffset() == timedelta(0)


def d_audit_event(event: Mapping[str, object]) -> dict[str, object]:
    """The D-facing event: private ``_*`` helper keys removed, nothing added."""

    return {key: value for key, value in event.items() if not key.startswith("_")}


def d_shape_problems(event: Mapping[str, object]) -> tuple[str, ...]:
    """Mismatches against the b39a76d ``AuditEvent`` shape (strict, extra=forbid)."""

    problems: list[str] = []
    keys = set(event)
    if keys != D_AUDIT_FIELDS:
        problems.append("FIELDS:" + ",".join(sorted(keys ^ D_AUDIT_FIELDS)))
    for name in ("event_id", "tenant_id", "trace_id", "correlation_id", "actor_id"):
        if not _uuid4(event.get(name)):
            problems.append(f"UUID4:{name}")
    entity = event.get("entity_id")
    if entity is not None and not _uuid4(entity):
        problems.append("UUID4:entity_id")
    if not _utc(event.get("occurred_at")):
        problems.append("UTC:occurred_at")
    if event.get("schema_version") != D_AUDIT_SCHEMA:
        problems.append("SCHEMA_VERSION")
    for name in ("event_type", "action"):
        value = event.get(name)
        if type(value) is not str or len(value) > 128 or not _SYMBOL.fullmatch(value):
            problems.append(f"SYMBOL:{name}")
    if event.get("result") not in D_AUDIT_RESULTS:
        problems.append("RESULT")
    payload = event.get("payload")
    if not isinstance(payload, Mapping):
        problems.append("PAYLOAD")
        return tuple(problems)
    extra = set(payload) - D_PAYLOAD_FIELDS
    if extra:
        problems.append("PAYLOAD_FIELDS:" + ",".join(sorted(extra)))
    for name in ("parameter_digest", "before_digest", "after_digest"):
        value = payload.get(name)
        if value is not None and (
            type(value) is not str or not _DIGEST.fullmatch(value)
        ):
            problems.append(f"DIGEST:{name}")
    for name in ("reason_ref", "change_ref"):
        value = payload.get(name)
        if value is not None and (
            type(value) is not str
            or len(value) > 128
            or not _REFERENCE.fullmatch(value)
        ):
            problems.append(f"REFERENCE:{name}")
    attempt = payload.get("attempt_ref")
    if attempt is not None and not _uuid4(attempt):
        problems.append("UUID4:attempt_ref")
    return tuple(problems)


class DConsumerAuditAppender:
    """AuditAppender over a D ``BoundConsumer``-shaped object (structural only).

    Same two-argument ``append(cursor, event) -> str`` the module already uses.
    The event is reduced to the D shape and checked before D sees it; any
    problem raises so the caller's transaction rolls back. The returned ref is
    an append receipt inside the still-open transaction, not a commit ACK.
    """

    def __init__(self, bound: object | None) -> None:
        self._bound = bound

    def available(self) -> bool:
        return callable(getattr(self._bound, "append", None))

    def append(self, cursor: object, event: Mapping[str, object]) -> str:
        method = getattr(self._bound, "append", None)
        if not callable(method):
            raise DAuditRefused(D_PORT_MISSING)
        public = d_audit_event(event)
        problems = d_shape_problems(public)
        if problems:
            raise DAuditRefused("D_AUDIT_SHAPE:" + ";".join(problems))
        try:
            reference = method(cursor, public)
        except psycopg.Error:
            raise
        except Exception as exc:
            raise DAuditRefused("D_AUDIT_REFUSED") from exc
        if type(reference) is not str or not reference:
            raise DAuditRefused("D_AUDIT_RECEIPT_INVALID")
        return reference


D_DECISION_SOURCE = "SYNTHETIC_D_CURRENT_PERMISSION"


class DConsumerPermissionAdapter:
    """L ``PermissionPort`` over a D ``BoundConsumer``-shaped ``decide``.

    L's four-string ``decide(tenant_id, principal_id, action, resource_ref)``
    becomes D's ``decide(action, resource_ref, requested_fields, tenant_id=,
    principal_id=)``. Only an exact ALLOW for the same tenant, principal,
    action and resource, with integer revisions, ``runtime_authorization`` is
    False and the SYNTHETIC D source label, becomes an L ``PermissionDecision``
    (the label is kept in ``source``). Everything else is None, which L maps
    to PERMISSION_DENIED. L still re-checks the principal row in-transaction.
    ``requested_fields`` must be supplied: D has not fixed a field vocabulary
    for ``l.instance_profile.publish`` (GAP-L-D-02).
    """

    def __init__(self, bound: object | None, requested_fields: tuple[str, ...]) -> None:
        self._bound = bound
        self._fields = tuple(requested_fields)

    def available(self) -> bool:
        return (
            callable(getattr(self._bound, "decide", None))
            and bool(self._fields)
            and all(type(f) is str and _SYMBOL.fullmatch(f) for f in self._fields)
        )

    def decide(
        self, tenant_id: str, principal_id: str, action: str, resource_ref: str
    ) -> object:
        if not self.available() or not (_uuid4(tenant_id) and _uuid4(principal_id)):
            return None
        method = getattr(self._bound, "decide", None)
        if not callable(method):
            return None
        try:
            result = method(
                action,
                resource_ref,
                list(self._fields),
                tenant_id=uuid.UUID(tenant_id),
                principal_id=uuid.UUID(principal_id),
            )
        except Exception:  # noqa: BLE001 -- a provider failure is never ALLOW
            return None
        identity = getattr(result, "identity_revision", None)
        policy = getattr(result, "policy_revision", None)
        if (
            getattr(result, "decision", None) != "ALLOW"
            or getattr(result, "runtime_authorization", None) is not False
            or getattr(result, "source", None) != D_DECISION_SOURCE
            or str(getattr(result, "tenant_id", "")) != tenant_id
            or str(getattr(result, "principal_id", "")) != principal_id
            or getattr(result, "action", None) != action
            or getattr(result, "resource_ref", None) != resource_ref
            or type(identity) is not int
            or type(policy) is not int
        ):
            return None
        return PermissionDecision(
            decision="ALLOW",
            tenant_id=tenant_id,
            principal_id=principal_id,
            action=action,
            identity_revision=identity,
            policy_revision=policy,
            source=D_DECISION_SOURCE,
        )
