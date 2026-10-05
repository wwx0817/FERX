#!/usr/bin/env python3
"""Trusted coordinator gate for registered P1 M0/M1 deliveries; never self-approve."""

import argparse
import fcntl
import hashlib
import json
import os
import platform
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    # Host python3 is not the project's locked dependency runtime. Re-enter
    # the installed runtime before importing the real manifest validator.
    runtime = Path(os.environ.get("FERX_RUNTIME_VENV", str(ROOT / ".venv")))
    interpreter = runtime / "bin/python"
    if not interpreter.is_file():
        raise SystemExit("WAITING_DEPENDENCY: trusted FERX Python runtime missing")
    if Path(sys.prefix).resolve() != runtime.resolve():
        os.execve(
            str(interpreter),
            [str(interpreter), str(Path(__file__).resolve()), *sys.argv[1:]],
            os.environ.copy(),
        )
    sys.path.insert(0, str(ROOT / "src"))

if __package__:
    from .check_contracts import validate_module_binding
    from .ferx_sandbox import (
        MODULE_DIRECTORIES,
        read_bound_evidence,
        registered_task,
        scope_contains,
        task_registry,
        task_revision,
        validate_database_admission,
        validate_prerequisites,
        verify_raw_logs,
    )
else:
    from check_contracts import validate_module_binding
    from ferx_sandbox import (
        MODULE_DIRECTORIES,
        read_bound_evidence,
        registered_task,
        scope_contains,
        task_registry,
        task_revision,
        validate_database_admission,
        validate_prerequisites,
        verify_raw_logs,
    )

CONTROL = ROOT / ".control"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_review(record, evidence, review, seat, current):
    keys = [
        "seat",
        "owner_epoch",
        "source_commit",
        "candidate_commit",
        "target_base_commit",
    ]
    if "task_id" in evidence:
        keys += [
            "task_id",
            "module",
            "milestone",
            "phase",
            "task_branch",
            "control_revision",
            "bundle_sha256",
        ]
    keys += [
        key
        for key in [
            "author_base_commit",
            "author_source_commit",
            "author_bundle_sha256",
            "author_record_sha256",
            "integrated_source_commit",
            "author_product_blobs_sha256",
        ]
        if key in evidence
    ]
    for key in keys:
        require(record.get(key) == evidence.get(key), f"T04 version mismatch: {key}")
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
        seat in review["implementation_participants"],
        "Missing implementation participant",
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
    if "task_id" in evidence:
        for key in keys:
            require(
                review.get(key) == evidence[key],
                "Independent review version mismatch: " + key,
            )
    if evidence.get("integrated_behavior_required"):
        reference = record.get("integrated_module_behavior_evidence")
        require(
            isinstance(reference, dict)
            and bool(reference.get("path"))
            and bool(reference.get("sha256")),
            "Missing bound integrated behavior evidence",
        )
        require(
            review.get("integrated_module_behavior_evidence") == reference,
            "Independent integrated behavior evidence mismatch",
        )
    require(
        review["decision"] == "APPROVED" and bool(review["evidence"]),
        "Independent review incomplete",
    )


def git(where, *args):
    return subprocess.run(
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
    ).stdout.strip()


def check(where):
    # Run the installed trusted common entry, not the delivered gate itself.
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/ferx-dev"), "check"],
        cwd=where,
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "FERX_CHECK_ROOT": str(where)},
    )
    return {
        "exit_code": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "platform": platform.system(),
        "architecture": platform.machine(),
    }


def delivery_task(record, task, policy):
    # Legacy M0 contracts remain reviewable; multi-task kickoff requires an
    # explicit registered task ID and branch. This is not a M1 fallback.
    if task_registry(task) is not None:
        require(bool(record.get("task_id")), "Delivery must name registered task")
        spec = registered_task(task, policy, record["task_id"], {"FROZEN"})
        for key in [
            "owner_epoch",
            "base_commit",
            "task_branch",
            "module",
            "milestone",
            "phase",
        ]:
            require(record.get(key) == spec[key], "Delivery task mismatch: " + key)
        validate_prerequisites(spec, CONTROL)
        return spec
    require(task["state"] == "FROZEN", "Freeze current writer before milestone review")
    require(record["owner_epoch"] == task["owner_epoch"], "Stale owner_epoch")
    require(
        record.get("milestone", "M0") == "M0", "M1 requires registered stage admission"
    )
    module = record["module"]
    require(module in task["modules"] and module in MODULE_DIRECTORIES, "Wrong module")
    return {
        "module": module,
        "milestone": "M0",
        "phase": "P1",
        "owner_epoch": task["owner_epoch"],
        "base_commit": record["base_commit"],
        "task_id": record.get("task_id"),
        "allowed_paths": [f"contracts/{module}", f"docs/modules/{module}"],
    }


def verify_scope(paths, spec):
    require(bool(paths), "Empty delivery")
    allowed = spec["allowed_paths"]
    require(
        all(any(scope_contains(path, item) for item in allowed) for path in paths),
        "Cross-scope change",
    )
    if spec["milestone"] == "M0" and spec["module"] != "COMMON":
        m = spec["module"]
        require(
            set(paths)
            <= {
                f"contracts/{m}/contract.json",
                f"contracts/{m}/contract.md",
                f"docs/modules/{m}/M0.md",
            },
            "M0 accepts only the three contract documents; no M1 code",
        )


def verify_contract(candidate, source, spec):
    module, milestone = spec["module"], spec["milestone"]
    if module == "COMMON":
        return  # Public bootstrap is not a thirteenth module contract.
    for path in [
        f"contracts/{module}/contract.json",
        f"contracts/{module}/contract.md",
        f"docs/modules/{module}/{milestone}.md",
    ]:
        git(candidate, "cat-file", "-e", source + ":" + path)
    contract = json.loads(
        git(candidate, "show", source + f":contracts/{module}/contract.json")
    )
    require(
        contract["module_id"] == module
        and contract["owner_epoch"] == spec["owner_epoch"],
        "Contract task identity mismatch",
    )
    require(
        contract.get("phase") == "P1" and contract.get("milestone", "M0") == milestone,
        "Contract phase/milestone mismatch",
    )
    require(contract["status"] == "DRAFT", "Author cannot self-approve contract")
    if spec["task_id"]:
        require(contract["task_id"] == spec["task_id"], "Wrong contract task")
    manifest_path = f"src/ferx/modules/{MODULE_DIRECTORIES[module]}/manifest.json"
    manifest = json.loads(git(candidate, "show", source + ":" + manifest_path))
    validate_module_binding(manifest, contract)


def verify_module_behavior(record, spec, control):
    if spec["milestone"] != "M1":
        return {"result": "NOT_APPLICABLE", "reason": "M0 is not business behavior"}
    proof = read_bound_evidence(control, record.get("module_behavior_evidence", {}))
    for key in ["task_id", "owner_epoch", "source_commit"]:
        require(
            proof.get(key) == record[key], "Module behavior evidence version mismatch"
        )
    require(proof.get("exit_code") == 0, "Module behavior checks failed/not run")
    require(
        proof.get("environment") == "DEV"
        and proof.get("platform") == "Linux"
        and proof.get("architecture") == "x86_64",
        "Module evidence needs Linux amd64 DEV",
    )
    cases = proof.get("cases", [])
    require(
        bool(cases) and len({c["case_id"] for c in cases}) == len(cases),
        "Missing/duplicate module behavior cases",
    )
    required = set(spec["required_behavior_cases"])
    require(
        required <= {c["case_id"] for c in cases if c["result"] == "PASS"},
        "Missing commander-fixed behavior cases",
    )
    require(
        all(c["result"] == "PASS" for c in cases if c.get("blocking", True)),
        "Blocking module case not passed",
    )
    require(
        any(
            c["result"] == "PASS" and c["kind"] in {"SUCCESS", "EXPECTED_UNAVAILABLE"}
            for c in cases
        ),
        "Missing runnable minimal module scenario",
    )
    require(
        any(c["result"] == "PASS" and c["kind"] == "DENIAL" for c in cases),
        "Missing module denial scenario",
    )
    verify_raw_logs(control, proof.get("raw_logs", []))
    validate_database_admission(spec, control)
    return proof


def verify_migrations(record, spec, control):
    declared = record.get("migrations", [])
    required = spec.get("required_migrations", [])
    require(
        isinstance(declared, list) and declared == required,
        "Declared migrations differ from approved task scope",
    )
    # Module authors do not get migration paths. The coordinator imports approved
    # migration changes separately; a module delivery still needs their evidence.
    if not declared:
        return {
            "result": "NOT_APPLICABLE",
            "reason": "No migration change in this delivery",
        }
    require(
        spec.get("requires_database") is True, "Migration without database admission"
    )
    plan = read_bound_evidence(control, record.get("migration_evidence", {}))
    require(
        plan.get("decision") == "APPROVED" and plan.get("task_id") == record["task_id"],
        "Migration plan not approved for task",
    )
    require(
        plan.get("source_commit") == record["source_commit"]
        and plan.get("migrations") == declared
        and plan.get("owner_epoch") == record["owner_epoch"]
        and plan.get("base_commit") == spec["base_commit"],
        "Migration versions do not match delivery",
    )
    require(
        len(plan.get("alembic_heads", [])) == 1
        and plan["alembic_heads"][0] == spec.get("approved_migration_head"),
        "Alembic must have one approved head",
    )
    for kind in ["empty_database", "previous_approved_upgrade"]:
        proof = read_bound_evidence(control, plan.get(kind, {}))
        require(
            proof.get("result") == "PASS"
            and proof.get("business_constraints") == "PASS"
            and proof.get("source_commit") == record["source_commit"]
            and proof.get("engine") == "PostgreSQL17"
            and proof.get("alembic_head") == plan["alembic_heads"][0]
            and proof.get("environment") == "DEV"
            and proof.get("platform") == "Linux"
            and proof.get("raw_logs"),
            "Missing real migration/constraint proof: " + kind,
        )
        verify_raw_logs(control, proof["raw_logs"])
    validate_database_admission(spec, control)
    return plan


def controlled_path(value, parent):
    path = Path(value).resolve()
    require(
        path.is_relative_to(parent.resolve()) and path.is_file(),
        "Wrong evidence/record location",
    )
    return path


def author_product_paths(paths, spec):
    required = set(paths)
    module = spec["module"]
    if module != "COMMON":
        required.update(
            [
                f"contracts/{module}/contract.json",
                f"contracts/{module}/contract.md",
                f"docs/modules/{module}/{spec['milestone']}.md",
            ]
        )
        if spec["milestone"] == "M1":
            required.add(f"src/ferx/modules/{MODULE_DIRECTORIES[module]}/manifest.json")
    return sorted(required)


def product_blobs(candidate, source, paths):
    blobs = {}
    for path in paths:
        entry = git(candidate, "ls-tree", source, "--", path)
        if not entry:
            blobs[path] = None
        else:
            fields = entry.split(maxsplit=3)
            require(
                fields[0] in {"100644", "100755"} and fields[1] == "blob",
                "Invalid author product object",
            )
            blobs[path] = {"mode": fields[0], "object_id": fields[2]}
    return blobs


def verify_preserved_blobs(candidate, author_source, integrated_source, paths):
    author = product_blobs(candidate, author_source, paths)
    require(
        author == product_blobs(candidate, integrated_source, paths),
        "Forward integration changed author product bytes/modes",
    )
    return author


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "apply"])
    parser.add_argument(
        "record", help="prepare: delivery JSON; apply: coordinator-controlled T04 JSON"
    )
    parser.add_argument(
        "--target-base",
        help="Commander explicit current main SHA for forward prepare; never rewrite author T03",
    )
    args = parser.parse_args()
    path = Path(args.record).resolve()
    record = json.loads(path.read_text())
    require(
        record["seat"] in {"codex", "antigravity", "grok-build", "claude"},
        "Unknown seat",
    )
    # Both locks apply to prepare and apply. Task-level freeze is an admission
    # state under the seat's writer lock; never bypass an active sibling command.
    with (
        open(CONTROL / "locks/merge", "a") as lock,
        open(CONTROL / "locks" / record["seat"], "a") as writerlock,
    ):
        fcntl.flock(writerlock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = json.loads(path.read_text())
        seat = record["seat"]
        task = json.loads((CONTROL / "tasks" / f"{seat}.json").read_text())
        policy = json.loads((CONTROL / "policies" / f"{seat}.json").read_text())
        spec = delivery_task(record, task, policy)
        require(
            platform.system() == "Linux" and platform.machine() == "x86_64",
            "Gate needs actual Linux amd64",
        )
        require(
            git(ROOT, "branch", "--show-current") == "main",
            "Coordinator target must be main",
        )
        require(
            not git(ROOT, "status", "--porcelain"), "Coordinator main must be clean"
        )
        current = git(ROOT, "rev-parse", "HEAD")
        if args.action == "prepare":
            controlled_path(path, CONTROL / "seats" / seat / "output")
            author_base = record["base_commit"]
            require(
                record.get("author_base_commit", author_base) == author_base,
                "Author base alias mismatch",
            )
            require(
                record.get("author_source_commit", record["source_commit"])
                == record["source_commit"],
                "Author source alias mismatch",
            )
            if args.target_base is not None:
                require(args.target_base == current, "Explicit target main changed")
            if author_base != current:
                require(
                    args.target_base == current,
                    "Forward integration needs explicit --target-base; preserve original T03",
                )
            git(ROOT, "merge-base", "--is-ancestor", author_base, current)
            bundle = controlled_path(
                record["bundle"], CONTROL / "seats" / seat / "output"
            )
            digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
            require(record.get("bundle_sha256") == digest, "Bundle checksum mismatch")
            git(ROOT, "bundle", "verify", str(bundle))
            heads = [
                line.split(maxsplit=1)
                for line in git(ROOT, "bundle", "list-heads", str(bundle)).splitlines()
            ]
            if "task_branch" in spec:
                require(
                    [record["source_commit"], "refs/heads/" + spec["task_branch"]]
                    in heads,
                    "Bundle task branch/head mismatch",
                )
            name = f"P1-{spec['module']}-{spec['milestone']}-" + uuid.uuid4().hex[:8]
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
            git(candidate, "merge-base", "--is-ancestor", author_base, source)
            paths = git(
                candidate, "diff", "--name-only", "-z", author_base, source
            ).split("\0")
            paths = [path for path in paths if path]
            verify_scope(paths, spec)
            entries = git(
                candidate, "ls-tree", "-r", source, *spec["allowed_paths"]
            ).splitlines()
            require(
                all(line.split()[0] in {"100644", "100755"} for line in entries),
                "No symlink or submodule delivery",
            )
            verify_contract(candidate, source, spec)
            behavior = verify_module_behavior(record, spec, CONTROL)
            migration = verify_migrations(record, spec, CONTROL)
            git(
                candidate,
                "merge",
                "--no-ff",
                source,
                "-m",
                f"Candidate {spec['module']} {spec['milestone']}; review required",
            )
            sha = git(candidate, "rev-parse", "HEAD")
            product_paths = author_product_paths(paths, spec)
            author_blobs = verify_preserved_blobs(candidate, source, sha, product_paths)
            integrated_paths = [
                p
                for p in git(
                    candidate, "diff", "--name-only", "-z", current, sha
                ).split("\0")
                if p
            ]
            require(
                set(integrated_paths) <= set(paths),
                "Integration changed paths outside author delta",
            )
            if integrated_paths:
                verify_scope(integrated_paths, spec)
            verify_contract(candidate, sha, spec)
            integrated_behavior_required = spec["milestone"] == "M1" and git(
                candidate, "rev-parse", source + "^{tree}"
            ) != git(candidate, "rev-parse", sha + "^{tree}")
            # Preserve exact author record and bundle in commander-controlled
            # evidence. Original author artifacts are never rewritten.
            record_bytes = path.read_bytes()
            record_destination = CONTROL / "evidence" / f"author-{name}.T03.json"
            record_destination.write_bytes(record_bytes)
            bundle_destination = CONTROL / "evidence" / f"author-{name}.bundle"
            bundle_destination.write_bytes(bundle.read_bytes())
            result = check(candidate)
            output = {
                **record,
                "author_base_commit": author_base,
                "author_source_commit": source,
                "author_bundle_sha256": digest,
                "author_record_sha256": hashlib.sha256(record_bytes).hexdigest(),
                "author_delivery_record": {
                    "path": str(record_destination.relative_to(CONTROL)),
                    "sha256": hashlib.sha256(record_bytes).hexdigest(),
                },
                "author_bundle_evidence": {
                    "path": str(bundle_destination.relative_to(CONTROL)),
                    "sha256": digest,
                },
                "author_product_blobs": author_blobs,
                "author_product_blobs_sha256": hashlib.sha256(
                    json.dumps(author_blobs, sort_keys=True).encode()
                ).hexdigest(),
                "integrated_source_commit": sha,
                "integrated_changed_paths": integrated_paths,
                "integrated_behavior_required": integrated_behavior_required,
                "integration_behavior_check": {
                    "result": "NOT_RUN"
                    if integrated_behavior_required
                    else "NOT_APPLICABLE",
                    "reason": "M1 composite tree changed; T04 needs bound integrated behavior proof"
                    if integrated_behavior_required
                    else "M0 or unchanged complete author tree",
                },
                "candidate_path": str(candidate),
                "candidate_commit": sha,
                "target_base_commit": current,
                "changed_paths": paths,
                "control_revision": task_revision(spec),
                "task_snapshot": spec,
                "module_behavior_check": behavior,
                "migration_check": migration,
                "linux_candidate_check": result,
                "decision": "WAITING_DEPENDENCY"
                if result["exit_code"] == 0
                else "CHANGES_REQUIRED",
            }
            destination = CONTROL / "evidence" / f"{name}.json"
            destination.write_text(
                json.dumps(output, ensure_ascii=False, indent=2) + "\n"
            )
            print(destination)
            sys.exit(0 if result["exit_code"] == 0 else 1)
        require(args.target_base is None, "--target-base is prepare-only")
        controlled_path(path, CONTROL / "reviews")
        evidence_path = controlled_path(
            record["candidate_evidence"], CONTROL / "evidence"
        )
        evidence = json.loads(evidence_path.read_text())
        if "task_snapshot" in evidence:
            require(
                task_revision(spec) == evidence["control_revision"],
                "Task/control revision changed; prepare again",
            )
        review_path = controlled_path(
            record["independent_review_evidence"], CONTROL / "reviews"
        )
        review = json.loads(review_path.read_text())
        verify_review(record, evidence, review, seat, current)
        require(
            evidence["linux_candidate_check"].get("platform") == "Linux"
            and evidence["linux_candidate_check"].get("architecture") == "x86_64",
            "Linux amd64 candidate required",
        )
        # Re-read referenced evidence under locks; intake edits cannot reuse approval.
        verify_module_behavior(evidence, spec, CONTROL)
        verify_migrations(evidence, spec, CONTROL)
        candidate = Path(evidence["candidate_path"]).resolve()
        require(
            candidate.is_relative_to((CONTROL / "candidates").resolve()),
            "Milestone gate rejected",
        )
        require(
            git(candidate, "rev-parse", "HEAD") == evidence["candidate_commit"],
            "Milestone gate rejected",
        )
        require(not git(candidate, "status", "--porcelain"), "Milestone gate rejected")
        author_base = evidence.get("author_base_commit", evidence["base_commit"])
        author_source = evidence.get("author_source_commit", evidence["source_commit"])
        integrated_source = evidence.get(
            "integrated_source_commit", evidence["candidate_commit"]
        )
        require(
            author_base == spec["base_commit"]
            and author_source == evidence["source_commit"],
            "Author provenance changed",
        )
        require(
            integrated_source == evidence["candidate_commit"],
            "Integrated candidate mismatch",
        )
        git(candidate, "merge-base", "--is-ancestor", author_base, author_source)
        git(candidate, "merge-base", "--is-ancestor", author_source, integrated_source)
        git(candidate, "merge-base", "--is-ancestor", current, integrated_source)
        paths = [
            p
            for p in git(
                candidate, "diff", "--name-only", "-z", author_base, author_source
            ).split("\0")
            if p
        ]
        verify_scope(paths, spec)
        blobs = verify_preserved_blobs(
            candidate,
            author_source,
            integrated_source,
            author_product_paths(paths, spec),
        )
        if "author_delivery_record" in evidence:
            original = read_bound_evidence(CONTROL, evidence["author_delivery_record"])
            require(
                original["base_commit"] == author_base
                and original["source_commit"] == author_source
                and original["bundle_sha256"] == evidence["bundle_sha256"],
                "Preserved author record mismatch",
            )
            ref = evidence["author_bundle_evidence"]
            saved_bundle = controlled_path(CONTROL / ref["path"], CONTROL / "evidence")
            require(
                hashlib.sha256(saved_bundle.read_bytes()).hexdigest()
                == ref["sha256"]
                == evidence["author_bundle_sha256"],
                "Preserved author bundle changed",
            )
            require(
                blobs == evidence["author_product_blobs"],
                "Preserved author blob map mismatch",
            )
        verify_contract(candidate, integrated_source, spec)
        needs_integrated = spec["milestone"] == "M1" and git(
            candidate, "rev-parse", author_source + "^{tree}"
        ) != git(candidate, "rev-parse", integrated_source + "^{tree}")
        require(
            evidence.get("integrated_behavior_required", False) == needs_integrated,
            "Integration behavior requirement changed",
        )
        integrated_behavior = {"result": "NOT_APPLICABLE"}
        if needs_integrated:
            proof_record = {
                **evidence,
                "source_commit": integrated_source,
                "module_behavior_evidence": record.get(
                    "integrated_module_behavior_evidence", {}
                ),
            }
            integrated_behavior = verify_module_behavior(proof_record, spec, CONTROL)
        precheck = check(candidate)
        (CONTROL / "evidence" / f"preapply-{uuid.uuid4().hex}.json").write_text(
            json.dumps(
                {"candidate_commit": evidence["candidate_commit"], "check": precheck},
                indent=2,
            )
            + "\n"
        )
        require(precheck["exit_code"] == 0, "Candidate no longer passes")
        git(ROOT, "fetch", str(candidate), evidence["candidate_commit"])
        git(ROOT, "merge", "--ff-only", "FETCH_HEAD")
        postcheck = check(ROOT)
        actual = git(ROOT, "rev-parse", "HEAD")
        outcome = {
            **record,
            "actual_main_commit": actual,
            "integrated_module_behavior_check": integrated_behavior,
            "main_check": postcheck,
            "decision": "APPROVED"
            if postcheck["exit_code"] == 0
            else "CHANGES_REQUIRED",
        }
        (CONTROL / "evidence" / f"main-{actual}.json").write_text(
            json.dumps(outcome, ensure_ascii=False, indent=2) + "\n"
        )
        if postcheck["exit_code"]:
            sys.exit(
                "Main check failed. Preserve state; no automatic reset or next milestone."
            )
        print(f"Reviewed milestone merged and Linux main rechecked: {actual}")


def entry():
    try:
        main()
    except (
        ValueError,
        KeyError,
        subprocess.CalledProcessError,
        BlockingIOError,
    ) as error:
        report = {
            "result": "FAIL",
            "reason": str(error),
            "action": sys.argv[1:2],
            "stdout": getattr(error, "stdout", None),
            "stderr": getattr(error, "stderr", None),
        }
        destination = CONTROL / "evidence" / f"rejected-{uuid.uuid4().hex}.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(destination, file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    entry()
