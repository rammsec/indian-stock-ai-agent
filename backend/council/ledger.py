"""Append-only, SHA-256 hash-chained Unified Agent Performance Ledger.

Persists four immutable streams under ``data/council/ledger/`` (configurable):
- ``predictions``: Independent agent predictions recorded BEFORE collaboration.
- ``outcomes``: Matured multi-horizon outcomes settled AFTER maturity_timestamp.
- ``council_decisions``: Shadow/live Intelligence Council decision audit records.
- ``candle_observations``: Detailed Candle Intelligence context for Phase 2 learning.

Each stream is persisted as:
1. An append-only SHA-256 hash-chained JSONL file (canonical source of truth).
2. An atomically written ZSTD Parquet mirror for fast DuckDB / pandas analytics.

Guarantees:
- Never overwrites or mutates an existing prediction or outcome.
- Idempotent on identical re-submission (same ID + same ``content_hash``).
- Raises ``ImmutableRecordConflictError`` if a caller attempts to modify an
  already-recorded ID with different content.
- Verifies referential integrity between outcomes and registered predictions.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Generic, Optional, Type, TypeVar

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel

from backend.council.schemas import (
    AgentOutcomeRecord,
    AgentPredictionRecord,
    CandleObservationRecord,
    CouncilDecisionRecord,
)

GENESIS_HASH = "0" * 64

TModel = TypeVar("TModel", bound=BaseModel)


class LedgerIntegrityError(RuntimeError):
    """Raised when a hash chain or content digest fails verification."""


class ImmutableRecordConflictError(ValueError):
    """Raised when attempting to overwrite an immutable record with different content."""


class OutcomeReferenceError(ValueError):
    """Raised when an outcome references a missing or mismatched prediction."""


def _chain_hash(prev_hash: str, content_hash: str) -> str:
    return hashlib.sha256(f"{prev_hash}:{content_hash}".encode("utf-8")).hexdigest()


def _atomic_write_parquet(df: pd.DataFrame, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(df, preserve_index=False)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        pq.write_table(table, tmp_path, compression="zstd")
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _flatten_for_parquet(payload: dict[str, Any]) -> dict[str, Any]:
    """Serialize nested lists/dicts as compact JSON strings for clean Parquet typing."""
    flat: dict[str, Any] = {}
    for k, v in payload.items():
        if isinstance(v, (dict, list, tuple)):
            flat[k] = json.dumps(v, sort_keys=True, default=str)
        else:
            flat[k] = v
    return flat


from contextlib import contextmanager


@contextmanager
def _exclusive_file_lock(lock_path: Path):
    """Cross-process advisory exclusive lock (fcntl on POSIX, msvcrt on Windows)."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+b")
    try:
        try:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except ImportError:
            try:
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            except Exception:
                pass
        yield
    finally:
        try:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except ImportError:
            try:
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
        fh.close()


class _AppendOnlyStream(Generic[TModel]):
    """Single append-only SHA-256 hash-chained JSONL stream with Parquet mirror."""

    def __init__(
        self,
        *,
        name: str,
        jsonl_path: Path,
        parquet_path: Path,
        model_cls: Type[TModel],
        id_field: str,
        recover_truncated_tail: bool = False,
    ) -> None:
        self.name = name
        self.jsonl_path = jsonl_path
        self.parquet_path = parquet_path
        self.lock_path = jsonl_path.with_suffix(".lock")
        self.model_cls = model_cls
        self.id_field = id_field
        self.recover_truncated_tail = recover_truncated_tail
        self.recovered_truncated_tails: int = 0
        self._lock = threading.RLock()
        self._index: dict[str, tuple[str, TModel]] = {}
        self._last_hash: str = GENESIS_HASH
        self._count: int = 0
        self._load_existing()

    def _load_existing(self) -> None:
        if not self.jsonl_path.exists():
            return
        with _exclusive_file_lock(self.lock_path):
            raw_lines = self.jsonl_path.read_text(encoding="utf-8").splitlines()
            non_empty = [(idx + 1, ln.strip()) for idx, ln in enumerate(raw_lines) if ln.strip()]
            prev = GENESIS_HASH
            clean_lines: list[str] = []
            self._index.clear()
            self._count = 0

            for pos, (lineno, line) in enumerate(non_empty):
                is_last = pos == len(non_empty) - 1
                try:
                    envelope = json.loads(line)
                except json.JSONDecodeError as exc:
                    if is_last and self.recover_truncated_tail:
                        quarantine_path = self.jsonl_path.with_suffix(".corrupt_tail.log")
                        with quarantine_path.open("a", encoding="utf-8") as qfh:
                            qfh.write(line + "\n")
                        fd, tmp_name = tempfile.mkstemp(
                            prefix=f".{self.jsonl_path.name}.", suffix=".tmp", dir=str(self.jsonl_path.parent)
                        )
                        os.close(fd)
                        tmp_path = Path(tmp_name)
                        tmp_path.write_text(
                            ("\n".join(clean_lines) + "\n") if clean_lines else "",
                            encoding="utf-8",
                        )
                        os.replace(tmp_path, self.jsonl_path)
                        self.recovered_truncated_tails += 1
                        break
                    raise LedgerIntegrityError(
                        f"{self.name} corrupt JSON at line {lineno}: {exc}"
                    ) from exc

                if envelope.get("prev_hash") != prev:
                    raise LedgerIntegrityError(
                        f"{self.name} chain broken at line {lineno}: expected prev_hash={prev}"
                    )
                rec = self.model_cls.model_validate(envelope["record"])
                content_hash = getattr(rec, "content_hash")
                if not rec.verify_content_hash():  # type: ignore[attr-defined]
                    raise LedgerIntegrityError(
                        f"{self.name} content_hash mismatch at line {lineno}"
                    )
                expected_chain = _chain_hash(prev, content_hash)
                if envelope.get("chain_hash") != expected_chain:
                    raise LedgerIntegrityError(
                        f"{self.name} chain_hash mismatch at line {lineno}"
                    )
                rec_id = getattr(rec, self.id_field)
                self._index[rec_id] = (content_hash, rec)
                prev = expected_chain
                self._count += 1
                clean_lines.append(line)
            self._last_hash = prev

    def append(self, record: TModel, *, sync_parquet: bool = True) -> tuple[TModel, bool]:
        """Append record if new; return ``(stored_record, was_inserted)``."""
        with self._lock, _exclusive_file_lock(self.lock_path):
            rec_id = getattr(record, self.id_field)
            content_hash = getattr(record, "content_hash")
            if rec_id in self._index:
                existing_hash, existing_rec = self._index[rec_id]
                if existing_hash == content_hash:
                    return existing_rec, False
                raise ImmutableRecordConflictError(
                    f"Cannot overwrite immutable {self.name} record '{rec_id}': "
                    f"existing hash {existing_hash[:12]} != incoming {content_hash[:12]}"
                )
            self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            ch = _chain_hash(self._last_hash, content_hash)
            envelope = {
                "seq": self._count + 1,
                "prev_hash": self._last_hash,
                "chain_hash": ch,
                "record": record.model_dump(mode="json"),
            }
            with self.jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(envelope, sort_keys=True, separators=(",", ":")) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._index[rec_id] = (content_hash, record)
            self._last_hash = ch
            self._count += 1
            if sync_parquet:
                self._sync_parquet_unlocked()
            return record, True

    def get(self, record_id: str) -> Optional[TModel]:
        with self._lock:
            hit = self._index.get(record_id)
            return hit[1] if hit is not None else None

    def all_records(self) -> list[TModel]:
        with self._lock:
            return [rec for _, rec in self._index.values()]

    def count(self) -> int:
        with self._lock:
            return self._count

    def _sync_parquet_unlocked(self) -> None:
        rows = [_flatten_for_parquet(rec.model_dump(mode="json")) for _, rec in self._index.values()]
        if not rows:
            return
        df = pd.DataFrame(rows)
        _atomic_write_parquet(df, self.parquet_path)

    def sync_parquet(self) -> None:
        with self._lock, _exclusive_file_lock(self.lock_path):
            self._sync_parquet_unlocked()

    def verify_chain(self) -> dict[str, Any]:
        """Re-read JSONL from disk and verify every link and content digest."""
        with self._lock:
            if not self.jsonl_path.exists():
                return {"stream": self.name, "valid": True, "records": 0, "head_hash": GENESIS_HASH}
            prev = GENESIS_HASH
            count = 0
            with self.jsonl_path.open("r", encoding="utf-8") as fh:
                for lineno, raw in enumerate(fh, start=1):
                    line = raw.strip()
                    if not line:
                        continue
                    envelope = json.loads(line)
                    if envelope.get("prev_hash") != prev:
                        raise LedgerIntegrityError(
                            f"{self.name} chain broken at line {lineno}"
                        )
                    rec = self.model_cls.model_validate(envelope["record"])
                    if not rec.verify_content_hash():  # type: ignore[attr-defined]
                        raise LedgerIntegrityError(
                            f"{self.name} content digest invalid at line {lineno}"
                        )
                    expected = _chain_hash(prev, getattr(rec, "content_hash"))
                    if envelope.get("chain_hash") != expected:
                        raise LedgerIntegrityError(
                            f"{self.name} chain_hash invalid at line {lineno}"
                        )
                    prev = expected
                    count += 1
            return {"stream": self.name, "valid": True, "records": count, "head_hash": prev}


class UnifiedPerformanceLedger:
    """Unified append-only performance ledger for all BharatAlpha agents."""

    def __init__(
        self,
        base_dir: str | Path = "data/council/ledger",
        *,
        recover_truncated_tail: bool = False,
    ) -> None:
        self.base_dir = Path(base_dir)
        self._predictions = _AppendOnlyStream(
            name="predictions",
            jsonl_path=self.base_dir / "predictions.jsonl",
            parquet_path=self.base_dir / "predictions.parquet",
            model_cls=AgentPredictionRecord,
            id_field="prediction_id",
            recover_truncated_tail=recover_truncated_tail,
        )
        self._outcomes = _AppendOnlyStream(
            name="outcomes",
            jsonl_path=self.base_dir / "outcomes.jsonl",
            parquet_path=self.base_dir / "outcomes.parquet",
            model_cls=AgentOutcomeRecord,
            id_field="outcome_id",
            recover_truncated_tail=recover_truncated_tail,
        )
        self._decisions = _AppendOnlyStream(
            name="council_decisions",
            jsonl_path=self.base_dir / "council_decisions.jsonl",
            parquet_path=self.base_dir / "council_decisions.parquet",
            model_cls=CouncilDecisionRecord,
            id_field="decision_id",
            recover_truncated_tail=recover_truncated_tail,
        )
        self._candle_observations = _AppendOnlyStream(
            name="candle_observations",
            jsonl_path=self.base_dir / "candle_observations.jsonl",
            parquet_path=self.base_dir / "candle_observations.parquet",
            model_cls=CandleObservationRecord,
            id_field="observation_id",
            recover_truncated_tail=recover_truncated_tail,
        )

    # ------------------------------------------------------------------ writes
    def record_prediction(
        self, record: AgentPredictionRecord, *, sync_parquet: bool = True
    ) -> tuple[AgentPredictionRecord, bool]:
        return self._predictions.append(record, sync_parquet=sync_parquet)

    def record_predictions(
        self, records: list[AgentPredictionRecord]
    ) -> list[tuple[AgentPredictionRecord, bool]]:
        results = [self._predictions.append(r, sync_parquet=False) for r in records]
        if any(inserted for _, inserted in results):
            self._predictions.sync_parquet()
        return results

    def record_outcome(
        self,
        record: AgentOutcomeRecord,
        *,
        require_registered_prediction: bool = True,
        sync_parquet: bool = True,
    ) -> tuple[AgentOutcomeRecord, bool]:
        if require_registered_prediction:
            pred = self._predictions.get(record.prediction_id)
            if pred is None:
                raise OutcomeReferenceError(
                    f"Outcome references unknown prediction_id '{record.prediction_id}'"
                )
            if pred.agent_id != record.agent_id or pred.symbol != record.symbol:
                raise OutcomeReferenceError(
                    f"Outcome mismatch for '{record.prediction_id}': "
                    f"prediction=({pred.agent_id}, {pred.symbol}) vs "
                    f"outcome=({record.agent_id}, {record.symbol})"
                )
            if pred.direction != record.predicted_direction:
                raise OutcomeReferenceError(
                    f"Outcome predicted_direction ({record.predicted_direction}) does not match "
                    f"immutable prediction direction ({pred.direction}) for '{record.prediction_id}'"
                )
            if record.maturity_timestamp <= pred.prediction_timestamp:
                raise OutcomeReferenceError(
                    f"Look-ahead violation: outcome maturity_timestamp <= prediction_timestamp "
                    f"for '{record.prediction_id}'"
                )
        return self._outcomes.append(record, sync_parquet=sync_parquet)

    def record_council_decision(
        self,
        record: CouncilDecisionRecord,
        *,
        require_registered_inputs: bool = True,
        sync_parquet: bool = True,
    ) -> tuple[CouncilDecisionRecord, bool]:
        if require_registered_inputs:
            missing = [pid for pid in record.input_prediction_ids if self._predictions.get(pid) is None]
            if missing:
                raise OutcomeReferenceError(
                    f"CouncilDecisionRecord references unregistered prediction_ids: {missing}. "
                    "Independent predictions must be recorded BEFORE council collaboration."
                )
        return self._decisions.append(record, sync_parquet=sync_parquet)

    def record_candle_observation(
        self,
        record: CandleObservationRecord,
        *,
        require_registered_prediction: bool = True,
        sync_parquet: bool = True,
    ) -> tuple[CandleObservationRecord, bool]:
        if require_registered_prediction and self._predictions.get(record.prediction_id) is None:
            raise OutcomeReferenceError(
                f"CandleObservationRecord references unknown prediction_id '{record.prediction_id}'"
            )
        return self._candle_observations.append(record, sync_parquet=sync_parquet)

    # ------------------------------------------------------------------- reads
    def get_prediction(self, prediction_id: str) -> Optional[AgentPredictionRecord]:
        return self._predictions.get(prediction_id)

    def get_outcome(self, outcome_id: str) -> Optional[AgentOutcomeRecord]:
        return self._outcomes.get(outcome_id)

    def get_council_decision(self, decision_id: str) -> Optional[CouncilDecisionRecord]:
        return self._decisions.get(decision_id)

    def list_predictions(
        self,
        *,
        symbol: Optional[str] = None,
        agent_id: Optional[str] = None,
        horizon: Optional[str] = None,
    ) -> list[AgentPredictionRecord]:
        recs = self._predictions.all_records()
        if symbol is not None:
            s = symbol.strip().upper()
            recs = [r for r in recs if r.symbol == s]
        if agent_id is not None:
            recs = [r for r in recs if r.agent_id == agent_id]
        if horizon is not None:
            recs = [r for r in recs if r.horizon == horizon]
        return recs

    def list_outcomes(
        self,
        *,
        symbol: Optional[str] = None,
        agent_id: Optional[str] = None,
        horizon: Optional[str] = None,
    ) -> list[AgentOutcomeRecord]:
        recs = self._outcomes.all_records()
        if symbol is not None:
            s = symbol.strip().upper()
            recs = [r for r in recs if r.symbol == s]
        if agent_id is not None:
            recs = [r for r in recs if r.agent_id == agent_id]
        if horizon is not None:
            recs = [r for r in recs if r.horizon == horizon]
        return recs

    def list_council_decisions(self, *, symbol: Optional[str] = None) -> list[CouncilDecisionRecord]:
        recs = self._decisions.all_records()
        if symbol is not None:
            s = symbol.strip().upper()
            recs = [r for r in recs if r.symbol == s]
        return recs

    def list_candle_observations(self, *, symbol: Optional[str] = None) -> list[CandleObservationRecord]:
        recs = self._candle_observations.all_records()
        if symbol is not None:
            s = symbol.strip().upper()
            recs = [r for r in recs if r.symbol == s]
        return recs

    # ------------------------------------------------------------ verification
    def verify_all_chains(self) -> dict[str, Any]:
        results = {
            "predictions": self._predictions.verify_chain(),
            "outcomes": self._outcomes.verify_chain(),
            "council_decisions": self._decisions.verify_chain(),
            "candle_observations": self._candle_observations.verify_chain(),
        }
        return {
            "all_valid": all(v["valid"] for v in results.values()),
            "recovered_truncated_tails": (
                self._predictions.recovered_truncated_tails
                + self._outcomes.recovered_truncated_tails
                + self._decisions.recovered_truncated_tails
                + self._candle_observations.recovered_truncated_tails
            ),
            "streams": results,
        }

    def get_lifecycle_summary(self) -> dict[str, Any]:
        """Summarize prediction lifecycle states (RECORDED -> PENDING_SETTLEMENT -> SETTLED)."""
        preds = self._predictions.all_records()
        outcomes = self._outcomes.all_records()
        settled_by_pred = {o.prediction_id: o for o in outcomes}

        counts = {
            "total_recorded": len(preds),
            "pending_settlement": 0,
            "matured_settled": 0,
            "data_unavailable": 0,
        }
        by_source: dict[str, int] = {}
        for p in preds:
            by_source[p.record_source] = by_source.get(p.record_source, 0) + 1
            out = settled_by_pred.get(p.prediction_id)
            if out is None:
                counts["pending_settlement"] += 1
            elif out.outcome_status == "MATURED":
                counts["matured_settled"] += 1
            else:
                counts["data_unavailable"] += 1

        return {
            **counts,
            "by_record_source": dict(sorted(by_source.items())),
        }

    def query_df(self, sql: str) -> pd.DataFrame:
        """Execute a read-only DuckDB SQL query over registered Parquet views."""
        con = duckdb.connect(":memory:")
        try:
            view_map = {
                "v_agent_predictions": self._predictions.parquet_path,
                "v_agent_outcomes": self._outcomes.parquet_path,
                "v_council_decisions": self._decisions.parquet_path,
                "v_candle_observations": self._candle_observations.parquet_path,
            }
            for view_name, path in view_map.items():
                if path.exists():
                    safe_path = str(path.resolve()).replace("'", "''")
                    con.execute(
                        f"CREATE VIEW {view_name} AS SELECT * FROM read_parquet('{safe_path}')"
                    )
            return con.execute(sql).df()
        finally:
            con.close()
