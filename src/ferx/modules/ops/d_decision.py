"""F permission port over D ``BoundConsumer.decide`` (D c765 vocabulary).

``RuntimeObserver(permission=DRuntimePermission(...))`` replaces the F read
of D grant rows with the real D consumer decision for
``ops.runtime/<tenant>`` and field ``runtime_status``. ALLOW needs the exact D
answer: decision ALLOW, the same tenant, principal, action and reference,
``runtime_status`` among the allowed fields, integer revisions and, when
required, current RESTRICTED_DEV runtime authorization for exactly
``expected_task_id``. A D failure or any mismatch is never an ALLOW. D reads
over its own admitted session; the F cursor is not used.
"""

from __future__ import annotations

import uuid
from typing import Any

from ferx.modules.ops.consumer_bridge import F_RESOURCE_PREFIX, _uuid4
from ferx.modules.ops.runtime_observe import PermissionCheck

F_RUNTIME_FIELD = "runtime_status"
D_DECISION_SOURCE = "D_CONSUMER_DECISION"


class DRuntimePermission:
    def __init__(
        self,
        bound: object | None,
        *,
        require_runtime: bool,
        expected_task_id: str | None,
    ) -> None:
        self._bound = bound
        self._runtime = require_runtime is True
        self._task = expected_task_id

    def __call__(
        self, cursor: object, tenant_id: str, principal_id: str, action: str
    ) -> PermissionCheck:
        del cursor
        tenant, principal = _uuid4(tenant_id), _uuid4(principal_id)
        method = getattr(self._bound, "decide", None)
        invalid = PermissionCheck("IDENTITY_INVALID", action, D_DECISION_SOURCE)
        if (
            tenant is None
            or principal is None
            or not callable(method)
            or (self._runtime and not self._task)
        ):
            return invalid
        ref = F_RESOURCE_PREFIX + tenant
        try:
            result = method(
                action,
                ref,
                [F_RUNTIME_FIELD],
                tenant_id=uuid.UUID(tenant),
                principal_id=uuid.UUID(principal),
            )
        except Exception:  # noqa: BLE001 -- a D failure is never an ALLOW
            return invalid

        def field(name: str) -> Any:
            return getattr(result, name, None)

        decision = field("decision")
        if decision == "DENY":
            return PermissionCheck("PERMISSION_DENIED", action, D_DECISION_SOURCE)
        if decision != "ALLOW":
            return invalid
        runtime = field("runtime_authorization")
        shape = (
            runtime is True
            and field("authorization_scope") == "RESTRICTED_DEV"
            and field("authorized_task_id") == self._task
            if self._runtime
            else runtime is False and field("authorization_scope") == "NONE"
        )
        allowed = field("allowed_fields")
        revisions = (
            field("identity_revision"),
            field("policy_revision"),
            field("resource_revision"),
        )
        if (
            not shape
            or str(field("tenant_id") or "") != tenant
            or str(field("principal_id") or "") != principal
            or field("action") != action
            or field("resource_ref") != ref
            or not isinstance(allowed, (tuple, list))
            or F_RUNTIME_FIELD not in allowed
            or any(type(r) is not int for r in revisions)
        ):
            return invalid
        return PermissionCheck(
            "ALLOW", action, "{}:{}:{}:{}".format(D_DECISION_SOURCE, *revisions)
        )
