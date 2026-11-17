"""G provider composition in the exact already registered author DEV tasks."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

TASK = "P1-G-M1-01"
BASE = "9fff210d3d6403f05c34dfa02aad2ac7fc0acf12"
BRANCH = "codex/kickoff-20261006/codex/g-m1"
HEAD = "0003_b_c_l_runtime"
PATHS = [
    "src/ferx/modules/configuration",
    "contracts/G",
    "docs/modules/G",
    "tests/modules/configuration",
]

TASK_M2 = "P1-G-M2-01"
BASE_M2 = "7c2fe2332f23ac5d985896dfd4ae3f5907cfad93"
BRANCH_M2 = "antigravity/p1-m2-20261013/g"
HEAD_M2 = "0004_l_publish_commit"

SUPPORTED_HEADS = {"0003_b_c_l_runtime", "0004_l_publish_commit"}

# Exact admitted caller profiles with strict binding requirements.
CALLER_PROFILES: dict[str, dict[str, Any]] = {
    TASK: {
        "owner_seat": "codex",
        "owner_epoch": 2,
        "author_id": "codex",
        "base_commit": BASE,
        "task_branch": BRANCH,
        "allowed_paths": list(PATHS),
        "supported_heads": SUPPORTED_HEADS,
    },
    TASK_M2: {
        "owner_seat": "antigravity",
        "owner_epoch": 2,
        "author_id": "antigravity-dev",
        "base_commit": BASE_M2,
        "task_branch": BRANCH_M2,
        "allowed_paths": list(PATHS),
        "supported_heads": {"0004_l_publish_commit"},
    },
    "P1-COMMON-M1-01": {
        "owner_seat": "codex",
        "owner_epoch": 2,
        "author_id": "codex",
        "base_commit": "13918626cf6b3db9b9184e28742d760cd52cee11",
        "task_branch": "codex/kickoff-20261008/codex/common-runtime-m1",
        "allowed_paths": [
            "migrations/env.py",
            "migrations/versions/0002_d_g_runtime.py",
            "src/ferx/bootstrap/p1_runtime.py",
            "tests/common/test_p1_runtime.py",
            "docs/public/P1-COMMON-M1-01-精确迁移DDL提案.json",
            "docs/public/P1-COMMON-M1-01-运行装配与准入提案.md",
            "migrations/versions/0003_b_c_l_runtime.py",
            "migrations/versions/0004_l_publish_commit.py",
        ],
        "supported_heads": SUPPORTED_HEADS,
    },
    "P1-COMMON-M2-01": {
        "owner_seat": "codex",
        "owner_epoch": 3,
        "author_id": "codex-dev",
        "base_commit": "50cd5c9f24a49b0416dc8fee37b513e3521dd156",
        "task_branch": "codex/p1-m2-20261014/common",
        "allowed_paths": [
            "src/ferx/bootstrap/p1_runtime.py",
            "tests/common/test_p1_runtime.py",
            "docs/public/P1-COMMON-M2-01-运行装配.md",
        ],
        "execution_task_document": "docs/派工包/P1-M2开工-20261012/tasks/P1-COMMON-M2-01-T01.md",
        "execution_task_document_sha256": "354ae8d069e7f2577dc4b5cb59c39e0f3aed8a7d6b026102d0666b5e3cc8424a",
        "supported_heads": {"0004_l_publish_commit"},
    },
    "P1-L-M2-01": {
        "owner_seat": "grok-bot",
        "owner_epoch": 6,
        "author_id": "grok-bot",
        "role_id": "grok-bot",
        "base_commit": "3a6334f4e5fe9ab09ed94c246b670f8c395d22a7",
        "task_branch": "codex/p1-m2-20261016/grok-bot-l",
        "allowed_paths": [
            "src/ferx/modules/instances",
            "contracts/L",
            "docs/modules/L",
            "tests/modules/instances",
        ],
        "execution_task_document": "docs/派工包/P1-M2开工-20261012/tasks/P1-L-M2-01-T01.md",
        "execution_task_document_sha256": "a8df566199f352165b89d847b81faad2fa575e4f974e964f9d257b431bf0f49b",
        "supported_heads": {"0004_l_publish_commit"},
    },
    "P1-F-M2-01": {
        "owner_seat": "grok-build",
        "owner_epoch": 5,
        "author_id": "grok-build-dev",
        "base_commit": "7c2fe2332f23ac5d985896dfd4ae3f5907cfad93",
        "task_branch": "grok-build/p1-m2-20261013/f",
        "allowed_paths": [
            "src/ferx/modules/ops",
            "contracts/F",
            "docs/modules/F",
            "tests/modules/ops",
        ],
        "execution_task_document": "docs/派工包/P1-M2开工-20261012/tasks/P1-F-M2-01-T01.md",
        "execution_task_document_sha256": "ec449aabc7b282195a75fafcecaeb0afcf2f4275d3c743136a468836e5433a50",
        "supported_heads": {"0004_l_publish_commit"},
    },
}

for _module, _directory in (("E", "integration"), ("F", "ops"), ("L", "instances")):
    CALLER_PROFILES["P1-" + _module + "-M1-01"] = {
        "owner_seat": "grok-build",
        "owner_epoch": 4,
        "author_id": "antigravity-efl",
        "base_commit": BASE,
        "task_branch": "codex/kickoff-20261006/grok-build/" + _module.lower() + "-m1",
        "allowed_paths": [
            "src/ferx/modules/" + _directory,
            "contracts/" + _module,
            "docs/modules/" + _module,
            "tests/modules/" + _directory,
        ],
        "supported_heads": {"0004_l_publish_commit"},
    }

# Backward-compatible mappings
CALLERS = {
    task: (p["base_commit"], p["task_branch"], list(p["allowed_paths"]))
    for task, p in CALLER_PROFILES.items()
}

CALLER_SEATS = {task: p["owner_seat"] for task, p in CALLER_PROFILES.items()}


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
                "('g_configurations','g_versions','g_module_states',"
                "'g_requests','g_activation_history')"
            )
        ).all()
        if len(rows) != 5 or any(
            tuple(row[1:]) != (True, True, "ferx_business_owner") for row in rows
        ):
            raise DevAdmissionUnavailable("admitted G schema/forced RLS unavailable")

    def require_current(self) -> None:
        try:
            task = os.environ.get("FERX_TASK_ID", "")
            if task not in CALLER_PROFILES or (
                os.environ.get("FERX_DEV_TASK_CONTEXT") != self._binding
                or os.environ.get("FERX_DEV_EVIDENCE_ROOT") != "/run/ferx/dev-control"
            ):
                raise ValueError()
            profile = CALLER_PROFILES[task]
            binding = json.loads(self._binding)
            baseline = json.loads(Path("BASELINE.json").read_text())
            base = profile["base_commit"]
            branch = profile["task_branch"]
            paths = profile["allowed_paths"]
            seat = profile["owner_seat"]
            epoch = profile["owner_epoch"]
            author_id = profile["author_id"]

            tasks_dict = baseline.get("task_records") or baseline.get(
                "per_task_records", {}
            )
            spec = tasks_dict[task]
            if baseline["current_task_id"] != task:
                raise ValueError()
            head = spec.get("actual_dev_head")
            if head not in profile.get("supported_heads", SUPPORTED_HEADS):
                raise ValueError()

            if (
                task in {"P1-COMMON-M2-01", "P1-F-M2-01", "P1-L-M2-01", TASK_M2}
                or seat == "grok-build"
            ) and (
                spec.get("author_id") != author_id
                or baseline.get("author_id") != author_id
            ):
                raise ValueError()

            if "role_id" in profile and (
                spec.get("role_id") != profile["role_id"]
                or os.environ.get("FERX_ROLE") != profile["role_id"]
                or binding.get("source_commit") != spec.get("runtime_source_commit")
            ):
                raise ValueError()

            if "execution_task_document" in profile and (
                spec.get("execution_task_document")
                != profile["execution_task_document"]
            ):
                raise ValueError()
            if "execution_task_document_sha256" in profile and (
                spec.get("execution_task_document_sha256")
                != profile["execution_task_document_sha256"]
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
                "actual_dev_head": head,
                "allowed_paths": paths,
            }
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
                "current G DEV admission unavailable"
            ) from None
