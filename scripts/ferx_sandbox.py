#!/usr/bin/env python3
"""Task-scoped Bubblewrap launcher. The desktop host is commander-only."""

import argparse
import fcntl
import ipaddress
import json
import os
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
    seat: str, socket_path: Path, command: list[str], read_only: bool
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
        for path in [".git", *policy["write_paths"]]:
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


def run(seat: str, command: list[str], read_only: bool) -> int:
    policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
    locks = []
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
            raise SystemExit("All authorized writer slots occupied")
    if policy.get("isolation_profile") == "code-write":
        try:
            return subprocess.call(build(seat, Path(), command, read_only))
        finally:
            for fd in locks:
                fd.close()
    runtime_dir = Path(tempfile.mkdtemp(prefix="ferx-", dir=f"/run/user/{os.getuid()}"))
    socket_path = runtime_dir / "proxy.sock"
    server = UnixServer(str(socket_path), proxy_handler(set(policy["allowed_hosts"])))
    os.chmod(socket_path, 0o600)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        return subprocess.call(build(seat, socket_path, command, read_only))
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
        os.execvp(wrapper[0], wrapper + ["--", *command])
    raise SystemExit(run(args.seat, command, args.read_only))


if __name__ == "__main__":
    main()
