"""Redacted, atomic, timestamped evidence package persistence for BharatAlpha Autonomous Auditor."""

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
    "root_cause_analysis.json",
    "remediation_log.json",
    "verification_results.json",
    "workflow_evidence.json",
    "test_results.json",
    "readiness_decision.json",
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


def write_evidence_package(
    bundle: AutonomousAuditBundle,
    markdown_report: str,
    output_root: Path,
) -> dict[str, Path]:
    """Write all 9 permanent, redacted evidence package artifacts under `<output_root>/<run_id>/`."""
    run_dir = output_root / bundle.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    bundle.evidence_dir = str(run_dir)

    written: dict[str, Path] = {}
    written["audit_report.json"] = atomic_write_json(run_dir / "audit_report.json", bundle.to_dict())
    written["audit_report.md"] = atomic_write_text(
        run_dir / "audit_report.md",
        redact_sensitive_text(markdown_report),
    )
    written["findings.json"] = atomic_write_json(
        run_dir / "findings.json",
        {
            "run_id": bundle.run_id,
            "generated_at_utc": bundle.completed_at_utc,
            "findings_count": len(bundle.findings),
            "findings": [f.to_dict() for f in bundle.findings],
        },
    )
    written["root_cause_analysis.json"] = atomic_write_json(
        run_dir / "root_cause_analysis.json",
        {
            "run_id": bundle.run_id,
            "generated_at_utc": bundle.completed_at_utc,
            "root_causes_count": len(bundle.root_causes),
            "root_causes": [r.to_dict() for r in bundle.root_causes],
        },
    )
    written["remediation_log.json"] = atomic_write_json(
        run_dir / "remediation_log.json",
        {
            "run_id": bundle.run_id,
            "generated_at_utc": bundle.completed_at_utc,
            "remediations_count": len(bundle.remediations),
            "remediations": [r.to_dict() for r in bundle.remediations],
        },
    )
    written["verification_results.json"] = atomic_write_json(
        run_dir / "verification_results.json",
        bundle.verification.to_dict(),
    )
    written["workflow_evidence.json"] = atomic_write_json(
        run_dir / "workflow_evidence.json",
        bundle.log_investigation.to_dict(),
    )
    written["test_results.json"] = atomic_write_json(
        run_dir / "test_results.json",
        {
            "run_id": bundle.run_id,
            "generated_at_utc": bundle.completed_at_utc,
            "sentinel_overall_status": bundle.verification.sentinel_overall_status,
            "sentinel_exit_code": bundle.verification.sentinel_exit_code,
            "pytest_runs": [p.to_dict() for p in bundle.verification.pytest_runs],
            "mutation_probes": [m.to_dict() for m in bundle.verification.mutation_probes],
        },
    )
    written["readiness_decision.json"] = atomic_write_json(
        run_dir / "readiness_decision.json",
        bundle.readiness.to_dict(),
    )
    return written
