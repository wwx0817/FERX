"""Load declared module boundaries; no simulated business success."""

import json
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class CapabilityState(StrEnum):
    CONTRACT_ONLY = "CONTRACT_ONLY"
    UNAVAILABLE = "UNAVAILABLE"
    IMPLEMENTED_REAL = "IMPLEMENTED_REAL"
    IMPLEMENTED_SIMULATED = "IMPLEMENTED_SIMULATED"


class ModuleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    module_id: str = Field(pattern="^[A-L]$")
    name: str
    version: str
    contract_version: str
    dependencies: list[str]
    capability_state: CapabilityState
    enabled_by_default: bool
    disabled_behavior: str


def load_registry(directory: Path) -> dict[str, ModuleManifest]:
    registry: dict[str, ModuleManifest] = {}
    for path in sorted(directory.glob("*/manifest.json")):
        module = ModuleManifest.model_validate(json.loads(path.read_text()))
        if module.module_id in registry:
            raise ValueError(f"Duplicate module: {module.module_id}")
        registry[module.module_id] = module
    if set(registry) != set("ABCDEFGHIJKL"):
        raise ValueError("Expected exactly the twelve approved modules A-L")

    visited: set[str] = set()
    active: set[str] = set()

    def visit(module_id: str) -> None:
        if module_id not in registry:
            raise ValueError(f"Unknown dependency: {module_id}")
        if module_id in active:
            raise ValueError(f"Cyclic module dependency: {module_id}")
        if module_id in visited:
            return
        active.add(module_id)
        for dependency in registry[module_id].dependencies:
            visit(dependency)
        active.remove(module_id)
        visited.add(module_id)

    for module_id in registry:
        visit(module_id)
    return registry
