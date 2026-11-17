"""E M2 CAPABILITY: distinct codes for missing, unwired, disabled and
unconfigured connectors; anything but the explicit synthetic adapter is
refused before any probe or send. OFFLINE_SYNTHETIC (no PG, no network)."""

from __future__ import annotations

import pytest

from ferx.modules.integration.m2 import product_ports, write_offline
from ferx.modules.integration.runtime_pg import ExplicitSyntheticAdapter
from tests.modules.integration.e_m2_world import T1, World, adapter_of


class LookAlike(ExplicitSyntheticAdapter):
    """Subclass that claims to be synthetic: still refused (exact type only)."""


class Pretender:
    data_origin = "SYNTHETIC"

    def __init__(self) -> None:
        self.sends: list[str] = []


def _zero(world: World) -> None:
    assert world.audit.appended == []
    assert world.c.total_transitions() == 0


def test_product_wiring_has_no_connector() -> None:
    world = World()
    intent = world.add()
    out = write_offline(world.trusted(), intent, product_ports())
    assert (out.code, out.detail) == ("CAPABILITY_UNAVAILABLE", "CONNECTOR_NOT_WIRED")
    assert adapter_of(world, intent).sends == []
    assert out.synthetic_adapter_called is False
    _zero(world)


def test_default_ports_argument_is_product_wiring() -> None:
    world = World()
    intent = world.add()
    assert write_offline(world.trusted(), intent).detail == "CONNECTOR_NOT_WIRED"


def test_unknown_connector() -> None:
    world = World()
    intent = world.add()
    del world.adapters[(T1, intent.connector_id)]
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("CAPABILITY_UNAVAILABLE", "CONNECTOR_UNKNOWN")
    _zero(world)


@pytest.mark.parametrize("adapter", [LookAlike(), Pretender()])
def test_non_explicit_synthetic_adapter_refused(adapter: object) -> None:
    world = World()
    intent = world.add(adapter)
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.detail == "ADAPTER_NOT_EXPLICIT_SYNTHETIC"
    assert adapter.sends == []  # type: ignore[attr-defined]
    _zero(world)


def test_module_disabled() -> None:
    world = World()
    intent = world.add()
    world.switch[T1] = "DISABLED"
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.code == "MODULE_DISABLED"
    assert adapter_of(world, intent).sends == []
    _zero(world)


@pytest.mark.parametrize(
    ("override", "detail"),
    [
        ({"switch": None}, "G_SWITCH_NOT_WIRED"),
        ({"configured": None}, "G_CONFIG_NOT_WIRED"),
        ({"permission": None}, "D_PERMISSION_NOT_WIRED"),
        ({"c_view": None}, "C_VIEW_NOT_WIRED"),
    ],
)
def test_missing_dependency_port(override: dict[str, object], detail: str) -> None:
    world = World()
    intent = world.add()
    out = write_offline(world.trusted(), intent, world.ports(**override))
    assert (out.code, out.detail) == ("DEPENDENCY_UNAVAILABLE", detail)
    assert adapter_of(world, intent).sends == []
    _zero(world)


def test_unknown_switch_answer_is_not_enabled() -> None:
    world = World()
    intent = world.add()
    world.switch[T1] = "MAYBE"
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("DEPENDENCY_UNAVAILABLE", "G_SWITCH_UNKNOWN")


def test_switch_error_is_not_enabled() -> None:
    world = World()
    intent = world.add()

    def boom(tenant: str) -> str:
        raise RuntimeError(tenant)

    out = write_offline(world.trusted(), intent, world.ports(switch=boom))
    assert (out.code, out.detail) == ("DEPENDENCY_UNAVAILABLE", "G_SWITCH_ERROR")
    _zero(world)


@pytest.mark.parametrize("answer", [False, None])
def test_config_missing(answer: bool | None) -> None:
    world = World()
    intent = world.add()
    world.configured[(T1, intent.connector_id)] = answer
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.code == "CONFIG_MISSING"
    assert adapter_of(world, intent).sends == []
    _zero(world)


def test_not_connected() -> None:
    world = World()
    intent = world.add(ExplicitSyntheticAdapter(connected=False))
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.code == "CONNECTOR_NOT_CONNECTED"
    assert adapter_of(world, intent).sends == []
    _zero(world)
