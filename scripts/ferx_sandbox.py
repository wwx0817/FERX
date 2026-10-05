#!/usr/bin/env python3
"""Task-scoped Bubblewrap launcher. The desktop host is commander-only."""

import argparse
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
from pathlib import Path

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


def task_revision(spec: dict) -> str:
    return hashlib.sha256(
        json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_task_spec(
    spec: dict,
    policy: dict,
    require_writable: bool = True,
    require_admitted: bool = True,
) -> list[str]:
    module, milestone = spec["module"], spec["milestone"]
    # Current kickoff records use current_module in the seat envelope; infer only
    # from the exact registered ID when the per-task module field is absent.
    expected = f"P1-{module}-{milestone}-"
    if (
        spec.get("phase", "P1") != "P1"
        or milestone not in {"M0", "M1"}
        or module not in {*MODULE_DIRECTORIES, "COMMON"}
        or not spec["task_id"].startswith(expected)
    ):
        raise ValueError("Task phase/module/milestone mismatch")
    if module == "COMMON" and milestone != "M0":
        raise ValueError("COMMON is the existing public M0 task")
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
    if module == "COMMON":
        bounds = COMMON_PATHS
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
    for path in allowed:
        if module == "COMMON" and path not in COMMON_PATHS:
            raise ValueError("COMMON requires an exact registered public path")
        if not any(scope_contains(path, bound) for bound in bounds):
            raise ValueError("Task whitelist crosses module/public boundary")
        if require_writable and not any(
            scope_contains(path, bound) for bound in policy["write_paths"]
        ):
            raise ValueError("Task scope is not in commander policy")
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


def task_registry(envelope: dict) -> dict | None:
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
            r"P1-(COMMON|[A-L])-(M0|M1)-[0-9]+", task_id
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


def registered_task(task: dict, policy: dict, task_id: str, states: set[str]) -> dict:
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
    return spec


def current_task(
    task: dict, policy: dict, workspace: Path, task_id: str | None
) -> dict | None:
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
    spec = registered_task(task, policy, task_id, {"READY", "ACTIVE"})
    if branch != spec["task_branch"]:
        raise ValueError("Task branch mismatch; save WIP and use --switch-task")
    validate_published_task(spec, workspace)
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
    validate_prerequisites(spec, CONTROL)
    validate_database_admission(spec, CONTROL)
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


def validate_published_task(spec: dict, workspace: Path) -> None:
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
    control: Path, reference: dict, area: str, digest_key: str = "sha256"
) -> dict:
    if (
        not isinstance(reference, dict)
        or not reference.get("path")
        or not reference.get(digest_key)
    ):
        raise ValueError("Missing bound evidence reference")
    path = (control / reference["path"]).resolve()
    if not path.is_relative_to((control / area).resolve()) or not path.is_file():
        raise ValueError("Evidence must be commander-controlled")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != reference[digest_key]:
        raise ValueError("Evidence checksum mismatch")
    return json.loads(data)


def read_bound_evidence(control: Path, reference: dict) -> dict:
    return read_bound_record(control, reference, "evidence")


def validate_prerequisites(spec: dict, control: Path) -> None:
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
            or t04.get("main_check", {}).get("exit_code") != 0
        ):
            raise ValueError("Prerequisite T04/main validation is incomplete: " + key)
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


def verify_raw_logs(control: Path, logs: list) -> None:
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


def validate_database_admission(spec: dict, control: Path) -> None:
    if not spec.get("requires_database", False):
        return
    admission = read_bound_evidence(control, spec.get("database_admission", {}))
    if any(
        admission.get(k) != spec[k] for k in ["task_id", "owner_epoch", "base_commit"]
    ):
        raise ValueError("Database admission is for another task/version")
    if (
        admission.get("environment") != "DEV"
        or admission.get("engine") != "PostgreSQL17"
        or admission.get("database") in {None, "", "ferx_m0_probe"}
        or not admission.get("runtime_role")
        or any(
            admission.get(k) is not False
            for k in ["superuser", "bypassrls", "owns_business_tables"]
        )
    ):
        raise ValueError("DEV PostgreSQL restricted role not admitted")
    for key in ["tenant_switch_rls", "foreign_database_denial", "ddl_denial"]:
        proof = read_bound_evidence(control, admission.get(key, {}))
        if (
            proof.get("result") != "PASS"
            or proof.get("database") != admission["database"]
            or proof.get("runtime_role") != admission["runtime_role"]
            or proof.get("environment") != "DEV"
            or proof.get("engine") != "PostgreSQL17"
            or proof.get("platform") != "Linux"
            or proof.get("exit_code") != 0
            or any(
                proof.get(k) != spec[k]
                for k in ["task_id", "owner_epoch", "base_commit"]
            )
        ):
            raise ValueError("Missing real database isolation evidence: " + key)
        verify_raw_logs(control, proof.get("raw_logs", []))


def switch_task(seat: str, task_id: str) -> int:
    """Trusted host entry switches only registered seat branches after WIP save."""
    require_start_authorization(CONTROL)
    task = json.loads((CONTROL / "tasks" / f"{seat}.json").read_text())
    policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
    if task["state"] not in {"READY", "ACTIVE"}:
        raise ValueError("Seat is frozen")
    workspace = ROOT / "workspaces" / seat
    spec = registered_task(task, policy, task_id, {"READY", "ACTIVE"})
    with open(CONTROL / "locks" / seat, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if subprocess.check_output(
            ["git", "-C", str(workspace), "status", "--porcelain"], text=True
        ).strip():
            raise ValueError("Save all WIP/untracked files before task switch")
        task = json.loads((CONTROL / "tasks" / f"{seat}.json").read_text())
        policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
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
            not any(scope_contains(p, a) for a in spec["allowed_paths"])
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


def build(
    seat: str,
    socket_path: Path,
    command: list[str],
    read_only: bool,
    allowed_paths: list[str] | None = None,
    task_id: str | None = None,
) -> list[str]:
    policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
    profile = policy.get("isolation_profile", "strict")
    if profile == "desktop-code-write":
        raise ValueError("Antigravity CLI integration removed; use the desktop entry")
    if profile not in {"strict", "code-write"}:
        raise ValueError("Unknown isolation profile")
    shared_network = profile == "code-write"
    workspace = ROOT / "workspaces" / seat
    private = CONTROL / "seats" / seat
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
    policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
    locks = []
    spec = None
    if not read_only:
        require_start_authorization(CONTROL)
        limit = concurrent_seat_limit(CONTROL)
        active_seats = [
            path.stem
            for path in (CONTROL / "tasks").glob("*.json")
            if json.loads(path.read_text())["state"] in {"READY", "ACTIVE"}
        ]
        if len(active_seats) > limit:
            raise SystemExit(
                f"More than {limit} admitted implementation seats, including desktop"
            )
        task = json.loads((CONTROL / "tasks" / f"{seat}.json").read_text())
        if task["state"] not in {"READY", "ACTIVE"}:
            raise SystemExit(
                f"Task is {task['state']}; commander must complete entry first"
            )
        for name in [seat, *[f"seat-slot{i}" for i in range(1, limit + 1)]]:
            fd = open(CONTROL / "locks" / name, "a")  # noqa: SIM115 -- lock lifetime covers subprocess, closed below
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
            task = json.loads((CONTROL / "tasks" / f"{seat}.json").read_text())
            policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
            require_start_authorization(CONTROL)
            if task["state"] not in {"READY", "ACTIVE"}:
                raise ValueError("Seat was frozen during admission")
            spec = current_task(task, policy, ROOT / "workspaces" / seat, task_id)
        except BaseException:
            for fd in locks:
                fd.close()
            raise

    def command_line(socket_path):
        if spec is None:
            return build(seat, socket_path, command, read_only)
        return build(
            seat,
            socket_path,
            command,
            read_only,
            spec["allowed_paths"],
            spec["task_id"],
        )

    if policy.get("isolation_profile") == "code-write":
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
    parser.add_argument(
        "seat", choices=["codex", "antigravity", "grok-build", "claude"]
    )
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
    args = parser.parse_args(
        opts + (["--", *raw[boundary + 1 :]] if boundary < len(raw) else [])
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
