"""D provider composition in the exact already registered author DEV tasks."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

import psycopg
from psycopg.pq import TransactionStatus
from sqlalchemy import text
from sqlalchemy.orm import Session

TASK = "P1-D-M1-01"
BASE = "9fff210d3d6403f05c34dfa02aad2ac7fc0acf12"
BRANCH = "codex/kickoff-20261006/codex/d-m1"
HEAD = "0003_b_c_l_runtime"
PATHS = [
    "src/ferx/modules/security",
    "contracts/D",
    "docs/modules/D",
    "tests/modules/security",
]


# These are existing admitted caller tasks, not new write scopes. A G/public
# composition must use its own exact admission when it consumes D as a provider.
CALLERS = {
    TASK: (BASE, BRANCH, PATHS),
    "P1-G-M1-01": (
        BASE,
        "codex/kickoff-20261006/codex/g-m1",
        [
            "src/ferx/modules/configuration",
            "contracts/G",
            "docs/modules/G",
            "tests/modules/configuration",
        ],
    ),
    "P1-COMMON-M1-01": (
        "13918626cf6b3db9b9184e28742d760cd52cee11",
        "codex/kickoff-20261008/codex/common-runtime-m1",
        [
            "migrations/env.py",
            "migrations/versions/0002_d_g_runtime.py",
            "src/ferx/bootstrap/p1_runtime.py",
            "tests/common/test_p1_runtime.py",
            "docs/public/P1-COMMON-M1-01-精确迁移DDL提案.json",
            "docs/public/P1-COMMON-M1-01-运行装配与准入提案.md",
            "migrations/versions/0003_b_c_l_runtime.py",
        ],
    ),
}
for _module, _directory in (("E", "integration"), ("F", "ops"), ("L", "instances")):
    CALLERS["P1-" + _module + "-M1-01"] = (
        BASE,
        "codex/kickoff-20261006/grok-build/" + _module.lower() + "-m1",
        [
            "src/ferx/modules/" + _directory,
            "contracts/" + _module,
            "docs/modules/" + _module,
            "tests/modules/" + _directory,
        ],
    )
CALLER_SEATS = {
    task: (
        "grok-build" if task in {"P1-E-M1-01", "P1-F-M1-01", "P1-L-M1-01"} else "codex"
    )
    for task in CALLERS
}
SUPPORTED_HEADS = {"0003_b_c_l_runtime", "0004_l_publish_commit"}
CALLERS["P1-COMMON-M1-01"][2].append("migrations/versions/0004_l_publish_commit.py")


# Consumer profiles are not grants. Every M2 use needs its own sealed current
# registration, source and real runtime evidence; M1 records remain historical.
M2_CALLERS = {
    f"P1-{module}-M2-01": module
    for module in ("D", "B", "C", "G", "E", "F", "L", "COMMON")
}
M2_RUNTIME_HEAD = "0004_l_publish_commit"


def _unique_json(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DevAdmissionUnavailable("duplicate current task metadata")
        result[key] = value
    return result


def _m2_current_spec(
    baseline: dict[str, Any], task: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    records = baseline.get("per_task_records")
    if not isinstance(records, dict) or task not in records:
        raise DevAdmissionUnavailable("M2 current task is not registered")
    current = baseline.get("current_task_id")
    if current != task and not (current is None and set(records) == {task}):
        raise DevAdmissionUnavailable("M2 current caller differs")
    spec = records[task]
    module = M2_CALLERS[task]
    if not isinstance(spec, dict):
        raise DevAdmissionUnavailable("M2 current record is malformed")
    gate = _installed_gate()
    if module == "COMMON":
        paths = [
            "src/ferx/bootstrap/p1_runtime.py",
            "tests/common/test_p1_runtime.py",
            "docs/public/P1-COMMON-M2-01-运行装配.md",
        ]
        kind = "PUBLIC_RUNTIME"
    else:
        directory = gate.MODULE_DIRECTORIES[module]
        paths = [
            "src/ferx/modules/" + directory,
            "contracts/" + module,
            "docs/modules/" + module,
            "tests/modules/" + directory,
        ]
        kind = "MODULE"
    if (
        spec.get("phase") != "P1"
        or spec.get("milestone") != "M2"
        or spec.get("module") != module
        or spec.get("task_kind") != kind
        or spec.get("m2_gate_ready") is not True
        or spec.get("role_id") != os.environ.get("FERX_ROLE")
        or os.environ.get("FERX_OWNER_EPOCH") != str(spec.get("owner_epoch"))
        or not re.fullmatch(r"[0-9a-f]{40}", str(spec.get("runtime_source_commit", "")))
        or spec["runtime_source_commit"] != os.environ.get("FERX_SOURCE_COMMIT")
        or spec.get("actual_dev_head") != M2_RUNTIME_HEAD
    ):
        raise DevAdmissionUnavailable("M2 current role/source/runtime differs")
    expected = {
        "task_id": task,
        "owner_seat": spec.get("owner_seat"),
        "owner_epoch": spec.get("owner_epoch"),
        "base_commit": spec.get("base_commit"),
        "task_branch": spec.get("task_branch"),
        "allowed_paths": paths,
        "state": "READY",
        "requires_database": True,
        "actual_dev_head": M2_RUNTIME_HEAD,
    }
    return spec, expected


class DevAdmissionUnavailable(ValueError):
    """Current author/task/runtime admission is absent or changed."""


@lru_cache(maxsize=1)
def _installed_gate() -> Any:
    # The old author baseline's scripts are historical. Only the installed
    # launcher tool is trusted here; it is mounted readonly at this exact path.
    path = Path("/opt/ferx-tools/ferx_sandbox.py")
    spec = importlib.util.spec_from_file_location("_ferx_installed_dev_gate", path)
    if spec is None or spec.loader is None:
        raise DevAdmissionUnavailable("installed DEV gate unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    # The signed T01 is projected readonly at the runtime's document root.
    cast(Any, module).ROOT = Path("/workspace")
    return module


class DevRuntimeAdmission:
    """A readonly binding to an existing caller admission, not a new approval."""

    def __init__(self) -> None:
        self._binding = os.environ.get("FERX_DEV_TASK_CONTEXT", "")
        self.require_current()

    def verify_session(self, session: Session) -> None:
        """Check the actual connection before tenant lookup or business SQL."""
        self.require_current()
        if session.get_bind().dialect.name != "postgresql":
            raise DevAdmissionUnavailable("restricted PostgreSQL DEV required")
        row = session.execute(
            text(
                "SELECT current_database(),current_user,session_user,"
                "current_setting('server_version_num')::int/10000,"
                "rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,"
                "pg_has_role(current_user,'ferx_business_owner','MEMBER'),"
                "has_database_privilege(current_user,current_database(),'TEMP') "
                "FROM pg_roles WHERE rolname=current_user"
            )
        ).one()
        if tuple(row) != (
            "ferx_business_dev",
            "ferx_business_runtime",
            "ferx_business_runtime",
            17,
            False,
            False,
            False,
            False,
            False,
            False,
        ):
            raise DevAdmissionUnavailable("connection differs from admitted DEV role")
        rows = session.execute(
            text(
                "SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,"
                "pg_get_userbyid(c.relowner) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public' AND c.relname IN "
                "('d_principals','d_roles','d_principal_roles','d_grants',"
                "'d_security_requests','d_audit_events','d_change_records')"
            )
        ).all()
        if len(rows) != 7 or any(
            tuple(row[1:]) != (True, True, "ferx_business_owner") for row in rows
        ):
            raise DevAdmissionUnavailable("admitted D schema/forced RLS unavailable")

    def verify_cursor(self, cursor: psycopg.Cursor[tuple[object, ...]]) -> None:
        """Check a caller-owned psycopg transaction without opening a connection."""
        self.require_current()
        connection = cursor.connection
        if (
            cursor.closed
            or connection.closed
            or connection.autocommit
            or connection.info.transaction_status != TransactionStatus.INTRANS
        ):
            raise DevAdmissionUnavailable("active admitted cursor required")
        cursor.execute(
            "SELECT current_database(),current_user,session_user,"
            "current_setting('server_version_num')::int/10000,"
            "rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,"
            "pg_has_role(current_user,'ferx_business_owner','MEMBER'),"
            "has_database_privilege(current_user,current_database(),'TEMP') "
            "FROM pg_roles WHERE rolname=current_user"
        )
        if cursor.fetchone() != (
            "ferx_business_dev",
            "ferx_business_runtime",
            "ferx_business_runtime",
            17,
            False,
            False,
            False,
            False,
            False,
            False,
        ):
            raise DevAdmissionUnavailable("cursor differs from admitted DEV role")
        cursor.execute(
            "SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,pg_get_userbyid(c.relowner) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relname IN "
            "('d_principals','d_roles','d_principal_roles','d_grants',"
            "'d_security_requests','d_audit_events','d_change_records')"
        )
        rows = cursor.fetchall()
        if len(rows) != 7 or any(
            tuple(row[1:]) != (True, True, "ferx_business_owner") for row in rows
        ):
            raise DevAdmissionUnavailable("cursor admitted D forced RLS unavailable")

    def require_current(self) -> None:
        try:
            task = os.environ.get("FERX_TASK_ID", "")
            if (
                task not in CALLERS
                and task not in M2_CALLERS
                or (
                    os.environ.get("FERX_DEV_TASK_CONTEXT") != self._binding
                    or os.environ.get("FERX_DEV_EVIDENCE_ROOT")
                    != "/run/ferx/dev-control"
                )
            ):
                raise ValueError()
            m2 = task in M2_CALLERS
            hook = _unique_json if m2 else None
            binding = json.loads(self._binding, object_pairs_hook=hook)
            baseline = json.loads(
                Path("BASELINE.json").read_text(), object_pairs_hook=hook
            )
            if not isinstance(baseline, dict):
                raise TypeError()
            if m2:
                spec, expected = _m2_current_spec(baseline, task)
                base, branch, paths = (
                    spec["base_commit"],
                    spec["task_branch"],
                    expected["allowed_paths"],
                )
                seat, epoch = spec["owner_seat"], spec["owner_epoch"]
            else:
                base, branch, paths = CALLERS[task]
                seat = CALLER_SEATS[task]
                spec = baseline["task_records"][task]
                if baseline["current_task_id"] != task:
                    raise ValueError()
                epoch = 4 if seat == "grok-build" else 2
                if seat == "grok-build" and (
                    spec.get("author_id") != "antigravity-efl"
                    or baseline.get("author_id") != "antigravity-efl"
                    or spec.get("actual_dev_head") != "0004_l_publish_commit"
                ):
                    raise ValueError()
                expected = {
                    "task_id": task,
                    "owner_seat": seat,
                    "owner_epoch": epoch,
                    "base_commit": base,
                    "task_branch": branch,
                    "state": "READY",
                    "requires_database": True,
                    "actual_dev_head": spec.get("actual_dev_head"),
                    "allowed_paths": paths,
                }
            head = spec.get("actual_dev_head")
            if head not in SUPPORTED_HEADS:
                raise ValueError()
            if any(spec.get(k) != v for k, v in expected.items()) or (
                type(spec.get("owner_epoch")) is not int
                or spec.get("requires_database") is not True
                or type(baseline.get("owner_epoch")) is not int
                or baseline.get("owner_epoch") != epoch
                or baseline.get("base_commit") != base
            ):
                raise ValueError()
            if (
                not isinstance(binding, dict)
                or any(
                    binding.get(k) != v
                    for k, v in {
                        "schema": "FERX-ADMITTED-AUTHOR-DEV-CONTEXT-v1",
                        "task_id": task,
                        "owner_seat": seat,
                        "owner_epoch": epoch,
                        "base_commit": base,
                        "migration_head": head,
                        "database_scope": spec["database_scope"],
                        "database_admission": spec["database_admission"],
                    }.items()
                )
                or type(binding.get("owner_epoch")) is not int
                or not re.fullmatch(
                    r"[0-9a-f]{40}", str(binding.get("source_commit", ""))
                )
                or (
                    m2 and binding.get("source_commit") != spec["runtime_source_commit"]
                )
            ):
                raise ValueError()
            gate = _installed_gate()
            control = Path("/run/ferx/dev-control")
            gate.validate_database_admission(spec, control, action="LIVE_RUNTIME")
            admission = gate.read_bound_evidence(control, spec["database_admission"])
            if any(
                admission.get(k) != v
                for k, v in {
                    "publisher": "FIRST_COORDINATOR",
                    "decision": "APPROVED_RESTRICTED_DEV_ACCESS",
                    "database": "ferx_business_dev",
                    "runtime_role": "ferx_business_runtime",
                    "owner_role": "ferx_business_owner",
                    "current_database_head": head,
                }.items()
            ):
                raise ValueError()
        except Exception:  # noqa: BLE001 -- sanitize the admission boundary
            raise DevAdmissionUnavailable(
                "current D DEV admission unavailable"
            ) from None
