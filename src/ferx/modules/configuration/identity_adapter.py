"""Public D identity result adaptation; no request-body identity or private D SQL."""

from collections.abc import Mapping
from typing import Protocol

from pydantic import BaseModel

from .ports import DependencyUnavailable
from .types import Context, Credentials


class DIdentityProvider(Protocol):
    def verify_identity(self, request: object) -> object: ...


class DIdentityAdapter:
    def __init__(self, provider: DIdentityProvider) -> None:
        self._provider = provider

    def verify(self, material: Credentials) -> Context:
        # Only the credential pair reaches D; scope/body/tenant never becomes identity.
        result = self._provider.verify_identity(
            {
                "authentication_material": material.authentication_material,
                "issuer_audience_policy_ref": material.issuer_audience_policy_ref,
            }
        )
        if isinstance(result, BaseModel):
            result = result.model_dump()
        if not isinstance(result, Mapping) or (
            result.get("decision") != "VERIFIED"
            or result.get("data_kind") != "SYNTHETIC"
            or result.get("runtime_authorization") is not False
        ):
            raise DependencyUnavailable("current D identity unavailable")
        context = result.get("trusted_context")
        if not isinstance(context, Mapping):
            raise DependencyUnavailable("current D context unavailable")
        return Context.model_validate(
            {
                **context,
                "source_kind": "SYNTHETIC_D_VERIFIED",
                "correlation_id": context.get("trace_id"),
            }
        )
