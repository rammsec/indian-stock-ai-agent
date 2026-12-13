"""Redacted, atomic, SHA-bound 11-file security evidence package writer (Section 11)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

from .models import AutonomousAuditBundle

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE)
_BASIC_AUTH_RE = re.compile(r"(Basic\s+)[A-Za-z0-9+/=]{8,}", re.IGNORECASE)
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:code|token|access_token|api_key|api_secret|password|secret|requestId|session)=)[^&\s\"']+",
    re.IGNORECASE,
)
_KV_SECRET_RE = re.compile(
    r"((?:api[_-]?key|api[_-]?secret|access[_-]?token|refresh[_-]?token|password|passwd|cookie|set-cookie|authorization)\s*[:=]\s*['\"]?)([^\s'\",;}{]{6,})",
    re.IGNORECASE,
)
_GH_TOKEN_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{16,}\b")

_SENSITIVE_ENV_NAMES: Final[tuple[str, ...]] = (
    "UPSTOX_API_KEY",
    "UPSTOX_API_SECRET",
    "UPSTOX_ACCESS_TOKEN",
    "UPSTOX_ANALYTICS_ACCESS_TOKEN",
    "KITE_API_KEY",
    "KITE_ACCESS_TOKEN",
    "ANGEL_API_KEY",
    "ANGEL_FEED_TOKEN",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
)

REQUIRED_EVIDENCE_FILES: Final[tuple[str, ...]] = (
    "audit_report.json",
    "audit_report.md",
    "findings.json",
    "root_cause_report.json",
    "remediation_report.json",
    "independent_verification.json",
    "test_results.json",
    "sentinel_report.json",
    "workflow_security_report.json",
    "git_diff.patch",
    "readiness_assessment.json",
)


def utc_now_iso() -> str:
    """Return an explicit UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat()


def redact_sensitive_text(text: str) -> str:
    """Scrub API tokens, JWTs, Bearer/Basic auth headers, cookies, passwords, and env secrets."""
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", text)
    redacted = _BASIC_AUTH_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _JWT_RE.sub("[REDACTED_JWT]", redacted)
    redacted = _GH_TOKEN_RE.sub("[REDACTED_GH_TOKEN]", redacted)
    redacted = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _KV_SECRET_RE.sub(r"\1[REDACTED]", redacted)
    for env_name in _SENSITIVE_ENV_NAMES:
        val = os.environ.get(env_name, "")
        if val and len(val) >= 6:
            redacted = redacted.replace(val, "[REDACTED_SECRET]")
    return redacted


def redact_payload(obj: Any) -> Any:
    """Recursively redact sensitive strings inside dicts/lists/tuples."""
    if isinstance(obj, str):
        return redact_sensitive_text(obj)
    if isinstance(obj, list):
        return [redact_payload(item) for item in obj]
    if isinstance(obj, tuple):
        return [redact_payload(item) for item in obj]
    if isinstance(obj, dict):
        return {str(k): redact_payload(v) for k, v in obj.items()}
    return obj


def atomic_write_text(path: Path, content: str) -> Path:
    """Atomically write UTF-8 text via a temporary sibling file and os.replace()."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)
    return path


def atomic_write_json(path: Path, payload: Any) -> Path:
    """Atomically write a redacted JSON document."""
    safe = redact_payload(payload)
    serialized = json.dumps(safe, indent=2, sort_keys=False) + "\n"
    return atomic_write_text(path, serialized)


def _envelope(
    bundle: AutonomousAuditBundle,
    *,
    result: str,
    exit_code: int | None,
    evidence_location: Path,
    independently_verified: bool,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "repository": "rammsec/indian-stock-ai-agent",
        "branch": bundle.branch,
        "commit_sha": bundle.head_sha,
        "base_sha": bundle.base_sha,
        "timestamp_utc": bundle.completed_at_utc,
        "command_executed": bundle.command_executed or f"python3 -m trader.autonomous_auditor.cli --mode {bundle.mode.value}",
        "exit_code": exit_code,
        "result": result,
        "evidence_location": str(evidence_location),
        "independently_verified": independently_verified,
        **payload,
    }


def write_evidence_package(
    bundle: AutonomousAuditBundle,
    markdown_report: str,
    output_root: Path,
    *,
    git_diff_patch: str = "",
) -> dict[str, Path]:
    """Write all 11 permanent, redacted, SHA-bound evidence files under `<output_root>/<run_id>/`."""
    run_dir = output_root / bundle.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    bundle.evidence_dir = str(run_dir)
    indep_ok = bundle.verification.independent_verifier_ran and bundle.verification.status.value == "PASS"

    written: dict[str, Path] = {}
    written["audit_report.json"] = atomic_write_json(
        run_dir / "audit_report.json",
        _envelope(
            bundle,
            result=bundle.readiness.overall_verdict.value,
            exit_code=bundle.verification.sentinel_exit_code,
            evidence_location=run_dir / "audit_report.json",
            independently_verified=indep_ok,
            payload=bundle.to_dict(),
        ),
    )
    written["audit_report.md"] = atomic_write_text(
        run_dir / "audit_report.md",
        redact_sensitive_text(markdown_report),
    )
    written["findings.json"] = atomic_write_json(
        run_dir / "findings.json",
        _envelope(
            bundle,
            result="CLEAN" if not bundle.findings else "FINDINGS_DETECTED",
            exit_code=0 if not bundle.findings else 1,
            evidence_location=run_dir / "findings.json",
            independently_verified=indep_ok,
            payload={
                "run_id": bundle.run_id,
                "findings_count": len(bundle.findings),
                "findings": [f.to_dict() for f in bundle.findings],
            },
        ),
    )
    written["root_cause_report.json"] = atomic_write_json(
        run_dir / "root_cause_report.json",
        _envelope(
            bundle,
            result="OK",
            exit_code=0,
            evidence_location=run_dir / "root_cause_report.json",
            independently_verified=indep_ok,
            payload={
                "run_id": bundle.run_id,
                "root_causes_count": len(bundle.root_causes),
                "root_causes": [r.to_dict() for r in bundle.root_causes],
            },
        ),
    )
    written["remediation_report.json"] = atomic_write_json(
        run_dir / "remediation_report.json",
        _envelope(
            bundle,
            result="OK",
            exit_code=0,
            evidence_location=run_dir / "remediation_report.json",
            independently_verified=indep_ok,
            payload={
                "run_id": bundle.run_id,
                "remediations_count": len(bundle.remediations),
                "remediations": [r.to_dict() for r in bundle.remediations],
            },
        ),
    )
    written["independent_verification.json"] = atomic_write_json(
        run_dir / "independent_verification.json",
        _envelope(
            bundle,
            result=bundle.verification.status.value,
            exit_code=bundle.verification.sentinel_exit_code,
            evidence_location=run_dir / "independent_verification.json",
            independently_verified=bundle.verification.independent_verifier_ran,
            payload=bundle.verification.to_dict(),
        ),
    )
    written["test_results.json"] = atomic_write_json(
        run_dir / "test_results.json",
        _envelope(
            bundle,
            result=bundle.verification.status.value,
            exit_code=bundle.verification.sentinel_exit_code,
            evidence_location=run_dir / "test_results.json",
            independently_verified=bundle.verification.independent_verifier_ran,
            payload={
                "run_id": bundle.run_id,
                "sentinel_overall_status": bundle.verification.sentinel_overall_status,
                "sentinel_exit_code": bundle.verification.sentinel_exit_code,
                "pytest_runs": [p.to_dict() for p in bundle.verification.pytest_runs],
                "mutation_probes": [m.to_dict() for m in bundle.verification.mutation_probes],
            },
        ),
    )
    written["sentinel_report.json"] = atomic_write_json(
        run_dir / "sentinel_report.json",
        _envelope(
            bundle,
            result=bundle.verification.sentinel_overall_status,
            exit_code=bundle.verification.sentinel_exit_code,
            evidence_location=run_dir / "sentinel_report.json",
            independently_verified=bundle.verification.independent_verifier_ran,
            payload=dict(bundle.verification.sentinel_report_summary),
        ),
    )
    written["workflow_security_report.json"] = atomic_write_json(
        run_dir / "workflow_security_report.json",
        _envelope(
            bundle,
            result=bundle.log_investigation.status.value,
            exit_code=0 if bundle.log_investigation.status.value == "PASS" else 2,
            evidence_location=run_dir / "workflow_security_report.json",
            independently_verified=bundle.log_investigation.github_cli_available,
            payload=bundle.log_investigation.to_dict(),
        ),
    )
    written["git_diff.patch"] = atomic_write_text(
        run_dir / "git_diff.patch",
        redact_sensitive_text(git_diff_patch),
    )
    written["readiness_assessment.json"] = atomic_write_json(
        run_dir / "readiness_assessment.json",
        _envelope(
            bundle,
            result=bundle.readiness.overall_verdict.value,
            exit_code=0 if bundle.readiness.engineering_readiness.value == "PASS" else 2,
            evidence_location=run_dir / "readiness_assessment.json",
            independently_verified=indep_ok,
            payload=bundle.readiness.to_dict(),
        ),
    )
    return written
