#!/usr/bin/env python3
"""Static contract checks; these never certify module runtime behavior."""

import json
from pathlib import Path

from ferx.bootstrap.registry import ModuleManifest, load_registry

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
        if state.startswith("IMPLEMENTED") and (
            not isinstance(capability.get("open_questions"), list)
            or capability["open_questions"]
        ):
            raise ValueError("Implemented capability has unresolved prerequisites")
    return milestone


def validate_module_binding(manifest_value, contract):
    """Validate the real manifest schema before checking stage/capability claims."""
    # JSON strict validation accepts enum strings but never coerces bool/int or
    # hides unknown/missing enabled_by_default behind a default value.
    manifest = ModuleManifest.model_validate_json(
        json.dumps(manifest_value), strict=True
    )
    if (
        not manifest.name
        or not manifest.version
        or not manifest.contract_version
        or manifest.disabled_behavior not in {"UNAVAILABLE", "MODULE_DISABLED"}
    ):
        raise ValueError("Invalid manifest version/name/disabled behavior")
    implemented_states = {"IMPLEMENTED_REAL", "IMPLEMENTED_SIMULATED"}
    state = str(manifest.capability_state)
    if contract is None:
        if state in implemented_states or manifest.enabled_by_default:
            raise ValueError(
                "No contract supports the manifest implementation/enabling claim"
            )
        return manifest
    stage = validate_contract(contract, manifest.module_id)
    if manifest.contract_version != contract["contract_version"]:
        raise ValueError("Manifest/contract version mismatch")
    implemented = {
        c["state"] for c in contract["capabilities"] if c["state"] in implemented_states
    }
    if stage == "M0" and (state in implemented_states or manifest.enabled_by_default):
        raise ValueError("M0 manifest cannot claim implemented/enabled behavior")
    if state in implemented_states:
        if state not in implemented:
            raise ValueError("Manifest exaggerates contract capability")
        if state == "IMPLEMENTED_SIMULATED" and "IMPLEMENTED_REAL" in implemented:
            raise ValueError("Manifest hides a real implemented contract capability")
    elif implemented:
        raise ValueError("Manifest hides implemented contract capability")
    if manifest.enabled_by_default and not implemented:
        raise ValueError("Enabled manifest has no implemented capability")
    return manifest


def validate_registry(root):
    registry = load_registry(root / "src/ferx/modules")
    for path in sorted((root / "src/ferx/modules").glob("*/manifest.json")):
        raw = json.loads(path.read_text())
        parsed = ModuleManifest.model_validate_json(json.dumps(raw), strict=True)
        contract_file = root / "contracts" / parsed.module_id / "contract.json"
        contract = (
            json.loads(contract_file.read_text()) if contract_file.exists() else None
        )
        validate_module_binding(raw, contract)
    return registry


def check(root):
    validate_registry(root)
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
