"""Isolated simulation tests for AutonomousOpsSupervisor (all 18 required scenarios)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from scripts.publish_soak_status import build_status_payload
from trader.config import IST_TZ
from trader.timing.autonomous_ops_supervisor import (
    AutonomousOpsSupervisor,
    OperatingMode,
    RecoveryAction,
    assert_supervisor_paper_only,
)

SYMBOLS = ("RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE")


def test_immutable_paper_only_safety_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TRADING_MODE", "LIVE")
    with pytest.raises(RuntimeError, match="SAFETY_VIOLATION"):
        assert_supervisor_paper_only()
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("LIVE_ORDERS_ENABLED", "true")
    with pytest.raises(RuntimeError, match="SAFETY_VIOLATION"):
        AutonomousOpsSupervisor(session_id="s1", session_dir=tmp_path, symbols=SYMBOLS)


def test_network_recovery_backoff_resubscribe_and_retry_limit(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="net-sim", session_dir=tmp_path, symbols=SYMBOLS, max_recovery_attempts=3)
    t0 = datetime(2026, 12, 15, 10, 0, 0, tzinfo=IST_TZ)

    # Attempt 1: transient failure (reconnect ok, resubscribe ok, fresh ticks ok) -> recovered
    resub_syms = []
    r1 = sup.handle_network_failure(
        now_ist=t0,
        reconnect_fn=lambda: True,
        resubscribe_fn=lambda syms: (resub_syms.extend(syms) or True),
        verify_fresh_ticks_fn=lambda: True,
    )
    assert r1.recovered is True
    assert r1.backoff_seconds == 1.0
    assert tuple(resub_syms) == SYMBOLS

    # Attempts 2 & 3 fail fresh ticks; Attempt 4 within 30m triggers DEGRADED_SAFE_MODE
    r2 = sup.handle_network_failure(
        now_ist=t0 + timedelta(minutes=2),
        reconnect_fn=lambda: True,
        resubscribe_fn=lambda s: True,
        verify_fresh_ticks_fn=lambda: False,
    )
    r3 = sup.handle_network_failure(
        now_ist=t0 + timedelta(minutes=4),
        reconnect_fn=lambda: False,
        resubscribe_fn=lambda s: False,
        verify_fresh_ticks_fn=lambda: False,
    )
    r4 = sup.handle_network_failure(
        now_ist=t0 + timedelta(minutes=6),
        reconnect_fn=lambda: True,
        resubscribe_fn=lambda s: True,
        verify_fresh_ticks_fn=lambda: True,
    )
    assert r2.backoff_seconds == 2.0 and r2.recovered is False
    assert r3.backoff_seconds == 4.0 and r3.recovered is False
    assert r4.action == RecoveryAction.ENTER_DEGRADED_SAFE_MODE
    assert sup.operating_mode == OperatingMode.DEGRADED_SAFE_MODE


def test_agent_timeout_isolation_never_restarts_healthy_session(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="agt-sim", session_dir=tmp_path, symbols=SYMBOLS, max_recovery_attempts=3)
    t0 = datetime(2026, 12, 15, 10, 15, 0, tzinfo=IST_TZ)
    for i in range(4):
        out = sup.handle_agent_timeout(agent_name="technical_agent", now_ist=t0 + timedelta(minutes=i), timeout_sec=1.5)
    assert out.action == RecoveryAction.NO_RESTART_HEALTHY_SESSION
    assert sup.operating_mode == OperatingMode.NORMAL
    assert "technical_agent" in sup._isolated_agents


def test_worker_crash_safety_checks_idempotency_and_restart_loop_prevention(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="wkr-sim", session_dir=tmp_path, symbols=SYMBOLS, max_recovery_attempts=3)
    t0 = datetime(2026, 12, 15, 11, 0, 0, tzinfo=IST_TZ)
    restarted = []

    # Blocked when previous PID alive / lock invalid / ledger corrupt / non-idempotent checkpoint
    b1 = sup.handle_worker_crash(
        now_ist=t0,
        previous_pid_alive=True,
        lock_owner_valid=False,
        ledger_integrity_ok=False,
        preflight_ok=True,
        checkpoint_idempotent=False,
        restart_fn=lambda: (restarted.append(1) or True),
    )
    assert b1.action == RecoveryAction.BLOCKED_SAFETY_CHECK
    assert b1.recovered is False
    assert len(restarted) == 0

    # Allowed when all 5 safety checks pass
    ok1 = sup.handle_worker_crash(
        now_ist=t0 + timedelta(minutes=2),
        previous_pid_alive=False,
        lock_owner_valid=True,
        ledger_integrity_ok=True,
        preflight_ok=True,
        checkpoint_idempotent=True,
        restart_fn=lambda: (restarted.append(1) or True),
    )
    assert ok1.action == RecoveryAction.SAFE_RESTART_AFTER_CHECKS
    assert ok1.recovered is True
    assert len(restarted) == 1

    # 3rd attempt ok, 4th within 30m triggers restart-loop prevention
    sup.handle_worker_crash(
        now_ist=t0 + timedelta(minutes=4),
        previous_pid_alive=False,
        lock_owner_valid=True,
        ledger_integrity_ok=True,
        preflight_ok=True,
        checkpoint_idempotent=True,
        restart_fn=lambda: True,
    )
    loop_stop = sup.handle_worker_crash(
        now_ist=t0 + timedelta(minutes=6),
        previous_pid_alive=False,
        lock_owner_valid=True,
        ledger_integrity_ok=True,
        preflight_ok=True,
        checkpoint_idempotent=True,
        restart_fn=lambda: (restarted.append(99) or True),
    )
    assert loop_stop.action == RecoveryAction.ENTER_DEGRADED_SAFE_MODE
    assert 99 not in restarted


def test_quarantine_corrupt_artefact_preserves_evidence(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="qrn-sim", session_dir=tmp_path, symbols=SYMBOLS)
    bad = tmp_path / "corrupt_bars.json"
    bad.write_text("{broken", encoding="utf-8")
    out = sup.quarantine_corrupt_artefact(
        artefact_path=bad, reason="INVALID_JSON", now_ist=datetime(2026, 12, 15, 11, 10, 0, tzinfo=IST_TZ)
    )
    assert out.recovered is True
    assert out.action == RecoveryAction.QUARANTINE_ARTEFACT
    assert len(list((tmp_path / "quarantine").glob("*corrupt_bars.json"))) == 1


def test_inactivity_watchdog_30m_and_60m_no_forced_trades(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="inact-sim", session_dir=tmp_path, symbols=SYMBOLS)
    t_last = datetime(2026, 12, 15, 9, 30, 0, tzinfo=IST_TZ)

    # 15m -> no trigger
    assert (
        sup.evaluate_inactivity_watchdog(
            now_ist=t_last + timedelta(minutes=15),
            last_entry_ts_ist=t_last,
            ticks_fresh=True,
            bars_1m_count=75,
            bars_5m_count=15,
            ml_scorer_active=True,
            agent_summaries={},
            council_decisions=[],
            gate_rejections={},
        )
        is None
    )

    # 30m -> DIAGNOSTIC_30M
    r30 = sup.evaluate_inactivity_watchdog(
        now_ist=t_last + timedelta(minutes=31),
        last_entry_ts_ist=t_last,
        ticks_fresh=True,
        bars_1m_count=150,
        bars_5m_count=30,
        ml_scorer_active=True,
        agent_summaries={},
        council_decisions=[],
        gate_rejections={"vwap_stretch": 4},
    )
    assert r30 is not None
    assert r30["review_level"] == "DIAGNOSTIC_30M"
    assert r30["classification"] == "SAFETY_GATE_FILTERED"
    assert r30["forced_trade_attempted"] is False
    assert r30["execution_rules_modified"] is False

    # 60m -> FULL_REVIEW_60M with stale ticks
    r60 = sup.evaluate_inactivity_watchdog(
        now_ist=t_last + timedelta(minutes=61),
        last_entry_ts_ist=t_last,
        ticks_fresh=False,
        bars_1m_count=150,
        bars_5m_count=30,
        ml_scorer_active=True,
        agent_summaries={},
        council_decisions=[],
        gate_rejections={},
    )
    assert r60 is not None
    assert r60["review_level"] == "FULL_REVIEW_60M"
    assert r60["classification"] == "DATA_OR_TIMING_ISSUE"
    assert r60["forced_trade_attempted"] is False


def test_counterfactual_separation_eod_learning_and_status_reporting(tmp_path: Path) -> None:
    session_dir = tmp_path / "2026-12-15"
    sup = AutonomousOpsSupervisor(session_id="eod-sim", session_dir=session_dir, symbols=SYMBOLS)
    ts = datetime(2026, 12, 15, 11, 0, 0, tzinfo=IST_TZ)

    cf = sup.record_counterfactual(
        symbol="BIRLACABLE",
        timestamp_ist=ts,
        market_price=200.0,
        price_source="upstox_1m_close",
        proposed_direction="SHORT",
        entry_condition="ORB_BREAKOUT_DOWN",
        invalidation_price=204.0,
        target_price=190.0,
        supporting_evidence=["Technical=BEARISH", "Candle=BEARISH"],
        contradictory_evidence=["VWAP_STRETCH"],
        blocking_gate="VWAP_ANTI_CHASE",
        agreeing_agents=["technical_agent", "bear_agent"],
        disagreeing_agents=[],
    )
    assert cf["execution_class"] == "COUNTERFACTUAL_SHADOW_ONLY"
    assert cf["is_actual_paper_fill"] is False

    eod = sup.generate_eod_learning_report(
        actual_trades=[],
        agent_summaries={"technical_agent": {"invocations": 10, "errors": 0}},
        council_decisions=[{"council_posture": "NEUTRAL"}, {"council_posture": "NEUTRAL"}],
        subsequent_prices={"BIRLACABLE": 192.0},
    )
    assert eod["actual_paper_trades_count"] == 0
    assert eod["counterfactual_evaluation"]["missed_opportunities"] == 1
    assert eod["auto_promoted_changes"] == 0
    assert all(p["auto_promoted"] is False for p in eod["improvement_proposals"])
    assert "counterfactual_recommendations.jsonl" in eod["artefact_checksums"]

    # Verify publish_soak_status surfaces ops supervisor + stale telemetry check
    stale_saved = (datetime.now(IST_TZ) - timedelta(minutes=25)).isoformat()
    (session_dir / "session_checkpoint.json").write_text(
        json.dumps({"stage": "AUTONOMOUS_ALLOW_LONG", "ticks_observed": 500, "completed_1m_bars": 20, "trade_count": 0, "saved_at_ist": stale_saved}),
        encoding="utf-8",
    )
    payload = build_status_payload(
        job_name="TestJob",
        session_date="2026-12-15",
        phase="RUNNING",
        provider="upstox",
        profile="ORB_BREAKOUT",
        symbols=list(SYMBOLS),
        capital_inr=50000.0,
        soak_root=tmp_path,
        session_dir=session_dir,
        log_file=None,
        preflight_json_path=None,
        pid=None,
        exit_code=None,
        note="test",
        observation_only=False,
        dry_run=False,
        heartbeat_seq=1,
    )
    rt = payload["runtime_health"]
    assert rt["telemetry_fresh"] is False  # 25m old checkpoint must NOT report fresh
    assert rt["ops_supervisor_summary"]["counterfactual_count"] == 1
    assert rt["actual_paper_entries"] == 0
