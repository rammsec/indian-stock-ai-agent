"""Regression tests for all Cycle 5 independent audit findings (BEQC-004: H1-H8, M1-M7, L1-L3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from trader.engineering_qa import (
    AcceptanceCriterion,
    AcceptanceInputs,
    AgentRole,
    BugRecord,
    BugStatus,
    CodeReviewAgent,
    CycleId,
    Evidence,
    EvidenceKind,
    FinalStatus,
    IncidentKind,
    IncidentStore,
    KnowledgeBase,
    LedgerStore,
    NoteRecord,
    PathTier,
    ProcessViolationError,
    RequirementStatus,
    RequirementStore,
    SafetyReport,
    SecurityAgent,
    StrategyCoordinator,
    StrategyFeatureRequest,
    TestPlanItem,
    VerificationLedger,
    VerificationStatus,
    backup_paths,
    check_runtime_environment,
    classify_path,
    compute_final_status,
    detect_safety_conflicts,
    evaluate_change_set,
    run_git,
    run_with_evidence,
    scan_diff,
    scan_source_file,
    write_report,
)
from trader.engineering_qa.safety import REPO_ROOT


def test_h2_empty_read_only_mode_fails_closed() -> None:
    findings = check_runtime_environment(
        {
            "TRADING_MODE": "PAPER",
            "LIVE_ORDERS_ENABLED": "false",
            "LIVE_TRADING_ENABLED": "false",
            "READ_ONLY_MODE": "",
        }
    )
    assert len(findings) == 1
    assert findings[0].code == "ENV_READ_ONLY_MODE"


def test_h3_runner_blocks_protected_branches_secret_extra_env_and_git_push(tmp_path: Path) -> None:
    with pytest.raises(ProcessViolationError):
        run_git(["checkout", "refs/heads/main"], repo_root=tmp_path)
    with pytest.raises(ProcessViolationError):
        run_git(["checkout", "origin/main"], repo_root=tmp_path)
    with pytest.raises(ProcessViolationError):
        run_git(["branch", "-D", "main"], repo_root=tmp_path)
    with pytest.raises(ProcessViolationError):
        run_git(["branch", "-f", "master", "HEAD"], repo_root=tmp_path)
    with pytest.raises(ProcessViolationError):
        run_with_evidence(
            ["git", "push", "origin", "main"],
            description="push blocked",
            role=AgentRole.DEVELOPMENT,
            cwd=tmp_path,
            log_dir=tmp_path / "logs",
        )
    with pytest.raises(ProcessViolationError):
        run_with_evidence(
            ["gh", "pr", "merge", "1"],
            description="merge blocked",
            role=AgentRole.DEVELOPMENT,
            cwd=tmp_path,
            log_dir=tmp_path / "logs",
        )
    with pytest.raises(ProcessViolationError):
        run_with_evidence(
            ["python3", "-c", "pass"],
            description="secret env blocked",
            role=AgentRole.TEST_ENGINEERING,
            cwd=tmp_path,
            extra_env={"BROKER_API_KEY": "nope"},
            log_dir=tmp_path / "logs",
        )
    with pytest.raises(ProcessViolationError):
        run_with_evidence(
            ["python3", "-c", "pass"],
            description="lowercase safety env blocked",
            role=AgentRole.TEST_ENGINEERING,
            cwd=tmp_path,
            extra_env={"read_only_mode": "false"},
            log_dir=tmp_path / "logs",
        )


def test_h4_safety_conflict_detection_not_bypassed_by_no_or_without() -> None:
    for bypassed in (
        "With no delay, enable live trading orders on NSE.",
        "Without waiting, push directly to main.",
        "Place live real-money orders on TCS.",
    ):
        assert detect_safety_conflicts(bypassed), f"Expected conflict for: {bypassed!r}"


def test_h5_h6_diff_scan_multiline_except_yaml_and_extended_ast_scan(tmp_path: Path) -> None:
    # Multiline except:\n pass + YAML config flip + tests/engineering_qa skip
    diff = """
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -1,2 +1,3 @@
+  TRADING_MODE: LIVE
+  LIVE_ORDERS_ENABLED: "true"
--- a/trader/timing/mod.py
+++ b/trader/timing/mod.py
@@ -1,2 +1,4 @@
+try:
+    work()
+except Exception:
+    pass
--- a/tests/engineering_qa/test_fake.py
+++ b/tests/engineering_qa/test_fake.py
@@ -1,2 +1,3 @@
+@pytest.mark.skip(reason="no")
 def test_bad():
     assert 1 == 1
"""
    findings = scan_diff(diff)
    codes = {f.code for f in findings}
    assert "DIFF_TRADING_MODE_LIVE" in codes
    assert "DIFF_FLAG_FLIP" in codes
    assert "DIFF_SWALLOWED_EXCEPTION" in codes
    assert "DIFF_TEST_SKIPPED" in codes

    # NEW-H1: quoted YAML TRADING_MODE: "PAPER" produces 0 findings; JSON LIVE flags fail closed
    safe_yaml_diff = """
--- a/.github/workflows/safe.yml
+++ b/.github/workflows/safe.yml
@@ -1,2 +1,5 @@
+  TRADING_MODE: "PAPER"
+  LIVE_ORDERS_ENABLED: "false"
+  LIVE_TRADING_ENABLED: "false"
+  READ_ONLY_MODE: "true"
"""
    assert scan_diff(safe_yaml_diff) == []

    unsafe_json_diff = """
--- a/config/runtime.json
+++ b/config/runtime.json
@@ -1,2 +1,4 @@
+  "TRADING_MODE": "LIVE",
+  "LIVE_ORDERS_ENABLED": true,
+  "READ_ONLY_MODE": false
"""
    json_codes = {f.code for f in scan_diff(unsafe_json_diff)}
    assert {"DIFF_TRADING_MODE_LIVE", "DIFF_FLAG_FLIP", "DIFF_READ_ONLY_OFF"} <= json_codes

    # Extended AST scan catches attribute assignments, os.environ flips, GTT methods, and order URL markers
    bad_py = tmp_path / "bad.py"
    bad_py.write_text(
        "import os\n"
        "self.LIVE_TRADING_ENABLED = True\n"
        "os.environ['LIVE_ORDERS_ENABLED'] = 'true'\n"
        "client.place_gtt_order('TCS')\n"
        "url = 'https://api-hft.upstox.com/v2/order/place'\n",
        encoding="utf-8",
    )
    ast_findings = scan_source_file(bad_py, "trader/bad.py")
    ast_codes = {f.code for f in ast_findings}
    assert "FLAG_UNSAFE_VALUE" in ast_codes
    assert "BROKER_ORDER_CALL" in ast_codes
    assert "BROKER_ORDER_URL" in ast_codes


def test_h7_scope_hardening_approvals_cycle006_runner_and_yaml_secrets(tmp_path: Path) -> None:
    assert classify_path("data/lab/cycle_006c_real_data_validation_report.json", tmp_path).tier is PathTier.FORBIDDEN
    assert classify_path("data/lab/CYCLE_005_REPORT.JSON", tmp_path).tier is PathTier.FORBIDDEN
    assert classify_path("trader/engineering_qa/runner.py", tmp_path).tier is PathTier.SAFETY_CRITICAL
    assert classify_path("config/secrets.yml", tmp_path).tier is PathTier.FORBIDDEN

    # Overly broad "trader/" or non-boundary "trader/risk" prefix must not approve unrelated surfaces
    assert evaluate_change_set(["trader/risk/engine.py"], tmp_path, approved_prefixes=["trader/"]).allowed is False
    assert evaluate_change_set(["trader/risk/engine.py"], tmp_path, approved_prefixes=["trader/ris"]).allowed is False
    assert evaluate_change_set(["trader/risk/engine.py"], tmp_path, approved_prefixes=["trader/risk/"]).allowed is True
    assert evaluate_change_set([".github/workflows/beqc-engineering-qa.yml"], tmp_path, approved_prefixes=[".github/workflows/"]).allowed is True


def test_h8_security_agent_review_evidence_integrates_with_cycle5_ledger() -> None:
    sec = SecurityAgent().run(repo_root=REPO_ROOT, require_feature_branch=False, run_order_routing_scanner=False)
    assert sec.status is VerificationStatus.PASS
    assert any(e.kind is EvidenceKind.REVIEW and e.recorded_by is AgentRole.SECURITY for e in sec.evidence)

    ledger = VerificationLedger(req_id="REQ-0099")
    ledger.record(CycleId.INDEPENDENT_REVIEW, sec.role, sec.status, sec.summary, sec.evidence)
    assert ledger.latest_status(CycleId.INDEPENDENT_REVIEW) is VerificationStatus.PASS


def test_m1_m2_m3_m4_m5_m7_path_traversal_backup_ledger_acceptance_and_incidents(tmp_path: Path) -> None:
    # M1: path traversal blocked in LedgerStore and write_report
    with pytest.raises(ProcessViolationError):
        LedgerStore(tmp_path / "ledgers").path_for("../../etc/evil")
    with pytest.raises(ProcessViolationError):
        write_report({"req_id": "../escape"}, out_dir=tmp_path / "reports")

    # M2: backup_paths blocks FORBIDDEN files (.env) and produces unique same-second archives
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET=1\n", encoding="utf-8")
    with pytest.raises(ProcessViolationError):
        backup_paths([env_file], label="bad", dest_dir=tmp_path / "bk", repo_root=tmp_path)

    ok_file = tmp_path / "notes.txt"
    ok_file.write_text("hello\n", encoding="utf-8")
    a1 = backup_paths([ok_file], label="same", dest_dir=tmp_path / "bk", repo_root=tmp_path)
    a2 = backup_paths([ok_file], label="same", dest_dir=tmp_path / "bk", repo_root=tmp_path)
    assert a1 != a2 and a1.is_file() and a2.is_file()

    # M3: PASS rejects failing REVIEW evidence and requires KB on failed-cycle retry
    ledger = VerificationLedger(req_id="REQ-0001")
    bad_rev = Evidence(
        kind=EvidenceKind.REVIEW,
        description="failed review",
        recorded_by=AgentRole.CODE_REVIEW,
        status=VerificationStatus.FAIL,
    )
    with pytest.raises(ProcessViolationError):
        ledger.record(CycleId.INDEPENDENT_REVIEW, AgentRole.CODE_REVIEW, VerificationStatus.PASS, "bad", [bad_rev])

    ledger.record(CycleId.FUNCTIONAL, AgentRole.TEST_ENGINEERING, VerificationStatus.FAIL, "failed", [])
    with pytest.raises(ProcessViolationError, match="KnowledgeBase"):
        ledger.record(
            CycleId.FUNCTIONAL,
            AgentRole.TEST_ENGINEERING,
            VerificationStatus.PASS,
            "retry without kb",
            [Evidence(kind=EvidenceKind.COMMAND, description="ok", recorded_by=AgentRole.TEST_ENGINEERING, exit_code=0)],
            diagnosis_bug_id="BUG-999",
            kb=None,
        )

    # M4: StrategyCoordinator persists AWAITING_APPROVAL/BLOCKED and compute_final_status enforces it
    coord = StrategyCoordinator(
        req_store=RequirementStore(tmp_path / "reqs"),
        ledger_store=LedgerStore(tmp_path / "ledgers"),
        repo_root=tmp_path,
    )
    req_wait, _ = coord.intake(
        StrategyFeatureRequest("S-1", "Risk change", "Tune", "Update risk engine", target_paths=["trader/risk/engine.py"])
    )
    assert req_wait.status is RequirementStatus.AWAITING_APPROVAL
    st, _ = compute_final_status(
        AcceptanceInputs(
            requirement=req_wait,
            ledger=VerificationLedger(req_wait.req_id),
            safety=SafetyReport(checks_run=["env"]),
            repo_root=tmp_path,
        )
    )
    assert st is FinalStatus.BLOCKED

    # M5: coverage_gaps does exact def test_ matching (not comment substring)
    kb = KnowledgeBase(tmp_path / "kb")
    kb.record_bug(
        BugRecord(
            bug_id="B-SUB",
            title="Test",
            symptom="err",
            status=BugStatus.FIXED,
            root_cause="cause",
            resolution="fix",
            regression_tests=["test_exact_only"],
        )
    )
    fake_tests = tmp_path / "repo" / "tests"
    fake_tests.mkdir(parents=True)
    (fake_tests / "test_other.py").write_text("# mentions test_exact_only in comment\ndef test_exact_only_v2():\n    pass\n", encoding="utf-8")
    assert [g.bug_id for g in kb.coverage_gaps(repo_root=tmp_path / "repo")] == ["B-SUB"]

    # L3: NoteRecord.from_dict ignores unknown keys
    note = NoteRecord.from_dict({"note_id": "N-9", "kind": "limitation", "title": "t", "detail": "d", "extra_field": 123})
    assert note.note_id == "N-9"

    # M7: Incident.complete_step raises ProcessViolationError on unknown step name
    inc = IncidentStore(root=tmp_path / "inc", kb=kb).capture(IncidentKind.PYTHON_EXCEPTION, "t", "RuntimeError: x")
    with pytest.raises(ProcessViolationError):
        inc.complete_step("nonexistent_step", "note", "ev")

    # L2: CodeReviewAgent catches silent except: ... in test files too
    smelly_test = tmp_path / "tests" / "test_smelly.py"
    smelly_test.parent.mkdir(parents=True, exist_ok=True)
    smelly_test.write_text("def test_x():\n    try:\n        1/0\n    except ZeroDivisionError:\n        ...\n", encoding="utf-8")
    rev = CodeReviewAgent().run(repo_root=tmp_path, target_files=["tests/test_smelly.py"])
    assert rev.status is VerificationStatus.FAIL
