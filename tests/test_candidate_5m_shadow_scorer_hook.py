"""Unit tests for the read-only candidate 5m shadow-mode logging hook."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from trader.config import IST_TZ
from trader.timing.shadow_ai_orchestrator import ShadowAIOrchestrator


def _sample_features() -> dict[str, float]:
    return {
        "side_sign": 1.0,
        "adx_14": 28.5,
        "di_diff_aligned": 12.0,
        "rsi_14_centered": 8.0,
        "ema_spread_aligned_bps": 10.0,
        "vwap_z_aligned": 0.9,
        "atr_pct_bps": 20.0,
        "body_ratio": 0.5,
        "mtf_5m_aligned": 1.0,
        "orb_breakout_aligned": 1.0,
        "sweep_aligned": 0.0,
        "fvg_aligned": 1.0,
        "minutes_from_open": 120.0,
        "reward_to_friction": 4.2,
        "near_pdhl": 1.0,
    }


def test_default_orchestrator_does_not_enable_candidate_scorer(tmp_path: Path) -> None:
    orch = ShadowAIOrchestrator(session_id="TEST-OFF", output_dir=tmp_path, symbols=("TCS",))
    try:
        orch.record_ml_score(
            symbol="TCS",
            ts_close=datetime(2026, 12, 23, 10, 30, tzinfo=IST_TZ),
            features=_sample_features(),
            win_prob=0.42,
            execution_time_ms=1.2,
            baseline_action="NONE",
            decision_id="TCS|OFF|1",
        )
    finally:
        orch.close()

    assert not (tmp_path / "candidate_ml_shadow.jsonl").exists()
    events = [json.loads(line) for line in (tmp_path / "ai_invocations.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(events) == 1
    assert events[0]["agent_name"] == "setup_scorer_1m"


def test_candidate_shadow_scorer_logs_side_by_side_shadow_only(tmp_path: Path) -> None:
    orch = ShadowAIOrchestrator(
        session_id="TEST-ON",
        output_dir=tmp_path,
        symbols=("TCS",),
        candidate_ml_scorer=lambda feats: 0.61,
    )
    try:
        orch.record_ml_score(
            symbol="TCS",
            ts_close=datetime(2026, 12, 23, 10, 35, tzinfo=IST_TZ),
            features=_sample_features(),
            win_prob=0.42,
            execution_time_ms=1.5,
            baseline_action="BUY",
            decision_id="TCS|ON|1",
        )
    finally:
        orch.close()

    shadow_rows = [
        json.loads(line)
        for line in (tmp_path / "candidate_ml_shadow.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(shadow_rows) == 1
    row = shadow_rows[0]
    assert row["decision_influence"] == "SHADOW_ONLY"
    assert row["status"] == "SUCCESS"
    assert row["baseline_win_prob"] == 0.42
    assert row["candidate_win_prob"] == 0.61
    assert row["delta_prob"] == 0.19
    assert row["candidate_model_id"] == "setup_scorer_5m_candidate"

    events = [json.loads(line) for line in (tmp_path / "ai_invocations.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e["agent_name"] for e in events] == ["setup_scorer_1m", "setup_scorer_5m_candidate"]
    assert events[1]["consumed_by_downstream"] is False
    assert events[1]["decision_influence"] == "SHADOW_ONLY"


def test_candidate_shadow_scorer_error_is_contained(tmp_path: Path) -> None:
    def _boom(_feats: dict[str, float]) -> float:
        raise RuntimeError("synthetic failure")

    orch = ShadowAIOrchestrator(
        session_id="TEST-ERR",
        output_dir=tmp_path,
        symbols=("TCS",),
        candidate_ml_scorer=_boom,
    )
    try:
        orch.record_ml_score(
            symbol="TCS",
            ts_close=datetime(2026, 12, 23, 10, 40, tzinfo=IST_TZ),
            features=_sample_features(),
            win_prob=0.40,
            execution_time_ms=1.0,
            baseline_action="NONE",
            decision_id="TCS|ERR|1",
        )
    finally:
        orch.close()

    rows = [
        json.loads(line)
        for line in (tmp_path / "candidate_ml_shadow.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 1
    assert rows[0]["status"] == "ERROR"
    assert rows[0]["candidate_win_prob"] is None
    assert "RuntimeError" in (rows[0]["error"] or "")


def test_real_14_feature_candidate_model_loads_and_scores_15_key_dict(tmp_path: Path) -> None:
    model_path = Path("models/setup_scorer_5m_candidate.json")
    assert model_path.exists()
    orch = ShadowAIOrchestrator(
        session_id="TEST-REAL-CAND",
        output_dir=tmp_path,
        symbols=("TCS",),
        candidate_ml_model_path=model_path,
    )
    try:
        assert orch.candidate_ml_load_error is None
        assert orch.candidate_ml_scorer is not None
        orch.record_ml_score(
            symbol="TCS",
            ts_close=datetime(2026, 12, 23, 10, 45, tzinfo=IST_TZ),
            features=_sample_features(),
            win_prob=0.38,
            execution_time_ms=1.1,
            baseline_action="NONE",
            decision_id="TCS|REAL|1",
        )
    finally:
        orch.close()

    rows = [
        json.loads(line)
        for line in (tmp_path / "candidate_ml_shadow.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 1
    assert rows[0]["status"] == "SUCCESS"
    assert rows[0]["decision_influence"] == "SHADOW_ONLY"
    assert 0.0 <= float(rows[0]["candidate_win_prob"]) <= 1.0

