"""E M2 CONSUMER: bounded consumers. No module outside E imports E, the M2
layer opens no network or database itself, and the public M1 operations stay
closed. STATIC + OFFLINE_SYNTHETIC."""

from __future__ import annotations

import json
import pathlib
import re

from ferx.modules.integration import m2

_ROOT = pathlib.Path(__file__).resolve().parents[3]
_SRC = _ROOT / "src/ferx"
_E = _SRC / "modules/integration"


def test_no_module_outside_e_imports_e() -> None:
    offenders = [
        str(p.relative_to(_ROOT))
        for p in _SRC.rglob("*.py")
        if _E not in p.parents and "ferx.modules.integration" in p.read_text("utf-8")
    ]
    assert offenders == []


def test_m2_layer_has_no_network_or_db_client() -> None:
    text = (_E / "m2.py").read_text("utf-8")
    banned = r"^\s*(import|from)\s+(socket|ssl|http|urllib|requests|httpx|aiohttp|psycopg|asyncpg|sqlalchemy|subprocess)\b"
    assert re.findall(banned, text, re.MULTILINE) == []
    assert '"SUCCEEDED"' not in text


def test_product_ports_wire_nothing() -> None:
    ports = m2.product_ports()
    assert ports.connectors is None
    assert ports.switch is None and ports.configured is None
    assert ports.permission is None and ports.c_view is None
    assert ports.audit is None and ports.c_transitions is None


def test_manifest_stays_off_by_default() -> None:
    manifest = json.loads((_E / "manifest.json").read_text("utf-8"))
    assert manifest["enabled_by_default"] is False
    assert manifest["disabled_behavior"] == "UNAVAILABLE"
    assert manifest["dependencies"] == []


def test_e_tests_use_only_synthetic_fixtures() -> None:
    here = pathlib.Path(__file__).parent
    for path in here.glob("test_e_m2_*.py"):
        if path.name == pathlib.Path(__file__).name:
            continue
        text = path.read_text("utf-8")
        assert "runtime_url(" not in text
        assert "FERX_E_RUNTIME" not in text
        assert "postgres" not in text.lower()
