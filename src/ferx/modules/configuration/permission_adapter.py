"""G-owned finite permission metadata and current D RESTRICTED_DEV adapter.

Existing configuration UUIDs remain G's real row IDs. Creation, module and
registry permissions use the verified tenant namespace, distinguished by a
finite G object type per module; no UUID is derived from a caller's string.
A namespace grant covers its module's registered keys, never another module.
D ALLOW is not a C approval or an exemption from approval.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .dev import CALLERS, DevRuntimeAdmission
from .models import ConfigModel
from .ports import CatalogPort
from .types import Context, Operation, Permit, Registry, Revision, Schema


def _mapping(value: object) -> Mapping[str, object]:
    if isinstance(value, BaseModel):
        value = value.model_dump()
    if not isinstance(value, Mapping):
        raise TypeError("public provider result unavailable")
    return value


class GPermissionVocabulary:
    """Owner-published metadata, not identity, grants or approval policy."""

    def __init__(
        self,
        catalog: CatalogPort,
        schemas: tuple[Schema, ...],
        *,
        revision: int,
    ) -> None:
        self.revision: int = TypeAdapter[int](Revision).validate_python(revision)
        self._catalog, self._schemas = (
            catalog,
            tuple(Schema.model_validate(s) for s in schemas),
        )
        self.registry = Registry.model_validate(catalog.registry())
        modules = {m.module_id: m for m in self.registry.modules}
        keys = [(s.module_id, s.config_key, s.schema_version) for s in self._schemas]
        if (
            len(keys) > 200
            or len(set(keys)) != len(keys)
            or any(
                s.module_id not in modules
                or s.config_key not in modules[s.module_id].configuration_keys
                or catalog.schema(s.module_id, s.config_key, s.schema_version) != s
                for s in self._schemas
            )
        ):
            raise ValueError("exact bounded owner schema inventory required")
        self._fields: dict[str, tuple[str, ...]] = {}
        for module in self.registry.modules:
            fields = ["configuration_metadata", "configuration_version"]
            for raw in schemas:
                schema = Schema.model_validate(raw)
                if schema.module_id != module.module_id:
                    continue
                if (
                    schema.config_key not in module.configuration_keys
                    or catalog.schema(
                        module.module_id, schema.config_key, schema.schema_version
                    )
                    != schema
                ):
                    raise ValueError("current owner schema inventory required")
                fields.extend(schema.nonsecret_fields)
            self._fields[module.module_id] = tuple(dict.fromkeys(fields))

    def require_current(self) -> None:
        if self._catalog.registry() != self.registry or any(
            self._catalog.schema(s.module_id, s.config_key, s.schema_version) != s
            for s in self._schemas
        ):
            raise ValueError("G permission catalogue changed")

    def fields(self, module_id: str) -> tuple[str, ...]:
        return self._fields[module_id]

    def read_actions(self) -> dict[str, object]:
        self.require_current()
        actions: list[dict[str, object]] = []

        def add(
            kind: str, operation: str, effect: str, fields: tuple[str, ...]
        ) -> None:
            actions.append(
                {
                    "object_type": kind,
                    "action": "g." + operation,
                    "effect": effect,
                    "fields": fields,
                }
            )

        for operation in (
            "read_configuration",
            "stage_configuration",
            "activate_configuration",
            "rollback_configuration",
        ):
            add(
                "g.configuration",
                operation,
                "READ" if operation == "read_configuration" else "MUTATE",
                ("configuration_metadata", "configuration_version")
                if operation == "read_configuration"
                else ("configuration_metadata",),
            )
        add("g.registry", "describe_modules", "READ", ("module_definition",))
        for module in self.registry.modules:
            suffix = module.module_id.lower()
            add("g.module." + suffix, "get_module_state", "READ", ("module_state",))
            add("g.module." + suffix, "set_module_state", "MUTATE", ("module_state",))
            if not module.configuration_keys:
                continue
            kind = "g.configuration_namespace." + suffix
            for operation in (
                "get_schema",
                "validate_configuration",
                "read_configuration",
                "stage_configuration",
            ):
                add(
                    kind,
                    operation,
                    "MUTATE" if operation == "stage_configuration" else "READ",
                    ("configuration_metadata", "configuration_version")
                    if operation == "read_configuration"
                    else ("configuration_metadata",),
                )
            add(kind, "resolve_runtime_snapshot", "READ", self.fields(module.module_id))
        if len(actions) > 200:
            raise ValueError("bounded D vocabulary required")
        return {"revision": self.revision, "actions": actions}


class PostgresGPermissionResources:
    """Only G-owned metadata queries under current admission and FORCE RLS."""

    def __init__(
        self,
        admission: DevRuntimeAdmission,
        sessions: Callable[[], Session],
        vocabulary: GPermissionVocabulary,
    ) -> None:
        if not isinstance(admission, DevRuntimeAdmission):
            raise TypeError("current G DEV admission required")
        admission.require_current()
        self._admission, self._sessions, self._vocabulary = (
            admission,
            sessions,
            vocabulary,
        )
        self._modules = {m.module_id: m for m in vocabulary.registry.modules}

    def resolve_reference(
        self, tenant_id: UUID, context: object, resource_ref: str
    ) -> dict[str, object] | None:
        if _mapping(context).get("tenant_id") != tenant_id:
            return None
        resource: dict[str, object]
        if resource_ref.startswith("config:"):
            raw = resource_ref.removeprefix("config:")
            try:
                identifier = UUID(raw)
            except ValueError:
                return None
            if identifier.version != 4 or str(identifier) != raw:
                return None
            resource = {"object_type": "g.configuration", "object_id": identifier}
        elif resource_ref.startswith("create:"):
            parts = resource_ref.split(":", 2)
            if len(parts) != 3 or parts[1] not in self._modules:
                return None
            module = self._modules[parts[1]]
            if parts[2] not in module.configuration_keys:
                return None
            resource = {
                "object_type": "g.configuration_namespace." + parts[1].lower(),
                "object_id": tenant_id,
            }
        elif resource_ref.startswith("module:"):
            module_id = resource_ref.removeprefix("module:")
            if module_id not in self._modules:
                return None
            resource = {
                "object_type": "g.module." + module_id.lower(),
                "object_id": tenant_id,
            }
        elif resource_ref == "registry:" + self._vocabulary.registry.registry_version:
            resource = {"object_type": "g.registry", "object_id": tenant_id}
        else:
            return None
        resolved = self.resolve(tenant_id, resource)
        if resolved is None:
            return None
        return {
            "resource_ref": resource_ref,
            "resource": resource,
            "resource_revision": resolved["resource_revision"],
        }

    def resolve(self, tenant_id: UUID, reference: object) -> dict[str, object] | None:
        resource = dict(_mapping(reference))
        kind = resource.get("object_type")
        identifier = resource.get("object_id")
        self._admission.require_current()
        self._vocabulary.require_current()
        fields: tuple[str, ...]
        if not isinstance(tenant_id, UUID) or tenant_id.version != 4:
            return None
        if kind == "g.configuration":
            with self._sessions() as session, session.begin():
                self._admission.verify_session(session)
                session.execute(
                    select(func.set_config("ferx.tenant_id", str(tenant_id), True))
                )
                row = session.scalar(
                    select(ConfigModel).where(
                        ConfigModel.tenant_id == tenant_id,
                        ConfigModel.config_id == identifier,
                    )
                )
                if (
                    row is None
                    or row.module_id not in self._modules
                    or (
                        row.config_key
                        not in self._modules[row.module_id].configuration_keys
                    )
                ):
                    return None
                revision = row.revision
                fields = ("configuration_metadata", "configuration_version")
        else:
            if identifier != tenant_id:
                return None
            revision = self._vocabulary.revision
            if kind == "g.registry":
                fields = ("module_definition",)
            else:
                found = next(
                    (
                        m
                        for m in self._modules
                        if kind
                        in (
                            "g.module." + m.lower(),
                            "g.configuration_namespace." + m.lower(),
                        )
                    ),
                    None,
                )
                if found is None:
                    return None
                if kind == "g.module." + found.lower():
                    fields = ("module_state",)
                elif self._modules[found].configuration_keys:
                    fields = self._vocabulary.fields(found)
                else:
                    return None
        return {
            "resource_ref": resource,
            "owner_tenant_id": tenant_id,
            "owner_department_id": None,
            "resource_revision": revision,
            "visible": True,
            "visible_fields": fields,
        }


class DCurrentConsumer(Protocol):
    def decide(
        self,
        action: str,
        resource_ref: str,
        requested_fields: object,
        *,
        tenant_id: UUID | None = None,
        principal_id: UUID | None = None,
        expected_resource_revision: int | None = None,
    ) -> object: ...


class DPermissionAdapter:
    """Consume actual current D runtime decisions. All writes require C."""

    def __init__(
        self, admission: DevRuntimeAdmission, provider: DCurrentConsumer
    ) -> None:
        if not isinstance(admission, DevRuntimeAdmission):
            raise TypeError("current G DEV admission required")
        admission.require_current()
        self._admission, self._provider = admission, provider

    def authorize(
        self,
        context: Context,
        operation: Operation,
        target: str,
        payload_digest: str,
        fields: tuple[str, ...],
    ) -> Permit:
        closed = Permit(
            decision="UNAVAILABLE",
            source_kind="SYNTHETIC_D_CURRENT_PERMISSION",
            tenant_id=context.tenant_id,
            principal_id=context.principal_id,
            operation=operation,
            target=target,
            payload_digest=payload_digest,
            identity_revision=context.identity_revision,
            policy_revision=context.policy_revision,
            requested_fields=fields,
            approval_mode="UNKNOWN",
        )
        try:
            self._admission.require_current()
            task = os.environ.get("FERX_TASK_ID")
            if task not in CALLERS:
                return closed
            requested = fields or (
                "module_state"
                if operation in ("get_module_state", "set_module_state")
                else "module_definition"
                if operation == "describe_modules"
                else "configuration_metadata",
            )
            action = "g." + operation
            result = _mapping(
                self._provider.decide(
                    action,
                    target,
                    requested,
                    tenant_id=context.tenant_id,
                    principal_id=context.principal_id,
                )
            )
            if result.get("decision") == "DENY":
                return closed.model_copy(update={"decision": "DENY"})
            allowed = result.get("allowed_fields")
            if (
                result.get("decision") != "ALLOW"
                or result.get("source") != "SYNTHETIC_D_CURRENT_PERMISSION"
                or result.get("runtime_authorization") is not True
                or result.get("authorization_scope") != "RESTRICTED_DEV"
                or result.get("authorized_task_id") != task
                or result.get("tenant_id") != context.tenant_id
                or result.get("principal_id") != context.principal_id
                or result.get("action") != action
                or result.get("resource_ref") != target
                or result.get("identity_revision") != context.identity_revision
                or result.get("policy_revision") != context.policy_revision
                or not isinstance(allowed, (list, tuple))
                or any(type(f) is not str for f in allowed)
                or len(allowed) != len(set(allowed))
                or set(allowed) != set(requested)
                or any(
                    type(result.get(k)) is not int or int(str(result[k])) < 1
                    for k in ("resource_revision", "vocabulary_revision")
                )
            ):
                return closed
            mutation = operation in (
                "stage_configuration",
                "activate_configuration",
                "rollback_configuration",
                "set_module_state",
            )
            return closed.model_copy(
                update={
                    "decision": "ALLOW",
                    "approval_mode": "REQUIRED" if mutation else "NOT_REQUIRED",
                    "approval_reason_ref": None
                    if mutation
                    else "g.read_only.operation",
                }
            )
        except Exception:  # noqa: BLE001 -- sanitize provider errors; no token/details
            return closed
