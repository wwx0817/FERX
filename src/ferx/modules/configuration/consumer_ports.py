"""Credential-bound public G configuration metadata port; no private SQL."""

from __future__ import annotations

from uuid import UUID

from .application import ConfigurationApplication
from .types import Credentials, Error, Result


class ConfigurationVersionPort:
    def __init__(self, application: ConfigurationApplication) -> None:
        self._application = application

    def bind(self, credentials: object) -> BoundConfigurationVersionPort:
        return BoundConfigurationVersionPort(
            self._application, Credentials.model_validate(credentials)
        )


class BoundConfigurationVersionPort:
    def __init__(
        self, application: ConfigurationApplication, credentials: Credentials
    ) -> None:
        self._application, self._credentials = application, credentials

    def _wire_credentials(self) -> dict[str, object]:
        # Local wire only; never log/return or model_dump(mode=json) masked token.
        return {
            "authentication_material": self._credentials.authentication_material.get_secret_value(),
            "issuer_audience_policy_ref": self._credentials.issuer_audience_policy_ref,
            "scope_kind": self._credentials.scope_kind,
        }

    def read(
        self,
        module_id: str,
        config_key: str,
        *,
        expected_configuration_revision: int | None = None,
        expected_version_id: UUID | None = None,
    ) -> Result | Error:
        return self._application.read_configuration_version(
            {
                **self._wire_credentials(),
                "module_id": module_id,
                "config_key": config_key,
                "expected_configuration_revision": expected_configuration_revision,
                "expected_version_id": str(expected_version_id)
                if expected_version_id
                else None,
            }
        )

    def module_state(self, module_id: str) -> Result | Error:
        return self._application.get_module_state(
            {
                **self._wire_credentials(),
                "module_id": module_id,
            }
        )
