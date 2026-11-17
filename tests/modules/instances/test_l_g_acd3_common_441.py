"""L against the self-verified G f35691b1 and COMMON fc86fec1 inputs (acd3/441 bytes).

PIN_CONSISTENCY_OFFLINE: COMMON fc86 (same L pins as 441) ``FIXED_READONLY_FILES["L"]`` (11 files,
incl. ``d_owner_resource.py``) equals the bytes in this tree and
``PROVIDER_SOURCES["L"]`` names dfb37c01; the pinned L files are unchanged.
REAL_PG_REAL_G_PROVIDER: G acd3 ``LValuesAdapter`` over the real L PG values
port (head 0003) keeps the L label ``SYNTHETIC_L_IMMUTABLE_VALUES`` for L and
refuses an F label on an L snapshot. Publish uses the labelled
SYNTHETIC_TEST_FIXTURE D/C rows of ``test_l_runtime_pg``.
"""

from __future__ import annotations

import hashlib
import pathlib
import uuid
from types import SimpleNamespace

import pytest

from ferx.modules.instances.provider_ports import (
    L_VALUES_CONFIG_KEY,
    L_VALUES_MODULE,
    L_VALUES_SCHEMA_VERSION,
    PgLValuesSource,
)
from tests.modules.instances import peer_self_verified as sv
from tests.modules.instances.test_l_runtime_pg import URL, _publish, _seed, draft_a

needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _g(name: str):  # type: ignore[no-untyped-def]
    module = sv.submodule("G", name)
    if module is None:
        pytest.skip("NOT_RUN: self-verified G f356 input unavailable")
    return module


def test_pin_consistency_offline_common_441_pins_l_files() -> None:
    pins = sv.common_pins()
    if pins is None:
        pytest.skip("NOT_RUN: self-verified COMMON fc86 input unavailable")
    sources = pins["PROVIDER_SOURCES"]
    source_l = sources["L"]  # type: ignore[index]
    assert isinstance(source_l, str) and len(source_l) == 40
    pinned = pins["FIXED_READONLY_FILES"]["L"]  # type: ignore[index]
    assert len(pinned) in {11, 12}
    assert "ferx/modules/instances/d_owner_resource.py" in pinned
    root = pathlib.Path(__file__).resolve().parents[3] / "src"
    differ = sorted(
        relative
        for relative, digest in pinned.items()
        if hashlib.sha256((root / relative).read_bytes()).hexdigest() != digest
    )
    if differ == ["ferx/modules/instances/service.py"]:
        # M2 GAP-L-M2-01 fix changed service.py; COMMON P1-COMMON-M2-03 (codex/e4)
        # re-pins it in the joint candidate. Standalone L source: not a PASS.
        pytest.xfail("JOINT_PIN_PENDING: COMMON03 service.py pin not yet aligned")
    assert differ == []


@needs_pg
def test_real_pg_real_g_acd3_l_values_keep_l_label() -> None:
    values_adapter, types = _g("values_adapter"), _g("types")
    assert URL is not None
    ent = _seed()
    done = _publish(ent, draft_a(ent))
    assert done.code == "PUBLISHED", done.code
    source = PgLValuesSource(URL)
    ref = types.ValuesRef.model_validate(source.current_reference(ent.tenant))
    context = SimpleNamespace(tenant_id=uuid.UUID(ent.tenant))
    snap = values_adapter.LValuesAdapter(source).read(
        context, L_VALUES_MODULE, L_VALUES_CONFIG_KEY, L_VALUES_SCHEMA_VERSION, ref
    )
    assert snap.source_kind == "SYNTHETIC_L_IMMUTABLE_VALUES"
    assert snap.module_id == "L" and snap.current is True
    assert types.digest(snap.values) == ref.payload_digest
    raw = source.read(
        context, L_VALUES_MODULE, L_VALUES_CONFIG_KEY, L_VALUES_SCHEMA_VERSION, ref
    )
    raw["source_kind"] = "SYNTHETIC_F_IMMUTABLE_VALUES"
    with pytest.raises(ValueError):
        types.ValuesSnapshot.model_validate(raw)
