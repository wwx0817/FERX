"""Real disposable Git blob bytes; static chain checks, no database/DDL."""

import hashlib

import pytest

from scripts.ferx_merge import git, git_raw, verify_public_migration_chain


@pytest.fixture
def pinned_git_chain(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "FERX isolated test")
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "config", "core.autocrlf", "false")
    chain = [
        ("0001_public_baseline", None),
        ("0002_d_g_runtime", "0001_public_baseline"),
        ("0003_b_c_l_runtime", "0002_d_g_runtime"),
        ("0004_l_publish_commit", "0003_b_c_l_runtime"),
    ]
    files = {}
    for revision, parent in chain:
        path = f"migrations/versions/{revision}.py"
        # Include CRLF, UTF8 and trailing blank lines. Text-mode universal
        # newline conversion would change bytes even without strip().
        body = (
            f"# 原字节 fixture\r\nrevision={revision!r}\r\n"
            f"down_revision={parent!r}\r\n"
            "raise RuntimeError('static checker must not execute migrations')\r\n\r\n"
        ).encode()
        file = repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(body)
        files[path] = body
    git(repo, "add", "migrations")
    git(repo, "commit", "-m", "exact synthetic fixture bytes")
    source = git(repo, "rev-parse", "HEAD")
    pins = {
        p: hashlib.sha256(b).hexdigest() for p, b in files.items() if "0001" not in p
    }
    spec = {
        "task_id": "P1-COMMON-M1-01",
        "phase": "P1",
        "module": "COMMON",
        "milestone": "M1",
        "owner_epoch": 2,
        "approved_migration_head": chain[-1][0],
        "migration_down_revision": chain[-1][1],
        "actual_dev_head": chain[-1][0],
        "runtime_migration_head": chain[-1][0],
        "candidate_migration_state": "APPLIED",
        "migration_chain": [
            {"revision": rev, "down_revision": parent} for rev, parent in chain
        ],
        "immutable_files": pins.copy(),
        "applied_migration_sha256": pins.copy(),
    }
    return repo, source, files, spec


def test_real_git_blob_preserves_newlines_utf8_and_exact_applied_chain(
    pinned_git_chain,
):
    repo, source, files, spec = pinned_git_chain
    assert source == source.strip() and len(source) == 40
    for path, body in files.items():
        assert git_raw(repo, "show", source + ":" + path) == body
    result = verify_public_migration_chain(repo, source, spec)
    assert result["result"] == "PASS"
    assert result["head"] == "0004_l_publish_commit"
    assert result["candidate_migration_state"] == "APPLIED"
    assert result["applied_file_sha256"] == spec["immutable_files"]
    assert result["files"] == {
        p: hashlib.sha256(b).hexdigest() for p, b in files.items()
    }


@pytest.mark.parametrize("mutation", ["drop_tail", "add_byte", "normalize_crlf"])
def test_real_git_byte_change_still_rejected_by_original_pins(
    pinned_git_chain, mutation
):
    repo, _, files, spec = pinned_git_chain
    path = "migrations/versions/0003_b_c_l_runtime.py"
    original = files[path]
    changed = (
        original[:-1]
        if mutation == "drop_tail"
        else original + b"\n"
        if mutation == "add_byte"
        else original.replace(b"\r\n", b"\n")
    )
    assert changed != original
    (repo / path).write_bytes(changed)
    git(repo, "add", path)
    git(repo, "commit", "-m", "real synthetic byte mutation")
    with pytest.raises(ValueError, match="Applied public migration bytes changed"):
        verify_public_migration_chain(repo, git(repo, "rev-parse", "HEAD"), spec)


def test_checker_reads_fixed_git_source_not_uncommitted_worktree(pinned_git_chain):
    repo, source, _, spec = pinned_git_chain
    (repo / "migrations/versions/0004_l_publish_commit.py").write_bytes(
        b"forged worktree"
    )
    assert verify_public_migration_chain(repo, source, spec)["result"] == "PASS"
