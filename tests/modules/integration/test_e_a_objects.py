"""E object reference / revision via A's approved read-only input (GAP-E-A-01).

Labels: SYNTHETIC tests use SYNTHETIC_TEST_FIXTURE_A readers. A_VERIFIED_INPUT
tests run A's approved source 2babba72 bytes from the coordinator's verified
read-only input (hash-checked); absent input is NOT_RUN, never PASS. No DB.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import uuid
import zipfile
from types import SimpleNamespace

import pytest

from ferx.modules.integration.a_objects import (
    A_DENIED,
    A_NOT_VISIBLE,
    A_OK,
    A_REF_INVALID,
    A_UNAVAILABLE,
    AObjectRevisionPort,
    a_object_ref,
)

# ---------------------------------------------------------------- verified A input

A_INPUT_ZIP = pathlib.Path(
    "/output/VERIFIED-PEER-INPUTS-20261009/APPROVED-AHIJK-M1-EXACT-INPUTS.zip"
)
A_INPUT_ZIP_SHA256 = "aae1e63a27c5fde4a12dcb7d021d4ba08c7f12202010ba44b1f08d514a36feba"
A_SOURCE = "2babba7226540ed2ea1f81648200019287a8a8b9"
_A_PACKAGE = "ferx.modules.data"


def _load_verified_a() -> SimpleNamespace | None:
    """A_VERIFIED_INPUT: load A's approved bytes read-only, or None (NOT_RUN).

    The zip and every A source file are checked against the coordinator's
    hashes; A is loaded under its own package name only for the duration of
    the import, then the base package is restored. Nothing is written to the
    E branch.
    """

    path = pathlib.Path(os.environ.get("FERX_A_VERIFIED_INPUT", str(A_INPUT_ZIP)))
    if not path.is_file():
        return None
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != A_INPUT_ZIP_SHA256:
        return None
    prefix = "A/src/ferx/modules/data/"
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        manifest = json.loads(archive.read("SOURCE_MANIFEST.json"))
        record = json.loads(archive.read("A/COORDINATOR.T04.json"))
        if (
            record.get("decision") != "APPROVED"
            or record.get("source_commit") != A_SOURCE
        ):
            return None
        files = {}
        for name in archive.namelist():
            if name.startswith(prefix) and name.endswith(".py"):
                body = archive.read(name)
                if hashlib.sha256(body).hexdigest() != manifest.get(name):
                    return None
                files[name[len(prefix) :]] = body
    import ferx.modules as modules_pkg

    saved = {
        key: value
        for key, value in sys.modules.items()
        if key == _A_PACKAGE or key.startswith(_A_PACKAGE + ".")
    }
    saved_attr = getattr(modules_pkg, "data", None)
    with tempfile.TemporaryDirectory(prefix="ferx-a-verified-") as tmp:
        target = pathlib.Path(tmp) / "data"
        target.mkdir()
        for name, body in files.items():
            (target / name).write_bytes(body)
        for key in saved:
            del sys.modules[key]
        try:
            spec = importlib.util.spec_from_file_location(
                _A_PACKAGE,
                target / "__init__.py",
                submodule_search_locations=[str(target)],
            )
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            sys.modules[_A_PACKAGE] = module
            spec.loader.exec_module(module)
            loaded = SimpleNamespace(
                service=module.DataModuleService,
                asset=module.KnownAssetRecord,
                context=module.TrustedContext,
                source=A_SOURCE,
            )
        finally:
            for key in [
                k
                for k in sys.modules
                if k == _A_PACKAGE or k.startswith(_A_PACKAGE + ".")
            ]:
                del sys.modules[key]
            sys.modules.update(saved)
            if saved_attr is None:
                if hasattr(modules_pkg, "data"):
                    delattr(modules_pkg, "data")
            else:
                modules_pkg.data = saved_attr
    return loaded


VERIFIED_A = _load_verified_a()
needs_a = pytest.mark.skipif(
    VERIFIED_A is None, reason="NOT_RUN: verified A input not present"
)


def _a_port(
    tenant: str,
    assets: dict[str, int],
    *,
    owner: str | None = None,
    decision: str = "ALLOW",
) -> AObjectRevisionPort:
    """A_VERIFIED_INPUT service with SYNTHETIC_TEST_FIXTURE_A_PORTS.

    A's own D/G/L availability flags and decision callback are A-level test
    fixtures (A is original-M1 fixture/read-only); they are not D approval.
    """

    assert VERIFIED_A is not None
    records = {
        asset: VERIFIED_A.asset(
            asset_id=asset,
            tenant_id=owner or tenant,
            source_id=str(uuid.uuid4()),
            revision=revision,
        )
        for asset, revision in assets.items()
    }
    service = VERIFIED_A.service(
        d_available=True,
        g_available=True,
        g_module_enabled=True,
        l_available=True,
        l_configured_tenants={tenant},
        d_decision_callback=lambda _ctx, _action, _ref: decision,
        known_assets=records,
    )
    return AObjectRevisionPort(
        service, lambda t, p: VERIFIED_A.context(tenant_id=t, principal_id=p)
    )


class _Err:
    def __init__(self, code: str) -> None:
        self.code = code


class _Rec:
    def __init__(self, asset_id: str, tenant_id: str, revision: object) -> None:
        self.asset_id, self.tenant_id, self.revision = asset_id, tenant_id, revision


class _Reader:
    """SYNTHETIC_TEST_FIXTURE_A: returns a preset (record, error) pair."""

    def __init__(self, reply: object = None, fail: bool = False) -> None:
        self.reply, self.fail = reply, fail

    def get_asset(self, enterprise_id: str, asset_id: str, context: object) -> object:
        del enterprise_id, asset_id, context
        if self.fail:
            raise RuntimeError("A down")
        return self.reply


def test_synthetic_a_object_port_maps_every_outcome_closed() -> None:
    tenant, principal, asset = (str(uuid.uuid4()) for _ in range(3))
    ref = a_object_ref(asset)

    def port(reply: object = None, fail: bool = False) -> AObjectRevisionPort:
        return AObjectRevisionPort(_Reader(reply, fail), lambda t, p: (t, p))

    ok = port((_Rec(asset, tenant, 3), None)).resolve(tenant, principal, ref)
    assert (ok.code, ok.asset_id, ok.revision) == (A_OK, asset, "a-r3")
    for bad_ref in ("synthetic-order-1", f"a.asset:{asset.upper()}", "a.asset:", 7):
        assert port().resolve(tenant, principal, bad_ref).code == A_REF_INVALID  # type: ignore[arg-type]
    assert (
        port((None, _Err("RESOURCE_NOT_VISIBLE"))).resolve(tenant, principal, ref).code
        == A_NOT_VISIBLE
    )
    assert (
        port((None, _Err("PERMISSION_DENIED"))).resolve(tenant, principal, ref).code
        == A_DENIED
    )
    for reply in ((None, _Err("DEPENDENCY_UNAVAILABLE")), None, (1, 2, 3)):
        assert port(reply).resolve(tenant, principal, ref).code == A_UNAVAILABLE
    assert port(fail=True).resolve(tenant, principal, ref).code == A_UNAVAILABLE
    for record in (
        _Rec(asset, str(uuid.uuid4()), 1),
        _Rec(str(uuid.uuid4()), tenant, 1),
        _Rec(asset, tenant, "1"),
        _Rec(asset, tenant, 0),
    ):
        assert (
            port((record, None)).resolve(tenant, principal, ref).code == A_NOT_VISIBLE
        )
    missing = AObjectRevisionPort(None, None)
    assert not missing.available()
    assert missing.resolve(tenant, principal, ref).code == A_UNAVAILABLE


@needs_a
def test_a_verified_input_resolves_revision_and_conceals_foreign() -> None:
    tenant, principal, asset = (str(uuid.uuid4()) for _ in range(3))
    ok = _a_port(tenant, {asset: 2}).resolve(tenant, principal, a_object_ref(asset))
    assert (ok.code, ok.revision) == (A_OK, "a-r2")
    unknown = _a_port(tenant, {}).resolve(tenant, principal, a_object_ref(asset))
    assert unknown.code == A_NOT_VISIBLE
    foreign = _a_port(tenant, {asset: 1}, owner=str(uuid.uuid4()))
    assert foreign.resolve(tenant, principal, a_object_ref(asset)).code == A_NOT_VISIBLE
    denied = _a_port(tenant, {asset: 1}, decision="DENY")
    assert denied.resolve(tenant, principal, a_object_ref(asset)).code == A_DENIED
    unavailable = _a_port(tenant, {asset: 1}, decision="UNKNOWN")
    assert (
        unavailable.resolve(tenant, principal, a_object_ref(asset)).code
        == A_UNAVAILABLE
    )
    other = str(uuid.uuid4())
    misconfigured = _a_port(tenant, {asset: 1}).resolve(
        other, principal, a_object_ref(asset)
    )
    assert (
        misconfigured.code == A_UNAVAILABLE
    )  # A: tenant not configured / enterprise mismatch
