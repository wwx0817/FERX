#!/usr/bin/env python3
"""Validate public M0 shape without calling draft design an implemented feature."""

import json
from pathlib import Path

from ferx.bootstrap.registry import load_registry

root = Path(__file__).resolve().parents[1]
load_registry(root / "src/ferx/modules")
required = {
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
contracts = {}
for file in sorted((root / "contracts").glob("*/contract.json")):
    value = json.loads(file.read_text())
    assert required <= value.keys(), f"Incomplete contract: {file}"
    module = value["module_id"]
    assert module == file.parent.name and module in "ABCDEFGHIJKL", file
    assert value["phase"] == "P1" and value["status"] in {"DRAFT", "APPROVED"}, file
    assert 57 not in value["requirements"], "Feature 57 is REMOVED"
    assert len(value["contract_version"]) > 0 and value["owner_epoch"] >= 1, file
    contracts[module] = value


def visit(module, active, done):
    if module in active:
        raise ValueError(f"Cyclic candidate dependency: {module}")
    if module in done or module not in contracts:
        return
    active.add(module)
    for dependency in contracts[module]["dependencies"]:
        assert dependency in "ABCDEFGHIJKL" and len(dependency) == 1
        visit(dependency, active, done)
    active.remove(module)
    done.add(module)


done = set()
for module in contracts:
    visit(module, set(), done)
print(
    json.dumps(
        {
            "module_registry": "PASS",
            "candidate_contracts_checked": sorted(contracts),
            "missing_contracts": sorted(set("ABCDEFGHIJKL") - contracts.keys()),
            "M0_business_behavior": "NOT_RUN",
        },
        ensure_ascii=False,
    )
)
