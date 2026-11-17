"""Explicit per-operation field shapes; credentials never go to C/L/policy body."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from .types import (
    BoundValidation,
    Credentials,
    Id,
    Json,
    ModuleId,
    Modules,
    Name,
    Names,
    Revision,
    Value,
    ValuesRef,
    VersionTag,
)


class SchemaCommand(Value):
    module_id: ModuleId
    config_key: Name
    schema_version: VersionTag


class SchemaRequest(Credentials, SchemaCommand):
    pass


class ValidateRequest(SchemaRequest):
    candidate: Json
    reference: ValuesRef | None = None


class StageCommand(SchemaCommand):
    validation_receipt: BoundValidation
    mode: Literal["CREATE_CONFIG", "CREATE_VERSION"]
    config_id: Id | None = None
    reference: ValuesRef
    expected_revision: Revision | None = None
    idempotency_key: Id

    @model_validator(mode="after")
    def shape(self) -> "StageCommand":
        if self.mode == "CREATE_CONFIG" and (
            self.config_id is not None or self.expected_revision is not None
        ):
            raise ValueError("CREATE has no caller ID/revision")
        if self.mode == "CREATE_VERSION" and self.config_id is None:
            raise ValueError("version creation requires config ID")
        return self


class StageRequest(Credentials, StageCommand):
    pass


class TransitionCommand(Value):
    module_id: ModuleId
    config_key: Name
    config_id: Id
    version_id: Id
    expected_revision: Revision | None = None
    idempotency_key: Id


class TransitionRequest(Credentials, TransitionCommand):
    pass


class ReadRequest(Credentials):
    module_id: ModuleId
    config_key: Name | None = None
    config_id: Id | None = None
    view: Literal["EFFECTIVE", "VERSION", "REQUEST_OUTCOME"]
    version_id: Id | None = None
    request_operation: (
        Literal[
            "stage_configuration",
            "activate_configuration",
            "rollback_configuration",
            "set_module_state",
        ]
        | None
    ) = None
    idempotency_key: Id | None = None

    @model_validator(mode="after")
    def shape(self) -> "ReadRequest":
        module_lookup = (
            self.view == "REQUEST_OUTCOME"
            and self.request_operation == "set_module_state"
        )
        if module_lookup:
            if self.config_id is not None or self.config_key is not None:
                raise ValueError("module lookup has no configuration target")
        elif self.config_key is None:
            raise ValueError("configuration key required")
        if (self.view == "VERSION") != (self.version_id is not None):
            raise ValueError("VERSION requires exclusive version ID")
        if self.view != "REQUEST_OUTCOME" and self.config_id is None:
            raise ValueError("configuration ID required")
        lookup = self.request_operation is not None and self.idempotency_key is not None
        if (self.view == "REQUEST_OUTCOME") != lookup:
            raise ValueError("request lookup needs exact operation/key")
        if self.view != "REQUEST_OUTCOME" and (
            self.request_operation is not None or self.idempotency_key is not None
        ):
            raise ValueError("unexpected lookup fields")
        return self


class StateCommand(Value):
    module_id: ModuleId
    desired_state: Literal["ENABLED", "DISABLED"]
    expected_revision: Revision | None = None
    idempotency_key: Id
    manifest_version: VersionTag


class StateRequest(Credentials, StateCommand):
    pass


class ModuleRequest(Credentials):
    module_id: ModuleId
    request_operation: Literal["set_module_state"] | None = None
    idempotency_key: Id | None = None

    @model_validator(mode="after")
    def lookup(self) -> "ModuleRequest":
        if (self.request_operation is None) != (self.idempotency_key is None):
            raise ValueError("lookup needs operation and key")
        return self


class DescribeRequest(Credentials):
    registry_version: VersionTag
    module_ids: Modules = ()


class RuntimeRequest(Credentials):
    module_id: ModuleId
    config_key: Name
    requested_fields: Names
    expected_versions: Annotated[dict[str, Json], Field(max_length=10)] | None = None


class VersionReadRequest(Credentials):
    """Read a consumer's exact effective configuration by public key."""

    module_id: ModuleId
    config_key: Name
    expected_configuration_revision: Revision | None = None
    expected_version_id: Id | None = None
