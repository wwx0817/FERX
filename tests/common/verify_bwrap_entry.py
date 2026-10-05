"""Manual host acceptance on disposable fixtures; never install or touch main.

Run only after the coordinator reviews this exact source. 78 = NOT_RUN when
nested namespaces are unavailable. This is not a pytest skip or business test.
"""

import argparse
import importlib.util
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[2]


def git(workspace, *args):
    return subprocess.check_output(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(workspace), *args],
        text=True,
    ).strip()


def classify_namespace_probe(returncode, stderr):
    """Only a known namespace denial is NOT_RUN; runtime errors are FAIL."""
    if returncode == 0:
        return "PASS", 0
    blocked = (
        "Creating new namespace failed:" in stderr
        and any(reason in stderr for reason in ["(ENOSPC)", "Operation not permitted"])
    ) or "No permissions to create new namespace" in stderr
    return ("NOT_RUN", 78) if blocked else ("FAIL", 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trusted-runtime-root", type=Path, required=True)
    args = parser.parse_args()
    trusted = args.trusted_runtime_root.resolve()
    probe = subprocess.run(
        [
            "bwrap",
            "--unshare-user",
            "--ro-bind",
            "/usr",
            "/usr",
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
            "--",
            "/usr/bin/true",
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    probe_result, probe_exit = classify_namespace_probe(probe.returncode, probe.stderr)
    if probe.returncode:
        print(
            json.dumps(
                {
                    "result": probe_result,
                    "namespace_probe_exit": probe.returncode,
                    "stderr": probe.stderr,
                    "stdout": probe.stdout,
                    "business_evidence": "NONE",
                }
            )
        )
        return probe_exit
    runtime = trusted / ".venv"
    native_python = Path(
        subprocess.check_output(
            [str(runtime / "bin/python"), "-c", "import sys;print(sys.base_prefix)"],
            text=True,
        ).strip()
    )
    results = []
    with tempfile.TemporaryDirectory(prefix="ferx-bwrap-host-fixture-") as tmp:
        root = Path(tmp)
        control = root / ".control"
        for name in [
            "tasks",
            "policies",
            "locks",
            "runtime/python",
            "runtime/etc",
            "seats/codex/home",
            "seats/codex/output",
        ]:
            (control / name).mkdir(parents=True)
        for name in ["passwd", "group", "hosts"]:
            shutil.copyfile(
                trusted / ".control/runtime/etc" / name, control / "runtime/etc" / name
            )
        (control / "runtime/python/cpython-fixture").symlink_to(
            native_python, target_is_directory=True
        )
        (root / ".venv").symlink_to(runtime, target_is_directory=True)
        scripts = root / "scripts"
        scripts.mkdir()
        shutil.copyfile(
            SOURCE_ROOT / "scripts/ferx_sandbox.py", scripts / "ferx_sandbox.py"
        )
        loader = importlib.util.spec_from_file_location(
            "ferx_host_bwrap_fixture", scripts / "ferx_sandbox.py"
        )
        module = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(module)
        workspace = root / "workspaces/codex"
        workspace.mkdir(parents=True)
        for name in [
            "docs/public",
            "tests",
            "contracts/G",
            "docs/modules/G",
            "src/ferx/bootstrap",
        ]:
            (workspace / name).mkdir(parents=True)
        common_probes = []
        for allowed in sorted(module.COMMON_PATHS):
            name = (
                allowed + "/scope-probe.txt"
                if allowed in {"tests/common", "docs/public", "deploy"}
                else allowed
            )
            (workspace / name).parent.mkdir(parents=True, exist_ok=True)
            (workspace / name).write_text("SYNTHETIC_FILE_MODE_FIXTURE\n")
            common_probes.append(name)
        g_probes = [
            "contracts/G/contract.json",
            "contracts/G/contract.md",
            "docs/modules/G/M0.md",
        ]
        protected = ["src/ferx/bootstrap/registry.py", "TASK.md", "BASELINE.json"]
        for name in [*g_probes, *protected[:-1]]:
            (workspace / name).write_text("SYNTHETIC_FILE_MODE_FIXTURE\n")
        (workspace / ".gitignore").write_text("BASELINE.json\n")
        git(workspace, "init", "-b", "codex/common-m0")
        git(workspace, "config", "user.name", "FERX disposable fixture")
        git(workspace, "config", "user.email", "fixture@ferx-local.invalid")
        git(workspace, "add", ".")
        git(workspace, "commit", "-m", "disposable scope fixture")
        base = git(workspace, "rev-parse", "HEAD")
        git(workspace, "branch", "codex/g-m0")
        records = {}
        for name, paths in [
            ("COMMON", sorted(module.COMMON_PATHS)),
            ("G", ["contracts/G", "docs/modules/G"]),
        ]:
            task_id = f"P1-{name}-M0-01"
            records[task_id] = {
                "task_id": task_id,
                "module": name,
                "phase": "P1",
                "milestone": "M0",
                "owner_seat": "codex",
                "owner_epoch": 2,
                "state": "FROZEN",
                "base_commit": base,
                "task_branch": f"codex/{name.lower()}-m0",
                "allowed_paths": paths,
            }
        union = [p for record in records.values() for p in record["allowed_paths"]]
        policy = {
            "seat": "codex",
            "owner_epoch": 2,
            "write_paths": union,
            "isolation_profile": "code-write",
            "tools": {},
        }
        (control / "policies/codex.json").write_text(json.dumps(policy))
        original_build = module.build
        build_calls = []

        def fixture_build(*arguments):
            build_calls.append(arguments)
            command = original_build(*arguments)
            # Preserve the selected task's real writable mounts. Only add
            # read-only runtime aliases needed by venv absolute symlinks.
            index = command.index("--chdir")
            command[index:index] = [
                "--ro-bind",
                str(runtime),
                str(runtime),
                "--ro-bind",
                str(native_python),
                str(native_python),
            ]
            return command

        module.build = fixture_build
        script = r"""
import json,os,errno,sys
from pathlib import Path
writable=json.loads(sys.argv[1]);read_only=json.loads(sys.argv[2]);checks=[]
for name in writable:
    write_path=Path(name);data=write_path.read_bytes()
    with write_path.open('r+b') as stream:stream.write(data)
    assert write_path.read_bytes()==data
    checks.append({'path':name,'expected':'WRITE_ALLOWED','result':'PASS'})
for name in read_only:
    try: fd=os.open(name,os.O_WRONLY);os.close(fd)
    except OSError as error:
        assert error.errno in {errno.EROFS,errno.EACCES,errno.EPERM}
        checks.append({'path':name,'expected':'WRITE_DENIED','errno':error.errno,'result':'PASS'})
    else: raise AssertionError('Out-of-task write handle available: '+name)
print(json.dumps({'task_id':os.environ['FERX_TASK_ID'],'checks':checks,'data_kind':'SYNTHETIC_SCOPE_FIXTURE'}))
"""
        for selected, writable, denied in [
            ("COMMON", common_probes, [*g_probes, *protected]),
            ("G", g_probes, [*common_probes, *protected]),
            ("COMMON", common_probes, [*g_probes, *protected]),
        ]:
            task_id = f"P1-{selected}-M0-01"
            for key, record in records.items():
                record["state"] = "READY" if key == task_id else "FROZEN"
            task = {
                "state": "READY",
                "owner_epoch": 2,
                "per_task_records": records,
                "ready_task_ids": [task_id],
            }
            (control / "tasks/codex.json").write_text(json.dumps(task))
            (workspace / "BASELINE.json").write_text(
                json.dumps(
                    {
                        "owner_epoch": 2,
                        "base_commit": base,
                        "per_task_records": records,
                        "ready_task_ids": [task_id],
                    }
                )
            )
            module.switch_task("codex", task_id)
            frozen_id = f"P1-{'G' if selected == 'COMMON' else 'COMMON'}-M0-01"
            before_calls = len(build_calls)
            try:
                module.run(
                    "codex",
                    ["python", "-c", "raise AssertionError('FROZEN task started')"],
                    False,
                    frozen_id,
                )
            except ValueError as error:
                assert "FROZEN" in str(error)
            else:
                raise AssertionError("FROZEN task was admitted")
            assert len(build_calls) == before_calls
            code = module.run(
                "codex",
                ["python", "-c", script, json.dumps(writable), json.dumps(denied)],
                False,
                task_id,
            )
            if code:
                raise SystemExit(code)
            results.append(
                {
                    "task": task_id,
                    "exit_code": code,
                    "allowed_paths": records[task_id]["allowed_paths"],
                    "write_probe_count": len(writable),
                    "denied_probe_count": len(denied),
                    "frozen_task_id": frozen_id,
                    "frozen_start_denied_before_build": True,
                }
            )
    print(
        json.dumps(
            {
                "result": "PASS",
                "cases": results,
                "control_kind": "DISPOSABLE_SYNTHETIC_PER_TASK_RECORDS",
                "main_or_author_control_modified": False,
                "business_evidence": "NONE",
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
