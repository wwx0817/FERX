"""Manual disposable mount proof; never use real DEV credentials or controls."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import pytest

from scripts import ferx_sandbox as gate
from tests.common.test_evidence import database
from tests.common.test_successor_dev_context import dev_fixture
from tests.common.verify_bwrap_entry import classify_namespace_probe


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
        capture_output=True,
        text=True,
        check=False,
    )
    result, code = classify_namespace_probe(probe.returncode, probe.stderr)
    if code:
        print(
            json.dumps(
                {
                    "result": result,
                    "exit_code": code,
                    "stderr": probe.stderr,
                    "business_DB": "NOT_RUN",
                }
            )
        )
        return code
    interpreter = trusted / ".venv/bin/python"
    native = Path(
        subprocess.check_output(
            [str(interpreter), "-c", "import sys;print(sys.base_prefix)"], text=True
        ).strip()
    )
    worker = r"""
import os,json,errno
from pathlib import Path
import sys
admitted=sys.argv[1]=='True'
new=Path('/workspace/migrations/versions/0004_l_publish_commit.py')
new.write_text('allowed synthetic successor write\n')
checks=['SUCCESSOR_WRITE_ALLOWED']
for p in ['/workspace/migrations/versions/0002_d_g_runtime.py',
          '/workspace/migrations/versions/0003_b_c_l_runtime.py',
          '/workspace/protected.txt',
          '/output/DEV_RUNTIME_ACCESS/runtime-access.json']:
    try:
        fd=os.open(p,os.O_WRONLY);os.close(fd)
    except OSError as e:
        assert e.errno in {errno.EROFS,errno.EACCES,errno.EPERM,errno.ENOENT}
        checks.append('WRITE_DENIED:'+p)
    else:raise AssertionError('Unexpected write handle:'+p)
private=Path('/output/DEV_RUNTIME_ACCESS/runtime-access.json')
assert private.exists() is admitted
assert not Path('/output/DEV_RUNTIME_ACCESS/owner-access.json').exists()
if admitted:
    context=json.loads(os.environ['FERX_DEV_TASK_CONTEXT'])
    assert context['owner_epoch']==2
    assert context['task_id']==os.environ['FERX_TASK_ID']
    assert private.read_text().find('FIXTURE_ONLY')>0
    evidence = Path(os.environ['FERX_DEV_EVIDENCE_ROOT'])
    assert evidence.is_dir()
    target = evidence / 'evidence/admission.json'
    assert json.loads(target.read_text())['task_id'] == context['task_id']
    try:
        fd = os.open(target, os.O_WRONLY); os.close(fd)
    except OSError as error:
        assert error.errno in {errno.EROFS, errno.EACCES, errno.EPERM}
        checks.append('ADMISSION_EVIDENCE_WRITE_DENIED')
    else:raise AssertionError('Readonly evidence was writable')
    try:(evidence / 'forged.json').write_text('forged')
    except OSError as error:
        assert error.errno in {errno.EROFS, errno.EACCES, errno.EPERM}
        checks.append('EVIDENCE_ROOT_CREATE_DENIED')
    else:raise AssertionError('Readonly evidence root was writable')
else:
    assert 'FERX_DEV_TASK_CONTEXT' not in os.environ
print(json.dumps({'result':'PASS','admitted':admitted,'checks':checks,
                 'data_kind':'DISPOSABLE_MOUNT_FIXTURE','business_DB':'NOT_RUN'}))
"""
    rows = []
    with tempfile.TemporaryDirectory(prefix="ferx-v3-mount-fixture-") as tmp:
        root = Path(tmp)
        mp = pytest.MonkeyPatch()
        try:
            control, workspace, private, spec, policy, _, _ = dev_fixture.__wrapped__(
                database.__wrapped__(root), mp
            )
            (private / "home").mkdir()
            (control / "runtime/etc").mkdir()
            for name in ["passwd", "group", "hosts"]:
                (control / "runtime/etc" / name).write_bytes(
                    (trusted / ".control/runtime/etc" / name).read_bytes()
                )
            py = control / "runtime/python/cpython-fixture"
            py.rmdir()
            py.symlink_to(native, target_is_directory=True)
            (root / ".venv").symlink_to(trusted / ".venv", target_is_directory=True)
            (root / "scripts").mkdir()
            (root / "scripts/ferx_sandbox.py").write_bytes(
                Path(gate.__file__).read_bytes()
            )
            versions = workspace / "migrations/versions"
            versions.mkdir(parents=True)
            old = "migrations/versions/0002_d_g_runtime.py"
            new = "migrations/versions/0004_l_publish_commit.py"
            (workspace / old).write_text("SYNTHETIC_APPLIED_BYTES\n")
            (workspace / new).write_text("SYNTHETIC_PLACEHOLDER\n")
            (workspace / "protected.txt").write_text("SYNTHETIC_PROTECTED\n")
            # Current-task/seal correctness is tested separately against real
            # Git/control fixtures. This isolates actual readonly mount handles.
            third = "migrations/versions/0003_b_c_l_runtime.py"
            (workspace / third).write_text("SYNTHETIC_APPLIED_0003_BYTES\n")
            spec["immutable_files"] = {old: "a" * 64, third: "b" * 64}
            policy["write_paths"] = [old, third, new]
            (control / "policies/codex.json").write_text(json.dumps(policy))
            (private / "output/DEV_RUNTIME_ACCESS/owner-access.json").write_text(
                "SYNTHETIC_OWNER_MUST_NEVER_BE_MOUNTED"
            )
            for admitted in [False, True]:
                spec["requires_database"] = admitted
                command = gate.build(
                    "codex",
                    Path(),
                    [str(interpreter), "-c", worker, str(admitted)],
                    False,
                    [old, third, new],
                    spec["task_id"],
                )
                index = command.index("--chdir")
                command[index:index] = [
                    "--ro-bind",
                    str(trusted / ".venv"),
                    str(trusted / ".venv"),
                    "--ro-bind",
                    str(native),
                    str(native),
                ]
                check = subprocess.run(
                    command, capture_output=True, text=True, check=False
                )
                rows.append(
                    {
                        "admitted": admitted,
                        "exit_code": check.returncode,
                        "stdout": check.stdout,
                        "stderr": check.stderr,
                    }
                )
                if check.returncode:
                    print(
                        json.dumps(
                            {"result": "FAIL", "cases": rows, "business_DB": "NOT_RUN"}
                        )
                    )
                    return 1
        finally:
            mp.undo()
    print(
        json.dumps(
            {
                "result": "PASS",
                "cases": rows,
                "main_or_author_control_modified": False,
                "business_DB": "NOT_RUN",
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
