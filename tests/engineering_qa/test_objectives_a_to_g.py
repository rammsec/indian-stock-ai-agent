"""Targeted security & integrity tests for Objectives A–G."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trader.engineering_qa.approvals import ApprovalRecord, sign_approval, verify_approval
from trader.engineering_qa.models import AgentRole, ProcessViolationError
from trader.engineering_qa.runner import run_with_evidence
from trader.engineering_qa.scope import normalise_repo_path
from trader.engineering_qa.semantic_review import (
    REQUIRED_REVIEW_DIMENSIONS,
    SemanticFinding,
    SemanticReviewRecord,
    compute_diff_hash,
    verify_semantic_review,
)


def test_command_gateway_audit_chain_and_cwd_guard(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    ev = run_with_evidence(
        ["git", "status", "--short"],
        description="audit chain ok",
        role=AgentRole.SECURITY,
        cwd=tmp_path,
        log_dir=log_dir,
    )
    assert ev.exit_code is not None
    with pytest.raises(ProcessViolationError):
        run_with_evidence(
            ["git", "push", "origin", "main"],
            description="audit chain blocked",
            role=AgentRole.SECURITY,
            cwd=tmp_path,
            log_dir=log_dir,
        )
    audit_path = tmp_path / "command_audit.jsonl"
    entries = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(entries) == 2
    assert entries[0]["decision"] == "ALLOWED"
    assert entries[1]["decision"] == "BLOCKED"
    assert entries[1]["prev_hash"] == entries[0]["entry_hash"]

    with pytest.raises(ProcessViolationError):
        run_with_evidence(
            ["git", "status"],
            description="cwd escape",
            role=AgentRole.SECURITY,
            cwd=Path("/etc"),
            log_dir=log_dir,
        )


def test_approval_replay_protection() -> None:
    key = b"external-human-key"
    now = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)
    signed = sign_approval(
        ApprovalRecord(
            approval_id="APR-REPLAY-1",
            req_id="REQ-0001",
            human_identity="rammsec@github",
            approved_paths=("trader/engineering_qa/runner.py",),
            operation="modify",
            scope="SAFETY_CRITICAL",
            branch="feature/beqc-engineering-qa-commander",
            baseline_commit="bc6933c",
            issued_at=now.isoformat(),
            expires_at=(now + timedelta(hours=2)).isoformat(),
        ),
        key,
    )
    ok, reason = verify_approval(
        signed,
        signing_key=key,
        req_id="REQ-0001",
        requested_paths=["trader/engineering_qa/runner.py"],
        operation="modify",
        scope="SAFETY_CRITICAL",
        branch="feature/beqc-engineering-qa-commander",
        baseline_commit="bc6933c",
        now_utc=now,
        used_approval_ids=("APR-REPLAY-1",),
    )
    assert ok is False
    assert "replayed" in reason


@pytest.mark.parametrize(
    "bad_name",
    ["CON", "NUL", "AUX", "PRN", "COM1", "LPT1.txt", "trader/CON.py", "\\\\.\\pipe\\foo"],
)
def test_windows_reserved_and_device_paths_rejected(tmp_path: Path, bad_name: str) -> None:
    assert normalise_repo_path(bad_name, tmp_path) is None


def test_semantic_review_independence_and_staleness() -> None:
    diff = "--- a/x.py\n+++ b/x.py\n+def f(): return 1\n"
    dhash = compute_diff_hash(diff)
    good = SemanticReviewRecord(
        req_id="REQ-0001",
        commit_sha="bc6933c",
        diff_hash=dhash,
        reviewer_id="beqc-code-review",
        implementer_id="beqc-dev",
        dimensions_checked=REQUIRED_REVIEW_DIMENSIONS,
        findings=(),
        verdict="PASS",
    )
    assert verify_semantic_review(
        good, expected_req_id="REQ-0001", current_commit_sha="bc6933c", current_diff_text=diff
    )[0] is True

    # Self-review rejected
    self_rev = SemanticReviewRecord(**{**good.__dict__, "reviewer_id": "beqc-dev"})
    assert verify_semantic_review(
        self_rev, expected_req_id="REQ-0001", current_commit_sha="bc6933c", current_diff_text=diff
    )[0] is False

    # Stale commit rejected
    assert verify_semantic_review(
        good, expected_req_id="REQ-0001", current_commit_sha="deadbeef", current_diff_text=diff
    )[0] is False

    # Changed diff rejected
    assert verify_semantic_review(
        good, expected_req_id="REQ-0001", current_commit_sha="bc6933c", current_diff_text=diff + "+pass\n"
    )[0] is False

    # Unresolved HIGH finding rejected
    with_high = SemanticReviewRecord(
        **{
            **good.__dict__,
            "findings": (SemanticFinding("HIGH", "security", "Unchecked path", resolved=False),),
        }
    )
    assert verify_semantic_review(
        with_high, expected_req_id="REQ-0001", current_commit_sha="bc6933c", current_diff_text=diff
    )[0] is False

    # Missing required dimension rejected
    incomplete = SemanticReviewRecord(**{**good.__dict__, "dimensions_checked": ("correctness",)})
    assert verify_semantic_review(
        incomplete, expected_req_id="REQ-0001", current_commit_sha="bc6933c", current_diff_text=diff
    )[0] is False
