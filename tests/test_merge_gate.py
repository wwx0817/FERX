"""Milestone gates reject self-review and evidence from another version."""

import copy

import pytest

from scripts.ferx_merge import verify_review


def package():
    evidence = {
        "seat": "codex",
        "owner_epoch": 1,
        "source_commit": "source1",
        "candidate_commit": "candidate1",
        "target_base_commit": "main1",
        "linux_candidate_check": {"exit_code": 0},
    }
    record = {
        **evidence,
        "decision": "APPROVED",
        "commander": "codex",
        "independent_reviewer": "grok-build",
    }
    review = {
        "reviewer": "grok-build",
        "implementation_participants": ["codex"],
        "source_commit": "source1",
        "candidate_commit": "candidate1",
        "decision": "APPROVED",
        "evidence": ["raw-review-report"],
    }
    return record, evidence, review


def test_independent_review_matches_exact_candidate():
    verify_review(*package(), "codex", "main1")


@pytest.mark.parametrize(
    "fault",
    [
        "self_review",
        "participated",
        "wrong_sha",
        "stale_main",
        "failed_candidate",
        "empty_evidence",
    ],
)
def test_milestone_guard_rejects_invalid_approval(fault):
    record, evidence, review = copy.deepcopy(package())
    current = "main1"
    if fault == "self_review":
        record["independent_reviewer"] = review["reviewer"] = "codex"
    elif fault == "participated":
        review["implementation_participants"].append("grok-build")
    elif fault == "wrong_sha":
        review["candidate_commit"] = "old-candidate"
    elif fault == "stale_main":
        current = "new-main"
    elif fault == "failed_candidate":
        evidence["linux_candidate_check"]["exit_code"] = 1
    else:
        review["evidence"] = []
    with pytest.raises(ValueError):
        verify_review(record, evidence, review, "codex", current)
