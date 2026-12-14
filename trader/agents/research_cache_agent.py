"""Read-only Local Research-Cache Agent for BharatAlpha Shadow Intelligence.

Loads latest available pre-market and weekly research artefacts from disk without
making external network calls or fabricating placeholder context.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from trader.config import IST_TZ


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
            "execution_time_ms": round(self.execution_time_ms, 3),
        }


class ResearchCacheAgent:
    """Scans local research directories for valid, non-stale pre-market/weekly artefacts."""

    VERSION = "research-cache-agent-v1"

    def __init__(
        self,
        *,
        search_dirs: tuple[Path, ...] | list[Path],
        max_age_hours: float = 168.0,
    ) -> None:
        self.search_dirs = tuple(Path(p) for p in search_dirs)
        self.max_age_hours = float(max_age_hours)

    def evaluate(
        self,
        *,
        symbols: tuple[str, ...] | list[str],
        as_of_ist: datetime,
    ) -> ResearchContextAssessment:
        t0 = time.perf_counter()
        now_ist = as_of_ist.astimezone(IST_TZ) if as_of_ist.tzinfo else as_of_ist.replace(tzinfo=IST_TZ)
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
                execution_time_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # Sort newest first by mtime
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        valid_files: list[str] = []
        covered: set[str] = set()
        extracted: dict[str, Any] = {}
        newest_ts: datetime | None = None
        invalid_count = 0

        for path in candidates[:10]:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    invalid_count += 1
                    continue
            except Exception:
                invalid_count += 1
                continue

            mtime_dt = datetime.fromtimestamp(path.stat().st_mtime, tz=IST_TZ)
            if newest_ts is None or mtime_dt > newest_ts:
                newest_ts = mtime_dt

            valid_files.append(str(path))
            # Extract symbol mentions if present
            raw_text = json.dumps(raw).upper()
            for sym in req_syms:
                if sym in raw_text:
                    covered.add(sym)
            if "regime" in raw or "market_regime" in raw:
                extracted["market_regime"] = raw.get("regime") or raw.get("market_regime")
            if "summary" in raw and isinstance(raw["summary"], str):
                extracted.setdefault("summaries", []).append(raw["summary"][:200])

        if not valid_files:
            return ResearchContextAssessment(
                timestamp_ist=now_ist,
                status="INVALID_ARTEFACT" if invalid_count > 0 else "NO_RESEARCH_DATA",
                symbols_requested=req_syms,
                symbols_covered=(),
                source_files=(),
                latest_artefact_ts_ist=None,
                age_hours=None,
                extracted_context={},
                missing_symbols=req_syms,
                execution_time_ms=(time.perf_counter() - t0) * 1000.0,
            )

        age_hours = max(0.0, (now_ist - newest_ts).total_seconds() / 3600.0) if newest_ts else None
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
            execution_time_ms=(time.perf_counter() - t0) * 1000.0,
        )
