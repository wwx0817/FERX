import json
from pathlib import Path

import pytest

from scripts import ferx_sandbox


def test_desktop_and_two_cli_seats_cannot_start_third_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A GUI cannot hold the CLI's flock. Admission state must count that seat too.
    tasks = tmp_path / "tasks"
    policies = tmp_path / "policies"
    tasks.mkdir()
    policies.mkdir()
    for seat in ["antigravity", "grok-build", "codex"]:
        (tasks / f"{seat}.json").write_text(json.dumps({"state": "ACTIVE"}))
    (policies / "codex.json").write_text(
        json.dumps({"isolation_profile": "code-write"})
    )
    monkeypatch.setattr(ferx_sandbox, "CONTROL", tmp_path)
    with pytest.raises(SystemExit, match="including desktop"):
        ferx_sandbox.run("codex", ["true"], read_only=False)
