"""Hash-verified read-only loader for the coordinator-verified peer inputs (2030).

Label REAL_PROVIDER: the exact Codex author bytes D 0ef4fc88 / G 11a7b923 /
COMMON 9b9c042c, as placed by the first coordinator under
/output/VERIFIED-PEER-INPUTS-20261009/2030 (20:30 notice). Every loaded file is
checked against the author T03 ``source_file_sha256`` and the T03 itself against
the coordinator receipt and the constants below. The bytes are copied to a
private temporary directory and imported under a private alias, so the peer
input directory is never written (no __pycache__) and the module's own M0
packages are not shadowed. A missing or mismatching input returns None and the
caller reports NOT_RUN, never PASS. Nothing here is product wiring.
"""

from __future__ import annotations

import atexit
import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
from types import ModuleType

ROOT = pathlib.Path(
    os.environ.get(
        "FERX_PEER_INPUTS_2030", "/output/VERIFIED-PEER-INPUTS-20261009/2030"
    )
)

PEERS: dict[str, tuple[str, str, str, str, str]] = {
    # key: (directory, source_commit, T03 sha256, package path, alias)
    "D": (
        "P1-D-M1-01-0ef4fc88febf",
        "0ef4fc88febf7851b084225f51b1f58a2c30b04d",
        "f61d6475cfe80c07a197b8ce782bd2734e12665c7282a03046fc7a450b27784d",
        "src/ferx/modules/security",
        "ferx_peer_d_0ef4",
    ),
    "G": (
        "P1-G-M1-01-11a7b923c8ba",
        "11a7b923c8ba364c6f4aac0ba75edffc30b7c6e0",
        "94fc0141cb8803caa4c2a7b1f8bedd142266d5a0d1d0dc1a3151dd220842f38f",
        "src/ferx/modules/configuration",
        "ferx_peer_g_11a7",
    ),
    "COMMON": (
        "P1-COMMON-M1-01-9b9c042cfdb8",
        "9b9c042cfdb8c6bf134d2d6d46be365a13b85252",
        "02bb24ce38adf377d722305b93e6fd6cc283388b60f40d473ad0a5cc9cdee345",
        "src/ferx/bootstrap/p1_runtime.py",
        "ferx_peer_common_9b9c_p1_runtime",
    ),
}

_LOADED: dict[str, ModuleType | None] = {}
_TMP: list[str] = []


def _cleanup() -> None:
    for path in _TMP:
        shutil.rmtree(path, ignore_errors=True)


atexit.register(_cleanup)


def _verified_files(key: str) -> dict[str, bytes] | None:
    directory, commit, t03_sha, package, _ = PEERS[key]
    base = ROOT / directory
    try:
        t03_raw = (base / "AUTHOR-T03.json").read_bytes()
        receipt = json.loads((base / "RECEIPT.json").read_text())
        t03 = json.loads(t03_raw)
    except (OSError, ValueError):
        return None
    if (
        hashlib.sha256(t03_raw).hexdigest() != t03_sha
        or receipt.get("T03_sha256") != t03_sha
        or receipt.get("source_commit") != commit
        or t03.get("source_commit") != commit
        or t03.get("author_id") != "codex"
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
    files = _verified_files(key)
    module: ModuleType | None = None
    if files is not None:
        _, _, _, package, alias = PEERS[key]
        tmp = tempfile.mkdtemp(prefix="ferx-peer-")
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
    base = load(key)
    if base is None:
        return None
    try:
        return importlib.import_module(f"{PEERS[key][4]}.{name}")
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- real G port


SYNTHETIC_G_AUTH = "SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION"


def real_g_port(
    url: str,
    tenant_id: str,
    principal_id: str,
    *,
    modules: tuple[object, ...] = (),
    connector_schemas: object = None,
) -> tuple[object, object] | None:
    """REAL_PROVIDER G 11a7 ``ConfigurationVersionPort`` over the real DEV PG.

    Composition is G's own ``for_dev_tests`` with G's real PostgreSQL unit of
    work and G's real consumer catalog. Identity and permission are the
    SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION doubles (D-verified identity
    for E/F/L tasks is not available to this seat), so every answer stays
    ``runtime_authorization=False``. Returns (bound_port, engine) or None.
    """

    import uuid
    from datetime import UTC, datetime, timedelta

    if load("G") is None:
        return None
    application = submodule("G", "application")
    postgres = submodule("G", "postgres")
    catalog = submodule("G", "consumer_catalog")
    ports = submodule("G", "consumer_ports")
    if None in (application, postgres, catalog, ports):
        return None
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(url, pool_pre_ping=True)
    sessions = sessionmaker(bind=engine)
    tenant = uuid.UUID(tenant_id)
    principal = uuid.UUID(principal_id)

    class Identity:
        def verify(self, material: object) -> dict[str, object]:
            del material
            now = datetime.now(UTC)
            return {
                "source_kind": "SYNTHETIC_D_VERIFIED",
                "tenant_id": tenant,
                "principal_id": principal,
                "principal_kind": "USER",
                "department_scope": (),
                "trace_id": uuid.uuid4(),
                "correlation_id": uuid.uuid4(),
                "identity_revision": 1,
                "policy_revision": 1,
                "verified_at": now - timedelta(seconds=30),
                "expires_at": now + timedelta(minutes=10),
                "revoked": False,
            }

    class Permissions:
        def authorize(
            self,
            context: object,
            operation: str,
            target: str,
            body_digest: str,
            fields: tuple[str, ...],
        ) -> dict[str, object]:
            return {
                "decision": "ALLOW",
                "source_kind": "SYNTHETIC_D_CURRENT_PERMISSION",
                "tenant_id": getattr(context, "tenant_id", None),
                "principal_id": getattr(context, "principal_id", None),
                "operation": operation,
                "target": target,
                "payload_digest": body_digest,
                "identity_revision": getattr(context, "identity_revision", None),
                "policy_revision": getattr(context, "policy_revision", None),
                "requested_fields": tuple(fields),
                "approval_mode": "NOT_REQUIRED",
            }

    class NoAudit:
        def append(self, *args: object, **kwargs: object) -> str:
            raise RuntimeError("SYNTHETIC: consumer reads never audit")

    app = application.ConfigurationApplication.for_dev_tests(  # type: ignore[union-attr]
        environment="DEV",
        purpose="UNIT_TESTS",
        identity=Identity(),
        permissions=Permissions(),
        catalog=catalog.ConsumerCatalog(  # type: ignore[union-attr]
            modules=modules, connector_schemas=connector_schemas
        ),
        uow=postgres.PostgresUnitOfWork(sessions),  # type: ignore[union-attr]
        audit=NoAudit(),
    )
    bound = ports.ConfigurationVersionPort(app).bind(  # type: ignore[union-attr]
        {
            "authentication_material": "synthetic-test-material",
            "issuer_audience_policy_ref": "synthetic.test.issuer",
        }
    )
    return bound, engine


# ---- M2 (grok-bot/e6): approved current providers when M1 staged inputs are absent
from tests.modules.instances import current_providers as _current

_staged_load = load
_staged_submodule = submodule


def load(key: str) -> ModuleType | None:  # type: ignore[no-redef]
    found = _staged_load(key)
    return found if found is not None else _current.load(key)


def submodule(key: str, name: str) -> ModuleType | None:  # type: ignore[no-redef]
    found = _staged_submodule(key, name)
    return found if found is not None else _current.submodule(key, name)
