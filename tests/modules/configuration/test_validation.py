"""Schema/data boundaries; values are ephemeral SYNTHETIC examples only."""

import copy

import pytest
from pydantic import ValidationError

from ferx.modules.configuration.types import Schema, bounded_json
from ferx.modules.configuration.validation import check_schema, validate
from tests.modules.configuration.test_application import (
    credentials,
    rejected,
    schema,
    service,
    stage_request,
    successful,
)


@pytest.mark.parametrize(
    "candidate,rule",
    [
        ({"count": True, "label": "x"}, "type"),
        ({"count": "2", "label": "x"}, "type"),
        ({"count": 0, "label": "x"}, "range"),
        ({"count": 11, "label": "x"}, "range"),
        ({"count": 1}, "required"),
        ({"count": 1, "label": ""}, "length"),
        ({"count": 1, "label": "x" * 21}, "length"),
        ({"count": 1, "label": "x", "features": [1]}, "type"),
        ({"count": 1, "label": "x", "features": [True] * 5}, "items"),
        (
            {"count": 1, "label": "x", "password": "SYNTHETIC_PRIVATE"},
            "additionalProperties",
        ),
    ],
)
def test_invalid_values_reject_without_returning_values(candidate, rule):
    violations = validate(schema(), candidate)
    assert any(rule in v for v in violations)
    assert "SYNTHETIC_PRIVATE" not in repr(violations)
    app, _, store = service()
    result = successful(
        app.validate_configuration(
            {
                **credentials(),
                "module_id": "A",
                "config_key": "settings",
                "schema_version": "1.0",
                "candidate": candidate,
            }
        )
    )
    assert result["decision"] == "INVALID" and not store.configs
    assert "SYNTHETIC_PRIVATE" not in repr(result)


@pytest.mark.parametrize(
    "extra",
    [
        {"$ref": "https://example.invalid/schema"},
        {"$ref": "file:///etc/passwd"},
        {"$ref": "#/$defs/node"},
        {"$schema": "unknown"},
        {"additionalProperties": True},
        {"required": ["undeclared"]},
        {"required": [True]},
        {"minimum": True},
        {"enum": []},
    ],
)
def test_unsupported_or_malformed_schema_is_closed(extra):
    data = schema().model_dump()
    data["document"].update(extra)
    with pytest.raises(ValueError):
        check_schema(Schema.model_validate(data))


@pytest.mark.parametrize(
    "name",
    [
        "pwd",
        "passwd",
        "api_key",
        "authorization",
        "secret_ref",
        "credentials",
        "connection_string",
    ],
)
def test_schema_cannot_hide_secret_aliases_or_unapproved_refs(name):
    data = schema().model_dump()
    data["document"]["properties"][name] = {"type": "string", "maxLength": 128}
    data["nonsecret_fields"] = [*data["nonsecret_fields"], name]
    with pytest.raises(ValueError):
        check_schema(Schema.model_validate(data))


@pytest.mark.parametrize(
    "value",
    [float("nan"), float("inf"), {1: "x"}, [None] * 1025, "x" * 1048577, (1, 2)],
)
def test_json_nonfinite_unbounded_or_nonjson_values_rejected(value):
    with pytest.raises(ValueError):
        bounded_json(value)


def test_json_depth_is_bounded_before_recursive_validation():
    value = 1
    for _ in range(18):
        value = {"child": value}
    with pytest.raises(ValueError):
        bounded_json(value)


def test_nested_object_is_closed_and_enum_does_not_coerce_bool_to_int():
    data = schema().model_dump()
    data["document"]["properties"]["count"]["enum"] = [2]
    assert validate(Schema.model_validate(data), {"count": True, "label": "x"}) == (
        "$.count:type",
    )
    assert "$.count:enum" in validate(
        Schema.model_validate(data), {"count": 3, "label": "x"}
    )
    data["document"]["properties"]["features"]["items"] = {
        "type": "object",
        "properties": {"visible": {"type": "boolean"}},
        "additionalProperties": False,
        "required": ["visible"],
    }
    s = Schema.model_validate(data)
    assert (
        validate(s, {"count": 2, "label": "x", "features": [{"visible": True}]}) == ()
    )
    assert validate(
        s, {"count": 2, "label": "x", "features": [{"visible": True, "unexpected": 1}]}
    )


@pytest.mark.parametrize(
    "fault",
    [
        {"validation_scope": "STRUCTURE_ONLY"},
        {"tenant_id": "22222222-2222-4222-8222-222222222222"},
        {"schema_version": "2.0"},
        {"validator_version": "custom"},
        {"payload_digest": "f" * 64},
    ],
)
def test_stage_requires_exact_bound_validation_receipt_and_current_l_read(fault):
    app, providers, store = service()
    req = stage_request(providers)
    req["validation_receipt"].update(fault)
    rejected(app.stage_configuration(req), "VALIDATION_FAILED")
    assert not store.configs and not store.requests


def test_stage_revalidates_after_receipt_not_just_client_structure_claim():
    app, providers, store = service()
    req = stage_request(providers)
    original = providers.snapshots[providers.reference.values_ref]
    providers.snapshots[providers.reference.values_ref] = {
        **original.model_dump(),
        "current": False,
    }
    rejected(app.stage_configuration(req), "DEPENDENCY_UNAVAILABLE")
    assert not store.configs


def test_schema_tamper_inside_frozen_record_is_rechecked():
    app, providers, store = service()
    original = providers.schemas["A", "settings", "1.0"]
    original.document["additionalProperties"] = True
    rejected(app.stage_configuration(stage_request(providers)), "SCHEMA_INCOMPATIBLE")
    assert not store.configs


def test_context_nonbool_and_schema_missing_field_classification_rejected():
    app, providers, store = service()
    providers.context = {**providers.context.model_dump(), "revoked": 0}
    result = app.get_schema(
        {
            **credentials(),
            "module_id": "A",
            "config_key": "settings",
            "schema_version": "1.0",
        }
    )
    rejected(result, "VALIDATION_FAILED")
    assert not store.configs
    data = copy.deepcopy(schema().model_dump())
    data["nonsecret_fields"] = ["count"]
    with pytest.raises(ValueError):
        check_schema(Schema.model_validate(data))
    with pytest.raises(ValidationError):
        Schema.model_validate({**data, "nonsecret_fields": ["count", "count"]})
