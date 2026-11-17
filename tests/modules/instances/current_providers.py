"""Approved current M2 provider inputs for L tests (grok-bot / e6).

Label REAL_PROVIDER_APPROVED_CURRENT: the D / G / COMMON bytes that are
already installed in the admitted base 3a6334f4 (D 95023c99, G 31ae05a5,
COMMON d064e30f; 0004 migration as installed). Every file is checked against
``approved_m2_providers.json`` (copied from the approved T04 / GT-derived
bindings) before the in-tree module is returned. A missing or mismatching file
returns None and the caller reports NOT_RUN, never PASS. This replaces the
retired M1 staged inputs (D c765/0ef4, G f356/11a7, COMMON 441/63a7/fc86),
which are not used and not re-labelled. Nothing here is product wiring.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import pathlib
from types import ModuleType

LABEL = "REAL_PROVIDER_APPROVED_CURRENT"
TASK = os.environ.get("FERX_TASK_ID") or "P1-L-M2-01"

_HERE = pathlib.Path(__file__).resolve().parent
_ROOT = _HERE.parents[2]
_PINS: dict[str, dict[str, object]] = json.loads(
    (_HERE / "approved_m2_providers.json").read_text(encoding="utf-8")
)
_PACKAGES = {
    "D": "ferx.modules.security",
    "G": "ferx.modules.configuration",
}
_VERIFIED: dict[str, bool] = {}


def verified(key: str) -> bool:
    """True only when every pinned file for ``key`` matches its approved byte."""

    if key in _VERIFIED:
        return _VERIFIED[key]
    entry = _PINS.get(key)
    ok = False
    if isinstance(entry, dict):
        files = entry.get("files")
        if isinstance(files, dict) and files:
            ok = True
            for name, digest in files.items():
                try:
                    body = (_ROOT / str(name)).read_bytes()
                except OSError:
                    ok = False
                    break
                actual = hashlib.sha256(body).hexdigest()
                alternatives = entry.get("alternatives", {})
                allowed = {digest}
                if isinstance(alternatives, dict):
                    allowed.update(alternatives.get(str(name), ()))
                if actual not in allowed:
                    ok = False
                    break
    _VERIFIED[key] = ok
    return ok


def load(key: str) -> ModuleType | None:
    package = _PACKAGES.get(key)
    if package is None or not verified(key):
        return None
    try:
        return importlib.import_module(package)
    except Exception:  # noqa: BLE001 -- unusable input is NOT_RUN
        return None


def submodule(key: str, name: str) -> ModuleType | None:
    if load(key) is None:
        return None
    try:
        return importlib.import_module(f"{_PACKAGES[key]}.{name}")
    except Exception:  # noqa: BLE001
        return None


def source_text(key: str) -> str | None:
    """Verified single-file input (COMMON_0004 / COMMON_P1) as text."""

    entry = _PINS.get(key)
    if not isinstance(entry, dict) or not verified(key):
        return None
    files = entry.get("files")
    if not isinstance(files, dict) or len(files) != 1:
        return None
    return (_ROOT / str(next(iter(files)))).read_text(encoding="utf-8")


def common_pins() -> dict[str, object] | None:
    """Current COMMON ``FIXED_READONLY_FILES`` / ``PROVIDER_SOURCES`` literals."""

    import ast

    text = source_text("COMMON_P1")
    if text is None:
        return None
    found: dict[str, object] = {}
    for node in ast.parse(text).body:
        target = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            target = node.target
        name = getattr(target, "id", None)
        if name in {"FIXED_READONLY_FILES", "PROVIDER_SOURCES"} and node.value:
            try:
                found[name] = ast.literal_eval(node.value)
            except ValueError:
                return None
    return found if len(found) == 2 else None
