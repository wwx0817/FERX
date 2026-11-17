"""Presence of the installed D/G chain. No live database and no writes."""

from __future__ import annotations

from typing import Self

from ferx.modules.ops.installed_chain import (
    _AUDIT_SQL,
    _RELATION_SQL,
    _ROLE_SQL,
    RELATIONS,
    read_installed_chain,
)


class _Cursor:
    def __init__(self, script: list[object]) -> None:
        self.script = script
        self.calls: list[tuple[str, object]] = []
        self._rows: list[tuple[object, ...]] = []
        self._one: tuple[object, ...] | None = None

    def execute(self, query: str, params: object = None) -> None:
        self.calls.append((query, params))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if item is None:
            self._one = None
            self._rows = []
            return
        if isinstance(item, tuple):
            self._one = item
            self._rows = []
        else:
            self._rows = list(item)
            self._one = None

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._rows

    def fetchone(self) -> tuple[object, ...] | None:
        return self._one


class _Connection:
    def __init__(self, script: list[object]) -> None:
        self.cursor_obj = _Cursor(script)

    def cursor(self) -> _Cursor:
        return self.cursor_obj

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _open(script: list[object]):
    holder: dict[str, _Connection] = {}

    def opener(url: str) -> _Connection:
        assert url == "fixture"
        holder["connection"] = _Connection(script)
        return holder["connection"]

    return opener, holder


def _role(ok: bool = True) -> tuple[object, ...]:
    flag = not ok
    return (flag, False, False, False, False, False, False)


def test_missing_url_does_not_connect() -> None:
    calls = {"n": 0}

    def opener(url: str) -> _Connection:
        calls["n"] += 1
        raise AssertionError(url)

    result = read_installed_chain(None, opener)
    assert calls["n"] == 0
    assert result.code == "DEPENDENCY_UNAVAILABLE"
    assert result.entries == ()
    assert result.business_ready is False
    assert result.wrote is False


def test_restricted_role_reports_each_relation() -> None:
    present = [(name,) for name in RELATIONS if name != "g_versions"]
    opener, holder = _open([_role(), present, (True,)])
    result = read_installed_chain("fixture", opener)
    assert result.code == "CHAIN"
    assert result.business_ready is False
    assert result.wrote is False
    assert result.audit_select is True
    found = {entry.name: entry.status for entry in result.entries}
    assert found["d_audit_events"] == "UP"
    assert found["g_versions"] == "UNAVAILABLE"
    assert "customer_network" not in found
    queries = [query for query, _params in holder["connection"].cursor_obj.calls]
    assert queries == [_ROLE_SQL, _RELATION_SQL, _AUDIT_SQL]
    for query in queries:
        assert query.strip().lower().startswith("select")
    blob = "\n".join(queries).lower()
    for verb in ("insert ", "update ", "delete ", "alter ", "drop ", "grant "):
        assert verb not in blob


def test_privileged_role_is_not_a_chain() -> None:
    opener, holder = _open([_role(False)])
    result = read_installed_chain("fixture", opener)
    assert result.code == "ROLE_NOT_RESTRICTED"
    assert result.entries == ()
    assert result.audit_select is None
    assert len(holder["connection"].cursor_obj.calls) == 1


def test_driver_error_stays_unavailable() -> None:
    import psycopg

    opener, _holder = _open([psycopg.OperationalError("hidden")])
    result = read_installed_chain("fixture", opener)
    assert result.code == "DEPENDENCY_UNAVAILABLE"
    assert result.entries == ()


def _silence(monkeypatch) -> None:
    for name in (
        "FERX_RUNTIME_DATABASE_URL",
        "FERX_DATABASE_URL",
        "FERX_DEV_RUNTIME_ACCESS",
    ):
        monkeypatch.delenv(name, raising=False)


def _access(url: str = "postgresql://fixture:fixture@127.0.0.1:1/fixture") -> dict:
    return {
        "schema": "FERX-LOCAL-DEDICATED-DEV-RUNTIME-ACCESS-v1",
        "owner_seat": "grok-build",
        "owner_epoch": 1,
        "environment": "SYNTHETIC_DEV_ONLY",
        "database": "ferx_business_dev",
        "runtime_role": "fixture",
        "migration_head": "0002_d_g_runtime",
        "database_url": url,
        "ddl_and_owner_access": False,
        "not_for_cloud_or_git": True,
    }


def test_process_url_wins_over_access_file(monkeypatch, tmp_path) -> None:
    from ferx.modules.ops.installed_chain import configured_url

    _silence(monkeypatch)
    target = tmp_path / "runtime-access.json"
    target.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("FERX_DEV_RUNTIME_ACCESS", str(target))
    monkeypatch.setenv("FERX_RUNTIME_DATABASE_URL", "postgresql://env/fixture")
    assert configured_url() == "postgresql://env/fixture"


def test_access_file_opens_chain_without_returning_url(monkeypatch, tmp_path) -> None:
    import json

    from ferx.modules.ops.installed_chain import configured_url, read_installed_chain

    _silence(monkeypatch)
    target = tmp_path / "runtime-access.json"
    target.write_text(json.dumps(_access()), encoding="utf-8")
    monkeypatch.setenv("FERX_DEV_RUNTIME_ACCESS", str(target))
    seen: list[str] = []

    def opener(url: str) -> _Connection:
        import psycopg

        seen.append(url)
        raise psycopg.OperationalError("hidden")

    assert configured_url() == "postgresql://fixture:fixture@127.0.0.1:1/fixture"
    result = read_installed_chain(configured_url(), opener)
    assert seen == ["postgresql://fixture:fixture@127.0.0.1:1/fixture"]
    assert result.code == "DEPENDENCY_UNAVAILABLE"
    assert result.entries == ()
    assert "fixture:fixture" not in str(result)


def test_owner_flag_or_symlink_does_not_connect(monkeypatch, tmp_path) -> None:
    import json

    from ferx.modules.ops.installed_chain import configured_url

    _silence(monkeypatch)
    target = tmp_path / "runtime-access.json"
    payload = _access()
    payload["ddl_and_owner_access"] = True
    target.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("FERX_DEV_RUNTIME_ACCESS", str(target))
    assert configured_url() is None
    link = tmp_path / "link.json"
    link.symlink_to(target)
    payload["ddl_and_owner_access"] = False
    target.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("FERX_DEV_RUNTIME_ACCESS", str(link))
    assert configured_url() is None
    payload["owner_password"] = "hidden"
    target.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("FERX_DEV_RUNTIME_ACCESS", str(target))
    assert configured_url() is None


def test_chain_becomes_dependency_status_without_calling_l() -> None:
    from ferx.modules.ops.installed_chain import InstalledChain, as_dependency_status
    from ferx.modules.ops.service import DependencyEntry

    chain = InstalledChain(
        "CHAIN",
        (
            DependencyEntry("d_audit_events", "UP"),
            DependencyEntry("g_versions", "UNAVAILABLE"),
        ),
        True,
    )
    status = as_dependency_status(chain)
    assert status.code == "DEPENDENCIES"
    found = {entry.name: entry.status for entry in status.entries}
    assert found["d_audit_events"] == "UP"
    assert found["g_versions"] == "UNAVAILABLE"
    assert found["customer_network"] == "NOT_CHECKED"
    assert "l_instance_profile" not in found
    assert chain.business_ready is False


def test_refused_role_does_not_become_dependencies() -> None:
    from ferx.modules.ops.installed_chain import InstalledChain, as_dependency_status

    status = as_dependency_status(InstalledChain("ROLE_NOT_RESTRICTED", (), None))
    assert status.code == "ROLE_NOT_RESTRICTED"
    assert status.entries == ()


def test_module_switch_without_g_port_or_tenant_does_not_connect() -> None:
    """SYNTHETIC: the F switch never reads G tables; no port is unavailable."""

    from ferx.modules.ops.installed_chain import read_module_switch

    calls = {"n": 0, "g": 0}

    def opener(url: str) -> _Connection:
        calls["n"] += 1
        raise AssertionError(url)

    def port(tenant: str, module: str) -> str | None:
        calls["g"] += 1
        return "ENABLED"

    tenant = "00000000-0000-0000-0000-000000000000"
    for result in (
        read_module_switch(None, None, opener),
        read_module_switch("fixture", tenant, opener),
        read_module_switch("fixture", "not-a-tenant", opener, g_module_state=port),
        read_module_switch("fixture", None, opener, g_module_state=port),
    ):
        assert result.code == "DEPENDENCY_UNAVAILABLE"
        assert result.available is False
        assert result.module_enabled is None
        assert result.wrote is False
    assert calls == {"n": 0, "g": 0}


def test_module_switch_reads_g_module_state_only() -> None:
    """SYNTHETIC: ENABLED/DISABLED from the G port; anything else unavailable."""

    from ferx.modules.ops.installed_chain import read_module_switch

    tenant = "00000000-0000-0000-0000-000000000000"
    seen: list[tuple[str, str]] = []

    def port_for(answer: object):  # type: ignore[no-untyped-def]
        def port(t: str, module: str) -> object:
            seen.append((t, module))
            if isinstance(answer, Exception):
                raise answer
            return answer

        return port

    def opener(url: str) -> _Connection:
        raise AssertionError(url)

    enabled = read_module_switch(
        "fixture", tenant, opener, g_module_state=port_for("ENABLED")
    )
    assert (enabled.code, enabled.available, enabled.module_enabled) == (
        "ENABLED",
        True,
        True,
    )
    assert enabled.wrote is False
    disabled = read_module_switch(
        "fixture", tenant, opener, g_module_state=port_for("DISABLED")
    )
    assert (disabled.code, disabled.module_enabled) == ("DISABLED", False)
    for answer in ("UNREGISTERED", None, "enabled", RuntimeError("G down")):
        result = read_module_switch(
            "fixture", tenant, opener, g_module_state=port_for(answer)
        )
        assert result.code == "DEPENDENCY_UNAVAILABLE" and result.available is False
    assert set(seen) == {(tenant, "F")}
