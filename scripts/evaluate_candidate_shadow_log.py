#!/usr/bin/env python3
"""Pure-stdlib post-session comparator for `candidate_ml_shadow.jsonl`.

Reads one or more session directories or JSONL files emitted by
`ShadowAIOrchestrator.record_candidate_ml_score()` and produces an honest
side-by-side comparison of baseline (`setup_scorer_1m`) vs candidate
(`setup_scorer_5m_candidate`), including ROC-AUC, Brier score, log-loss,
5-bin calibration, threshold agreement, P&L at 0.50/0.55, and a strict
promotion-readiness gate.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any

PROMOTION_MIN_SESSIONS = 10
PROMOTION_MIN_MATCHED_OUTCOMES = 50


def compute_roc_auc(y_true: list[int], y_prob: list[float]) -> float | None:
    """Exact Mann-Whitney U ROC-AUC with tie-averaging; returns None if single-class or empty."""
    n = len(y_true)
    if n == 0 or n != len(y_prob):
        return None
    n_pos = sum(1 for y in y_true if y == 1)
    n_neg = n - n_pos
    if n_pos == 0 or n_neg == 0:
        return None
    order = sorted(range(n), key=lambda idx: y_prob[idx])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and y_prob[order[j + 1]] == y_prob[order[i]]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1
    sum_pos_ranks = sum(ranks[idx] for idx in range(n) if y_true[idx] == 1)
    return round((sum_pos_ranks - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg), 4)


def compute_brier(y_true: list[int], y_prob: list[float]) -> float | None:
    if not y_true or len(y_true) != len(y_prob):
        return None
    return round(sum((p - y) ** 2 for y, p in zip(y_true, y_prob)) / len(y_true), 4)


def compute_log_loss(y_true: list[int], y_prob: list[float]) -> float | None:
    if not y_true or len(y_true) != len(y_prob):
        return None
    eps = 1e-7
    total = 0.0
    for y, p in zip(y_true, y_prob):
        pc = min(1.0 - eps, max(eps, p))
        total += -(y * math.log(pc) + (1 - y) * math.log(1.0 - pc))
    return round(total / len(y_true), 4)


def compute_calibration_bins(y_true: list[int], y_prob: list[float]) -> list[dict[str, Any]]:
    edges = [(0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.0)]
    bins: list[dict[str, Any]] = []
    for idx, (lo, hi) in enumerate(edges):
        in_bin = [
            (y, p)
            for y, p in zip(y_true, y_prob)
            if (lo <= p < hi if idx < len(edges) - 1 else lo <= p <= hi)
        ]
        n = len(in_bin)
        label = f"[{lo:.1f},{hi:.1f})" if idx < len(edges) - 1 else f"[{lo:.1f},{hi:.1f}]"
        bins.append(
            {
                "bin": label,
                "count": n,
                "avg_prob": round(sum(p for _, p in in_bin) / n, 4) if n else None,
                "empirical_rate": round(sum(y for y, _ in in_bin) / n, 4) if n else None,
            }
        )
    return bins


def _load_outcomes(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None or not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    if isinstance(raw, dict):
        return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
    if isinstance(raw, list):
        return {
            str(item["decision_id"]): dict(item)
            for item in raw
            if isinstance(item, dict) and "decision_id" in item
        }
    return {}


def _resolve_input_files(inputs: list[Path]) -> list[Path]:
    files: list[Path] = []
    for p in inputs:
        if p.is_dir():
            cand = p / "candidate_ml_shadow.jsonl"
            if cand.is_file():
                files.append(cand)
        elif p.is_file():
            files.append(p)
    return files


def _threshold_stats(rows: list[tuple[float, dict[str, Any]]], thr: float) -> dict[str, Any]:
    taken = [out for prob, out in rows if prob >= thr]
    n = len(taken)
    if n == 0:
        return {"trades": 0, "gross_pnl_inr": 0.0, "net_pnl_inr": 0.0, "gross_wins": 0, "net_wins": 0}
    return {
        "trades": n,
        "gross_wins": sum(int(o.get("gross_win", 0)) for o in taken),
        "net_wins": sum(int(o.get("net_win", 0)) for o in taken),
        "gross_pnl_inr": round(sum(float(o.get("gross_pnl_inr", 0.0)) for o in taken), 2),
        "net_pnl_inr": round(sum(float(o.get("net_pnl_inr", 0.0)) for o in taken), 2),
    }


def evaluate_shadow_logs(
    inputs: list[Path],
    *,
    outcomes_path: Path | None = None,
) -> dict[str, Any]:
    files = _resolve_input_files(inputs)
    outcomes = _load_outcomes(outcomes_path)

    total_rows = 0
    error_rows = 0
    parse_errors = 0
    valid_rows: list[dict[str, Any]] = []
    sessions: set[str] = set()
    symbols: set[str] = set()
    daily: dict[str, dict[str, Any]] = {}

    for f in files:
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            total_rows += 1
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                parse_errors += 1
                continue
            if not isinstance(rec, dict):
                parse_errors += 1
                continue
            day = str(rec.get("timestamp_ist") or "")[:10] or "unknown"
            d_entry = daily.setdefault(day, {"rows": 0, "error_rows": 0, "deltas": []})
            d_entry["rows"] += 1
            if rec.get("symbol"):
                symbols.add(str(rec["symbol"]))
            if rec.get("status") != "SUCCESS" or rec.get("candidate_win_prob") is None:
                error_rows += 1
                d_entry["error_rows"] += 1
                continue
            try:
                float(rec["candidate_win_prob"])
                if rec.get("baseline_win_prob") is not None:
                    float(rec["baseline_win_prob"])
                delta_val = float(rec["delta_prob"]) if rec.get("delta_prob") is not None else None
            except (TypeError, ValueError):
                error_rows += 1
                d_entry["error_rows"] += 1
                continue
            if rec.get("session_id"):
                sessions.add(str(rec["session_id"]))
            valid_rows.append(rec)
            if delta_val is not None:
                d_entry["deltas"].append(delta_val)

    deltas = [float(r["delta_prob"]) for r in valid_rows if r.get("delta_prob") is not None]
    paired = [r for r in valid_rows if r.get("baseline_win_prob") is not None]
    agree_50 = (
        round(
            100.0
            * sum(1 for r in paired if (float(r["baseline_win_prob"]) >= 0.50) == (float(r["candidate_win_prob"]) >= 0.50))
            / len(paired),
            1,
        )
        if paired
        else None
    )
    agree_55 = (
        round(
            100.0
            * sum(1 for r in paired if (float(r["baseline_win_prob"]) >= 0.55) == (float(r["candidate_win_prob"]) >= 0.55))
            / len(paired),
            1,
        )
        if paired
        else None
    )

    matched = [
        (r, outcomes[str(r["decision_id"])])
        for r in paired
        if str(r.get("decision_id", "")) in outcomes
    ]
    comparison: dict[str, Any] = {}
    eligible = False
    if matched:
        y_gross = [int(o.get("gross_win", 0)) for _, o in matched]
        y_net = [int(o.get("net_win", 0)) for _, o in matched]
        p_base = [float(r["baseline_win_prob"]) for r, _ in matched]
        p_cand = [float(r["candidate_win_prob"]) for r, _ in matched]

        base_net_auc = compute_roc_auc(y_net, p_base)
        cand_net_auc = compute_roc_auc(y_net, p_cand)
        base_net_brier = compute_brier(y_net, p_base)
        cand_net_brier = compute_brier(y_net, p_cand)

        comparison = {
            "baseline": {
                "gross_roc_auc": compute_roc_auc(y_gross, p_base),
                "net_roc_auc": base_net_auc,
                "gross_brier": compute_brier(y_gross, p_base),
                "net_brier": base_net_brier,
                "gross_log_loss": compute_log_loss(y_gross, p_base),
                "net_log_loss": compute_log_loss(y_net, p_base),
                "calibration_net": compute_calibration_bins(y_net, p_base),
                "thr_0.50": _threshold_stats(list(zip(p_base, [o for _, o in matched])), 0.50),
                "thr_0.55": _threshold_stats(list(zip(p_base, [o for _, o in matched])), 0.55),
            },
            "candidate": {
                "gross_roc_auc": compute_roc_auc(y_gross, p_cand),
                "net_roc_auc": cand_net_auc,
                "gross_brier": compute_brier(y_gross, p_cand),
                "net_brier": cand_net_brier,
                "gross_log_loss": compute_log_loss(y_gross, p_cand),
                "net_log_loss": compute_log_loss(y_net, p_cand),
                "calibration_net": compute_calibration_bins(y_net, p_cand),
                "thr_0.50": _threshold_stats(list(zip(p_cand, [o for _, o in matched])), 0.50),
                "thr_0.55": _threshold_stats(list(zip(p_cand, [o for _, o in matched])), 0.55),
            },
        }
        eligible = bool(
            len(sessions) >= PROMOTION_MIN_SESSIONS
            and len(matched) >= PROMOTION_MIN_MATCHED_OUTCOMES
            and cand_net_auc is not None
            and base_net_auc is not None
            and cand_net_brier is not None
            and base_net_brier is not None
            and cand_net_auc > base_net_auc
            and cand_net_brier < base_net_brier
        )

    daily_summary = {
        day: {
            "rows": info["rows"],
            "error_rows": info["error_rows"],
            "mean_delta_prob": round(statistics.mean(info["deltas"]), 4) if info["deltas"] else None,
        }
        for day, info in sorted(daily.items())
    }

    return {
        "files_read": [str(f) for f in files],
        "total_rows": total_rows,
        "valid_scored_rows": len(valid_rows),
        "error_rows": error_rows,
        "parse_errors": parse_errors,
        "sessions_count": len(sessions),
        "symbols": sorted(symbols),
        "delta_prob": {
            "mean": round(statistics.mean(deltas), 4) if deltas else None,
            "median": round(statistics.median(deltas), 4) if deltas else None,
            "min": round(min(deltas), 4) if deltas else None,
            "max": round(max(deltas), 4) if deltas else None,
        },
        "threshold_agreement_pct": {
            "at_0.50": agree_50,
            "at_0.55": agree_55,
        },
        "matched_outcomes": len(matched),
        "comparison": comparison,
        "daily": daily_summary,
        "eligible_for_promotion_review": eligible,
        "promotion_criteria": {
            "min_sessions": PROMOTION_MIN_SESSIONS,
            "min_matched_outcomes": PROMOTION_MIN_MATCHED_OUTCOMES,
            "requires_higher_net_roc_auc": True,
            "requires_lower_net_brier": True,
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Candidate 5m Shadow Scorer Comparison",
        "",
        f"- Sessions: **{report['sessions_count']}** | Valid rows: **{report['valid_scored_rows']}** | Errors: **{report['error_rows']}** | Parse errors: **{report['parse_errors']}**",
        f"- Matched outcomes: **{report['matched_outcomes']}** | Promotion review eligible: **`{report['eligible_for_promotion_review']}`**",
    ]
    comp = report.get("comparison") or {}
    if comp:
        b = comp["baseline"]
        c = comp["candidate"]
        lines.extend(
            [
                "",
                "| Metric | Baseline (`setup_scorer_1m`) | Candidate (`setup_scorer_5m_candidate`) |",
                "|---|---:|---:|",
                f"| Gross ROC-AUC | {b['gross_roc_auc']} | {c['gross_roc_auc']} |",
                f"| Net ROC-AUC | {b['net_roc_auc']} | {c['net_roc_auc']} |",
                f"| Net Brier | {b['net_brier']} | {c['net_brier']} |",
                f"| Net Log-Loss | {b['net_log_loss']} | {c['net_log_loss']} |",
                f"| Net P&L @ ≥0.50 | ₹{b['thr_0.50']['net_pnl_inr']} ({b['thr_0.50']['trades']} tr) | ₹{c['thr_0.50']['net_pnl_inr']} ({c['thr_0.50']['trades']} tr) |",
                f"| Net P&L @ ≥0.55 | ₹{b['thr_0.55']['net_pnl_inr']} ({b['thr_0.55']['trades']} tr) | ₹{c['thr_0.55']['net_pnl_inr']} ({c['thr_0.55']['trades']} tr) |",
            ]
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Evaluate side-by-side candidate_ml_shadow.jsonl logs")
    p.add_argument("inputs", nargs="+", type=Path, help="Session directories or candidate_ml_shadow.jsonl files")
    p.add_argument("--outcomes-json", type=Path, default=None)
    p.add_argument("--json-out", type=Path, default=None)
    p.add_argument("--markdown", action="store_true")
    args = p.parse_args(argv)

    report = evaluate_shadow_logs(args.inputs, outcomes_path=args.outcomes_json)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.markdown:
        print(render_markdown(report))
    else:
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
