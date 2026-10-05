"""Real temporary Git bundles/candidates/main; quality checks are explicit fixtures."""

import hashlib
import json
import subprocess
import sys

import pytest

from scripts import ferx_merge as gate


def git(root, *args):
    return gate.git(root, *args)


def bound(control, area, name, value, digest_key="sha256"):
    path = control / area / name
    path.write_text(json.dumps(value, sort_keys=True))
    return {
        "path": f"{area}/{name}",
        digest_key: hashlib.sha256(path.read_bytes()).hexdigest(),
    }


@pytest.fixture(params=["M0", "M1", "COMMON"])
def delivery(tmp_path, monkeypatch, request):
    module = "COMMON" if request.param == "COMMON" else "G"
    milestone = "M0" if module == "COMMON" else request.param
    root = tmp_path / "main"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "FERX gate fixture")
    git(root, "config", "user.email", "tests@ferx-local.invalid")
    (root / ".gitignore").write_text(".control/\n")
    (root / "README.md").write_text("baseline\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "baseline")
    base = git(root, "rev-parse", "HEAD")
    control = root / ".control"
    for name in [
        "locks",
        "tasks",
        "policies",
        "evidence",
        "reviews",
        "seats/codex/output",
    ]:
        (control / name).mkdir(parents=True)
    task_id = f"P1-{module}-{milestone}-01"
    spec = {
        "task_id": task_id,
        "phase": "P1",
        "module": module,
        "milestone": milestone,
        "owner_seat": "codex",
        "owner_epoch": 2,
        "state": "FROZEN",
        "base_commit": base,
        "task_branch": f"codex/{module.lower()}-{milestone.lower()}",
        "allowed_paths": ["contracts/G", "docs/modules/G"],
    }
    if module == "COMMON":
        spec["allowed_paths"] = ["deploy"]
    if milestone == "M1":
        spec.update(
            m1_gate_ready=True,
            requires_database=False,
            required_behavior_cases=["success", "deny"],
            allowed_paths=spec["allowed_paths"]
            + ["src/ferx/modules/configuration", "tests/modules/configuration"],
            prerequisite_approvals={},
        )
        for key, module in [("G0", "COMMON"), ("P1-G-M0", "G")]:
            independent = {
                "reviewer": "grok-build",
                "implementation_participants": ["codex"],
                "decision": "APPROVED",
                "source_commit": base,
                "candidate_commit": base,
                "evidence": ["fixture-only"],
            }
            review_ref = bound(control, "reviews", key + "-review.json", independent)
            t04 = {
                "module": module,
                "milestone": "M0",
                "seat": "codex",
                "commander": "codex",
                "decision": "APPROVED",
                "source_commit": base,
                "candidate_commit": base,
                "actual_main_commit": base,
                "main_check": {"exit_code": 0},
                "independent_reviewer": "grok-build",
            }
            spec["prerequisite_approvals"][key] = {
                **bound(control, "reviews", key + ".json", t04, "record_sha256"),
                "decision": "APPROVED",
                "source_commit": base,
                "independent_review": review_ref,
            }
    task = {"state": "READY", "owner_epoch": 2, "task_records": {task_id: spec}}
    policy = {"seat": "codex", "owner_epoch": 2, "write_paths": spec["allowed_paths"]}
    (control / "tasks/codex.json").write_text(json.dumps(task))
    (control / "policies/codex.json").write_text(json.dumps(policy))
    author = tmp_path / "author"
    subprocess.run(
        ["git", "clone", str(root), str(author)], check=True, capture_output=True
    )
    git(author, "config", "user.name", "FERX author fixture")
    git(author, "config", "user.email", "tests@ferx-local.invalid")
    git(author, "checkout", "-b", spec["task_branch"])
    if module == "COMMON":
        (author / "deploy").mkdir()
        (author / "deploy/非ASCII路径.md").write_text("fixture public document\n")
    else:
        for name in ["contracts/G", "docs/modules/G"]:
            (author / name).mkdir(parents=True)
        contract = {
            "phase": "P1",
            "module_id": "G",
            "owner_epoch": 2,
            "status": "DRAFT",
            "task_id": task_id,
            "milestone": milestone,
            "contract_version": "fixture-0.1",
            "capabilities": [{"state": "CONTRACT_ONLY"}],
        }
        (author / "contracts/G/contract.json").write_text(json.dumps(contract))
        (author / "contracts/G/contract.md").write_text("fixture contract\n")
        (author / f"docs/modules/G/{milestone}.md").write_text("fixture milestone\n")
        if milestone == "M1":
            (author / "src/ferx/modules/configuration").mkdir(parents=True)
            (author / "src/ferx/modules/configuration/manifest.json").write_text(
                json.dumps(
                    {
                        "module_id": "G",
                        "contract_version": "fixture-0.1",
                        "capability_state": "CONTRACT_ONLY",
                        "enabled": False,
                    }
                )
            )
    git(author, "add", ".")
    git(author, "commit", "-m", "fixture delivery")
    source = git(author, "rev-parse", "HEAD")
    bundle = control / "seats/codex/output/delivery.bundle"
    git(author, "bundle", "create", str(bundle), base + ".." + spec["task_branch"])
    record = {
        "seat": "codex",
        "owner_epoch": 2,
        "module": module,
        "milestone": milestone,
        "phase": "P1",
        "task_id": task_id,
        "base_commit": base,
        "task_branch": spec["task_branch"],
        "source_commit": source,
        "bundle": str(bundle),
        "bundle_sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
        "migrations": [],
    }
    if milestone == "M1":
        log = control / "evidence/module.log"
        log.write_text("FIXTURE METADATA: no business runtime executed\n")
        proof = {
            "task_id": task_id,
            "owner_epoch": 2,
            "source_commit": source,
            "exit_code": 0,
            "environment": "DEV",
            "platform": "Linux",
            "architecture": "x86_64",
            "cases": [
                {
                    "case_id": "success",
                    "kind": "EXPECTED_UNAVAILABLE",
                    "result": "PASS",
                },
                {"case_id": "deny", "kind": "DENIAL", "result": "PASS"},
            ],
            "raw_logs": [
                {
                    "path": "evidence/module.log",
                    "sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
                }
            ],
        }
        record["module_behavior_evidence"] = bound(
            control, "evidence", "module.json", proof
        )
    path = control / "seats/codex/output/T03.json"
    path.write_text(json.dumps(record))
    monkeypatch.setattr(gate, "ROOT", root)
    monkeypatch.setattr(gate, "CONTROL", control)
    monkeypatch.setattr(
        gate,
        "check",
        lambda where: {
            "exit_code": 0,
            "stdout": "quality-check fixture",
            "stderr": "",
            "platform": "Linux",
            "architecture": "x86_64",
        },
    )
    return root, control, author, task, spec, record, path


def prepare(delivery, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ferx_merge.py", "prepare", str(delivery[-1])])
    with pytest.raises(SystemExit) as result:
        gate.main()
    evidence_path = next(
        delivery[1].joinpath("evidence").glob(f"P1-{delivery[4]['module']}-*.json")
    )
    return result.value.code, evidence_path, json.loads(evidence_path.read_text())


def approval(delivery, evidence_path, evidence):
    control = delivery[1]
    independent = {
        **evidence,
        "reviewer": "grok-build",
        "implementation_participants": ["codex"],
        "decision": "APPROVED",
        "evidence": ["fixture-only independent review"],
    }
    review_path = control / "reviews/independent.json"
    review_path.write_text(json.dumps(independent))
    t04 = {
        **evidence,
        "decision": "APPROVED",
        "commander": "codex",
        "independent_reviewer": "grok-build",
        "independent_review_evidence": str(review_path),
        "candidate_evidence": str(evidence_path),
    }
    path = control / "reviews/T04.json"
    path.write_text(json.dumps(t04))
    return path


def test_bundle_candidate_independent_apply_actual_main(delivery, monkeypatch):
    code, path, evidence = prepare(delivery, monkeypatch)
    assert code == 0
    assert git(delivery[0], "rev-parse", "HEAD") == delivery[4]["base_commit"]
    assert evidence["migration_check"]["result"] == "NOT_APPLICABLE"
    t04 = approval(delivery, path, evidence)
    monkeypatch.setattr(sys, "argv", ["gate", "apply", str(t04)])
    gate.main()
    assert git(delivery[0], "rev-parse", "HEAD") == evidence["candidate_commit"]
    actual = json.loads(
        next(delivery[1].joinpath("evidence").glob("main-*.json")).read_text()
    )
    assert actual["main_check"]["exit_code"] == 0


@pytest.mark.parametrize(
    "fault", ["old_epoch", "wrong_branch", "bad_bundle", "cross_scope", "fake_m0"]
)
def test_prepare_rejects_delivery_fault_preserves_main(delivery, monkeypatch, fault):
    root, control, author, _, spec, record, path = delivery
    if fault == "old_epoch":
        record["owner_epoch"] = 1
    elif fault == "wrong_branch":
        record["task_branch"] = "codex/other"
    elif fault == "bad_bundle":
        record["bundle_sha256"] = "0" * 64
    else:
        name = (
            "src/ferx/shared/escape.py"
            if fault == "cross_scope"
            else "contracts/G/runtime.py"
        )
        (author / name).parent.mkdir(parents=True, exist_ok=True)
        (author / name).write_text("# out of scope\n")
        git(author, "add", ".")
        git(author, "commit", "-m", "invalid scope")
        record["source_commit"] = git(author, "rev-parse", "HEAD")
        git(
            author,
            "bundle",
            "create",
            record["bundle"],
            spec["base_commit"] + ".." + spec["task_branch"],
        )
        record["bundle_sha256"] = hashlib.sha256(
            (control / "seats/codex/output/delivery.bundle").read_bytes()
        ).hexdigest()
        if fault == "fake_m0" and spec["milestone"] == "M1":
            # Wrong stage in record cannot be rewritten into an admitted M0.
            record["milestone"] = "M0"
    path.write_text(json.dumps(record))
    monkeypatch.setattr(sys, "argv", ["gate", "prepare", str(path)])
    with pytest.raises(SystemExit, match="1"):
        gate.entry()
    assert git(root, "rev-parse", "HEAD") == spec["base_commit"]
    assert list((control / "evidence").glob("rejected-*.json"))
    assert path.exists() and (control / "seats/codex/output/delivery.bundle").exists()


def test_failed_candidate_saved_without_main_write(delivery, monkeypatch):
    monkeypatch.setattr(
        gate,
        "check",
        lambda where: {
            "exit_code": 7,
            "stdout": "failed fixture check",
            "stderr": "FAIL",
            "platform": "Linux",
            "architecture": "x86_64",
        },
    )
    code, path, evidence = prepare(delivery, monkeypatch)
    assert code == 1 and evidence["decision"] == "CHANGES_REQUIRED"
    assert evidence["linux_candidate_check"]["exit_code"] == 7
    assert path.exists()
    assert git(delivery[0], "rev-parse", "HEAD") == delivery[4]["base_commit"]


@pytest.mark.parametrize(
    "fault",
    [
        "main_drift",
        "control_revision",
        "self_review",
        "missing_review",
        "review_version",
    ],
)
def test_apply_rejects_stale_or_non_independent_approval(delivery, monkeypatch, fault):
    root, control, _, task, spec, _, _ = delivery
    _, path, evidence = prepare(delivery, monkeypatch)
    t04 = approval(delivery, path, evidence)
    if fault == "main_drift":
        (root / "README.md").write_text("changed main\n")
        git(root, "add", ".")
        git(root, "commit", "-m", "other reviewed work fixture")
    elif fault == "control_revision":
        spec["stop_conditions"] = ["changed policy"]
        (control / "tasks/codex.json").write_text(json.dumps(task))
    elif fault == "missing_review":
        (control / "reviews/independent.json").unlink()
    else:
        review = json.loads((control / "reviews/independent.json").read_text())
        if fault == "self_review":
            review["implementation_participants"].append("grok-build")
        else:
            review["owner_epoch"] = 1
        (control / "reviews/independent.json").write_text(json.dumps(review))
    before = git(root, "rev-parse", "HEAD")
    monkeypatch.setattr(sys, "argv", ["gate", "apply", str(t04)])
    with pytest.raises(ValueError):
        gate.main()
    assert git(root, "rev-parse", "HEAD") == before


def test_actual_main_failure_is_preserved_without_reset(delivery, monkeypatch):
    _, path, evidence = prepare(delivery, monkeypatch)
    t04 = approval(delivery, path, evidence)
    monkeypatch.setattr(
        gate,
        "check",
        lambda where: {
            "exit_code": 9 if where == delivery[0] else 0,
            "stdout": "fixture result",
            "stderr": "",
        },
    )
    monkeypatch.setattr(sys, "argv", ["gate", "apply", str(t04)])
    with pytest.raises(SystemExit, match="Preserve state"):
        gate.main()
    assert git(delivery[0], "rev-parse", "HEAD") == evidence["candidate_commit"]
    actual = json.loads(
        next(delivery[1].joinpath("evidence").glob("main-*.json")).read_text()
    )
    assert (
        actual["decision"] == "CHANGES_REQUIRED"
        and actual["main_check"]["exit_code"] == 9
    )
