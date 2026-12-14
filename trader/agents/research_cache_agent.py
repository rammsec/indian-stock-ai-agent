"""Read-only Local Research-Cache Agent for BharatAlpha Shadow Intelligence.

Loads latest available pre-market and weekly research artefacts from disk without
making external network calls or fabricating placeholder context.

STRICT CAUSALITY INVARIANT:
  - Never uses an artefact whose publication/creation timestamp OR file modification
    timestamp is later than `as_of_ist`.
  - Never clamps negative age to zero.
  - Records exact rejection reasons in telemetry (`rejected_artefacts`).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from trader.config import IST_TZ

_TS_KEYS = ("published_at", "created_at", "generated_at", "as_of_ist", "timestamp_ist", "timestamp", "updated_at")


def _parse_aware_ist(raw_val: Any) -> datetime | None:
    if not isinstance(raw_val, str) or not raw_val.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw_val.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(IST_TZ)


@dataclass(frozen=True)
class ResearchContextAssessment:
    """Typed output of ResearchCacheAgent."""

    timestamp_ist: datetime
    status: Literal["VALID_RESEARCH", "STALE_RESEARCH", "NO_RESEARCH_DATA", "INVALID_ARTEFACT"]
    symbols_requested: tuple[str, ...]
    symbols_covered: tuple[str, ...]
    source_files: tuple[str, ...]
    latest_artefact_ts_ist: str | None
    age_hours: float | None
    extracted_context: dict[str, Any]
    missing_symbols: tuple[str, ...]
    rejected_artefacts: tuple[dict[str, str], ...]
    execution_time_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp_ist": self.timestamp_ist.astimezone(IST_TZ).isoformat(),
            "status": self.status,
            "symbols_requested": list(self.symbols_requested),
            "symbols_covered": list(self.symbols_covered),
            "source_files": list(self.source_files),
            "latest_artefact_ts_ist": self.latest_artefact_ts_ist,
            "age_hours": round(self.age_hours, 2) if self.age_hours is not None else None,
            "extracted_context": self.extracted_context,
            "missing_symbols": list(self.missing_symbols),
            "rejected_artefacts": list(self.rejected_artefacts),
            "execution_time_ms": round(self.execution_time_ms, 3),
        }


class ResearchCacheAgent:
    """Scans local research directories for valid, causal, non-stale artefacts."""

    VERSION = "research-cache-agent-v2"

    def __init__(
        self,
        *,
        search_dirs: tuple[Path, ...] | list[Path],
        max_age_hours: float = 168.0,
        require_embedded_timestamp: bool = True,
    ) -> None:
        self.search_dirs = tuple(Path(p) for p in search_dirs)
        self.max_age_hours = float(max_age_hours)
        self.require_embedded_timestamp = bool(require_embedded_timestamp)

    def evaluate(
        self,
        *,
        symbols: tuple[str, ...] | list[str],
        as_of_ist: datetime,
    ) -> ResearchContextAssessment:
        t0 = time.perf_counter()
        if as_of_ist.tzinfo is None:
            raise ValueError("as_of_ist must be timezone-aware")
        now_ist = as_of_ist.astimezone(IST_TZ)
        req_syms = tuple(s.upper() for s in symbols)

        candidates: list[Path] = []
        for root in self.search_dirs:
            if not root.exists() or not root.is_dir():
                continue
            for p in root.glob("*.json"):
                if p.is_file():
                    candidates.append(p)

        if not candidates:
            return ResearchContextAssessment(
                timestamp_ist=now_ist,
                status="NO_RESEARCH_DATA",
                symbols_requested=req_syms,
                symbols_covered=(),
                source_files=(),
                latest_artefact_ts_ist=None,
                age_hours=None,
                extracted_context={},
                missing_symbols=req_syms,
                rejected_artefacts=(),
                execution_time_ms=(time.perf_counter() - t0) * 1000.0,
            )

        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        valid_files: list[str] = []
        rejected: list[dict[str, str]] = []
        covered: set[str] = set()
        extracted: dict[str, Any] = {}
        newest_ts: datetime | None = None

        for path in candidates[:10]:
            mtime_dt = datetime.fromtimestamp(path.stat().st_mtime, tz=IST_TZ)
            if mtime_dt > now_ist:
                rejected.append({
                    "file": str(path),
                    "reason": f"FUTURE_MODIFICATION_TIME:mtime={mtime_dt.isoformat()}>eval={now_ist.isoformat()}",
                })
                continue

            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    rejected.append({"file": str(path), "reason": "INVALID_JSON_NOT_OBJECT"})
                    continue
            except Exception as exc:
                rejected.append({"file": str(path), "reason": f"INVALID_JSON:{type(exc).__name__}"})
                continue

            # Prefer trustworthy embedded publication/creation timestamp
            pub_ts: datetime | None = None
            raw_ts_present = False
            for k in _TS_KEYS:
                if k in raw:
                    raw_ts_present = True
                    pub_ts = _parse_aware_ist(raw[k])
                    if pub_ts is not None:
                        break

            if raw_ts_present and pub_ts is None:
                rejected.append({"file": str(path), "reason": "INVALID_OR_NAIVE_EMBEDDED_TIMESTAMP"})
                continue

            if pub_ts is None:
                if self.require_embedded_timestamp:
                    rejected.append({"file": str(path), "reason": "MISSING_PUBLICATION_TIMESTAMP"})
                    continue
                effective_ts = mtime_dt
            else:
                if pub_ts > now_ist:
                    rejected.append({
                        "file": str(path),
                        "reason": f"FUTURE_PUBLICATION_TIME:pub={pub_ts.isoformat()}>eval={now_ist.isoformat()}",
                    })
                    continue
                if pub_ts > mtime_dt and (pub_ts - mtime_dt).total_seconds() > 60.0:
                    rejected.append({
                        "file": str(path),
                        "reason": f"CONFLICTING_TIMESTAMPS:pub={pub_ts.isoformat()}>mtime={mtime_dt.isoformat()}",
                    })
                    continue
                effective_ts = pub_ts

            if newest_ts is None or effective_ts > newest_ts:
                newest_ts = effective_ts

            valid_files.append(str(path))
            raw_text = json.dumps(raw).upper()
            for sym in req_syms:
                if sym in raw_text:
                    covered.add(sym)
            if "regime" in raw or "market_regime" in raw:
                extracted["market_regime"] = raw.get("regime") or raw.get("market_regime")
            if "summary" in raw and isinstance(raw["summary"], str):
                extracted.setdefault("summaries", []).append(raw["summary"][:200])

        if not valid_files:
            has_invalid = any(
                r["reason"].startswith(("INVALID_", "MISSING_PUBLICATION_TIMESTAMP", "CONFLICTING_TIMESTAMPS"))
                for r in rejected
            )
            return ResearchContextAssessment(
                timestamp_ist=now_ist,
                status="INVALID_ARTEFACT" if has_invalid else "NO_RESEARCH_DATA",
                symbols_requested=req_syms,
                symbols_covered=(),
                source_files=(),
                latest_artefact_ts_ist=None,
                age_hours=None,
                extracted_context={},
                missing_symbols=req_syms,
                rejected_artefacts=tuple(rejected),
                execution_time_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # Signed age (never clamp negative values to zero)
        age_hours = (now_ist - newest_ts).total_seconds() / 3600.0 if newest_ts else None
        is_stale = age_hours is not None and age_hours > self.max_age_hours
        missing_syms = tuple(s for s in req_syms if s not in covered)

        return ResearchContextAssessment(
            timestamp_ist=now_ist,
            status="STALE_RESEARCH" if is_stale else "VALID_RESEARCH",
            symbols_requested=req_syms,
            symbols_covered=tuple(sorted(covered)),
            source_files=tuple(valid_files),
            latest_artefact_ts_ist=newest_ts.isoformat() if newest_ts else None,
            age_hours=age_hours,
            extracted_context=extracted,
            missing_symbols=missing_syms,
            rejected_artefacts=tuple(rejected),
            execution_time_ms=(time.perf_counter() - t0) * 1000.0,
        )
