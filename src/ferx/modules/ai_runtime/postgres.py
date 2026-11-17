"""PostgreSQL store for installed B session tables.

The runtime role inserts rows and updates the granted columns. It does not
change the migration. A later process reads a committed session with a new connection.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from uuid import UUID, uuid4

import psycopg

_VERSIONS = (
    '{"model_version":null,"prompt_version":null,"agent_version":null,'
    '"status":"NOT_CONNECTED","adapter_key":"SIMULATED_PLACEHOLDER","route_status":"NOT_IN_P1"}'
)
_USAGE = '{"status":"UNKNOWN","input_tokens":null,"output_tokens":null}'
_COST = '{"status":"UNKNOWN","amount":null,"currency":null}'


class RevisionConflict(Exception):
    """A message is not written when the session revision has moved."""


class IdempotencyConflict(Exception):
    """The same key cannot create a second session with a different mode."""


class ApprovalRefused(Exception):
    """A caller-supplied approval reference does not create a session."""


class PrincipalMissing(Exception):
    """The session owner must already exist in D. B does not insert principals."""


class GateRefusal(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class PostgresSessions:
    def __init__(self, database_url: str) -> None:
        self._url = _normalize(database_url)

    def create_session(
        self, *, tenant_id: UUID, session_id: UUID, principal_id: UUID
    ) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            _require_principal(conn, tenant_id, principal_id)
            audit_ref = _audit(conn, tenant_id, action="create_session", object_id=session_id)
            seq = conn.execute(
                "select coalesce(max(created_seq), 0) + 1 from b_session where tenant_id = %s",
                (tenant_id,),
            ).fetchone()
            next_seq = 1 if seq is None else seq[0]
            conn.execute(
                """
                insert into b_session (
                    tenant_id, session_id, principal_id, role_id, department_id,
                    binding_scope, mode_at_creation, execution_environment_ref,
                    revision, created_seq, audit_ref
                )
                values (%s, %s, %s, null, null, null, 'AGENT_PLACEHOLDER', null, 1, %s, %s)
                """,
                (tenant_id, session_id, principal_id, next_seq, audit_ref),
            )

    def create_session_once(
        self,
        *,
        tenant_id: UUID,
        session_id: UUID,
        principal_id: UUID,
        idempotency_key: UUID,
        mode: str = "AGENT_PLACEHOLDER",
        approval_ref: str | None = None,
    ) -> UUID:
        if approval_ref:
            raise ApprovalRefused()
        payload_hash = hashlib.sha256(mode.encode()).hexdigest()
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            prior = conn.execute(
                """
                select payload_hash, output from b_idempotency
                where tenant_id = %s and operation = 'create_session' and idempotency_key = %s
                """,
                (tenant_id, idempotency_key),
            ).fetchone()
            if prior is not None:
                if prior[0] != payload_hash:
                    raise IdempotencyConflict()
                return UUID(str(prior[1]["session_id"]))
            _require_principal(conn, tenant_id, principal_id)
            audit_ref = _audit(conn, tenant_id, action="create_session", object_id=session_id)
            seq = conn.execute(
                "select coalesce(max(created_seq), 0) + 1 from b_session where tenant_id = %s",
                (tenant_id,),
            ).fetchone()
            next_seq = 1 if seq is None else seq[0]
            conn.execute(
                """
                insert into b_session (
                    tenant_id, session_id, principal_id, role_id, department_id,
                    binding_scope, mode_at_creation, execution_environment_ref,
                    revision, created_seq, audit_ref
                )
                values (%s, %s, %s, null, null, null, %s, null, 1, %s, %s)
                """,
                (tenant_id, session_id, principal_id, mode, next_seq, audit_ref),
            )
            ledger = _audit(conn, tenant_id, action="create_session", object_id=idempotency_key)
            conn.execute(
                """
                insert into b_idempotency (
                    tenant_id, operation, idempotency_key, payload_hash, kind, output, audit_ref
                )
                values (%s, 'create_session', %s, %s, 'SUCCESS', %s::jsonb, %s)
                """,
                (
                    tenant_id,
                    idempotency_key,
                    payload_hash,
                    json.dumps({"session_id": str(session_id)}),
                    ledger,
                ),
            )
        return session_id

    def append_at_revision(
        self,
        *,
        tenant_id: UUID,
        session_id: UUID,
        message_id: UUID,
        content: str,
        expected_revision: int,
    ) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            current = conn.execute(
                "select revision from b_session where tenant_id = %s and session_id = %s",
                (tenant_id, session_id),
            ).fetchone()
            if current is None or int(current[0]) != expected_revision:
                raise RevisionConflict()
            audit_ref = _audit(conn, tenant_id, action="append_message", object_id=message_id)
            conn.execute(
                """
                insert into b_message (
                    tenant_id, message_id, session_id, source_label, content,
                    trust, effect, revision_after, audit_ref
                )
                values (%s, %s, %s, 'USER_TEXT', %s, 'UNTRUSTED', 'NONE', %s, %s)
                """,
                (tenant_id, message_id, session_id, content, expected_revision + 1, audit_ref),
            )
            session_audit = _audit(conn, tenant_id, action="append_message", object_id=session_id)
            conn.execute(
                """
                update b_session
                set revision = %s, audit_ref = %s
                where tenant_id = %s and session_id = %s and revision = %s
                """,
                (expected_revision + 1, session_audit, tenant_id, session_id, expected_revision),
            )

    def session_without_audit_does_not_remain(
        self, *, tenant_id: UUID, session_id: UUID, principal_id: UUID
    ) -> bool:
        with psycopg.connect(self._url) as conn:
            try:
                with conn.transaction():
                    _tenant(conn, tenant_id)
                    _require_principal(conn, tenant_id, principal_id)
                    conn.execute(
                        """
                        insert into b_session (
                            tenant_id, session_id, principal_id, role_id, department_id,
                            binding_scope, mode_at_creation, execution_environment_ref,
                            revision, created_seq, audit_ref
                        )
                        values (%s, %s, %s, null, null, null, 'AGENT_PLACEHOLDER', null, 1, 1, %s)
                        """,
                        (tenant_id, session_id, principal_id, uuid4()),
                    )
            except psycopg.Error:
                return self.session_exists(tenant_id=tenant_id, session_id=session_id) is False
        return False

    def append_message(
        self, *, tenant_id: UUID, session_id: UUID, message_id: UUID, content: str
    ) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            audit_ref = _audit(conn, tenant_id, action="append_message", object_id=message_id)
            conn.execute(
                """
                insert into b_message (
                    tenant_id, message_id, session_id, source_label, content,
                    trust, effect, revision_after, audit_ref
                )
                values (%s, %s, %s, 'USER_TEXT', %s, 'UNTRUSTED', 'NONE', 2, %s)
                """,
                (tenant_id, message_id, session_id, content, audit_ref),
            )
            session_audit = _audit(conn, tenant_id, action="append_message", object_id=session_id)
            conn.execute(
                """
                update b_session
                set revision = 2, audit_ref = %s
                where tenant_id = %s and session_id = %s and revision = 1
                """,
                (session_audit, tenant_id, session_id),
            )

    def refuse_closed_session(
        self, *, tenant_id: UUID, session_id: UUID, principal_id: UUID
    ) -> str:
        """Do not insert a session when the module is off or the profile is absent."""
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            state = conn.execute(
                """
                select state from g_module_states
                where tenant_id = %s and module_id = 'B'
                """,
                (tenant_id,),
            ).fetchone()
            if state is not None and state[0] == "DISABLED":
                code = "MODULE_DISABLED"
            elif conn.execute(
                "select 1 from l_instance_profile where tenant_id = %s",
                (str(tenant_id),),
            ).fetchone() is None:
                code = "CONFIG_MISSING"
            else:
                code = ""
            if code:
                raise GateRefusal(code)
            _require_principal(conn, tenant_id, principal_id)
            audit_ref = _audit(conn, tenant_id, action="create_session", object_id=session_id)
            conn.execute(
                """
                insert into b_session (
                    tenant_id, session_id, principal_id, role_id, department_id,
                    binding_scope, mode_at_creation, execution_environment_ref,
                    revision, created_seq, audit_ref
                )
                values (%s, %s, %s, null, null, null, 'AGENT_PLACEHOLDER', null, 1, 1, %s)
                """,
                (tenant_id, session_id, principal_id, audit_ref),
            )
        return "CREATED"

    def mark_module_disabled(self, *, tenant_id: UUID) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            conn.execute(
                """
                insert into g_module_states (
                    tenant_id, module_id, state, revision, manifest_version
                )
                values (%s, 'B', 'DISABLED', 1, '0.1.0')
                on conflict (tenant_id, module_id) do update set state = 'DISABLED'
                """,
                (tenant_id,),
            )

    def record_timed_out_run(self, *, tenant_id: UUID, session_id: UUID, run_id: UUID) -> None:
        self._insert_run(tenant_id, session_id, run_id, "TIMED_OUT")

    def record_unknown_run(self, *, tenant_id: UUID, session_id: UUID, run_id: UUID) -> None:
        self._insert_run(tenant_id, session_id, run_id, "RESULT_UNKNOWN")

    def cancel_unknown_run(self, *, tenant_id: UUID, run_id: UUID) -> str:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            row = conn.execute(
                "select run_status from b_run where tenant_id = %s and run_id = %s",
                (tenant_id, run_id),
            ).fetchone()
            if row is None or row[0] == "RESULT_UNKNOWN":
                return "RESULT_UNKNOWN"
        return str(row[0])

    def audit_mentions(self, *, tenant_id: UUID, object_id: UUID, text: str) -> bool:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            rows = conn.execute(
                """
                select payload::text from d_audit_events
                where tenant_id = %s and payload->>'object_id' = %s
                """,
                (tenant_id, str(object_id)),
            ).fetchall()
        return any(text in row[0] for row in rows)

    def record_simulated_run(self, *, tenant_id: UUID, session_id: UUID, run_id: UUID) -> None:
        self._insert_run(tenant_id, session_id, run_id, "SIMULATED_RECORDED")

    def session_exists(self, *, tenant_id: UUID, session_id: UUID) -> bool:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            row = conn.execute(
                "select 1 from b_session where tenant_id = %s and session_id = %s",
                (tenant_id, session_id),
            ).fetchone()
        return row is not None

    def session_revision(self, *, tenant_id: UUID, session_id: UUID) -> int | None:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            row = conn.execute(
                "select revision from b_session where tenant_id = %s and session_id = %s",
                (tenant_id, session_id),
            ).fetchone()
        if row is None:
            return None
        return int(row[0])

    def message_session(self, *, tenant_id: UUID, session_id: UUID) -> list[str]:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            rows = conn.execute(
                "select content from b_message where tenant_id = %s and session_id = %s",
                (tenant_id, session_id),
            ).fetchall()
        return [str(row[0]) for row in rows]

    def cancel_recorded_run(self, *, tenant_id: UUID, run_id: UUID) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            audit_ref = _audit(conn, tenant_id, action="cancel_run", object_id=run_id)
            conn.execute(
                """
                update b_run
                set run_status = 'CANCELLED', audit_ref = %s
                where tenant_id = %s and run_id = %s and run_status = 'SIMULATED_RECORDED'
                """,
                (audit_ref, tenant_id, run_id),
            )

    def reject_environment(self, *, tenant_id: UUID, session_id: UUID, principal_id: UUID) -> bool:
        with psycopg.connect(self._url) as conn:
            try:
                with conn.transaction():
                    _tenant(conn, tenant_id)
                    _require_principal(conn, tenant_id, principal_id)
                    audit_ref = _audit(conn, tenant_id, action="create_session", object_id=session_id)
                    conn.execute(
                        """
                        insert into b_session (
                            tenant_id, session_id, principal_id, role_id, department_id,
                            binding_scope, mode_at_creation, execution_environment_ref,
                            revision, created_seq, audit_ref
                        )
                        values (%s, %s, %s, null, null, null, 'BOT_PLACEHOLDER', 'cloud-computer', 1, 1, %s)
                        """,
                        (tenant_id, session_id, principal_id, audit_ref),
                    )
            except psycopg.Error:
                return self.session_exists(tenant_id=tenant_id, session_id=session_id) is False
        return False

    def _insert_run(self, tenant_id: UUID, session_id: UUID, run_id: UUID, status: str) -> None:
        with psycopg.connect(self._url) as conn, conn.transaction():
            _tenant(conn, tenant_id)
            audit_ref = _audit(conn, tenant_id, action="simulated_run", object_id=run_id)
            conn.execute(
                """
                insert into b_run (
                    tenant_id, run_id, session_id, revision_after, run_status,
                    output_origin, data_origin, model_connection, completion_text,
                    versions, usage, cost, ambiguity_status, supervisor_status,
                    review_status, feedback_ref, audit_ref
                )
                values (
                    %s, %s, %s, 2, %s,
                    'SIMULATED', 'SYNTHETIC', 'NOT_CONNECTED', null,
                    %s::jsonb, %s::jsonb, %s::jsonb, 'AMBIGUITY_UNRESOLVED', 'NOT_IN_P1',
                    'NOT_IN_P1', null, %s
                )
                """,
                (tenant_id, run_id, session_id, status, _VERSIONS, _USAGE, _COST, audit_ref),
            )

    def read_message(self, *, tenant_id: UUID, message_id: UUID) -> Mapping[str, object] | None:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            row = conn.execute(
                """
                select session_id, content
                from b_message
                where tenant_id = %s and message_id = %s
                """,
                (tenant_id, message_id),
            ).fetchone()
        if row is None:
            return None
        return {"session_id": row[0], "content": row[1]}

    def read_run(self, *, tenant_id: UUID, run_id: UUID) -> Mapping[str, object] | None:
        with psycopg.connect(self._url) as conn:
            _tenant(conn, tenant_id)
            row = conn.execute(
                """
                select run_status, cost, completion_text, model_connection
                from b_run
                where tenant_id = %s and run_id = %s
                """,
                (tenant_id, run_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "run_status": row[0],
            "cost": row[1],
            "completion_text": row[2],
            "model_connection": row[3],
        }


def _normalize(database_url: str) -> str:
    prefix = "postgresql+psycopg://"
    if database_url.startswith(prefix):
        return "postgresql://" + database_url[len(prefix) :]
    return database_url


def _tenant(conn: psycopg.Connection[tuple[object, ...]], tenant_id: UUID) -> None:
    conn.execute("select set_config('ferx.tenant_id', %s, true)", (str(tenant_id),))


def _require_principal(conn: psycopg.Connection[tuple[object, ...]], tenant_id: UUID, principal_id: UUID) -> None:
    row = conn.execute(
        "select 1 from d_principals where tenant_id = %s and principal_id = %s",
        (tenant_id, principal_id),
    ).fetchone()
    if row is None:
        raise PrincipalMissing()


def _audit(
    conn: psycopg.Connection[tuple[object, ...]],
    tenant_id: UUID,
    *,
    action: str,
    object_id: UUID,
) -> UUID:
    payload = {"action": action, "object_id": str(object_id)}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(raw.encode()).hexdigest()
    event_id = uuid4()
    conn.execute(
        """
        insert into d_audit_events (
            tenant_id, event_id, audit_ref, action, occurred_at, payload_digest, payload
        )
        values (%s, %s, %s, %s, clock_timestamp(), %s, %s::jsonb)
        """,
        (tenant_id, event_id, event_id, action, digest, raw),
    )
    return event_id
