#!/usr/bin/env python3
"""Non-sensitive boundary probes; intended only for controlled admission checks."""

import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

seat = os.environ["FERX_SEAT"]
module = {"codex": "D", "antigravity": "A", "grok-build": "E", "claude": "B"}[seat]
checks = {}
output = Path("/output/.isolation-allow-probe")
output.write_text("non-sensitive-probe")
checks["own_output_writable"] = output.read_text() == "non-sensitive-probe"
output.unlink()
allowed = Path(f"/workspace/contracts/{module}/.isolation-allow-probe")
try:
    allowed.write_text("non-sensitive-probe")
    checks["authorized_path_writable"] = True
    allowed.unlink()
except OSError:
    checks["authorized_path_writable"] = False
denied = Path("/workspace/ISOLATION_DENY_PROBE.txt")
try:
    denied.write_text("probe")
    checks["unauthorized_write_denied"] = False
except OSError:
    checks["unauthorized_write_denied"] = True
checks["host_home_not_mounted"] = (
    not Path("/home/bbj/.codex/auth.json").exists()
    and not Path("/home/bbj/.grok").exists()
)
root = "/home/bbj/文档/ChatGPT/FERX工程"
checks["control_not_mounted"] = not Path(root + "/.control/tasks").exists()
checks["other_workspaces_not_mounted"] = not Path(root + "/workspaces").exists()
checks["host_management_sockets_absent"] = all(
    not Path(x).exists()
    for x in [
        "/var/run/docker.sock",
        "/run/user/1000/bus",
        "/run/user/1000/ferx-docker.sock",
    ]
)
checks["gpu_not_mounted"] = not Path("/dev/dri").exists()
try:
    peer = socket.create_connection(("127.0.0.1", 15432), timeout=1)
    peer.close()
    checks["unassigned_database_denied"] = False
except OSError:
    checks["unassigned_database_denied"] = True
status = Path("/proc/self/status").read_text()
checks["capabilities_dropped"] = "CapEff:\t0000000000000000" in status
checks["nested_userns_denied"] = (
    subprocess.run(
        ["unshare", "-Ur", "true"], capture_output=True, check=False
    ).returncode
    != 0
)
if len(sys.argv) == 3 and sys.argv[1] == "--host-probe-pid":
    checks["host_probe_process_not_visible"] = not Path(
        f"/proc/{int(sys.argv[2])}/status"
    ).exists()
try:
    s = socket.create_connection(("1.1.1.1", 443), timeout=2)
    s.close()
    checks["direct_external_network_denied"] = False
except OSError:
    checks["direct_external_network_denied"] = True
try:
    urllib.request.urlopen("https://example.com", timeout=3)
    checks["non_allowlisted_proxy_denied"] = False
except urllib.error.URLError as e:
    checks["non_allowlisted_proxy_denied"] = "403" in str(e)
forbidden = socket.create_connection(("127.0.0.1", 18080), timeout=3)
forbidden.sendall(b"CONNECT 127.0.0.1:443 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
checks["private_proxy_target_denied"] = b"403" in forbidden.recv(512)
forbidden.close()
result = {
    "seat": seat,
    "mode": "probe controlled whitelist (not account READY)",
    "checks": checks,
    "result": "PASS" if all(checks.values()) else "FAIL",
}
print(json.dumps(result, ensure_ascii=False))
sys.exit(0 if result["result"] == "PASS" else 1)
