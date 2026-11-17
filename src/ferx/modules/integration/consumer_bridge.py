"""E consumer bridge to the verified G 11a7b923 / D 0ef4fc88 / COMMON 9b9c042c ports.

Inputs are the coordinator-verified read-only peer packages (20:30 notice).
E imports no G/D/COMMON code; every port is injected structurally.

* ``GModuleState`` / ``GConfigurationVersion``: the E module switch and the
  connector configuration come from G ``module_state()`` / ``read()``, not
  from ``g_module_states`` / ``g_configurations``. Only an exact current,
  same-tenant answer with ``runtime_authorization=False`` counts.
* ``connector_schema`` / ``connector_schemas``: the E-owned exact connector
  inventory G's ``ConsumerCatalog(connector_schemas=...)`` registers
  (``E`` / ``connector.<uuid4>``, contract ``0.1.0-proposed``, ≤200).
* ``EConnectorResolver``: E's owner-side D ``ConsumerResourcePort`` for
  ``integration.connector/<uuid4>``; revision = G configuration revision.
* ``CommonAssetRevisionPort``: E ``AObjectRevisionPort`` over the COMMON
  ``BoundAssetReferences`` (A reference via COMMON). COMMON sanitizes every
  failure, so anything but an exact answer is ``A_DEPENDENCY_UNAVAILABLE``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable
from typing import Any

from ferx.modules.integration.a_objects import (
    A_OBJECT_PREFIX,
    A_OK,
    A_REF_INVALID,
    A_UNAVAILABLE,
    AObject,
    a_revision,
)

CONNECTOR_KEY_PREFIX = "connector."
CONNECTOR_SCHEMA_VERSION = "e.connector.m1-proposed"
CONNECTOR_CONTRACT = "0.1.0-proposed"
G_VALIDATOR = "g.schema.subset.v1-proposed"
CONNECTOR_RESOURCE_PREFIX = "integration.connector/"
CONNECTOR_OBJECT_TYPE = "integration.connector"
CONNECTOR_FIELD = "connector_record"
MAX_CONNECTORS = 200
_UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


def _uuid4(value: object) -> str | None:
    text = str(value) if isinstance(value, uuid.UUID) else value
    return text if type(text) is str and _UUID4.fullmatch(text) else None


# ---------------------------------------------------------------- G ports


class GModuleState:
    """``(tenant, module) -> ENABLED|DISABLED|UNREGISTERED|None`` over G 11a7."""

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
    """Exact current G configuration metadata (no values) or None.

    ``missing`` distinguishes G's explicit CONFIG_MISSING from an unavailable
    or inexact answer (both None for ``current``).
    """

    def __init__(
        self, bound: object | None, bound_tenant_id: str | None = None
    ) -> None:
        self._bound = bound
        self._tenant = None if bound_tenant_id is None else _uuid4(bound_tenant_id)
        self._pinned = bound_tenant_id is not None

    def _result(self, module_id: str, config_key: str) -> object | None:
        method = getattr(self._bound, "read", None)
        if not callable(method):
            return None
        try:
            result: object = method(module_id, config_key)
        except Exception:  # noqa: BLE001
            return None
        return result

    def missing(self, tenant_id: str, module_id: str, config_key: str) -> bool:
        if self._pinned and (self._tenant is None or tenant_id != self._tenant):
            return False
        result = self._result(module_id, config_key)
        return getattr(result, "code", None) == "CONFIG_MISSING"

    def current(
        self, tenant_id: str, module_id: str, config_key: str
    ) -> dict[str, object] | None:
        result = self._result(module_id, config_key)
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


# ---------------------------------------------------------------- catalog


def connector_config_key(connector_id: str) -> str:
    return CONNECTOR_KEY_PREFIX + connector_id


def connector_schema(connector_id: str) -> dict[str, object]:
    """E-owned G ``Schema`` for one registered connector.

    No credential/secret field: G 11a7 refuses any secret-classified name
    (``check_schema``), and E credentials stay D ``credential_ref`` only.
    """

    connector = _uuid4(connector_id)
    if connector is None:
        raise ValueError("exact UUIDv4 connector id required")
    fields = {
        "connector_id": {"type": "string", "minLength": 36, "maxLength": 36},
        "resource_type": {
            "type": "string",
            "maxLength": 32,
            "enum": ["synthetic.record"],
        },
        "data_origin": {"type": "string", "maxLength": 16, "enum": ["SYNTHETIC"]},
    }
    return {
        "module_id": "E",
        "config_key": connector_config_key(connector),
        "schema_version": CONNECTOR_SCHEMA_VERSION,
        "contract_version": CONNECTOR_CONTRACT,
        "validator_version": G_VALIDATOR,
        "document": {
            "type": "object",
            "properties": fields,
            "required": list(fields),
            "additionalProperties": False,
        },
        "nonsecret_fields": tuple(fields),
    }


def connector_schemas(
    connector_ids: Iterable[str],
) -> dict[uuid.UUID, dict[str, object]]:
    """Bounded exact inventory for G ``ConsumerCatalog(connector_schemas=...)``."""

    inventory: dict[uuid.UUID, dict[str, object]] = {}
    for connector_id in connector_ids:
        schema = connector_schema(connector_id)
        inventory[uuid.UUID(connector_id)] = schema
    if len(inventory) > MAX_CONNECTORS:
        raise ValueError("bounded exact connector inventory required")
    return inventory


# ---------------------------------------------------------------- D resource


class EConnectorResolver:
    """D ``ConsumerResourcePort`` for ``integration.connector/<uuid4>``."""

    def __init__(self, connector_revision: Callable[[str, str], object]) -> None:
        self._revision = connector_revision

    def resolve_reference(
        self, tenant_id: object, context: object, resource_ref: str
    ) -> dict[str, object] | None:
        del context
        tenant = _uuid4(tenant_id)
        if (
            tenant is None
            or type(resource_ref) is not str
            or not resource_ref.startswith(CONNECTOR_RESOURCE_PREFIX)
        ):
            return None
        connector = _uuid4(resource_ref[len(CONNECTOR_RESOURCE_PREFIX) :])
        if connector is None:
            return None
        try:
            revision = self._revision(tenant, connector)
        except Exception:  # noqa: BLE001
            return None
        if type(revision) is not int or revision < 1:
            return None
        return {
            "resource_ref": resource_ref,
            "resource": {"object_type": CONNECTOR_OBJECT_TYPE, "object_id": connector},
            "resource_revision": revision,
        }

    def resolve(self, tenant_id: object, reference: object) -> dict[str, object] | None:
        """D ``RepositoryPolicySource`` owner port (D c765): same connector
        binding as ``resolve_reference``, visible field ``connector_record``."""

        def part(name: str) -> object:
            if isinstance(reference, dict):
                return reference.get(name)
            return getattr(reference, name, None)

        tenant, connector = _uuid4(tenant_id), _uuid4(part("object_id"))
        if tenant is None or connector is None:
            return None
        if part("object_type") != CONNECTOR_OBJECT_TYPE:
            return None
        binding = self.resolve_reference(
            tenant, None, CONNECTOR_RESOURCE_PREFIX + connector
        )
        if binding is None:
            return None
        return {
            "resource_ref": {
                "object_type": CONNECTOR_OBJECT_TYPE,
                "object_id": connector,
            },
            "owner_tenant_id": tenant,
            "owner_department_id": None,
            "resource_revision": binding["resource_revision"],
            "visible": True,
            "visible_fields": (CONNECTOR_FIELD,),
        }


class DConsumerDecisionPort:
    """E permission port over D ``BoundConsumer.decide`` (D c765 vocabulary).

    ``(tenant, principal, action, connector) -> (decision, ref)`` with decision
    ALLOW / DENY / IDENTITY_INVALID, the shape ``runtime_pg.check_permission``
    returns. ALLOW needs the exact D answer: decision ALLOW, the same tenant,
    principal, action and ``integration.connector/<id>`` reference,
    ``connector_record`` among the allowed fields and, when required, current
    RESTRICTED_DEV runtime authorization for exactly ``expected_task_id``. A
    D failure or any mismatch is never an ALLOW.
    """

    def __init__(
        self,
        bound: object | None,
        *,
        require_runtime: bool,
        expected_task_id: str | None,
    ) -> None:
        self._bound = bound
        self._runtime = require_runtime is True
        self._task = expected_task_id

    def __call__(
        self, tenant_id: str, principal_id: str, action: str, connector_id: str
    ) -> tuple[str, str | None]:
        tenant, principal = _uuid4(tenant_id), _uuid4(principal_id)
        connector = _uuid4(connector_id)
        method = getattr(self._bound, "decide", None)
        if (
            tenant is None
            or principal is None
            or connector is None
            or not callable(method)
            or (self._runtime and not self._task)
        ):
            return "IDENTITY_INVALID", None
        ref = CONNECTOR_RESOURCE_PREFIX + connector
        try:
            result = method(
                action,
                ref,
                [CONNECTOR_FIELD],
                tenant_id=uuid.UUID(tenant),
                principal_id=uuid.UUID(principal),
            )
        except Exception:  # noqa: BLE001 -- a D failure is never an ALLOW
            return "IDENTITY_INVALID", None

        def field(name: str) -> Any:
            return getattr(result, name, None)

        decision = field("decision")
        if decision == "DENY":
            return "DENY", None
        if decision != "ALLOW":
            return "IDENTITY_INVALID", None
        runtime = field("runtime_authorization")
        shape = (
            runtime is True
            and field("authorization_scope") == "RESTRICTED_DEV"
            and field("authorized_task_id") == self._task
            if self._runtime
            else runtime is False and field("authorization_scope") == "NONE"
        )
        allowed = field("allowed_fields")
        revisions = (
            field("identity_revision"),
            field("policy_revision"),
            field("resource_revision"),
        )
        if (
            not shape
            or str(field("tenant_id") or "") != tenant
            or str(field("principal_id") or "") != principal
            or field("action") != action
            or field("resource_ref") != ref
            or not isinstance(allowed, (tuple, list))
            or CONNECTOR_FIELD not in allowed
            or any(type(r) is not int for r in revisions)
        ):
            return "IDENTITY_INVALID", None
        return "ALLOW", "d_decision:{}:{}:{}:{}".format(action, *revisions)


def g_connector_revision(
    configuration: GConfigurationVersion,
) -> Callable[[str, str], int | None]:
    def revision(tenant_id: str, connector_id: str) -> int | None:
        current = configuration.current(
            tenant_id, "E", connector_config_key(connector_id)
        )
        value = None if current is None else current.get("configuration_revision")
        return value if type(value) is int else None

    return revision


# ---------------------------------------------------------------- COMMON A ref


class CommonAssetRevisionPort:
    """E ``AObjectRevisionPort`` over COMMON ``BoundAssetReferences.resolve``."""

    def __init__(self, bound_assets: object | None) -> None:
        self._bound = bound_assets

    def available(self) -> bool:
        return callable(getattr(self._bound, "resolve", None))

    def resolve(self, tenant_id: str, principal_id: str, object_ref: str) -> AObject:
        del principal_id  # COMMON binds the principal from its D credentials
        if type(object_ref) is not str or not object_ref.startswith(A_OBJECT_PREFIX):
            return AObject(A_REF_INVALID)
        asset = _uuid4(object_ref[len(A_OBJECT_PREFIX) :])
        if asset is None:
            return AObject(A_REF_INVALID)
        tenant = _uuid4(tenant_id)
        method = getattr(self._bound, "resolve", None)
        if tenant is None or not callable(method):
            return AObject(A_UNAVAILABLE)
        try:
            found = method(asset, tenant_id=uuid.UUID(tenant))
        except Exception:  # noqa: BLE001 -- COMMON sanitizes every failure
            return AObject(A_UNAVAILABLE)
        revision = getattr(found, "revision", None)
        if (
            str(getattr(found, "tenant_id", "")) != tenant
            or str(getattr(found, "asset_id", "")) != asset
            or getattr(found, "runtime_authorization", True) is not False
            or type(revision) is not int
            or revision < 1
        ):
            return AObject(A_UNAVAILABLE)
        return AObject(A_OK, asset, a_revision(revision))
