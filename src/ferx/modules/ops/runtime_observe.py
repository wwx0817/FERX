"""Real D/G/L observation for module F on the restricted DEV runtime role.

Process liveness, business readiness, missing configuration, untested checks
and degraded dependencies are reported separately. Caller booleans on
``TrustedContext`` never grant anything: telemetry and diagnostic reads need a
current D grant row for the caller, read under the caller's tenant (FORCE RLS).
A diagnostic read must append its D audit event in the same transaction; if
that append fails, the transaction rolls back and no bytes are returned.

G switch and configuration come only from injected G 11a7 ``module_state()`` /
``read()`` ports (``consumer_bridge``); F does not read the G tables. Without
a G port the switch is UNAVAILABLE and the configuration a missing dependency.

Not wired here (see docs/modules/F/M1-interface-gaps.md): the D identity
verifier and vocabulary provider, the D platform scope, C claim/lease cycles,
and a live migration head (alembic_version is not granted to the runtime
role). Those stay NOT_CHECKED / UNAVAILABLE and keep business_ready false. An
injected COMMON ``MigrationObservationPort`` adds only the last
coordinator-verified head to the refs; ``a.migration_head`` stays NOT_CHECKED.

``refs["l.publish_commit"]`` reports, read-only, how the current L profile
revision is linked to its publish request: ``COMMITTED_LINKED`` (admitted head
0004 same-transaction COMMITTED row bound to profile/revision/canonical),
``PENDING_LINKED_0003_MODEL`` or ``NO_LINKED_REQUEST``. It is evidence only and
does not change readiness (the 0003 PENDING model stays valid on 0004).

``Providers.d_identity`` (``ops.d_identity.DIdentityProbe`` over D c765
``BoundConsumer.verify_identity``) replaces the ``d.identity_verifier``
NOT_CHECKED entry after the caller's permission is ALLOW; not wired it stays
NOT_CHECKED.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol, cast

import psycopg
from psycopg.types.json import Jsonb

from ferx.modules.ops.consumer_bridge import F_CONFIG_KEYS, observe_migration_head
from ferx.modules.ops.installed_chain import (
    _ROLE_SQL,
    RELATIONS,
    _restricted,
    configured_url,
)
from ferx.modules.ops.service import (
    DependencyEntry,
    DependencyStatus,
    Liveness,
    Readiness,
    TrustedContext,
    _clock,
    _unsafe,
)

RELATIONS_0003 = (
    "b_idempotency",
    "b_message",
    "b_run",
    "b_session",
    "c_approval",
    "c_claim",
    "c_idempotency",
    "c_operation",
    "c_task",
    "l_instance_profile",
    "l_instance_profile_revision",
    "l_instance_route",
    "l_instance_term_example",
    "l_publish_request",
)

TELEMETRY_ACTION = "ops.telemetry.read"
DIAGNOSTIC_ACTION = "ops.diagnostic.read"
RESOURCE_TYPE = "ops.runtime"
AUDIT_SCHEMA = "d.audit.v1-proposed"
DIAGNOSTIC_EVENT = "f.runtime.diagnostic.read"
OBSERVED_FROM = "REAL_PG_RESTRICTED_RUNTIME"
# D da12fe AuditEvent.result is CREATED/UPDATED/REVOKED/RECORDED/DENIED/UNKNOWN.
# Only a released diagnostic package is audited, so its result is RECORDED.
AUDIT_RESULT = "RECORDED"
D_AUDIT_RESULTS = frozenset(
    {"CREATED", "UPDATED", "REVOKED", "RECORDED", "DENIED", "UNKNOWN"}
)

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

_SET_TENANT = "SELECT set_config('ferx.tenant_id', %s, true)"
_PRESENT_SQL = """
SELECT c.relname
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname = ANY(%s)
"""
_PRINCIPAL_SQL = (
    "SELECT revoked, identity_revision, policy_revision FROM public.d_principals "
    "WHERE principal_id = %s::uuid"
)
_GRANT_SQL = """
SELECT g.payload
FROM public.d_grants AS g
JOIN public.d_principal_roles AS pr
  ON pr.tenant_id = g.tenant_id AND pr.principal_id = g.principal_id
 AND pr.role_id = g.role_id
JOIN public.d_roles AS r
  ON r.tenant_id = g.tenant_id AND r.role_id = g.role_id AND r.revoked IS FALSE
WHERE g.principal_id = %s::uuid
ORDER BY g.grant_id
"""
_AUDIT_PRIV_SQL = (
    "SELECT pg_catalog.has_table_privilege(current_user, "
    "'public.d_audit_events', 'INSERT')"
)
_PROFILE_SQL = """
SELECT p.revision, p.canonical_sha256, r.module_f
FROM public.l_instance_profile AS p
LEFT JOIN public.l_instance_profile_revision AS r
  ON r.tenant_id = p.tenant_id AND r.profile_id = p.profile_id
 AND r.revision = p.revision AND r.canonical_sha256 = p.canonical_sha256
"""
# L publish linkage of the current profile revision (read-only, RLS-scoped).
# On the admitted head 0004 L appends a COMMITTED request row bound to
# profile/revision/canonical in the publish transaction; rows written under the
# 0003 model are PENDING and linked only by the revision's payload hash.
_PUBLISH_COMMIT_SQL = """
SELECT
  EXISTS (
    SELECT 1 FROM public.l_publish_request AS q
    JOIN public.l_instance_profile AS p
      ON q.tenant_id = p.tenant_id AND q.profile_id = p.profile_id
     AND q.revision = p.revision AND q.canonical_sha256 = p.canonical_sha256
    WHERE q.state = 'COMMITTED'),
  EXISTS (
    SELECT 1 FROM public.l_publish_request AS q
    JOIN public.l_instance_profile AS p ON q.tenant_id = p.tenant_id
    JOIN public.l_instance_profile_revision AS r
      ON r.tenant_id = p.tenant_id AND r.profile_id = p.profile_id
     AND r.revision = p.revision AND r.canonical_sha256 = p.canonical_sha256
    WHERE q.state = 'PENDING' AND q.payload_hash = r.payload_hash)
"""
L_COMMIT_STATES = ("COMMITTED_LINKED", "PENDING_LINKED_0003_MODEL", "NO_LINKED_REQUEST")
_AUDIT_INSERT = (
    "INSERT INTO public.d_audit_events (tenant_id, event_id, audit_ref, action, "
    "occurred_at, payload_digest, payload) "
    "VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s)"
)


_Cursor = psycopg.Cursor[tuple[object, ...]]


def canonical_digest(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- snapshot


@dataclass(frozen=True, slots=True)
class PermissionCheck:
    """Default: D grant rows read under RLS (``D_TABLE_EXACT_GRANT``). With an
    injected ``d_decision.DRuntimePermission`` the source is the real D
    consumer decision (``D_CONSUMER_DECISION:<identity>:<policy>:<resource>``).
    """

    code: str
    action: str
    source: str = "D_TABLE_EXACT_GRANT"


@dataclass(frozen=True, slots=True)
class Snapshot:
    switch: str
    entries: tuple[DependencyEntry, ...]
    reasons: tuple[str, ...]
    refs: dict[str, object] = field(default_factory=dict)


GModuleStatePort = Callable[[str, str], "str | None"]
# (tenant_id, principal_id) -> (status, reason, ref); see ops.d_identity.
IdentityProbe = Callable[[str, str], "tuple[str, str | None, dict[str, object]]"]
IDENTITY_ENTRY = "d.identity_verifier"
IDENTITY_NOT_RUN = "REQUIRED_CHECK_NOT_RUN:d.identity_verifier"
_IDENTITY_STATES = frozenset({"UP", "DEGRADED", "UNAVAILABLE"})


class GConfigurationPort(Protocol):
    def current(
        self, tenant_id: str, module_id: str, config_key: str
    ) -> dict[str, object] | None: ...

    def missing(self, tenant_id: str, module_id: str, config_key: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class Providers:
    """Injected provider ports (composition root). None means not wired."""

    g_module_state: GModuleStatePort | None = None
    g_configuration: GConfigurationPort | None = None
    migration_head: object | None = None
    d_identity: IdentityProbe | None = None


class AuditAppender(Protocol):
    def append(self, cursor: _Cursor, event: dict[str, object]) -> str: ...


class PgDAuditAppender:
    """Append one d.audit.v1-proposed row in the caller's transaction."""

    def append(self, cursor: _Cursor, event: dict[str, object]) -> str:
        audit_ref = str(uuid.uuid4())
        public = {k: v for k, v in event.items() if not k.startswith("_")}
        cursor.execute(
            _AUDIT_INSERT,
            (
                event["tenant_id"],
                event["event_id"],
                audit_ref,
                event["action"],
                event["_occurred_at"],
                canonical_digest(public),
                Jsonb(public),
            ),
        )
        return audit_ref


def audit_event(
    tenant_id: str, principal_id: str, parameter_digest: str, after_digest: str
) -> dict[str, object]:
    moment = datetime.now(UTC)
    if moment.microsecond == 0:
        moment = moment.replace(microsecond=1)
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": DIAGNOSTIC_EVENT,
        "tenant_id": tenant_id,
        "entity_id": tenant_id,
        "occurred_at": moment.isoformat().replace("+00:00", "Z"),
        "schema_version": AUDIT_SCHEMA,
        "trace_id": str(uuid.uuid4()),
        "correlation_id": str(uuid.uuid4()),
        "actor_id": principal_id,
        "action": DIAGNOSTIC_ACTION,
        "result": AUDIT_RESULT,
        "payload": {
            "parameter_digest": parameter_digest,
            "before_digest": None,
            "after_digest": after_digest,
            "reason_ref": None,
            "change_ref": None,
            "attempt_ref": None,
        },
        "_occurred_at": moment,
    }


def _grant_matches(
    payload: object,
    tenant_id: str,
    principal_id: str,
    action: str,
    identity_revision: object,
    policy_revision: object,
) -> bool:
    if not isinstance(payload, dict):
        return False
    grant = cast(dict[str, object], payload)
    fields = grant.get("fields")
    return (
        grant.get("principal_id") == principal_id
        and grant.get("tenant_id") == tenant_id
        and grant.get("action") == action
        and grant.get("department_id") is None
        and grant.get("resource_ref")
        == {"object_type": RESOURCE_TYPE, "object_id": tenant_id}
        and grant.get("identity_revision") == identity_revision
        and grant.get("policy_revision") == policy_revision
        and isinstance(fields, list)
        and "runtime_status" in fields
    )


def check_permission(
    cursor: _Cursor, tenant_id: str, principal_id: str, action: str
) -> PermissionCheck:
    """Exact current D grant for this caller and tenant, else a refusal."""

    cursor.execute(_PRINCIPAL_SQL, (principal_id,))
    row = cursor.fetchone()
    if row is None or len(row) != 3:
        return PermissionCheck("PERMISSION_DENIED", action)
    revoked, identity_revision, policy_revision = row
    if revoked is not False:
        return PermissionCheck("IDENTITY_INVALID", action)
    cursor.execute(_GRANT_SQL, (principal_id,))
    for (payload,) in cursor.fetchall():
        if _grant_matches(
            payload,
            tenant_id,
            principal_id,
            action,
            identity_revision,
            policy_revision,
        ):
            return PermissionCheck("ALLOW", action)
    return PermissionCheck("PERMISSION_DENIED", action)


def _status(present: bool) -> str:
    return "UP" if present else "UNAVAILABLE"


def _g_switch(providers: Providers, tenant_id: str | None) -> str:
    port = providers.g_module_state
    if port is None or tenant_id is None:
        return "UNAVAILABLE"
    try:
        state = port(tenant_id, "F")
    except Exception:  # noqa: BLE001 -- a G failure is never a switch
        return "UNAVAILABLE"
    return state if state in {"ENABLED", "DISABLED"} else "UNAVAILABLE"


def _g_config(
    providers: Providers, tenant_id: str | None
) -> tuple[str, str | None, list[dict[str, object]]]:
    port = providers.g_configuration
    if port is None or tenant_id is None:
        return "UNAVAILABLE", "DEPENDENCY_UNAVAILABLE:g.config.F", []
    found: list[dict[str, object]] = []
    missing = False
    for key in F_CONFIG_KEYS:
        try:
            current = port.current(tenant_id, "F", key)
            if current is not None:
                found.append(current)
                continue
            if port.missing(tenant_id, "F", key):
                missing = True
                continue
        except Exception:  # noqa: BLE001 -- a G failure is unavailable
            return "UNAVAILABLE", "DEPENDENCY_UNAVAILABLE:g.config.F", found
        return "UNAVAILABLE", "DEPENDENCY_UNAVAILABLE:g.config.F", found
    if missing:
        return "UNAVAILABLE", "CONFIG_MISSING:g.config.F", found
    return "UP", None, found


def read_snapshot(
    cursor: _Cursor,
    *,
    tenant_id: str | None = None,
    providers: Providers | None = None,
) -> Snapshot:
    """Observe G switch/config (G ports), D audit, L profile and 0003 presence."""

    wired = providers or Providers()
    entries: list[DependencyEntry] = []
    reasons: list[str] = []
    refs: dict[str, object] = {}

    switch = _g_switch(wired, tenant_id)
    if switch != "UNAVAILABLE":
        refs["g.module_switch.F"] = {"state": switch, "source": "G_MODULE_STATE"}
    entries.append(
        DependencyEntry(
            "g.module_switch.F", "UP" if switch != "UNAVAILABLE" else "UNAVAILABLE"
        )
    )
    if switch == "UNAVAILABLE":
        reasons.append("DEPENDENCY_UNAVAILABLE:g.module_switch.F")

    status, reason, configs = _g_config(wired, tenant_id)
    entries.append(DependencyEntry("g.config.F", status))
    if reason is not None:
        reasons.append(reason)
    refs["g.config.F"] = configs

    cursor.execute(_AUDIT_PRIV_SQL)
    audit = cursor.fetchone()
    writable = bool(audit and audit[0] is True)
    entries.append(DependencyEntry("d.audit_append", _status(writable)))
    if not writable:
        reasons.append("AUDIT_UNWRITABLE")
    entries.append(DependencyEntry("d.permission_rows", "UP"))
    entries.append(DependencyEntry(IDENTITY_ENTRY, "NOT_CHECKED"))
    reasons.append(IDENTITY_NOT_RUN)

    cursor.execute(_PROFILE_SQL)
    profile = cursor.fetchone()
    if profile is None:
        entries.append(DependencyEntry("l.instance_profile", "UNAVAILABLE"))
        reasons.append("CONFIG_MISSING:l.instance_profile")
    else:
        refs["l.instance_profile"] = {
            "revision": profile[0],
            "canonical_sha256": profile[1],
            "module_f": profile[2],
        }
        cursor.execute(_PUBLISH_COMMIT_SQL)
        linked = cursor.fetchone()
        refs["l.publish_commit"] = {
            "state": L_COMMIT_STATES[0]
            if linked is not None and linked[0] is True
            else L_COMMIT_STATES[1]
            if linked is not None and linked[1] is True
            else L_COMMIT_STATES[2],
            "source": "L_TABLES_READ_ONLY_RLS",
        }
        if profile[2] == "SELECTED":
            entries.append(DependencyEntry("l.instance_profile", "UP"))
        else:
            entries.append(DependencyEntry("l.instance_profile", "DEGRADED"))
            reasons.append("DEPENDENCY_DEGRADED:l.module_selection.F")

    names = list(RELATIONS) + list(RELATIONS_0003)
    cursor.execute(_PRESENT_SQL, (names,))
    present = {name for (name,) in cursor.fetchall() if isinstance(name, str)}
    missing = sorted(set(names) - present)
    entries.append(
        DependencyEntry("migration.0003_relations", "UP" if not missing else "DEGRADED")
    )
    refs["migration.0003_relations"] = {
        "expected": len(names),
        "present": len(present & set(names)),
        "missing": missing,
    }
    if missing:
        reasons.append("DEPENDENCY_DEGRADED:migration.0003_relations")
    entries.append(DependencyEntry("a.migration_head", "NOT_CHECKED"))
    reasons.append("REQUIRED_CHECK_NOT_RUN:a.migration_head")
    head = observe_migration_head(wired.migration_head)
    if head is not None:
        refs["a.migration_head.last_admitted"] = head
    entries.append(DependencyEntry("c.claim_cycle", "NOT_CHECKED"))
    reasons.append("REQUIRED_CHECK_NOT_RUN:c.claim_cycle")
    entries.append(DependencyEntry("customer_network", "NOT_CHECKED"))
    return Snapshot(switch, tuple(entries), tuple(reasons), refs)


def with_identity(
    snap: Snapshot, probe: IdentityProbe | None, tenant_id: str, principal_id: str
) -> Snapshot:
    """Replace the NOT_CHECKED identity entry with the injected D probe answer.

    Called only after the caller's permission is ALLOW. No probe keeps
    NOT_CHECKED; a probe failure or unknown answer is UNAVAILABLE.
    """

    if probe is None:
        return snap
    fallback = f"DEPENDENCY_UNAVAILABLE:{IDENTITY_ENTRY}"
    try:
        status, reason, ref = probe(tenant_id, principal_id)
    except Exception:  # noqa: BLE001 -- a probe failure is unavailable
        status, reason, ref = "UNAVAILABLE", fallback, {}
    if status not in _IDENTITY_STATES or not isinstance(ref, dict):
        status, reason, ref = "UNAVAILABLE", fallback, {}
    if status == "UP":
        reason = None
    elif not isinstance(reason, str) or not reason.endswith(":" + IDENTITY_ENTRY):
        reason = fallback
    entries = tuple(
        DependencyEntry(e.name, status) if e.name == IDENTITY_ENTRY else e
        for e in snap.entries
    )
    reasons: list[str] = []
    for item in snap.reasons:
        if item == IDENTITY_NOT_RUN:
            if reason is not None:
                reasons.append(reason)
        else:
            reasons.append(item)
    refs = dict(snap.refs)
    refs[IDENTITY_ENTRY] = dict(ref)
    return Snapshot(snap.switch, entries, tuple(reasons), refs)


# ---------------------------------------------------------------- results


@dataclass(frozen=True, slots=True)
class RuntimeObservation:
    code: str
    liveness: Liveness | None
    readiness: Readiness | None
    dependencies: DependencyStatus
    refs: dict[str, object]
    observed_from: str | None
    permission_source: str | None


@dataclass(frozen=True, slots=True)
class RuntimeDiagnostic:
    code: str
    tenant_id: str
    payload: bytes | None
    audit_ref: str | None
    session_id: None = None


def _refused(code: str) -> RuntimeObservation:
    return RuntimeObservation(
        code, None, None, DependencyStatus(code, ()), {}, None, None
    )


Connector = Callable[[str], "psycopg.Connection[tuple[object, ...]]"]


def _connect(url: str) -> psycopg.Connection[tuple[object, ...]]:
    prefix = "postgresql+psycopg://"
    if url.startswith(prefix):
        url = "postgresql://" + url[len(prefix) :]
    elif not url.startswith("postgresql://"):
        raise psycopg.OperationalError()
    return psycopg.connect(url, connect_timeout=5)


PermissionPort = Callable[[_Cursor, str, str, str], PermissionCheck]


class RuntimeObserver:
    """Opens one short transaction per call. Holds no rows between calls."""

    def __init__(
        self,
        url: str | None,
        connector: Connector | None = None,
        audit: AuditAppender | None = None,
        providers: Providers | None = None,
        permission: PermissionPort | None = None,
    ) -> None:
        self._url = url
        self._connect = connector or _connect
        self._audit = audit or PgDAuditAppender()
        self._providers = providers or Providers()
        self._permission: PermissionPort = permission or check_permission

    @property
    def wired(self) -> bool:
        return isinstance(self._url, str) and self._url.strip() != ""

    def observe(
        self, tenant_id: str, principal_id: str, action: str
    ) -> tuple[str, PermissionCheck | None, Snapshot | None]:
        if not self.wired:
            return "DEPENDENCY_UNAVAILABLE", None, None
        try:
            with self._connect(cast(str, self._url)) as conn, conn.transaction():
                cursor = conn.cursor()
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute(_ROLE_SQL)
                if not _restricted(cursor.fetchone()):
                    return "ROLE_NOT_RESTRICTED", None, None
                cursor.execute(_SET_TENANT, (tenant_id,))
                snap = read_snapshot(
                    cursor, tenant_id=tenant_id, providers=self._providers
                )
                if snap.switch == "UNAVAILABLE":
                    return "DEPENDENCY_UNAVAILABLE", None, snap
                if snap.switch == "DISABLED":
                    return "MODULE_DISABLED", None, None
                check = self._permission(cursor, tenant_id, principal_id, action)
                if check.code == "ALLOW":
                    snap = with_identity(
                        snap, self._providers.d_identity, tenant_id, principal_id
                    )
                return "OBSERVED", check, snap
        except psycopg.Error:
            return "DEPENDENCY_UNAVAILABLE", None, None

    def diagnose(
        self,
        tenant_id: str,
        principal_id: str,
        build: Callable[[Snapshot], bytes | None],
    ) -> tuple[str, bytes | None, str | None]:
        """Read, build redacted bytes, append the D audit row, then commit."""

        if not self.wired:
            return "DEPENDENCY_UNAVAILABLE", None, None
        try:
            conn = self._connect(cast(str, self._url))
        except psycopg.Error:
            return "DEPENDENCY_UNAVAILABLE", None, None
        with conn:
            try:
                with conn.transaction():
                    cursor = conn.cursor()
                    cursor.execute(_ROLE_SQL)
                    if not _restricted(cursor.fetchone()):
                        return "ROLE_NOT_RESTRICTED", None, None
                    cursor.execute(_SET_TENANT, (tenant_id,))
                    snap = read_snapshot(
                        cursor, tenant_id=tenant_id, providers=self._providers
                    )
                    if snap.switch == "UNAVAILABLE":
                        return "DEPENDENCY_UNAVAILABLE", None, None
                    if snap.switch == "DISABLED":
                        return "MODULE_DISABLED", None, None
                    check = self._permission(
                        cursor, tenant_id, principal_id, DIAGNOSTIC_ACTION
                    )
                    if check.code != "ALLOW":
                        return check.code, None, None
                    snap = with_identity(
                        snap, self._providers.d_identity, tenant_id, principal_id
                    )
                    payload = build(snap)
                    if payload is None:
                        return "DIAGNOSTIC_UNSAFE", None, None
                    event = audit_event(
                        tenant_id,
                        principal_id,
                        canonical_digest(
                            {"tenant_id": tenant_id, "layer": "DIAGNOSTIC"}
                        ),
                        hashlib.sha256(payload).hexdigest(),
                    )
                    try:
                        audit_ref = self._audit.append(cursor, event)
                    except psycopg.Error as exc:
                        raise _AuditFailed() from exc
            except _AuditFailed:
                return "AUDIT_UNAVAILABLE", None, None
            except psycopg.Error:
                return "DEPENDENCY_UNAVAILABLE", None, None
        return "PACKAGE", payload, audit_ref


class _AuditFailed(Exception):
    pass


def product_observer() -> RuntimeObserver:
    """Product wiring: the in-process DEV access, or an unwired observer."""

    return RuntimeObserver(configured_url())


# ---------------------------------------------------------------- public API


def _context(
    trusted: TrustedContext | None, tenant_claim: object, scope_kind: object
) -> tuple[str | None, str | None]:
    if trusted is None:
        return None, "UNAUTHENTICATED"
    if not (
        isinstance(trusted.tenant_id, str)
        and _UUID.fullmatch(trusted.tenant_id)
        and isinstance(trusted.caller_id, str)
        and _UUID.fullmatch(trusted.caller_id)
    ):
        return None, "UNAUTHENTICATED"
    if tenant_claim is None:
        tenant = trusted.tenant_id
    elif isinstance(tenant_claim, str) and tenant_claim.strip() != "":
        if tenant_claim != trusted.tenant_id:
            return None, "TENANT_FORBIDDEN"
        tenant = tenant_claim
    else:
        return None, "VALIDATION_FAILED"
    if scope_kind == "PLATFORM":
        # No D platform-scope verifier is wired; a caller bool cannot stand in.
        return None, "PERMISSION_DENIED"
    if scope_kind != "ENTERPRISE":
        return None, "VALIDATION_FAILED"
    return tenant, None


def observe_runtime(
    trusted: TrustedContext | None,
    *,
    tenant_claim: object,
    scope_kind: object,
    checked_at: object,
    observer: RuntimeObserver | None = None,
) -> RuntimeObservation:
    """Liveness is this call returning; readiness comes only from real reads."""

    tenant, code = _context(trusted, tenant_claim, scope_kind)
    if code is not None or tenant is None or trusted is None:
        return _refused(code or "UNAUTHENTICATED")
    clock = _clock(checked_at)
    if clock is None:
        return _refused("VALIDATION_FAILED")
    live = Liveness("LIVENESS", True, clock, False)
    source = observer or product_observer()
    outcome, check, snap = source.observe(tenant, trusted.caller_id, TELEMETRY_ACTION)
    if outcome == "DEPENDENCY_UNAVAILABLE":
        reason = "DEPENDENCY_UNAVAILABLE"
        if snap is not None:
            reason = "DEPENDENCY_UNAVAILABLE:g.module_switch.F"
        return RuntimeObservation(
            "DEPENDENCY_UNAVAILABLE",
            live,
            Readiness("DEPENDENCY_UNAVAILABLE", False, (reason,), False),
            DependencyStatus("DEPENDENCY_UNAVAILABLE", ()),
            {},
            None,
            None,
        )
    if outcome != "OBSERVED" or check is None or snap is None:
        return _refused(outcome)
    if check.code != "ALLOW":
        return _refused(check.code)
    ready = snap.reasons == ()
    readiness = Readiness("READINESS", ready, snap.reasons, False)
    return RuntimeObservation(
        "OBSERVATION",
        live,
        readiness,
        DependencyStatus("DEPENDENCIES", snap.entries),
        snap.refs,
        OBSERVED_FROM,
        check.source,
    )


def _diagnostic_bytes(
    tenant: str, snap: Snapshot, detail: str | None, clock: str
) -> bytes:
    body = {
        "tenant_id": tenant,
        "checked_at": clock,
        "observed_from": OBSERVED_FROM,
        "module_switch": snap.switch,
        "entries": [[e.name, e.status] for e in snap.entries],
        "reasons": list(snap.reasons),
        "refs": snap.refs,
        "detail_redacted": detail,
    }
    return json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")


def diagnose_runtime(
    trusted: TrustedContext | None,
    *,
    tenant_claim: object,
    scope_kind: object,
    detail: object,
    redaction_proven: object,
    checked_at: object,
    observer: RuntimeObserver | None = None,
) -> RuntimeDiagnostic:
    """Permission-gated, redacted, audited. A refusal carries no bytes."""

    tenant, code = _context(trusted, tenant_claim, scope_kind)
    if code is not None or tenant is None or trusted is None:
        return RuntimeDiagnostic(code or "UNAUTHENTICATED", "", None, None)
    clock = _clock(checked_at)
    if clock is None:
        return RuntimeDiagnostic("VALIDATION_FAILED", "", None, None)
    if detail is not None and (
        not isinstance(detail, str) or _unsafe(detail, redaction_proven)
    ):
        return RuntimeDiagnostic("DIAGNOSTIC_UNSAFE", "", None, None)
    text = detail if isinstance(detail, str) else None

    def build(snap: Snapshot) -> bytes | None:
        payload = _diagnostic_bytes(tenant, snap, text, clock)
        if _unsafe(payload.decode("utf-8"), True):
            return None
        return payload

    source = observer or product_observer()
    outcome, payload, audit_ref = source.diagnose(tenant, trusted.caller_id, build)
    if outcome != "PACKAGE":
        return RuntimeDiagnostic(outcome, "", None, None)
    return RuntimeDiagnostic("PACKAGE", tenant, payload, audit_ref)
