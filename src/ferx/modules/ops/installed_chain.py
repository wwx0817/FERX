"""Read-only presence of the admitted D and G relations.

A missing relation stays unavailable. This module does not write, grant, or
claim business readiness. The customer network is not measured.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Self, cast

import psycopg

from ferx.modules.ops.service import DependencyEntry, DependencyStatus

RELATIONS = (
    "d_audit_events",
    "d_change_records",
    "d_grants",
    "d_principal_roles",
    "d_principals",
    "d_roles",
    "d_security_requests",
    "g_activation_history",
    "g_configurations",
    "g_module_states",
    "g_requests",
    "g_versions",
)

_RELATION_SQL = """
SELECT c.relname
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind = 'r'
  AND c.relname = ANY(%s)
"""

_ROLE_SQL = """
SELECT r.rolsuper,
       r.rolbypassrls,
       r.rolcreatedb,
       r.rolcreaterole,
       pg_catalog.has_schema_privilege(current_user, 'public', 'CREATE'),
       pg_catalog.has_database_privilege(current_user, current_database(), 'TEMP'),
       pg_catalog.has_database_privilege(current_user, current_database(), 'CREATE')
FROM pg_catalog.pg_roles AS r
WHERE r.rolname = current_user
"""

_AUDIT_SQL = """
SELECT pg_catalog.has_table_privilege(
    current_user, 'public.d_audit_events', 'SELECT'
)
"""


class _Cursor(Protocol):
    def execute(self, query: str, params: object = None) -> object: ...

    def fetchall(self) -> list[tuple[object, ...]]: ...

    def fetchone(self) -> tuple[object, ...] | None: ...


class _Connection(Protocol):
    def cursor(self) -> _Cursor: ...

    def __enter__(self) -> Self: ...

    def __exit__(self, *args: object) -> None: ...


class _Opener(Protocol):
    def __call__(self, url: str) -> _Connection: ...


@dataclass(frozen=True, slots=True)
class InstalledChain:
    """Presence only. business_ready stays false. wrote stays false."""

    code: str
    entries: tuple[DependencyEntry, ...]
    audit_select: bool | None
    business_ready: bool = False
    wrote: bool = False


_ACCESS_KEYS = {
    "schema",
    "owner_seat",
    "owner_epoch",
    "environment",
    "database",
    "runtime_role",
    "migration_head",
    "database_url",
    "ddl_and_owner_access",
    "not_for_cloud_or_git",
}


def _url_from_access_file(path: str | None) -> str | None:
    """Return the URL to the connector only. Reject any other file shape."""

    if not isinstance(path, str) or path.strip() == "":
        return None
    file = Path(path)
    try:
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 65536:
            return None
        data = json.loads(file.read_text())
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or set(data) != _ACCESS_KEYS:
        return None
    url = data.get("database_url")
    if (
        data.get("schema") != "FERX-LOCAL-DEDICATED-DEV-RUNTIME-ACCESS-v1"
        or data.get("environment") != "SYNTHETIC_DEV_ONLY"
        or data.get("ddl_and_owner_access") is not False
        or data.get("not_for_cloud_or_git") is not True
        or not isinstance(url, str)
        or url.strip() == ""
        or url != url.strip()
        or any(mark in url for mark in ("?", "#", " "))
    ):
        return None
    return url


def configured_url() -> str | None:
    """Return the process URL. An empty value does not open a connection.

    A process variable wins. Otherwise the dedicated access file is the only
    other source. Its text never becomes part of the chain result.
    """

    for name in ("FERX_RUNTIME_DATABASE_URL", "FERX_DATABASE_URL"):
        value = os.environ.get(name)
        if isinstance(value, str) and value.strip() != "":
            return value
    return _url_from_access_file(os.environ.get("FERX_DEV_RUNTIME_ACCESS"))


def _unavailable() -> InstalledChain:
    return InstalledChain("DEPENDENCY_UNAVAILABLE", (), None)


def _restricted(row: tuple[object, ...] | None) -> bool:
    if row is None or len(row) != 7:
        return False
    return all(flag is False for flag in row)


def _default_connector(url: str) -> _Connection:
    prefix = "postgresql+psycopg://"
    if url.startswith(prefix):
        url = "postgresql://" + url[len(prefix) :]
    elif not url.startswith("postgresql://"):
        raise psycopg.OperationalError()
    return cast(_Connection, psycopg.connect(url, connect_timeout=5))


def read_installed_chain(
    url: str | None, connector: _Opener | None = None
) -> InstalledChain:
    """Name each admitted relation as present or absent. Do not change rows."""

    if not isinstance(url, str) or url.strip() == "":
        return _unavailable()
    opener = connector or _default_connector
    try:
        with opener(url) as connection:
            cursor = connection.cursor()
            cursor.execute(_ROLE_SQL)
            if not _restricted(cursor.fetchone()):
                return InstalledChain("ROLE_NOT_RESTRICTED", (), None)
            cursor.execute(_RELATION_SQL, (list(RELATIONS),))
            present = {
                name
                for (name,) in cursor.fetchall()
                if isinstance(name, str) and name in RELATIONS
            }
            audit_select = None
            if "d_audit_events" in present:
                cursor.execute(_AUDIT_SQL)
                audit_row = cursor.fetchone()
                audit_select = bool(audit_row and audit_row[0] is True)
    except psycopg.Error:
        return _unavailable()
    entries = tuple(
        DependencyEntry(name, "UP" if name in present else "UNAVAILABLE")
        for name in RELATIONS
    )
    return InstalledChain("CHAIN", entries, audit_select)


def as_dependency_status(chain: InstalledChain) -> DependencyStatus:
    """Publish the chain as dependency entries. Do not invent L table names.

    A role that is not restricted stays a refusal, with no healthy entries.
    The customer network is not measured. L tables are outside this 0002 list.
    """

    if chain.code != "CHAIN":
        return DependencyStatus(chain.code, ())
    entries = chain.entries + (DependencyEntry("customer_network", "NOT_CHECKED"),)
    return DependencyStatus("DEPENDENCIES", entries)


_TENANT = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


@dataclass(frozen=True, slots=True)
class ModuleSwitch:
    """G module F as observed. This does not make the process business-ready."""

    code: str
    available: bool
    module_enabled: bool | None
    wrote: bool = False


def _switch_unavailable() -> ModuleSwitch:
    return ModuleSwitch("DEPENDENCY_UNAVAILABLE", False, None)


def read_module_switch(
    url: str | None,
    tenant_id: str | None,
    connector: _Opener | None = None,
    *,
    g_module_state: Callable[[str, str], str | None] | None = None,
) -> ModuleSwitch:
    """Read one tenant's F switch from the G ``module_state()`` port only.

    No G port, no trusted tenant, an unregistered module or any G failure stay
    unavailable. F does not read ``g_module_states``; ``url``/``connector``
    are kept for signature compatibility and are not used.
    """

    del url, connector
    if (
        g_module_state is None
        or not isinstance(tenant_id, str)
        or _TENANT.fullmatch(tenant_id) is None
    ):
        return _switch_unavailable()
    try:
        state = g_module_state(tenant_id, "F")
    except Exception:  # noqa: BLE001 -- a G failure is never a switch
        return _switch_unavailable()
    if state == "ENABLED":
        return ModuleSwitch("ENABLED", True, True)
    if state == "DISABLED":
        return ModuleSwitch("DISABLED", True, False)
    return _switch_unavailable()
