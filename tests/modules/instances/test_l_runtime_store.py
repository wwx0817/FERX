"""Fail-closed L runtime store. No live database and no DDL."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Self

import psycopg
import pytest

from ferx.modules.instances import runtime_store
from ferx.modules.instances.runtime_store import (
    RuntimeProfileRepository,
    StoreUnreadable,
    d_principal_active,
    g_module_l_enabled,
)
from ferx.modules.instances.service import (
    TrustedContext,
    UnavailableRepository,
    product_repository,
    publish_instance_profile,
    unseeded_examples,
)

DIGEST = "ab" * 32


class Script:
    def __init__(self, tables: bool, pointer: tuple[object, ...] | None) -> None:
        self.tables = tables
        self.pointer = pointer
        self.query = ""
        self.params: Sequence[object] = ()
        self.tenant = ""
        self.sql: list[str] = []
        self.closed = False

    def execute(self, query: str, params: Sequence[object] = ()) -> object:
        self.query = query
        self.params = params
        self.sql.append(query)
        folded = query.lower()
        banned = ("insert", "update", "delete", "drop", "alter", "truncate", "create")
        if any(word in folded.split() for word in banned):
            raise AssertionError(folded)
        return None

    def fetchone(self) -> tuple[object, ...] | None:
        if "pg_roles" in self.query:
            return (False, False, False, False)
        if "has_schema_privilege" in self.query:
            return (False,)
        if "to_regclass" in self.query:
            return (self.tables,)
        if "pg_catalog.set_config('ferx.tenant_id'" in self.query:
            self.tenant = str(self.params[0])
            return (self.tenant,)
        if "statement_timeout" in self.query:
            return ("5s",)
        if "current_setting" in self.query:
            return (self.tenant,)
        if "l_instance_profile_revision" in self.query:
            return _revision()
        if "FROM public.l_instance_profile " in self.query:
            return self.pointer
        if "l_publish_request" in self.query and "SELECT state" in self.query:
            return ("PENDING", DIGEST, None, None, None)
        if "g_module_states" in self.query:
            return ("ENABLED",)
        if "d_principals" in self.query:
            return (1,)
        if "SELECT 1 FROM public.l_publish_request" in self.query:
            return ("present",)
        raise AssertionError(self.query)

    def fetchall(self) -> list[tuple[object, ...]]:
        if "l_instance_route" in self.query or "l_instance_term_example" in self.query:
            return []
        if "ORDER BY tenant_id" in self.query:
            return [("tenant_synthetic_a",)]
        raise AssertionError(self.query)

    def close(self) -> None:
        self.closed = True


class Conn:
    def __init__(self, tables: bool, pointer: tuple[object, ...] | None) -> None:
        self.script = Script(tables, pointer)

    def cursor(self) -> Script:
        return self.script

    def transaction(self) -> Conn:
        return self

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class Open:
    def __init__(self, conn: Conn) -> None:
        self.conn = conn

    def __enter__(self) -> Conn:
        return self.conn

    def __exit__(self, *args: object) -> bool:
        return False


def _opener(conn: Conn):
    def open_url(url: str) -> Open:
        del url
        return Open(conn)

    return open_url


def _revision() -> tuple[object, ...]:
    modules = tuple("SELECTED" if name < "K" else "NOT_SELECTED" for name in "ABCDEFGHIJKL")
    return (
        "SYNTHETIC_DEV",
        "SYNTHETIC",
        "synthetic-enterprise-a",
        "AGENT_PLACEHOLDER",
        *modules,
        "NOT_EVALUATED",
        DIGEST,
        DIGEST,
    )


def test_offline_product_repository_stays_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FERX_RUNTIME_DATABASE_URL", raising=False)
    monkeypatch.delenv("FERX_DATABASE_URL", raising=False)
    assert isinstance(product_repository(), UnavailableRepository)


def test_missing_relations_do_not_confirm_absence_or_write() -> None:
    conn = Conn(False, None)
    repo = RuntimeProfileRepository("postgresql://example", _opener(conn))
    assert repo.available() is False
    assert repo.probe().missing == runtime_store.L_RELATIONS
    assert repo.load("tenant_synthetic_a") is None
    assert repo.absence_confirmed("tenant_synthetic_a", "key-a") is False
    assert repo.tenant_ids() == ()
    assert "insert" not in " ".join(conn.script.sql).lower()


def test_installed_shape_can_be_read_but_not_simulated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile_id = str(uuid.uuid4())
    conn = Conn(True, (profile_id, 1, DIGEST))
    monkeypatch.setattr(runtime_store, "_default_connector", _opener(conn))
    monkeypatch.setenv("FERX_RUNTIME_DATABASE_URL", "postgresql+psycopg://example")
    monkeypatch.delenv("FERX_DATABASE_URL", raising=False)
    repo = product_repository()
    assert isinstance(repo, RuntimeProfileRepository)
    assert repo.available() is True
    loaded = repo.load("tenant_synthetic_a")
    assert loaded is not None
    assert loaded.view.profile_id == profile_id
    assert loaded.view.revision == 1
    assert loaded.view.effective_enablement == "NOT_EVALUATED"
    assert repo.commit_simulated("tenant_synthetic_a", loaded, loaded) is False  # type: ignore[arg-type]
    first, _second = unseeded_examples()
    published = publish_instance_profile(
        TrustedContext("tenant_synthetic_a", "caller", True, True, True),
        first,
        repository=repo,
        configuration=_Gate(),
        request_key="key-a",
        create=True,
        expected_revision=None,
        approval_ref="c-1",
        commit_evidence="SIMULATED_FIXTURE",
    )
    assert published.code == "OUTCOME_PENDING"
    assert published.published_success is False
    assert published.stored_in_product is False
    assert published.profile is None


def test_connection_failure_stays_unavailable() -> None:
    def open_url(url: str) -> Open:
        del url
        raise psycopg.OperationalError("secret-url")

    repo = RuntimeProfileRepository("postgresql://example", open_url)
    assert repo.available() is False
    assert "secret-url" not in str(repo.probe())


def test_ports_do_not_coerce_synthetic_tenants() -> None:
    assert g_module_l_enabled(object(), "tenant_synthetic_a") is None
    assert d_principal_active(object(), "tenant_synthetic_a", "principal_synthetic_b") is None
    tenant = str(uuid.uuid4())
    principal = str(uuid.uuid4())
    conn = Conn(True, None)
    assert g_module_l_enabled(conn, tenant) is True
    assert d_principal_active(conn, tenant, principal) is True


def test_bad_url_scheme_is_hidden() -> None:
    with pytest.raises(StoreUnreadable, match="could not read"):
        runtime_store.normalize_runtime_url("sqlite://local")


class _Gate:
    def available(self) -> bool:
        return True

    def module_enabled(self) -> bool:
        return True

    def remember_reference(self, tenant_id: str, profile_id: str, revision: int) -> None:
        del tenant_id, profile_id, revision
