#!/usr/bin/env python3
"""Commander-only serial candidate/main checks; approvals remain independent evidence."""

import argparse
import fcntl
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / ".control"


def git(where, *args):
    result = subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.file.allow=always",
            "-C",
            str(where),
            *args,
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def check(where):
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/ferx-dev"), "check"],
        cwd=where,
        text=True,
        capture_output=True,
        env={**os.environ, "FERX_CHECK_ROOT": str(where)},
        check=False,
    )
    return {
        "exit_code": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "apply"])
    parser.add_argument(
        "record", help="prepare: delivery JSON; apply: commander-controlled T04 JSON"
    )
    args = parser.parse_args()
    with open(CONTROL / "locks/merge", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = json.loads(Path(args.record).resolve().read_text())
        seat = record["seat"]
        task = json.loads((CONTROL / "tasks" / f"{seat}.json").read_text())
        policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
        assert task["state"] == "FROZEN", (
            "Freeze current writer before milestone review"
        )
        assert record["owner_epoch"] == task["owner_epoch"], "Stale owner_epoch"
        assert not git(ROOT, "status", "--porcelain"), "Commander main must be clean"
        current = git(ROOT, "rev-parse", "HEAD")
        if args.action == "prepare":
            assert record["base_commit"] == current, (
                "Rebase or integrate stale base under commander review"
            )
            module = record["module"]
            assert module in task["modules"], "Wrong module"
            bundle = Path(record["bundle"]).resolve()
            assert bundle.is_relative_to(CONTROL / "seats" / seat / "output"), (
                "Wrong delivery location"
            )
            git(ROOT, "bundle", "verify", str(bundle))
            name = f"P1-{module}-M0-" + uuid.uuid4().hex[:8]
            candidate = CONTROL / "candidates" / name
            candidate.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--no-hardlinks",
                    "--no-checkout",
                    str(ROOT),
                    str(candidate),
                ],
                check=True,
                capture_output=True,
            )
            git(candidate, "checkout", "-b", name, current)
            git(candidate, "fetch", str(bundle), record["source_commit"])
            source = git(candidate, "rev-parse", "FETCH_HEAD")
            assert source == record["source_commit"], "Unexpected delivery SHA"
            paths = git(candidate, "diff", "--name-only", current, source).splitlines()
            allow = [f"contracts/{module}/", f"docs/modules/{module}/"]
            assert paths and all(any(x.startswith(p) for p in allow) for x in paths), (
                "Cross-scope change"
            )
            assert all(p[:-1] in policy["write_paths"] for p in allow), (
                "Policy mismatch"
            )
            # Symlink/submodule outputs may escape a simple prefix permission check.
            entries = git(
                candidate, "ls-tree", "-r", source, *[p[:-1] for p in allow]
            ).splitlines()
            assert all(x.split()[0] in {"100644", "100755"} for x in entries), (
                "No symlink or submodule delivery"
            )
            git(
                candidate,
                "merge",
                "--no-ff",
                source,
                "-m",
                f"Candidate {module} M0; review required",
            )
            sha = git(candidate, "rev-parse", "HEAD")
            result = check(candidate)
            output = {
                **record,
                "candidate_path": str(candidate),
                "candidate_commit": sha,
                "target_base_commit": current,
                "changed_paths": paths,
                "linux_candidate_check": result,
                "decision": "WAITING_DEPENDENCY",
            }
            destination = CONTROL / "evidence" / f"{name}.json"
            destination.write_text(
                json.dumps(output, ensure_ascii=False, indent=2) + "\n"
            )
            print(destination)
            sys.exit(0 if result["exit_code"] == 0 else 1)
        # T04 lives outside worker mounts and is checked against original candidate evidence.
        decision_path = Path(args.record).resolve()
        assert decision_path.is_relative_to(CONTROL / "reviews"), (
            "T04 must be commander controlled"
        )
        evidence = json.loads(Path(record["candidate_evidence"]).read_text())
        for key in [
            "seat",
            "owner_epoch",
            "source_commit",
            "candidate_commit",
            "target_base_commit",
        ]:
            assert record[key] == evidence[key], f"T04 version mismatch: {key}"
        assert evidence["target_base_commit"] == current, (
            "Main changed; prepare a new candidate"
        )
        assert evidence["linux_candidate_check"]["exit_code"] == 0
        assert (
            record["decision"] == "APPROVED" and record["independent_reviewer"] != seat
        )
        assert record["independent_review_evidence"] and record["commander"] == "codex"
        candidate = Path(evidence["candidate_path"])
        assert candidate.is_relative_to(CONTROL / "candidates")
        assert git(candidate, "rev-parse", "HEAD") == evidence["candidate_commit"]
        assert not git(candidate, "status", "--porcelain")
        # Recheck the reviewed candidate before touching main.
        precheck = check(candidate)
        assert precheck["exit_code"] == 0, "Candidate no longer passes"
        git(ROOT, "fetch", str(candidate), evidence["candidate_commit"])
        git(ROOT, "merge", "--ff-only", "FETCH_HEAD")
        postcheck = check(ROOT)
        actual = git(ROOT, "rev-parse", "HEAD")
        outcome = {
            **record,
            "actual_main_commit": actual,
            "main_check": postcheck,
            "decision": "APPROVED"
            if postcheck["exit_code"] == 0
            else "CHANGES_REQUIRED",
        }
        (CONTROL / "evidence" / f"main-{actual}.json").write_text(
            json.dumps(outcome, ensure_ascii=False, indent=2)
        )
        if postcheck["exit_code"]:
            sys.exit(
                "Main check failed. Preserve state; no automatic reset or next milestone."
            )
        print(f"Reviewed milestone merged and Linux main rechecked: {actual}")


if __name__ == "__main__":
    main()
