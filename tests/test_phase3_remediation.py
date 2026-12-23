"""Phase 3 Autonomous Engineering Remediation Tests (Fixes 1–7 + Independent Runtime Watchdog)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from scripts.ops_runtime_watchdog import IndependentRuntimeWatchdog
from scripts.publish_soak_status import build_status_payload
from trader.config import IST_TZ
from trader.timing.autonomous_ops_supervisor import (
    AutonomousOpsSupervisor,
    FeedFreshnessState,
    OperatingMode,
    RecoveryAction,
    SupervisorHealth,
    assess_feed_freshness,
    sanitize_error_text,
)

SYMBOLS = ("RELIANCE", "TCS", "ITC", "TATAELXSI", "BIRLACABLE")


# FIX 1: Last-entry vs session_entry_window_start_ist tracking
def test_fix1_inactivity_entry_state_and_reset(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="fix1", session_dir=tmp_path, symbols=SYMBOLS)
    try:
        win_start = datetime(2026, 12, 15, 9, 30, 0, tzinfo=IST_TZ)

        # No entry yet -> reports NO_ENTRY_YET using session_entry_window_start_ist
        r30 = sup.evaluate_inactivity_watchdog(
            now_ist=win_start + timedelta(minutes=31),
            last_entry_ts_ist=None,
            session_entry_window_start_ist=win_start,
            ticks_fresh=True,
            bars_1m_count=150,
            bars_5m_count=30,
            ml_scorer_active=True,
            agent_summaries={},
            council_decisions=[],
            gate_rejections={},
        )
        assert r30 is not None
        assert r30["entry_state"] == "NO_ENTRY_YET"
        assert r30["reference_timestamp_ist"] == win_start.isoformat()

        # Actual paper entry at 11:00 IST resets reference -> 11:31 triggers INACTIVITY_SINCE_LAST_ENTRY
        entry_ts = datetime(2026, 12, 15, 11, 0, 0, tzinfo=IST_TZ)
        assert (
            sup.evaluate_inactivity_watchdog(
                now_ist=entry_ts + timedelta(minutes=15),
                last_entry_ts_ist=entry_ts,
                session_entry_window_start_ist=win_start,
                ticks_fresh=True,
                bars_1m_count=400,
                bars_5m_count=80,
                ml_scorer_active=True,
                agent_summaries={},
                council_decisions=[],
                gate_rejections={},
            )
            is None
        )
        r_post = sup.evaluate_inactivity_watchdog(
            now_ist=entry_ts + timedelta(minutes=31),
            last_entry_ts_ist=entry_ts,
            session_entry_window_start_ist=win_start,
            ticks_fresh=True,
            bars_1m_count=500,
            bars_5m_count=100,
            ml_scorer_active=True,
            agent_summaries={},
            council_decisions=[],
            gate_rejections={},
        )
        assert r_post is not None
        assert r_post["entry_state"] == "INACTIVITY_SINCE_LAST_ENTRY"
        assert r_post["reference_timestamp_ist"] == entry_ts.isoformat()
    finally:
        sup.close()


# FIX 2: Explicit Feed Freshness States (all 6 cases)
def test_fix2_feed_freshness_all_states() -> None:
    now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=IST_TZ)

    assert assess_feed_freshness(last_accepted_tick_ist=now - timedelta(seconds=5), now_ist=now).state == FeedFreshnessState.FRESH
    assert assess_feed_freshness(last_accepted_tick_ist=now - timedelta(seconds=45), now_ist=now, threshold_sec=30.0).state == FeedFreshnessState.STALE
    assert assess_feed_freshness(last_accepted_tick_ist=now, now_ist=now, socket_connected=False).state == FeedFreshnessState.DISCONNECTED
    assert assess_feed_freshness(last_accepted_tick_ist=None, now_ist=now).state == FeedFreshnessState.UNKNOWN
    assert assess_feed_freshness(last_accepted_tick_ist=datetime(2026, 12, 15, 10, 0, 0), now_ist=now).state == FeedFreshnessState.INVALID_TIMESTAMP
    assert assess_feed_freshness(last_accepted_tick_ist=now + timedelta(seconds=20), now_ist=now).state == FeedFreshnessState.INVALID_TIMESTAMP


# FIX 3: Atomic Supervisor Lock, Stale-Lock Reclamation, PID Reuse & Malformed Lock
def test_fix3_atomic_lock_stale_reclaim_pid_reuse_and_malformed(tmp_path: Path) -> None:
    # 1. Dead owner lock is cleanly reclaimed
    d_dead = tmp_path / "dead"
    d_dead.mkdir()
    (d_dead / "ops_supervisor.lock").write_text(
        json.dumps({"pid": 999999, "process_create_time": 12345, "instance_id": "old"}), encoding="utf-8"
    )
    sup = AutonomousOpsSupervisor(
        session_id="reclaim",
        session_dir=d_dead,
        symbols=SYMBOLS,
        process_lookup_fn=lambda pid: None if pid == 999999 else 77777,
    )
    assert sup.health == SupervisorHealth.ACTIVE
    sup.close()
    assert not (d_dead / "ops_supervisor.lock").exists()
    sup.close()  # idempotent repeated close

    # 2. PID reused by a different process (different creation time) is cleanly reclaimed
    d_reuse = tmp_path / "reuse"
    d_reuse.mkdir()
    (d_reuse / "ops_supervisor.lock").write_text(
        json.dumps({"pid": 4321, "process_create_time": 11111, "instance_id": "old"}), encoding="utf-8"
    )
    sup2 = AutonomousOpsSupervisor(
        session_id="reuse",
        session_dir=d_reuse,
        symbols=SYMBOLS,
        process_lookup_fn=lambda pid: 22222 if pid == 4321 else 77777,
    )
    assert sup2.health == SupervisorHealth.ACTIVE
    sup2.close()

    # 3. Malformed lock fails closed with LOCK_OWNER_UNKNOWN
    d_bad = tmp_path / "malformed"
    d_bad.mkdir()
    (d_bad / "ops_supervisor.lock").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(RuntimeError, match="LOCK_OWNER_UNKNOWN"):
        AutonomousOpsSupervisor(session_id="bad", session_dir=d_bad, symbols=SYMBOLS)

    # 4. Unknown process identity (no create_time) fails closed with LOCK_OWNER_UNKNOWN
    d_unk = tmp_path / "unk"
    d_unk.mkdir()
    (d_unk / "ops_supervisor.lock").write_text(json.dumps({"pid": 1234}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="LOCK_OWNER_UNKNOWN"):
        AutonomousOpsSupervisor(session_id="unk", session_dir=d_unk, symbols=SYMBOLS)


# FIX 4: Distinct Wrapper, Runner & Publisher PIDs
def test_fix4_distinct_process_identities_in_status(tmp_path: Path) -> None:
    session_dir = tmp_path / "2026-12-15"
    session_dir.mkdir()
    # Wrapper is current alive PID, runner is dead PID 999999 -> runner_process_alive MUST be False!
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
        wrapper_pid=os.getpid(),
        runner_pid=999999,
        publisher_pid=os.getpid(),
    )
    rt = payload["runtime_health"]
    assert rt["wrapper_process_alive"] is True
    assert rt["runner_process_alive"] is False
    assert rt["publisher_process_alive"] is True
    assert rt["runner_process_identity_verified"] is False


# FIX 5: Secret-sanitised structured incident recording & supervisor health surfacing
def test_fix5_non_silent_supervisor_incidents_and_secret_redaction(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="fix5", session_dir=tmp_path, symbols=SYMBOLS)
    try:
        rec = sup.record_supervisor_incident(
            component="inactivity_watchdog",
            code="SUPERVISOR_MONITORING_FAILURE",
            exc=RuntimeError("Auth failed with Bearer eyJhbGciOiJIUzI1NiJ9.secret and access_token=MY_SECRET_123"),
        )
        assert "MY_SECRET_123" not in rec["message"]
        assert "eyJhbGciOiJIUzI1NiJ9" not in rec["message"]
        assert "[REDACTED]" in rec["message"]
        assert "Bearer" not in sanitize_error_text("Bearer abc123")
    finally:
        sup.close()


# FIX 6: Actual Network Recovery Schedule (1s, 2s, 4s) & Concurrency Guard
def test_fix6_network_recovery_schedule_and_concurrency_guard(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="fix6", session_dir=tmp_path, symbols=SYMBOLS, max_recovery_attempts=3)
    try:
        t0 = datetime(2026, 12, 15, 10, 0, 0, tzinfo=IST_TZ)
        sleeps: list[float] = []
        attempts = {"n": 0}

        def _reconnect() -> bool:
            attempts["n"] += 1
            return attempts["n"] >= 3  # succeeds on 3rd attempt

        outcomes = sup.execute_network_recovery_schedule(
            now_fn=lambda: t0 + timedelta(seconds=attempts["n"] * 5),
            reconnect_fn=_reconnect,
            resubscribe_fn=lambda syms: list(syms),
            verify_fresh_ticks_fn=lambda: True,
            verify_candles_resumed_fn=lambda: True,
            verify_checkpoint_advanced_fn=lambda: True,
            backoff_schedule_sec=(1.0, 2.0, 4.0),
            sleep_fn=lambda d: sleeps.append(d),
        )
        assert len(outcomes) == 3
        assert sleeps == [2.0, 4.0]
        assert outcomes[-1].recovered is True

        # Exhaustion transitions to DEGRADED_SAFE_MODE
        sup2 = AutonomousOpsSupervisor(session_id="fix6b", session_dir=tmp_path / "b", symbols=SYMBOLS, max_recovery_attempts=3)
        try:
            outs2 = sup2.execute_network_recovery_schedule(
                now_fn=lambda: t0,
                reconnect_fn=lambda: False,
                resubscribe_fn=lambda syms: [],
                verify_fresh_ticks_fn=lambda: False,
                sleep_fn=lambda d: None,
            )
            assert len(outs2) == 3
            assert sup2.operating_mode == OperatingMode.DEGRADED_SAFE_MODE
        finally:
            sup2.close()
    finally:
        sup.close()


# FIX 7: Chronological OHLC Counterfactual Evaluation (target, stop, ambiguous, incomplete)
def test_fix7_chronological_ohlc_counterfactual_evaluation(tmp_path: Path) -> None:
    sup = AutonomousOpsSupervisor(session_id="fix7", session_dir=tmp_path, symbols=SYMBOLS)
    try:
        t_rec = datetime(2026, 12, 15, 10, 0, 0, tzinfo=IST_TZ)
        # 1. Target hit
        sup.record_counterfactual(
            symbol="RELIANCE", timestamp_ist=t_rec, market_price=1000.0, price_source="1m",
            proposed_direction="LONG", entry_condition="ORB", invalidation_price=990.0, target_price=1020.0,
            supporting_evidence=["e"], contradictory_evidence=[], blocking_gate="ADX", agreeing_agents=[], disagreeing_agents=[],
        )
        # 2. Stop hit
        sup.record_counterfactual(
            symbol="TCS", timestamp_ist=t_rec, market_price=3000.0, price_source="1m",
            proposed_direction="LONG", entry_condition="ORB", invalidation_price=2980.0, target_price=3040.0,
            supporting_evidence=["e"], contradictory_evidence=[], blocking_gate="ADX", agreeing_agents=[], disagreeing_agents=[],
        )
        # 3. Ambiguous intrabar (both stop and target touched in same bar)
        sup.record_counterfactual(
            symbol="ITC", timestamp_ist=t_rec, market_price=300.0, price_source="1m",
            proposed_direction="LONG", entry_condition="ORB", invalidation_price=295.0, target_price=305.0,
            supporting_evidence=["e"], contradictory_evidence=[], blocking_gate="ADX", agreeing_agents=[], disagreeing_agents=[],
        )
        # 4. Incomplete (only past bars, no future bars!)
        sup.record_counterfactual(
            symbol="BIRLACABLE", timestamp_ist=t_rec, market_price=200.0, price_source="1m",
            proposed_direction="SHORT", entry_condition="ORB", invalidation_price=205.0, target_price=190.0,
            supporting_evidence=["e"], contradictory_evidence=[], blocking_gate="ADX", agreeing_agents=[], disagreeing_agents=[],
        )

        ohlc = {
            "RELIANCE": [
                {"timestamp": t_rec - timedelta(minutes=1), "open": 980, "high": 985, "low": 970, "close": 980},  # PAST (ignored!)
                {"timestamp": t_rec + timedelta(minutes=1), "open": 1001, "high": 1022, "low": 999, "close": 1018},
            ],
            "TCS": [
                {"timestamp": t_rec + timedelta(minutes=1), "open": 2995, "high": 3000, "low": 2975, "close": 2980},
            ],
            "ITC": [
                {"timestamp": t_rec + timedelta(minutes=1), "open": 300, "high": 307, "low": 293, "close": 301},
            ],
            "BIRLACABLE": [
                {"timestamp": t_rec - timedelta(minutes=5), "open": 200, "high": 201, "low": 180, "close": 185},  # PAST only!
            ],
        }
        ev = sup.evaluate_counterfactual_outcomes(subsequent_ohlc_bars=ohlc)
        verdicts = {d["symbol"]: d["verdict"] for d in ev["details"]}
        assert verdicts["RELIANCE"] == "SUCCESSFUL_NET_POSITIVE"
        assert verdicts["TCS"] == "INVALIDATED_STOP_HIT"
        assert verdicts["ITC"] == "AMBIGUOUS_INTRABAR_ORDER"
        assert verdicts["BIRLACABLE"] == "INCOMPLETE_NO_FUTURE_PRICE"
        assert ev["ambiguous_count"] == 1
        assert ev["incomplete_count"] == 1
    finally:
        sup.close()


# SECTION 4: Independent Out-of-Process Runtime Watchdog
def test_independent_runtime_watchdog_detects_stalled_candles_and_dead_runner(tmp_path: Path) -> None:
    session_dir = tmp_path / "2026-12-15"
    (session_dir / "status").mkdir(parents=True)
    now = datetime(2026, 12, 15, 11, 0, 0, tzinfo=IST_TZ)

    # Write stale checkpoint (5 minutes old -> detects frozen candle callbacks!)
    (session_dir / "session_checkpoint.json").write_text(
        json.dumps({"stage": "AUTONOMOUS_ALLOW_LONG", "saved_at_ist": (now - timedelta(minutes=5)).isoformat()}),
        encoding="utf-8",
    )
    (session_dir / "status" / "LATEST_STATUS.json").write_text(
        json.dumps({"updated_at_ist": (now - timedelta(minutes=45)).isoformat()}),
        encoding="utf-8",
    )

    restarted = []
    wd = IndependentRuntimeWatchdog(
        session_id="wd-sim",
        soak_root=tmp_path,
        session_dir=session_dir,
        symbols=SYMBOLS,
        runner_pid=888888,
        runner_create_time=12345,
        checkpoint_stale_sec=180.0,
        heartbeat_stale_sec=2100.0,
        process_lookup_fn=lambda pid: None,  # dead runner!
    )
    res = wd.poll_once(now_ist=now, restart_fn=lambda: (restarted.append(1) or True))
    assert res["healthy"] is False
    assert any("RUNNER_DEAD_OR_PID_REUSED" in i for i in res["issues"])
    assert any("CANDLE_CALLBACK_STALLED" in i for i in res["issues"])
    assert any("HEARTBEAT_STALE" in i for i in res["issues"])
    assert res["recovery_outcome"]["action"] == RecoveryAction.SAFE_RESTART_AFTER_CHECKS.value
    assert restarted == [1]
