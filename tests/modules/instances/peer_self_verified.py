"""Hash-verified read-only loader for SELF-VERIFIED peer inputs.

Label REAL_PROVIDER_SELF_VERIFIED: exact Codex author bytes, self-verified by
grok-bot (epoch 2) under the 20:30 notice (packet SHA = Drive packet SHA, git
bundle verify, head/tree/base ancestor, per-file git-byte SHA, frozen T01)
and staged under the seat output /output/grok-bot-epoch2/peer-self-verified:
D c765951b (0107 intake, unchanged) and G acd3fe9e / COMMON 441c0d79 (0456
intake; COMMON 441 keeps the 0004 bytes of 63a7 unchanged). This is not a
coordinator approval. Each loaded file is checked against the author T03
``source_file_sha256`` and the T03 against the constant below and the
self-verification receipt; bytes are copied to a private temporary directory
and imported under a private alias (no __pycache__ in the input, module M0
packages are not shadowed). A missing or mismatching input returns None and
the caller reports NOT_RUN, never PASS. Current intake 0852: G f35691b1 (acd3 bytes + permission_adapter) and COMMON
fc86fec1 (0002-0004 bytes equal 441c0d79; pins G f356, L dfb37c01).
Nothing here is product wiring.
"""

from __future__ import annotations

import atexit
import hashlib
import importlib
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
from types import ModuleType


def _detect_root() -> pathlib.Path:
    for candidate in (
        os.environ.get("FERX_PEER_SELF_VERIFIED_ROOT"),
        "/output/antigravity-efl-epoch4/peer-self-verified",
        "/output/grok-bot-epoch2/peer-self-verified",
    ):
        if candidate and pathlib.Path(candidate).is_dir():
            return pathlib.Path(candidate)
    return pathlib.Path("/output/grok-bot-epoch2/peer-self-verified")


ROOT = _detect_root()

_D = "1245/P1-D-M1-01-8b4e83c823b9"
_D_COMMIT = "8b4e83c823b99c07e433fdedd4c88154a6fa4e71"
_D_T03 = "e7e9116c6d141d3634961ae95a9ea711c8790495b9a2284bddd4582fc7d7f876"

_G = "1245/P1-G-M1-01-77e79a2e027f"
_G_COMMIT = "77e79a2e027f38495b886ae99d72263b4498ccf6"
_G_T03 = "59f0737a089d88a2efa3962a0f832bb238805c41a9a89ab4755166bc63d5f742"

_COMMON = "1245/P1-COMMON-M1-01-d65e063eedc3"
_COMMON_COMMIT = "d65e063eedc3b5f52147096fcb85875ef34b64e2"
_COMMON_T03 = "e7bb85fb09243903555021e7f348ffb0e8af7fa95156e6f13cb20837b3fc3c5d"

PEERS: dict[str, tuple[str, str, str, str, str]] = {
    # key: (directory, source_commit, T03 sha256, package path, alias)
    "D": (
        _D,
        _D_COMMIT,
        _D_T03,
        "src/ferx/modules/security",
        "ferx_peer_d_8b4e",
    ),
    "G": (
        _G,
        _G_COMMIT,
        _G_T03,
        "src/ferx/modules/configuration",
        "ferx_peer_g_77e7",
    ),
    "COMMON_0004": (
        _COMMON,
        _COMMON_COMMIT,
        _COMMON_T03,
        "migrations/versions/0004_l_publish_commit.py",
        "ferx_peer_common_d65e_0004",
    ),
    "COMMON_P1": (
        _COMMON,
        _COMMON_COMMIT,
        _COMMON_T03,
        "src/ferx/bootstrap/p1_runtime.py",
        "ferx_peer_common_d65e_p1",
    ),
}

_LOADED: dict[str, ModuleType | None] = {}
_TMP: list[str] = []


def _cleanup() -> None:
    for path in _TMP:
        shutil.rmtree(path, ignore_errors=True)


atexit.register(_cleanup)


def verified_files(key: str) -> dict[str, bytes] | None:
    directory, commit, t03_sha, package, _ = PEERS[key]
    base = ROOT / directory
    try:
        t03_raw = (base / "AUTHOR-T03.json").read_bytes()
        receipt = json.loads((base / "SELF-VERIFY-RECEIPT.json").read_text())
        t03 = json.loads(t03_raw)
    except (OSError, ValueError):
        return None
    if (
        hashlib.sha256(t03_raw).hexdigest() != t03_sha
        or receipt.get("T03_sha256") != t03_sha
        or receipt.get("source_commit") != commit
        or t03.get("source_commit") != commit
        or t03.get("author_id") != "codex"
        or t03.get("owner_epoch") not in (2, 4)
    ):
        return None
    pins = t03.get("source_file_sha256")
    if not isinstance(pins, dict):
        return None
    wanted = {
        name: digest
        for name, digest in pins.items()
        if name == package or name.startswith(package + "/")
    }
    if not wanted:
        return None
    files: dict[str, bytes] = {}
    for name, digest in wanted.items():
        try:
            body = (base / "source" / name).read_bytes()
        except OSError:
            return None
        if hashlib.sha256(body).hexdigest() != digest:
            return None
        files[name] = body
    return files


def load(key: str) -> ModuleType | None:
    """Return the verified peer package/module, or None (caller: NOT_RUN)."""

    if key in _LOADED:
        return _LOADED[key]
    files = verified_files(key)
    module: ModuleType | None = None
    if files is not None:
        _, _, _, package, alias = PEERS[key]
        tmp = tempfile.mkdtemp(prefix="ferx-peer-sv-")
        _TMP.append(tmp)
        target = pathlib.Path(tmp) / alias
        target.mkdir()
        for name, body in files.items():
            relative = name[len(package) :].lstrip("/") or pathlib.Path(name).name
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        saved = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            if package.endswith(".py"):
                spec = importlib.util.spec_from_file_location(
                    alias, target / pathlib.Path(package).name
                )
            else:
                spec = importlib.util.spec_from_file_location(
                    alias,
                    target / "__init__.py",
                    submodule_search_locations=[str(target)],
                )
            if spec is not None and spec.loader is not None:
                module = importlib.util.module_from_spec(spec)
                sys.modules[alias] = module
                try:
                    spec.loader.exec_module(module)
                except Exception:  # noqa: BLE001 -- unusable input is NOT_RUN
                    sys.modules.pop(alias, None)
                    module = None
        finally:
            sys.dont_write_bytecode = saved
    _LOADED[key] = module
    return module


def submodule(key: str, name: str) -> ModuleType | None:
    if load(key) is None:
        return None
    try:
        return importlib.import_module(f"{PEERS[key][4]}.{name}")
    except Exception:  # noqa: BLE001
        return None


def source_text(key: str) -> str | None:
    """Verified bytes of a single-file input (COMMON 0004 / p1_runtime) as text."""

    files = verified_files(key)
    if files is None or len(files) != 1:
        return None
    return next(iter(files.values())).decode()


def common_pins() -> dict[str, object] | None:
    """COMMON fc86 ``FIXED_READONLY_FILES``/``PROVIDER_SOURCES`` literals, parsed
    from the verified source without importing it (it needs a composed tree)."""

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
        if name in {"FIXED_READONLY_FILES", "PROVIDER_SOURCES"}:
            found[name] = ast.literal_eval(node.value)  # type: ignore[union-attr]
    return found if len(found) == 2 else None


# ---- M2 (grok-bot/e6): approved current providers when M1 staged inputs are absent
from tests.modules.instances import current_providers as _current

_staged_submodule = submodule
_staged_source_text = source_text
_staged_common_pins = common_pins


def submodule(key: str, name: str) -> ModuleType | None:  # type: ignore[no-redef]
    found = _staged_submodule(key, name)
    return found if found is not None else _current.submodule(key, name)


def source_text(key: str) -> str | None:  # type: ignore[no-redef]
    found = _staged_source_text(key)
    return found if found is not None else _current.source_text(key)


def common_pins() -> dict[str, object] | None:  # type: ignore[no-redef]
    found = _staged_common_pins()
    return found if found is not None else _current.common_pins()


def provider_label() -> str:
    """Which input class the loaders actually used (for evidence rows)."""

    return "REAL_PROVIDER_SELF_VERIFIED" if load("D") is not None else _current.LABEL
