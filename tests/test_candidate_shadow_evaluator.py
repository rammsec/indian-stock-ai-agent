"""Pure-stdlib unit tests for scripts/evaluate_candidate_shadow_log.py."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.evaluate_candidate_shadow_log import (
    compute_brier,
    compute_log_loss,
    compute_roc_auc,
    evaluate_shadow_logs,
    render_markdown,
)


def _row(
    session_id: str,
    day: str,
    decision_id: str,
    base_p: float,
    cand_p: float,
    *,
    symbol: str = "TCS",
    status: str = "SUCCESS",
) -> str:
    return json.dumps(
        {
            "session_id": session_id,
            "timestamp_ist": f"{day}T10:30:00+05:30",
            "symbol": symbol,
            "decision_id": decision_id,
            "baseline_win_prob": base_p,
            "candidate_win_prob": cand_p if status == "SUCCESS" else None,
            "delta_prob": round(cand_p - base_p, 4) if status == "SUCCESS" else None,
            "status": status,
        }
    )


def test_empty_and_missing_inputs(tmp_path: Path) -> None:
    rep = evaluate_shadow_logs([tmp_path / "does_not_exist"])
    assert rep["total_rows"] == 0
    assert rep["valid_scored_rows"] == 0
    assert rep["parse_errors"] == 0
    assert rep["eligible_for_promotion_review"] is False


def test_corrupt_lines_and_error_rows_counted_honestly(tmp_path: Path) -> None:
    log = tmp_path / "candidate_ml_shadow.jsonl"
    log.write_text(
        "\n".join(
            [
                "{not-json",
                _row("S1", "2026-12-24", "D1", 0.40, 0.60),
                _row("S1", "2026-12-24", "D2", 0.45, 0.55, status="ERROR"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    rep = evaluate_shadow_logs([tmp_path])
    assert rep["total_rows"] == 3
    assert rep["parse_errors"] == 1
    assert rep["error_rows"] == 1
    assert rep["valid_scored_rows"] == 1
    assert rep["delta_prob"]["mean"] == 0.2
    assert rep["threshold_agreement_pct"]["at_0.50"] == 0.0


def test_metrics_single_class_and_promotion_gate(tmp_path: Path) -> None:
    assert compute_roc_auc([1, 1, 1], [0.2, 0.5, 0.8]) is None
    assert compute_roc_auc([0, 1], [0.2, 0.8]) == 1.0
    assert compute_roc_auc([0, 1], [0.5, 0.5]) == 0.5
    assert compute_brier([0, 1], [0.0, 1.0]) == 0.0
    assert compute_log_loss([0, 1], [0.1, 0.9]) is not None

    # 12 sessions, 60 matched outcomes, strong candidate -> eligible for promotion review
    log = tmp_path / "candidate_ml_shadow.jsonl"
    outcomes_path = tmp_path / "outcomes.json"
    lines = []
    outcomes = {}
    for i in range(60):
        did = f"D-{i}"
        win = 1 if i % 2 == 0 else 0
        sess = f"S-{i % 12}"  # 12 distinct sessions
        day = f"2026-12-{(i % 12) + 1:02d}"
        base_p = 0.55 if win == 0 else 0.45  # intentionally weak baseline
        cand_p = 0.75 if win == 1 else 0.25  # strong candidate
        lines.append(_row(sess, day, did, base_p, cand_p))
        outcomes[did] = {
            "gross_win": win,
            "net_win": win,
            "gross_pnl_inr": 40.0 if win else -20.0,
            "net_pnl_inr": 28.0 if win else -32.0,
        }
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    outcomes_path.write_text(json.dumps(outcomes), encoding="utf-8")

    rep = evaluate_shadow_logs([log], outcomes_path=outcomes_path)
    assert rep["sessions_count"] == 12
    assert rep["matched_outcomes"] == 60
    assert rep["comparison"]["candidate"]["net_roc_auc"] == 1.0
    assert rep["comparison"]["baseline"]["net_roc_auc"] == 0.0
    assert rep["comparison"]["candidate"]["net_brier"] < rep["comparison"]["baseline"]["net_brier"]
    assert rep["eligible_for_promotion_review"] is True
    assert "Candidate 5m Shadow Scorer Comparison" in render_markdown(rep)

    # Fewer than 10 sessions -> ineligible even with perfect candidate
    few_sess_log = tmp_path / "few_sessions.jsonl"
    few_lines = [
        _row("ONLY-1", "2026-12-01", f"D-{i}", 0.55 if i % 2 else 0.45, 0.25 if i % 2 else 0.75)
        for i in range(60)
    ]
    few_sess_log.write_text("\n".join(few_lines) + "\n", encoding="utf-8")
    rep_few = evaluate_shadow_logs([few_sess_log], outcomes_path=outcomes_path)
    assert rep_few["sessions_count"] == 1
    assert rep_few["eligible_for_promotion_review"] is False
