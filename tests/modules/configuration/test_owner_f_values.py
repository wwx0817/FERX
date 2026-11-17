"""Consume F's exact owned Schema/ValuesRef, with real G validation boundaries."""

import copy
import hashlib
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from ferx.modules.configuration.types import Schema, ValuesRef, ValuesSnapshot, digest
from ferx.modules.configuration.values_adapter import LValuesAdapter


def owner_f():
    root = os.environ.get("FERX_F_FIXED_SOURCE_ROOT")
    if not root:
        pytest.skip("NOT_RUN: exact self-verified F owner input is required")
    file = Path(root) / "src/ferx/modules/ops/signals_config.py"
    assert (
        hashlib.sha256(file.read_bytes()).hexdigest()
        == "e4c7b98a5c47025f24a0adff1af96e36be64db86831e8122c4daa58d084ed5b6"
    )
    spec = importlib.util.spec_from_file_location("ferx_verified_f_signals", file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fixed_owner_f_schema_ref_and_source_label_are_exact():
    f = owner_f()
    schema = Schema.model_validate(f.f_ops_signals_schema())
    ref = ValuesRef.model_validate(f.f_ops_signals_values_ref())
    tenant = uuid4()
    adapter = LValuesAdapter(f.FOpsSignalsValues())
    snapshot = adapter.read(
        SimpleNamespace(tenant_id=tenant),
        "F",
        "ops.signals",
        schema.schema_version,
        ref,
    )
    assert snapshot.source_kind == "SYNTHETIC_F_IMMUTABLE_VALUES"
    assert snapshot.values == f.f_ops_signals_values()
    assert digest(snapshot.values) == ref.payload_digest
    assert snapshot.reference == ref
    assert snapshot.values["data_origin"] == "SYNTHETIC"


@pytest.mark.parametrize(
    "change", ["tenant", "digest", "reference", "current", "schema", "owner_tag"]
)
def test_fixed_f_owner_binding_tampering_is_rejected(change):
    f = owner_f()
    tenant = uuid4()
    ref = ValuesRef.model_validate(f.f_ops_signals_values_ref())
    context = SimpleNamespace(tenant_id=tenant)
    raw = f.FOpsSignalsValues().read(
        context, "F", "ops.signals", f.F_SIGNALS_SCHEMA_VERSION, ref
    )
    raw = copy.deepcopy(raw)
    if change == "tenant":
        raw["tenant_id"] = str(uuid4())
    elif change == "digest":
        raw["values"]["diagnostic_retention_days"] = 8
    elif change == "reference":
        raw["reference"]["values_ref"] = str(uuid4())
    elif change == "current":
        raw["current"] = False
    elif change == "schema":
        raw["schema_version"] = "different"
    else:
        raw["source_kind"] = "SYNTHETIC_F_IMMUTABLE_VALUES"
        raw["module_id"] = "L"
    provider = SimpleNamespace(read=lambda *args: raw)
    with pytest.raises(ValueError):
        LValuesAdapter(provider).read(
            context, "F", "ops.signals", f.F_SIGNALS_SCHEMA_VERSION, ref
        )


def test_f_source_tag_cannot_describe_an_l_snapshot():
    f = owner_f()
    ref = ValuesRef.model_validate(f.f_ops_signals_values_ref())
    raw = f.FOpsSignalsValues().read(
        SimpleNamespace(tenant_id=uuid4()),
        "F",
        "ops.signals",
        f.F_SIGNALS_SCHEMA_VERSION,
        ref,
    )
    raw.update(
        source_kind="SYNTHETIC_F_IMMUTABLE_VALUES",
        module_id="L",
        config_key="instance.profile",
    )
    with pytest.raises(ValueError, match="F values source"):
        ValuesSnapshot.model_validate(raw)
