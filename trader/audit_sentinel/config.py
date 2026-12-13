"""Configuration and validation for BharatAlpha Audit Sentinel."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .models import AuditMode, SentinelConfigError

SAFETY_SENSITIVE_PREFIXES: tuple[str, ...] = (
    "trader/data/upstox/",
    "trader/timing/live_paper_runner.py",
    "trader/timing/autonomous_session_controller.py",
    "trader/authority/",
    "trader/risk/",
    "trader/portfolio/",
    "trader/audit_sentinel/",
    "trader/autonomous_auditor/",
    "scripts/audit_order_routing_security.py",
    ".github/workflows/",
)


@dataclass(frozen=True)
class SentinelConfig:
    repo_root: Path
    mode: AuditMode = AuditMode.LOCAL
    base_ref: str | None = None
    output_dir: Path | None = None
    run_pytest_regression: bool = False
    require_test_evidence: bool = False
    changed_files_override: tuple[str, ...] | None = None

    def validate(self) -> None:
        if not isinstance(self.repo_root, Path) or not self.repo_root.exists() or not self.repo_root.is_dir():
            raise SentinelConfigError(f"Invalid repo_root: {self.repo_root!r}")
        if not isinstance(self.mode, AuditMode):
            raise SentinelConfigError(f"Unsupported audit mode: {self.mode!r}")

    @property
    def resolved_output_dir(self) -> Path:
        if self.output_dir is not None:
            return self.output_dir
        return self.repo_root / "artifacts" / "audit_sentinel"
