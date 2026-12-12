"""Intelligence Council Dashboard & Research Report Generator.

Produces both a structured JSON dashboard payload and a Markdown research report
covering every required reporting dimension:
1. Agent performance comparison
2. Agent performance by horizon
3. Agent performance by market regime
4. Agreement vs. disagreement outcomes
5. Council decisions vs. individual agents
6. WAIT decisions and avoided losses
7. Missed opportunities
8. Candle Intelligence Learning Loop summary
9. Performance over time (chronological by observation_date)
10. 3-Layer Collective Memory summary
"""
from __future__ import annotations

import json
import os
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from backend.council.candle_learning import CandleIntelligenceLearningLoop
from backend.council.learning_engine import SharedLearningEngine
from backend.council.ledger import UnifiedPerformanceLedger
from backend.council.memory import CollectiveMemoryStore
from backend.council.schemas import canonical_sha256

IST = ZoneInfo("Asia/Kolkata")


def _atomic_write_text(text: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _compute_council_vs_individuals(ledger: UnifiedPerformanceLedger) -> dict[str, Any]:
    decisions = ledger.list_council_decisions()
    outcomes_by_pred = {o.prediction_id: o for o in ledger.list_outcomes() if o.outcome_status == "MATURED"}

    action_counts: dict[str, int] = {"BUY": 0, "HOLD": 0, "WAIT": 0, "NO TRADE": 0, "EXIT": 0}
    risk_veto_count = 0
    buy_returns: list[float] = []
    wait_avoided_losses: list[float] = []
    wait_missed_opps: list[float] = []
    no_trade_avoided_losses: list[float] = []
    no_trade_missed_opps: list[float] = []

    for dec in decisions:
        action_counts[dec.action] = action_counts.get(dec.action, 0) + 1
        if dec.risk_veto_applied:
            risk_veto_count += 1

        # Pick first settled outcome linked to any input prediction for realized market move
        settled_out = None
        for pid in dec.input_prediction_ids:
            if pid in outcomes_by_pred:
                settled_out = outcomes_by_pred[pid]
                break
        if settled_out is None:
            continue

        ret = settled_out.actual_return_pct
        if dec.action == "BUY":
            buy_returns.append(
                settled_out.net_return_after_costs_pct
                if settled_out.net_return_after_costs_pct is not None
                else ret
            )
        elif dec.action == "WAIT":
            if ret <= -0.50:
                wait_avoided_losses.append(abs(ret))
            elif ret >= 1.00:
                wait_missed_opps.append(ret)
        elif dec.action == "NO TRADE":
            if ret <= -0.50:
                no_trade_avoided_losses.append(abs(ret))
            elif ret >= 1.00:
                no_trade_missed_opps.append(ret)

    return {
        "total_council_decisions": len(decisions),
        "action_counts": action_counts,
        "risk_veto_count": risk_veto_count,
        "buy_settled_count": len(buy_returns),
        "buy_mean_net_return_pct": round(sum(buy_returns) / len(buy_returns), 4) if buy_returns else None,
        "buy_win_rate": round(sum(1 for r in buy_returns if r > 0) / len(buy_returns), 4) if buy_returns else None,
        "wait_decisions_avoided_loss_count": len(wait_avoided_losses),
        "wait_decisions_avg_avoided_loss_pct": round(sum(wait_avoided_losses) / len(wait_avoided_losses), 4)
        if wait_avoided_losses else None,
        "wait_decisions_missed_opp_count": len(wait_missed_opps),
        "no_trade_avoided_loss_count": len(no_trade_avoided_losses),
        "no_trade_missed_opp_count": len(no_trade_missed_opps),
        "no_trade_avg_missed_opp_pct": round(sum(no_trade_missed_opps) / len(no_trade_missed_opps), 4)
        if no_trade_missed_opps else None,
    }


def _compute_performance_over_time(ledger: UnifiedPerformanceLedger) -> list[dict[str, Any]]:
    preds = {p.prediction_id: p for p in ledger.list_predictions()}
    by_date: dict[str, list[Any]] = defaultdict(list)
    for o in ledger.list_outcomes():
        if o.outcome_status != "MATURED":
            continue
        p = preds.get(o.prediction_id)
        obs_date = p.observation_date if p is not None else o.prediction_timestamp.date().isoformat()
        by_date[obs_date].append(o)

    series: list[dict[str, Any]] = []
    cum_correct = 0
    cum_dir = 0
    for obs_date in sorted(by_date.keys()):
        outs = by_date[obs_date]
        dir_outs = [o for o in outs if o.is_correct is not None]
        correct = sum(1 for o in dir_outs if o.is_correct)
        cum_correct += correct
        cum_dir += len(dir_outs)
        net_rets = [o.net_return_after_costs_pct for o in dir_outs if o.net_return_after_costs_pct is not None]
        series.append(
            {
                "observation_date": obs_date,
                "outcomes_count": len(outs),
                "directional_count": len(dir_outs),
                "daily_accuracy": round(correct / len(dir_outs), 4) if dir_outs else None,
                "cumulative_accuracy": round(cum_correct / cum_dir, 4) if cum_dir > 0 else None,
                "mean_net_return_pct": round(sum(net_rets) / len(net_rets), 4) if net_rets else None,
                "avoided_losses": sum(1 for o in outs if o.avoided_loss),
                "missed_opportunities": sum(1 for o in outs if o.missed_opportunity),
            }
        )
    return series


class IntelligenceReportBuilder:
    """Builds dashboard-ready JSON payloads and Markdown research reports from the ledger."""

    def __init__(
        self,
        ledger: UnifiedPerformanceLedger,
        memory_store: Optional[CollectiveMemoryStore] = None,
        *,
        min_samples: int = 20,
    ) -> None:
        self.ledger = ledger
        self.memory_store = memory_store or CollectiveMemoryStore(ledger, min_agent_samples=min_samples)
        self.min_samples = min_samples

    def build_dashboard_payload(self, *, persist_memory: bool = False) -> dict[str, Any]:
        learning = SharedLearningEngine(self.ledger, min_samples=self.min_samples).evaluate()
        candle = CandleIntelligenceLearningLoop(self.ledger, min_samples=min(15, self.min_samples)).evaluate()
        if persist_memory:
            memory = self.memory_store.rebuild_and_persist_all()
        else:
            memory = {
                "individual_memory": self.memory_store.build_individual_memory(),
                "collective_memory": self.memory_store.build_collective_memory(),
                "strategy_memory": self.memory_store.build_strategy_memory(),
            }
        council_summary = _compute_council_vs_individuals(self.ledger)
        over_time = _compute_performance_over_time(self.ledger)
        chain_status = self.ledger.verify_all_chains()

        payload: dict[str, Any] = {
            "report_type": "bharatalpha_intelligence_council_dashboard",
            "generated_at": datetime.now(IST).isoformat(),
            "ledger_integrity": chain_status,
            "agent_performance_comparison": learning["by_agent"],
            "agent_profiles": learning["agent_profiles"],
            "agent_performance_by_horizon": learning["by_horizon"],
            "agent_performance_by_regime": learning["by_regime"],
            "agent_performance_by_symbol": learning["by_symbol"],
            "agreement_vs_disagreement": learning["agreement_vs_disagreement"],
            "council_vs_individuals": council_summary,
            "wait_and_missed_opportunities": {
                "council_wait_avoided_losses": council_summary["wait_decisions_avoided_loss_count"],
                "council_wait_avg_avoided_loss_pct": council_summary["wait_decisions_avg_avoided_loss_pct"],
                "council_no_trade_missed_opps": council_summary["no_trade_missed_opp_count"],
                "per_agent": {
                    aid: {
                        "avoided_loss_count": m["avoided_loss_count"],
                        "avg_avoided_loss_pct": m["avg_avoided_loss_pct"],
                        "missed_opportunity_count": m["missed_opportunity_count"],
                        "avg_missed_opportunity_pct": m["avg_missed_opportunity_pct"],
                    }
                    for aid, m in learning["by_agent"].items()
                },
            },
            "candle_intelligence_performance": candle,
            "collective_memory_summary": {
                "individual_agents_tracked": len(memory["individual_memory"]["agents"]),
                "collective_interactions_tracked": len(memory["collective_memory"]["interactions"]),
                "validated_oos_strategies": len(memory["strategy_memory"]["validated_strategies"]),
                "memory_layers": memory,
            },
            "performance_over_time": over_time,
        }
        payload["sha256"] = canonical_sha256(payload)
        return payload

    def render_markdown_report(self, payload: Optional[dict[str, Any]] = None) -> str:
        data = payload or self.build_dashboard_payload(persist_memory=False)
        lines: list[str] = [
            "# BharatAlpha Intelligence Council — Performance & Learning Report",
            "",
            f"- **Generated At**: `{data['generated_at']}`",
            f"- **Ledger Integrity**: `{'VALID' if data['ledger_integrity']['all_valid'] else 'INVALID'}`",
            f"- **Report SHA-256**: `{data['sha256'][:16]}...`",
            "",
            "## 1. Agent Performance Comparison",
            "",
            "| Agent | Samples | Dir Acc | 95% CI | Brier | ROC-AUC | Mean Net Ret % | PF | Profiles |",
            "|---|---:|---:|---|---:|---:|---:|---:|---|",
        ]
        for aid, m in data["agent_performance_comparison"].items():
            ci = f"[{m['accuracy_ci_low']}, {m['accuracy_ci_high']}]" if m["accuracy_ci_low"] is not None else "n/a"
            profs = ", ".join(data["agent_profiles"].get(aid, []))
            lines.append(
                f"| `{aid}` | {m['directional_sample_size']} | {m['directional_accuracy']} | {ci} | "
                f"{m['brier_score']} | {m['roc_auc']} | {m['mean_net_return_after_costs_pct']} | "
                f"{m['profit_factor']} | {profs} |"
            )

        ad = data["agreement_vs_disagreement"]
        lines.extend(
            [
                "",
                "## 2. Agreement vs. Disagreement Outcomes",
                f"- **Agreement cases**: {ad['agreement_count']} (accuracy: {ad['agreement_accuracy']})",
                f"- **Disagreement cases**: {ad['disagreement_count']}",
                "",
                "## 3. Council Decisions, WAIT Avoided Losses & Missed Opportunities",
            ]
        )
        cs = data["council_vs_individuals"]
        lines.extend(
            [
                f"- **Total Council Decisions**: {cs['total_council_decisions']} (`{cs['action_counts']}`)",
                f"- **Risk Vetoes Applied**: {cs['risk_veto_count']}",
                f"- **Council BUY Mean Net Return %**: {cs['buy_mean_net_return_pct']} (win rate: {cs['buy_win_rate']})",
                f"- **WAIT Decisions Avoiding Losses**: {cs['wait_decisions_avoided_loss_count']} (avg avoided: {cs['wait_decisions_avg_avoided_loss_pct']}%)",
                f"- **NO TRADE Missed Opportunities**: {cs['no_trade_missed_opp_count']} (avg missed: {cs['no_trade_avg_missed_opp_pct']}%)",
                "",
                "## 4. Candle Intelligence Learning Loop",
                f"- **Settled Candle Observations**: {data['candle_intelligence_performance']['settled_candle_observations']}",
                f"- **Thresholds Auto-Modified**: `{data['candle_intelligence_performance']['thresholds_auto_modified']}`",
                "",
                "## 5. 3-Layer Collective Memory Summary",
                f"- **Individual Agents Tracked**: {data['collective_memory_summary']['individual_agents_tracked']}",
                f"- **Collective Interactions Tracked**: {data['collective_memory_summary']['collective_interactions_tracked']}",
                f"- **Validated OOS Strategies**: {data['collective_memory_summary']['validated_oos_strategies']}",
                "",
            ]
        )
        return "\n".join(lines)

    def write_report_artifacts(
        self, output_dir: str | Path = "data/council/reports", *, persist_memory: bool = True
    ) -> dict[str, Path]:
        out_dir = Path(output_dir)
        payload = self.build_dashboard_payload(persist_memory=persist_memory)
        md = self.render_markdown_report(payload)
        json_path = out_dir / "intelligence_dashboard.json"
        md_path = out_dir / "intelligence_report.md"
        _atomic_write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), json_path)
        _atomic_write_text(md, md_path)
        return {"json": json_path, "markdown": md_path}
