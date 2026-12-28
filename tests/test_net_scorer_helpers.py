"""Pure-stdlib unit tests for scripts/train_candidate_5m_net_scorer.py helpers."""

from __future__ import annotations

import pytest

from scripts.train_candidate_5m_net_scorer import (
    apply_adverse_slippage,
    compute_target_label,
    drop_constant_feature_names,
    resolve_bar_exit_with_gap,
    summarize_bucket,
)


def test_apply_adverse_slippage() -> None:
    assert apply_adverse_slippage(1000.0, "BUY", 3.0) == pytest.approx(1000.3)
    assert apply_adverse_slippage(1000.0, "SELL", 3.0) == pytest.approx(999.7)
    assert apply_adverse_slippage(1000.0, "BUY", 0.0) == 1000.0
    with pytest.raises(ValueError):
        apply_adverse_slippage(1000.0, "HOLD", 3.0)


def test_resolve_bar_exit_with_gap_and_conservative_ordering() -> None:
    # Gap through SL for BUY fills at bar open (worse than SL)
    px, reason = resolve_bar_exit_with_gap(
        side="BUY", bar_open=98.0, bar_high=105.0, bar_low=97.0, sl=99.0, tp=104.0
    )
    assert (px, reason) == (98.0, "GAP_SL")

    # Both SL and TP touched intrabar -> SL wins conservatively
    px2, reason2 = resolve_bar_exit_with_gap(
        side="BUY", bar_open=100.0, bar_high=105.0, bar_low=98.5, sl=99.0, tp=104.0
    )
    assert (px2, reason2) == (99.0, "SL")

    # Gap through SL for SELL fills at bar open (higher than SL)
    px3, reason3 = resolve_bar_exit_with_gap(
        side="SELL", bar_open=102.0, bar_high=103.0, bar_low=95.0, sl=101.0, tp=96.0
    )
    assert (px3, reason3) == (102.0, "GAP_SL")

    # Clean TP hit for SELL
    px4, reason4 = resolve_bar_exit_with_gap(
        side="SELL", bar_open=100.0, bar_high=100.5, bar_low=95.5, sl=101.0, tp=96.0
    )
    assert (px4, reason4) == (96.0, "TP")


def test_compute_target_label_and_drop_constant() -> None:
    assert compute_target_label(gross_pnl=10.0, friction_inr=12.0, target_mode="net_win") == 0
    assert compute_target_label(gross_pnl=15.0, friction_inr=12.0, target_mode="net_win") == 1
    assert compute_target_label(gross_pnl=20.0, friction_inr=12.0, target_mode="cost_cleared", min_gross_to_friction=2.0) == 0
    assert compute_target_label(gross_pnl=24.0, friction_inr=12.0, target_mode="cost_cleared", min_gross_to_friction=2.0) == 1

    kept, dropped = drop_constant_feature_names(
        ("const_f", "var_f"),
        [{"const_f": 1.0, "var_f": 1.0}, {"const_f": 1.0, "var_f": 3.0}],
    )
    assert kept == ("var_f",)
    assert dropped == ["const_f"]


def test_summarize_bucket_tracks_gap_sl() -> None:
    empty = summarize_bucket([])
    assert empty["trades"] == 0 and empty["gap_sl_count"] == 0
    s = summarize_bucket(
        [
            {"gross_pnl": 50.0, "friction_inr": 10.0, "net_pnl": 40.0, "gross_win": 1, "net_win": 1, "exit_reason": "TP"},
            {"gross_pnl": -30.0, "friction_inr": 10.0, "net_pnl": -40.0, "gross_win": 0, "net_win": 0, "exit_reason": "GAP_SL"},
        ]
    )
    assert s["trades"] == 2
    assert s["gross_pnl_inr"] == 20.0
    assert s["net_pnl_inr"] == 0.0
    assert s["gap_sl_count"] == 1
