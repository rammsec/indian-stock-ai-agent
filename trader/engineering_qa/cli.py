"""Command-line interface for the BharatAlpha Engineering & QA Commander (BEQC).

Usage examples::

    python -m trader.engineering_qa.cli safety --base-ref main
    python -m trader.engineering_qa.cli scope trader/strategies/ema_cross.py
    python -m trader.engineering_qa.cli kb-search "late ticks duplicate bar"
    python -m trader.engineering_qa.cli kb-patterns
    python -m trader.engineering_qa.cli kb-import BHARATALPHA_DEFECT_REGISTER.md
    python -m trader.engineering_qa.cli doctor --base-ref main
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .acceptance import AcceptanceInputs, build_report, write_report
from .coordination import StrategyCoordinator, StrategyFeatureRequest
from .incidents import IncidentStore, scan_logs
from .knowledge_base import KnowledgeBase, import_defect_register
from .models import IncidentKind
from .requirements import RequirementStore
from .runner import backup_paths
from .safety import REPO_ROOT, full_safety_check
from .scope import evaluate_change_set
from .specialists import CodeReviewAgent, RegressionAgent, ReliabilityAgent, SecurityAgent
from .verification import LedgerStore


def _print_json(obj: object) -> None:
    print(json.dumps(obj, indent=2, sort_keys=False, ensure_ascii=False))


def _cmd_safety(args: argparse.Namespace) -> int:
    report = full_safety_check(
        Path(args.repo_root),
        require_feature_branch=not args.allow_main,
        base_ref=args.base_ref,
    )
    _print_json(report.to_dict())
    return 0 if report.ok else 2


def _cmd_scope(args: argparse.Namespace) -> int:
    if args.approve:
        _print_json(
            {
                "allowed": False,
                "error": "unauthenticated CLI --approve bypass disabled; provide a verified ApprovalRecord via trader.engineering_qa.approvals",
            }
        )
        return 2
    decision = evaluate_change_set(args.paths, Path(args.repo_root))
    _print_json(decision.to_dict())
    return 0 if decision.allowed else 2


def _kb_for(args: argparse.Namespace) -> KnowledgeBase:
    if getattr(args, "kb_dir", None):
        return KnowledgeBase(Path(args.kb_dir))
    return KnowledgeBase(Path(args.repo_root) / "docs" / "engineering-qa" / "knowledge_base")


def _req_store_for(args: argparse.Namespace) -> RequirementStore:
    if getattr(args, "req_dir", None):
        return RequirementStore(Path(args.req_dir))
    return RequirementStore(Path(args.repo_root) / "docs" / "engineering-qa" / "requirements")


def _ledger_store_for(args: argparse.Namespace) -> LedgerStore:
    if getattr(args, "ledger_dir", None):
        return LedgerStore(Path(args.ledger_dir))
    return LedgerStore(Path(args.repo_root) / "docs" / "engineering-qa" / "verification")


def _cmd_kb_search(args: argparse.Namespace) -> int:
    kb = _kb_for(args)
    hits = kb.search(args.query, modules=args.module or (), limit=args.limit)
    _print_json([h.to_dict() for h in hits])
    return 0


def _cmd_kb_patterns(args: argparse.Namespace) -> int:
    kb = _kb_for(args)
    _print_json(kb.repeated_patterns(threshold=args.threshold))
    return 0


def _cmd_kb_import(args: argparse.Namespace) -> int:
    kb = _kb_for(args)
    imported = import_defect_register(kb, Path(args.register_path))
    _print_json({"imported_count": len(imported), "imported_ids": imported, "total_bugs": len(kb.bugs())})
    return 0


def _cmd_kb_gaps(args: argparse.Namespace) -> int:
    kb = _kb_for(args)
    gaps = kb.coverage_gaps(repo_root=Path(args.repo_root))
    _print_json({"gap_count": len(gaps), "bugs": [b.to_dict() for b in gaps]})
    return 0 if not gaps else 2


def _cmd_req_create(args: argparse.Namespace) -> int:
    store = _req_store_for(args)
    req = store.create(args.title, args.text, requested_by=args.requested_by)
    _print_json(req.to_dict())
    return 2 if req.safety_conflicts else 0


def _cmd_req_show(args: argparse.Namespace) -> int:
    store = _req_store_for(args)
    req = store.load(args.req_id)
    _print_json(req.to_dict())
    return 0


def _cmd_incident_scan_logs(args: argparse.Namespace) -> int:
    findings = scan_logs([Path(p) for p in args.logs])
    _print_json({"finding_count": len(findings), "findings": findings})
    return 0 if not findings else 1


def _cmd_incident_capture(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root)
    kb = _kb_for(args)
    store = IncidentStore(root=repo_root / "artifacts" / "engineering_qa" / "incidents", kb=kb)
    inc = store.capture(
        IncidentKind(args.kind),
        args.title,
        args.error,
        modules=args.module or (),
    )
    _print_json(inc.to_dict())
    return 0


def _cmd_handoff_intake(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root)
    coord = StrategyCoordinator(
        req_store=_req_store_for(args),
        ledger_store=_ledger_store_for(args),
        repo_root=repo_root,
    )
    req, resp = coord.intake(
        StrategyFeatureRequest(
            request_id=args.request_id,
            title=args.title,
            objective=args.objective,
            description=args.description,
            target_paths=args.target_path or [],
            expected_behaviour=args.expected or [],
        )
    )
    _print_json({"requirement_id": req.req_id, "response": resp.to_dict()})
    return 0 if resp.status.value in ("NOT_READY", "READY") else 2


def _cmd_report(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root)
    req_store = _req_store_for(args)
    ledger_store = _ledger_store_for(args)
    kb = _kb_for(args)
    req = req_store.load(args.req_id)
    ledger = ledger_store.load(args.req_id, implementer_role=req.implementer_role)
    safety = full_safety_check(repo_root, require_feature_branch=not args.allow_main, base_ref=args.base_ref)
    rep = build_report(
        AcceptanceInputs(
            requirement=req,
            ledger=ledger,
            safety=safety,
            implementation_summary=args.summary or "",
            pr_url=args.pr_url,
            repo_root=repo_root,
        ),
        kb=kb,
    )
    if args.write:
        jp, mp = write_report(rep, out_dir=repo_root / "docs" / "engineering-qa" / "reports")
        rep["written_files"] = [str(jp), str(mp)]
    _print_json(rep)
    return 0 if rep["14_final_status"] == "PASS" else 2


def _cmd_backup(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root)
    archive = backup_paths(
        [Path(p) for p in args.paths],
        label=args.label,
        dest_dir=repo_root / "artifacts" / "engineering_qa" / "backups",
        repo_root=repo_root,
    )
    _print_json({"archive": str(archive), "manifest": str(archive.with_suffix(".sha256"))})
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    """Run BEQC's self-health diagnostics: security, code review, KB integrity & immutability."""
    repo_root = Path(args.repo_root)
    kb = _kb_for(args)
    sec = SecurityAgent().run(
        repo_root=repo_root,
        base_ref=args.base_ref,
        approved_prefixes=args.approve or (),
        require_feature_branch=not args.allow_main,
        run_order_routing_scanner=not args.skip_order_scanner,
    )
    rev = CodeReviewAgent().run(repo_root=repo_root, base_ref=args.base_ref)
    reg = RegressionAgent().run([], kb=kb, repo_root=repo_root, base_ref=args.base_ref)
    rel = ReliabilityAgent().run(kb=kb, repo_root=repo_root)
    verdicts = [sec.to_dict(), rev.to_dict(), reg.to_dict(), rel.to_dict()]
    all_ok = all(v["status"] == "PASS" for v in verdicts)
    _print_json({"ok": all_ok, "specialists": verdicts})
    return 0 if all_ok else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="beqc", description="BharatAlpha Engineering & QA Commander (BEQC) CLI")
    p.add_argument("--repo-root", default=str(REPO_ROOT), help="Repository root path")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("safety", help="Run trading-safety and diff verification checks")
    sp.add_argument("--base-ref", default=None)
    sp.add_argument("--allow-main", action="store_true")
    sp.set_defaults(func=_cmd_safety)

    sp = sub.add_parser("scope", help="Classify target paths and determine required approvals/tests")
    sp.add_argument("paths", nargs="+")
    sp.add_argument("--approve", action="append", default=[])
    sp.set_defaults(func=_cmd_scope)

    sp = sub.add_parser("kb-search", help="Search the engineering knowledge base before attempting a fix")
    sp.add_argument("query")
    sp.add_argument("--module", action="append", default=[])
    sp.add_argument("--limit", type=int, default=10)
    sp.add_argument("--kb-dir", default=None)
    sp.set_defaults(func=_cmd_kb_search)

    sp = sub.add_parser("kb-patterns", help="Report repeated failure patterns in the knowledge base")
    sp.add_argument("--threshold", type=int, default=2)
    sp.add_argument("--kb-dir", default=None)
    sp.set_defaults(func=_cmd_kb_patterns)

    sp = sub.add_parser("kb-import", help="Idempotently import defects from a markdown register")
    sp.add_argument("register_path")
    sp.add_argument("--kb-dir", default=None)
    sp.set_defaults(func=_cmd_kb_import)

    sp = sub.add_parser("kb-gaps", help="Verify every FIXED bug's regression test still exists")
    sp.add_argument("--kb-dir", default=None)
    sp.set_defaults(func=_cmd_kb_gaps)

    sp = sub.add_parser("req-create", help="Create a new tracked requirement with safety-conflict screening")
    sp.add_argument("--title", required=True)
    sp.add_argument("--text", required=True)
    sp.add_argument("--requested-by", default="user")
    sp.add_argument("--req-dir", default=None)
    sp.set_defaults(func=_cmd_req_create)

    sp = sub.add_parser("req-show", help="Display a tracked requirement")
    sp.add_argument("req_id")
    sp.add_argument("--req-dir", default=None)
    sp.set_defaults(func=_cmd_req_show)

    sp = sub.add_parser("incident-scan-logs", help="Scan log files for tracebacks, ERROR/CRITICAL lines, and pytest failures")
    sp.add_argument("logs", nargs="+")
    sp.set_defaults(func=_cmd_incident_scan_logs)

    sp = sub.add_parser("incident-capture", help="Open an incident and search KB for similar historical bugs")
    sp.add_argument("--kind", required=True, choices=[k.value for k in IncidentKind])
    sp.add_argument("--title", required=True)
    sp.add_argument("--error", required=True)
    sp.add_argument("--module", action="append", default=[])
    sp.add_argument("--kb-dir", default=None)
    sp.set_defaults(func=_cmd_incident_capture)

    sp = sub.add_parser("handoff-intake", help="Intake a Strategy Commander feature/experiment request")
    sp.add_argument("--request-id", required=True)
    sp.add_argument("--title", required=True)
    sp.add_argument("--objective", required=True)
    sp.add_argument("--description", required=True)
    sp.add_argument("--target-path", action="append", default=[])
    sp.add_argument("--expected", action="append", default=[])
    sp.set_defaults(func=_cmd_handoff_intake)

    sp = sub.add_parser("report", help="Compute and optionally write the 14-section acceptance report")
    sp.add_argument("req_id")
    sp.add_argument("--base-ref", default=None)
    sp.add_argument("--allow-main", action="store_true")
    sp.add_argument("--summary", default="")
    sp.add_argument("--pr-url", default=None)
    sp.add_argument("--write", action="store_true")
    sp.add_argument("--req-dir", default=None)
    sp.add_argument("--ledger-dir", default=None)
    sp.add_argument("--kb-dir", default=None)
    sp.set_defaults(func=_cmd_report)

    sp = sub.add_parser("backup", help="Create a timestamped backup archive + SHA-256 manifest of repo paths")
    sp.add_argument("--label", required=True)
    sp.add_argument("paths", nargs="+")
    sp.set_defaults(func=_cmd_backup)

    sp = sub.add_parser("doctor", help="Run BEQC specialist health diagnostics (Security, CodeReview, Regression, Reliability)")
    sp.add_argument("--base-ref", default=None)
    sp.add_argument("--allow-main", action="store_true")
    sp.add_argument("--approve", action="append", default=[])
    sp.add_argument("--skip-order-scanner", action="store_true")
    sp.add_argument("--kb-dir", default=None)
    sp.set_defaults(func=_cmd_doctor)

    return p


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
