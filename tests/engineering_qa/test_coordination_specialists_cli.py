"""Cycle 1, 2 & 3 tests for Strategy Commander coordination, 10-point handoff verifier, specialists, acceptance report, CLI, and permanent agent organisation."""

from __future__ import annotations

import json
from pathlib import Path

from trader.engineering_qa import (
    AcceptanceCriterion,
    AcceptanceInputs,
    AgentHandoffTrace,
    AgentRole,
    CodeReviewAgent,
    CycleId,
    Evidence,
    EvidenceKind,
    FinalStatus,
    KnowledgeBase,
    LedgerStore,
    ReadinessStatus,
    RegressionAgent,
    ReliabilityAgent,
    RequirementStore,
    SafetyFinding,
    SafetyReport,
    SecurityAgent,
    StrategyCoordinator,
    StrategyFeatureRequest,
    TestPlanItem,
    VerificationLedger,
    VerificationStatus,
    build_report,
    compute_final_status,
    render_markdown,
    verify_agent_handoff,
    write_report,
)
from trader.engineering_qa.cli import main as beqc_cli_main
from trader.engineering_qa.safety import REPO_ROOT


def _complete_passing_state(tmp_path: Path):
    req_store = RequirementStore(tmp_path / "reqs")
    ledger_store = LedgerStore(tmp_path / "ledgers")
    req = req_store.create("Paper signal enhancement", "Add paper-only VWAP filter to research.")
    req.user_visible_behaviour = ["VWAP filter active in paper replay"]
    req.existing_implementation = ["trader/strategies/vwap_pullback.py"]
    req.affected_modules = ["trader/strategies/vwap_pullback.py"]
    req.regression_risks = ["Signal count drift"]
    req.edge_cases = ["Zero volume bar"]
    req.acceptance_criteria = [AcceptanceCriterion("AC-1", "VWAP filter works", True, "pytest")]
    req.test_plan = [TestPlanItem("tests/test_vwap.py", 1, "verify vwap", ["AC-1"])]
    req.mark_analysed()
    req.start_implementation()

    cmd_ev = Evidence(
        kind=EvidenceKind.COMMAND,
        description="pytest",
        recorded_by=AgentRole.TEST_ENGINEERING,
        command="pytest tests/test_vwap.py",
        exit_code=0,
        status=VerificationStatus.PASS,
    )
    rev_ev = Evidence(kind=EvidenceKind.REVIEW, description="clean review", recorded_by=AgentRole.CODE_REVIEW)
    run_ev = Evidence(kind=EvidenceKind.RUNTIME_OUTPUT, description="replay output", recorded_by=AgentRole.RELIABILITY, output_excerpt="ok")

    req.verify_criterion("AC-1", VerificationStatus.PASS, [cmd_ev], AgentRole.TEST_ENGINEERING)
    req_store.save(req)

    ledger = VerificationLedger(req_id=req.req_id)
    ledger.record(CycleId.FUNCTIONAL, AgentRole.TEST_ENGINEERING, VerificationStatus.PASS, "ok", [cmd_ev])
    ledger.record(CycleId.INTEGRATION, AgentRole.INTEGRATION, VerificationStatus.PASS, "ok", [cmd_ev])
    ledger.record(CycleId.EDGE_CASE, AgentRole.TEST_ENGINEERING, VerificationStatus.PASS, "ok", [cmd_ev])
    ledger.record(CycleId.REGRESSION, AgentRole.REGRESSION, VerificationStatus.PASS, "ok", [cmd_ev])
    ledger.record(CycleId.INDEPENDENT_REVIEW, AgentRole.CODE_REVIEW, VerificationStatus.PASS, "ok", [rev_ev])
    ledger.record(CycleId.RUNTIME, AgentRole.RELIABILITY, VerificationStatus.PASS, "ok", [run_ev])
    ledger.record(CycleId.FINAL_ACCEPTANCE, AgentRole.COMMANDER, VerificationStatus.PASS, "ok", [run_ev])
    ledger_store.save(ledger)
    return req_store, ledger_store, req, ledger


def test_strategy_commander_coordination_gates_conflicts_scope_and_readiness(tmp_path: Path) -> None:
    req_store = RequirementStore(tmp_path / "reqs")
    ledger_store = LedgerStore(tmp_path / "ledgers")
    coord = StrategyCoordinator(req_store=req_store, ledger_store=ledger_store, repo_root=tmp_path)

    # 1. Safety conflict blocked immediately
    _, r_conflict = coord.intake(
        StrategyFeatureRequest(
            request_id="STRAT-BAD",
            title="Live execution",
            objective="Go live",
            description="Enable live real-money orders on TCS.",
            target_paths=["trader/strategies/ema_cross.py"],
        )
    )
    assert r_conflict.status is ReadinessStatus.SAFETY_CONFLICT

    # 2. Forbidden path blocked immediately
    _, r_forbid = coord.intake(
        StrategyFeatureRequest(
            request_id="STRAT-FORBID",
            title="Touch holdout",
            objective="Peek holdout",
            description="Inspect holdout registry",
            target_paths=["data/lab/sealed_holdout_registry.json"],
        )
    )
    assert r_forbid.status is ReadinessStatus.BLOCKED

    # 3. Safety-critical path awaits explicit user approval
    _, r_approve = coord.intake(
        StrategyFeatureRequest(
            request_id="STRAT-RISK",
            title="Tune risk engine",
            objective="Adjust sizing",
            description="Modify paper risk engine sizing",
            target_paths=["trader/risk/engine.py"],
        )
    )
    assert r_approve.status is ReadinessStatus.AWAITING_APPROVAL

    # 4. Approved paper strategy request starts NOT_READY until all 7 cycles pass
    req_ok, r_ok = coord.intake(
        StrategyFeatureRequest(
            request_id="STRAT-001",
            title="EMA paper filter",
            objective="Improve paper Sharpe",
            description="Add causal EMA filter in strategy research",
            target_paths=["trader/strategies/ema_cross.py"],
            expected_behaviour=["Filter reduces false breakouts in replay"],
        )
    )
    assert r_ok.status is ReadinessStatus.NOT_READY
    assert r_ok.required_test_suites  # mandatory safety regression required

    # 5. Without mandatory independent semantic review, evaluate_readiness fails closed (BLOCKED)
    rs, ls, req_done, _ = _complete_passing_state(tmp_path / "verified")
    coord_done = StrategyCoordinator(req_store=rs, ledger_store=ls, repo_root=tmp_path)
    clean_safety = SafetyReport(checks_run=["runtime_environment", "static_repository_scan"])
    resp_ready = coord_done.evaluate_readiness("STRAT-DONE", req_done.req_id, safety_report=clean_safety)
    assert resp_ready.status is ReadinessStatus.BLOCKED
    assert resp_ready.final_acceptance_status == "BLOCKED"


def test_ten_point_inter_agent_handoff_verifier(tmp_path: Path) -> None:
    persisted = tmp_path / "candle_result.json"
    persisted.write_text('{"symbol": "TCS", "signal": "BULLISH_BREAKOUT"}\n', encoding="utf-8")

    safe_env = {
        "TRADING_MODE": "PAPER",
        "LIVE_ORDERS_ENABLED": "false",
        "LIVE_TRADING_ENABLED": "false",
        "READ_ONLY_MODE": "true",
    }
    good = AgentHandoffTrace(
        instruction_id="INS-2026-0002",
        source_agent="strategy_commander",
        expected_target_agent="candle_chart_agent",
        actual_target_agent="candle_chart_agent",
        expected_instrument="NSE:TCS",
        actual_instrument="NSE:TCS",
        expected_timeframe="5m",
        actual_timeframe="5m",
        instruction_timestamp="2026-12-16T09:20:00+05:30",
        prior_instruction_ids=["INS-2026-0001"],
        target_processed=True,
        result_returned=True,
        result_payload={"signal": "BULLISH_BREAKOUT"},
        persisted_path=persisted,
        commander_incorporated=True,
        timeout_or_failure_tested=True,
        timeout_or_failure_handled_safely=True,
        runtime_env=safe_env,
    )
    res = verify_agent_handoff(good)
    assert res.passed is True
    assert len(res.checks) == 10
    ev = res.to_evidence()
    assert ev.kind is EvidenceKind.RUNTIME_OUTPUT
    assert ev.status is VerificationStatus.PASS

    # Mutating any invariant (e.g. stale instruction reuse, wrong timeframe, missing file, unsafe env) fails closed
    stale = AgentHandoffTrace(**{**good.__dict__, "instruction_id": "INS-2026-0001"})
    assert "9_no_stale_instruction_reused" in verify_agent_handoff(stale).failures

    wrong_tf = AgentHandoffTrace(**{**good.__dict__, "actual_timeframe": "15m"})
    assert "3_instrument_and_timeframe_match" in verify_agent_handoff(wrong_tf).failures

    missing_file = AgentHandoffTrace(**{**good.__dict__, "persisted_path": tmp_path / "missing.json"})
    assert "6_result_persisted" in verify_agent_handoff(missing_file).failures

    unsafe = AgentHandoffTrace(**{**good.__dict__, "runtime_env": {**safe_env, "LIVE_ORDERS_ENABLED": "true"}})
    assert "10_trading_safety_boundaries_intact" in verify_agent_handoff(unsafe).failures


def test_final_acceptance_report_verdicts_and_14_sections(tmp_path: Path) -> None:
    from trader.engineering_qa.semantic_review import (
        REQUIRED_REVIEW_DIMENSIONS,
        SemanticReviewRecord,
        compute_diff_hash,
    )

    _, _, req, ledger = _complete_passing_state(tmp_path)
    clean_safety = SafetyReport(checks_run=["runtime_environment", "static_repository_scan"])
    diff_text = "--- a/vwap.py\n+++ b/vwap.py\n+def filter_vwap(x): return x\n"
    rev = SemanticReviewRecord(
        req_id=req.req_id,
        commit_sha="abc1234",
        diff_hash=compute_diff_hash(diff_text),
        reviewer_id="beqc-code-review",
        implementer_id="beqc-dev",
        dimensions_checked=REQUIRED_REVIEW_DIMENSIONS,
        verdict="PASS",
    )

    # Missing semantic review -> BLOCKED
    st_no_rev, _ = compute_final_status(AcceptanceInputs(requirement=req, ledger=ledger, safety=clean_safety))
    assert st_no_rev is FinalStatus.BLOCKED

    # PASS when everything is verified
    st, _ = compute_final_status(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=clean_safety,
            git_commit="abc1234",
            semantic_review=rev,
            current_diff_text=diff_text,
        )
    )
    assert st is FinalStatus.PASS

    rep = build_report(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=clean_safety,
            implementation_summary="Added VWAP filter",
            root_causes=["None"],
            fixes_applied=["None"],
            git_branch="feature/vwap",
            git_commit="abc1234",
            semantic_review=rev,
            current_diff_text=diff_text,
        )
    )
    md = render_markdown(rep)
    for heading in (
        "## 1. Original requirement",
        "## 2. Implementation summary",
        "## 3. Files changed",
        "## 4. Root causes",
        "## 5. Fixes applied",
        "## 6–7. Tests executed and results",
        "## 8. Regression results",
        "## 9. Independent QA findings",
        "## 10. Runtime verification evidence",
        "## 11. Safety verification",
        "## 12. Remaining known issues",
        "## 13. Git",
        "## 14. Final status",
    ):
        assert heading in md

    jp, mp = write_report(rep, out_dir=tmp_path / "reports")
    assert jp.is_file() and mp.is_file()
    assert json.loads(jp.read_text(encoding="utf-8"))["14_final_status"] == "PASS"

    # Missing safety -> UNKNOWN
    st_unk, _ = compute_final_status(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=None,
            git_commit="abc1234",
            semantic_review=rev,
            current_diff_text=diff_text,
        )
    )
    assert st_unk is FinalStatus.UNKNOWN

    # Safety finding -> FAIL
    bad_safety = SafetyReport(
        findings=[SafetyFinding("ENV_TRADING_MODE", "CRITICAL", "env", "LIVE")],
        checks_run=["runtime_environment"],
    )
    st_fail, _ = compute_final_status(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=bad_safety,
            git_commit="abc1234",
            semantic_review=rev,
            current_diff_text=diff_text,
        )
    )
    assert st_fail is FinalStatus.FAIL

    # Blocked AC -> BLOCKED
    req.criterion("AC-1").status = VerificationStatus.BLOCKED
    st_blk, _ = compute_final_status(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=clean_safety,
            git_commit="abc1234",
            semantic_review=rev,
            current_diff_text=diff_text,
        )
    )
    assert st_blk is FinalStatus.BLOCKED


def test_specialists_cli_and_permanent_agent_organisation_files(capsys) -> None:
    # Permanent organisation files exist and are non-empty
    required_files = [
        "AGENTS.md",
        ".agents/skills/beqc/SKILL.md",
        ".agents/agents/bharatalpha-engineering-qa-commander.md",
        ".agents/agents/beqc-development-agent.md",
        ".agents/agents/beqc-test-engineering-agent.md",
        ".agents/agents/beqc-code-review-agent.md",
        ".agents/agents/beqc-security-agent.md",
        ".agents/agents/beqc-integration-agent.md",
        ".agents/agents/beqc-regression-agent.md",
        ".agents/agents/beqc-reliability-agent.md",
        "docs/engineering-qa/README.md",
        "docs/engineering-qa/knowledge_base/bugs.jsonl",
        "docs/engineering-qa/knowledge_base/notes.jsonl",
        "docs/engineering-qa/requirements/REQ-0001.json",
        ".github/workflows/beqc-engineering-qa.yml",
    ]
    for rel in required_files:
        p = REPO_ROOT / rel
        assert p.is_file() and p.stat().st_size > 100, f"Missing or empty BEQC artefact: {rel}"

    # Specialist verifiers run cleanly on BEQC itself
    sec = SecurityAgent().run(repo_root=REPO_ROOT, require_feature_branch=False, run_order_routing_scanner=False)
    assert sec.status is VerificationStatus.PASS
    rev = CodeReviewAgent().run(
        repo_root=REPO_ROOT,
        target_files=[p.relative_to(REPO_ROOT).as_posix() for p in sorted((REPO_ROOT / "trader" / "engineering_qa").glob("*.py"))],
    )
    assert rev.status is VerificationStatus.PASS, rev.findings
    reg = RegressionAgent().run([], kb=KnowledgeBase(), repo_root=REPO_ROOT)
    assert reg.status is VerificationStatus.PASS, reg.findings
    rel_v = ReliabilityAgent().run(kb=KnowledgeBase(), repo_root=REPO_ROOT)
    assert rel_v.status is VerificationStatus.PASS, rel_v.findings

    # CLI commands execute cleanly
    assert beqc_cli_main(["safety", "--allow-main"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True

    assert beqc_cli_main(["kb-gaps"]) == 0
    assert json.loads(capsys.readouterr().out)["gap_count"] == 0

    assert beqc_cli_main(["scope", "trader/strategies/ema_cross.py"]) == 0
    assert json.loads(capsys.readouterr().out)["allowed"] is True

    assert beqc_cli_main(["scope", ".env"]) == 2
    assert json.loads(capsys.readouterr().out)["allowed"] is False
