"""Fixed simulated adapter. It never calls a model, tool, or computer."""

from __future__ import annotations

from datetime import UTC, datetime

RECORDED = "RECORDED"
CALL_TIMEOUT = "CALL_TIMEOUT"
STEP_TIMED_OUT = "STEP_TIMED_OUT"
RESULT_UNKNOWN = "RESULT_UNKNOWN"
ADAPTER_KEY = "SIMULATED_PLACEHOLDER"


class ConstantSimulation:
    """One fixed directive, optionally limited to named operations."""

    def __init__(self, directive: str = RECORDED, operations: set[str] | None = None) -> None:
        self._directive = directive
        self._operations = operations

    def directive(self, operation: str) -> str:
        if self._operations is not None and operation not in self._operations:
            return RECORDED
        return self._directive


def version_block() -> dict[str, object]:
    return {
        "model_version": None,
        "prompt_version": None,
        "agent_version": None,
        "status": "NOT_CONNECTED",
        "adapter_key": ADAPTER_KEY,
        "route_status": "NOT_IN_P1",
    }


def usage_block() -> dict[str, object]:
    return {"status": "UNKNOWN", "input_tokens": None, "output_tokens": None}


def cost_block() -> dict[str, object]:
    return {"status": "UNKNOWN", "amount": None, "currency": None}


class FixedClock:
    """Offline clock. It does not read the host time."""

    def __init__(self, moment: datetime | None = None) -> None:
        self.moment = moment or datetime(2026, 10, 14, tzinfo=UTC)

    def now(self) -> datetime:
        return self.moment


def consumer_boundary() -> dict[str, object]:
    """C is not connected. This boundary starts nothing and creates no principal."""

    return {
        "status": "NOT_CONNECTED",
        "calls": 0,
        "new_principal_created": False,
        "new_steps_started": False,
        "completion_text": None,
    }


def simulated_markers() -> dict[str, object]:
    return {
        "output_origin": "SIMULATED",
        "data_origin": "SYNTHETIC",
        "model_connection": "NOT_CONNECTED",
        "completion_text": None,
        "versions": version_block(),
        "usage": usage_block(),
        "cost": cost_block(),
        "ambiguity_status": "AMBIGUITY_UNRESOLVED",
        "supervisor_status": "NOT_IN_P1",
        "review_status": "NOT_IN_P1",
        "feedback_ref": None,
    }
