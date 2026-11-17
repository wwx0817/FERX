"""Validate the fixed L owner's read-only values port with G's public models."""

from typing import Protocol

from .types import Context, ValuesRef, ValuesSnapshot, canonical_values_source, digest


class LValuesReader(Protocol):
    def read(
        self,
        context: object,
        module_id: str,
        config_key: str,
        schema_version: str,
        reference: object,
    ) -> object: ...


class LValuesAdapter:
    def __init__(self, provider: LValuesReader) -> None:
        self._provider = provider

    def read(
        self,
        context: Context,
        module_id: str,
        config_key: str,
        schema_version: str,
        reference: ValuesRef,
    ) -> ValuesSnapshot:
        snapshot = ValuesSnapshot.model_validate(
            self._provider.read(
                context, module_id, config_key, schema_version, reference
            )
        )
        if (
            snapshot.tenant_id != context.tenant_id
            or (
                snapshot.module_id,
                snapshot.config_key,
                snapshot.schema_version,
                snapshot.reference,
            )
            != (module_id, config_key, schema_version, reference)
            or snapshot.current is not True
            or digest(snapshot.values) != reference.payload_digest
        ):
            raise ValueError("current L immutable values binding mismatch")
        return canonical_values_source(snapshot)
