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


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_review(record, evidence, review, seat, current):
    for key in [
        "seat",
        "owner_epoch",
        "source_commit",
        "candidate_commit",
        "target_base_commit",
    ]:
        require(record[key] == evidence[key], f"T04 version mismatch: {key}")
    require(
        evidence["target_base_commit"] == current,
        "Main changed; prepare a new candidate",
    )
    require(evidence["linux_candidate_check"]["exit_code"] == 0, "Candidate failed")
    require(
        record["decision"] == "APPROVED" and record["commander"] == "codex",
        "Missing commander decision",
    )
    reviewer = record["independent_reviewer"]
    require(
        reviewer != seat and review["reviewer"] == reviewer, "Review is not independent"
    )
    require(
        reviewer not in review["implementation_participants"],
        "Reviewer participated in implementation",
    )
    require(
        review["source_commit"] == evidence["source_commit"],
        "Review source SHA mismatch",
    )
    require(
        review["candidate_commit"] == evidence["candidate_commit"],
        "Review candidate SHA mismatch",
    )
    require(
        review["decision"] == "APPROVED" and bool(review["evidence"]),
        "Independent review incomplete",
    )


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
    record = json.loads(Path(args.record).resolve().read_text())
    require(
        record["seat"] in {"codex", "antigravity", "grok-build", "claude"},
        "Unknown seat",
    )
    with (
        open(CONTROL / "locks/merge", "a") as lock,
        open(CONTROL / "locks" / record["seat"], "a") as writerlock,
    ):
        fcntl.flock(writerlock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = json.loads(Path(args.record).resolve().read_text())
        seat = record["seat"]
        task = json.loads((CONTROL / "tasks" / f"{seat}.json").read_text())
        policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
        require(
            task["state"] == "FROZEN", "Freeze current writer before milestone review"
        )
        require(record["owner_epoch"] == task["owner_epoch"], "Stale owner_epoch")
        require(not git(ROOT, "status", "--porcelain"), "Commander main must be clean")
        current = git(ROOT, "rev-parse", "HEAD")
        if args.action == "prepare":
            require(
                record["base_commit"] == current,
                "Rebase or integrate stale base under commander review",
            )
            module = record["module"]
            require(module in task["modules"], "Wrong module")
            bundle = Path(record["bundle"]).resolve()
            require(
                bundle.is_relative_to(CONTROL / "seats" / seat / "output"),
                "Wrong delivery location",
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
            git(candidate, "config", "user.name", "FERX Integration")
            git(candidate, "config", "user.email", "integration@ferx-local.invalid")
            git(candidate, "fetch", str(bundle), record["source_commit"])
            source = git(candidate, "rev-parse", "FETCH_HEAD")
            require(source == record["source_commit"], "Unexpected delivery SHA")
            paths = git(candidate, "diff", "--name-only", current, source).splitlines()
            allow = [f"contracts/{module}/", f"docs/modules/{module}/"]
            require(
                paths and all(any(x.startswith(p) for p in allow) for x in paths),
                "Cross-scope change",
            )
            require(
                all(p[:-1] in policy["write_paths"] for p in allow), "Policy mismatch"
            )
            entries = git(
                candidate, "ls-tree", "-r", source, *[p[:-1] for p in allow]
            ).splitlines()
            require(
                all(x.split()[0] in {"100644", "100755"} for x in entries),
                "No symlink or submodule delivery",
            )
            for required_path in [
                f"contracts/{module}/contract.md",
                f"contracts/{module}/contract.json",
                f"docs/modules/{module}/M0.md",
            ]:
                git(candidate, "cat-file", "-e", source + ":" + required_path)
            contract = json.loads(
                git(candidate, "show", source + f":contracts/{module}/contract.json")
            )
            require(
                contract["module_id"] == module
                and contract["owner_epoch"] == task["owner_epoch"],
                "Contract task identity mismatch",
            )
            require(
                contract["task_id"] in task["task_ids"]
                and contract["status"] == "DRAFT",
                "Wrong task or self-approved contract",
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
        decision_path = Path(args.record).resolve()
        require(
            decision_path.is_relative_to(CONTROL / "reviews"),
            "T04 must be commander controlled",
        )
        evidence_path = Path(record["candidate_evidence"]).resolve()
        require(
            evidence_path.is_relative_to(CONTROL / "evidence"),
            "Wrong candidate evidence location",
        )
        evidence = json.loads(evidence_path.read_text())
        review_path = Path(record["independent_review_evidence"]).resolve()
        require(
            review_path.is_relative_to(CONTROL / "reviews"),
            "Wrong independent review location",
        )
        review = json.loads(review_path.read_text())
        verify_review(record, evidence, review, seat, current)
        candidate = Path(evidence["candidate_path"])
        require(
            candidate.is_relative_to(CONTROL / "candidates"), "Milestone gate rejected"
        )
        require(
            git(candidate, "rev-parse", "HEAD") == evidence["candidate_commit"],
            "Milestone gate rejected",
        )
        require(not git(candidate, "status", "--porcelain"), "Milestone gate rejected")
        precheck = check(candidate)
        require(precheck["exit_code"] == 0, "Candidate no longer passes")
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
