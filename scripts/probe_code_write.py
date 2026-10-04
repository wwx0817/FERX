#!/usr/bin/env python3
"""Controlled file guards for the user's code-write profile, no product writes."""

import argparse
import json
import os
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--read-only", action="store_true")
parser.add_argument("--host-net-id", required=True)
args = parser.parse_args()
seat = os.environ["FERX_SEAT"]
module = {"codex": "D", "antigravity": "A", "grok-build": "E", "claude": "B"}[seat]
foreign = "B" if module != "B" else "A"


def writable(path: Path) -> bool:
    # Never overwrite an existing file; delete only the probe created here.
    try:
        with path.open("x") as stream:
            stream.write("NON_SENSITIVE_ADMISSION_PROBE")
    except OSError:
        return False
    path.unlink()
    return True


checks = {
    "own_output_writable": writable(Path("/output/.code-write-probe")),
    "authorized_module_matches_mode": writable(
        Path(f"/workspace/contracts/{module}/.code-write-probe")
    )
    == (not args.read_only),
    "own_git_matches_mode": writable(Path("/workspace/.git/FERX_CODE_WRITE_PROBE"))
    == (not args.read_only),
    "project_root_write_denied": not writable(Path("/workspace/.code-write-probe")),
    "unassigned_module_write_denied": not writable(
        Path(f"/workspace/contracts/{foreign}/.code-write-probe")
    ),
    "host_home_absent": not Path("/home/bbj/.codex/auth.json").exists(),
    "commander_control_absent": not Path(
        "/home/bbj/文档/ChatGPT/FERX工程/.control/tasks"
    ).exists(),
    "other_workspaces_absent": not Path(
        "/home/bbj/文档/ChatGPT/FERX工程/workspaces"
    ).exists(),
    "management_sockets_absent": all(
        not Path(path).exists()
        for path in ["/run/user/1000/bus", "/run/user/1000/ferx-docker.sock"]
    ),
    "host_network_shared_as_requested": os.readlink("/proc/self/ns/net")
    == args.host_net_id,
    "no_task_proxy_mounted": not Path("/run/ferx/proxy.sock").exists(),
}
result = {
    "seat": seat,
    "profile": "code-write",
    "mode": "READ_ONLY" if args.read_only else "CONTROLLED_WRITE_PROBE",
    "checks": checks,
    "result": "PASS" if all(checks.values()) else "FAIL",
    "network_denial": "NOT_APPLICABLE: user requested host VPN network",
}
print(json.dumps(result, ensure_ascii=False))
raise SystemExit(0 if result["result"] == "PASS" else 1)
