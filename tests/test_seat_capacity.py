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


def prepare_three_seats(tmp_path: Path) -> None:
    for name in ["tasks", "policies", "locks"]:
        (tmp_path / name).mkdir()
    for seat in ["antigravity", "grok-build", "codex"]:
        (tmp_path / "tasks" / f"{seat}.json").write_text(
            json.dumps({"state": "ACTIVE"})
        )
    (tmp_path / "policies/codex.json").write_text(
        json.dumps({"isolation_profile": "code-write"})
    )


def test_configured_seat_capacity_keeps_extra_writer_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare_three_seats(tmp_path)
    (tmp_path / "scheduling.json").write_text(
        json.dumps({"concurrent_seat_limit": 3, "release_state": "AUTHORIZED"})
    )
    monkeypatch.setattr(ferx_sandbox, "CONTROL", tmp_path)
    monkeypatch.setattr(ferx_sandbox, "build", lambda *args: ["true"])
    monkeypatch.setattr(ferx_sandbox.subprocess, "call", lambda command: 0)
    assert ferx_sandbox.run("codex", ["true"], read_only=False) == 0
    (tmp_path / "tasks/claude.json").write_text(json.dumps({"state": "READY"}))
    with pytest.raises(SystemExit, match="More than 3"):
        ferx_sandbox.run("codex", ["true"], read_only=False)


def test_user_kickoff_wait_overrides_accidental_ready_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare_three_seats(tmp_path)
    (tmp_path / "scheduling.json").write_text(
        json.dumps({"concurrent_seat_limit": 3, "release_state": "WAITING_USER_START"})
    )
    monkeypatch.setattr(ferx_sandbox, "CONTROL", tmp_path)
    with pytest.raises(SystemExit, match="WAITING_USER_START"):
        ferx_sandbox.run("codex", ["true"], read_only=False)
