"""Offline session and simulated-run service for module B.

Database verification is out of scope. This service never opens PostgreSQL,
an embedded database, or a model connection.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from ferx.modules.ai_runtime.errors import error_envelope, success_envelope
from ferx.modules.ai_runtime.memory import InMemoryAiRepository
from ferx.modules.ai_runtime.ports import (
    AuditPort,
    EnterpriseProfile,
    IdempotencyRecord,
    IdentityPort,
    MessageRecord,
    ModuleGatePort,
    ProfilePort,
    RolePort,
    RoleResolution,
    RunRecord,
    SessionRecord,
    SimulationPolicy,
    TrustedContext,
)
from ferx.modules.ai_runtime.simulation import (
    ADAPTER_KEY,
    CALL_TIMEOUT,
    RECORDED,
    RESULT_UNKNOWN,
    STEP_TIMED_OUT,
    ConstantSimulation,
    FixedClock,
    consumer_boundary,
    cost_block,
    simulated_markers,
    usage_block,
    version_block,
)

_MAX_BODY = 1024 * 1024
_UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_MODES = {"AGENT_PLACEHOLDER", "BOT_PLACEHOLDER"}
_SOURCES = {"USER_TEXT", "EXTERNAL_TEXT", "MODEL_OUTPUT"}
_AUDIT_FIELDS = ("operation", "tenant_id", "object_id", "outcome", "trace_id")


@dataclass
class _Ready:
    trace_id: str
    context: TrustedContext
    mode: str
    fields: dict[str, object]


class AiRuntimeService:
    """Enterprise sessions, messages, and a fixed simulated adapter."""

    def __init__(
        self,
        repository: InMemoryAiRepository,
        *,
        identity: IdentityPort,
        gate: ModuleGatePort,
        profiles: ProfilePort,
        roles: RolePort,
        audit: AuditPort | None,
        simulation: SimulationPolicy | None = None,
        clock: FixedClock | None = None,
    ) -> None:
        self.repository = repository
        self.identity = identity
        self.gate = gate
        self.profiles = profiles
        self.roles = roles
        self.audit = audit
        self.simulation = simulation if simulation is not None else ConstantSimulation()
        self.clock = clock if clock is not None else FixedClock()
        self.events: list[dict[str, str]] = []

    def create_session(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._ready(
            body,
            presented,
            raw_body_size,
            allowed={
                "enterprise_id",
                "idempotency_key",
                "approval_ref",
                "role_id",
                "department_id",
                "client_session_id",
            },
            required={"idempotency_key"},
            uuid_fields={"idempotency_key"},
            revision_required=False,
        )
        if isinstance(ready, dict):
            return ready
        denied = self._approval_and_client(ready)
        if denied is not None:
            return denied
        role_id = cast(str | None, ready.fields["role_id"])
        department_id = cast(str | None, ready.fields["department_id"])
        if department_id is not None and role_id is None:
            return self._fail(
                "VALIDATION_FAILED",
                ready.trace_id,
                reason="DEPARTMENT_REQUIRES_ROLE",
                field="department_id",
            )
        decision = self._permit(ready, "b.session.create")
        if isinstance(decision, dict):
            return decision
        if role_id is not None:
            resolved = self._resolve_role(ready, role_id, department_id)
            if isinstance(resolved, dict):
                return resolved
        if self._call_timed_out("create_session"):
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        payload = {"department_id": department_id, "role_id": role_id}
        replay = self._idempotency(ready, "create_session", payload)
        if isinstance(replay, dict):
            return replay
        session_id = str(uuid.uuid4())
        scope = "ROLE_DEDICATED" if role_id is not None else None
        record = SessionRecord(
            session_id=session_id,
            tenant_id=ready.context.tenant_id,
            principal_id=ready.context.principal_id,
            role_id=role_id,
            department_id=department_id,
            binding_scope=scope,
            mode_at_creation=ready.mode,
            revision=1,
            created_seq=0,
        )
        output = {
            "result_kind": "CREATED",
            "session_id": session_id,
            "revision": 1,
            "tenant_id": ready.context.tenant_id,
        }
        idem = IdempotencyRecord(
            tenant_id=ready.context.tenant_id,
            operation="create_session",
            key=cast(str, ready.fields["idempotency_key"]),
            payload_hash=_hash(payload),
            kind="SUCCESS",
            output=output,
        )
        status = self.repository.commit_session(
            record,
            idem,
            gate=lambda: self._session_gate(ready, role_id, department_id),
            confirm=lambda: self._audit(
                ready, operation="create_session", object_id=session_id, outcome="CREATED"
            ),
        )
        if status in {"DENY", "DISABLED", "ROLE", "ROLE_HIDDEN", "UNAVAILABLE", "DEADLINE"} or status.startswith("CONFIG:"):
            return self._reject_gate(ready, status)
        if status == "AUDIT":
            return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
        if status != "OK":
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="IDEMPOTENCY_CONFLICT")
        return self._ok(ready.trace_id, output, session_id)

    def get_session(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._ready(
            body,
            presented,
            raw_body_size,
            allowed={"enterprise_id", "session_id"},
            required={"session_id"},
            uuid_fields={"session_id"},
            revision_required=False,
        )
        if isinstance(ready, dict):
            return ready
        decision = self._permit(ready, "b.session.read")
        if isinstance(decision, dict):
            return decision
        located = self._locate_session(ready, cast(str, ready.fields["session_id"]))
        if isinstance(located, dict):
            return located
        if self._call_timed_out("get_session"):
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        declaration = _adapter_declaration(ready.mode)
        if located is None:
            return self._ok(
                ready.trace_id,
                {"status": "NO_RECORD", "session": None, "adapter_declaration": declaration},
                None,
            )
        session: dict[str, object] = {
            "session_id": located.session_id,
            "revision": located.revision,
            "principal_id": located.principal_id,
        }
        if located.role_id is not None:
            session["role_id"] = located.role_id
        return self._ok(
            ready.trace_id,
            {"status": "FOUND", "session": session, "adapter_declaration": declaration},
            located.session_id,
        )

    def append_message(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._ready(
            body,
            presented,
            raw_body_size,
            allowed={
                "session_id",
                "idempotency_key",
                "approval_ref",
                "expected_revision",
                "source_label",
                "content",
            },
            required={"session_id", "idempotency_key", "expected_revision", "source_label", "content"},
            uuid_fields={"session_id", "idempotency_key"},
            revision_required=True,
        )
        if isinstance(ready, dict):
            return ready
        denied = self._approval_and_client(ready)
        if denied is not None:
            return denied
        source = ready.fields["source_label"]
        content = ready.fields["content"]
        if source not in _SOURCES:
            return self._fail(
                "VALIDATION_FAILED", ready.trace_id, reason="BAD_ENUM", field="source_label"
            )
        if not isinstance(content, str) or not 1 <= len(content) <= 8192:
            return self._fail(
                "VALIDATION_FAILED", ready.trace_id, reason="BAD_CONTENT", field="content"
            )
        decision = self._permit(ready, "b.message.append")
        if isinstance(decision, dict):
            return decision
        located = self._locate_session(ready, cast(str, ready.fields["session_id"]))
        if isinstance(located, dict):
            return located
        if located is None:
            return self._fail(
                "NO_RECORD", ready.trace_id, reason="SESSION_NOT_IN_TENANT", field="session_id"
            )
        if self._call_timed_out("append_message"):
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        payload = {
            "content": content,
            "expected_revision": ready.fields["expected_revision"],
            "session_id": located.session_id,
            "source_label": source,
        }
        replay = self._idempotency(ready, "append_message", payload)
        if isinstance(replay, dict):
            return replay
        expected = cast(int, ready.fields["expected_revision"])
        if located.revision != expected:
            return self._fail("STALE_REVISION", ready.trace_id, reason="STALE_REVISION")
        message_id = str(uuid.uuid4())
        output = {
            "result_kind": "APPENDED",
            "message_id": message_id,
            "session_id": located.session_id,
            "revision": expected + 1,
            "trust": "UNTRUSTED",
            "effect": "NONE",
        }
        message = MessageRecord(
            message_id=message_id,
            tenant_id=ready.context.tenant_id,
            session_id=located.session_id,
            source_label=source,
            content=content,
            trust="UNTRUSTED",
            effect="NONE",
            revision_after=0,
        )
        idem = IdempotencyRecord(
            tenant_id=ready.context.tenant_id,
            operation="append_message",
            key=cast(str, ready.fields["idempotency_key"]),
            payload_hash=_hash(payload),
            kind="SUCCESS",
            output=output,
        )
        stored = self.repository.commit_message(
            message,
            idem,
            expected_revision=expected,
            gate=lambda: self._pre_write(ready, "b.message.append", None),
            confirm=lambda: self._audit(
                ready, operation="append_message", object_id=message_id, outcome="APPENDED"
            ),
        )
        if isinstance(stored, str) and (
            stored in {"DENY", "DISABLED", "UNAVAILABLE", "DEADLINE", "ROLE", "ROLE_HIDDEN"}
            or stored.startswith("CONFIG:")
        ):
            return self._reject_gate(ready, stored)
        if stored == "AUDIT":
            return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
        if stored == "STALE":
            return self._fail("STALE_REVISION", ready.trace_id, reason="STALE_REVISION")
        if not isinstance(stored, int):
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="IDEMPOTENCY_CONFLICT")
        output["revision"] = stored
        return self._ok(ready.trace_id, output, message_id)

    def list_messages(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._ready(
            body,
            presented,
            raw_body_size,
            allowed={"session_id", "limit", "offset"},
            required={"session_id"},
            uuid_fields={"session_id"},
            revision_required=False,
        )
        if isinstance(ready, dict):
            return ready
        decision = self._permit(ready, "b.message.read")
        if isinstance(decision, dict):
            return decision
        located = self._locate_session(ready, cast(str, ready.fields["session_id"]))
        if isinstance(located, dict):
            return located
        if self._call_timed_out("list_messages"):
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        if located is None:
            return self._ok(
                ready.trace_id,
                {
                    "session_status": "NO_RECORD",
                    "message_status": None,
                    "items": None,
                    "total_count": None,
                },
                None,
            )
        messages = self.repository.list_messages(ready.context.tenant_id, located.session_id)
        total = len(messages)
        offset = cast(int, ready.fields["offset"])
        limit = cast(int, ready.fields["limit"])
        page = messages[offset : offset + limit]
        items = [
            {
                "message_id": item.message_id,
                "source_label": item.source_label,
                "content": item.content,
                "trust": "UNTRUSTED",
                "effect": "NONE",
            }
            for item in page
        ]
        return self._ok(
            ready.trace_id,
            {
                "session_status": "FOUND",
                "message_status": "FOUND" if total else "NO_RECORD",
                "items": items,
                "total_count": total,
            },
            located.session_id,
        )

    def start_simulated_run(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._ready(
            body,
            presented,
            raw_body_size,
            allowed={
                "session_id",
                "idempotency_key",
                "approval_ref",
                "expected_revision",
                "provider_intent",
                "execution_environment_ref",
                "prompt_text",
                "deadline_at",
            },
            required={
                "session_id",
                "idempotency_key",
                "expected_revision",
                "provider_intent",
                "execution_environment_ref",
                "prompt_text",
            },
            uuid_fields={"session_id", "idempotency_key"},
            revision_required=True,
        )
        if isinstance(ready, dict):
            return ready
        denied = self._approval_and_client(ready)
        if denied is not None:
            return denied
        if ready.fields["provider_intent"] != "SIMULATED_ONLY":
            return self._fail(
                "VALIDATION_FAILED",
                ready.trace_id,
                reason="BAD_ENUM",
                field="provider_intent",
            )
        prompt = ready.fields["prompt_text"]
        if not isinstance(prompt, str) or not 1 <= len(prompt) <= 8192:
            return self._fail(
                "VALIDATION_FAILED", ready.trace_id, reason="BAD_CONTENT", field="prompt_text"
            )
        environment = ready.fields["execution_environment_ref"]
        decision = self._permit(ready, "b.run.simulate")
        if isinstance(decision, dict):
            return decision
        located = self._locate_session(ready, cast(str, ready.fields["session_id"]))
        if isinstance(located, dict):
            return located
        if located is None:
            return self._fail(
                "NO_RECORD", ready.trace_id, reason="SESSION_NOT_IN_TENANT", field="session_id"
            )
        if environment is not None:
            return self._fail(
                "NOT_CONNECTED",
                ready.trace_id,
                reason="ENVIRONMENT_NOT_CONNECTED",
                field="execution_environment_ref",
            )
        if self._call_timed_out("start_simulated_run"):
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        payload = {
            "execution_environment_ref": None,
            "expected_revision": ready.fields["expected_revision"],
            "prompt_text": prompt,
            "provider_intent": "SIMULATED_ONLY",
            "session_id": located.session_id,
        }
        replay = self._idempotency(ready, "start_simulated_run", payload)
        if isinstance(replay, dict):
            return replay
        deadline = self._deadline(ready)
        if isinstance(deadline, dict):
            return deadline
        if deadline is not None and deadline <= self.clock.now():
            return self._fail("TIMEOUT", ready.trace_id, reason="DEADLINE_PASSED")
        expected = cast(int, ready.fields["expected_revision"])
        if located.revision != expected:
            return self._fail("STALE_REVISION", ready.trace_id, reason="STALE_REVISION")
        directive = self.simulation.directive("start_simulated_run")
        if deadline is not None and deadline <= self.clock.now():
            return self._fail("TIMEOUT", ready.trace_id, reason="DEADLINE_PASSED")
        run_status = "SIMULATED_RECORDED"
        error_code: str | None = None
        error_reason: str | None = None
        if directive == STEP_TIMED_OUT:
            run_status = "TIMED_OUT"
            error_code = "TIMEOUT"
            error_reason = "SIMULATED_STEP_TIMED_OUT"
        elif directive == RESULT_UNKNOWN:
            run_status = "RESULT_UNKNOWN"
            error_code = "RESULT_UNKNOWN"
            error_reason = "RESULT_UNKNOWN"
        elif directive != RECORDED:
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        run_id = str(uuid.uuid4())
        markers = simulated_markers()
        run = RunRecord(
            run_id=run_id,
            tenant_id=ready.context.tenant_id,
            session_id=located.session_id,
            revision_after=0,
            run_status=run_status,
            output_origin="SIMULATED",
            data_origin="SYNTHETIC",
            model_connection="NOT_CONNECTED",
            completion_text=None,
            versions=cast(dict[str, object], markers["versions"]),
            usage=cast(dict[str, object], markers["usage"]),
            cost=cast(dict[str, object], markers["cost"]),
            ambiguity_status="AMBIGUITY_UNRESOLVED",
            supervisor_status="NOT_IN_P1",
            review_status="NOT_IN_P1",
            feedback_ref=None,
        )
        if error_code is None:
            output = {
                "result_kind": "SIMULATED_RECORDED",
                "run_id": run_id,
                "session_id": located.session_id,
                "revision": expected + 1,
                "external_request_sent": False,
                "consumer_status": consumer_boundary()["status"],
                **markers,
            }
            idem = IdempotencyRecord(
                tenant_id=ready.context.tenant_id,
                operation="start_simulated_run",
                key=cast(str, ready.fields["idempotency_key"]),
                payload_hash=_hash(payload),
                kind="SUCCESS",
                output=output,
            )
            outcome = "SIMULATED_RECORDED"
        else:
            output = {}
            idem = IdempotencyRecord(
                tenant_id=ready.context.tenant_id,
                operation="start_simulated_run",
                key=cast(str, ready.fields["idempotency_key"]),
                payload_hash=_hash(payload),
                kind="ERROR",
                error_code=error_code,
                error_reason=error_reason,
            )
            outcome = run_status
        stored = self.repository.commit_run(
            run,
            idem,
            expected_revision=expected,
            gate=lambda: self._pre_write(ready, "b.run.simulate", deadline),
            confirm=lambda: self._audit(
                ready, operation="start_simulated_run", object_id=run_id, outcome=outcome
            ),
        )
        if isinstance(stored, str) and (
            stored in {"DENY", "DISABLED", "UNAVAILABLE", "DEADLINE", "ROLE", "ROLE_HIDDEN"}
            or stored.startswith("CONFIG:")
        ):
            return self._reject_gate(ready, stored)
        if stored == "AUDIT":
            return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
        if stored == "STALE":
            return self._fail("STALE_REVISION", ready.trace_id, reason="STALE_REVISION")
        if not isinstance(stored, int):
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="IDEMPOTENCY_CONFLICT")
        if error_code is not None:
            return self._fail(
                error_code,
                ready.trace_id,
                reason=error_reason,
                retryable=error_code == "TIMEOUT",
                object_id=run_id,
            )
        output["revision"] = stored
        return self._ok(ready.trace_id, output, run_id)

    def get_run(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._ready(
            body,
            presented,
            raw_body_size,
            allowed={"run_id"},
            required={"run_id"},
            uuid_fields={"run_id"},
            revision_required=False,
        )
        if isinstance(ready, dict):
            return ready
        decision = self._permit(ready, "b.run.read")
        if isinstance(decision, dict):
            return decision
        run = self.repository.find_run(cast(str, ready.fields["run_id"]))
        if run is not None and run.tenant_id != ready.context.tenant_id:
            return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="CROSS_TENANT")
        if self._call_timed_out("get_run"):
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        if run is None:
            return self._ok(ready.trace_id, {"status": "NO_RECORD", "run": None}, None)
        return self._ok(
            ready.trace_id,
            {"status": "FOUND", "run": _run_view(run)},
            run.run_id,
        )

    def cancel_run(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._ready(
            body,
            presented,
            raw_body_size,
            allowed={"run_id", "idempotency_key", "approval_ref"},
            required={"run_id", "idempotency_key"},
            uuid_fields={"run_id", "idempotency_key"},
            revision_required=False,
        )
        if isinstance(ready, dict):
            return ready
        denied = self._approval_and_client(ready)
        if denied is not None:
            return denied
        decision = self._permit(ready, "b.run.cancel")
        if isinstance(decision, dict):
            return decision
        run = self.repository.find_run(cast(str, ready.fields["run_id"]))
        if run is not None and run.tenant_id != ready.context.tenant_id:
            return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="CROSS_TENANT")
        if run is None:
            return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="RUN_NOT_VISIBLE")
        if run.run_status == "RESULT_UNKNOWN":
            return self._fail("RESULT_UNKNOWN", ready.trace_id, reason="RESULT_UNKNOWN", object_id=run.run_id)
        if run.run_status == "TIMED_OUT":
            return self._fail(
                "TIMEOUT",
                ready.trace_id,
                reason="SIMULATED_STEP_TIMED_OUT",
                object_id=run.run_id,
            )
        if self._call_timed_out("cancel_run"):
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        payload = {"run_id": run.run_id}
        replay = self._idempotency(ready, "cancel_run", payload)
        if isinstance(replay, dict):
            return replay
        if run.run_status == "CANCELLED":
            return self._ok(
                ready.trace_id,
                {
                    "result_kind": "CANCELLED",
                    "run_id": run.run_id,
                    "run_status": "CANCELLED",
                    "external_request_sent": False,
                    "new_steps_started": False,
                },
                run.run_id,
            )
        if run.run_status != "SIMULATED_RECORDED":
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="RUN_NOT_CANCELLABLE", object_id=run.run_id)
        output = {
            "result_kind": "CANCELLED",
            "run_id": run.run_id,
            "run_status": "CANCELLED",
            "external_request_sent": False,
            "new_steps_started": False,
        }
        idem = IdempotencyRecord(
            tenant_id=ready.context.tenant_id,
            operation="cancel_run",
            key=cast(str, ready.fields["idempotency_key"]),
            payload_hash=_hash(payload),
            kind="SUCCESS",
            output=output,
        )
        status = self.repository.commit_cancel(
            run.run_id,
            idem,
            gate=lambda: self._pre_write(ready, "b.run.cancel", None),
            confirm=lambda: self._audit(
                ready, operation="cancel_run", object_id=run.run_id, outcome="CANCELLED"
            ),
        )
        if status in {"DENY", "DISABLED", "ROLE", "ROLE_HIDDEN", "UNAVAILABLE", "DEADLINE"} or status.startswith("CONFIG:"):
            return self._reject_gate(ready, status)
        if status == "AUDIT":
            return self._fail("AUDIT_UNAVAILABLE", ready.trace_id, reason="AUDIT_UNAVAILABLE")
        if status != "OK":
            return self._fail("IDEMPOTENCY_CONFLICT", ready.trace_id, reason="IDEMPOTENCY_CONFLICT")
        return self._ok(ready.trace_id, output, run.run_id)

    def resolve_role_session_binding(
        self,
        body: dict[str, object],
        *,
        presented: dict[str, object] | None,
        raw_body_size: int | None = None,
    ) -> dict[str, object]:
        ready = self._ready(
            body,
            presented,
            raw_body_size,
            allowed={"role_id"},
            required={"role_id"},
            uuid_fields=set(),
            revision_required=False,
        )
        if isinstance(ready, dict):
            return ready
        decision = self._permit(ready, "b.session.binding.read")
        if isinstance(decision, dict):
            return decision
        role_id = cast(str, ready.fields["role_id"])
        resolved = self._resolve_role(ready, role_id, None)
        if isinstance(resolved, dict):
            return resolved
        if self._call_timed_out("resolve_role_session_binding"):
            return self._fail("TIMEOUT", ready.trace_id, reason="CALL_TIMEOUT", retryable=True)
        matches = self.repository.sessions_for_role(ready.context.tenant_id, role_id)
        if not matches:
            return self._ok(
                ready.trace_id,
                {"status": "UNBOUND", "session_id": None, "binding_scope": None},
                None,
            )
        chosen = matches[-1]
        return self._ok(
            ready.trace_id,
            {
                "status": "BOUND",
                "session_id": chosen.session_id,
                "binding_scope": chosen.binding_scope,
            },
            chosen.session_id,
        )

    def _ready(
        self,
        body: dict[str, object],
        presented: dict[str, object] | None,
        raw_body_size: int | None,
        *,
        allowed: set[str],
        required: set[str],
        uuid_fields: set[str],
        revision_required: bool,
    ) -> _Ready | dict[str, object]:
        trace_id = str(uuid.uuid4())
        measured = len(json.dumps(body, ensure_ascii=False).encode())
        claimed = measured if raw_body_size is None else raw_body_size
        if measured > _MAX_BODY or claimed > _MAX_BODY:
            return self._fail("RESOURCE_LIMIT_EXCEEDED", trace_id, reason="BODY_TOO_LARGE")
        unknown = sorted(set(body) - allowed)
        if unknown:
            return self._fail(
                "VALIDATION_FAILED",
                trace_id,
                reason="UNDECLARED_FIELD",
                field=unknown[0],
            )
        if body.get("approval_ref") == "" or body.get("client_session_id") == "":
            field = "approval_ref" if body.get("approval_ref") == "" else "client_session_id"
            return self._fail(
                "VALIDATION_FAILED",
                trace_id,
                reason="VALIDATION_FAILED",
                field=field,
            )
        if "approval_ref" in body and body["approval_ref"] is not None:
            return self._fail(
                "VALIDATION_FAILED",
                trace_id,
                reason="APPROVAL_NOT_ACCEPTED",
                field="approval_ref",
            )
        if "client_session_id" in body and body["client_session_id"] is not None:
            return self._fail(
                "VALIDATION_FAILED",
                trace_id,
                reason="CLIENT_ID_NOT_AUTHORITY",
                field="client_session_id",
            )
        parsed, problem = _parse_fields(
            body,
            required=required,
            uuid_fields=uuid_fields,
            revision_required=revision_required,
            trace_id=trace_id,
        )
        if problem is not None:
            self._log(str(problem["code"]), trace_id, None)
            return {"ok": False, "error": problem}
        identity_error = self._identify(presented, parsed, trace_id)
        if isinstance(identity_error, dict):
            return identity_error
        context = identity_error
        mode_error = self._module_and_profile(context, trace_id)
        if isinstance(mode_error, dict):
            return mode_error
        return _Ready(trace_id=trace_id, context=context, mode=mode_error, fields=parsed)

    def _identify(
        self,
        presented: dict[str, object] | None,
        fields: dict[str, object],
        trace_id: str,
    ) -> TrustedContext | dict[str, object]:
        if presented is None:
            return self._fail("UNAUTHENTICATED", trace_id, reason="NO_CONTEXT")
        verified = self.identity.verify(presented)
        if verified.status == "UNAVAILABLE":
            return self._fail("DEPENDENCY_UNAVAILABLE", trace_id, dependency="D")
        if verified.status != "AUTHENTICATED" or verified.context is None:
            return self._fail("UNAUTHENTICATED", trace_id, reason="NO_CONTEXT")
        supplied = cast(bool, fields["enterprise_supplied"])
        if supplied and fields["enterprise_id"] != verified.context.tenant_id:
            return self._fail("PERMISSION_DENIED", trace_id, reason="ENTERPRISE_MISMATCH")
        return verified.context

    def _module_and_profile(
        self, context: TrustedContext, trace_id: str
    ) -> str | dict[str, object]:
        enabled = self.gate.module_enabled("B")
        if enabled is None:
            return self._fail("DEPENDENCY_UNAVAILABLE", trace_id, dependency="G")
        if not enabled:
            return self._fail("MODULE_DISABLED", trace_id, reason="MODULE_DISABLED")
        profile = self.profiles.load(context.tenant_id)
        if profile is None:
            return self._fail("DEPENDENCY_UNAVAILABLE", trace_id, dependency="L")
        missing = _profile_problem(profile)
        if missing is not None:
            return self._fail("CONFIG_MISSING", trace_id, reason=missing)
        mode = profile.mode
        if mode not in _MODES:
            return self._fail("VALIDATION_FAILED", trace_id, reason="BAD_MODE", field="mode")
        return mode

    def _permit(self, ready: _Ready, action: str) -> dict[str, object] | None:
        decision = self.identity.authorize(
            tenant_id=ready.context.tenant_id,
            principal_id=ready.context.principal_id,
            action=action,
        )
        if decision == "ALLOW":
            return None
        if decision == "DENY":
            return self._fail("PERMISSION_DENIED", ready.trace_id, reason="DENY")
        return self._fail("DEPENDENCY_UNAVAILABLE", ready.trace_id, dependency="D")

    def _resolve_role(
        self, ready: _Ready, role_id: str, department_id: str | None
    ) -> RoleResolution | dict[str, object]:
        resolved = self.roles.resolve_role_department(
            tenant_id=ready.context.tenant_id,
            role_id=role_id,
            department_id=department_id,
        )
        if resolved.status == "UNAVAILABLE":
            return self._fail("DEPENDENCY_UNAVAILABLE", ready.trace_id, dependency="J")
        if resolved.status == "RESOURCE_NOT_VISIBLE":
            return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="ROLE_NOT_VISIBLE")
        if resolved.status != "FOUND" or not resolved.is_active or resolved.department_id is None:
            return self._fail("NO_RECORD", ready.trace_id, reason="ROLE_NOT_FOUND")
        if department_id is not None and resolved.department_id != department_id:
            return self._fail("NO_RECORD", ready.trace_id, reason="ROLE_DEPARTMENT_MISMATCH")
        return resolved

    def _pre_write(self, ready: _Ready, action: str, deadline: datetime | None) -> str | None:
        mode = self._module_and_profile(ready.context, ready.trace_id)
        if isinstance(mode, dict):
            error = cast(dict[str, object], mode["error"])
            code = error.get("code")
            if code == "MODULE_DISABLED":
                return "DISABLED"
            if code == "CONFIG_MISSING":
                return "CONFIG:" + str(error.get("reason"))
            return "UNAVAILABLE"
        return self._commit_gate(ready, action, deadline)

    def _session_gate(self, ready: _Ready, role_id: str | None, department_id: str | None) -> str | None:
        blocked = self._pre_write(ready, "b.session.create", None)
        if blocked is not None:
            return blocked
        if role_id is None:
            return None
        resolved = self._resolve_role(ready, role_id, department_id)
        if not isinstance(resolved, dict):
            return None
        error = cast(dict[str, object], resolved["error"])
        code = error.get("code")
        if code == "NO_RECORD":
            return "ROLE"
        if code == "RESOURCE_NOT_VISIBLE":
            return "ROLE_HIDDEN"
        return "UNAVAILABLE"

    def _reject_gate(self, ready: _Ready, blocked: str) -> dict[str, object]:
        if blocked == "DENY":
            return self._fail("PERMISSION_DENIED", ready.trace_id, reason="DENY")
        if blocked == "DISABLED":
            return self._fail("MODULE_DISABLED", ready.trace_id, reason="MODULE_DISABLED")
        if blocked.startswith("CONFIG:"):
            return self._fail("CONFIG_MISSING", ready.trace_id, reason=blocked.split(":", 1)[1])
        if blocked == "DEADLINE":
            return self._fail("TIMEOUT", ready.trace_id, reason="DEADLINE_PASSED")
        if blocked == "ROLE":
            return self._fail("NO_RECORD", ready.trace_id, reason="ROLE_NOT_FOUND")
        if blocked == "ROLE_HIDDEN":
            return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="ROLE_NOT_VISIBLE")
        return self._fail("DEPENDENCY_UNAVAILABLE", ready.trace_id, dependency="D")

    def _commit_gate(self, ready: _Ready, action: str, deadline: datetime | None) -> str | None:
        denied = self._permit(ready, action)
        if isinstance(denied, dict):
            error = cast(dict[str, object], denied["error"])
            if error.get("code") == "PERMISSION_DENIED":
                return "DENY"
            return "UNAVAILABLE"
        if deadline is not None and deadline <= self.clock.now():
            return "DEADLINE"
        return None

    def _deadline(self, ready: _Ready) -> datetime | dict[str, object] | None:
        raw = ready.fields.get("deadline_at")
        if raw is None:
            return None
        if not isinstance(raw, str) or not raw.endswith("Z"):
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="BAD_DEADLINE", field="deadline_at")
        try:
            moment = datetime.fromisoformat(raw)
        except ValueError:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="BAD_DEADLINE", field="deadline_at")
        if moment.tzinfo is None:
            return self._fail("VALIDATION_FAILED", ready.trace_id, reason="BAD_DEADLINE", field="deadline_at")
        return moment

    def _locate_session(
        self, ready: _Ready, session_id: str
    ) -> SessionRecord | None | dict[str, object]:
        found = self.repository.find_session(session_id)
        if found is not None and found.tenant_id != ready.context.tenant_id:
            return self._fail("RESOURCE_NOT_VISIBLE", ready.trace_id, reason="CROSS_TENANT")
        return found

    def _idempotency(
        self, ready: _Ready, operation: str, payload: Mapping[str, object]
    ) -> dict[str, object] | None:
        key = cast(str, ready.fields["idempotency_key"])
        existing = self.repository.get_idempotency(ready.context.tenant_id, operation, key)
        if existing is None:
            return None
        if existing.payload_hash != _hash(payload):
            return self._fail(
                "IDEMPOTENCY_CONFLICT", ready.trace_id, reason="IDEMPOTENCY_CONFLICT"
            )
        if existing.kind == "ERROR":
            return self._fail(
                existing.error_code or "RESULT_UNKNOWN",
                ready.trace_id,
                reason=existing.error_reason,
                retryable=existing.error_code == "TIMEOUT",
            )
        output = dict(existing.output or {})
        output["result_kind"] = "REPLAYED"
        object_id = output.get("session_id") or output.get("message_id") or output.get("run_id")
        return self._ok(
            ready.trace_id,
            output,
            object_id if isinstance(object_id, str) else None,
        )

    def _approval_and_client(self, ready: _Ready) -> dict[str, object] | None:
        return None

    def _call_timed_out(self, operation: str) -> bool:
        return self.simulation.directive(operation) == CALL_TIMEOUT

    def _audit(self, ready: _Ready, *, operation: str, object_id: str, outcome: str) -> bool:
        if self.audit is None:
            return False
        event = {
            "operation": operation,
            "tenant_id": ready.context.tenant_id,
            "object_id": object_id,
            "outcome": outcome,
            "trace_id": ready.trace_id,
        }
        if tuple(event) != _AUDIT_FIELDS:
            return False
        return self.audit.append(event)

    def _fail(
        self,
        code: str,
        trace_id: str,
        *,
        reason: str | None = None,
        dependency: str | None = None,
        field: str | None = None,
        retryable: bool = False,
        object_id: str | None = None,
    ) -> dict[str, object]:
        self._log(code, trace_id, object_id)
        return error_envelope(
            code=code,
            trace_id=trace_id,
            reason=reason,
            dependency=dependency,
            field=field,
            retryable=retryable,
        )

    def _ok(
        self, trace_id: str, output: dict[str, object], object_id: str | None
    ) -> dict[str, object]:
        self._log("OK", trace_id, object_id)
        return success_envelope(trace_id=trace_id, output=output)

    def _log(self, code: str, trace_id: str, object_id: str | None) -> None:
        digest = ""
        if object_id is not None:
            digest = hashlib.sha256(object_id.encode()).hexdigest()[:12]
        self.events.append({"code": code, "trace_id": trace_id, "object_digest": digest})


def _parse_fields(
    body: dict[str, object],
    *,
    required: set[str],
    uuid_fields: set[str],
    revision_required: bool,
    trace_id: str,
) -> tuple[dict[str, object], dict[str, object] | None]:
    if revision_required and "expected_revision" not in body:
        return {}, {
            "code": "REVISION_REQUIRED",
            "reason": "REVISION_REQUIRED",
            "dependency": None,
            "field": "expected_revision",
            "trace_id": trace_id,
            "retryable": False,
        }
    fields: dict[str, object] = {
        "enterprise_supplied": "enterprise_id" in body,
        "enterprise_id": body.get("enterprise_id", ""),
        "role_id": body.get("role_id"),
        "department_id": body.get("department_id"),
        "limit": body.get("limit", 20),
        "offset": body.get("offset", 0),
        "execution_environment_ref": body.get("execution_environment_ref"),
    }
    if fields["enterprise_supplied"]:
        enterprise = fields["enterprise_id"]
        if not isinstance(enterprise, str) or enterprise == "":
            return {}, _invalid(trace_id, "enterprise_id")
    for name in ("role_id", "department_id"):
        if name not in body:
            fields[name] = None
            continue
        value = body[name]
        if value is None:
            fields[name] = None
            continue
        if not isinstance(value, str) or not 1 <= len(value) <= 64:
            return {}, _invalid(trace_id, name)
        fields[name] = value
    limit = fields["limit"]
    offset = fields["offset"]
    if "limit" in body and (type(limit) is not int or not 1 <= limit <= 100):
        return {}, _invalid(trace_id, "limit")
    if "offset" in body and (type(offset) is not int or offset < 0):
        return {}, _invalid(trace_id, "offset")
    if "limit" not in body:
        fields["limit"] = 20
    if "offset" not in body:
        fields["offset"] = 0
    for name in required:
        if name not in body:
            return {}, _invalid(trace_id, name)
    for name in uuid_fields:
        if not isinstance(body.get(name), str) or _UUID4.fullmatch(cast(str, body[name])) is None:
            return {}, _invalid(trace_id, name)
        fields[name] = body[name]
    if "expected_revision" in body:
        revision = body["expected_revision"]
        if type(revision) is not int or revision < 1:
            return {}, _invalid(trace_id, "expected_revision")
        fields["expected_revision"] = revision
    for name in (
        "source_label",
        "content",
        "provider_intent",
        "prompt_text",
        "execution_environment_ref",
        "role_id",
        "deadline_at",
    ):
        if name in body:
            fields[name] = body[name]
    if "execution_environment_ref" in body:
        environment = body["execution_environment_ref"]
        if environment is not None and (not isinstance(environment, str) or environment == ""):
            return {}, _invalid(trace_id, "execution_environment_ref")
        fields["execution_environment_ref"] = environment
    if "role_id" in required:
        role = body.get("role_id")
        if not isinstance(role, str) or not 1 <= len(role) <= 64:
            return {}, _invalid(trace_id, "role_id")
        fields["role_id"] = role
    if "source_label" in body and body["source_label"] not in _SOURCES:
        return {}, _invalid(trace_id, "source_label")
    if "provider_intent" in body and body["provider_intent"] != "SIMULATED_ONLY":
        return {}, _invalid(trace_id, "provider_intent")
    if "content" in body and (
        not isinstance(body["content"], str) or not 1 <= len(body["content"]) <= 8192
    ):
        return {}, _invalid(trace_id, "content")
    if "prompt_text" in body and (
        not isinstance(body["prompt_text"], str) or not 1 <= len(body["prompt_text"]) <= 8192
    ):
        return {}, _invalid(trace_id, "prompt_text")
    return fields, None


def _invalid(trace_id: str, field: str) -> dict[str, object]:
    return {
        "code": "VALIDATION_FAILED",
        "reason": "VALIDATION_FAILED",
        "dependency": None,
        "field": field,
        "trace_id": trace_id,
        "retryable": False,
    }


def _profile_problem(profile: EnterpriseProfile) -> str | None:
    if not profile.present:
        return "PROFILE_MISSING"
    if not profile.module_b_selected:
        return "MODULE_NOT_SELECTED"
    if profile.mode is None or profile.mode == "":
        return "MODE_MISSING"
    return None


def _adapter_declaration(mode: str) -> dict[str, object]:
    return {
        "adapter_key": ADAPTER_KEY,
        "mode": mode,
        "execution_environment_ref": None,
        "versions": version_block(),
        "usage": usage_block(),
        "cost": cost_block(),
        "route_status": "NOT_IN_P1",
    }


def _run_view(run: RunRecord) -> dict[str, object]:
    view: dict[str, object] = {
        "run_id": run.run_id,
        "session_id": run.session_id,
        "revision": run.revision_after,
        "run_status": run.run_status,
        "output_origin": run.output_origin,
        "data_origin": run.data_origin,
        "model_connection": run.model_connection,
        "completion_text": None,
        "versions": run.versions,
        "usage": run.usage,
        "cost": run.cost,
        "ambiguity_status": run.ambiguity_status,
        "supervisor_status": run.supervisor_status,
        "review_status": run.review_status,
        "feedback_ref": None,
    }
    if run.run_status == "SIMULATED_RECORDED":
        view["result_kind"] = "SIMULATED_RECORDED"
    return view


def _hash(payload: Mapping[str, object]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()
