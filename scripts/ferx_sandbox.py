#!/usr/bin/env python3
"""Task-scoped Bubblewrap launcher. The desktop host is commander-only."""

import argparse
import copy
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import select
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import uuid
from collections.abc import Collection
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / ".control"


def concurrent_seat_limit(control: Path) -> int:
    settings = control / "scheduling.json"
    limit = (
        json.loads(settings.read_text())["concurrent_seat_limit"]
        if settings.exists()
        else 2
    )
    if type(limit) is not int or not 1 <= limit <= 4:
        raise ValueError("Invalid commander concurrent seat limit")
    return limit


def require_start_authorization(control: Path) -> None:
    settings = control / "scheduling.json"
    if (
        settings.exists()
        and json.loads(settings.read_text()).get("release_state")
        == "WAITING_USER_START"
    ):
        raise SystemExit("WAITING_USER_START: wait for the user's kickoff announcement")


MODULE_DIRECTORIES = dict(
    zip(
        "ABCDEFGHIJKL",
        [
            "data",
            "ai_runtime",
            "workflow",
            "security",
            "integration",
            "ops",
            "configuration",
            "interaction",
            "semantics",
            "departments",
            "intelligence",
            "instances",
        ],
        strict=True,
    )
)
COMMON_PATHS = {
    "scripts/ferx_merge.py",
    "scripts/check_contracts.py",
    "scripts/ferx-dev",
    "scripts/ferx_sandbox.py",
    "scripts/ferx-seat",
    "scripts/ferx-antigravity-desktop",
    "tests/test_merge_gate.py",
    "tests/test_seat_capacity.py",
    "tests/test_registry.py",
    "tests/common",
    "docs/public",
    "deploy",
}


def scope_contains(path: str, allowed: str) -> bool:
    """Canonical repository paths; never accept traversal or prefix lookalikes."""
    for value in (path, allowed):
        if (
            not isinstance(value, str)
            or not value
            or value.startswith("/")
            or "\\" in value
            or any(x in {"", ".", "..", ".git", ".control"} for x in value.split("/"))
        ):
            return False
    return path == allowed or path.startswith(allowed + "/")


def task_revision(spec: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


M3_BOOT_TASK_ID = "P1-COMMON-M3-BOOT-01"
M3_BINDING_FIELDS = (
    "task_id",
    "phase",
    "module",
    "milestone",
    "task_kind",
    "author_id",
    "role_id",
    "owner_seat",
    "owner_epoch",
    "base_commit",
    "task_branch",
    "workspace",
    "admission_source_commit",
    "allowed_paths",
    "requires_database",
    "database_scope",
    "network",
    "credentials",
    "execution_task_document",
    "execution_task_document_sha256",
    "required_behavior_cases",
)
M3_COMMON_FILE_PREFIXES = (
    "scripts/",
    "src/ferx/bootstrap/",
    "tests/",
    "docs/public/",
)
M3_COMMON_DIRECTORY_GRANTS = frozenset(
    {"scripts", "src/ferx/bootstrap", "tests", "tests/common", "docs/public"}
)
# Frozen COMMON01 owns the minimal API/worker entry points. Only these exact
# files may be added to a COMMON PUBLIC_RUNTIME registration; the apps, apps/api
# and apps/worker directories themselves are never grantable.
M3_COMMON_PUBLIC_RUNTIME_FILES = frozenset({"apps/api/main.py", "apps/worker/main.py"})
M3_COMMON_PUBLIC_RUNTIME_DIRECTORIES = frozenset({"apps", "apps/api", "apps/worker"})
M3_FORBIDDEN_PREFIXES = ("migrations/", "contracts/", "deploy/", "src/ferx/modules/")
M3_BRANCH_REJECT = frozenset({"..", " ", chr(10), chr(92)})

M3_IMPLEMENTATION_SLOTS = 4
M3_WRITER_SEATS = frozenset(
    {
        "m3-ds-author",
        "m3-dp1017-author",
        "m3-grok-bot-author",
        "m3-ant-author",
        "m3-build-author",
        "m3-devin-author",
    }
)
M3_READ_ONLY_SEATS = frozenset({"m3-ds-review", "m3-ds-research", "gpt-coordinator"})
M3_SEATS = M3_WRITER_SEATS | M3_READ_ONLY_SEATS
LEGACY_SEATS = frozenset({"codex", "antigravity", "grok-build", "claude"})
M3_MODULE_EXTRA_BOUNDS = ("deploy/p1-m3", "scripts/p1-m3", "tests/system/p1_m3")
# The M3 deploy/scripts/system slice belongs to module F alone. Granting it to
# every non-COMMON module turns one module's scope into a blanket privilege.
M3_MODULE_EXTRA_OWNERS = frozenset({"F"})
SUPPORTED_SEATS = LEGACY_SEATS | M3_SEATS


def exact_public_runtime(spec: dict[str, Any]) -> bool:
    return spec.get("module") == "COMMON" and spec.get("milestone") in {"M1", "M2"}


def exact_registered_task(spec: dict[str, Any]) -> bool:
    # COMMON M2/M3 grants are exact files; a directory entry is never a pass.
    return exact_public_runtime(spec) or (
        spec.get("module") == "COMMON" and spec.get("milestone") == "M3"
    )


def task_scope_contains(path: str, allowed: str, spec: dict[str, Any]) -> bool:
    if exact_registered_task(spec):
        return scope_contains(path, allowed) and path == allowed
    return scope_contains(path, allowed)


V3_FIELDS = frozenset({"candidate_migration_state", "runtime_migration_head"})
V3_CAPABILITY = "EXACT_PUBLIC_SUCCESSOR_V3_APPLIED_PROTECTION"
REVISION_2 = "0002_d_g_runtime"
REVISION_3 = "0003_b_c_l_runtime"
REVISION_4 = "0004_l_publish_commit"


def public_runtime_immutable_files(spec: dict[str, Any]) -> dict[str, str]:
    """Combine sealed pins with the coordinator's actual applied overlay.

    Old v2 scopes retain their historical seal. The separately registered
    applied overlay can only remove write access, never grant a new path.
    """
    declared = spec.get("immutable_files", {})
    applied = spec.get("applied_migration_sha256", {})
    for pins in (declared, applied):
        if not isinstance(pins, dict) or any(
            not scope_contains(path, path)
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            for path, digest in pins.items()
        ):
            raise ValueError("Invalid immutable public file bindings")
    if applied:
        expected = {f"migrations/versions/{r}.py" for r in (REVISION_2, REVISION_3)}
        if spec.get("actual_dev_head") == REVISION_4:
            expected.add(f"migrations/versions/{REVISION_4}.py")
        if (
            not exact_public_runtime(spec)
            or spec.get("actual_dev_head") not in {REVISION_3, REVISION_4}
            or set(applied) != expected
        ):
            raise ValueError("Applied migration overlay differs from actual head")
        if any(
            path in applied and applied[path] != value
            for path, value in declared.items()
        ):
            raise ValueError("Applied migration overlay conflicts with sealed pin")
    return {**declared, **applied}


def verify_immutable_workspace(workspace: Path, spec: dict[str, Any]) -> None:
    for relative, digest in public_runtime_immutable_files(spec).items():
        path = workspace / relative
        if (
            path.is_symlink()
            or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest
        ):
            raise ValueError("Applied public revision bytes changed")


def validate_successor_support(spec: dict[str, Any], seal: dict[str, Any]) -> None:
    reference = spec.get("successor_support_approval", {})
    if seal.get("successor_support_approval") != reference:
        raise ValueError("Successor support reference differs from scope seal")
    t04 = read_bound_record(CONTROL, reference, "reviews", "record_sha256")
    if (
        reference.get("decision") != "APPROVED"
        or t04.get("decision") != "APPROVED"
        or t04.get("commander") != "codex"
        or t04.get("task_id") != "P1-COMMON-M0-03"
        or t04.get("module") != "COMMON"
        or t04.get("milestone") != "M0"
        or t04.get("seat") != "codex"
        or type(t04.get("owner_epoch")) is not int
        or t04.get("owner_epoch") != spec["owner_epoch"]
        or t04.get("base_commit") != spec["base_commit"]
        or t04.get("source_commit") != reference.get("source_commit")
        or not re.fullmatch(r"[0-9a-f]{40}", t04.get("source_commit", ""))
        or not re.fullmatch(r"[0-9a-f]{40}", t04.get("candidate_commit", ""))
        or not re.fullmatch(r"[0-9a-f]{40}", t04.get("actual_main_commit", ""))
        or type(t04.get("main_check", {}).get("exit_code")) is not int
        or t04["main_check"]["exit_code"] != 0
    ):
        raise ValueError("Successor support is not accurately approved/installed")
    review = read_bound_record(
        CONTROL, reference.get("independent_review", {}), "reviews"
    )
    reviewer = t04.get("independent_reviewer")
    if (
        not reviewer
        or reviewer == "codex"
        or review.get("reviewer") != reviewer
        or review.get("decision") != "APPROVED"
        or reviewer in review.get("implementation_participants", [])
        or "codex" not in review.get("implementation_participants", [])
        or review.get("source_commit") != t04["source_commit"]
        or review.get("candidate_commit") != t04.get("candidate_commit")
        or not review.get("evidence")
    ):
        raise ValueError("Successor support independent binding is incomplete")


def validate_successor_chain(spec: dict[str, Any], seal: dict[str, Any]) -> None:
    expected = [
        {"revision": "0001_public_baseline", "down_revision": None},
        {"revision": "0002_d_g_runtime", "down_revision": "0001_public_baseline"},
        {"revision": "0003_b_c_l_runtime", "down_revision": "0002_d_g_runtime"},
    ]
    if (
        spec.get("migration_chain") != expected
        or seal.get("migration_chain") != expected
        or spec.get("required_migrations") != ["0002_d_g_runtime", "0003_b_c_l_runtime"]
        or spec.get("approved_migration_head") != "0003_b_c_l_runtime"
        or spec.get("migration_down_revision") != "0002_d_g_runtime"
        or spec.get("immutable_files") != seal.get("immutable_files")
        or set(spec.get("immutable_files", {}))
        != {"migrations/versions/0002_d_g_runtime.py"}
    ):
        raise ValueError(
            "Successor needs exact single-head 0001/0002/0003 and applied pin"
        )
    validate_successor_support(spec, seal)


def validate_v3_successor_chain(spec: dict[str, Any], seal: dict[str, Any]) -> None:
    expected = [
        {"revision": "0001_public_baseline", "down_revision": None},
        {"revision": REVISION_2, "down_revision": "0001_public_baseline"},
        {"revision": REVISION_3, "down_revision": REVISION_2},
        {"revision": REVISION_4, "down_revision": REVISION_3},
    ]
    state = spec.get("candidate_migration_state")
    head = REVISION_3 if state == "NOT_APPLIED" else REVISION_4
    pins = {f"migrations/versions/{r}.py" for r in (REVISION_2, REVISION_3)}
    if state == "APPLIED":
        pins.add(f"migrations/versions/{REVISION_4}.py")
    if (
        state not in {"NOT_APPLIED", "APPLIED"}
        or spec.get("migration_chain") != expected
        or seal.get("migration_chain") != expected
        or spec.get("required_migrations") != [REVISION_2, REVISION_3, REVISION_4]
        or spec.get("approved_migration_head") != REVISION_4
        or spec.get("migration_down_revision") != REVISION_3
        or spec.get("runtime_migration_head") != head
        or spec.get("actual_dev_head") != head
        or spec.get("immutable_files") != seal.get("immutable_files")
        or spec.get("applied_migration_sha256") != spec.get("immutable_files")
        or set(public_runtime_immutable_files(spec)) != pins
    ):
        raise ValueError(
            "v3 requires exact 0004 candidate, actual head and applied pins"
        )
    for key in (*V3_FIELDS, "actual_dev_head", "applied_migration_sha256"):
        if key not in spec or seal.get(key) != spec[key]:
            raise ValueError("v3 seal binding mismatch: " + key)
    validate_successor_support(spec, seal)
    reference = spec["successor_support_approval"]
    t04 = read_bound_record(CONTROL, reference, "reviews", "record_sha256")
    if (
        reference.get("capability") != V3_CAPABILITY
        or t04.get("public_runtime_capability") != V3_CAPABILITY
    ):
        raise ValueError(
            "v3 needs accurately installed v3 support, not old214 approval"
        )


def validate_public_runtime_scope(
    spec: dict[str, Any], policy: dict[str, Any]
) -> dict[str, Any]:
    """Read the coordinator's immutable scope seal; never accept an author flag."""
    seal = read_bound_record(
        CONTROL, spec.get("public_runtime_scope_seal", {}), "public-runtime"
    )
    if (
        seal.get("schema")
        not in {
            "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v1",
            "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v2",
            "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v3",
        }
        or seal.get("publisher") != "FIRST_COORDINATOR"
        or seal.get("decision") != "APPROVED_SCOPE"
        or seal.get("phase") != "P1"
        or seal.get("module") != "COMMON"
        or seal.get("milestone") != "M1"
        or spec.get("owner_seat") != "codex"
        or policy.get("seat") != "codex"
        or type(policy.get("owner_epoch")) is not int
        or policy["owner_epoch"] != spec["owner_epoch"]
    ):
        raise ValueError("Public runtime needs the exact coordinator/codex scope seal")
    for key in [
        "task_id",
        "owner_seat",
        "owner_epoch",
        "base_commit",
        "task_branch",
        "allowed_paths",
        "requires_database",
        "database_scope",
        "required_migrations",
        "approved_migration_head",
        "migration_down_revision",
        "execution_task_document",
        "execution_task_document_sha256",
    ]:
        if (
            key not in spec
            or type(seal.get(key)) is not type(spec[key])
            or seal[key] != spec[key]
        ):
            raise ValueError("Public runtime seal binding mismatch: " + key)
    successor = seal["schema"] in {
        "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v2",
        "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v3",
    }
    if seal["schema"] != "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v3" and any(
        key in spec or key in seal for key in V3_FIELDS
    ):
        raise ValueError("Legacy/v2 seal cannot grant v3 fields")
    if seal["schema"] == "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v3":
        validate_v3_successor_chain(spec, seal)
    elif successor:
        validate_successor_chain(spec, seal)
    elif any(
        key in spec or key in seal
        for key in ["migration_chain", "immutable_files", "successor_support_approval"]
    ):
        raise ValueError("Legacy seal cannot grant successor fields")
    head, previous = spec["approved_migration_head"], spec["migration_down_revision"]
    if (
        not isinstance(head, str)
        or not re.fullmatch(r"[a-z0-9_]{1,100}", head)
        or not isinstance(previous, str)
        or not re.fullmatch(r"[a-z0-9_]{1,100}", previous)
        or head == previous
        or (not successor and spec["required_migrations"] != [head])
        or type(spec["requires_database"]) is not bool
        or not isinstance(spec["database_scope"], str)
        or spec.get("final_database_required_by_original_plan") is not True
        or not re.fullmatch(r"[0-9a-f]{64}", spec["execution_task_document_sha256"])
        or not scope_contains(spec["execution_task_document"], "docs")
        or (spec["requires_database"] is False and spec["database_scope"] != "NONE")
        or (
            spec["requires_database"] is True
            and spec["database_scope"] in {"", "NONE", None}
        )
    ):
        raise ValueError(
            "Public runtime requires one bound migration and explicit DB scope"
        )
    revision_paths = {
        f"migrations/versions/{r}.py" for r in spec["required_migrations"]
    }
    fixed = {
        *revision_paths,
        "migrations/env.py",
        "src/ferx/bootstrap/p1_runtime.py",
        "tests/common/test_p1_runtime.py",
    }
    for path in spec["allowed_paths"]:
        document = scope_contains(path, "docs/public") and path.endswith(
            (".md", ".json")
        )
        if not scope_contains(path, path) or (path not in fixed and not document):
            raise ValueError("Public runtime whitelist requires exact approved files")
    if not revision_paths <= set(spec["allowed_paths"]):
        raise ValueError("Public runtime scope is missing sealed migration files")
    support = spec.get("prerequisite_approvals", {}).get("P1-COMMON-M0", {})
    if (
        seal.get("support_task_id") != "P1-COMMON-M0-02"
        or not re.fullmatch(r"[0-9a-f]{40}", seal.get("support_source_commit", ""))
        or seal["support_source_commit"] != support.get("source_commit")
    ):
        raise ValueError("Public runtime needs the exact COMMON-02 support approval")
    return seal


M2_BINDING_FIELDS = (
    "task_id",
    "phase",
    "module",
    "milestone",
    "task_kind",
    "author_id",
    "role_id",
    "owner_seat",
    "owner_epoch",
    "base_commit",
    "task_branch",
    "workspace",
    "admission_source_commit",
    "allowed_paths",
    "requires_database",
    "database_scope",
    "execution_task_document",
    "execution_task_document_sha256",
    "required_behavior_cases",
    "prerequisite_approvals",
    "immutable_files",
)
M2_MIGRATION_PATHS = frozenset(
    f"migrations/versions/{r}.py" for r in (REVISION_2, REVISION_3, REVISION_4)
)


def validate_m2_task_scope(
    spec: dict[str, Any], policy: dict[str, Any], control: Path | None = None
) -> None:
    """M2 is an exact coordinator registration, never a stage-name write grant."""
    if (
        spec.get("phase") != "P1"
        or spec.get("milestone") != "M2"
        or spec.get("module") not in {*MODULE_DIRECTORIES, "COMMON"}
        or not isinstance(spec.get("task_id"), str)
        or not re.fullmatch(
            r"P1-" + str(spec["module"]) + r"-M2-[0-9]+", spec["task_id"]
        )
        or type(spec.get("owner_epoch")) is not int
        or spec["owner_epoch"] < 1
        or not isinstance(spec.get("base_commit"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", spec["base_commit"])
        or not isinstance(spec.get("task_branch"), str)
        or not spec["task_branch"]
        or spec["task_branch"].startswith("-")
        or spec["task_branch"] in {"main", "master"}
        or any(value in spec["task_branch"] for value in ("..", " ", "\n", "\\"))
        or not isinstance(spec.get("workspace"), str)
        or not isinstance(spec.get("allowed_paths"), list)
        or not spec["allowed_paths"]
        or not all(isinstance(path, str) for path in spec["allowed_paths"])
        or len(set(spec["allowed_paths"])) != len(spec["allowed_paths"])
    ):
        raise ValueError("Invalid M2 stage/task/source/branch registration")
    control = CONTROL if control is None else control
    seal = read_bound_record(control, spec.get("m2_admission", {}), "m2")
    if (
        seal.get("schema") != "FERX-P1-M2-TASK-ADMISSION-v1"
        or seal.get("publisher") != "gpt-coordinator"
        or seal.get("decision") != "APPROVED_TASK_SCOPE"
    ):
        raise ValueError("M2 needs a coordinator-bound task admission")
    for key in M2_BINDING_FIELDS:
        if (
            key not in spec
            or type(seal.get(key)) is not type(spec[key])
            or seal[key] != spec[key]
        ):
            raise ValueError("M2 admission binding mismatch: " + key)
    for key in ("author_id", "role_id"):
        if (
            not isinstance(spec[key], str)
            or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", spec[key])
            or policy.get(key) != spec[key]
        ):
            raise ValueError("M2 current author/role differs from policy")
    if (
        policy.get("seat") != spec["owner_seat"]
        or type(policy.get("owner_epoch")) is not int
        or policy["owner_epoch"] != spec["owner_epoch"]
        or type(spec.get("requires_database")) is not bool
        or not isinstance(spec.get("database_scope"), str)
        or (not spec["requires_database"] and spec["database_scope"] != "NONE")
        or (spec["requires_database"] and spec["database_scope"] in {"", "NONE"})
        or spec.get("task_kind") not in {"TOOL_BOOTSTRAP", "MODULE", "PUBLIC_RUNTIME"}
        or not isinstance(spec.get("admission_source_commit"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", spec["admission_source_commit"])
    ):
        raise ValueError("Invalid M2 task identity/source/database binding")
    if spec["task_kind"] == "TOOL_BOOTSTRAP" and (
        spec["task_id"] != "P1-COMMON-M2-02" or spec["requires_database"]
    ):
        raise ValueError("M2 bootstrap is an offline support task")
    # Runtime's readonly projection carries the original host workspace name.
    # The host entry/current_task validate its resolved checkout before execution.
    workspace_name = spec["workspace"]
    parts = workspace_name.strip("/").split("/")
    if (
        "\\" in workspace_name
        or any(p in {"", ".", ".."} for p in parts)
        or not any(
            parts[i : i + 2] == ["workspaces", "m2"] and i + 2 < len(parts)
            for i in range(len(parts))
        )
        or (
            not workspace_name.startswith("/")
            and not workspace_name.startswith("workspaces/m2/")
        )
    ):
        raise ValueError("M2 signed workspace must name a separate checkout")
    cases = spec["required_behavior_cases"]
    if (
        not isinstance(cases, list)
        or not cases
        or not all(isinstance(case, str) and case for case in cases)
        or len(set(cases)) != len(cases)
    ):
        raise ValueError("M2 needs fixed behavior cases")
    document = spec["execution_task_document"]
    digest = spec["execution_task_document_sha256"]
    if (
        not scope_contains(document, "docs")
        or not isinstance(digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
    ):
        raise ValueError("Invalid M2 T01 binding")
    path = ROOT / document
    if (
        path.is_symlink()
        or not path.resolve().is_relative_to((ROOT / "docs").resolve())
        or hashlib.sha256(path.read_bytes()).hexdigest() != digest
    ):
        raise ValueError("M2 frozen T01 bytes changed")
    if any(
        key in spec
        for key in ("migration_chain", "successor_support_approval", *V3_FIELDS)
    ):
        raise ValueError("M2 cannot inherit a legacy migration write grant")
    if spec["module"] == "COMMON":
        if spec["task_kind"] not in {"PUBLIC_RUNTIME", "TOOL_BOOTSTRAP"}:
            raise ValueError("M2 COMMON needs an explicit public task kind")
        if set(spec["immutable_files"]) != M2_MIGRATION_PATHS:
            raise ValueError("M2 COMMON must pin all three applied migrations")
        public_runtime_immutable_files(spec)
        for value in spec["allowed_paths"]:
            if not scope_contains(value, value) or not (
                (
                    value in COMMON_PATHS
                    and value not in {"tests/common", "docs/public", "deploy"}
                )
                or (
                    scope_contains(value, "src/ferx/bootstrap")
                    and value.endswith(".py")
                )
                or (scope_contains(value, "tests/common") and value.endswith(".py"))
                or (
                    scope_contains(value, "docs/public")
                    and value.endswith((".md", ".json"))
                )
            ):
                raise ValueError(
                    "M2 COMMON requires exact public files; no migration writes"
                )
    elif spec["task_kind"] != "MODULE" or spec["immutable_files"]:
        raise ValueError("M2 module cannot grant public files")


def validate_m3_task_scope(
    spec: dict[str, Any], policy: dict[str, Any], control: Path | None = None
) -> None:
    """M3 is its own exact coordinator registration, never an M1/M2 rename.

    Admission requires a bound M3 seal, a frozen T01 byte binding, an exact
    separate checkout, offline/no-credential declarations and exact files.
    """
    if (
        spec.get("phase") != "P1"
        or spec.get("milestone") != "M3"
        or spec.get("module") not in {*MODULE_DIRECTORIES, "COMMON"}
        or not isinstance(spec.get("task_id"), str)
        or not re.fullmatch(
            r"P1-" + str(spec["module"]) + r"-M3-(?:BOOT-)?[0-9]+", spec["task_id"]
        )
        or type(spec.get("owner_epoch")) is not int
        or spec["owner_epoch"] < 1
        or not isinstance(spec.get("base_commit"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", spec["base_commit"])
        or not isinstance(spec.get("task_branch"), str)
        or not spec["task_branch"]
        or spec["task_branch"].startswith("-")
        or spec["task_branch"] in {"main", "master"}
        or any(value in spec["task_branch"] for value in M3_BRANCH_REJECT)
        or not isinstance(spec.get("workspace"), str)
        or not isinstance(spec.get("allowed_paths"), list)
        or not spec["allowed_paths"]
        or not all(isinstance(path, str) for path in spec["allowed_paths"])
        or len(set(spec["allowed_paths"])) != len(spec["allowed_paths"])
    ):
        raise ValueError("Invalid M3 stage/task/source/branch registration")
    control = CONTROL if control is None else control
    seal = read_bound_record(control, spec.get("m3_admission", {}), "m3")
    if (
        seal.get("schema") != "FERX-P1-M3-TASK-ADMISSION-v1"
        or seal.get("publisher") != "gpt-coordinator"
        or seal.get("decision") != "APPROVED_TASK_SCOPE"
    ):
        raise ValueError("M3 needs a coordinator-bound task admission")
    for key in M3_BINDING_FIELDS:
        if (
            key not in spec
            or type(seal.get(key)) is not type(spec[key])
            or seal[key] != spec[key]
        ):
            raise ValueError("M3 admission binding mismatch: " + key)
    for key in ("author_id", "role_id"):
        if (
            not isinstance(spec.get(key), str)
            or not re.fullmatch(r"[a-z][a-z0-9._-]{0,63}", spec[key])
            or policy.get(key) != spec[key]
        ):
            raise ValueError("M3 current author/role differs from policy")
    if (
        policy.get("seat") != spec["owner_seat"]
        or type(policy.get("owner_epoch")) is not int
        or policy["owner_epoch"] != spec["owner_epoch"]
        or type(spec.get("requires_database")) is not bool
        or not isinstance(spec.get("database_scope"), str)
        or (not spec["requires_database"] and spec["database_scope"] != "NONE")
        or (spec["requires_database"] and spec["database_scope"] in {"", "NONE"})
        or spec.get("task_kind") not in {"TOOL_BOOTSTRAP", "MODULE", "PUBLIC_RUNTIME"}
        or not isinstance(spec.get("admission_source_commit"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", spec["admission_source_commit"])
        or spec.get("network") != "UNSHARED_OFFLINE"
        or spec.get("credentials") is not False
    ):
        raise ValueError("Invalid M3 task identity/source/database binding")
    boot_named = "BOOT" in spec["task_id"]
    if boot_named and spec["module"] != "COMMON":
        raise ValueError("Only COMMON carries an M3 bootstrap task")
    if boot_named and spec["task_kind"] != "TOOL_BOOTSTRAP":
        raise ValueError("M3 bootstrap name requires the bootstrap task kind")
    if spec["task_kind"] == "TOOL_BOOTSTRAP" and (
        spec["task_id"] != M3_BOOT_TASK_ID
        or spec["requires_database"]
        or spec["database_scope"] != "NONE"
    ):
        raise ValueError("M3 bootstrap is an offline support task")
    workspace_name = spec["workspace"]
    parts = workspace_name.strip("/").split("/")
    if (
        chr(92) in workspace_name
        or any(p in {"", ".", ".."} for p in parts)
        or not any(
            parts[i : i + 2] == ["workspaces", "m3"] and i + 2 < len(parts)
            for i in range(len(parts))
        )
        or (
            not workspace_name.startswith("/")
            and not workspace_name.startswith("workspaces/m3/")
        )
    ):
        raise ValueError("M3 signed workspace must name a separate checkout")
    cases = spec["required_behavior_cases"]
    if (
        not isinstance(cases, list)
        or not cases
        or not all(isinstance(case, str) and case for case in cases)
        or len(set(cases)) != len(cases)
    ):
        raise ValueError("M3 needs fixed behavior cases")
    document = spec["execution_task_document"]
    digest = spec["execution_task_document_sha256"]
    if (
        not scope_contains(document, "docs")
        or not isinstance(digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
    ):
        raise ValueError("Invalid M3 T01 binding")
    path = ROOT / document
    if (
        path.is_symlink()
        or not path.resolve().is_relative_to((ROOT / "docs").resolve())
        or hashlib.sha256(path.read_bytes()).hexdigest() != digest
    ):
        raise ValueError("M3 frozen T01 bytes changed")
    if any(
        key in spec
        for key in (
            "migration_chain",
            "successor_support_approval",
            *V3_FIELDS,
            "immutable_files",
            "m2_admission",
        )
    ):
        raise ValueError("M3 cannot inherit a legacy successor/migration write grant")
    if spec["module"] == "COMMON":
        if spec["task_kind"] not in {"PUBLIC_RUNTIME", "TOOL_BOOTSTRAP"}:
            raise ValueError("M3 COMMON needs an explicit public task kind")
        for value in spec["allowed_paths"]:
            exact_public_runtime_file = (
                spec["task_kind"] == "PUBLIC_RUNTIME"
                and value in M3_COMMON_PUBLIC_RUNTIME_FILES
            )
            if (
                not scope_contains(value, value)
                or value in M3_COMMON_DIRECTORY_GRANTS
                or value in M3_COMMON_PUBLIC_RUNTIME_DIRECTORIES
                or value in {"pyproject.toml", "uv.lock", "alembic.ini"}
                or value.startswith(M3_FORBIDDEN_PREFIXES)
                or (
                    not exact_public_runtime_file
                    and not value.startswith(M3_COMMON_FILE_PREFIXES)
                )
                or not value.endswith((".py", ".md", ".json"))
            ):
                raise ValueError(
                    "M3 COMMON requires exact public files; no migration/module writes"
                )
    elif spec["task_kind"] != "MODULE":
        raise ValueError("M3 module cannot grant public files")


def unique_control_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate control JSON key: " + key)
        result[key] = value
    return result


def load_seat_record(path: Path) -> dict[str, Any]:
    hook = unique_control_pairs if path.is_relative_to(CONTROL / "m2") else None
    record = json.loads(path.read_text(), object_pairs_hook=hook)
    if not isinstance(record, dict):
        raise TypeError("Seat control record must be an object")
    return cast(dict[str, Any], record)


def seat_context(
    seat: str, task_id: str | None = None
) -> tuple[Path, Path, Path, dict[str, Any], dict[str, Any]]:
    """Explicit M2 selectors use a new namespace; absent/bad never falls back to M1."""
    m2 = isinstance(task_id, str) and "-M2-" in task_id
    m3 = isinstance(task_id, str) and "-M3-" in task_id
    if m3 and seat not in M3_SEATS:
        raise ValueError("M3 task requires an exactly registered M3 role")
    if m2 and seat in M3_SEATS:
        raise ValueError("M3 role cannot select an M2 task")
    if m3 and seat in LEGACY_SEATS:
        raise ValueError("Legacy seat cannot select an M3 task")
    if m3:
        directory = CONTROL / "m3"
    elif m2:
        directory = CONTROL / "m2"
    else:
        directory = CONTROL
    task_path = directory / "tasks" / f"{seat}.json"
    policy_path = directory / "policies" / f"{seat}.json"
    task = load_seat_record(task_path)
    policy = load_seat_record(policy_path)
    workspace = ROOT / "workspaces" / seat
    if m3:
        value = task.get("workspace")
        if not isinstance(value, str) or value != policy.get("workspace"):
            raise ValueError("M3 workspace differs from current policy")
        workspace = ROOT / value
        if (
            workspace.is_symlink()
            or not workspace.resolve().is_relative_to(
                (ROOT / "workspaces/m3").resolve()
            )
            or workspace.resolve() == (ROOT / "workspaces/m3").resolve()
            or any(parent.is_symlink() for parent in workspace.parents)
        ):
            raise ValueError("M3 workspace must be a separate controlled checkout")
    if m2:
        value = task.get("workspace")
        if not isinstance(value, str) or value != policy.get("workspace"):
            raise ValueError("M2 workspace differs from current policy")
        workspace = ROOT / value
        if (
            workspace.is_symlink()
            or not workspace.resolve().is_relative_to(
                (ROOT / "workspaces/m2").resolve()
            )
            or workspace.resolve() == (ROOT / "workspaces/m2").resolve()
            or any(parent.is_symlink() for parent in workspace.parents)
        ):
            raise ValueError("M2 workspace must be a separate controlled checkout")
    return task_path, policy_path, workspace, task, policy


def validate_task_spec(
    spec: dict[str, Any],
    policy: dict[str, Any],
    require_writable: bool = True,
    require_admitted: bool = True,
) -> list[str]:
    module, milestone = spec["module"], spec["milestone"]
    # Current kickoff records use current_module in the seat envelope; infer only
    # from the exact registered ID when the per-task module field is absent.
    expected = f"P1-{module}-{milestone}-"
    id_suffix = r"(?:BOOT-)?[0-9]+" if milestone == "M3" else r"[0-9]+"
    if (
        spec.get("phase", "P1") != "P1"
        or milestone not in {"M0", "M1", "M2", "M3"}
        or module not in {*MODULE_DIRECTORIES, "COMMON"}
        or not isinstance(spec["task_id"], str)
        or not re.fullmatch(re.escape(expected) + id_suffix, spec["task_id"])
    ):
        raise ValueError("Task phase/module/milestone mismatch")
    if type(spec["owner_epoch"]) is not int or spec["owner_epoch"] < 1:
        raise ValueError("Invalid owner_epoch")
    if not re.fullmatch(r"[0-9a-f]{40}", spec["base_commit"]):
        raise ValueError("Invalid task base SHA")
    branch = spec["task_branch"]
    if (
        not branch
        or branch.startswith("-")
        or branch in {"main", "master"}
        or any(x in branch for x in ["..", " ", "\n", "\\"])
    ):
        raise ValueError("Invalid task branch")
    allowed = spec["allowed_paths"]
    if (
        not isinstance(allowed, list)
        or not allowed
        or not all(isinstance(path, str) for path in allowed)
        or len(set(allowed)) != len(allowed)
    ):
        raise ValueError("Missing or duplicate task whitelist")
    if (
        milestone != "M2"
        and not exact_public_runtime(spec)
        and any(
            key in spec
            for key in [
                "immutable_files",
                "migration_chain",
                "successor_support_approval",
                *V3_FIELDS,
                "applied_migration_sha256",
            ]
        )
    ):
        raise ValueError("Successor fields belong only to sealed public M1")
    if milestone == "M2":
        validate_m2_task_scope(spec, policy)
    if milestone == "M3":
        validate_m3_task_scope(spec, policy)
    if exact_public_runtime(spec) and milestone == "M1":
        validate_public_runtime_scope(spec, policy)
        bounds = set(allowed)
    elif module == "COMMON":
        bounds = set(allowed) if milestone in {"M2", "M3"} else COMMON_PATHS
    elif milestone == "M0":
        bounds = {f"contracts/{module}", f"docs/modules/{module}"}
    else:
        name = MODULE_DIRECTORIES[module]
        bounds = {
            f"contracts/{module}",
            f"docs/modules/{module}",
            f"src/ferx/modules/{name}",
            f"tests/modules/{name}",
        }
        if milestone == "M3" and module in M3_MODULE_EXTRA_OWNERS:
            bounds |= set(M3_MODULE_EXTRA_BOUNDS)
    for path in allowed:
        if module == "COMMON" and milestone == "M0" and path not in COMMON_PATHS:
            raise ValueError("COMMON requires an exact registered public path")
        if not any(scope_contains(path, bound) for bound in bounds):
            raise ValueError("Task whitelist crosses module/public boundary")
        if require_writable and not any(
            task_scope_contains(path, bound, spec) for bound in policy["write_paths"]
        ):
            raise ValueError("Task scope is not in commander policy")
    if (
        milestone == "M2"
        and require_writable
        and set(policy["write_paths"]) != set(allowed)
    ):
        raise ValueError("M2 current writer policy must equal the selected task scope")
    if (
        milestone == "M3"
        and require_writable
        and set(policy["write_paths"]) != set(allowed)
    ):
        raise ValueError("M3 current writer policy must equal the selected task scope")
    if milestone == "M2" and require_admitted and spec.get("m2_gate_ready") is not True:
        raise ValueError("M2 gate not admitted")
    if milestone == "M3" and require_admitted and spec.get("m3_gate_ready") is not True:
        raise ValueError("M3 gate not admitted")
    if milestone == "M0" and spec.get("requires_database", False):
        raise ValueError("M0 has no product database admission")
    if milestone == "M1" and require_admitted:
        if spec.get("m1_gate_ready") is not True:
            raise ValueError("M1 gate not admitted")
        approvals = spec.get("prerequisite_approvals", {})
        for prerequisite in ["G0", f"P1-{module}-M0"]:
            approval = approvals.get(prerequisite, {})
            if (
                approval.get("decision") != "APPROVED"
                or not re.fullmatch(r"[0-9a-f]{40}", approval.get("source_commit", ""))
                or not re.fullmatch(r"[0-9a-f]{64}", approval.get("record_sha256", ""))
            ):
                raise ValueError("Missing approved M1 prerequisite: " + prerequisite)
        if type(spec.get("requires_database")) is not bool:
            raise ValueError("M1 must explicitly declare database applicability")
        cases = spec.get("required_behavior_cases", [])
        if (
            not isinstance(cases, list)
            or not cases
            or not all(isinstance(case, str) and case for case in cases)
            or len(set(cases)) != len(cases)
        ):
            raise ValueError("M1 needs commander-fixed behavior cases")
    return allowed


def task_registry(envelope: dict[str, Any]) -> dict[str, Any] | None:
    """Current per_task_records is authoritative; task_records is a legacy alias.

    The old alias may remain as a historical BASELINE snapshot. It never adds
    tasks or permissions to the authoritative map. Present-but-bad registries
    and current multi-task envelopes without records fail closed.
    """
    key = "per_task_records" if "per_task_records" in envelope else "task_records"
    if key not in envelope:
        if (
            envelope.get("task_branches")
            or len(envelope.get("task_ids", [])) > 1
            or envelope.get("dispatch_version") == "FERX-P1-M1-KICKOFF-v1"
        ):
            raise ValueError("Multi-task admission is missing task records")
        return None
    records = envelope[key]
    if not isinstance(records, dict) or not records:
        raise ValueError("Present task registry is empty/invalid: " + key)
    normalized = {}
    branches = set()
    required = {
        "task_id",
        "state",
        "owner_seat",
        "owner_epoch",
        "base_commit",
        "task_branch",
        "allowed_paths",
        "milestone",
    }
    for task_id, raw in records.items():
        if not isinstance(raw, dict) or not required <= raw.keys():
            raise ValueError("Incomplete registered task record")
        if not isinstance(task_id, str) or not re.fullmatch(
            r"P1-(COMMON|[A-L])-(?:M[012]-[0-9]+|M3-(?:BOOT-)?[0-9]+)", task_id
        ):
            raise ValueError("Invalid registered task ID")
        if raw["task_id"] != task_id:
            raise ValueError("Task ID disagrees with control record")
        spec = dict(raw)
        spec.setdefault("module", task_id.split("-")[1])
        spec.setdefault("phase", "P1")
        if spec["state"] not in {
            "READY",
            "ACTIVE",
            "FROZEN",
            "WAITING_DEPENDENCY",
            "WAITING_USER_START",
            "PAUSED",
            "QUEUED",
            "BLOCKED",
        }:
            raise ValueError("Invalid task state")
        branch = spec["task_branch"]
        if not isinstance(branch, str) or branch in branches:
            raise ValueError("Invalid/duplicate registered branch")
        branches.add(branch)
        normalized[task_id] = spec
    if any(s["milestone"] == "M2" for s in normalized.values()) and any(
        s["milestone"] != "M2" for s in normalized.values()
    ):
        raise ValueError("M2 current registry cannot inherit historical M0/M1 tasks")
    if any(s["milestone"] == "M3" for s in normalized.values()) and any(
        s["milestone"] != "M3" for s in normalized.values()
    ):
        raise ValueError("M3 current registry cannot inherit historical M0/M1/M2 tasks")
    for name in ["task_ids", "ready_task_ids"]:
        if name in envelope:
            values = envelope[name]
            if (
                not isinstance(values, list)
                or not all(isinstance(value, str) for value in values)
                or len(set(values)) != len(values)
            ):
                raise ValueError("Invalid/duplicate published task list")
    if "task_ids" in envelope and set(envelope["task_ids"]) != set(normalized):
        raise ValueError("Seat task list disagrees with registry")
    if "ready_task_ids" in envelope:
        ready = {
            key
            for key, spec in normalized.items()
            if spec["state"] in {"READY", "ACTIVE"}
        }
        if set(envelope["ready_task_ids"]) != ready:
            raise ValueError("Published READY list disagrees with registry")
    return normalized


def registered_task(
    task: dict[str, Any], policy: dict[str, Any], task_id: str, states: set[str]
) -> dict[str, Any]:
    records = task_registry(task)
    if records is None or task_id not in records:
        raise ValueError("Task is not registered for this seat")
    for item in records.values():
        if (
            item["owner_seat"] != policy["seat"]
            or item["owner_epoch"] != policy["owner_epoch"]
        ):
            raise ValueError("Task owner/epoch does not match policy")
        # Frozen sibling records remain reviewable, even when the current writer
        # policy has physically removed their mounts. They are not write grants.
        validate_task_spec(
            item,
            policy,
            require_writable=False,
            require_admitted=item["state"] in {"READY", "ACTIVE", "FROZEN"},
        )
    spec = records[task_id]
    if spec["state"] not in states:
        raise ValueError("Task is not writable/reviewable: " + spec["state"])
    validate_task_spec(
        spec, policy, require_writable=spec["state"] in {"READY", "ACTIVE"}
    )
    return cast(dict[str, Any], spec)


def current_task(
    task: dict[str, Any],
    policy: dict[str, Any],
    workspace: Path,
    task_id: str | None,
    *,
    departing: bool = False,
    review: bool = False,
) -> dict[str, Any] | None:
    records = task_registry(task)
    if records is None:
        if task_id is not None:
            raise ValueError("Explicit task selection requires registered task records")
        return None  # Preserve the already-admitted legacy M0 entry.
    branch = subprocess.check_output(
        ["git", "-C", str(workspace), "branch", "--show-current"], text=True
    ).strip()
    if task_id is None:
        matches = [
            key for key, value in records.items() if value["task_branch"] == branch
        ]
        if len(matches) != 1:
            raise ValueError("Current branch must identify exactly one registered task")
        task_id = matches[0]
    # Read-only review may bind an exactly frozen task: branch, T01 bytes,
    # epoch and the requested source are all verified below. It never grants
    # product or Git writes.
    states = (
        {"READY", "ACTIVE", "FROZEN"} if departing or review else {"READY", "ACTIVE"}
    )
    spec = registered_task(task, policy, task_id, states)
    if branch != spec["task_branch"]:
        raise ValueError("Task branch mismatch; save WIP and use --switch-task")
    validate_published_task(spec, workspace)
    if spec["state"] == "FROZEN":
        # Departure is a read-only binding check, never a writer admission.
        document = ROOT / spec["execution_task_document"]
        if (
            document.is_symlink()
            or not document.resolve().is_relative_to((ROOT / "docs").resolve())
            or hashlib.sha256(document.read_bytes()).hexdigest()
            != spec.get("execution_task_document_sha256")
        ):
            raise ValueError("Frozen departing T01 binding changed")
        frozen_source = (
            spec.get("review_requested_source")
            or spec.get("approved_source_commit")
            or spec.get("review_source_commit")
        )
        if not isinstance(frozen_source, str) or not re.fullmatch(
            r"[0-9a-f]{40}", frozen_source
        ):
            raise ValueError("Frozen departing task lacks an exact source binding")
        head = subprocess.check_output(
            ["git", "-C", str(workspace), "rev-parse", "HEAD"], text=True
        ).strip()
        if head != frozen_source:
            raise ValueError("Frozen departing source HEAD changed")
    subprocess.run(
        [
            "git",
            "-C",
            str(workspace),
            "merge-base",
            "--is-ancestor",
            spec["base_commit"],
            "HEAD",
        ],
        check=True,
        capture_output=True,
    )
    if spec["milestone"] == "M2":
        if (
            workspace.resolve() != (ROOT / spec["workspace"]).resolve()
            or workspace.is_symlink()
            or any(parent.is_symlink() for parent in workspace.parents)
            or not workspace.resolve().is_relative_to(
                (ROOT / "workspaces/m2").resolve()
            )
            or workspace.resolve() == (ROOT / "workspaces/m2").resolve()
        ):
            raise ValueError("M2 task checkout differs from signed separate workspace")
        subprocess.run(
            [
                "git",
                "-C",
                str(workspace),
                "merge-base",
                "--is-ancestor",
                spec["admission_source_commit"],
                "HEAD",
            ],
            check=True,
            capture_output=True,
        )
    if spec["milestone"] == "M3":
        if (
            workspace.resolve() != (ROOT / spec["workspace"]).resolve()
            or workspace.is_symlink()
            or any(parent.is_symlink() for parent in workspace.parents)
            or not workspace.resolve().is_relative_to(
                (ROOT / "workspaces/m3").resolve()
            )
            or workspace.resolve() == (ROOT / "workspaces/m3").resolve()
        ):
            raise ValueError("M3 task checkout differs from signed separate workspace")
        subprocess.run(
            [
                "git",
                "-C",
                str(workspace),
                "merge-base",
                "--is-ancestor",
                spec["admission_source_commit"],
                "HEAD",
            ],
            check=True,
            capture_output=True,
        )
    validate_prerequisites(spec, CONTROL)
    validate_database_admission(spec, CONTROL)
    verify_immutable_workspace(workspace, spec)
    for approval in spec.get("prerequisite_approvals", {}).values():
        t04 = read_bound_record(CONTROL, approval, "reviews", "record_sha256")
        subprocess.run(
            [
                "git",
                "-C",
                str(workspace),
                "merge-base",
                "--is-ancestor",
                t04["actual_main_commit"],
                spec["base_commit"],
            ],
            check=True,
            capture_output=True,
        )
    return spec


def validate_published_task(spec: dict[str, Any], workspace: Path) -> None:
    baseline = json.loads((workspace / "BASELINE.json").read_text())
    if (
        baseline["owner_epoch"] != spec["owner_epoch"]
        or baseline["base_commit"] != spec["base_commit"]
    ):
        raise ValueError("Workspace BASELINE owner/base mismatch")
    records = task_registry(baseline)
    published = records.get(spec["task_id"]) if records is not None else None
    if published != spec:
        raise ValueError("Published task record is stale")


def read_bound_record(
    control: Path, reference: dict[str, Any], area: str, digest_key: str = "sha256"
) -> dict[str, Any]:
    if (
        not isinstance(reference, dict)
        or not reference.get("path")
        or not reference.get(digest_key)
    ):
        raise ValueError("Missing bound evidence reference")
    original = control / reference["path"]
    path = original.resolve()
    if (
        original.is_symlink()
        or not path.is_relative_to((control / area).resolve())
        or not path.is_file()
    ):
        raise ValueError("Evidence must be commander-controlled")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != reference[digest_key]:
        raise ValueError("Evidence checksum mismatch")
    record = json.loads(data, object_pairs_hook=unique_control_pairs)
    if not isinstance(record, dict):
        raise TypeError("Bound control record must be an object")
    return cast(dict[str, Any], record)


def read_bound_evidence(control: Path, reference: dict[str, Any]) -> dict[str, Any]:
    return read_bound_record(control, reference, "evidence")


def validate_prerequisites(spec: dict[str, Any], control: Path) -> None:
    if spec["milestone"] == "M2":
        required = {"P1-M1-BASELINE"}
        if spec.get("task_kind") != "TOOL_BOOTSTRAP":
            required.add("P1-COMMON-M2-02")
        approvals = spec.get("prerequisite_approvals", {})
        if not isinstance(approvals, dict) or not required <= set(approvals):
            raise ValueError("M2 needs approved baseline and installed bootstrap")
        for key, reference in approvals.items():
            t04 = read_bound_record(control, reference, "reviews", "record_sha256")
            if (
                t04.get("decision") != "APPROVED"
                or t04.get("source_commit") != reference.get("source_commit")
                or not re.fullmatch(r"[0-9a-f]{40}", str(t04.get("source_commit", "")))
                or not re.fullmatch(
                    r"[0-9a-f]{40}", str(t04.get("actual_main_commit", ""))
                )
                or not isinstance(t04.get("main_check"), dict)
                or type(t04["main_check"].get("exit_code")) is not int
                or t04["main_check"]["exit_code"] != 0
                or (key == "P1-M1-BASELINE" and t04.get("milestone") != "M1")
                or (key != "P1-M1-BASELINE" and t04.get("task_id") != key)
                or (
                    key == "P1-COMMON-M2-02"
                    and (
                        t04.get("task_id") != key
                        or t04.get("milestone") != "M2"
                        or t04.get("support_installed") is not True
                    )
                )
            ):
                raise ValueError("M2 prerequisite is not approved/installed: " + key)
        return
    if spec["milestone"] != "M1":
        return
    for key in ["G0", f"P1-{spec['module']}-M0"]:
        reference = spec["prerequisite_approvals"][key]
        t04 = read_bound_record(control, reference, "reviews", "record_sha256")
        module = "COMMON" if key == "G0" else spec["module"]
        if (
            t04.get("decision") != "APPROVED"
            or t04.get("commander") != "codex"
            or t04.get("module") != module
            or t04.get("milestone", "M0") != "M0"
            or t04.get("source_commit") != reference["source_commit"]
            or not re.fullmatch(r"[0-9a-f]{40}", t04.get("actual_main_commit", ""))
            or type(t04.get("main_check", {}).get("exit_code")) is not int
            or t04.get("main_check", {}).get("exit_code") != 0
        ):
            raise ValueError("Prerequisite T04/main validation is incomplete: " + key)
        if (
            exact_public_runtime(spec)
            and key == "P1-COMMON-M0"
            and (
                t04.get("task_id") != "P1-COMMON-M0-02"
                or t04.get("seat") != "codex"
                or t04.get("owner_epoch") != spec["owner_epoch"]
            )
        ):
            raise ValueError("Public runtime prerequisite is not exact COMMON-02")
        reviewer = t04.get("independent_reviewer")
        review = read_bound_record(
            control, reference.get("independent_review", {}), "reviews"
        )
        if (
            not reviewer
            or reviewer == t04.get("seat")
            or review.get("reviewer") != reviewer
            or review.get("decision") != "APPROVED"
            or reviewer in review.get("implementation_participants", [])
            or t04.get("seat") not in review.get("implementation_participants", [])
            or review.get("source_commit") != t04["source_commit"]
            or review.get("candidate_commit") != t04.get("candidate_commit")
            or not review.get("evidence")
        ):
            raise ValueError("Prerequisite independent review incomplete: " + key)


def verify_raw_logs(control: Path, logs: list[dict[str, Any]]) -> None:
    if not logs:
        raise ValueError("Missing raw execution logs")
    for reference in logs:
        path = (control / reference["path"]).resolve()
        if (
            not path.is_relative_to((control / "evidence").resolve())
            or not path.is_file()
        ):
            raise ValueError("Raw log must be commander intake evidence")
        data = path.read_bytes()
        if not data or hashlib.sha256(data).hexdigest() != reference["sha256"]:
            raise ValueError("Empty/changed raw execution log")


def validate_database_admission(
    spec: dict[str, Any], control: Path, action: str = "OFFLINE_DEVELOPMENT"
) -> None:
    if action not in {"OFFLINE_DEVELOPMENT", "LIVE_RUNTIME", "FINAL_ACCEPTANCE"}:
        raise ValueError("Unknown database action")
    if action != "OFFLINE_DEVELOPMENT" and spec.get("requires_database") is not True:
        raise ValueError("Offline coding does not grant live database admission")
    if spec.get("requires_database", False) is False:
        return
    if spec.get("requires_database") is not True:
        raise ValueError("Database applicability must be boolean")
    if spec.get("milestone") == "M2":
        validate_m2_task_scope(
            spec,
            {
                "seat": spec.get("owner_seat"),
                "owner_epoch": spec.get("owner_epoch"),
                "author_id": spec.get("author_id"),
                "role_id": spec.get("role_id"),
            },
            control,
        )
        validate_prerequisites(spec, control)
    admission = read_bound_evidence(control, spec.get("database_admission", {}))
    identity_keys = ["task_id", "owner_epoch", "base_commit"]
    if spec.get("milestone") == "M2":
        identity_keys += [
            "author_id",
            "role_id",
            "task_branch",
            "execution_task_document_sha256",
            "runtime_source_commit",
        ]
        if not re.fullmatch(
            r"[0-9a-f]{40}", str(spec.get("runtime_source_commit", ""))
        ):
            raise ValueError("M2 database needs exact runtime source")
    if any(
        k not in spec
        or type(admission.get(k)) is not type(spec[k])
        or admission[k] != spec[k]
        for k in identity_keys
    ):
        raise ValueError("Database admission is for another task/version")
    if (
        admission.get("environment") != "DEV"
        or admission.get("engine") != "PostgreSQL17"
        or not isinstance(admission.get("database"), str)
        or admission.get("database")
        in {"", "postgres", "template0", "template1", "ferx_m0_probe"}
        or not isinstance(admission.get("runtime_role"), str)
        or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", admission["runtime_role"])
        or not isinstance(admission.get("owner_role"), str)
        or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", admission["owner_role"])
        or admission.get("runtime_role")
        in {"postgres", "ferx_m0_admin", "ferx_m0_probe"}
        or admission.get("runtime_role") == admission.get("owner_role")
        or any(
            admission.get(k) is not False
            for k in [
                "superuser",
                "bypassrls",
                "owns_business_tables",
                "can_set_owner",
                "createdb",
                "createrole",
            ]
        )
    ):
        raise ValueError("DEV PostgreSQL restricted role not admitted")
    for key in [
        "tenant_switch_rls",
        "foreign_database_denial",
        "ddl_denial",
        "owner_role_denial",
    ]:
        proof = read_bound_evidence(control, admission.get(key, {}))
        if (
            proof.get("result") != "PASS"
            or proof.get("database") != admission["database"]
            or proof.get("runtime_role") != admission["runtime_role"]
            or proof.get("environment") != "DEV"
            or proof.get("engine") != "PostgreSQL17"
            or proof.get("platform") != "Linux"
            or type(proof.get("exit_code")) is not int
            or proof.get("exit_code") != 0
            or any(
                type(proof.get(k)) is not type(spec[k]) or proof.get(k) != spec[k]
                for k in identity_keys
            )
        ):
            raise ValueError("Missing real database isolation evidence: " + key)
        if key == "owner_role_denial" and (
            proof.get("owner_role") != admission["owner_role"]
            or proof.get("can_set_owner") is not False
        ):
            raise ValueError("Owner role separation evidence is incomplete")
        verify_raw_logs(control, proof.get("raw_logs", []))


def prepare_batch_selection(
    task: dict[str, Any],
    policy: dict[str, Any],
    baseline: dict[str, Any],
    authority: dict[str, Any],
    selected: str,
    document: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    """Pure transition plan; authority is read only from coordinator control.

    Installation must publish the authority with exact task revisions first.
    This does not grant new paths, states, live DB or authorship.
    """
    if task.get("state") not in {"READY", "ACTIVE"}:
        raise ValueError("Seat frozen")
    records = task_registry(task)
    if not records or selected not in records:
        raise ValueError("Unregistered batch task")
    if (
        authority.get("approved") is not True
        or authority.get("seat") != policy["seat"]
        or authority.get("owner_epoch") != policy["owner_epoch"]
    ):
        raise ValueError("Batch authority owner/epoch mismatch")
    if task.get("task_records") is not None and task["task_records"] != records:
        raise ValueError("Batch task aliases disagree")
    if baseline.get("owner_epoch") != policy["owner_epoch"] or baseline.get(
        "base_commit"
    ) != task.get("base_commit"):
        raise ValueError("Batch published owner/base stale")
    if task_registry(baseline) != records:
        raise ValueError("Batch published registry stale")
    spec = records[selected]
    if authority.get("task_revisions", {}).get(selected) != task_revision(spec):
        raise ValueError("Batch task revision not approved")
    if hashlib.sha256(document.encode()).hexdigest() != spec.get(
        "execution_task_document_sha256"
    ):
        raise ValueError("Bound T01 changed")
    new_policy = copy.deepcopy(policy)
    new_policy.update(
        write_paths=spec["allowed_paths"],
        assigned_module_write_paths=spec["allowed_paths"],
        current_task_ids=[selected],
        current_module=spec["module"],
    )
    registered_task(task, new_policy, selected, {"READY", "ACTIVE"})
    new_task = copy.deepcopy(task)
    new_task.update(
        current_task_id=selected,
        current_module=spec["module"],
        base_commit=spec["base_commit"],
        per_task_records=copy.deepcopy(records),
        task_records=copy.deepcopy(records),
    )
    new_baseline = copy.deepcopy(baseline)
    new_baseline.update(
        owner_epoch=spec["owner_epoch"],
        base_commit=spec["base_commit"],
        current_task_id=selected,
        current_module=spec["module"],
        write_scope=spec["allowed_paths"],
        per_task_records=copy.deepcopy(records),
        task_records=copy.deepcopy(records),
    )
    text = (
        f"# Current task: {selected}\n\nowner_epoch={spec['owner_epoch']}; "
        f"base={spec['base_commit']}; branch={spec['task_branch']}\n\n" + document
    )
    return new_task, new_policy, new_baseline, text


def read_review_inbox(
    directory: Path, task_id: str, owner_epoch: int, source_commit: str
) -> dict[str, str] | None:
    """Read a coordinator-published fixed packet; never execute or write it.

    No mount is added by this helper. Missing inbox means no report received.
    """
    directory = Path(directory)
    if not directory.exists():
        return None
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Invalid review inbox")
    manifest_path = directory / "MANIFEST.json"
    if manifest_path.is_symlink() or manifest_path.stat().st_size > 1024 * 1024:
        raise ValueError("Invalid review manifest")
    manifest = json.loads(manifest_path.read_text())
    for key, value in [
        ("task_id", task_id),
        ("owner_epoch", owner_epoch),
        ("source_commit", source_commit),
    ]:
        if manifest.get(key) != value:
            raise ValueError("Review packet key mismatch")
    entries = manifest.get("files", [])
    if (
        not entries
        or len(entries) > 100
        or len({x["path"] for x in entries}) != len(entries)
    ):
        raise ValueError("Invalid review file list")
    reports = {}
    for item in entries:
        relative = item["path"]
        if not scope_contains(relative, relative):
            raise ValueError("Invalid review path")
        path = directory / relative
        if (
            path.is_symlink()
            or not path.resolve().is_relative_to(directory.resolve())
            or not path.is_file()
            or path.stat().st_size > 2 * 1024 * 1024
        ):
            raise ValueError("Review file escapes inbox or exceeds bound")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("Review checksum mismatch")
        reports[relative] = data.decode()
    return reports


def protect_selected_workspace(
    workspace: Path,
    allowed: list[str],
    checkout: bool = False,
    immutable_paths: Collection[str] = (),
) -> None:
    """Ordinary desktop edit protection; not a hostile-code security sandbox."""
    for directory, dirs, files in os.walk(workspace, followlinks=False):
        path = Path(directory)
        dirs[:] = [
            name
            for name in dirs
            if name not in {".git", "DELIVERY"} and not (path / name).is_symlink()
        ]
        rel = path.relative_to(workspace).as_posix()
        path.chmod(
            0o755 if checkout or any(scope_contains(rel, x) for x in allowed) else 0o555
        )
        for name in files:
            item = path / name
            if item.is_symlink():
                continue
            relative = item.relative_to(workspace).as_posix()
            writable = relative not in immutable_paths and (
                checkout or any(scope_contains(relative, x) for x in allowed)
            )
            executable = bool(item.stat().st_mode & 0o111)
            item.chmod(
                (0o755 if executable else 0o644)
                if writable
                else (0o555 if executable else 0o444)
            )


def publish_selection_file(path: Path, data: bytes) -> None:
    path.parent.chmod(path.parent.stat().st_mode | 0o200)
    if path.exists():
        path.chmod(path.stat().st_mode | 0o200)
    temp = path.with_name(path.name + ".selection-tmp")
    with temp.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def switch_batch_task(seat: str, selected: str) -> int:
    """Installed trusted transition; candidate development does not call this."""
    require_start_authorization(CONTROL)
    task_path, policy_path, workspace, _, _ = seat_context(seat, selected)
    with ((CONTROL / "m3" if seat in M3_SEATS else CONTROL) / "locks" / seat).open(
        "a"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        task = load_seat_record(task_path)
        policy = load_seat_record(policy_path)
        current_task(
            task, policy, workspace, task.get("current_task_id"), departing=True
        )
        status = subprocess.check_output(
            [
                "git",
                "-C",
                str(workspace),
                "status",
                "--porcelain",
                "--untracked-files=all",
            ],
            text=True,
        )
        if status.strip():
            raise ValueError("Save all WIP/untracked files before task switch")
        authority = json.loads(
            (
                task_path.parent.parent / "selection-authority" / f"{seat}.json"
            ).read_text()
        )
        records = task_registry(task)
        if not records or selected not in records:
            raise ValueError("Unregistered batch task")
        spec = records[selected]
        document_path = ROOT / spec["execution_task_document"]
        if (
            not document_path.resolve().is_relative_to((ROOT / "docs").resolve())
            or document_path.is_symlink()
        ):
            raise ValueError("T01 must be coordinator published documentation")
        planned = prepare_batch_selection(
            task,
            policy,
            json.loads((workspace / "BASELINE.json").read_text()),
            authority,
            selected,
            document_path.read_text(),
        )
        validate_prerequisites(spec, CONTROL)
        validate_database_admission(spec, CONTROL)

        def git(*args: str) -> str:
            return subprocess.check_output(
                ["git", "-c", "core.hooksPath=/dev/null", "-C", str(workspace), *args],
                text=True,
            ).strip()

        git("merge-base", "--is-ancestor", spec["base_commit"], spec["task_branch"])
        changed = git(
            "diff", "--name-only", "-z", spec["base_commit"], spec["task_branch"]
        ).split("\0")
        if any(
            x
            and not any(task_scope_contains(x, a, spec) for a in spec["allowed_paths"])
            for x in changed
        ):
            raise ValueError("Target branch contains another task's changes")
        old_branch = git("branch", "--show-current")
        paths = [
            task_path,
            policy_path,
            workspace / "BASELINE.json",
            workspace / "RUNTIME_POLICY.json",
            workspace / "TASK.md",
        ]
        before = [(p, p.read_bytes()) for p in paths]
        proposed_task, proposed_policy, proposed_baseline, text = planned
        data = [
            json.dumps(x, ensure_ascii=False, indent=2).encode() + b"\n"
            for x in [
                proposed_task,
                proposed_policy,
                proposed_baseline,
                proposed_policy,
            ]
        ] + [text.encode()]
        created_files = []
        old_spec = records.get(task.get("current_task_id", ""), {})
        # Validate exact target blobs before any checkout or control publication.
        for relative, digest in public_runtime_immutable_files(spec).items():
            pin_blob = subprocess.check_output(
                [
                    "git",
                    "-C",
                    str(workspace),
                    "show",
                    spec["task_branch"] + ":" + relative,
                ]
            )
            if hashlib.sha256(pin_blob).hexdigest() != digest:
                raise ValueError("Target applied public revision bytes changed")
        try:
            protect_selected_workspace(
                workspace,
                [],
                checkout=True,
                immutable_paths=public_runtime_immutable_files(old_spec),
            )
            git("checkout", spec["task_branch"])
            verify_immutable_workspace(workspace, spec)
            for item in spec["allowed_paths"]:
                target = workspace / item
                if target.is_symlink() or not target.resolve().is_relative_to(
                    workspace.resolve()
                ):
                    raise ValueError("Selected scope escapes workspace")
                if (
                    exact_public_runtime(spec)
                    and target.exists()
                    and not target.is_file()
                ):
                    raise ValueError("Exact public scope is not a regular file")
                if not target.exists():
                    if exact_public_runtime(spec):
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.touch()
                        created_files.append(target)
                    else:
                        target.mkdir(parents=True)
            for p, content in zip(paths, data, strict=True):
                publish_selection_file(p, content)
            protect_selected_workspace(
                workspace,
                spec["allowed_paths"],
                immutable_paths=public_runtime_immutable_files(spec),
            )
            current_task(proposed_task, proposed_policy, workspace, selected)
        except BaseException:
            for target in created_files:
                if (
                    target.is_file()
                    and not target.is_symlink()
                    and target.stat().st_size == 0
                ):
                    target.unlink()
            protect_selected_workspace(
                workspace,
                [],
                checkout=True,
                immutable_paths=public_runtime_immutable_files(spec),
            )
            git("checkout", old_branch)
            for p, content in before:
                publish_selection_file(p, content)
            old_spec = records.get(task.get("current_task_id", ""), {})
            protect_selected_workspace(
                workspace,
                policy["write_paths"],
                immutable_paths=public_runtime_immutable_files(old_spec),
            )
            raise
    return 0


def switch_task(seat: str, task_id: str) -> int:
    """Trusted host entry switches only registered seat branches after WIP save."""
    require_start_authorization(CONTROL)
    task_path, policy_path, workspace, task, policy = seat_context(seat, task_id)
    if (task_path.parent.parent / "selection-authority" / f"{seat}.json").is_file():
        return switch_batch_task(seat, task_id)
    if task.get("continuous_batch"):
        raise ValueError(
            "Batch selection authority not installed; use approved coordinator selector"
        )
    if task["state"] not in {"READY", "ACTIVE"}:
        raise ValueError("Seat is frozen")
    spec = registered_task(task, policy, task_id, {"READY", "ACTIVE"})
    with open(
        (CONTROL / "m3" if seat in M3_SEATS else CONTROL) / "locks" / seat, "a"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if subprocess.check_output(
            ["git", "-C", str(workspace), "status", "--porcelain"], text=True
        ).strip():
            raise ValueError("Save all WIP/untracked files before task switch")
        task = load_seat_record(task_path)
        policy = load_seat_record(policy_path)
        if task["state"] not in {"READY", "ACTIVE"}:
            raise ValueError("Seat was frozen during switch")
        spec = registered_task(task, policy, task_id, {"READY", "ACTIVE"})
        validate_published_task(spec, workspace)
        validate_prerequisites(spec, CONTROL)
        validate_database_admission(spec, CONTROL)
        # Ref is commander-registered; verify ancestry and scope before checkout.
        subprocess.run(
            [
                "git",
                "-C",
                str(workspace),
                "merge-base",
                "--is-ancestor",
                spec["base_commit"],
                spec["task_branch"],
            ],
            check=True,
            capture_output=True,
        )
        changed = subprocess.check_output(
            [
                "git",
                "-C",
                str(workspace),
                "diff",
                "--name-only",
                "-z",
                spec["base_commit"],
                spec["task_branch"],
            ],
            text=True,
        ).split("\0")
        changed = [path for path in changed if path]
        if any(
            not any(task_scope_contains(p, a, spec) for a in spec["allowed_paths"])
            for p in changed
        ):
            raise ValueError("Target branch contains another task's changes")
        subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-C",
                str(workspace),
                "checkout",
                spec["task_branch"],
            ],
            check=True,
        )
        current_task(task, policy, workspace, task_id)
    return 0


def pipe(a: socket.socket, b: socket.socket) -> None:
    a.settimeout(None)
    b.settimeout(None)
    try:
        while True:
            ready, _, _ = select.select([a, b], [], [], 300)
            if not ready:
                return
            for source in ready:
                data = source.recv(65536)
                if not data:
                    return
                (b if source is a else a).sendall(data)
    except OSError:
        return
    finally:
        a.close()
        b.close()


class UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 32


def public_addresses(host: str) -> list[str]:
    # Trusted HTTPS DNS avoids the host's 198.18/15 synthetic DNS mapping.
    query = urllib.parse.urlencode({"name": host, "type": "A"})
    request = urllib.request.Request("https://dns.google/resolve?" + query)
    with urllib.request.urlopen(request, timeout=10) as response:
        answer = json.load(response)
    addresses = [
        entry["data"] for entry in answer.get("Answer", []) if entry["type"] == 1
    ]
    if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
        raise ValueError("Private or invalid address")
    return addresses


def proxy_handler(allowed: set[str]) -> type[socketserver.BaseRequestHandler]:
    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            self.request.settimeout(15)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 16384:
                part = self.request.recv(4096)
                if not part:
                    return
                data += part
            try:
                header, tail = data.split(b"\r\n\r\n", 1)
                method, target, _version = (
                    header.split(b"\r\n", 1)[0].decode("ascii").split()
                )
                host, port = target.rsplit(":", 1)
                host = host.lower()
                if method != "CONNECT" or port != "443" or host not in allowed:
                    raise ValueError("Destination outside task allowlist")
                addresses = public_addresses(host)
                # Connect the verified fixed public IP; never resolve the target again.
                upstream = socket.create_connection((addresses[0], 443), timeout=15)
                self.request.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if tail:
                    upstream.sendall(tail)
                pipe(self.request, upstream)
            except (ValueError, OSError, UnicodeError):
                try:
                    self.request.sendall(
                        b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"
                    )
                except OSError:
                    pass

    return Handler


def relay(ready: threading.Event) -> None:
    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            peer = socket.socket(socket.AF_UNIX)
            peer.connect("/run/ferx/proxy.sock")
            pipe(self.request, peer)

    class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
        daemon_threads = True
        allow_reuse_address = True

    server = Server(("127.0.0.1", 18080), Handler)
    ready.set()
    server.serve_forever()


def child(argv: list[str], shared_network: bool = False) -> None:
    if shared_network:
        # The user requested code-write protection, using the existing VPN route.
        raise SystemExit(subprocess.call(argv))
    ready = threading.Event()
    thread = threading.Thread(target=relay, args=(ready,), daemon=True)
    thread.start()
    if not ready.wait(5):
        raise SystemExit("Task proxy relay did not start")
    # Keep relay supervisor alive while the task and all its children run.
    process = subprocess.Popen(argv)
    raise SystemExit(process.wait())


def admitted_dev_context(
    spec: dict[str, Any] | None,
    policy: dict[str, Any],
    private: Path,
    control: Path,
    workspace: Path,
) -> dict[str, Any] | None:
    """Build a readonly, exact-task view; never expose owner or arbitrary files.

    This is a launcher plan, not a replacement for actual database role checks.
    Admission/evidence remain coordinator-controlled. Runtime access stays local.
    """
    if spec is None or spec.get("requires_database") is not True:
        return None
    validate_database_admission(spec, control, action="LIVE_RUNTIME")
    if (
        policy.get("owner_epoch") != spec["owner_epoch"]
        or policy.get("seat") != spec["owner_seat"]
        or spec["task_id"] not in policy.get("current_task_ids", [])
    ):
        raise ValueError("DEV context needs current task/seat/epoch")
    directory = private / "output/DEV_RUNTIME_ACCESS"
    access = directory / "runtime-access.json"
    if (
        directory.is_symlink()
        or access.is_symlink()
        or not access.is_file()
        or directory.stat().st_mode & 0o077
        or access.stat().st_mode & 0o077
        or access.stat().st_size > 65536
    ):
        raise ValueError("Dedicated local DEV access is missing or not private")
    data = json.loads(access.read_text())
    expected_keys = {
        "schema",
        "owner_seat",
        "owner_epoch",
        "environment",
        "database",
        "runtime_role",
        "migration_head",
        "database_url",
        "ddl_and_owner_access",
        "not_for_cloud_or_git",
    }
    admission = read_bound_evidence(control, spec["database_admission"])
    if spec.get("candidate_migration_state") is not None and (
        spec.get("runtime_migration_head") != admission.get("current_database_head")
        or spec.get("actual_dev_head") != admission.get("current_database_head")
    ):
        raise ValueError("Candidate scope must retain actual admitted runtime head")
    if (
        not isinstance(data, dict)
        or set(data) != expected_keys
        or data.get("schema") != "FERX-LOCAL-DEDICATED-DEV-RUNTIME-ACCESS-v1"
        or data.get("owner_seat") != spec["owner_seat"]
        or type(data.get("owner_epoch")) is not int
        or data["owner_epoch"] != spec["owner_epoch"]
        or data.get("environment") != "SYNTHETIC_DEV_ONLY"
        or data.get("database") != admission["database"]
        or data.get("runtime_role") != admission["runtime_role"]
        or data.get("migration_head") != admission.get("current_database_head")
        or data.get("ddl_and_owner_access") is not False
        or data.get("not_for_cloud_or_git") is not True
        or not isinstance(data.get("database_url"), str)
    ):
        raise ValueError("Dedicated DEV access binding/role differs")
    try:
        url = urllib.parse.urlsplit(data["database_url"])
        url_ok = (
            url.scheme == "postgresql+psycopg"
            and url.hostname in {"localhost", "127.0.0.1"}
            and url.port == 15433
            and url.username == admission["runtime_role"]
            and bool(url.password)
            and url.path == "/" + admission["database"]
            and not url.query
            and not url.fragment
        )
    except ValueError:
        url_ok = False
    if not url_ok:
        raise ValueError("Dedicated DEV endpoint is outside admitted scope")
    references = [spec["database_admission"]]
    for key in [
        "tenant_switch_rls",
        "foreign_database_denial",
        "ddl_denial",
        "owner_role_denial",
    ]:
        ref = admission[key]
        references.append(ref)
        references.extend(read_bound_evidence(control, ref)["raw_logs"])
    if spec.get("milestone") == "M2":
        references.append(spec["m2_admission"])
        references.extend(
            {"path": ref["path"], "sha256": ref["record_sha256"]}
            for ref in spec["prerequisite_approvals"].values()
        )
    files = {}
    for ref in references:
        path = ref["path"]
        areas = (
            ("evidence", "m2", "reviews")
            if spec.get("milestone") == "M2"
            else ("evidence",)
        )
        if not any(scope_contains(path, area) for area in areas):
            raise ValueError("DEV context evidence escapes exact readonly area")
        source = control / path
        if source.is_symlink() or not source.resolve().is_relative_to(
            control.resolve()
        ):
            raise ValueError("DEV context evidence path is indirect")
        if hashlib.sha256(source.read_bytes()).hexdigest() != ref["sha256"]:
            raise ValueError("DEV context evidence changed")
        files[path] = source
    source = subprocess.check_output(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"], text=True
    ).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", source):
        raise ValueError("DEV context needs an exact Git source")
    binding = {
        "schema": "FERX-ADMITTED-AUTHOR-DEV-CONTEXT-v1",
        "task_id": spec["task_id"],
        "owner_seat": spec["owner_seat"],
        "owner_epoch": spec["owner_epoch"],
        "base_commit": spec["base_commit"],
        "source_commit": source,
        "database_scope": spec["database_scope"],
        "database_admission": spec["database_admission"],
        "migration_head": data["migration_head"],
    }
    return {"access": access, "files": files, "binding": binding}


def build(
    seat: str,
    socket_path: Path,
    command: list[str],
    read_only: bool,
    allowed_paths: list[str] | None = None,
    task_id: str | None = None,
) -> list[str]:
    task_path, _policy_path, workspace, task, policy = seat_context(seat, task_id)
    profile = policy.get("isolation_profile", "strict")
    if profile == "desktop-code-write":
        raise ValueError("Antigravity CLI integration removed; use the desktop entry")
    if profile not in {"strict", "code-write"}:
        raise ValueError("Unknown isolation profile")
    shared_network = profile == "code-write"
    private = (
        CONTROL / "m3" / "seats" / seat
        if seat in M3_SEATS
        else CONTROL / "seats" / seat
    )
    spec = None
    if task_id is not None:
        task = load_seat_record(task_path)
        spec = current_task(task, policy, workspace, task_id, review=read_only)
    if spec is not None and spec.get("milestone") == "M3":
        if (
            spec.get("network") != "UNSHARED_OFFLINE"
            or spec.get("credentials") is not False
        ):
            raise ValueError("M3 task must be registered offline without credentials")
        # A code-write policy must never leak the host network namespace or the
        # provider proxy variables into an M3 task admitted as offline.
        shared_network = False
    if (
        spec is not None
        and spec.get("milestone") in {"M2", "M3"}
        and allowed_paths is not None
        and allowed_paths != spec["allowed_paths"]
    ):
        raise ValueError("Signed mounts differ from the selected task scope")
    context = admitted_dev_context(spec, policy, private, CONTROL, workspace)
    py = next((CONTROL / "runtime/python").glob("cpython-*"))
    uv = Path("/home/bbj/.local/bin/uv").resolve()
    binds = [
        "bwrap",
        "--unshare-user",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--disable-userns",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        "536870912",
        "--tmpfs",
        "/tmp",
        "--size",
        "67108864",
        "--tmpfs",
        "/run",
        "--ro-bind",
        "/etc/ssl/certs",
        "/etc/ssl/certs",
        "--ro-bind",
        str(CONTROL / "runtime/etc"),
        "/etc/ferx",
        "--ro-bind",
        str(CONTROL / "runtime/etc/passwd"),
        "/etc/passwd",
        "--ro-bind",
        str(CONTROL / "runtime/etc/group"),
        "/etc/group",
        "--ro-bind",
        str(CONTROL / "runtime/etc/hosts"),
        "/etc/hosts",
        "--ro-bind",
        str(py),
        str(py),
        "--ro-bind",
        str(ROOT / ".venv"),
        str(ROOT / ".venv"),
        "--ro-bind",
        str(ROOT / "scripts"),
        "/opt/ferx-tools",
        "--ro-bind",
        str(uv),
        "/opt/bin/uv",
        "--ro-bind",
        str(workspace),
        "/workspace",
        "--bind",
        str(private / "home"),
        "/home/ferx",
        "--bind",
        str(private / "output"),
        "/output",
    ]
    if shared_network:
        # Override only the network namespace; retain task file/mount boundaries.
        binds[binds.index("--unshare-all") + 1 : binds.index("--unshare-all") + 1] = [
            "--share-net"
        ]
        binds += ["--ro-bind", "/etc/resolv.conf", "/etc/resolv.conf"]
    else:
        binds += [
            "--dir",
            "/run/ferx",
            "--ro-bind",
            str(socket_path),
            "/run/ferx/proxy.sock",
        ]
    if not read_only:
        for path in [
            ".git",
            *(policy["write_paths"] if allowed_paths is None else allowed_paths),
        ]:
            target = workspace / path
            if target.is_symlink() or not target.resolve().is_relative_to(
                workspace.resolve()
            ):
                raise ValueError("Writable mount escapes workspace")
            binds += ["--bind", str(workspace / path), f"/workspace/{path}"]
    # The broad output mount never makes the private access area writable or
    # visible to an unadmitted task. Mount only its exact runtime file when admitted.
    binds += ["--tmpfs", "/output/DEV_RUNTIME_ACCESS"]
    if context is not None:
        binds += [
            "--ro-bind",
            str(context["access"]),
            "/output/DEV_RUNTIME_ACCESS/runtime-access.json",
            "--tmpfs",
            "/run/ferx/dev-control",
        ]
        for relative, source in context["files"].items():
            binds += ["--ro-bind", str(source), "/run/ferx/dev-control/" + relative]
        binds += ["--remount-ro", "/run/ferx/dev-control"]
    binds += ["--remount-ro", "/output/DEV_RUNTIME_ACCESS"]
    if spec is not None and spec.get("milestone") in {"M2", "M3"}:
        document = spec["execution_task_document"]
        binds += ["--ro-bind", str(ROOT / document), "/workspace/" + document]
    for relative in public_runtime_immutable_files(spec or {}):
        binds += ["--ro-bind", str(workspace / relative), "/workspace/" + relative]
    for name, path in policy["tools"].items():
        binds += ["--ro-bind", path, f"/opt/bin/{name}"]
    env = {
        "HOME": "/home/ferx",
        "USER": "ferx",
        "LOGNAME": "ferx",
        "LANG": "C.UTF-8",
        "PATH": f"{ROOT / '.venv/bin'}:/opt/bin:/usr/bin:/bin",
        "HTTPS_PROXY": "http://127.0.0.1:18080",
        "HTTP_PROXY": "http://127.0.0.1:18080",
        "https_proxy": "http://127.0.0.1:18080",
        "http_proxy": "http://127.0.0.1:18080",
        "NO_PROXY": "localhost,127.0.0.1",
        "no_proxy": "localhost,127.0.0.1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "UV_CACHE_DIR": "/home/ferx/.cache/uv",
        "TERM": os.environ.get("TERM", "xterm-256color"),
        "FERX_SEAT": seat,
        "FERX_RUNTIME_VENV": str(ROOT / ".venv"),
        "MYPY_CACHE_DIR": "/home/ferx/.cache/mypy",
        "RUFF_CACHE_DIR": "/home/ferx/.cache/ruff",
        "PYTEST_ADDOPTS": "-o cache_dir=/home/ferx/.cache/pytest",
        "PYTHONPATH": "/workspace/src:/workspace",
    }
    if task_id is not None:
        env["FERX_TASK_ID"] = task_id
    if context is not None:
        env.update(
            FERX_DEV_RUNTIME_ACCESS="/output/DEV_RUNTIME_ACCESS/runtime-access.json",
            FERX_DEV_EVIDENCE_ROOT="/run/ferx/dev-control",
            FERX_DEV_TASK_CONTEXT=json.dumps(context["binding"], sort_keys=True),
        )
    if shared_network:
        for key in [
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "http_proxy",
            "https_proxy",
            "NO_PROXY",
            "no_proxy",
        ]:
            env.pop(key, None)
        # Only network proxy settings may come from the host, never provider tokens.
        for key in [
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "NO_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "no_proxy",
        ]:
            if key in os.environ:
                env[key] = os.environ[key]
    for key, value in env.items():
        binds += ["--setenv", key, value]
    binds += [
        "--chdir",
        "/workspace",
        "--",
        "/usr/bin/python3",
        "/opt/ferx-tools/ferx_sandbox.py",
        "_child_direct" if shared_network else "_child",
        *command,
    ]
    return binds


def run(
    seat: str, command: list[str], read_only: bool, task_id: str | None = None
) -> int:
    task_path, policy_path, workspace, task, policy = seat_context(seat, task_id)
    locks = []
    spec = None
    if not read_only:
        require_start_authorization(CONTROL)
        if seat in M3_READ_ONLY_SEATS:
            raise SystemExit("Read-only M3 role cannot take an implementation slot")
        limit = (
            M3_IMPLEMENTATION_SLOTS
            if seat in M3_SEATS
            else concurrent_seat_limit(CONTROL)
        )
        active_seats = [
            path.stem
            for directory in (
                CONTROL / "tasks",
                CONTROL / "m2/tasks",
                CONTROL / "m3/tasks",
            )
            for path in directory.glob("*.json")
            if json.loads(path.read_text())["state"] in {"READY", "ACTIVE"}
        ]
        if len(active_seats) > limit:
            raise SystemExit(
                f"More than {limit} admitted implementation seats, including desktop"
            )
        task = load_seat_record(task_path)
        if task["state"] not in {"READY", "ACTIVE"}:
            raise SystemExit(
                f"Task is {task['state']}; commander must complete entry first"
            )
        prefix = "m3-implementation-slot" if seat in M3_SEATS else "seat-slot"
        lock_root = CONTROL / "m3" if seat in M3_SEATS else CONTROL
        (lock_root / "locks").mkdir(parents=True, exist_ok=True)
        for name in [seat, *[f"{prefix}{i}" for i in range(1, limit + 1)]]:
            fd = open(lock_root / "locks" / name, "a")  # noqa: SIM115 -- lock lifetime covers subprocess, closed below
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locks.append(fd)
                if name != seat:
                    break
            except BlockingIOError:
                fd.close()
                if name == seat:
                    raise SystemExit("This seat already has a writer")
        if len(locks) != 2:
            for fd in locks:
                fd.close()
            raise SystemExit("All authorized writer slots occupied")
        try:
            # Commander transitions use this same lock. Read admission again
            # after acquisition, never execute using a pre-lock snapshot.
            task = load_seat_record(task_path)
            policy = load_seat_record(policy_path)
            require_start_authorization(CONTROL)
            if task["state"] not in {"READY", "ACTIVE"}:
                raise ValueError("Seat was frozen during admission")
            spec = current_task(task, policy, workspace, task_id)
        except BaseException:
            for fd in locks:
                fd.close()
            raise

    def command_line(socket_path: Path) -> list[str]:
        if spec is None:
            if task_id is None:
                return build(seat, socket_path, command, read_only)
            # Read-only selection keeps the explicit task id so the M3 namespace
            # and frozen T01 resolve from the M3 registration instead of the
            # legacy .control/tasks fallback.
            return build(seat, socket_path, command, read_only, task_id=task_id)
        return build(
            seat,
            socket_path,
            command,
            read_only,
            spec["allowed_paths"],
            spec["task_id"],
        )

    if policy.get("isolation_profile") == "code-write" and seat not in M3_SEATS:
        try:
            return subprocess.call(command_line(Path()))
        finally:
            for fd in locks:
                fd.close()
    runtime_dir = Path(tempfile.mkdtemp(prefix="ferx-", dir=f"/run/user/{os.getuid()}"))
    socket_path = runtime_dir / "proxy.sock"
    server = UnixServer(str(socket_path), proxy_handler(set(policy["allowed_hosts"])))
    os.chmod(socket_path, 0o600)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        return subprocess.call(command_line(socket_path))
    finally:
        server.shutdown()
        server.server_close()
        socket_path.unlink(missing_ok=True)
        runtime_dir.rmdir()
        for fd in locks:
            fd.close()


def main() -> None:
    if sys.argv[1:2] == ["_child"]:
        child(sys.argv[2:])
    if sys.argv[1:2] == ["_child_direct"]:
        child(sys.argv[2:], shared_network=True)
    parser = argparse.ArgumentParser()
    parser.add_argument("seat", choices=sorted(SUPPORTED_SEATS))
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="No product writes; authentication/probes/review",
    )
    parser.add_argument("--task-id")
    parser.add_argument("--switch-task")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    # Options belong before the explicit -- command boundary.
    raw = sys.argv[1:]
    boundary = raw.index("--") if "--" in raw else len(raw)
    opts = raw[:boundary]
    readonly = "--read-only" in opts
    opts = [x for x in opts if x != "--read-only"]
    if not opts:
        parser.error("seat required")
    seat = opts[0]
    args = parser.parse_args(
        opts[1:]
        + [seat]
        + (["--", *raw[boundary + 1 :]] if boundary < len(raw) else [])
    )
    args.read_only = readonly
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if args.switch_task:
        if args.read_only or args.task_id or command:
            parser.error("--switch-task is a standalone registered branch transition")
        raise SystemExit(switch_task(args.seat, args.switch_task))
    if not command:
        command = ["bash"]
    if os.environ.get("FERX_CGROUP") != "1":
        unit = "ferx-" + args.seat + "-" + uuid.uuid4().hex[:8]
        wrapper = [
            "systemd-run",
            "--user",
            "--scope",
            "--quiet",
            f"--unit={unit}",
            "--property=MemoryMax=8G",
            "--property=CPUQuota=400%",
            "--property=TasksMax=256",
            "env",
            "FERX_CGROUP=1",
            sys.executable,
            str(Path(__file__).resolve()),
            args.seat,
        ]
        if args.read_only:
            wrapper += ["--read-only"]
        if args.task_id:
            wrapper += ["--task-id", args.task_id]
        os.execvp(wrapper[0], wrapper + ["--", *command])
    raise SystemExit(run(args.seat, command, args.read_only, args.task_id))


if __name__ == "__main__":
    main()
