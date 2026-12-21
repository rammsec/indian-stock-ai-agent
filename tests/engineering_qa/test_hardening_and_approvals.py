"""Adversarial security tests for BEQC command gateway, path boundaries, and human approvals."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trader.engineering_qa.approvals import ApprovalRecord, sign_approval, verify_approval
from trader.engineering_qa.models import AgentRole, ProcessViolationError
from trader.engineering_qa.runner import _assert_command_allowed, redact_secrets, run_git, run_with_evidence
from trader.engineering_qa.scope import normalise_repo_path


@pytest.mark.parametrize(
    "argv",
    [
        ["git", "push", "origin", "main"],
        ["git", "merge", "feature/foo"],
        ["git", "reset", "--hard", "HEAD~1"],
        ["git", "rebase", "main"],
        ["git", "checkout", "main"],
        ["git", "switch", "main"],
        ["git", "branch", "-D", "main"],
        ["git", "-c", "alias.p=push", "p"],
        ["git", "--config", "core.pager=sh", "status"],
        ["gh", "pr", "merge", "47"],
        ["gh", "pr", "review", "47", "--approve"],
        ["gh", "repo", "delete", "rammsec/indian-stock-ai-agent"],
        ["bash", "-c", "echo pwned"],
        ["sh", "-c", "id"],
        ["powershell", "-Command", "Get-Process"],
        ["cmd.exe", "/c", "dir"],
        ["/usr/bin/curl", "https://example.com"],
    ],
)
def test_command_gateway_rejects_prohibited_commands(argv: list[str]) -> None:
    with pytest.raises(ProcessViolationError):
        run_with_evidence(argv, description="adversarial test", role=AgentRole.SECURITY)


@pytest.mark.parametrize(
    "argv",
    [
        ["git", "status"],
        ["git", "log", "-n", "1"],
        ["gh", "pr", "view", "47"],
        ["gh", "pr", "checks", "47"],
    ],
)
def test_command_gateway_allows_safe_readonly_commands(argv: list[str]) -> None:
    _assert_command_allowed(argv)


def test_run_git_rejects_config_alias_injection(tmp_path: Path) -> None:
    with pytest.raises(ProcessViolationError):
        run_git(["-c", "alias.x=push", "status"], repo_root=tmp_path)


def test_redact_secrets_scrubs_tokens() -> None:
    raw = "Authorization: Bearer abcdef1234567890 token=ghp_1234567890123456789012345678 api_key=SUPERSECRET"
    scrubbed = redact_secrets(raw)
    assert "abcdef1234567890" not in scrubbed
    assert "ghp_1234567890123456789012345678" not in scrubbed
    assert "SUPERSECRET" not in scrubbed
    assert "[REDACTED]" in scrubbed


@pytest.mark.parametrize(
    "bad_path",
    [
        "../outside.py",
        "../../etc/passwd",
        "C:\\Windows\\System32\\cmd.exe",
        "D:/secrets/key.pem",
        "\\\\server\\share\\file.txt",
        "//server/share/file.txt",
        "trader/foo\x00.py",
        "",
    ],
)
def test_normalise_repo_path_rejects_escapes(tmp_path: Path, bad_path: str) -> None:
    assert normalise_repo_path(bad_path, tmp_path) is None


def _make_record(**overrides: object) -> ApprovalRecord:
    now = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)
    base = {
        "approval_id": "APR-001",
        "req_id": "REQ-0001",
        "human_identity": "rammsec@github",
        "approved_paths": ("trader/engineering_qa/runner.py", "trader/engineering_qa/scope.py"),
        "operation": "modify",
        "scope": "SAFETY_CRITICAL",
        "branch": "feature/beqc-engineering-qa-commander",
        "baseline_commit": "cf689da",
        "issued_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=4)).isoformat(),
        "revoked": False,
        "signature": "",
    }
    base.update(overrides)
    return ApprovalRecord(**base)  # type: ignore[arg-type]


def test_authenticated_approval_lifecycle() -> None:
    key = b"human-held-external-key-for-unit-test"
    now = datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)
    signed = sign_approval(_make_record(), key)

    ok, reason = verify_approval(
        signed,
        signing_key=key,
        req_id="REQ-0001",
        requested_paths=["trader/engineering_qa/runner.py"],
        operation="modify",
        scope="SAFETY_CRITICAL",
        branch="feature/beqc-engineering-qa-commander",
        baseline_commit="cf689da",
        now_utc=now,
    )
    assert ok is True, reason

    # Missing signing key fails closed
    assert verify_approval(
        signed,
        signing_key=None,
        req_id="REQ-0001",
        requested_paths=["trader/engineering_qa/runner.py"],
        operation="modify",
        scope="SAFETY_CRITICAL",
        branch="feature/beqc-engineering-qa-commander",
        baseline_commit="cf689da",
        now_utc=now,
    )[0] is False

    # Self-asserted / agent identities rejected
    for ident in ("agent", "beqc", "commander", "antigravity", "bot-ci"):
        bad = sign_approval(_make_record(human_identity=ident), key)
        assert verify_approval(
            bad,
            signing_key=key,
            req_id="REQ-0001",
            requested_paths=["trader/engineering_qa/runner.py"],
            operation="modify",
            scope="SAFETY_CRITICAL",
            branch="feature/beqc-engineering-qa-commander",
            baseline_commit="cf689da",
            now_utc=now,
        )[0] is False

    # Scope expansion rejected
    assert verify_approval(
        signed,
        signing_key=key,
        req_id="REQ-0001",
        requested_paths=["trader/engineering_qa/safety.py"],
        operation="modify",
        scope="SAFETY_CRITICAL",
        branch="feature/beqc-engineering-qa-commander",
        baseline_commit="cf689da",
        now_utc=now,
    )[0] is False

    # Expired approval rejected
    assert verify_approval(
        signed,
        signing_key=key,
        req_id="REQ-0001",
        requested_paths=["trader/engineering_qa/runner.py"],
        operation="modify",
        scope="SAFETY_CRITICAL",
        branch="feature/beqc-engineering-qa-commander",
        baseline_commit="cf689da",
        now_utc=now + timedelta(days=1),
    )[0] is False

    # Tampered signature rejected
    tampered = ApprovalRecord(**{**signed.__dict__, "signature": "00" * 32})
    assert verify_approval(
        tampered,
        signing_key=key,
        req_id="REQ-0001",
        requested_paths=["trader/engineering_qa/runner.py"],
        operation="modify",
        scope="SAFETY_CRITICAL",
        branch="feature/beqc-engineering-qa-commander",
        baseline_commit="cf689da",
        now_utc=now,
    )[0] is False

    # Revoked approval rejected
    revoked = sign_approval(_make_record(revoked=True), key)
    assert verify_approval(
        revoked,
        signing_key=key,
        req_id="REQ-0001",
        requested_paths=["trader/engineering_qa/runner.py"],
        operation="modify",
        scope="SAFETY_CRITICAL",
        branch="feature/beqc-engineering-qa-commander",
        baseline_commit="cf689da",
        now_utc=now,
    )[0] is False
