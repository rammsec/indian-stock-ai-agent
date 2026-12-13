"""Configuration, hard safety invariants, and canonical path validation for BharatAlpha Autonomous Auditor."""

from __future__ import annotations

import os
import re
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

# Strictly protected paths outside autonomous remediation scope (require explicit human approval).
PROTECTED_STRATEGY_AND_MODEL_PREFIXES: Final[tuple[str, ...]] = (
    ".git/",
    "models/",
    "trader/strategies/",
    "trader/risk/",
    "trader/authority/",
    "trader/portfolio/",
    "trader/data/upstox/",
    "trader/data/tick_recorder.py",
    "trader/timing/live_paper_runner.py",
    "trader/timing/autonomous_session_controller.py",
    "trader/timing/candle_timing_agent.py",
    "trader/timing/central_directional_agent.py",
    "trader/intelligence/",
    "trader/evaluation/",
    "trader/research/",
    "data/lab/",
    "data/backtests/",
)

# Narrowly defined initial autonomous remediation scope (auditor/sentinel infrastructure only).
PERMITTED_REMEDIATION_PREFIXES: Final[tuple[str, ...]] = (
    "trader/autonomous_auditor/",
    "trader/audit_sentinel/",
    "tests/intraday/",
    "docs/autonomous-auditor/",
)

_WINDOWS_DRIVE_RE = re.compile(r"^[a-zA-Z]:")
_ENCODED_TRAVERSAL_RE = re.compile(r"%(?:2e|2f|5c|00)", re.IGNORECASE)
_DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]


class AuditorSafetyViolationError(RuntimeError):
    """Raised whenever paper-only, read-only, path-containment, or branch/scope invariants are violated."""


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


def _canonical_resolve_with_nonexistent(base: Path, rel_parts: list[str]) -> tuple[Path | None, str | None]:
    """Walk each component from canonical `base`, rejecting symlinks that escape or cannot be resolved."""
    current = base
    for idx, part in enumerate(rel_parts):
        nxt = current / part
        if nxt.is_symlink():
            try:
                resolved_link = nxt.resolve(strict=False)
            except OSError as exc:
                return None, f"Unresolvable symlink at `{part}` ({type(exc).__name__})"
            if not resolved_link.is_relative_to(base):
                return None, f"Symlink `{part}` escapes repository root."
            current = resolved_link
        elif nxt.exists():
            try:
                resolved_existing = nxt.resolve(strict=True)
            except OSError as exc:
                return None, f"Unresolvable path component `{part}` ({type(exc).__name__})"
            if not resolved_existing.is_relative_to(base):
                return None, f"Resolved path component `{part}` escapes repository root."
            current = resolved_existing
        else:
            # Non-existent tail: append remaining validated components (no '..' or symlinks possible)
            for tail_part in rel_parts[idx:]:
                current = current / tail_part
            break
    return current, None


def validate_remediation_path(
    candidate: str | Path,
    repo_root: Path | None = None,
) -> tuple[bool, Path | None, str]:
    """Canonical, traversal-proof, symlink-safe path validation (Finding A).

    Returns (permitted, canonical_resolved_path_or_None, reason).
    """
    raw = str(candidate) if isinstance(candidate, Path) else candidate
    if not isinstance(raw, str) or not raw.strip():
        return False, None, "Empty or non-string candidate path rejected."

    if "\x00" in raw or any(ord(ch) < 32 for ch in raw):
        return False, None, "Malformed path containing NUL or control characters rejected."

    if _ENCODED_TRAVERSAL_RE.search(raw):
        return False, None, "Ambiguous URL-encoded traversal/separator sequence rejected."

    stripped = raw.strip()
    if stripped.startswith(("\\\\", "//")):
        return False, None, f"UNC/network path `{stripped}` rejected."

    if _WINDOWS_DRIVE_RE.match(stripped):
        return False, None, f"Windows drive-letter absolute path `{stripped}` rejected."

    # Resolve canonical repository root
    root_candidate = repo_root if repo_root is not None else _DEFAULT_REPO_ROOT
    try:
        canonical_root = root_candidate.resolve(strict=True)
    except OSError as exc:
        return False, None, f"Repository root could not be resolved ({type(exc).__name__})."

    # Normalize separators for cross-platform POSIX/Windows handling
    unified = stripped.replace("\\", "/")

    # Handle absolute POSIX paths: only allow if strictly inside canonical_root, then convert to relative
    if unified.startswith("/"):
        try:
            abs_probe = Path(unified)
            # Reject explicit '..' segments in absolute paths before resolving
            if ".." in abs_probe.parts:
                return False, None, f"Parent traversal '..' in absolute path `{stripped}` rejected."
            resolved_abs = abs_probe.resolve(strict=False)
        except OSError as exc:
            return False, None, f"Absolute path could not be resolved ({type(exc).__name__})."
        if not resolved_abs.is_relative_to(canonical_root):
            return False, None, f"Absolute path `{stripped}` is outside canonical repository root."
        rel_from_abs = resolved_abs.relative_to(canonical_root).as_posix()
        unified = rel_from_abs

    # Reject explicit '..' components BEFORE resolution so traversal cannot be disguised
    raw_parts = [p for p in unified.split("/") if p not in ("", ".")]
    if not raw_parts:
        return False, None, "Path resolves to repository root; specific file within permitted scope required."
    if any(p == ".." for p in raw_parts):
        return False, None, f"Path traversal component '..' in `{stripped}` rejected."
    if any(p.casefold() == ".git" for p in raw_parts):
        return False, None, f"Git metadata path `{stripped}` is strictly prohibited."

    resolved_target, err = _canonical_resolve_with_nonexistent(canonical_root, raw_parts)
    if err is not None or resolved_target is None:
        return False, None, err or "Path resolution failed."

    if not resolved_target.is_relative_to(canonical_root):
        return False, None, f"Resolved path escapes canonical repository root `{canonical_root}`."

    # Check canonical relative path (case-insensitive for Windows parity)
    rel_posix = resolved_target.relative_to(canonical_root).as_posix()
    rel_folded = rel_posix.casefold()

    # Reject protected strategy, model, risk, broker, execution, or baseline paths
    for protected in PROTECTED_STRATEGY_AND_MODEL_PREFIXES:
        prot_folded = protected.casefold()
        prot_dir = prot_folded.rstrip("/")
        if rel_folded == prot_dir or rel_folded.startswith(prot_folded):
            return (
                False,
                None,
                f"Protected strategy/model/risk/broker/baseline path `{rel_posix}` requires explicit human approval.",
            )

    # Canonical containment check against permitted roots
    for allowed_prefix in PERMITTED_REMEDIATION_PREFIXES:
        allowed_root = (canonical_root / allowed_prefix.rstrip("/")).resolve(strict=False)
        allowed_folded = allowed_prefix.casefold()
        if resolved_target.is_relative_to(allowed_root) and rel_folded.startswith(allowed_folded):
            return (
                True,
                resolved_target,
                f"Canonical path `{rel_posix}` is strictly within permitted remediation root `{allowed_prefix}`.",
            )

    return (
        False,
        None,
        f"Canonical path `{rel_posix}` is outside permitted autonomous remediation scope; requires human approval.",
    )


def is_path_in_permitted_remediation_scope(
    rel_path: str | Path,
    *,
    repo_root: Path | None = None,
) -> tuple[bool, str]:
    """Return (permitted, reason) using canonical path & symlink containment validation."""
    permitted, _, reason = validate_remediation_path(rel_path, repo_root=repo_root)
    return permitted, reason


def is_protected_trading_path(rel_path: str) -> bool:
    """Return True if rel_path touches any protected strategy, risk, broker, model, or baseline path."""
    unified = rel_path.replace("\\", "/").lstrip("./").casefold()
    for protected in PROTECTED_STRATEGY_AND_MODEL_PREFIXES:
        prot_folded = protected.casefold()
        if unified == prot_folded.rstrip("/") or unified.startswith(prot_folded):
            return True
    return False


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
    propose_remediations: bool = False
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
        return self.repo_root / "artifacts" / "autonomous_auditor_security"
