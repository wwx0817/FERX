"""Replaceable connector port for module E.

A port reports probe flags and fetches only the records it was given.
It does not open a customer session or decide permissions.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ConnectorProbe:
    """Fault flags for one connector. These flags are not business records."""

    module_enabled: bool
    configured: bool
    isolated: bool
    declaration_only: bool
    scenario_connected: bool
    timed_out: bool
    result_unknown: bool


class ScenarioView(Protocol):
    """Read-only fields the default synthetic port copies from a request."""

    @property
    def module_enabled(self) -> bool: ...

    @property
    def configured(self) -> bool: ...

    @property
    def isolated(self) -> bool: ...

    @property
    def declaration_only(self) -> bool: ...

    @property
    def scenario_connected(self) -> bool: ...

    @property
    def timed_out(self) -> bool: ...

    @property
    def result_unknown(self) -> bool: ...

    @property
    def records(self) -> Sequence[object]: ...


class ConnectorProtocol(Protocol):
    """Python port a vendor adapter can replace. This slice has no live adapter."""

    def probe(self) -> ConnectorProbe:
        """Return fault flags. Do not include record bodies."""

    def fetch_records(self) -> tuple[object, ...]:
        """Return the frozen scenario only after the read service calls this."""


class SyntheticConnector:
    """Deterministic fixture adapter. It is not a database and not a network client."""

    def __init__(self, scenario: ScenarioView) -> None:
        self._scenario = scenario
        self.probe_calls = 0
        self.fetch_calls = 0

    def probe(self) -> ConnectorProbe:
        self.probe_calls += 1
        scenario = self._scenario
        return ConnectorProbe(
            module_enabled=scenario.module_enabled,
            configured=scenario.configured,
            isolated=scenario.isolated,
            declaration_only=scenario.declaration_only,
            scenario_connected=scenario.scenario_connected,
            timed_out=scenario.timed_out,
            result_unknown=scenario.result_unknown,
        )

    def fetch_records(self) -> tuple[object, ...]:
        self.fetch_calls += 1
        return tuple(self._scenario.records)
