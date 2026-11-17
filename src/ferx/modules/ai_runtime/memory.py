"""Process-local session store. This is not PostgreSQL and does not survive restart."""

from __future__ import annotations

from collections.abc import Callable
from threading import Lock

from ferx.modules.ai_runtime.ports import (
    IdempotencyRecord,
    MemoryUnit,
    MessageRecord,
    RunRecord,
    SessionRecord,
)


class InMemoryAiRepository:
    """Offline repository port. Callers must not treat it as a durable database."""

    def __init__(self, unit: MemoryUnit | None = None) -> None:
        self.unit = unit if unit is not None else MemoryUnit()
        self._lock = Lock()

    def find_session(self, session_id: str) -> SessionRecord | None:
        with self._lock:
            return self.unit.sessions.get(session_id)

    def find_run(self, run_id: str) -> RunRecord | None:
        with self._lock:
            return self.unit.runs.get(run_id)

    def list_messages(self, tenant_id: str, session_id: str) -> tuple[MessageRecord, ...]:
        with self._lock:
            return tuple(
                item
                for item in self.unit.messages
                if item.tenant_id == tenant_id and item.session_id == session_id
            )

    def sessions_for_role(self, tenant_id: str, role_id: str) -> tuple[SessionRecord, ...]:
        with self._lock:
            matched = [
                item
                for item in self.unit.sessions.values()
                if item.tenant_id == tenant_id and item.role_id == role_id
            ]
        return tuple(sorted(matched, key=lambda item: item.created_seq))

    def get_idempotency(
        self, tenant_id: str, operation: str, key: str
    ) -> IdempotencyRecord | None:
        with self._lock:
            return self.unit.idempotency.get((tenant_id, operation, key))

    def commit_session(
        self,
        record: SessionRecord,
        idempotency: IdempotencyRecord,
        *,
        confirm: Callable[[], bool],
        gate: Callable[[], str | None] | None = None,
    ) -> str:
        with self._lock:
            if (idempotency.tenant_id, idempotency.operation, idempotency.key) in (
                self.unit.idempotency
            ):
                return "CONFLICT"
            blocked = gate() if gate is not None else None
            if blocked is not None:
                return blocked
            if not confirm():
                return "AUDIT"
            self.unit.sequence += 1
            record.created_seq = self.unit.sequence
            self.unit.sessions[record.session_id] = record
            self.unit.idempotency[
                (idempotency.tenant_id, idempotency.operation, idempotency.key)
            ] = idempotency
        return "OK"

    def commit_message(
        self,
        message: MessageRecord,
        idempotency: IdempotencyRecord,
        *,
        expected_revision: int,
        confirm: Callable[[], bool],
        gate: Callable[[], str | None] | None = None,
    ) -> str | int:
        with self._lock:
            session = self.unit.sessions.get(message.session_id)
            if session is None or session.revision != expected_revision:
                return "STALE"
            key = (idempotency.tenant_id, idempotency.operation, idempotency.key)
            if key in self.unit.idempotency:
                return "CONFLICT"
            blocked = gate() if gate is not None else None
            if blocked is not None:
                return blocked
            if not confirm():
                return "AUDIT"
            session.revision = expected_revision + 1
            stored = MessageRecord(
                message_id=message.message_id,
                tenant_id=message.tenant_id,
                session_id=message.session_id,
                source_label=message.source_label,
                content=message.content,
                trust=message.trust,
                effect=message.effect,
                revision_after=session.revision,
            )
            self.unit.messages.append(stored)
            idempotency.output = _with_revision(idempotency.output, session.revision)
            self.unit.idempotency[key] = idempotency
            return session.revision

    def commit_run(
        self,
        run: RunRecord,
        idempotency: IdempotencyRecord,
        *,
        expected_revision: int,
        confirm: Callable[[], bool],
        gate: Callable[[], str | None] | None = None,
    ) -> str | int:
        with self._lock:
            session = self.unit.sessions.get(run.session_id)
            if session is None or session.revision != expected_revision:
                return "STALE"
            key = (idempotency.tenant_id, idempotency.operation, idempotency.key)
            if key in self.unit.idempotency:
                return "CONFLICT"
            blocked = gate() if gate is not None else None
            if blocked is not None:
                return blocked
            if not confirm():
                return "AUDIT"
            if idempotency.kind == "SUCCESS":
                session.revision = expected_revision + 1
            stored = RunRecord(
                run_id=run.run_id,
                tenant_id=run.tenant_id,
                session_id=run.session_id,
                revision_after=session.revision,
                run_status=run.run_status,
                output_origin=run.output_origin,
                data_origin=run.data_origin,
                model_connection=run.model_connection,
                completion_text=None,
                versions=run.versions,
                usage=run.usage,
                cost=run.cost,
                ambiguity_status=run.ambiguity_status,
                supervisor_status=run.supervisor_status,
                review_status=run.review_status,
                feedback_ref=None,
            )
            self.unit.runs[stored.run_id] = stored
            if idempotency.kind == "SUCCESS":
                idempotency.output = _with_revision(idempotency.output, session.revision)
            self.unit.idempotency[key] = idempotency
            return session.revision

    def commit_cancel(
        self,
        run_id: str,
        idempotency: IdempotencyRecord,
        *,
        confirm: Callable[[], bool],
        gate: Callable[[], str | None] | None = None,
    ) -> str:
        with self._lock:
            run = self.unit.runs.get(run_id)
            if run is None:
                return "MISSING"
            if run.run_status != "SIMULATED_RECORDED":
                return "KEPT"
            key = (idempotency.tenant_id, idempotency.operation, idempotency.key)
            if key in self.unit.idempotency:
                return "CONFLICT"
            blocked = gate() if gate is not None else None
            if blocked is not None:
                return blocked
            if not confirm():
                return "AUDIT"
            self.unit.runs[run_id] = RunRecord(
                run_id=run.run_id,
                tenant_id=run.tenant_id,
                session_id=run.session_id,
                revision_after=run.revision_after,
                run_status="CANCELLED",
                output_origin=run.output_origin,
                data_origin=run.data_origin,
                model_connection=run.model_connection,
                completion_text=None,
                versions=run.versions,
                usage=run.usage,
                cost=run.cost,
                ambiguity_status=run.ambiguity_status,
                supervisor_status=run.supervisor_status,
                review_status=run.review_status,
                feedback_ref=None,
            )
            self.unit.idempotency[key] = idempotency
        return "OK"


def _with_revision(
    output: dict[str, object] | None, revision: int
) -> dict[str, object] | None:
    if output is None:
        return None
    copied = dict(output)
    copied["revision"] = revision
    return copied
