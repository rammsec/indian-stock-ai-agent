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
    allow_test_override: bool = False

    def validate(self) -> None:
        import os

        if not isinstance(self.repo_root, Path) or not self.repo_root.exists() or not self.repo_root.is_dir():
            raise SentinelConfigError(f"Invalid repo_root: {self.repo_root!r}")
        if not isinstance(self.mode, AuditMode):
            raise SentinelConfigError(f"Unsupported audit mode: {self.mode!r}")
        if self.changed_files_override is not None:
            in_ci = (
                os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"
                or os.environ.get("CI", "").strip().lower() == "true"
            )
            if in_ci and not self.allow_test_override:
                raise SentinelConfigError(
                    "changed_files_override is prohibited in CI/production PR mode; real git diff is mandatory."
                )
            if self.mode == AuditMode.PR and not self.allow_test_override and not self.changed_files_override:
                raise SentinelConfigError(
                    "Empty changed_files_override in PR mode requires explicit allow_test_override=True."
                )

    @property
    def resolved_output_dir(self) -> Path:
        if self.output_dir is not None:
            return self.output_dir
        return self.repo_root / "artifacts" / "audit_sentinel"
