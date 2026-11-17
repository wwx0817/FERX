"""Unwired production guard; only explicit DEV unit-test fixture evaluation runs."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from .policy import denied, evaluate_policy
from .ports import SyntheticPolicyPort
from .types import (
    AuthorizationDecision,
    AuthorizationRequest,
    SecurityFailure,
    SyntheticSnapshot,
    UtcTime,
)


class SecurityService:
    def __init__(self) -> None:
        self._test_port: SyntheticPolicyPort | None = None
        self._clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    @classmethod
    def for_dev_tests(
        cls,
        *,
        environment: str,
        purpose: str,
        provider: SyntheticPolicyPort,
        clock: Callable[[], datetime],
    ) -> "SecurityService":
        if type(environment) is not str or environment != "DEV":
            raise ValueError("Synthetic security fixtures require DEV unit tests")
        if type(purpose) is not str or purpose != "UNIT_TESTS":
            raise ValueError("Synthetic security fixtures require DEV unit tests")
        service = cls()
        service._test_port = provider
        service._clock = clock
        return service

    def authorize_action(self, request: object) -> AuthorizationDecision:
        trace_id = uuid4()  # Server-owned; never echo an untrusted trace or exception.
        try:
            parsed = AuthorizationRequest.model_validate(request)
        except (ValidationError, ValueError, TypeError):
            return denied("VALIDATION_FAILED", trace_id)
        if self._test_port is None:
            return denied("DEPENDENCY_UNAVAILABLE", trace_id)
        try:
            raw = self._test_port.read_snapshot(
                parsed.principal_ref, parsed.resource_ref
            )
            snapshot = SyntheticSnapshot.model_validate(raw)
            now = TypeAdapter[datetime](UtcTime).validate_python(self._clock())
        except Exception:  # noqa: BLE001 -- fail closed at the injected adapter boundary
            # This is the adapter boundary: never echo exception/input values.
            # Cancellation (BaseException) still propagates. No retry or logging I/O.
            return denied("DEPENDENCY_UNAVAILABLE", trace_id, synthetic=True)
        return evaluate_policy(parsed, snapshot, now, trace_id)

    @staticmethod
    def _unavailable(*, audit: bool = False) -> SecurityFailure:
        return SecurityFailure(
            code="AUDIT_UNAVAILABLE" if audit else "DEPENDENCY_UNAVAILABLE",
            trace_id=uuid4(),
        )

    # Preserve all ten original operation names. No real-provider or write adapter
    # is accepted, and no request is retained, logged, parsed as identity or executed.
    def verify_identity(self, request: object = None) -> SecurityFailure:
        return self._unavailable()

    def revise_security_principal(self, request: object = None) -> SecurityFailure:
        return self._unavailable(audit=True)

    def revise_role_grants(self, request: object = None) -> SecurityFailure:
        return self._unavailable(audit=True)

    def validate_approval_binding(self, request: object = None) -> SecurityFailure:
        return self._unavailable()

    def append_audit(self, request: object = None) -> SecurityFailure:
        return self._unavailable(audit=True)

    def query_audit(self, request: object = None) -> SecurityFailure:
        return self._unavailable()

    def validate_secret_reference(self, request: object = None) -> SecurityFailure:
        return self._unavailable()

    def evaluate_data_release(self, request: object = None) -> SecurityFailure:
        return self._unavailable()

    def record_change(self, request: object = None) -> SecurityFailure:
        return self._unavailable(audit=True)
