"""L provider ports for consumers: current binding and immutable values (read-only).

Shapes mirror the Codex G fixed source 14598a69 (configuration.ports.ValuesPort,
configuration.types.ValuesRef / ValuesSnapshot) and are returned as plain
mappings. L imports no G or D code: the composition root (Codex/public scope)
injects this object into G and G validates the mapping with its own model.

Rules:
- One READ ONLY transaction per call, tenant GUC set, FORCE RLS applies.
- The context is used only to scope the tenant. L is not the authority for
  the caller; G must already hold its own D permit before calling read().
- A reference is honoured only when profile_id, revision and the stored
  canonical_sha256 all match; the stored body is re-hashed before use.
- current is True only when the L pointer names the same revision and digest.
- Nothing is written: no L row, no audit row, no C row.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import cast

import psycopg

from ferx.modules.instances.runtime_publish import (
    _BODY_SQL,
    _POINTER_SQL,
    canonical_digest,
    runtime_url_from_access,
)
from ferx.modules.instances.runtime_store import (
    StoreUnreadable,
    _enter_tenant,
    normalize_runtime_url,
)

L_VALUES_MODULE = "L"
L_VALUES_CONFIG_KEY = "instance.profile"
L_VALUES_SCHEMA_VERSION = "l.instance.profile.m1-proposed"
VALUES_SOURCE_KIND = "SYNTHETIC_L_IMMUTABLE_VALUES"

VALUES_INPUT_INVALID = "VALUES_INPUT_INVALID"
VALUES_SCOPE_MISMATCH = "VALUES_SCOPE_MISMATCH"
VALUES_NOT_FOUND = "VALUES_NOT_FOUND"
VALUES_DIGEST_MISMATCH = "VALUES_DIGEST_MISMATCH"
VALUES_STORE_UNAVAILABLE = "L_RUNTIME_STORE_UNAVAILABLE"

_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_READ_ONLY = "SET TRANSACTION READ ONLY"

Connector = Callable[[str], "psycopg.Connection[tuple[object, ...]]"]
PgCursor = psycopg.Cursor[tuple[object, ...]]


class LValuesRefused(Exception):
    """Fail-closed refusal. code is one of the VALUES_* constants."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _field(source: object, name: str) -> object:
    if isinstance(source, Mapping):
        return cast(Mapping[str, object], source).get(name)
    return getattr(source, name, None)


def _uuid(value: object) -> str:
    if isinstance(value, uuid.UUID):
        return str(value)
    if type(value) is not str:
        raise LValuesRefused(VALUES_INPUT_INVALID)
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise LValuesRefused(VALUES_INPUT_INVALID) from None
    if str(parsed) != value:
        raise LValuesRefused(VALUES_INPUT_INVALID)
    return value


def _revision(value: object) -> int:
    if type(value) is not int or value < 1:
        raise LValuesRefused(VALUES_INPUT_INVALID)
    return value


def _digest(value: object) -> str:
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise LValuesRefused(VALUES_INPUT_INVALID)
    return value


def _default_connect(url: str) -> psycopg.Connection[tuple[object, ...]]:
    return psycopg.connect(normalize_runtime_url(url), connect_timeout=5)


class PgLValuesSource:
    """Real PG L values/current-binding provider. Read-only, fail closed."""

    def __init__(self, url: str, connector: Connector | None = None) -> None:
        self._url = url
        self._connect: Connector = connector or _default_connect

    @classmethod
    def from_environment(cls) -> PgLValuesSource | None:
        url = runtime_url_from_access()
        return None if url is None else cls(url)

    @contextmanager
    def _read(self, tenant_id: str) -> Iterator[PgCursor]:
        try:
            connection = self._connect(self._url)
        except psycopg.Error:
            raise LValuesRefused(VALUES_STORE_UNAVAILABLE) from None
        try:
            with connection.transaction():
                cursor = connection.cursor()
                cursor.execute(_READ_ONLY)
                _enter_tenant(cursor, tenant_id)
                yield cursor
        except (psycopg.Error, StoreUnreadable):
            raise LValuesRefused(VALUES_STORE_UNAVAILABLE) from None
        finally:
            connection.close()

    @staticmethod
    def _pointer(cursor: PgCursor, tenant_id: str) -> tuple[str, int, str] | None:
        cursor.execute(_POINTER_SQL, (tenant_id,))
        row = cursor.fetchone()
        if row is None:
            return None
        if (
            len(row) != 3
            or not isinstance(row[0], str)
            or type(row[1]) is not int
            or not isinstance(row[2], str)
        ):
            raise StoreUnreadable("L runtime store could not read")
        return row[0], row[1], row[2]

    def current_reference(self, tenant_id: object) -> dict[str, object] | None:
        """ValuesRef-shaped current binding, or None when no profile exists."""

        tenant = _uuid(tenant_id)
        with self._read(tenant) as cursor:
            pointer = self._pointer(cursor, tenant)
            if pointer is None:
                return None
            cursor.execute(_BODY_SQL, (tenant, pointer[0], pointer[1]))
            row = cursor.fetchone()
            if (
                row is None
                or canonical_digest(row[0]) != row[1]
                or row[1] != pointer[2]
            ):
                raise StoreUnreadable("L runtime store could not read")
        return {
            "values_ref": pointer[0],
            "values_revision": pointer[1],
            "payload_digest": pointer[2],
        }

    def read(
        self,
        context: object,
        module_id: str,
        config_key: str,
        schema_version: str,
        reference: object,
    ) -> dict[str, object]:
        """G ValuesPort.read: ValuesSnapshot-shaped mapping or LValuesRefused."""

        tenant = _uuid(_field(context, "tenant_id"))
        if (module_id, config_key, schema_version) != (
            L_VALUES_MODULE,
            L_VALUES_CONFIG_KEY,
            L_VALUES_SCHEMA_VERSION,
        ):
            raise LValuesRefused(VALUES_SCOPE_MISMATCH)
        profile_id = _uuid(_field(reference, "values_ref"))
        revision = _revision(_field(reference, "values_revision"))
        digest = _digest(_field(reference, "payload_digest"))
        with self._read(tenant) as cursor:
            cursor.execute(_BODY_SQL, (tenant, profile_id, revision))
            row = cursor.fetchone()
            if row is None:
                raise LValuesRefused(VALUES_NOT_FOUND)
            body, stored = row[0], row[1]
            if not isinstance(body, dict) or canonical_digest(body) != stored:
                raise StoreUnreadable("L runtime store could not read")
            values = cast(dict[str, object], body)
            if (
                values.get("tenant_id") != tenant
                or values.get("profile_id") != profile_id
                or values.get("revision") != revision
            ):
                raise StoreUnreadable("L runtime store could not read")
            if stored != digest:
                raise LValuesRefused(VALUES_DIGEST_MISMATCH)
            pointer = self._pointer(cursor, tenant)
        current = pointer == (profile_id, revision, digest)
        return {
            "source_kind": VALUES_SOURCE_KIND,
            "tenant_id": tenant,
            "module_id": L_VALUES_MODULE,
            "config_key": L_VALUES_CONFIG_KEY,
            "schema_version": L_VALUES_SCHEMA_VERSION,
            "reference": {
                "values_ref": profile_id,
                "values_revision": revision,
                "payload_digest": digest,
            },
            "values": values,
            "current": current,
        }


def product_values_source() -> PgLValuesSource | None:
    """None when no restricted DEV runtime access is configured."""

    return PgLValuesSource.from_environment()
