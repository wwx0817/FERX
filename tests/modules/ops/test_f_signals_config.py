"""F-owned ops.signals schema and ValuesRef against the self-verified G f356 (acd3 bytes).

Label REAL_PROVIDER_OFFLINE: G f35691b1 code (hash-verified, private alias)
checks the F schema (``check_schema``, ``ConsumerCatalog``), validates the
values document, recomputes the digest and binds the snapshot through G's own
``_values_snapshot``; no database. Pure-F shape tests run everywhere.
"""

from __future__ import annotations

import copy
import uuid

import pytest

from ferx.modules.ops.signals_config import (
    F_SIGNALS_VALUES_ID,
    FOpsSignalsValues,
    f_ops_signals_schema,
    f_ops_signals_values,
    f_ops_signals_values_ref,
    values_digest,
)
from tests.modules.ops import peer_self_verified as sv
from tests.modules.ops.g_peer import CREDENTIALS, g_app


def _g(name: str):  # type: ignore[no-untyped-def]
    module = sv.submodule("G", name)
    if module is None:
        pytest.skip("NOT_RUN: self-verified G f356 input unavailable")
    return module


class _Ctx:
    tenant_id = uuid.uuid4()


def test_synthetic_schema_is_closed_and_ref_is_stable() -> None:
    schema = f_ops_signals_schema()
    document = schema["document"]
    assert document["additionalProperties"] is False  # type: ignore[index]
    assert set(schema["nonsecret_fields"]) == set(document["properties"])  # type: ignore[arg-type,index]
    assert schema["schema_version"] == "f.ops.signals.m1-proposed"
    ref = f_ops_signals_values_ref()
    assert ref["values_ref"] == F_SIGNALS_VALUES_ID
    assert uuid.UUID(F_SIGNALS_VALUES_ID).version == 4
    assert ref == f_ops_signals_values_ref()
    assert ref["payload_digest"] == values_digest(f_ops_signals_values())
    # Callers get copies; the immutable body cannot be changed through them.
    values = f_ops_signals_values()
    values["diagnostic_retention_days"] = 30
    assert f_ops_signals_values()["diagnostic_retention_days"] == 7


def test_synthetic_values_port_answers_only_the_exact_reference() -> None:
    port = FOpsSignalsValues()
    ref = f_ops_signals_values_ref()
    snap = port.read(_Ctx(), "F", "ops.signals", "f.ops.signals.m1-proposed", ref)
    assert snap["values"] == f_ops_signals_values() and snap["current"] is True
    for bad in (
        {**ref, "values_revision": 2},
        {**ref, "payload_digest": "a" * 64},
        {**ref, "values_ref": str(uuid.uuid4())},
    ):
        with pytest.raises(LookupError):
            port.read(_Ctx(), "F", "ops.signals", "f.ops.signals.m1-proposed", bad)
    with pytest.raises(LookupError):
        port.read(_Ctx(), "F", "ops.telemetry", "f.ops.signals.m1-proposed", ref)


def test_real_provider_offline_g_acd3_accepts_schema_values_and_ref() -> None:
    """REAL_PROVIDER_OFFLINE: G acd3 subset validator, catalog, digest, models."""

    types, validation = _g("types"), _g("validation")
    catalog = _g("consumer_catalog")
    schema = types.Schema.model_validate(f_ops_signals_schema())
    validation.check_schema(schema)
    built = catalog.ConsumerCatalog(configuration_schemas=(schema,))
    assert built is not None
    values = f_ops_signals_values()
    assert validation.validate(schema, values) == ()
    ref = types.ValuesRef.model_validate(f_ops_signals_values_ref())
    assert types.digest(values) == ref.payload_digest
    snap = types.ValuesSnapshot.model_validate(
        FOpsSignalsValues().read(
            _Ctx(), "F", "ops.signals", "f.ops.signals.m1-proposed", ref
        )
    )
    assert snap.reference == ref and snap.current is True


def test_real_provider_offline_g_acd3_rejects_tampered_values() -> None:
    types, validation = _g("types"), _g("validation")
    schema = types.Schema.model_validate(f_ops_signals_schema())
    base = f_ops_signals_values()
    tampered = []
    for key, value in (
        ("diagnostic_retention_days", 31),
        ("data_origin", "CUSTOMER"),
        ("statuses", ["UP", "HEALTHY"]),
        ("extra", "x"),
    ):
        body = copy.deepcopy(base)
        body[key] = value
        tampered.append(body)
    owners = copy.deepcopy(base)
    owners["owners"]["B"] = "OBSERVE"  # type: ignore[index]
    tampered.append(owners)
    for body in tampered:
        assert validation.validate(schema, body) != ()
    secret = f_ops_signals_schema()
    secret["document"]["properties"]["api_token"] = {  # type: ignore[index]
        "type": "string",
        "maxLength": 8,
    }
    secret["nonsecret_fields"] = [*secret["nonsecret_fields"], "api_token"]  # type: ignore[misc]
    with pytest.raises(ValueError):
        validation.check_schema(types.Schema.model_validate(secret))


def test_real_provider_offline_g_acd3_binds_values_snapshot() -> None:
    """G's own ``_values_snapshot`` binds the F reference (digest + validate)."""

    types = _g("types")
    app = g_app(None, str(uuid.uuid4()), str(uuid.uuid4()))
    if app is None:
        pytest.skip("NOT_RUN: self-verified G f356 input unavailable")
    schema = types.Schema.model_validate(f_ops_signals_schema())
    ref = types.ValuesRef.model_validate(f_ops_signals_values_ref())
    context = types.Context.model_validate(
        app._identity.verify(None)  # type: ignore[attr-defined]
    )
    snap = app._values_snapshot(  # type: ignore[attr-defined]
        context, "F", "ops.signals", schema, ref
    )
    assert snap.values == f_ops_signals_values()
    wrong = types.ValuesRef.model_validate(
        {**f_ops_signals_values_ref(), "values_revision": 2}
    )
    with pytest.raises(Exception):  # noqa: B017 -- G Rejection, private alias
        app._values_snapshot(context, "F", "ops.signals", schema, wrong)  # type: ignore[attr-defined]


def test_real_provider_offline_g_acd3_labels_f_values_as_f() -> None:
    """G acd3 relabels the exact F/ops.signals snapshot SYNTHETIC_F (the old
    L label was the reported gap) and binds validation as BOUND_F_SNAPSHOT,
    through G's public ``validate_configuration``."""

    types = _g("types")
    app = g_app(None, str(uuid.uuid4()), str(uuid.uuid4()))
    if app is None:
        pytest.skip("NOT_RUN: self-verified G f356 input unavailable")
    schema = types.Schema.model_validate(f_ops_signals_schema())
    ref = types.ValuesRef.model_validate(f_ops_signals_values_ref())
    context = types.Context.model_validate(
        app._identity.verify(None)  # type: ignore[attr-defined]
    )
    snap = app._values_snapshot(  # type: ignore[attr-defined]
        context, "F", "ops.signals", schema, ref
    )
    assert snap.source_kind == "SYNTHETIC_F_IMMUTABLE_VALUES"
    result = app.validate_configuration(  # type: ignore[attr-defined]
        {
            **CREDENTIALS,
            "module_id": "F",
            "config_key": "ops.signals",
            "schema_version": "f.ops.signals.m1-proposed",
            "candidate": f_ops_signals_values(),
            "reference": f_ops_signals_values_ref(),
        }
    )
    data = getattr(result, "data", None)
    assert isinstance(data, dict), result
    assert data["decision"] == "VALID"
    assert data["validation_scope"] == "BOUND_F_SNAPSHOT"
    receipt = types.BoundValidation.model_validate(data["validation_receipt"])
    assert receipt.payload_digest == f_ops_signals_values_ref()["payload_digest"]
    assert getattr(result, "runtime_authorization", None) is False


def test_real_provider_offline_g_acd3_f_label_cannot_describe_l() -> None:
    types = _g("types")
    raw = FOpsSignalsValues().read(
        _Ctx(),
        "F",
        "ops.signals",
        "f.ops.signals.m1-proposed",
        f_ops_signals_values_ref(),
    )
    raw.update(
        source_kind="SYNTHETIC_F_IMMUTABLE_VALUES",
        module_id="L",
        config_key="instance.profile",
    )
    with pytest.raises(ValueError):
        types.ValuesSnapshot.model_validate(raw)


def test_pin_consistency_offline_common_441_pins_f_owner_files() -> None:
    """PIN_CONSISTENCY_OFFLINE: COMMON fc86 FIXED_READONLY_FILES["F"] equals the
    bytes in this tree and PROVIDER_SOURCES["F"] names 6e4881b8. A later edit
    of a pinned F file must fail here until COMMON re-pins."""

    import hashlib
    import pathlib

    pins = sv.common_pins()
    if pins is None:
        pytest.skip("NOT_RUN: self-verified COMMON fc86 input unavailable")
    sources = pins["PROVIDER_SOURCES"]
    assert sources["F"] == "6e4881b8138b360d60235c66c4d3d2c38e13d704"  # type: ignore[index]
    pinned = pins["FIXED_READONLY_FILES"]["F"]  # type: ignore[index]
    assert set(pinned) == {
        "ferx/modules/ops/__init__.py",
        "ferx/modules/ops/signals_config.py",
    }
    root = pathlib.Path(__file__).resolve().parents[3] / "src"
    for relative, digest in pinned.items():
        assert hashlib.sha256((root / relative).read_bytes()).hexdigest() == digest
