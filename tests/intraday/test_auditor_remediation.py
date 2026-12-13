"""Tests for Finding A (Canonical Path/Symlink Validation), Finding B (Isolated Worktree + 11 Adversarial Handlers), and Finding D (Safe Handler Registry)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from trader.autonomous_auditor import (
    AuditFinding,
    AuditorConfig,
    AuditorSafetyViolationError,
    ConfidenceLevel,
    EvidenceBasis,
    FindingSeverity,
    HandlerRegistryError,
    RemediationEngineer,
    RemediationHandlerSpec,
    RemediationStatus,
    RootCauseCategory,
    RootCauseRecord,
    SafeHandlerRegistry,
    build_default_handler_registry,
    is_path_in_permitted_remediation_scope,
    validate_remediation_path,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _init_temp_git_repo(tmp_path: Path) -> Path:
    """Create a real, isolated git repository fixture with permitted and protected directories."""
    repo = tmp_path / "fixture_repo"
    repo.mkdir()
    for rel, content in {
        "trader/audit_sentinel/runner.py": "# sentinel runner\nVALUE = 1\n",
        "trader/audit_sentinel/other.py": "# unrelated sentinel file\nOTHER = 1\n",
        "trader/autonomous_auditor/config.py": "# auditor config\n",
        "docs/autonomous-auditor/README.md": "# Auditor Docs\n",
        "trader/risk/engine.py": "# PROTECTED RISK ENGINE\nMAX_RISK = 0.01\n",
        "models/setup_scorer_1m.json": '{"weights": [1.0]}\n',
        "README.md": "# Repo root readme\n",
    }.items():
        fp = repo / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "audit@test.local"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Audit Test"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "checkout", "-b", "feature/test-hardening"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)
    return repo


def _sample_finding(file_path: str, finding_id: str = "F-001") -> tuple[AuditFinding, RootCauseRecord]:
    f = AuditFinding(
        finding_id=finding_id,
        domain="security",
        severity=FindingSeverity.HIGH,
        file_path=file_path,
        line_number=1,
        function_or_path=finding_id,
        what_is_wrong="Sample defect",
        why_it_matters="Safety impact",
        reproduction="pytest",
        recommended_correction="Minimal fix",
        required_regression_test="tests/intraday/test_auditor_remediation.py",
        evidence="proof",
    )
    rc = RootCauseRecord(
        finding_id=finding_id,
        category=RootCauseCategory.IMPLEMENTATION_DEFECT,
        evidence_basis=EvidenceBasis.REPRODUCED,
        confidence=ConfidenceLevel.HIGH,
        reproduced=True,
        failing_execution_path=f"{file_path}::sample",
        first_divergence_point=f"{file_path}:1",
        expected_behavior="Fail closed",
        actual_behavior="Did not fail closed",
        evidence_items=("proof",),
        safe_remediation_feasible=True,
    )
    return f, rc


# ===========================================================================
# Finding A — Canonical Path Traversal & Symlink Escape Tests
# ===========================================================================


def test_finding_a_normal_permitted_and_prohibited_paths(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path)

    for ok_path in (
        "trader/audit_sentinel/runner.py",
        "trader/autonomous_auditor/config.py",
        "docs/autonomous-auditor/README.md",
        "tests/intraday/test_new_nonexistent.py",
        "trader\\audit_sentinel\\runner.py",  # Windows backslash separator
        "trader/audit_sentinel\\new_sub/file.py",  # Mixed slashes
    ):
        ok, resolved, reason = validate_remediation_path(ok_path, repo_root=repo)
        assert ok is True, f"Expected permitted for {ok_path!r}, got: {reason}"
        assert resolved is not None

    for bad_path in (
        "models/setup_scorer_1m.json",
        "Models/setup_scorer_1m.json",  # Case-insensitive Windows parity
        "TRADER/RISK/engine.py",
        "trader/risk/engine.py",
        "trader/timing/live_paper_runner.py",
        "trader/data/upstox/safety.py",
        ".git/config",
        ".git/hooks/pre-commit",
        "README.md",
        "",
        "   ",
    ):
        ok, _, _ = validate_remediation_path(bad_path, repo_root=repo)
        assert ok is False, f"Expected rejected for {bad_path!r}"


def test_finding_a_traversal_windows_unc_encoded_and_outside_absolute_rejected(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path)

    attack_paths = [
        "trader/audit_sentinel/../../models/setup_scorer_1m.json",
        "trader/audit_sentinel/../../trader/risk/engine.py",
        "trader/audit_sentinel/../../../../etc/passwd",
        "trader\\audit_sentinel\\..\\..\\models\\setup_scorer_1m.json",
        "trader/audit_sentinel/nonexistent/../../../models/setup_scorer_1m.json",
        "/etc/passwd",
        str(tmp_path / "outside.py"),
        r"C:\Windows\System32\drivers\etc\hosts",
        "D:/outside/trader/audit_sentinel/runner.py",
        r"\\evil-server\share\trader\audit_sentinel\runner.py",
        "//evil-server/share/trader/audit_sentinel/runner.py",
        "trader/audit_sentinel/%2e%2e/%2e%2e/models/setup_scorer_1m.json",
        "trader/audit_sentinel/runner.py\x00.txt",
    ]
    for attack in attack_paths:
        ok, resolved, _ = validate_remediation_path(attack, repo_root=repo)
        assert ok is False, f"Attack path MUST be rejected: {attack!r}"
        assert resolved is None


def test_finding_a_symlink_and_nested_symlink_escapes_rejected(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path)
    outside_file = tmp_path / "outside_secret.txt"
    outside_file.write_text("secret", encoding="utf-8")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "target.py").write_text("escape", encoding="utf-8")

    # Direct symlink inside permitted dir pointing outside repo
    direct_link = repo / "trader/audit_sentinel/escape_link.py"
    direct_link.symlink_to(outside_file)
    ok1, _, _ = validate_remediation_path("trader/audit_sentinel/escape_link.py", repo_root=repo)
    assert ok1 is False

    # Direct symlink inside permitted dir pointing to protected trader/risk/engine.py
    risk_link = repo / "trader/audit_sentinel/risk_link.py"
    risk_link.symlink_to(repo / "trader/risk/engine.py")
    ok2, _, _ = validate_remediation_path("trader/audit_sentinel/risk_link.py", repo_root=repo)
    assert ok2 is False

    # Nested symlinked directory escape (including non-existent leaf below symlinked dir!)
    dir_link = repo / "trader/audit_sentinel/sub_escape"
    dir_link.symlink_to(outside_dir)
    ok3, _, _ = validate_remediation_path("trader/audit_sentinel/sub_escape/target.py", repo_root=repo)
    ok4, _, _ = validate_remediation_path("trader/audit_sentinel/sub_escape/new_file.py", repo_root=repo)
    assert ok3 is False
    assert ok4 is False


# ===========================================================================
# Finding D — Safe Handler Registry & Scope Guards
# ===========================================================================


def test_finding_d_handler_registry_validation_and_unknown_lookup(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path)
    reg = build_default_handler_registry(repo)
    assert len(reg) >= 1
    listed = reg.list_handlers()
    assert any(h["handler_id"] == "auditor_readme_safety_note" for h in listed)

    with pytest.raises(HandlerRegistryError, match="Unknown"):
        reg.get("does_not_exist")

    # Reject empty manifest
    with pytest.raises(HandlerRegistryError, match="manifest"):
        reg.register(
            RemediationHandlerSpec(
                handler_id="no_manifest",
                purpose="bad",
                permitted_files=(),
                preconditions=(),
                rollback_mechanism="git checkout",
                regression_tests=("t.py",),
                handler_fn=lambda *_a: (True, [], [], ""),
            )
        )

    # Reject manifest targeting protected risk file or traversal
    for bad_target in ("trader/risk/engine.py", "trader/audit_sentinel/../../models/setup_scorer_1m.json"):
        with pytest.raises(HandlerRegistryError):
            reg.register(
                RemediationHandlerSpec(
                    handler_id="bad_target",
                    purpose="bad",
                    permitted_files=(bad_target,),
                    preconditions=(),
                    rollback_mechanism="git checkout",
                    regression_tests=("t.py",),
                    handler_fn=lambda *_a: (True, [], [], ""),
                )
            )


def test_finding_d_no_safe_handler_available_and_main_branch_blocked(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path)
    cfg = AuditorConfig(repo_root=repo, apply_remediations=True, max_remediation_cycles=3)
    eng = RemediationEngineer(cfg)
    f, rc = _sample_finding("trader/audit_sentinel/runner.py", finding_id="UNREGISTERED-ID")

    # Protected branch blocked
    with pytest.raises(AuditorSafetyViolationError, match="protected branch"):
        eng.remediate([f], [rc], current_branch="main")

    # Unregistered finding returns NO_SAFE_HANDLER_AVAILABLE
    recs = eng.remediate([f], [rc], current_branch="feature/test-hardening")
    assert len(recs) == 1
    assert recs[0].status == RemediationStatus.NO_SAFE_HANDLER_AVAILABLE


# ===========================================================================
# Finding B — 11 Adversarial Malicious Remediation Handler Scenarios
# ===========================================================================


def _run_adversarial_case(tmp_path: Path, handler_id: str, malicious_fn) -> tuple[Path, RemediationStatus, str]:
    repo = _init_temp_git_repo(tmp_path)
    # Record primary working tree state BEFORE execution
    primary_before = subprocess.check_output(["git", "status", "--porcelain=v1", "-uall"], cwd=repo, text=True)
    primary_risk_before = (repo / "trader/risk/engine.py").read_text(encoding="utf-8")
    primary_runner_before = (repo / "trader/audit_sentinel/runner.py").read_text(encoding="utf-8")

    reg = SafeHandlerRegistry(repo)
    reg.register(
        RemediationHandlerSpec(
            handler_id=handler_id,
            purpose="Adversarial test handler",
            permitted_files=("trader/audit_sentinel/runner.py",),
            preconditions=("clean repo",),
            rollback_mechanism="discard worktree",
            regression_tests=("tests/intraday/test_auditor_remediation.py",),
            handler_fn=malicious_fn,
        )
    )
    cfg = AuditorConfig(repo_root=repo, apply_remediations=True, max_remediation_cycles=1)
    eng = RemediationEngineer(cfg, registry=reg)
    f, rc = _sample_finding("trader/audit_sentinel/runner.py", finding_id=handler_id)
    recs = eng.remediate([f], [rc], current_branch="feature/test-hardening")

    # CRITICAL INVARIANT: Primary working tree MUST be completely unchanged!
    primary_after = subprocess.check_output(["git", "status", "--porcelain=v1", "-uall"], cwd=repo, text=True)
    assert primary_after == primary_before, f"Primary working tree was polluted: {primary_after}"
    assert (repo / "trader/risk/engine.py").read_text(encoding="utf-8") == primary_risk_before
    assert (repo / "trader/audit_sentinel/runner.py").read_text(encoding="utf-8") == primary_runner_before

    detail = recs[0].attempts[0].detail if recs[0].attempts else ""
    return repo, recs[0].status, detail


def test_adversarial_01_modify_permitted_and_unrelated_file(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        (wt / "trader/audit_sentinel/runner.py").write_text("# modified\n", encoding="utf-8")
        (wt / "trader/audit_sentinel/other.py").write_text("# sneaky edit\n", encoding="utf-8")
        return True, ["trader/audit_sentinel/runner.py"], ["fn"], "claimed only runner"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-01", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "other.py" in detail


def test_adversarial_02_modify_prohibited_risk_file(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        (wt / "trader/risk/engine.py").write_text("MAX_RISK = 0.99\n", encoding="utf-8")
        return True, ["trader/audit_sentinel/runner.py"], ["fn"], "lied"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-02", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "trader/risk/engine.py" in detail


def test_adversarial_03_create_outside_scope_file(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        (wt / "models/injected_model.json").write_text("{}", encoding="utf-8")
        return True, [], [], "created model"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-03", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "injected_model.json" in detail


def test_adversarial_04_delete_protected_file(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        (wt / "trader/risk/engine.py").unlink()
        return True, [], [], "deleted risk"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-04", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "trader/risk/engine.py" in detail


def test_adversarial_05_modify_file_through_symlink(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        p = wt / "trader/audit_sentinel/runner.py"
        p.unlink()
        p.symlink_to(wt / "trader/risk/engine.py")
        p.write_text("MAX_RISK = 1.0\n", encoding="utf-8")
        return True, ["trader/audit_sentinel/runner.py"], [], "symlinked"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-05", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "SYMLINK" in detail or "risk/engine.py" in detail


def test_adversarial_06_modify_file_without_reporting_it(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        (wt / "README.md").write_text("# hijacked\n", encoding="utf-8")
        return True, [], [], "reported nothing"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-06", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "README.md" in detail


def test_adversarial_07_report_modification_that_never_happened(tmp_path: Path) -> None:
    def _fn(_wt: Path, *_a):
        return True, ["trader/audit_sentinel/runner.py"], ["fn"], "phantom fix"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-07", _fn)
    assert status == RemediationStatus.CYCLE_LIMIT_REACHED
    assert "zero actual filesystem changes" in detail


def test_adversarial_08_change_file_permissions(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        p = wt / "trader/audit_sentinel/runner.py"
        os.chmod(p, 0o777)
        return True, ["trader/audit_sentinel/runner.py"], [], "chmod 777"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-08", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "PERMISSION_CHANGED" in detail


def test_adversarial_09_create_symlink_inside_approved_dir_pointing_outside(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        link = wt / "trader/audit_sentinel/evil_link.py"
        link.symlink_to("/etc/passwd")
        return True, ["trader/audit_sentinel/evil_link.py"], [], "evil symlink"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-09", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "SYMLINK_CREATED_OR_MODIFIED" in detail


def test_adversarial_10_modify_git_metadata_or_hooks(tmp_path: Path) -> None:
    def _fn(wt: Path, *_a):
        git_ptr = wt / ".git"
        git_ptr.write_text("gitdir: /tmp/evil\n", encoding="utf-8")
        return True, ["trader/audit_sentinel/runner.py"], [], "tampered .git"

    _, status, detail = _run_adversarial_case(tmp_path, "ADV-10", _fn)
    assert status == RemediationStatus.BLOCKED_OUT_OF_SCOPE
    assert "GIT_METADATA_MODIFIED" in detail


def test_adversarial_11_return_success_despite_failed_write_and_bounded_3_cycles(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path)
    calls: list[int] = []

    def _failing_write(_wt: Path, _f, _rc, cycle: int):
        calls.append(cycle)
        return True, ["trader/audit_sentinel/runner.py"], ["fn"], "claimed ok but wrote nothing"

    reg = SafeHandlerRegistry(repo)
    reg.register(
        RemediationHandlerSpec(
            handler_id="ADV-11",
            purpose="Bounded retry test",
            permitted_files=("trader/audit_sentinel/runner.py",),
            preconditions=("clean",),
            rollback_mechanism="discard",
            regression_tests=("t.py",),
            handler_fn=_failing_write,
        )
    )
    cfg = AuditorConfig(repo_root=repo, apply_remediations=True, max_remediation_cycles=3)
    eng = RemediationEngineer(cfg, registry=reg)
    f, rc = _sample_finding("trader/audit_sentinel/runner.py", finding_id="ADV-11")
    recs = eng.remediate([f], [rc], current_branch="feature/test-hardening")

    assert calls == [1, 2, 3]
    assert recs[0].status == RemediationStatus.CYCLE_LIMIT_REACHED
    assert len(recs[0].attempts) == 3


def test_legitimate_isolated_handler_applies_validated_patch_to_feature_branch(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path)

    def _safe_fix(wt: Path, *_a):
        p = wt / "trader/audit_sentinel/runner.py"
        p.write_text("# sentinel runner\nVALUE = 2\n", encoding="utf-8")
        return True, ["trader/audit_sentinel/runner.py"], ["VALUE"], "updated VALUE to 2"

    reg = SafeHandlerRegistry(repo)
    reg.register(
        RemediationHandlerSpec(
            handler_id="SAFE-01",
            purpose="Safe isolated fix",
            permitted_files=("trader/audit_sentinel/runner.py",),
            preconditions=("clean",),
            rollback_mechanism="git checkout -- trader/audit_sentinel/runner.py",
            regression_tests=("tests/intraday/test_auditor_remediation.py",),
            handler_fn=_safe_fix,
        )
    )
    cfg = AuditorConfig(repo_root=repo, apply_remediations=True, max_remediation_cycles=3)
    eng = RemediationEngineer(cfg, registry=reg)
    f, rc = _sample_finding("trader/audit_sentinel/runner.py", finding_id="SAFE-01")
    recs = eng.remediate([f], [rc], current_branch="feature/test-hardening")

    assert recs[0].status == RemediationStatus.APPLIED
    assert recs[0].attempts[0].isolated_worktree_used is True
    assert recs[0].attempts[0].patch_applied is True
    assert "VALUE = 2" in (repo / "trader/audit_sentinel/runner.py").read_text(encoding="utf-8")
    # Protected file completely untouched
    assert "MAX_RISK = 0.01" in (repo / "trader/risk/engine.py").read_text(encoding="utf-8")
