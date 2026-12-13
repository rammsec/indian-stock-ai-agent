"""Configuration, safety invariants, and strict scope boundaries for BharatAlpha Autonomous Auditor."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .models import AuditorMode

TRADING_MODE: Final[str] = "PAPER"
LIVE_ORDERS_ENABLED: Final[bool] = False
LIVE_TRADING_ENABLED: Final[bool] = False
READ_ONLY_MODE: Final[bool] = True

MAX_REMEDIATION_CYCLES_HARD_LIMIT: Final[int] = 3
AUTO_MERGE_ALLOWED: Final[bool] = False
DIRECT_PUSH_TO_MAIN_ALLOWED: Final[bool] = False
FORBIDDEN_TARGET_BRANCHES: Final[frozenset[str]] = frozenset({"main", "master"})

# Files/prefixes strictly outside autonomous remediation scope: require explicit human approval.
PROTECTED_STRATEGY_AND_MODEL_PREFIXES: Final[tuple[str, ...]] = (
    "models/",
    "trader/strategies/",
    "trader/risk/",
    "trader/intelligence/ml_setup_scorer.py",
    "trader/timing/candle_timing_agent.py",
    "trader/timing/central_directional_agent.py",
    "trader/evaluation/",
    "data/lab/sealed_holdout_registry.json",
    "data/backtests/",
)

# Paths allowed for minimal automated security/reliability/workflow remediations.
PERMITTED_REMEDIATION_PREFIXES: Final[tuple[str, ...]] = (
    "trader/audit_sentinel/",
    "trader/autonomous_auditor/",
    "trader/data/upstox/",
    "trader/data/tick_recorder.py",
    "trader/timing/live_paper_runner.py",
    "trader/timing/autonomous_session_controller.py",
    "scripts/audit_order_routing_security.py",
    ".github/workflows/",
    "tests/intraday/",
    "docs/",
)


class AuditorSafetyViolationError(RuntimeError):
    """Raised whenever paper-only, read-only, or branch/scope invariants are violated."""


class AuditorConfigError(ValueError):
    """Raised when Autonomous Auditor configuration is invalid."""


def assert_auditor_safety_invariants() -> dict[str, object]:
    """Fail-closed verification of all hard paper-only and read-only safety invariants."""
    if (
        TRADING_MODE != "PAPER"
        or LIVE_ORDERS_ENABLED
        or LIVE_TRADING_ENABLED
        or not READ_ONLY_MODE
        or AUTO_MERGE_ALLOWED
        or DIRECT_PUSH_TO_MAIN_ALLOWED
    ):
        raise AuditorSafetyViolationError(
            "SAFETY VIOLATION: Autonomous Auditor module constants violate paper-only / read-only invariants."
        )

    env_mode = os.environ.get("TRADING_MODE", "PAPER").strip().upper()
    if env_mode != "PAPER":
        raise AuditorSafetyViolationError(
            f"SAFETY VIOLATION: TRADING_MODE must be 'PAPER' (got {env_mode!r})."
        )

    for key in ("LIVE_ORDERS_ENABLED", "LIVE_TRADING_ENABLED"):
        raw = os.environ.get(key, "false").strip().lower()
        if raw not in ("false", "0", "no", "off", ""):
            raise AuditorSafetyViolationError(
                f"SAFETY VIOLATION: {key} must be 'false' (got {raw!r})."
            )

    raw_ro = os.environ.get("READ_ONLY_MODE", "true").strip().lower()
    if raw_ro not in ("true", "1", "yes", "on", ""):
        raise AuditorSafetyViolationError(
            f"SAFETY VIOLATION: READ_ONLY_MODE must be 'true' (got {raw_ro!r})."
        )

    return {
        "TRADING_MODE": TRADING_MODE,
        "LIVE_ORDERS_ENABLED": LIVE_ORDERS_ENABLED,
        "LIVE_TRADING_ENABLED": LIVE_TRADING_ENABLED,
        "READ_ONLY_MODE": READ_ONLY_MODE,
        "AUTO_MERGE_ALLOWED": AUTO_MERGE_ALLOWED,
        "DIRECT_PUSH_TO_MAIN_ALLOWED": DIRECT_PUSH_TO_MAIN_ALLOWED,
        "verified": True,
    }


def is_path_in_permitted_remediation_scope(rel_path: str) -> tuple[bool, str]:
    """Return (permitted, reason). Blocks strategy, model, risk, and baseline files."""
    normalized = rel_path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/")
    for blocked in PROTECTED_STRATEGY_AND_MODEL_PREFIXES:
        if normalized == blocked or normalized.startswith(blocked):
            return (
                False,
                f"Protected strategy/model/risk/baseline path `{normalized}` requires explicit human approval.",
            )
    for allowed in PERMITTED_REMEDIATION_PREFIXES:
        if normalized == allowed or normalized.startswith(allowed):
            return True, f"Path `{normalized}` is within permitted reliability/security remediation scope."
    return (
        False,
        f"Path `{normalized}` is outside permitted autonomous remediation scope; requires human approval.",
    )


def assert_not_protected_branch(branch_name: str | None) -> None:
    """Block any remediation or mutation operation targeting main/master."""
    if branch_name and branch_name.strip().lower() in FORBIDDEN_TARGET_BRANCHES:
        raise AuditorSafetyViolationError(
            f"SAFETY VIOLATION: Autonomous remediation is prohibited on protected branch {branch_name!r}."
        )


@dataclass(frozen=True)
class AuditorConfig:
    repo_root: Path
    mode: AuditorMode = AuditorMode.FULL
    base_ref: str | None = "origin/main"
    pr_number: int | None = None
    output_root: Path | None = None
    max_remediation_cycles: int = MAX_REMEDIATION_CYCLES_HARD_LIMIT
    apply_remediations: bool = False
    run_full_pytest: bool = False
    run_sentinel_tests: bool = True
    require_test_evidence: bool = True
    run_mutation_probes: bool = True
    inspect_github: bool = True
    workflow_run_limit: int = 10

    def validate(self) -> None:
        assert_auditor_safety_invariants()
        if not isinstance(self.repo_root, Path) or not self.repo_root.exists() or not self.repo_root.is_dir():
            raise AuditorConfigError(f"Invalid repo_root: {self.repo_root!r}")
        if not isinstance(self.mode, AuditorMode):
            raise AuditorConfigError(f"Invalid mode: {self.mode!r}")
        if not isinstance(self.max_remediation_cycles, int) or isinstance(self.max_remediation_cycles, bool):
            raise AuditorConfigError("max_remediation_cycles must be an exact integer")
        if self.max_remediation_cycles < 1 or self.max_remediation_cycles > MAX_REMEDIATION_CYCLES_HARD_LIMIT:
            raise AuditorConfigError(
                f"max_remediation_cycles must be between 1 and {MAX_REMEDIATION_CYCLES_HARD_LIMIT} "
                f"(got {self.max_remediation_cycles})"
            )
        if self.workflow_run_limit < 1 or self.workflow_run_limit > 50:
            raise AuditorConfigError("workflow_run_limit must be between 1 and 50")

    @property
    def resolved_output_root(self) -> Path:
        if self.output_root is not None:
            return self.output_root
        return self.repo_root / "artifacts" / "autonomous_auditor"
