"""Real temporary Git bundles/candidates/main; quality checks are explicit fixtures."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import ferx_merge as gate
from tests.common.test_manifest_binding import fixture_contract, fixture_manifest


def git(root, *args):
    return gate.git(root, *args)


def bound(control, area, name, value, digest_key="sha256"):
    path = control / area / name
    path.write_text(json.dumps(value, sort_keys=True))
    return {
        "path": f"{area}/{name}",
        digest_key: hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def make_delivery(tmp_path, monkeypatch, variant):
    module = "COMMON" if variant == "COMMON" else "G"
    milestone = "M0" if module == "COMMON" else variant
    root = tmp_path / "main"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "FERX gate fixture")
    git(root, "config", "user.email", "tests@ferx-local.invalid")
    (root / ".gitignore").write_text(".control/\n")
    (root / "README.md").write_text("baseline\n")
    published = Path(__file__).resolve().parents[2] / "src/ferx/modules"
    for source_manifest in published.glob("*/manifest.json"):
        destination = root / "src/ferx/modules" / source_manifest.parent.name
        destination.mkdir(parents=True)
        value = json.loads(source_manifest.read_text())
        if value["module_id"] == "G":
            value = fixture_manifest()
        value.update(capability_state="CONTRACT_ONLY", enabled_by_default=False)
        (destination / "manifest.json").write_text(json.dumps(value))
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
            requires_database=True,
            database_scope="SYNTHETIC_METADATA_ONLY",
            approved_migration_head="fixture_r1",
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
        contract = fixture_contract(stage=milestone)
        (author / "contracts/G/contract.json").write_text(json.dumps(contract))
        (author / "contracts/G/contract.md").write_text("fixture contract\n")
        (author / f"docs/modules/G/{milestone}.md").write_text("fixture milestone\n")
        if milestone == "M1":
            (author / "src/ferx/modules/configuration").mkdir(
                parents=True, exist_ok=True
            )
            (author / "src/ferx/modules/configuration/manifest.json").write_text(
                json.dumps(fixture_manifest())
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
        # Synthetic metadata covers gate plumbing ONLY, never actual PG PASS.
        admission = {
            "task_id": task_id,
            "owner_epoch": 2,
            "base_commit": base,
            "database": "ferx_business_fixture",
            "runtime_role": "restricted_fixture",
            "owner_role": "owner_fixture",
            "superuser": False,
            "bypassrls": False,
            "owns_business_tables": False,
            "can_set_owner": False,
            "createdb": False,
            "createrole": False,
            "environment": "DEV",
            "engine": "PostgreSQL17",
        }
        for kind in [
            "tenant_switch_rls",
            "foreign_database_denial",
            "ddl_denial",
            "owner_role_denial",
        ]:
            admission[kind] = bound(
                control,
                "evidence",
                kind + ".json",
                {
                    **admission,
                    "platform": "Linux",
                    "exit_code": 0,
                    "result": "PASS",
                    "raw_logs": proof["raw_logs"],
                },
            )
        spec["database_admission"] = bound(
            control, "evidence", "database.json", admission
        )
        (control / "tasks/codex.json").write_text(json.dumps(task))
        persistence = {
            **proof,
            "base_commit": base,
            "database": admission["database"],
            "runtime_role": admission["runtime_role"],
            "engine": "PostgreSQL17",
            "result": "PASS",
            "data_kind": "SYNTHETIC_DEV_PG",
            "alembic_heads": ["fixture_r1"],
            "checks": dict.fromkeys(
                ["restart_preserves_state", "pool_tenant_switch", "force_rls_denial"],
                "PASS",
            ),
        }
        record["persistence_evidence"] = bound(
            control, "evidence", "persistence.json", persistence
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


@pytest.fixture(params=["M0", "M1", "COMMON"])
def delivery(tmp_path, monkeypatch, request):
    return make_delivery(tmp_path, monkeypatch, request.param)


def prepare(delivery, monkeypatch, target=None):
    arguments = ["ferx_merge.py", "prepare", str(delivery[-1])]
    if target is not None:
        arguments += ["--target-base", target]
    monkeypatch.setattr(sys, "argv", arguments)
    pattern = f"P1-{delivery[4]['module']}-*.json"
    previous = set(delivery[1].joinpath("evidence").glob(pattern))
    with pytest.raises(SystemExit) as result:
        gate.main()
    created = set(delivery[1].joinpath("evidence").glob(pattern)) - previous
    assert len(created) == 1
    evidence_path = created.pop()
    return result.value.code, evidence_path, json.loads(evidence_path.read_text())


def approval(delivery, evidence_path, evidence, name=None):
    control = delivery[1]
    independent = {
        **evidence,
        "reviewer": "grok-build",
        "implementation_participants": ["codex"],
        "decision": "APPROVED",
        "evidence": ["fixture-only independent review"],
    }
    review_path = (
        control
        / "reviews"
        / (name + "-independent.json" if name else "independent.json")
    )
    review_path.write_text(json.dumps(independent))
    t04 = {
        **evidence,
        "decision": "APPROVED",
        "commander": "codex",
        "independent_reviewer": "grok-build",
        "independent_review_evidence": str(review_path),
        "candidate_evidence": str(evidence_path),
    }
    path = control / "reviews" / (name + "-T04.json" if name else "T04.json")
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


def test_two_same_base_serial_merges_preserve_author_and_reprepare(
    tmp_path, monkeypatch
):
    delivery = make_delivery(tmp_path, monkeypatch, "M0")
    root, control, author, task, spec, original, original_path = delivery
    original_bytes = original_path.read_bytes()
    original_bundle_bytes = Path(original["bundle"]).read_bytes()
    original_base = original["base_commit"]
    # Independent public task authored at the SAME base, then merged first.
    common_author = tmp_path / "common-author"
    subprocess.run(
        ["git", "clone", str(root), str(common_author)], check=True, capture_output=True
    )
    git(common_author, "config", "user.name", "serial fixture")
    git(common_author, "config", "user.email", "tests@ferx-local.invalid")
    branch = "codex/common-serial-fixture"
    git(common_author, "checkout", "-b", branch)
    (common_author / "deploy").mkdir()
    (common_author / "deploy/first-common.md").write_text("SYNTHETIC FIRST DELIVERY\n")
    git(common_author, "add", ".")
    git(common_author, "commit", "-m", "first same-base fixture")
    common_source = git(common_author, "rev-parse", "HEAD")
    common_spec = {
        "task_id": "P1-COMMON-M0-01",
        "phase": "P1",
        "module": "COMMON",
        "milestone": "M0",
        "owner_seat": "codex",
        "owner_epoch": 2,
        "state": "FROZEN",
        "base_commit": original_base,
        "task_branch": branch,
        "allowed_paths": ["deploy"],
    }
    task["per_task_records"] = {
        spec["task_id"]: spec,
        common_spec["task_id"]: common_spec,
    }
    (control / "tasks/codex.json").write_text(json.dumps(task))
    policy = json.loads((control / "policies/codex.json").read_text())
    policy["write_paths"].append("deploy")
    (control / "policies/codex.json").write_text(json.dumps(policy))
    bundle = control / "seats/codex/output/common-first.bundle"
    git(common_author, "bundle", "create", str(bundle), original_base + ".." + branch)
    common_record = {
        **common_spec,
        "seat": "codex",
        "source_commit": common_source,
        "bundle": str(bundle),
        "bundle_sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
        "migrations": [],
    }
    common_path = control / "seats/codex/output/common-T03.json"
    common_path.write_text(json.dumps(common_record))
    first = (
        root,
        control,
        common_author,
        task,
        common_spec,
        common_record,
        common_path,
    )
    _, first_evidence_path, first_evidence = prepare(first, monkeypatch)
    first_t04 = approval(first, first_evidence_path, first_evidence, "first-common")
    monkeypatch.setattr(sys, "argv", ["gate", "apply", str(first_t04)])
    gate.main()
    first_main = git(root, "rev-parse", "HEAD")
    assert first_main != original_base
    with pytest.raises(ValueError, match="explicit --target-base"):
        prepare(delivery, monkeypatch)
    _, old_path, old_candidate = prepare(delivery, monkeypatch, first_main)
    old_t04 = approval(delivery, old_path, old_candidate, "G-before-main-change")
    assert old_candidate["author_base_commit"] == original_base
    assert old_candidate["author_source_commit"] == original["source_commit"]
    assert old_candidate["target_base_commit"] == first_main
    # Main changes AFTER candidate approval; that exact T04 must be rejected.
    (root / "README.md").write_text("later main change preserved\n")
    git(root, "add", "README.md")
    git(root, "commit", "-m", "later independently checked fixture change")
    advanced = git(root, "rev-parse", "HEAD")
    monkeypatch.setattr(sys, "argv", ["gate", "apply", str(old_t04)])
    with pytest.raises(ValueError, match="Main changed"):
        gate.main()
    assert git(root, "rev-parse", "HEAD") == advanced
    _, new_path, new_candidate = prepare(delivery, monkeypatch, advanced)
    assert new_candidate["candidate_commit"] != old_candidate["candidate_commit"]
    assert new_candidate["target_base_commit"] == advanced
    new_t04 = approval(delivery, new_path, new_candidate, "G-reprepared")
    monkeypatch.setattr(sys, "argv", ["gate", "apply", str(new_t04)])
    gate.main()
    for path in [
        "contracts/G/contract.json",
        "contracts/G/contract.md",
        "docs/modules/G/M0.md",
    ]:
        assert git(root, "rev-parse", "HEAD:" + path) == git(
            author, "rev-parse", original["source_commit"] + ":" + path
        )
    assert (root / "deploy/first-common.md").read_text() == "SYNTHETIC FIRST DELIVERY\n"
    assert (root / "README.md").read_text() == "later main change preserved\n"
    assert original_path.read_bytes() == original_bytes
    assert Path(original["bundle"]).read_bytes() == original_bundle_bytes
    assert original["base_commit"] == original_base
    assert first_t04.exists() and old_t04.exists() and old_path.exists()


def test_changed_m1_composite_tree_requires_integrated_behavior(tmp_path, monkeypatch):
    delivery = make_delivery(tmp_path, monkeypatch, "M1")
    root, control, _, _, _, original, _ = delivery
    (root / "README.md").write_text("new target fixture\n")
    git(root, "add", "README.md")
    git(root, "commit", "-m", "target context changed")
    target = git(root, "rev-parse", "HEAD")
    _, path, evidence = prepare(delivery, monkeypatch, target)
    assert evidence["integrated_behavior_required"] is True
    rejected_t04 = approval(delivery, path, evidence, "no-integrated-proof")
    monkeypatch.setattr(sys, "argv", ["gate", "apply", str(rejected_t04)])
    with pytest.raises(ValueError, match="Missing bound integrated behavior evidence"):
        gate.main()
    assert git(root, "rev-parse", "HEAD") == target
    synthetic = gate.read_bound_evidence(control, original["module_behavior_evidence"])
    synthetic["source_commit"] = evidence["integrated_source_commit"]
    reference = bound(control, "evidence", "integrated-fixture.json", synthetic)
    reviewed = json.loads(rejected_t04.read_text())
    reviewed["integrated_module_behavior_evidence"] = reference
    accepted_t04 = control / "reviews/with-integrated-fixture-T04.json"
    accepted_t04.write_text(json.dumps(reviewed))
    monkeypatch.setattr(sys, "argv", ["gate", "apply", str(accepted_t04)])
    with pytest.raises(
        ValueError, match="Independent integrated behavior evidence mismatch"
    ):
        gate.main()
    assert git(root, "rev-parse", "HEAD") == target
    independent_path = Path(reviewed["independent_review_evidence"])
    independent = json.loads(independent_path.read_text())
    independent["integrated_module_behavior_evidence"] = {
        **reference,
        "sha256": "0" * 64,
    }
    independent_path.write_text(json.dumps(independent))
    with pytest.raises(
        ValueError, match="Independent integrated behavior evidence mismatch"
    ):
        gate.main()
    assert git(root, "rev-parse", "HEAD") == target
    independent["integrated_module_behavior_evidence"] = reference
    persistence = gate.read_bound_evidence(control, original["persistence_evidence"])
    persistence["source_commit"] = evidence["integrated_source_commit"]
    persistence_ref = bound(
        control, "evidence", "integrated-persistence.json", persistence
    )
    reviewed["integrated_persistence_evidence"] = persistence_ref
    accepted_t04.write_text(json.dumps(reviewed))
    independent["integrated_persistence_evidence"] = persistence_ref
    independent_path.write_text(json.dumps(independent))
    gate.main()
    assert git(root, "rev-parse", "HEAD") == evidence["candidate_commit"]
    assert rejected_t04.exists()
