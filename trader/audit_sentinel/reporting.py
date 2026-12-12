"""Deterministic JSON & Markdown report generation with strict secret redaction."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .models import AuditReport, SentinelReportError

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE)
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:code|token|access_token|api_key|api_secret|requestId)=)[^&\s\"']+",
    re.IGNORECASE,
)
_SENSITIVE_ENV_NAMES: tuple[str, ...] = (
    "UPSTOX_API_KEY",
    "UPSTOX_API_SECRET",
    "UPSTOX_ACCESS_TOKEN",
    "UPSTOX_ANALYTICS_ACCESS_TOKEN",
    "KITE_API_KEY",
    "KITE_ACCESS_TOKEN",
    "ANGEL_API_KEY",
    "ANGEL_FEED_TOKEN",
    "GITHUB_TOKEN",
)


def redact_report_text(text: str) -> str:
    """Scrub tokens, JWTs, Bearer headers, query auth codes, and active sensitive env values."""
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", text)
    redacted = _JWT_RE.sub("[REDACTED_JWT]", redacted)
    redacted = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", redacted)
    for env_name in _SENSITIVE_ENV_NAMES:
        val = os.environ.get(env_name, "")
        if val and len(val) >= 6:
            redacted = redacted.replace(val, "[REDACTED_SECRET]")
    return redacted


def _redact_recursive(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_report_text(obj)
    if isinstance(obj, list):
        return [_redact_recursive(item) for item in obj]
    if isinstance(obj, dict):
        return {str(k): _redact_recursive(v) for k, v in obj.items()}
    return obj


def render_markdown_report(payload: dict[str, Any]) -> str:
    """Render a deterministic human-readable Markdown report from a validated report payload."""
    if not isinstance(payload, dict) or "overall_status" not in payload or "check_results" not in payload:
        raise SentinelReportError("Malformed Audit Sentinel report payload.")

    lines: list[str] = [
        "# BharatAlpha Audit Sentinel Report",
        "",
        f"- **Overall Status**: `{payload['overall_status']}` (exit code `{payload.get('exit_code')}`)",
        f"- **Mode**: `{payload.get('mode')}`",
        f"- **Run ID**: `{payload.get('run_id')}`",
        f"- **Commit SHA**: `{payload.get('commit_sha')}`",
        f"- **Base SHA**: `{payload.get('base_sha')}`",
        f"- **Timestamp (IST)**: `{payload.get('timestamp_ist')}`",
        (
            f"- **Checks**: executed=`{payload.get('rules_executed', 0)}`, "
            f"passed=`{payload.get('rules_passed', 0)}`, "
            f"failed=`{payload.get('rules_failed', 0)}`, "
            f"blocked=`{payload.get('rules_blocked', 0)}`, "
            f"not_run=`{payload.get('rules_not_run', 0)}`"
        ),
        "",
        "## Check Results",
        "",
        "| Check ID | Name | Status | Findings | Summary |",
        "|---|---|---|---:|---|",
    ]
    for cr in payload.get("check_results", []):
        lines.append(
            f"| `{cr['check_id']}` | `{cr['check_name']}` | `{cr['status']}` | "
            f"{cr['findings_count']} | {cr['summary']} |"
        )

    findings = payload.get("findings", [])
    lines.extend(["", "## Findings", ""])
    if not findings:
        lines.append("No findings reported.")
    else:
        for f in findings:
            loc = f"{f['file_path']}:{f['line_number']}" if f.get("line_number") else f.get("file_path", "")
            lines.append(
                f"- **[{f['severity']}] `{f['rule_id']}` ({f['rule_name']})** at `{loc}`: "
                f"{f['description']} — *Remediation*: {f['remediation']}"
            )

    lines.extend(["", "## Limitations", "", str(payload.get("limitations", "")), ""])
    return "\n".join(lines)


def write_reports(report: AuditReport, output_dir: Path) -> tuple[Path, Path]:
    """Atomically write redacted `latest_report.json` and `latest_report.md`."""
    if not isinstance(report, AuditReport):
        raise SentinelReportError("Expected AuditReport instance.")
    try:
        raw_payload = report.to_dict()
        safe_payload = _redact_recursive(raw_payload)
        json_text = json.dumps(safe_payload, indent=2, sort_keys=False) + "\n"
        md_text = redact_report_text(render_markdown_report(safe_payload))

        output_dir.mkdir(parents=True, exist_ok=True)
        json_path = output_dir / "latest_report.json"
        md_path = output_dir / "latest_report.md"

        tmp_json = output_dir / f".latest_report.{os.getpid()}.json.tmp"
        tmp_md = output_dir / f".latest_report.{os.getpid()}.md.tmp"
        tmp_json.write_text(json_text, encoding="utf-8")
        os.replace(tmp_json, json_path)

        tmp_md.write_text(md_text, encoding="utf-8")
        os.replace(tmp_md, md_path)
        return json_path, md_path
    except SentinelReportError:
        raise
    except Exception as exc:
        raise SentinelReportError(f"Failed to write Audit Sentinel reports: {type(exc).__name__}") from exc
