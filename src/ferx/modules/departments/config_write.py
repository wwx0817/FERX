"""P1-J-M3-01 item 5 (J-04): one persistent agent-config write, fail closed.

``AgentConfigWriter.configure_agent(request, context)`` is J's single offline
write path for ``j_agent_configs``. In order: trusted context -> strict request
-> D identity -> G enabled -> L config -> same-tenant active role (uniform
``RESOURCE_NOT_VISIBLE``) -> D action ``j.agent.configure`` -> L current
profile revision (``LCurrentRevisionAdapter``; only ``CURRENT`` binds) -> D
current policy revision (server-side port, exact int >= 1). Then ONE caller
transaction: business row + J request/idempotency row + D audit event; before
commit L and D revisions are re-read and must be unchanged. Any failure ->
rollback, no commit, no receipt (audit and business row live or die
together; J keeps no second ledger).

Unit-of-work binding (J-M3-CONFIG-UOW-BINDING-05): before ANY ledger read or
write, the repository and the ledger must each declare, via ``write_unit()``,
the exact unit (for SQL: the one SQLAlchemy ``Session``) they stage into; the
two must be the identical object, expose callable ``commit``/``rollback``, and
carry no pre-existing pending/dirty/deleted state. The ``transaction`` factory
must then return that same object. Missing, different, malformed or pre-dirty
-> ``J_WRITE_UNIT_UNAVAILABLE`` with zero business/audit/request writes and
no rollback of a foreign unit. Having ``commit``/``rollback`` methods alone is
never accepted as proof of one transaction. On failure after staging the
bound unit is rolled back and must then hold no new/dirty/deleted state. Since
the unit was bound clean, everything staged in it at failure time is this
write's (business row incl. an updated persistent row, D audit row, J request
row); any residue is purged (new/deleted expunged, dirty expired). If rollback
itself fails or residue cannot be cleared, the outcome is not confirmable: the
unit is invalidated (``invalidate()``: its connection is discarded, so its
database transaction can never be committed later) and the caller gets
``J_WRITE_OUTCOME_UNKNOWN`` (J-M3-CONFIG-UOW-BINDING-05 rollback-failure family).
The writer owns the whole bound Session transaction; callers must not stage
unrelated work in it. In particular, connection-level/raw SQL work may not
appear in ORM ``new``/``dirty``/``deleted`` and its absence cannot be proved by
this offline guard. Such mixed ownership is unsupported; real DB behavior
remains NOT_RUN until the authorized PG window.
Replay of the same
(tenant, operation, key) with the same canonical digest returns the original
receipt without writing; a different digest is rejected.

Caller never supplies a revision, version, audit ref or permission flag.
Offline only: schema (composite keys, RLS, j_requests) is the COMMON-02
proposal; real PG/D audit/L assembly NOT_RUN.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Protocol

from ferx.modules.departments.l_revision import LRevisionRead, LRevisionStatus
from ferx.modules.departments.models import AgentProfileRecord, ConfigRequestRecord
from ferx.modules.departments.service import DepartmentsService
from ferx.modules.departments.types import (
    ErrorCode,
    ServiceError,
    TrustedContext,
)
from ferx.modules.departments.validation import (
    validate_tenant_match,
    validate_trusted_context,
)

OPERATION = "j.agent.configure"
_MODES = frozenset({"COPILOT_ASSIST", "SUPERVISED_EXECUTION", "READ_ONLY_SUMMARY"})
_MAX_CAPS = 32


class LRevisionPort(Protocol):
    def read_current(self, context: TrustedContext | None) -> LRevisionRead: ...

    def confirm_unchanged(
        self, context: TrustedContext | None, expected: LRevisionRead
    ) -> LRevisionRead: ...


class ConfigLedgerPort(Protocol):
    """J request ledger + D audit sink bound to the SAME caller transaction."""

    def write_unit(self) -> object: ...

    def get_request(self, tenant_id: str, operation: str, key: str) -> Any: ...

    def put_request(self, row: ConfigRequestRow) -> None: ...

    def append_audit(self, event: dict[str, Any]) -> str: ...


@dataclass(frozen=True)
class ConfigureAgentRequest:
    enterprise_id: str
    role_id: str
    config_id: str
    agent_name: str
    mode: str
    capabilities: tuple[str, ...]
    idempotency_key: str


@dataclass(frozen=True)
class ConfigRequestRow:
    tenant_id: str
    operation: str
    idempotency_key: str
    request_digest: str
    state: str
    audit_ref: str
    receipt: str

    @property
    def payload_digest(self) -> str:
        return self.request_digest


@dataclass(frozen=True)
class ConfigureAgentReceipt:
    tenant_id: str
    role_id: str
    config_id: str
    receipt: str
    audit_ref: str
    l_profile_id: str | None
    l_revision: int | None
    d_policy_revision: int | None
    replayed: bool  # replay: revisions None (not re-read; never 0/"" as a value)


def _bad(field: str) -> ServiceError:
    return ServiceError(
        code=ErrorCode.VALIDATION_FAILED, reason="INVALID_" + field.upper(), field=field
    )


def _ident(value: object, field: str, max_len: int = 64) -> str:
    if type(value) is not str or not 1 <= len(value) <= max_len or value.strip() != value:
        raise _bad(field)
    return value


def _unavailable(reason: str, dependency: str | None = None) -> ServiceError:
    return ServiceError(
        code=ErrorCode.DEPENDENCY_UNAVAILABLE, reason=reason, dependency=dependency
    )


def _unit_of(participant: object) -> object | None:
    probe = getattr(type(participant), "write_unit", None)
    if not callable(probe):
        return None
    try:
        unit: object = participant.write_unit()  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 -- undeclared unit is fail-closed
        return None
    return unit


def _same(a: object, b: object) -> bool:
    """Object identity, kept opaque so type narrowing never widens a unit."""
    return a is b


def _unit_ok(unit: object) -> bool:
    if unit is None:
        return False
    if not callable(getattr(unit, "commit", None)) or not callable(getattr(unit, "rollback", None)):
        return False
    for name in ("new", "dirty", "deleted"):
        state = getattr(unit, name, None)
        if state is None:
            continue
        try:
            if len(state) != 0:
                return False
        except Exception:  # noqa: BLE001 -- unreadable state is fail-closed
            return False
    return True


def _staged_count(unit: Any) -> int | None:
    total = 0
    for name in ("new", "dirty", "deleted"):
        state = getattr(unit, name, None)
        if state is None:
            continue
        try:
            total += len(state)
        except Exception:  # noqa: BLE001 -- unreadable state is not clean
            return None
    return total


def _purge_staged(unit: Any) -> None:
    """Drop every staged change; the unit was bound clean, so all are ours."""
    for name, action in (("new", "expunge"), ("deleted", "expunge"), ("dirty", "expire")):
        fn = getattr(unit, action, None)
        if not callable(fn):
            continue
        with suppress(Exception):
            objs = list(getattr(unit, name, None) or ())
            for obj in objs:
                with suppress(Exception):
                    fn(obj)


def _abort_unit(unit: Any) -> bool:
    """Roll back the bound unit. True only if rolled back AND left clean.

    Otherwise the unit is invalidated so nothing it staged or flushed can be
    committed later, and the caller must report an unknown outcome.
    """
    rolled = False
    with suppress(Exception):
        unit.rollback()
        rolled = True
    if rolled and _staged_count(unit) == 0:
        return True
    _purge_staged(unit)
    if rolled and _staged_count(unit) == 0:
        return True
    invalidate = getattr(unit, "invalidate", None)
    if callable(invalidate):
        with suppress(Exception):
            invalidate()
    return False


def request_digest(tenant_id: str, req: ConfigureAgentRequest) -> str:
    canon = json.dumps(
        [tenant_id, OPERATION, req.role_id, req.config_id, req.agent_name, req.mode,
         sorted(req.capabilities)],
        ensure_ascii=False, separators=(",", ":"),
    )
    return "j-req-sha256-" + hashlib.sha256(canon.encode("utf-8")).hexdigest()


def validate_configure_request(
    request: object, ctx: TrustedContext
) -> ConfigureAgentRequest:
    if type(request) is not ConfigureAgentRequest:
        raise _bad("request")
    if type(request.enterprise_id) is not str:
        raise _bad("enterprise_id")
    validate_tenant_match(request.enterprise_id, ctx)
    _ident(request.role_id, "role_id")
    _ident(request.config_id, "config_id")
    _ident(request.agent_name, "agent_name", 128)
    _ident(request.idempotency_key, "idempotency_key", 128)
    if type(request.mode) is not str or request.mode not in _MODES:
        raise _bad("mode")
    caps = request.capabilities
    if type(caps) is not tuple or len(caps) > _MAX_CAPS or len(set(caps)) != len(caps):
        raise _bad("capabilities")
    for c in caps:
        _ident(c, "capabilities")
    return request


class AgentConfigWriter:
    def __init__(
        self,
        *,
        gates: DepartmentsService,
        l_revision: LRevisionPort | None,
        d_policy_revision: Callable[[TrustedContext], object] | None,
        ledger: ConfigLedgerPort | None,
        transaction: Callable[[], Any] | None,
    ) -> None:
        self._gates = gates
        self._l = l_revision
        self._d_rev = d_policy_revision
        self._ledger = ledger
        self._tx = transaction

    def _read_d_revision(self, ctx: TrustedContext) -> int:
        if self._d_rev is None:
            raise _unavailable("D_POLICY_REVISION_UNAVAILABLE", "D")
        try:
            rev = self._d_rev(ctx)
        except Exception:  # noqa: BLE001 -- D failure is fail-closed
            raise _unavailable("D_POLICY_REVISION_UNAVAILABLE", "D") from None
        if type(rev) is not int or rev < 1:
            raise _unavailable("D_POLICY_REVISION_UNAVAILABLE", "D")
        return rev

    def _read_l(self, ctx: TrustedContext) -> LRevisionRead:
        if self._l is None:
            raise _unavailable("L_REVISION_UNAVAILABLE", "L")
        try:
            cur = self._l.read_current(ctx)
        except Exception:  # noqa: BLE001
            raise _unavailable("L_REVISION_UNAVAILABLE", "L") from None
        if type(cur) is not LRevisionRead:
            raise _unavailable("L_REVISION_UNAVAILABLE", "L")
        if cur.status is LRevisionStatus.DENIED:
            raise ServiceError(code=ErrorCode.PERMISSION_DENIED, reason="L_DENIED", dependency="L")
        if cur.status is LRevisionStatus.MODULE_DISABLED:
            raise ServiceError(code=ErrorCode.MODULE_DISABLED, reason="L_DISABLED", dependency="L")
        if cur.status is LRevisionStatus.NO_PROFILE:
            raise ServiceError(code=ErrorCode.CONFIG_MISSING, reason="L_NO_PROFILE", dependency="L")
        if (
            cur.status is not LRevisionStatus.CURRENT
            or type(cur.profile_id) is not str
            or type(cur.revision) is not int
            or cur.revision < 1
        ):
            raise _unavailable("L_REVISION_UNAVAILABLE", "L")
        return cur

    def configure_agent(
        self, request: ConfigureAgentRequest, context: TrustedContext | None
    ) -> ConfigureAgentReceipt:
        ctx = validate_trusted_context(context)
        req = validate_configure_request(request, ctx)
        tenant = ctx.tenant_id
        g = self._gates
        g._check_d_identity(ctx)
        g._check_g_module()
        g._check_l_config(tenant)
        repo = g._ensure_repository()
        try:
            role = repo.get_role(tenant, req.role_id)
            visible = (
                role is not None
                and role.tenant_id == tenant
                and role.role_id == req.role_id
                and role.is_active is True
            )
        except Exception:  # noqa: BLE001
            raise _unavailable("J_STORAGE_UNAVAILABLE") from None
        if not visible:
            raise ServiceError(code=ErrorCode.RESOURCE_NOT_VISIBLE, reason=None)
        g._check_d_authorization(ctx, OPERATION, req.role_id)
        if self._ledger is None or self._tx is None:
            raise _unavailable("J_WRITE_UNIT_UNAVAILABLE")
        unit = _unit_of(repo)
        if not _unit_ok(unit) or not _same(_unit_of(self._ledger), unit):
            raise _unavailable("J_WRITE_UNIT_UNAVAILABLE")
        digest = request_digest(tenant, req)

        try:
            prior = self._ledger.get_request(tenant, OPERATION, req.idempotency_key)
        except Exception:  # noqa: BLE001
            raise _unavailable("J_STORAGE_UNAVAILABLE") from None
        if prior is not None:
            if (
                type(prior) not in (ConfigRequestRow, ConfigRequestRecord)
                or prior.tenant_id != tenant
                or prior.state != "COMMITTED"
                or not prior.audit_ref
                or not prior.receipt
            ):
                raise _unavailable("J_REQUEST_STATE_UNKNOWN")
            if prior.request_digest != digest:
                raise ServiceError(
                    code=ErrorCode.VALIDATION_FAILED,
                    reason="IDEMPOTENCY_KEY_REUSED",
                    field="idempotency_key",
                )
            return ConfigureAgentReceipt(
                tenant_id=tenant, role_id=req.role_id, config_id=req.config_id,
                receipt=prior.receipt, audit_ref=prior.audit_ref,
                l_profile_id=None, l_revision=None, d_policy_revision=None, replayed=True,
            )

        l_cur = self._read_l(ctx)
        d_rev = self._read_d_revision(ctx)
        assert l_cur.profile_id is not None and l_cur.revision is not None
        source = f"L:{l_cur.profile_id}@{l_cur.revision};D@{d_rev}"
        if len(source) > 64:
            raise _unavailable("J_SOURCE_VERSION_TOO_LONG")
        record = AgentProfileRecord(
            config_id=req.config_id, tenant_id=tenant, role_id=req.role_id,
            agent_name=req.agent_name, mode=req.mode,
            capabilities_json=json.dumps(sorted(req.capabilities), ensure_ascii=False),
            config_source_version=source, mode_selection_rule="J_CONFIGURE_V1",
            is_simulated=True,
            revision=1,
            l_profile_id=l_cur.profile_id,
            l_revision=l_cur.revision,
            d_policy_revision=d_rev,
        )
        receipt = "j-rcpt-" + digest[-32:]
        try:
            tx: Any = self._tx()
        except Exception:  # noqa: BLE001
            raise _unavailable("J_WRITE_UNIT_UNAVAILABLE") from None
        if (
            not _same(tx, unit)
            or not _same(_unit_of(repo), unit)
            or not _same(_unit_of(self._ledger), unit)
            or not _unit_ok(tx)
        ):
            # Not our unit: write nothing, and never roll back a foreign one.
            raise _unavailable("J_WRITE_UNIT_UNAVAILABLE")
        committed = False
        try:
            repo.save_agent_profile(record)
            audit_ref = self._ledger.append_audit({
                "tenant_id": tenant, "actor": ctx.principal_id, "action": OPERATION,
                "resource": req.role_id, "request_digest": digest,
                "l_profile_id": l_cur.profile_id, "l_revision": l_cur.revision,
                "d_policy_revision": d_rev, "result": "COMMITTED",
            })
            if type(audit_ref) is not str or not audit_ref:
                raise _unavailable("D_AUDIT_UNAVAILABLE", "D")
            self._ledger.put_request(ConfigRequestRow(
                tenant_id=tenant, operation=OPERATION, idempotency_key=req.idempotency_key,
                request_digest=digest, state="COMMITTED", audit_ref=audit_ref, receipt=receipt,
            ))
            # Revisions and authority must still hold right before commit.
            again = self._l.confirm_unchanged(ctx, l_cur) if self._l else None
            if type(again) is not LRevisionRead or again.status is not LRevisionStatus.CURRENT:
                raise _unavailable("L_REVISION_DRIFT", "L")
            if self._read_d_revision(ctx) != d_rev:
                raise _unavailable("D_POLICY_REVISION_DRIFT", "D")
            g._check_d_authorization(ctx, OPERATION, req.role_id)
            tx.commit()
            committed = True
        except ServiceError:
            raise
        except Exception:  # noqa: BLE001 -- any write failure -> rollback, generic
            raise _unavailable("J_STORAGE_UNAVAILABLE") from None
        finally:
            if not committed and not _abort_unit(tx):
                # Rollback unconfirmed: unit invalidated, outcome not provable.
                raise _unavailable("J_WRITE_OUTCOME_UNKNOWN") from None
        return ConfigureAgentReceipt(
            tenant_id=tenant, role_id=req.role_id, config_id=req.config_id,
            receipt=receipt, audit_ref=audit_ref, l_profile_id=l_cur.profile_id,
            l_revision=l_cur.revision, d_policy_revision=d_rev, replayed=False,
        )
