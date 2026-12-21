"""Change-authority scope policy for BEQC.

BEQC has broad authority, but not unlimited authority. Every path it intends to change is
classified into one of four tiers:

* ``GENERAL``          – autonomous (docs, tests, tooling, dashboards, backend research pipeline...).
* ``TRADING_LOGIC``    – autonomous *within the approved requirement scope*; strategy research and the
                         approved paper-trading implementation. Mandatory targeted safety regression.
* ``SAFETY_CRITICAL``  – execution authority, risk controls, broker adapters, live session runners,
                         CI workflows and BEQC's own safety layer. Requires an explicit user approval
                         recorded on the requirement, plus the safety regression suite.
* ``FORBIDDEN``        – never modified autonomously: git internals, secrets/credentials, the sealed
                         holdout registry and immutable historical research reports, anything outside
                         the repository.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Final, Iterable

from .models import PathTier

FORBIDDEN_PREFIXES: Final[tuple[str, ...]] = (".git/",)
FORBIDDEN_EXACT: Final[frozenset[str]] = frozenset(
    {
        "data/lab/sealed_holdout_registry.json",
        "data/lab/research_cycle_report.json",
        "data/lab/cycle_002_report.json",
        "data/lab/cycle_003_report.json",
        "data/lab/cycle_003_30m_track.json",
        "data/lab/cycle_003_integrity_reassessment.json",
        "data/lab/cycle_003_phase11_3_1_reassessment.json",
        "data/lab/cycle_003_phase11_3_reassessment.json",
        "data/lab/cycle_004_report.json",
        "data/lab/cycle_005_report.json",
        "data/lab/cycle_005_report_v2.json",
    }
)
_FORBIDDEN_EXACT_FOLDED: Final[frozenset[str]] = frozenset(p.casefold() for p in FORBIDDEN_EXACT)
#: Case-insensitive glob patterns for immutable historical research artefacts.
FORBIDDEN_PATTERNS: Final[tuple[str, ...]] = (
    "data/lab/cycle_00*.json",
    "data/lab/history/*",
)
#: Glob patterns (matched case-insensitively against the basename and full path) for secret material.
SECRET_GLOBS: Final[tuple[str, ...]] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "*secret*",
    "*credential*",
    "*access_token*",
    "*.token",
)

SAFETY_CRITICAL_PREFIXES: Final[tuple[str, ...]] = (
    "trader/authority/",
    "trader/risk/",
    "trader/portfolio/",
    "trader/data/upstox/",
    "trader/data/tick_recorder.py",
    "trader/timing/live_paper_runner.py",
    "trader/timing/autonomous_session_controller.py",
    "trader/arbitrage/paired_executor.py",
    "scripts/run_live_paper_session.py",
    "scripts/run_upstox_live_collector.py",
    "scripts/audit_order_routing_security.py",
    "scripts/windows/",
    ".github/workflows/",
    "trader/autonomous_auditor/config.py",
    "trader/engineering_qa/safety.py",
    "trader/engineering_qa/scope.py",
    "trader/engineering_qa/runner.py",
    "config/",
)

TRADING_LOGIC_PREFIXES: Final[tuple[str, ...]] = (
    "trader/strategies/",
    "trader/research/",
    "trader/intelligence/",
    "trader/evaluation/",
    "trader/timing/",
    "trader/agents/",
    "trader/paper/",
    "trader/lab/",
    "trader/arbitrage/",
    "trader/features/",
    "trader/data/",
    "backend/phase6/",
    "backend/prediction/",
    "backend/council/",
    "backend/backtesting/",
    "models/",
    "data/",
)

#: Mandatory safety regression suite for any TRADING_LOGIC or SAFETY_CRITICAL change.
SAFETY_REGRESSION_SUITE: Final[tuple[str, ...]] = (
    "tests/engineering_qa",
    "tests/intraday/test_authority_and_execution_gate.py",
    "tests/intraday/test_risk_engine.py",
    "tests/intraday/test_remed01_authority_risk_capital.py",
    "tests/intraday/test_remed02_deferred_hardening.py",
    "tests/intraday/test_autonomous_qa_remediation.py",
    "tests/intraday/test_forward_soak_autonomous_long_only.py",
    "tests/intraday/test_audit_security_and_hardening.py",
)


@dataclass(frozen=True)
class PathClassification:
    path: str
    tier: PathTier
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "tier": self.tier.value, "reason": self.reason}


_WINDOWS_RESERVED_NAMES: Final[frozenset[str]] = frozenset(
    {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
)


def normalise_repo_path(candidate: str | Path, repo_root: Path) -> str | None:
    """Return a canonical repo-relative POSIX path, or ``None`` if it escapes the repository."""
    raw_orig = str(candidate)
    if "\x00" in raw_orig:
        return None
    raw = raw_orig.strip().replace("\\", "/")
    if not raw:
        return None
    # Reject Windows UNC paths (\\server\share or //server/share), device paths, and drive-letter paths (C:/...)
    if raw.startswith("//") or (len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":"):
        return None
    # Reject Windows reserved device names on any path segment (e.g. CON, NUL, AUX, COM1, LPT1.txt)
    for seg in raw.split("/"):
        stem = seg.split(".", 1)[0].strip().casefold()
        if stem in _WINDOWS_RESERVED_NAMES:
            return None
    root = repo_root.resolve()
    p = Path(raw)
    if not p.is_absolute():
        p = root / p
    try:
        resolved = p.resolve(strict=False)
    except OSError:
        return None
    if not resolved.is_relative_to(root):
        return None
    rel = resolved.relative_to(root).as_posix()
    return rel if rel not in ("", ".") else None


_BROAD_SECRET_GLOBS: Final[frozenset[str]] = frozenset({"*secret*", "*credential*"})
_TEST_SOURCE_SUFFIXES: Final[tuple[str, ...]] = (".py", ".md")


def _matches_secret(rel: str) -> bool:
    lowered = rel.casefold()
    name = PurePosixPath(lowered).name
    in_tests = lowered.startswith("tests/")
    for g in SECRET_GLOBS:
        if g in _BROAD_SECRET_GLOBS and in_tests and name.endswith(_TEST_SOURCE_SUFFIXES):
            continue  # e.g. tests/test_secrets_handling.py is a test file, not secret material
        if fnmatch.fnmatchcase(name, g) or fnmatch.fnmatchcase(lowered, g):
            return True
    return False


def classify_path(candidate: str | Path, repo_root: Path) -> PathClassification:
    rel = normalise_repo_path(candidate, repo_root)
    if rel is None:
        return PathClassification(str(candidate), PathTier.FORBIDDEN, "outside the repository or unresolvable")
    folded = rel.casefold()
    if any(folded == p.rstrip("/") or folded.startswith(p) for p in FORBIDDEN_PREFIXES):
        return PathClassification(rel, PathTier.FORBIDDEN, "git internals")
    if folded in _FORBIDDEN_EXACT_FOLDED or any(fnmatch.fnmatchcase(folded, pat) for pat in FORBIDDEN_PATTERNS):
        return PathClassification(rel, PathTier.FORBIDDEN, "sealed holdout / immutable historical research report")
    if _matches_secret(rel):
        return PathClassification(rel, PathTier.FORBIDDEN, "secret / credential material")
    for prefix in SAFETY_CRITICAL_PREFIXES:
        pf = prefix.rstrip("/").casefold()
        if folded == pf or folded.startswith(pf + "/"):
            return PathClassification(rel, PathTier.SAFETY_CRITICAL, f"execution-safety surface `{prefix}`")
    for prefix in TRADING_LOGIC_PREFIXES:
        pf = prefix.rstrip("/").casefold()
        if folded == pf or folded.startswith(pf + "/"):
            return PathClassification(rel, PathTier.TRADING_LOGIC, f"strategy / paper-trading logic `{prefix}`")
    return PathClassification(rel, PathTier.GENERAL, "general engineering scope")


@dataclass
class ScopeDecision:
    allowed: bool
    classifications: list[PathClassification] = field(default_factory=list)
    blocked: list[PathClassification] = field(default_factory=list)
    needs_approval: list[PathClassification] = field(default_factory=list)
    required_test_suites: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "classifications": [c.to_dict() for c in self.classifications],
            "blocked": [c.to_dict() for c in self.blocked],
            "needs_approval": [c.to_dict() for c in self.needs_approval],
            "required_test_suites": list(self.required_test_suites),
        }


def _approval_matches(rel_path: str, prefix: str) -> bool:
    """Match an approved prefix strictly on path-segment boundaries and reject overly broad roots."""
    norm_pref = prefix.strip().replace("\\", "/")
    while norm_pref.startswith("./"):
        norm_pref = norm_pref[2:]
    norm_pref = norm_pref.rstrip("/").casefold()
    if not norm_pref or ".." in norm_pref.split("/"):
        return False
    parts = [p for p in norm_pref.split("/") if p]
    # Disallow overly broad single-segment prefixes like "trader/" that would blanket-approve all safety layers
    if len(parts) < 2 and norm_pref not in ("config", ".github"):
        return False
    folded = rel_path.casefold()
    return folded == norm_pref or folded.startswith(norm_pref + "/")


def evaluate_change_set(
    paths: Iterable[str | Path],
    repo_root: Path,
    *,
    approved_prefixes: Iterable[str] = (),
) -> ScopeDecision:
    """Decide whether BEQC may change ``paths``.

    ``approved_prefixes`` are the SAFETY_CRITICAL path prefixes the user explicitly approved for the
    current requirement. FORBIDDEN paths can never be approved through this mechanism.
    """
    approved = tuple(p for p in approved_prefixes if p.strip())
    decision = ScopeDecision(allowed=True)
    needs_safety_suite = False
    for p in paths:
        c = classify_path(p, repo_root)
        decision.classifications.append(c)
        if c.tier is PathTier.FORBIDDEN:
            decision.blocked.append(c)
        elif c.tier is PathTier.SAFETY_CRITICAL:
            needs_safety_suite = True
            if not any(_approval_matches(c.path, a) for a in approved):
                decision.needs_approval.append(c)
        elif c.tier is PathTier.TRADING_LOGIC:
            needs_safety_suite = True
    if decision.blocked or decision.needs_approval:
        decision.allowed = False
    if needs_safety_suite:
        decision.required_test_suites = list(SAFETY_REGRESSION_SUITE)
    return decision
