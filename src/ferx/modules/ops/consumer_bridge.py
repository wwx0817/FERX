"""F consumer bridge to the verified G 11a7b923 / D 0ef4fc88 / COMMON 9b9c042c ports.

Inputs are the coordinator-verified read-only peer packages (20:30 notice).
F imports no G/D/COMMON code; every port is injected structurally.

* ``GModuleState`` / ``GConfigurationVersion``: the F switch and F
  configuration come from G ``module_state()`` / ``read()``, never from
  ``g_module_states`` / ``g_configurations``. Only an exact current,
  same-tenant answer with ``runtime_authorization=False`` counts.
* ``f_module_definition``: the F-owned G ``ModuleDefinition`` a composition
  root passes to G ``ConsumerCatalog(modules=...)`` (G registers only L/E).
* ``FRuntimeResolver``: F's owner-side D ``ConsumerResourcePort`` for
  ``ops.runtime/<tenant uuid4>``.
* ``observe_migration_head``: projection of COMMON
  ``MigrationObservationPort.read()`` (last coordinator-verified head). It is
  never a live query and never makes ``a.migration_head`` UP.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable

F_MODULE = "F"
F_CONFIG_KEYS = ("ops.signals",)
F_CONTRACT = "0.1.0-proposed"
F_RESOURCE_PREFIX = "ops.runtime/"
F_OBJECT_TYPE = "ops.runtime"
MIGRATION_KIND = "COORDINATOR_VERIFIED_ADMISSION"
MIGRATION_UNAVAILABLE = "MIGRATION_OBSERVATION_UNAVAILABLE"
_UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_HEAD = re.compile(r"^[0-9]{4}_[a-z][a-z0-9_]{0,57}$")


def _uuid4(value: object) -> str | None:
    text = str(value) if isinstance(value, uuid.UUID) else value
    return text if type(text) is str and _UUID4.fullmatch(text) else None


def f_module_definition() -> dict[str, object]:
    """F-owned G registry entry (proposal; G registers it only via a root)."""

    return {
        "module_id": F_MODULE,
        "manifest_version": "0.1.0",
        "contract_version": F_CONTRACT,
        "capability_state": "CONTRACT_ONLY",
        "dependencies": ("D", "G", "L"),
        "configuration_keys": F_CONFIG_KEYS,
        "graph_confirmed": False,
        "environment": "DEV",
    }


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
            result: object = method(module_id)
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
    """Exact current G configuration metadata (no values) for one tenant."""

    def __init__(self, bound: object | None, bound_tenant_id: str) -> None:
        self._bound = bound
        self._tenant = _uuid4(bound_tenant_id)

    def _result(self, tenant_id: str, module_id: str, key: str) -> object | None:
        method = getattr(self._bound, "read", None)
        if self._tenant is None or tenant_id != self._tenant or not callable(method):
            return None
        try:
            result: object = method(module_id, key)
        except Exception:  # noqa: BLE001
            return None
        return result

    def missing(self, tenant_id: str, module_id: str, config_key: str) -> bool:
        result = self._result(tenant_id, module_id, config_key)
        return getattr(result, "code", None) == "CONFIG_MISSING"

    def current(
        self, tenant_id: str, module_id: str, config_key: str
    ) -> dict[str, object] | None:
        result = self._result(tenant_id, module_id, config_key)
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
            "config_key": config_key,
            "configuration_revision": data["configuration_revision"],
            "version_id": data.get("version_id"),
            "schema_version": data.get("schema_version"),
        }


# ---------------------------------------------------------------- D resource


class FRuntimeResolver:
    """D ``ConsumerResourcePort`` for ``ops.runtime/<tenant uuid4>``."""

    def __init__(self, revision: Callable[[str], object]) -> None:
        self._revision = revision

    def resolve_reference(
        self, tenant_id: object, context: object, resource_ref: str
    ) -> dict[str, object] | None:
        del context
        tenant = _uuid4(tenant_id)
        if (
            tenant is None
            or type(resource_ref) is not str
            or resource_ref != F_RESOURCE_PREFIX + tenant
        ):
            return None
        try:
            revision = self._revision(tenant)
        except Exception:  # noqa: BLE001
            return None
        if type(revision) is not int or revision < 1:
            return None
        return {
            "resource_ref": resource_ref,
            "resource": {"object_type": F_OBJECT_TYPE, "object_id": tenant},
            "resource_revision": revision,
        }

    def resolve(self, tenant_id: object, reference: object) -> dict[str, object] | None:
        """D policy-source owner answer for ``ops.runtime`` / tenant UUID."""

        tenant = _uuid4(tenant_id)
        if isinstance(reference, dict):
            kind, ident = reference.get("object_type"), reference.get("object_id")
        else:
            kind = getattr(reference, "object_type", None)
            ident = getattr(reference, "object_id", None)
        if tenant is None or kind != F_OBJECT_TYPE or _uuid4(ident) != tenant:
            return None
        binding = self.resolve_reference(tenant, None, F_RESOURCE_PREFIX + tenant)
        if binding is None:
            return None
        return {
            "resource_ref": {"object_type": F_OBJECT_TYPE, "object_id": tenant},
            "owner_tenant_id": tenant,
            "owner_department_id": None,
            "resource_revision": binding["resource_revision"],
            "visible": True,
            "visible_fields": ("runtime_status",),
        }


# ---------------------------------------------------------------- COMMON head


def observe_migration_head(port: object | None) -> dict[str, object] | None:
    """Last coordinator-verified head from COMMON, or None when not wired.

    Any failure or inexact observation is ``{"unavailable": ...}``. A success
    is evidence of the last admission, not a live head: F still reports
    ``a.migration_head`` NOT_CHECKED.
    """

    method = getattr(port, "read", None)
    if port is None:
        return None
    if not callable(method):
        return {"unavailable": MIGRATION_UNAVAILABLE}
    try:
        found: object = method()
    except Exception:  # noqa: BLE001 -- COMMON sanitizes every failure
        return {"unavailable": MIGRATION_UNAVAILABLE}
    head = getattr(found, "version_num", None)
    age = getattr(found, "evidence_age_seconds", None)
    digest = getattr(found, "evidence_sha256", None)
    if (
        getattr(found, "observation_kind", None) != MIGRATION_KIND
        or getattr(found, "live_database_query", True) is not False
        or getattr(found, "runtime_authorization", True) is not False
        or type(head) is not str
        or not _HEAD.fullmatch(head)
        or type(age) is not int
        or age < 0
        or type(digest) is not str
    ):
        return {"unavailable": MIGRATION_UNAVAILABLE}
    return {
        "observation_kind": MIGRATION_KIND,
        "last_admitted_version_num": head,
        "verified_at_utc": getattr(found, "verified_at_utc", None),
        "evidence_age_seconds": age,
        "evidence_sha256": digest,
        "live_database_query": False,
    }
