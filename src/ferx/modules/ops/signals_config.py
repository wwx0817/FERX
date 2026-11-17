"""F-owned closed ``ops.signals`` configuration body for G (G 9ab41ccb).

G 9ab4 registers exactly one F configuration schema and needs the owner's
closed document plus an immutable ValuesRef body. This module is that owner
input; it does not import G. ``f_ops_signals_schema()`` is the G ``Schema``
payload (validator subset ``g.schema.subset.v1-proposed``: closed objects,
bounded strings/arrays/enums, no secret-like names, complete nonsecret field
classification). ``f_ops_signals_values()`` is the one immutable DEV values
document, ``f_ops_signals_values_ref()`` its ValuesRef (fixed UUIDv4, revision
1, G canonical sha256 digest) and ``FOpsSignalsValues`` a ValuesPort that
answers only that exact reference.

data_origin is SYNTHETIC: these are DEV defaults, not customer configuration.
G names the snapshot source ``SYNTHETIC_L_IMMUTABLE_VALUES`` (a G literal); F
reuses it verbatim and reports the naming as a G gap.
"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from collections.abc import Mapping

F_SIGNALS_MODULE = "F"
F_SIGNALS_KEY = "ops.signals"
F_SIGNALS_SCHEMA_VERSION = "f.ops.signals.m1-proposed"
F_SIGNALS_CONTRACT = "0.1.0-proposed"
F_SIGNALS_VALIDATOR = "g.schema.subset.v1-proposed"
F_SIGNALS_VALUES_ID = "d10742ed-3213-4106-bbad-5e2fdd63e29e"
F_SIGNALS_VALUES_REVISION = 1
G_VALUES_SOURCE_KIND = "SYNTHETIC_L_IMMUTABLE_VALUES"

F_SIGNAL_OWNERS = ("A", "C", "D", "G", "L")
F_SIGNAL_STATUSES = ("UP", "DEGRADED", "UNAVAILABLE", "NOT_CHECKED")
F_SIGNAL_SOURCES = ("NOT_MEASURED", "SIMULATED", "SYNTHETIC")


def _enum(values: tuple[str, ...]) -> dict[str, object]:
    return {
        "type": "string",
        "enum": list(values),
        "minLength": 1,
        "maxLength": max(len(v) for v in values),
    }


def _document() -> dict[str, object]:
    owners = {owner: _enum(("OBSERVE", "IGNORE")) for owner in F_SIGNAL_OWNERS}
    properties: dict[str, object] = {
        "signal_set": _enum(("f.ops.signals.m1",)),
        "owners": {
            "type": "object",
            "properties": owners,
            "required": list(F_SIGNAL_OWNERS),
            "additionalProperties": False,
        },
        "statuses": {
            "type": "array",
            "items": _enum(F_SIGNAL_STATUSES),
            "minItems": 1,
            "maxItems": len(F_SIGNAL_STATUSES),
        },
        "measurement_sources": {
            "type": "array",
            "items": _enum(F_SIGNAL_SOURCES),
            "minItems": 1,
            "maxItems": len(F_SIGNAL_SOURCES),
        },
        "diagnostic_retention_days": {
            "type": "integer",
            "minimum": 1,
            "maximum": 30,
        },
        "data_origin": _enum(("SYNTHETIC",)),
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_DOCUMENT = _document()
_VALUES: dict[str, object] = {
    "signal_set": "f.ops.signals.m1",
    "owners": {owner: "OBSERVE" for owner in F_SIGNAL_OWNERS},
    "statuses": list(F_SIGNAL_STATUSES),
    "measurement_sources": list(F_SIGNAL_SOURCES),
    "diagnostic_retention_days": 7,
    "data_origin": "SYNTHETIC",
}


def f_ops_signals_schema() -> dict[str, object]:
    """The G ``Schema`` payload for (F, ops.signals, f.ops.signals.m1-proposed)."""

    return {
        "module_id": F_SIGNALS_MODULE,
        "config_key": F_SIGNALS_KEY,
        "schema_version": F_SIGNALS_SCHEMA_VERSION,
        "contract_version": F_SIGNALS_CONTRACT,
        "validator_version": F_SIGNALS_VALIDATOR,
        "document": copy.deepcopy(_DOCUMENT),
        "nonsecret_fields": sorted(_DOCUMENT["properties"]),  # type: ignore[call-overload]
    }


def f_ops_signals_values() -> dict[str, object]:
    """The one immutable DEV values document (data_origin SYNTHETIC)."""

    return copy.deepcopy(_VALUES)


def values_digest(value: object) -> str:
    """G canonical digest: sorted keys, compact separators, UTF-8, no NaN."""

    text = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(text.encode()).hexdigest()


def f_ops_signals_values_ref() -> dict[str, object]:
    """The G ``ValuesRef`` body for the immutable values document."""

    return {
        "values_ref": F_SIGNALS_VALUES_ID,
        "values_revision": F_SIGNALS_VALUES_REVISION,
        "payload_digest": values_digest(_VALUES),
    }


def _field(value: object, name: str) -> object:
    if isinstance(value, Mapping):
        return value.get(name)
    return getattr(value, name, None)


def _same_ref(reference: object) -> bool:
    expected = f_ops_signals_values_ref()
    got = {name: _field(reference, name) for name in expected}
    if isinstance(got["values_ref"], uuid.UUID):
        got["values_ref"] = str(got["values_ref"])
    return got == expected


class FOpsSignalsValues:
    """G ``ValuesPort`` answering only the exact F ops.signals reference."""

    def read(
        self,
        context: object,
        module_id: str,
        config_key: str,
        schema_version: str,
        reference: object,
    ) -> dict[str, object]:
        tenant = _field(context, "tenant_id")
        if (
            tenant is None
            or (module_id, config_key, schema_version)
            != (F_SIGNALS_MODULE, F_SIGNALS_KEY, F_SIGNALS_SCHEMA_VERSION)
            or not _same_ref(reference)
        ):
            raise LookupError("F_SIGNALS_VALUES_NOT_FOUND")
        return {
            "source_kind": G_VALUES_SOURCE_KIND,
            "tenant_id": str(tenant),
            "module_id": F_SIGNALS_MODULE,
            "config_key": F_SIGNALS_KEY,
            "schema_version": F_SIGNALS_SCHEMA_VERSION,
            "reference": f_ops_signals_values_ref(),
            "values": f_ops_signals_values(),
            "current": True,
        }
