"""Probe classification only; these cases never claim a real host launch."""

import pytest

from tests.common.verify_bwrap_entry import classify_namespace_probe


@pytest.mark.parametrize(
    "code,stderr,expected",
    [
        (0, "", ("PASS", 0)),
        (
            1,
            "bwrap: Creating new namespace failed: nesting depth exceeded (ENOSPC)",
            ("NOT_RUN", 78),
        ),
        (
            1,
            "bwrap: Creating new namespace failed: Operation not permitted",
            ("NOT_RUN", 78),
        ),
        (
            1,
            "bwrap: No permissions to create new namespace, likely because the kernel does not allow non-privileged user namespaces",
            ("NOT_RUN", 78),
        ),
        (1, "bwrap: Unknown option --wrong-option", ("FAIL", 1)),
        (1, "bwrap: Can't mount /fixture: Operation not permitted", ("FAIL", 1)),
        (1, "bwrap: execvp /usr/bin/true: No such file or directory", ("FAIL", 1)),
        (1, "", ("FAIL", 1)),
    ],
)
def test_namespace_probe_distinguishes_unavailable_from_error(code, stderr, expected):
    assert classify_namespace_probe(code, stderr) == expected
