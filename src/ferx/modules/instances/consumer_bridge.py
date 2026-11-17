"""L consumer bridge to the verified D 0ef4fc88 / G 11a7b923 author ports.

Inputs (coordinator-verified read-only, 20:30 notice): D 0ef4fc88 ConsumerPorts
(``BoundConsumer.decide/append``), G 11a7b923 ``BoundConfigurationVersionPort``
(``read``/``module_state``). L imports no D/G code; everything here is
structural and injected by the composition root.

* ``DConsumerPermissionAdapterV2`` maps exactly one D ALLOW shape to an L
  ``PermissionDecision``. Under the admitted restricted DEV it requires
  ``runtime_authorization=True``, ``authorization_scope=RESTRICTED_DEV`` and
  ``authorized_task_id`` equal to the composing task; offline it requires
  ``False``/``NONE``/``None``. A local bool is never a D decision.
* ``LProfileResolver`` is L's owner-side D ``ConsumerResourcePort``.
* ``GModuleState`` / ``GConfigurationVersion`` replace direct reads of the G
  tables: the G answer must be an exact current same-tenant answer.
* ``GSwitchedRuntimePublishStore`` is the L store whose G module switch comes
  from G ``module_state()`` instead of ``public.g_module_states``. The pinned
  ``RuntimePublishStore`` bytes stay unchanged for COMMON's fixed composition.

The L COMMITTED request row (0004) is unchanged: NOT_RUN until 0004 installs.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from typing import Any

from ferx.modules.instances.runtime_publish import (
    _D_PRINCIPAL_SQL,
    COMMIT_MODEL_0003,
    PermissionDecision,
    RuntimePublishStore,
    _Cursor,
    _Refuse,
)
from ferx.modules.instances.runtime_store import _enter_tenant

D_DECISION_SOURCE = "SYNTHETIC_D_CURRENT_PERMISSION"
PROFILE_RESOURCE_PREFIX = "l.instance_profile:"
PROFILE_OBJECT_TYPE = "instance_profile"
PROFILE_NAMESPACE_REVISION = 1
# D r2 (b4e83246, self-verified 21:39) P1ConsumerVocabulary L field set.
L_PROFILE_FIELDS = (
    "tenant_id",
    "profile_id",
    "revision",
    "deployment_class",
    "data_origin",
    "display_name",
    "mode",
    "module_selection",
    "responsibility_routes",
    "term_examples",
)
G_MODULE_STATE_UNAVAILABLE = "G_MODULE_STATE_PORT_UNAVAILABLE"
G_STATES = frozenset({"ENABLED", "DISABLED", "UNREGISTERED"})
_SYMBOL = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")


def _uuid4(value: object) -> str | None:
    if type(value) is not str:
        value = str(value) if isinstance(value, uuid.UUID) else None
    if value is None:
        return None
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    return value if parsed.version == 4 and str(parsed) == value else None


# ---------------------------------------------------------------- D decision


class DConsumerPermissionAdapterV2:
    """L ``PermissionPort`` over D 0ef4 ``BoundConsumer.decide``."""

    def __init__(
        self,
        bound: object | None,
        requested_fields: tuple[str, ...],
        *,
        require_runtime: bool,
        expected_task_id: str | None,
    ) -> None:
        self._bound = bound
        self._fields = tuple(requested_fields)
        self._runtime = require_runtime is True
        self._task = expected_task_id

    def available(self) -> bool:
        return (
            callable(getattr(self._bound, "decide", None))
            and bool(self._fields)
            and all(type(f) is str and _SYMBOL.fullmatch(f) for f in self._fields)
            and (not self._runtime or bool(self._task))
        )

    def decide(
        self, tenant_id: str, principal_id: str, action: str, resource_ref: str
    ) -> PermissionDecision | None:
        tenant, principal = _uuid4(tenant_id), _uuid4(principal_id)
        if not self.available() or tenant is None or principal is None:
            return None
        method = getattr(self._bound, "decide", None)
        try:
            result = method(  # type: ignore[misc]
                action,
                resource_ref,
                list(self._fields),
                tenant_id=uuid.UUID(tenant),
                principal_id=uuid.UUID(principal),
            )
        except Exception:  # noqa: BLE001 -- a D failure is never an ALLOW
            return None

        def field(name: str) -> Any:
            return getattr(result, name, None)

        runtime = field("runtime_authorization")
        scope = field("authorization_scope")
        task = field("authorized_task_id")
        shape = (
            runtime is True and scope == "RESTRICTED_DEV" and task == self._task
            if self._runtime
            else runtime is False and scope == "NONE" and task is None
        )
        identity, policy = field("identity_revision"), field("policy_revision")
        allowed = field("allowed_fields")
        if (
            field("decision") != "ALLOW"
            or not shape
            or field("source") != D_DECISION_SOURCE
            or str(field("tenant_id") or "") != tenant
            or str(field("principal_id") or "") != principal
            or field("action") != action
            or field("resource_ref") != resource_ref
            or not isinstance(allowed, (tuple, list))
            or not set(self._fields) <= set(allowed)
            or type(identity) is not int
            or type(policy) is not int
        ):
            return None
        return PermissionDecision(
            "ALLOW",
            tenant,
            principal,
            action,
            identity,
            policy,
            D_DECISION_SOURCE,
        )


# ---------------------------------------------------------------- D resource


class LProfileResolver:
    """D ``ConsumerResourcePort`` for ``l.instance_profile:<tenant>``.

    Aligned to D r2 (b4e83246) P1ConsumerVocabulary: the permission object is
    the tenant's profile namespace (object_type ``instance_profile``,
    object_id = tenant UUID), resolved independently of a profile row, so
    first publish binds too. Its revision is the namespace metadata revision
    (1), not the draft/profile CAS revision. The L store is still probed so an
    unreadable store is no binding (D answers DENY/UNAVAILABLE, never ALLOW).
    """

    def __init__(self, current_reference: Callable[[str], object]) -> None:
        self._current = current_reference

    def resolve_reference(
        self, tenant_id: object, context: object, resource_ref: str
    ) -> dict[str, object] | None:
        del context
        tenant = _uuid4(tenant_id)
        if tenant is None or resource_ref != PROFILE_RESOURCE_PREFIX + tenant:
            return None
        try:
            current = self._current(tenant)
        except Exception:  # noqa: BLE001
            return None
        if current is not None and not (
            isinstance(current, dict) and type(current.get("values_revision")) is int
        ):
            return None
        revision = PROFILE_NAMESPACE_REVISION
        return {
            "resource_ref": resource_ref,
            "resource": {"object_type": PROFILE_OBJECT_TYPE, "object_id": tenant},
            "resource_revision": revision,
        }


# ---------------------------------------------------------------- G ports


class GModuleState:
    """``(tenant, module) -> ENABLED|DISABLED|UNREGISTERED|None`` over G 11a7.

    The G port is credential-bound; ``bound_tenant_id`` is the tenant of those
    credentials (set by the composition root). Any other tenant is None.
    """

    def __init__(self, bound: object | None, bound_tenant_id: str) -> None:
        self._bound = bound
        self._tenant = _uuid4(bound_tenant_id)

    def __call__(self, tenant_id: str, module_id: str) -> str | None:
        method = getattr(self._bound, "module_state", None)
        if self._tenant is None or tenant_id != self._tenant or not callable(method):
            return None
        try:
            result = method(module_id)
        except Exception:  # noqa: BLE001
            return None
        data = getattr(result, "data", None)
        if (
            not isinstance(data, dict)
            or getattr(result, "runtime_authorization", True) is not False
        ):
            return None
        if data.get("registration_state") == "UNREGISTERED":
            return "UNREGISTERED"
        state = data.get("state")
        return state if state in {"ENABLED", "DISABLED"} else None


class GConfigurationVersion:
    """Exact current G configuration metadata (no values) or None."""

    def __init__(self, bound: object | None) -> None:
        self._bound = bound

    def current(
        self, tenant_id: str, module_id: str, config_key: str
    ) -> dict[str, object] | None:
        method = getattr(self._bound, "read", None)
        if not callable(method):
            return None
        try:
            result = method(module_id, config_key)
        except Exception:  # noqa: BLE001
            return None
        data = getattr(result, "data", None)
        if (
            not isinstance(data, dict)
            or getattr(result, "runtime_authorization", True) is not False
            or data.get("tenant_id") != tenant_id
            or data.get("module_id") != module_id
            or data.get("config_key") != config_key
            or data.get("is_current") is not True
            or data.get("values_verified") is not False
            or type(data.get("configuration_revision")) is not int
        ):
            return None
        return {
            "configuration_revision": data["configuration_revision"],
            "version_id": data.get("version_id"),
            "schema_version": data.get("schema_version"),
            "reference": data.get("reference"),
            "module_state": data.get("module_state"),
        }


# ---------------------------------------------------------------- store


class GSwitchedRuntimePublishStore(RuntimePublishStore):
    """L store whose module switch is G ``module_state()``, not a table read."""

    def __init__(
        self,
        url: str,
        module_state: Callable[[str, str], str | None] | None,
        connector: Any = None,
        commit_model: str = COMMIT_MODEL_0003,
    ) -> None:
        super().__init__(url, connector=connector, commit_model=commit_model)
        self._module_state = module_state

    def _gates(  # type: ignore[override]
        self,
        cursor: _Cursor,
        tenant_id: str,
        principal_id: str,
        decision: PermissionDecision,
    ) -> None:
        _enter_tenant(cursor, tenant_id)
        state = None
        if self._module_state is not None:
            try:
                state = self._module_state(tenant_id, "L")
            except Exception:  # noqa: BLE001
                state = None
        if state not in G_STATES:
            raise _Refuse("DEPENDENCY_UNAVAILABLE", G_MODULE_STATE_UNAVAILABLE, False)
        if state == "UNREGISTERED":
            raise _Refuse("DEPENDENCY_UNAVAILABLE", "G_MODULE_STATE_MISSING", False)
        if state != "ENABLED":
            raise _Refuse("MODULE_DISABLED", "G_MODULE_L_DISABLED", False)
        cursor.execute(_D_PRINCIPAL_SQL, (tenant_id, principal_id))
        row = cursor.fetchone()
        if (
            row is None
            or row[2] is not False
            or row[0] != decision.identity_revision
            or row[1] != decision.policy_revision
        ):
            raise _Refuse("PERMISSION_DENIED", "D_PRINCIPAL_FENCE", False)
