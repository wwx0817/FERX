"""Finite public schema registry for L and exact E connector inventories.

Connector keys are explicitly registered by the E owner; no wildcard approval.
L profile relational/routing rules remain the L owner's validation authority.
"""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from .types import ModuleDefinition, Registry, Schema
from .validation import check_schema

L_SCHEMA_VERSION = "l.instance.profile.m1-proposed"
E_CONNECTOR_KEY_PREFIX = "connector."
CONTRACT = "0.1.0-proposed"


def profile_schema() -> Schema:
    def string(length: int, nullable: bool = False) -> dict[str, object]:
        return {
            "type": ["string", "null"] if nullable else "string",
            "minLength": 1,
            "maxLength": length,
        }

    def enum(values: list[str]) -> dict[str, object]:
        return {**string(128), "enum": values}

    def closed(properties: Mapping[str, object]) -> dict[str, object]:
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }

    properties = {
        "tenant_id": string(36),
        "profile_id": string(36),
        "revision": {"type": "integer", "minimum": 1},
        "deployment_class": enum(["SYNTHETIC_DEV"]),
        "data_origin": enum(
            ["SYNTHETIC", "PUBLIC_REFERENCE", "ENTERPRISE_SUPPLIED_UNVERIFIED"]
        ),
        "display_name": string(80),
        "mode": enum(["AGENT_PLACEHOLDER", "BOT_PLACEHOLDER"]),
        "module_selection": closed(
            {key: enum(["SELECTED", "NOT_SELECTED"]) for key in "ABCDEFGHIJKL"}
        ),
        "responsibility_routes": {
            "type": "array",
            "maxItems": 1024,
            "items": closed(
                {
                    "route_id": string(64),
                    "subject_kind": string(64),
                    "principal_ref": string(128, True),
                    "post_ref": string(128, True),
                    "status": enum(
                        ["ASSIGNED", "PENDING_ASSIGNMENT", "REFERENCE_UNCONFIRMED"]
                    ),
                }
            ),
        },
        "term_examples": {
            "type": "array",
            "maxItems": 1024,
            "items": closed(
                {
                    "term_id": string(64),
                    "source_label": string(80),
                    "example_text": string(200),
                    "confirmation": enum(["EXAMPLE_UNCONFIRMED"]),
                    "data_origin": enum(["SYNTHETIC", "PUBLIC_REFERENCE"]),
                }
            ),
        },
    }
    schema = Schema.model_validate(
        {
            "module_id": "L",
            "config_key": "instance.profile",
            "schema_version": L_SCHEMA_VERSION,
            "contract_version": CONTRACT,
            "validator_version": "g.schema.subset.v1-proposed",
            "document": closed(properties),
            "nonsecret_fields": tuple(properties),
        }
    )
    check_schema(schema)
    return schema


class ConsumerCatalog:
    def __init__(
        self,
        *,
        modules: tuple[ModuleDefinition, ...] = (),
        connector_schemas: Mapping[UUID, Schema] | None = None,
        configuration_schemas: tuple[Schema, ...] = (),
    ) -> None:
        inventory = connector_schemas or {}
        if len(inventory) > 200:
            raise ValueError("bounded exact connector inventory required")
        schemas = [profile_schema()]
        for identifier, raw in inventory.items():
            if not isinstance(identifier, UUID) or identifier.version != 4:
                raise ValueError("exact UUIDv4 connector inventory required")
            schema = Schema.model_validate(raw)
            if (schema.module_id, schema.config_key, schema.contract_version) != (
                "E",
                E_CONNECTOR_KEY_PREFIX + str(identifier),
                CONTRACT,
            ):
                raise ValueError("connector schema binding mismatch")
            check_schema(schema)
            schemas.append(schema)
        # F owns the closed ops.signals document and immutable ValuesRef body.
        # G accepts one exact schema, never a wildcard or a guessed empty body.
        if len(configuration_schemas) > 1:
            raise ValueError("one exact F configuration schema required")
        for raw in configuration_schemas:
            schema = Schema.model_validate(raw)
            if (
                schema.module_id,
                schema.config_key,
                schema.schema_version,
                schema.contract_version,
            ) != ("F", "ops.signals", "f.ops.signals.m1-proposed", CONTRACT):
                raise ValueError("F configuration schema binding mismatch")
            check_schema(schema)
            schemas.append(schema)
        self._schemas: dict[tuple[str, str, str], Schema] = {
            (schema.module_id, schema.config_key, schema.schema_version): schema
            for schema in schemas
        }
        definitions: dict[str, ModuleDefinition] = {
            m.module_id: ModuleDefinition.model_validate(m) for m in modules
        }
        for module_id, keys, dependencies in [
            ("L", ["instance.profile"], ["C", "D", "G"]),
            ("F", ["ops.signals"], ["D", "G", "L"]),
            (
                "E",
                sorted(s.config_key for s in schemas if s.module_id == "E"),
                ["A", "C", "D", "G", "L"],
            ),
        ]:
            prior = definitions.get(module_id)
            registered = list(
                dict.fromkeys([*(prior.configuration_keys if prior else ()), *keys])
            )
            definitions[module_id] = ModuleDefinition.model_validate(
                {
                    "module_id": module_id,
                    "manifest_version": prior.manifest_version if prior else "0.1.0",
                    "contract_version": CONTRACT,
                    "capability_state": prior.capability_state
                    if prior
                    else "CONTRACT_ONLY",
                    "dependencies": tuple(dependencies),
                    "configuration_keys": tuple(registered),
                    "graph_confirmed": prior.graph_confirmed if prior else False,
                    "environment": "DEV",
                }
            )
        self._registry = Registry.model_validate(
            {
                "registry_version": "g.consumer.catalog.v1-proposed",
                "modules": tuple(definitions.values()),
            }
        )

    def registry(self) -> Registry:
        return Registry.model_validate(self._registry)

    def schema(self, module_id: str, config_key: str, version: str) -> Schema | None:
        return self._schemas.get((module_id, config_key, version))
