"""Read the submitted L profile tables. This module never runs DDL.

A missing relation is not an empty profile. SIMULATED_COMMIT is not inserted.
OPEN-L-COMMIT stays open, so a stored row is not reported as publish success.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol, cast

import psycopg

from ferx.modules.instances.service import (
    MODULES,
    KeyRecord,
    ProfileView,
    Route,
    StoredProfile,
    TermExample,
)

L_RELATIONS: tuple[str, ...] = (
    "l_instance_profile",
    "l_instance_profile_revision",
    "l_instance_route",
    "l_instance_term_example",
    "l_publish_request",
)
_ROLE_SQL = (
    "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
    "FROM pg_catalog.pg_roles WHERE rolname = current_user"
)
_CREATE_SQL = "SELECT has_schema_privilege(current_user, 'public', 'CREATE')"
_RELATION_SQL = "SELECT to_regclass(%s) IS NOT NULL"
_TENANT_SET = "SELECT pg_catalog.set_config('ferx.tenant_id', %s, true)"
_TIMEOUT_SET = "SELECT set_config('statement_timeout', '5s', true)"
_TENANT_READ = "SELECT current_setting('ferx.tenant_id', true)"
_POINTER_SQL = (
    "SELECT profile_id::text, revision, canonical_sha256 "
    "FROM public.l_instance_profile WHERE tenant_id = %s"
)
_REVISION_SQL = (
    "SELECT deployment_class, data_origin, display_name, mode, "
    "module_a, module_b, module_c, module_d, module_e, module_f, "
    "module_g, module_h, module_i, module_j, module_k, module_l, "
    "effective_enablement, payload_hash, canonical_sha256 "
    "FROM public.l_instance_profile_revision "
    "WHERE tenant_id = %s AND profile_id = %s AND revision = %s"
)
_ROUTE_SQL = (
    "SELECT route_id, subject_kind, principal_ref, post_ref, status "
    "FROM public.l_instance_route "
    "WHERE tenant_id = %s AND profile_id = %s AND revision = %s "
    "ORDER BY route_id"
)
_TERM_SQL = (
    "SELECT term_id, source_label, example_text, confirmation, data_origin "
    "FROM public.l_instance_term_example "
    "WHERE tenant_id = %s AND profile_id = %s AND revision = %s "
    "ORDER BY term_id"
)
_KEY_SQL = (
    "SELECT state, payload_hash, profile_id::text, revision, canonical_sha256 "
    "FROM public.l_publish_request WHERE tenant_id = %s AND request_key = %s"
)
_ABSENCE_SQL = (
    "SELECT 1 FROM public.l_publish_request "
    "WHERE tenant_id = %s AND request_key = %s"
)
_TENANTS_SQL = "SELECT tenant_id FROM public.l_instance_profile ORDER BY tenant_id"
_G_SQL = (
    "SELECT state FROM public.g_module_states "
    "WHERE tenant_id = %s::uuid AND module_id = 'L'"
)
_D_SQL = (
    "SELECT 1 FROM public.d_principals "
    "WHERE tenant_id = %s::uuid AND principal_id = %s::uuid "
    "AND revoked IS FALSE"
)
_UNREADABLE = "L runtime store could not read"
_KEY_STATES = frozenset({"PENDING", "UNKNOWN", "COMMITTED"})


class StoreUnreadable(RuntimeError):
    """The product store did not answer. The message never includes a URL."""


class _Cursor(Protocol):
    def execute(self, query: str, params: Sequence[object] = ()) -> object: ...

    def fetchone(self) -> tuple[object, ...] | None: ...

    def fetchall(self) -> list[tuple[object, ...]]: ...

    def close(self) -> None: ...


class _Session(Protocol):
    def cursor(self) -> _Cursor: ...

    def transaction(self) -> _Bound: ...


class _Bound(Protocol):
    def __enter__(self) -> object: ...

    def __exit__(self, *args: object) -> bool | None: ...


class _Opener(Protocol):
    def __call__(self, url: str) -> _Bound: ...


@dataclass(frozen=True, slots=True)
class SchemaProbe:
    admitted: bool
    missing: tuple[str, ...]


def runtime_database_url() -> str | None:
    """Return the process URL. An empty value stays offline."""

    for name in ("FERX_RUNTIME_DATABASE_URL", "FERX_DATABASE_URL"):
        value = os.environ.get(name)
        if isinstance(value, str) and value.strip() != "":
            return value
    return None


def normalize_runtime_url(url: str) -> str:
    prefix = "postgresql+psycopg://"
    if url.startswith(prefix):
        return "postgresql://" + url[len(prefix) :]
    if url.startswith("postgresql://"):
        return url
    raise StoreUnreadable(_UNREADABLE)


@contextmanager
def _use(cursor: _Cursor) -> Iterator[_Cursor]:
    try:
        yield cursor
    finally:
        cursor.close()


def _one(cursor: _Cursor) -> tuple[object, ...]:
    row = cursor.fetchone()
    if not isinstance(row, tuple):
        raise StoreUnreadable(_UNREADABLE)
    return row


def _bools(row: tuple[object, ...], count: int) -> tuple[bool, ...]:
    if len(row) != count or any(type(item) is not bool for item in row):
        raise StoreUnreadable(_UNREADABLE)
    return tuple(item is True for item in row)


def _text(value: object) -> str:
    if not isinstance(value, str) or value.strip() == "" or "\x00" in value:
        raise StoreUnreadable(_UNREADABLE)
    return value


def _uuid_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _hash(value: object) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise StoreUnreadable(_UNREADABLE)
    if any(character not in "0123456789abcdef" for character in value):
        raise StoreUnreadable(_UNREADABLE)
    return value


def _selection(values: tuple[object, ...]) -> tuple[tuple[str, str], ...]:
    if len(values) != len(MODULES):
        raise StoreUnreadable(_UNREADABLE)
    pairs: list[tuple[str, str]] = []
    for name, value in zip(MODULES, values, strict=True):
        if value not in {"SELECTED", "NOT_SELECTED"}:
            raise StoreUnreadable(_UNREADABLE)
        pairs.append((name, str(value)))
    return tuple(pairs)


def probe_schema(connection: _Session) -> SchemaProbe:
    """Catalog read only. No CREATE, INSERT, or tenant business row."""

    with _use(connection.cursor()) as cursor:
        cursor.execute(_ROLE_SQL)
        role = _bools(_one(cursor), 4)
        cursor.execute(_CREATE_SQL)
        create = _bools(_one(cursor), 1)
        missing: list[str] = []
        for name in L_RELATIONS:
            cursor.execute(_RELATION_SQL, (f"public.{name}",))
            if _bools(_one(cursor), 1) != (True,):
                missing.append(name)
    role_ok = role == (False, False, False, False) and create == (False,)
    return SchemaProbe(role_ok and not missing, tuple(missing))


def _enter_tenant(cursor: _Cursor, tenant_id: str) -> None:
    _text(tenant_id)
    cursor.execute(_TENANT_SET, (tenant_id,))
    cursor.fetchone()
    cursor.execute(_TIMEOUT_SET)
    cursor.fetchone()
    cursor.execute(_TENANT_READ)
    if _one(cursor) != (tenant_id,):
        raise StoreUnreadable(_UNREADABLE)


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    return _text(value)


def _view_at(
    cursor: _Cursor, tenant_id: str, profile_id: str, revision: int
) -> ProfileView:
    cursor.execute(_REVISION_SQL, (tenant_id, profile_id, revision))
    row = _one(cursor)
    if len(row) != 19 or row[16] != "NOT_EVALUATED":
        raise StoreUnreadable(_UNREADABLE)
    if row[0] != "SYNTHETIC_DEV" or row[3] not in {
        "AGENT_PLACEHOLDER",
        "BOT_PLACEHOLDER",
    }:
        raise StoreUnreadable(_UNREADABLE)
    cursor.execute(_ROUTE_SQL, (tenant_id, profile_id, revision))
    routes: list[Route] = []
    for item in cursor.fetchall():
        if len(item) != 5 or not isinstance(item[0], str) or not isinstance(item[1], str):
            raise StoreUnreadable(_UNREADABLE)
        if not isinstance(item[4], str):
            raise StoreUnreadable(_UNREADABLE)
        routes.append(
            Route(
                item[0],
                item[1],
                _optional_text(item[2]),
                _optional_text(item[3]),
                item[4],
            )
        )
    cursor.execute(_TERM_SQL, (tenant_id, profile_id, revision))
    terms: list[TermExample] = []
    for item in cursor.fetchall():
        if len(item) != 5 or any(not isinstance(part, str) for part in item):
            raise StoreUnreadable(_UNREADABLE)
        terms.append(
            TermExample(
                cast(str, item[0]),
                cast(str, item[1]),
                cast(str, item[2]),
                cast(str, item[3]),
                cast(str, item[4]),
            )
        )
    return ProfileView(
        tenant_id,
        profile_id,
        revision,
        _text(row[0]),
        _text(row[1]),
        _text(row[2]),
        _text(row[3]),
        _selection(tuple(row[4:16])),
        tuple(routes),
        tuple(terms),
        "NOT_EVALUATED",
    )


def _blank(tenant_id: str) -> ProfileView:
    """Placeholder for PENDING/UNKNOWN only. Publish does not return it."""

    return ProfileView(
        tenant_id,
        "",
        0,
        "SYNTHETIC_DEV",
        "SYNTHETIC",
        "",
        "AGENT_PLACEHOLDER",
        tuple((name, "NOT_SELECTED") for name in MODULES),
        (),
        (),
        "NOT_EVALUATED",
    )


class RuntimeProfileRepository:
    """Fail closed until the proposed relations and restricted role are present."""

    def __init__(self, url: str, connector: _Opener | None = None) -> None:
        self._url = url
        self._connector: _Opener = connector or cast(_Opener, _default_connector)
        self._probe: SchemaProbe | None = None

    def _session(self) -> _Bound:
        try:
            return self._connector(self._url)
        except psycopg.Error:
            raise StoreUnreadable(_UNREADABLE) from None

    def probe(self) -> SchemaProbe:
        if self._probe is None:
            try:
                with self._session() as connection:
                    self._probe = probe_schema(_as_session(connection))
            except (psycopg.Error, StoreUnreadable):
                self._probe = SchemaProbe(False, L_RELATIONS)
        return self._probe

    def available(self) -> bool:
        return self.probe().admitted

    def load(self, tenant_id: str) -> StoredProfile | None:
        if not self.available():
            return None
        with self._session() as connection:
            stored = _load(connection, tenant_id)
        return stored

    def lookup_key(self, tenant_id: str, request_key: str) -> KeyRecord | None:
        if not self.available():
            return None
        _text(request_key)
        with self._session() as connection:
            return _lookup(connection, tenant_id, request_key)

    def absence_confirmed(self, tenant_id: str, request_key: str) -> bool:
        if not self.available():
            return False
        try:
            _text(request_key)
            with self._session() as connection:
                return _absent(connection, tenant_id, request_key)
        except (psycopg.Error, StoreUnreadable):
            return False

    def commit_simulated(
        self, tenant_id: str, stored: StoredProfile, record: KeyRecord
    ) -> bool:
        del tenant_id, stored, record
        return False

    def tenant_ids(self) -> tuple[str, ...]:
        if not self.available():
            return ()
        with self._session() as connection:
            return _tenants(connection)


def _as_session(connection: object) -> _Session:
    if not hasattr(connection, "cursor") or not hasattr(connection, "transaction"):
        raise StoreUnreadable(_UNREADABLE)
    return cast(_Session, connection)


def _load(connection: object, tenant_id: str) -> StoredProfile | None:
    session = _as_session(connection)
    with session.transaction(), _use(session.cursor()) as cursor:
        _enter_tenant(cursor, tenant_id)
        cursor.execute(_POINTER_SQL, (tenant_id,))
        row = cursor.fetchone()
        if row is None:
            return None
        if len(row) != 3 or type(row[1]) is not int:
            raise StoreUnreadable(_UNREADABLE)
        profile_id = _uuid_text(row[0])
        digest = _hash(row[2])
        if profile_id is None or row[1] < 1:
            raise StoreUnreadable(_UNREADABLE)
        view = _view_at(cursor, tenant_id, profile_id, row[1])
        return StoredProfile(view, digest, digest)


def _lookup(connection: object, tenant_id: str, request_key: str) -> KeyRecord | None:
    session = _as_session(connection)
    with session.transaction(), _use(session.cursor()) as cursor:
        _enter_tenant(cursor, tenant_id)
        cursor.execute(_KEY_SQL, (tenant_id, request_key))
        row = cursor.fetchone()
        if row is None:
            return None
        if len(row) != 5 or row[0] not in _KEY_STATES:
            raise StoreUnreadable(_UNREADABLE)
        payload = _hash(row[1])
        profile = _key_profile(cursor, tenant_id, row)
        canonical = payload if row[4] is None else _hash(row[4])
        return KeyRecord(request_key, payload, str(row[0]), canonical, profile, 0)


def _key_profile(
    cursor: _Cursor, tenant_id: str, row: tuple[object, ...]
) -> ProfileView:
    profile_id = None if row[2] is None else _uuid_text(row[2])
    revision = row[3]
    if profile_id is not None and type(revision) is int and revision >= 1:
        return _view_at(cursor, tenant_id, profile_id, revision)
    cursor.execute(_POINTER_SQL, (tenant_id,))
    current = cursor.fetchone()
    if current is not None:
        if len(current) != 3 or type(current[1]) is not int:
            raise StoreUnreadable(_UNREADABLE)
        found = _uuid_text(current[0])
        if found is None or current[1] < 1:
            raise StoreUnreadable(_UNREADABLE)
        _hash(current[2])
        return _view_at(cursor, tenant_id, found, current[1])
    if row[0] in {"PENDING", "UNKNOWN"}:
        return _blank(tenant_id)
    raise StoreUnreadable(_UNREADABLE)


def _absent(connection: object, tenant_id: str, request_key: str) -> bool:
    session = _as_session(connection)
    with session.transaction(), _use(session.cursor()) as cursor:
        _enter_tenant(cursor, tenant_id)
        cursor.execute(_ABSENCE_SQL, (tenant_id, request_key))
        return cursor.fetchone() is None


def _tenants(connection: object) -> tuple[str, ...]:
    session = _as_session(connection)
    with _use(session.cursor()) as cursor:
        cursor.execute(_TENANTS_SQL)
        found: list[str] = []
        for row in cursor.fetchall():
            if len(row) != 1 or not isinstance(row[0], str):
                raise StoreUnreadable(_UNREADABLE)
            found.append(row[0])
        return tuple(found)


def g_module_l_enabled(connection: object, tenant_id: str) -> bool | None:
    """Read installed g_module_states. Non-UUID tenants are not coerced."""

    if _uuid_text(tenant_id) is None:
        return None
    try:
        session = _as_session(connection)
        with session.transaction(), _use(session.cursor()) as cursor:
            _enter_tenant(cursor, tenant_id)
            cursor.execute(_G_SQL, (tenant_id,))
            row = cursor.fetchone()
    except (psycopg.Error, StoreUnreadable):
        return None
    if row == ("ENABLED",):
        return True
    if row == ("DISABLED",):
        return False
    return None


def d_principal_active(
    connection: object, tenant_id: str, principal_id: str
) -> bool | None:
    """Read installed d_principals. Synthetic text refs stay unanswered."""

    if _uuid_text(tenant_id) is None or _uuid_text(principal_id) is None:
        return None
    try:
        session = _as_session(connection)
        with session.transaction(), _use(session.cursor()) as cursor:
            _enter_tenant(cursor, tenant_id)
            cursor.execute(_D_SQL, (tenant_id, principal_id))
            row = cursor.fetchone()
    except (psycopg.Error, StoreUnreadable):
        return None
    if row is None:
        return False
    return row == (1,)


@contextmanager
def _default_connector(url: str) -> Iterator[_Session]:
    connection = psycopg.connect(normalize_runtime_url(url), connect_timeout=5)
    try:
        yield cast(_Session, connection)
    finally:
        connection.close()
