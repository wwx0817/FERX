"""FERX-P23-W1-B: Common Scenario W1-SHOP-01 Loader and Generators.

Reads the official common fixture from:
/home/bbj/.codex/worktrees/d191/FERX工程/docs/P2_P3提前开工总控/02-整线开工包-20261108/W1-SHOP-01.synthetic.json
With fallback to bundled specification.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from prep.p2.scheduling.models import SchedulingInstance

OFFICIAL_PATH = Path(
    "/home/bbj/.codex/worktrees/d191/FERX工程/docs/P2_P3提前开工总控/02-整线开工包-20261108/W1-SHOP-01.synthetic.json"
)

BUNDLED_W1_SHOP_01: dict[str, Any] = {
    "schema_version": "W1.0-DRAFT",
    "scenario_id": "W1-SHOP-01",
    "source_kind": "SYNTHETIC",
    "source_ref": "FERX-P23-W1/common-fixture",
    "tenant_id": "DEMO-T1",
    "task_id": "W1-RESCHEDULE-01",
    "trace_id": "W1-RESCHEDULE-01-TRACE",
    "time_origin_utc": "2026-11-08T00:00:00Z",
    "time_unit": "minute",
    "time_intervals": "[start,end)",
    "trigger": {
        "event_id": "W1-E1",
        "event_type": "DEVICE_DOWNTIME",
        "machine_id": "M1",
        "start_minute": 30,
        "end_minute": 90,
    },
    "machines": [
        {
            "id": "M1",
            "working_windows": [[0, 180]],
            "downtime": [[30, 90]],
        },
        {
            "id": "M2",
            "working_windows": [[0, 180]],
            "downtime": [],
        },
    ],
    "orders": [
        {
            "id": "J1",
            "weight": 1.0,
            "release_minute": 0,
            "due_minute": 90,
            "operations": [
                {
                    "id": "J1-O1",
                    "predecessor_ids": [],
                    "eligible_minutes": {"M1": 20, "M2": 20},
                    "setup_family": "F1",
                },
                {
                    "id": "J1-O2",
                    "predecessor_ids": ["J1-O1"],
                    "eligible_minutes": {"M2": 25},
                    "setup_family": "F1",
                },
            ],
        },
        {
            "id": "J2",
            "weight": 1.0,
            "release_minute": 35,
            "due_minute": 95,
            "operations": [
                {
                    "id": "J2-O1",
                    "predecessor_ids": [],
                    "eligible_minutes": {"M2": 30},
                    "setup_family": "F1",
                }
            ],
        },
    ],
    "setup": {
        "same_family_minutes": 0,
        "different_family_minutes": 0,
    },
    "negative_case": {
        "scenario_id": "W1-SHOP-01-NO-MACHINE",
        "replace_all_working_windows_with": [],
        "expected_feasibility": "INFEASIBLE",
    },
}


def load_raw_w1_shop_01() -> dict[str, Any]:
    """Loads raw W1-SHOP-01 dict from official file or fallback."""
    if OFFICIAL_PATH.exists():
        try:
            with open(OFFICIAL_PATH, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
    return json.loads(json.dumps(BUNDLED_W1_SHOP_01))


def get_w1_shop_01_instance() -> SchedulingInstance:
    """Returns validated SchedulingInstance for standard W1-SHOP-01 scenario."""
    raw = load_raw_w1_shop_01()
    # Strip negative_case from instance init if present
    raw.pop("negative_case", None)
    return SchedulingInstance.model_validate(raw)


def get_w1_shop_01_no_machine_instance() -> SchedulingInstance:
    """Returns negative test instance with no available working windows."""
    raw = load_raw_w1_shop_01()
    raw["scenario_id"] = "W1-SHOP-01-NO-MACHINE"
    raw["task_id"] = "W1-RESCHEDULE-01-NEG-NO-MACH"
    for m in raw["machines"]:
        m["working_windows"] = []
    raw.pop("negative_case", None)
    return SchedulingInstance.model_validate(raw)


def get_w1_shop_01_all_downtime_instance() -> SchedulingInstance:
    """Returns negative test instance where all machines are 100% in downtime."""
    raw = load_raw_w1_shop_01()
    raw["scenario_id"] = "W1-SHOP-01-ALL-DOWNTIME"
    raw["task_id"] = "W1-RESCHEDULE-01-NEG-DOWNTIME"
    for m in raw["machines"]:
        m["working_windows"] = [[0, 180]]
        m["downtime"] = [[0, 180]]
    raw.pop("negative_case", None)
    return SchedulingInstance.model_validate(raw)
