"""Before/after readback for a Postgres process restart.

The coordinator restarts the database between the two steps. This file does not
restart anything and does not print the database URL.

    python tests/modules/ai_runtime/restart_readback.py before /tmp/b-restart.json
    python tests/modules/ai_runtime/restart_readback.py after /tmp/b-restart.json
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from uuid import UUID, uuid4

import psycopg

from ferx.modules.ai_runtime.postgres import PostgresSessions
from tests.modules.ai_runtime.d_setup import given_principal

_ACCESS = Path(__file__).resolve().parents[3] / "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json"
_MARKER = "restart-marker"


def _url() -> str:
    raw = json.loads(_ACCESS.read_text())
    return raw["database_url"].replace("postgresql+psycopg://", "postgresql://", 1)


def _postmaster() -> str:
    with psycopg.connect(_url()) as conn:
        row = conn.execute("select pg_postmaster_start_time()").fetchone()
    if row is None:
        raise RuntimeError("postmaster time missing")
    return row[0].isoformat()


def _digest(record: dict[str, str]) -> str:
    body = json.dumps(record, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def before(path: Path) -> None:
    store = PostgresSessions(json.loads(_ACCESS.read_text())["database_url"])
    tenant = uuid4()
    owner = given_principal(tenant)
    session = uuid4()
    message = uuid4()
    timed = uuid4()
    unknown_session = uuid4()
    unknown = uuid4()
    store.create_session(tenant_id=tenant, session_id=session, principal_id=owner)
    store.append_message(
        tenant_id=tenant, session_id=session, message_id=message, content=_MARKER
    )
    store.record_timed_out_run(tenant_id=tenant, session_id=session, run_id=timed)
    store.create_session(tenant_id=tenant, session_id=unknown_session, principal_id=owner)
    store.record_unknown_run(tenant_id=tenant, session_id=unknown_session, run_id=unknown)
    record = {
        "tenant_id": str(tenant),
        "session_id": str(session),
        "message_id": str(message),
        "message": _MARKER,
        "timed_run_id": str(timed),
        "unknown_session_id": str(unknown_session),
        "unknown_run_id": str(unknown),
    }
    record["record_digest"] = _digest(record)
    record["postmaster_before"] = _postmaster()
    path.write_text(json.dumps(record, indent=2) + "\n")
    print("phase before")
    print("postmaster", record["postmaster_before"])
    print("record_digest", record["record_digest"])
    print("session", record["session_id"])
    print("message", record["message_id"])
    print("timed_run", record["timed_run_id"])
    print("unknown_run", record["unknown_run_id"])


def after(path: Path) -> None:
    record = json.loads(path.read_text())
    store = PostgresSessions(json.loads(_ACCESS.read_text())["database_url"])
    tenant = UUID(record["tenant_id"])
    session = UUID(record["session_id"])
    if not store.session_exists(tenant_id=tenant, session_id=session):
        raise SystemExit("session missing")
    if store.session_revision(tenant_id=tenant, session_id=session) != 2:
        raise SystemExit("session revision changed")
    if store.message_session(tenant_id=tenant, session_id=session) != [record["message"]]:
        raise SystemExit("message missing")
    timed = store.read_run(tenant_id=tenant, run_id=UUID(record["timed_run_id"]))
    unknown = store.read_run(tenant_id=tenant, run_id=UUID(record["unknown_run_id"]))
    if timed is None or timed["run_status"] != "TIMED_OUT" or timed["cost"]["amount"] is not None:
        raise SystemExit("timed run missing")
    if unknown is None or unknown["run_status"] != "RESULT_UNKNOWN" or unknown["cost"]["amount"] is not None:
        raise SystemExit("unknown run missing")
    check = {key: record[key] for key in record if key not in {"record_digest", "postmaster_before", "postmaster_after"}}
    digest = _digest(check)
    if digest != record["record_digest"]:
        raise SystemExit("record digest mismatch")
    print("phase after")
    print("postmaster", _postmaster())
    print("record_digest", digest)
    print("session", record["session_id"])
    print("message", record["message"])
    print("timed", timed["run_status"])
    print("unknown", unknown["run_status"])


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in {"before", "after"}:
        raise SystemExit("usage: restart_readback.py before|after <ids.json>")
    path = Path(sys.argv[2])
    if sys.argv[1] == "before":
        before(path)
    else:
        after(path)


if __name__ == "__main__":
    main()
