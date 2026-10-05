#!/usr/bin/env python3
"""Static contract checks; these never certify module runtime behavior."""

import json
from pathlib import Path

from ferx.bootstrap.registry import load_registry

REQUIRED = {
    "module_id",
    "contract_version",
    "status",
    "phase",
    "task_id",
    "owner_epoch",
    "requirements",
    "scope",
    "non_goals",
    "operations",
    "data_ownership",
    "dependencies",
    "consumers",
    "capabilities",
    "acceptance_cases",
    "open_questions",
}
STATES = {"IMPLEMENTED_REAL", "IMPLEMENTED_SIMULATED", "CONTRACT_ONLY", "UNAVAILABLE"}


def validate_contract(value, module):
    if not REQUIRED <= value.keys():
        raise ValueError("Incomplete contract: " + module)
    milestone = value.get("milestone", "M0")
    if (
        value["module_id"] != module
        or module not in "ABCDEFGHIJKL"
        or len(module) != 1
        or value["phase"] != "P1"
        or value["status"] not in {"DRAFT", "APPROVED"}
        or milestone not in {"M0", "M1"}
        or not value["task_id"].startswith(f"P1-{module}-{milestone}-")
    ):
        raise ValueError("Contract task/stage mismatch")
    if 57 in value["requirements"]:
        raise ValueError("Feature 57 is REMOVED")
    if (
        not value["contract_version"]
        or type(value["owner_epoch"]) is not int
        or value["owner_epoch"] < 1
    ):
        raise ValueError("Invalid contract version/epoch")
    for capability in value["capabilities"]:
        state = capability["state"]
        if state not in STATES or (
            milestone == "M0" and state.startswith("IMPLEMENTED")
        ):
            raise ValueError("M0 contract cannot claim implemented behavior")
        if state.startswith("IMPLEMENTED") and capability.get("open_questions"):
            raise ValueError("Implemented capability has unresolved prerequisites")
    return milestone


def check(root):
    load_registry(root / "src/ferx/modules")
    contracts = {}
    stages = {}
    for file in sorted((root / "contracts").glob("*/contract.json")):
        value = json.loads(file.read_text())
        module = file.parent.name
        stages[module] = validate_contract(value, module)
        contracts[module] = value

    def visit(module, active, done):
        if module in active:
            raise ValueError(f"Cyclic candidate dependency: {module}")
        if module in done or module not in contracts:
            return
        active.add(module)
        for dependency in contracts[module]["dependencies"]:
            if dependency not in "ABCDEFGHIJKL" or len(dependency) != 1:
                raise ValueError("Invalid dependency")
            visit(dependency, active, done)
        active.remove(module)
        done.add(module)

    done = set()
    for module in contracts:
        visit(module, set(), done)
    return {
        "module_registry": "PASS",
        "candidate_contracts_checked": sorted(contracts),
        "contract_stages": stages,
        "missing_contracts": sorted(set("ABCDEFGHIJKL") - contracts.keys()),
        "M0_business_behavior": "NOT_RUN",
        "M1_business_behavior": "NOT_RUN",
        "result_scope": "static structure only; see bound module behavior evidence",
    }


if __name__ == "__main__":
    print(json.dumps(check(Path(__file__).resolve().parents[1]), ensure_ascii=False))
