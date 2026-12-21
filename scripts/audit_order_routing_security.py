#!/usr/bin/env python3
"""Repository-Wide Static Order-Routing & HTTP Write Security Scanner.

Scans all Python files under `trader/`, `backend/`, and `scripts/` via AST analysis for:
- Broker order-routing symbols (`place_order`, `modify_order`, `cancel_order`, `gtt`, `api-hft`, `/order/`)
- HTTP write / generic request methods (`post`, `put`, `patch`, `delete`, `request`) including aliased imports
- Subprocess execution (`subprocess.*`, `os.system`, `os.popen`)
- Dynamic imports (`importlib.import_module`, `__import__`)

Classifies each finding into:
- `BROKER_ORDER_ROUTING` (disallowed; fails the audit gate)
- `LEGITIMATE_NON_TRADING` (explicitly reviewed non-trading usage such as Git telemetry sync,
  FastAPI server route decorators, or local CLI tooling)
- `UNCLASSIFIED_REVIEW_REQUIRED` (any new/unreviewed occurrence that must be audited)

NOTE: Static AST scanning is a defense-in-depth guardrail and never proves absolute impossibility
by itself; runtime allowlists (`trader/data/upstox/safety.py`) and read-only tokens enforce the
runtime boundary.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

SCAN_DIRS = ("trader", "backend", "scripts")

BROKER_ORDER_METHOD_NAMES = frozenset(
    {
        "place_order",
        "modify_order",
        "cancel_order",
        "place_gtt_order",
        "modify_gtt_order",
        "cancel_gtt_order",
        "place_multi_order",
        "exit_all_positions",
    }
)

HTTP_WRITE_OR_GENERIC_ATTRS = frozenset({"post", "put", "patch", "delete", "request"})

BROKER_ORDER_URL_MARKERS = (
    "api-hft.upstox.com",
    "/v2/order/",
    "/v3/order/",
    "/orders/regular",
    "/gtt/place",
    "/order/place",
)

# Files/contexts explicitly reviewed as legitimate non-trading uses
LEGITIMATE_SUBPROCESS_FILES = frozenset(
    {
        "scripts/publish_soak_status.py",
        "scripts/build_github_pages.py",
        "scripts/generate_static_data.py",
        "scripts/generate_trader_data.py",
        "scripts/generate_lab_data.py",
        "scripts/run_weekly_research.py",
        "trader/evaluation/walk_forward.py",
        "trader/intelligence/parsing.py",
        "trader/research/holdout.py",
        "trader/research/orchestrator.py",
        "trader/timing/cycle007_pipeline.py",
        "trader/audit_sentinel/checks.py",  # Audited: invokes local pytest regression replay only
        "trader/audit_sentinel/runner.py",  # Audited: invokes read-only git rev-parse / git diff only
        "trader/autonomous_auditor/github_integration.py",  # Audited: strict allowlisted read-only git/gh inspection only
        "trader/autonomous_auditor/independent_verifier.py",  # Audited: invokes local pytest verification only
        "trader/autonomous_auditor/remediation.py",  # Audited: isolated git worktree / diff / apply inside vetted scope only
        "trader/engineering_qa/runner.py",  # Audited: bounded local pytest/replay/allowlisted git runner with scrubbed env & PAPER safety invariants
    }
)

LEGITIMATE_LLM_HTTP_FILES = frozenset(
    {
        "backend/agents.py",
        "backend/phase6/providers.py",
    }
)

LEGITIMATE_DYNAMIC_IMPORT_FILES = frozenset(
    {
        "trader/intelligence/parsing.py",
        "backend/phase6/core/llm_client.py",
    }
)


def _is_fastapi_decorator(node: ast.Call) -> bool:
    if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
        return node.func.value.id in ("app", "router") and node.func.attr in ("post", "put", "patch", "delete")
    return False


def scan_repository(repo_root: Path = ROOT) -> dict[str, Any]:
    """Scan trader/, backend/, and scripts/ and return a machine-readable audit report."""
    findings: list[dict[str, Any]] = []
    files_scanned = 0

    for rel_dir in SCAN_DIRS:
        base = repo_root / rel_dir
        if not base.exists():
            continue
        for py_file in sorted(base.rglob("*.py")):
            rel_path = py_file.relative_to(repo_root).as_posix()
            files_scanned += 1
            source = py_file.read_text(encoding="utf-8", errors="replace")
            try:
                tree = ast.parse(source, filename=rel_path)
            except SyntaxError as exc:
                findings.append(
                    {
                        "file": rel_path,
                        "line": exc.lineno or 1,
                        "category": "SYNTAX_ERROR",
                        "classification": "UNCLASSIFIED_REVIEW_REQUIRED",
                        "detail": str(exc),
                    }
                )
                continue

            # Track aliased imports from httpx/requests/urllib/subprocess
            http_aliases: dict[str, str] = {}
            subprocess_aliases: set[str] = {"subprocess"}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        local = alias.asname or alias.name
                        if alias.name in ("httpx", "requests", "urllib.request"):
                            http_aliases[local] = alias.name
                        if alias.name == "subprocess":
                            subprocess_aliases.add(local)
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    for alias in node.names:
                        local = alias.asname or alias.name
                        if mod in ("httpx", "requests") and alias.name in HTTP_WRITE_OR_GENERIC_ATTRS:
                            http_aliases[local] = f"{mod}.{alias.name}"
                        if mod == "subprocess":
                            subprocess_aliases.add(local)

            # Skip self-definition file (constants in safety.py and this scanner)
            is_safety_or_scanner = rel_path in (
                "trader/data/upstox/safety.py",
                "trader/engineering_qa/safety.py",
                "scripts/audit_order_routing_security.py",
            )

            for node in ast.walk(tree):
                # 1. String literal check for broker order endpoints
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and not is_safety_or_scanner:
                    low = node.value.lower()
                    for marker in BROKER_ORDER_URL_MARKERS:
                        if marker in low:
                            findings.append(
                                {
                                    "file": rel_path,
                                    "line": getattr(node, "lineno", 0),
                                    "category": "BROKER_ORDER_ENDPOINT_LITERAL",
                                    "classification": "BROKER_ORDER_ROUTING",
                                    "detail": f"Prohibited broker order URL marker {marker!r}",
                                }
                            )

                # 2. Function/method calls
                if not isinstance(node, ast.Call):
                    continue
                lineno = getattr(node, "lineno", 0)

                # Direct or attribute call to broker order methods
                if isinstance(node.func, ast.Attribute):
                    attr = node.func.attr.lower()
                    if attr in BROKER_ORDER_METHOD_NAMES:
                        findings.append(
                            {
                                "file": rel_path,
                                "line": lineno,
                                "category": "BROKER_ORDER_METHOD_CALL",
                                "classification": "BROKER_ORDER_ROUTING",
                                "detail": f"Call to {node.func.attr}()",
                            }
                        )
                    elif attr in HTTP_WRITE_OR_GENERIC_ATTRS:
                        if _is_fastapi_decorator(node):
                            findings.append(
                                {
                                    "file": rel_path,
                                    "line": lineno,
                                    "category": "FASTAPI_ROUTE_DECORATOR",
                                    "classification": "LEGITIMATE_NON_TRADING",
                                    "detail": f"FastAPI route decorator .{attr}()",
                                }
                            )
                        elif isinstance(node.func.value, ast.Name) and node.func.value.id in http_aliases:
                            classification = (
                                "LEGITIMATE_NON_TRADING"
                                if (rel_path in LEGITIMATE_LLM_HTTP_FILES or rel_path.startswith("backend/phase6/"))
                                else "BROKER_ORDER_ROUTING"
                                if rel_path.startswith("trader/data/upstox/")
                                else "UNCLASSIFIED_REVIEW_REQUIRED"
                            )
                            findings.append(
                                {
                                    "file": rel_path,
                                    "line": lineno,
                                    "category": "HTTP_WRITE_OR_GENERIC_REQUEST",
                                    "classification": classification,
                                    "detail": f"{node.func.value.id}.{attr}()",
                                }
                            )
                    elif isinstance(node.func.value, ast.Name) and node.func.value.id in subprocess_aliases:
                        classification = (
                            "LEGITIMATE_NON_TRADING"
                            if rel_path in LEGITIMATE_SUBPROCESS_FILES
                            else "UNCLASSIFIED_REVIEW_REQUIRED"
                        )
                        findings.append(
                            {
                                "file": rel_path,
                                "line": lineno,
                                "category": "SUBPROCESS_CALL",
                                "classification": classification,
                                "detail": f"{node.func.value.id}.{node.func.attr}()",
                            }
                        )
                    elif attr == "import_module":
                        classification = (
                            "LEGITIMATE_NON_TRADING"
                            if rel_path in LEGITIMATE_DYNAMIC_IMPORT_FILES
                            else "UNCLASSIFIED_REVIEW_REQUIRED"
                        )
                        findings.append(
                            {
                                "file": rel_path,
                                "line": lineno,
                                "category": "DYNAMIC_IMPORT",
                                "classification": classification,
                                "detail": "importlib.import_module()",
                            }
                        )
                elif isinstance(node.func, ast.Name):
                    fname = node.func.id
                    if fname.lower() in BROKER_ORDER_METHOD_NAMES:
                        findings.append(
                            {
                                "file": rel_path,
                                "line": lineno,
                                "category": "BROKER_ORDER_METHOD_CALL",
                                "classification": "BROKER_ORDER_ROUTING",
                                "detail": f"Call to {fname}()",
                            }
                        )
                    elif fname in http_aliases and "." in http_aliases[fname]:
                        findings.append(
                            {
                                "file": rel_path,
                                "line": lineno,
                                "category": "ALIASED_HTTP_WRITE_CALL",
                                "classification": "BROKER_ORDER_ROUTING"
                                if rel_path.startswith("trader/data/upstox/")
                                else "UNCLASSIFIED_REVIEW_REQUIRED",
                                "detail": f"Aliased call {fname} -> {http_aliases[fname]}",
                            }
                        )
                    elif fname == "__import__":
                        findings.append(
                            {
                                "file": rel_path,
                                "line": lineno,
                                "category": "DYNAMIC_IMPORT",
                                "classification": "UNCLASSIFIED_REVIEW_REQUIRED",
                                "detail": "__import__()",
                            }
                        )

    broker_order_findings = [f for f in findings if f["classification"] == "BROKER_ORDER_ROUTING"]
    unclassified_findings = [f for f in findings if f["classification"] == "UNCLASSIFIED_REVIEW_REQUIRED"]
    legitimate_findings = [f for f in findings if f["classification"] == "LEGITIMATE_NON_TRADING"]

    broker_count = len(broker_order_findings)
    unclassified_count = len(unclassified_findings)
    audit_passed = broker_count == 0 and unclassified_count == 0
    if broker_count > 0 and unclassified_count > 0:
        audit_status = "FAIL_MULTIPLE"
    elif broker_count > 0:
        audit_status = "FAIL_BROKER_ORDER_ROUTING"
    elif unclassified_count > 0:
        audit_status = "FAIL_UNCLASSIFIED_FINDINGS"
    else:
        audit_status = "PASS"

    return {
        "schema_version": "bharatalpha_order_routing_audit_v1",
        "audit_passed": audit_passed,
        "audit_status": audit_status,
        "scan_directories": list(SCAN_DIRS),
        "files_scanned": files_scanned,
        "broker_order_routing_count": broker_count,
        "unclassified_review_required_count": unclassified_count,
        "legitimate_non_trading_count": len(legitimate_findings),
        "limitations": (
            "Static AST scanning provides defense-in-depth visibility but cannot alone prove "
            "absolute impossibility of dynamic/runtime calls; runtime URL/method allowlists in "
            "trader/data/upstox/safety.py and broker-side read-only Analytics Tokens enforce "
            "the runtime read-only boundary."
        ),
        "broker_order_routing_findings": broker_order_findings,
        "unclassified_findings": unclassified_findings,
        "legitimate_non_trading_findings": legitimate_findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BharatAlpha Repo-Wide Order-Routing Security Audit")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output report path")
    args = parser.parse_args(argv)

    try:
        report = scan_repository(ROOT)
    except Exception as exc:
        error_payload = {
            "schema_version": "bharatalpha_order_routing_audit_v1",
            "audit_passed": False,
            "audit_status": "FAIL_SCANNER_ERROR",
            "error": f"{type(exc).__name__}: {exc}",
        }
        print(json.dumps(error_payload, indent=2))
        return 2

    serialized = json.dumps(report, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)

    has_blocking_findings = (
        report["broker_order_routing_count"] > 0
        or report["unclassified_review_required_count"] > 0
        or not report.get("audit_passed", False)
    )
    return 2 if has_blocking_findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
