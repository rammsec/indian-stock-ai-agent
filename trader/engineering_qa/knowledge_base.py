"""Persistent engineering memory for BEQC (Section 8).

Storage format: append-only JSON Lines under ``docs/engineering-qa/knowledge_base/``. Each line is a
full revision of one record; the latest revision per id wins. Append-only keeps a complete audit
trail (including failed fixes) and merges cleanly in git.

Before attempting any fix the Commander must call :func:`KnowledgeBase.search` /
:func:`KnowledgeBase.similar_to_error` and cite related bugs in the new record.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Final, Iterable

from .models import ProcessViolationError, utc_now_iso

DEFAULT_KB_DIR: Final[Path] = Path(__file__).resolve().parents[2] / "docs" / "engineering-qa" / "knowledge_base"


class BugStatus(str, Enum):
    OPEN = "OPEN"
    DIAGNOSED = "DIAGNOSED"
    FIXED = "FIXED"
    BLOCKED = "BLOCKED"
    DEFERRED = "DEFERRED"
    DOCUMENTED = "DOCUMENTED"  # known limitation accepted and documented, not fixed


@dataclass
class FailedFix:
    description: str
    reason_failed: str
    recorded_at: str = field(default_factory=utc_now_iso)


@dataclass
class BugRecord:
    bug_id: str
    title: str
    symptom: str
    severity: str = "P2"
    status: BugStatus = BugStatus.OPEN
    error_signature: str = ""
    root_cause: str = ""
    root_cause_category: str = ""
    affected_modules: list[str] = field(default_factory=list)
    resolution: str = ""
    regression_tests: list[str] = field(default_factory=list)
    related_bugs: list[str] = field(default_factory=list)
    failed_fixes: list[FailedFix] = field(default_factory=list)
    pattern_tags: list[str] = field(default_factory=list)
    requirement_ids: list[str] = field(default_factory=list)
    commits: list[str] = field(default_factory=list)
    source: str = "beqc"
    recorded_by: str = "commander"
    revision: int = 1
    recorded_at: str = field(default_factory=utc_now_iso)

    def validate(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-]{1,63}", self.bug_id):
            raise ProcessViolationError(f"invalid bug_id {self.bug_id!r}")
        if not self.title.strip() or not self.symptom.strip():
            raise ProcessViolationError(f"{self.bug_id}: title and symptom are mandatory")
        if self.status in (BugStatus.DIAGNOSED, BugStatus.FIXED) and not self.root_cause.strip():
            raise ProcessViolationError(f"{self.bug_id}: {self.status.value} requires a root cause")
        if self.status is BugStatus.FIXED:
            if not self.resolution.strip():
                raise ProcessViolationError(f"{self.bug_id}: FIXED requires a resolution")
            if not self.regression_tests:
                raise ProcessViolationError(f"{self.bug_id}: FIXED requires at least one regression test")
        if self.status is BugStatus.BLOCKED and not self.resolution.strip():
            raise ProcessViolationError(f"{self.bug_id}: BLOCKED requires an explanation in `resolution`")

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "BugRecord":
        d = dict(d)
        d["status"] = BugStatus(d.get("status", "OPEN"))
        d["failed_fixes"] = [FailedFix(**f) for f in d.get("failed_fixes", [])]
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})

    def search_text(self) -> str:
        return " ".join(
            [
                self.bug_id,
                self.title,
                self.symptom,
                self.error_signature,
                self.root_cause,
                self.resolution,
                " ".join(self.affected_modules),
                " ".join(self.pattern_tags),
                " ".join(self.regression_tests),
            ]
        )


@dataclass
class NoteRecord:
    """Known limitation or technical-debt item."""

    note_id: str
    kind: str  # "limitation" | "tech_debt"
    title: str
    detail: str
    affected_modules: list[str] = field(default_factory=list)
    related_bugs: list[str] = field(default_factory=list)
    status: str = "OPEN"
    source: str = "beqc"
    revision: int = 1
    recorded_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "NoteRecord":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class SearchHit:
    bug: BugRecord
    score: float
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "bug_id": self.bug.bug_id,
            "title": self.bug.title,
            "status": self.bug.status.value,
            "score": round(self.score, 4),
            "reasons": self.reasons,
            "root_cause": self.bug.root_cause,
            "resolution": self.bug.resolution,
            "regression_tests": self.bug.regression_tests,
            "failed_fixes": [asdict(f) for f in self.bug.failed_fixes],
        }


_STOPWORDS: Final[frozenset[str]] = frozenset(
    "the a an and or of to in on for with is was are be by at from as it this that not no into via "
    "when then than has have had does did do its their".split()
)
_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,}")


def tokenize(text: str) -> set[str]:
    tokens: set[str] = set()
    for tok in _TOKEN_RE.findall(text or ""):
        low = tok.lower()
        if low in _STOPWORDS:
            continue
        tokens.add(low)
        # split snake_case / dotted identifiers so `reset_daily_session` matches `daily session`
        for part in low.split("_"):
            if len(part) > 2 and part not in _STOPWORDS:
                tokens.add(part)
    return tokens


def normalize_error_signature(text: str) -> str:
    """Reduce a traceback / error message to a stable signature for similarity matching.

    Keeps the exception type + message shape and the innermost project frame; strips volatile
    values (numbers, hex addresses, temp paths, quoted literals).
    """
    if not text:
        return ""
    lines = [ln.rstrip() for ln in text.strip().splitlines() if ln.strip()]
    exc_line = ""
    for ln in reversed(lines):
        if re.match(r"^\s*[A-Za-z_][\w.]*(Error|Exception|Exit|Interrupt|Warning|Failure)\b", ln.strip()) or re.match(
            r"^E\s+\w+(Error|Exception)", ln
        ):
            exc_line = ln.strip()
            break
    if not exc_line and lines:
        exc_line = lines[-1].strip()
    frame = ""
    for ln in reversed(lines):
        m = re.search(r'File "([^"]+)", line \d+, in (\S+)', ln)
        if m and ("/trader/" in m.group(1) or "/backend/" in m.group(1) or "/scripts/" in m.group(1)):
            path = m.group(1)
            for anchor in ("/trader/", "/backend/", "/scripts/"):
                if anchor in path:
                    path = anchor.strip("/") + "/" + path.split(anchor, 1)[1]
                    break
            frame = f"{path}::{m.group(2)}"
            break
    sig = exc_line
    sig = re.sub(r"0x[0-9a-fA-F]+", "<hex>", sig)
    sig = re.sub(r"(/tmp|/var/folders|C:\\\\Users)[^\s'\"]*", "<tmp>", sig)
    sig = re.sub(r"'[^']*'|\"[^\"]*\"", "<str>", sig)
    sig = re.sub(r"\b\d+(\.\d+)?\b", "<n>", sig)
    sig = re.sub(r"^E\s+", "", sig)
    return f"{sig} @ {frame}" if frame else sig


def _durable_append(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line.rstrip("\n") + "\n")
        fh.flush()
        os.fsync(fh.fileno())


class KnowledgeBase:
    BUGS_FILE: Final[str] = "bugs.jsonl"
    NOTES_FILE: Final[str] = "notes.jsonl"

    def __init__(self, root: Path = DEFAULT_KB_DIR) -> None:
        self.root = Path(root)

    # -- persistence ---------------------------------------------------------

    def _read_jsonl(self, name: str) -> list[dict[str, Any]]:
        path = self.root / name
        if not path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                # Data-integrity failure in our own memory is never ignored silently.
                raise ProcessViolationError(f"{path}:{lineno}: corrupt knowledge-base line ({exc})") from exc
        return rows

    def bugs(self) -> dict[str, BugRecord]:
        latest: dict[str, BugRecord] = {}
        for row in self._read_jsonl(self.BUGS_FILE):
            rec = BugRecord.from_dict(row)
            prev = latest.get(rec.bug_id)
            if prev is None or rec.revision >= prev.revision:
                latest[rec.bug_id] = rec
        return latest

    def notes(self) -> dict[str, NoteRecord]:
        latest: dict[str, NoteRecord] = {}
        for row in self._read_jsonl(self.NOTES_FILE):
            rec = NoteRecord.from_dict(row)
            prev = latest.get(rec.note_id)
            if prev is None or rec.revision >= prev.revision:
                latest[rec.note_id] = rec
        return latest

    def get(self, bug_id: str) -> BugRecord | None:
        return self.bugs().get(bug_id)

    def record_bug(self, record: BugRecord) -> BugRecord:
        """Append a new revision. Revisions are monotonic; prior failed fixes are never dropped."""
        if not record.error_signature and record.symptom:
            record.error_signature = normalize_error_signature(record.symptom)
        existing = self.get(record.bug_id)
        if existing is not None:
            record.revision = existing.revision + 1
            seen = {(f.description, f.reason_failed) for f in record.failed_fixes}
            record.failed_fixes = [f for f in existing.failed_fixes if (f.description, f.reason_failed) not in seen] + list(
                record.failed_fixes
            )
            record.related_bugs = sorted(set(existing.related_bugs) | set(record.related_bugs))
            record.requirement_ids = sorted(set(existing.requirement_ids) | set(record.requirement_ids))
            record.commits = list(dict.fromkeys([*existing.commits, *record.commits]))
        record.recorded_at = utc_now_iso()
        record.validate()
        _durable_append(self.root / self.BUGS_FILE, json.dumps(record.to_dict(), sort_keys=True, ensure_ascii=False))
        return record

    def record_failed_fix(self, bug_id: str, description: str, reason_failed: str) -> BugRecord:
        bug = self.get(bug_id)
        if bug is None:
            raise ProcessViolationError(f"unknown bug {bug_id}")
        bug.failed_fixes = [FailedFix(description, reason_failed)]
        if bug.status is BugStatus.FIXED:
            bug.status = BugStatus.DIAGNOSED  # a failed fix re-opens the defect
        return self.record_bug(bug)

    def record_note(self, note: NoteRecord) -> NoteRecord:
        if note.kind not in ("limitation", "tech_debt"):
            raise ProcessViolationError("note kind must be 'limitation' or 'tech_debt'")
        existing = self.notes().get(note.note_id)
        if existing is not None:
            note.revision = existing.revision + 1
        note.recorded_at = utc_now_iso()
        _durable_append(self.root / self.NOTES_FILE, json.dumps(note.to_dict(), sort_keys=True, ensure_ascii=False))
        return note

    # -- retrieval -----------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        modules: Iterable[str] = (),
        limit: int = 10,
        min_score: float = 0.05,
    ) -> list[SearchHit]:
        q_tokens = tokenize(query)
        q_sig = normalize_error_signature(query)
        mods = [m.replace("\\", "/") for m in modules if m]
        hits: list[SearchHit] = []
        for bug in self.bugs().values():
            reasons: list[str] = []
            b_tokens = tokenize(bug.search_text())
            score = 0.0
            if q_tokens and b_tokens:
                overlap = q_tokens & b_tokens
                score += len(overlap) / max(1, min(len(q_tokens), 25))
                if overlap:
                    reasons.append("shared terms: " + ", ".join(sorted(overlap)[:8]))
            if q_sig and bug.error_signature and q_sig.split(" @ ")[0] == bug.error_signature.split(" @ ")[0]:
                score += 1.0
                reasons.append("identical normalized error signature")
            for m in mods:
                if any(m == am or m.startswith(am.rstrip("/") + "/") or am.startswith(m.rstrip("/") + "/") or
                       Path(am).name == Path(m).name for am in bug.affected_modules):
                    score += 0.5
                    reasons.append(f"same module: {m}")
                    break
            if score >= min_score:
                hits.append(SearchHit(bug, score, reasons))
        hits.sort(key=lambda h: (-h.score, h.bug.bug_id))
        return hits[:limit]

    def similar_to_error(self, error_text: str, *, modules: Iterable[str] = (), limit: int = 5) -> list[SearchHit]:
        return self.search(error_text, modules=modules, limit=limit, min_score=0.25)

    def repeated_patterns(self, *, threshold: int = 2) -> dict[str, list[tuple[str, int]]]:
        bugs_map = self.bugs()
        bugs = list(bugs_map.values())
        tags = Counter(t for b in bugs for t in set(b.pattern_tags))
        modules = Counter(m for b in bugs for m in {self._module_key(x) for x in b.affected_modules})
        categories = Counter(b.root_cause_category for b in bugs if b.root_cause_category)
        reopened = [b for b in bugs if b.failed_fixes]
        return {
            "pattern_tags": [(k, v) for k, v in tags.most_common() if v >= threshold],
            "modules": [(k, v) for k, v in modules.most_common() if v >= threshold],
            "root_cause_categories": [(k, v) for k, v in categories.most_common() if v >= threshold],
            "bugs_with_failed_fixes": [(b.bug_id, len(b.failed_fixes)) for b in reopened],
        }

    @staticmethod
    def _module_key(path: str) -> str:
        p = path.split(":", 1)[0].replace("\\", "/")
        return p

    def coverage_gaps(self, repo_root: Path | None = None) -> list[BugRecord]:
        """FIXED bugs whose recorded regression test no longer exists anywhere in tests/.

        Guards against silently deleting the regression test of a previously fixed defect.
        """
        repo = repo_root if repo_root is not None else Path(__file__).resolve().parents[2]
        tests_dir = repo / "tests"
        corpus = ""
        defined_tests: set[str] = set()
        if tests_dir.is_dir():
            corpus = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in tests_dir.rglob("*.py"))
            defined_tests = set(re.findall(r"^\s*(?:async\s+)?def\s+(test_[A-Za-z0-9_]+)\s*\(", corpus, flags=re.M))
        gaps = []
        for bug in self.bugs().values():
            if bug.status is not BugStatus.FIXED:
                continue
            for t in bug.regression_tests:
                token = re.split(r"[:\s]", t.replace("::", ":"))[-1].strip("` ")
                name = Path(token).name
                if name.endswith(".py"):
                    if not any(p.name == name for p in tests_dir.rglob(name)):
                        gaps.append(bug)
                        break
                elif any(ch in name for ch in ("*", "?")):
                    import fnmatch

                    if not any(fnmatch.fnmatchcase(dt, name) for dt in defined_tests):
                        gaps.append(bug)
                        break
                elif name.startswith("test_"):
                    if name not in defined_tests:
                        gaps.append(bug)
                        break
                elif name and name not in corpus:
                    gaps.append(bug)
                    break
        return gaps


# ---------------------------------------------------------------------------
# Import of historical defects
# ---------------------------------------------------------------------------

_STATUS_MAP: Final[dict[str, BugStatus]] = {
    "FIXED": BugStatus.FIXED,
    "DOCUMENTED": BugStatus.DOCUMENTED,
    "DEFERRED (LEGACY)": BugStatus.DEFERRED,
    "DEFERRED": BugStatus.DEFERRED,
}


def _strip_md(cell: str) -> str:
    return cell.replace("**", "").replace("`", "").strip()


def parse_defect_register(markdown: str, source_name: str) -> list[BugRecord]:
    """Parse the 7-column defect tables of ``BHARATALPHA_DEFECT_REGISTER.md``.

    Expected header: ``| ID | Agent | Severity | File & Line | Summary | Status | Test Coverage |``.
    Imported records are labelled with ``source`` so they are never confused with defects BEQC
    itself diagnosed; their resolution text explicitly points back to the register.
    """
    records: list[BugRecord] = []
    in_table = False
    for line in markdown.splitlines():
        s = line.strip()
        if s.startswith("| ID | Agent | Severity |"):
            in_table = True
            continue
        if not in_table:
            continue
        if not s.startswith("|"):
            in_table = False
            continue
        if set(s.replace("|", "").strip()) <= {"-", " "}:
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) != 7:
            continue
        bug_id, agent, severity, location, summary, status_raw, coverage = cells
        bug_id = re.sub(r"[^A-Za-z0-9_.\-]+", "_", _strip_md(bug_id)).strip("_")
        status_key = _strip_md(status_raw).upper()
        status = _STATUS_MAP.get(status_key, BugStatus.OPEN)
        tests = [
            t
            for t in re.findall(r"`([^`]+)`", coverage)
            if t.startswith("test_") or (t.endswith(".py") and ("test_" in Path(t).name or t.startswith("tests/")))
        ]
        modules = [m.split(":")[0] for m in re.findall(r"`([^`]+)`", location)]
        if status is BugStatus.FIXED and not tests:
            status = BugStatus.DOCUMENTED  # never claim FIXED without a regression test
        records.append(
            BugRecord(
                bug_id=bug_id,
                title=_strip_md(summary)[:160],
                symptom=_strip_md(summary),
                severity=_strip_md(severity),
                status=status,
                root_cause=_strip_md(summary) if status in (BugStatus.FIXED,) else "",
                affected_modules=modules,
                resolution=(
                    f"Recorded as {_strip_md(status_raw)} in {source_name}; coverage: {_strip_md(coverage)}"
                    if status is not BugStatus.OPEN
                    else ""
                ),
                regression_tests=tests,
                pattern_tags=_infer_tags(summary + " " + location),
                source=f"imported:{source_name}",
                recorded_by=f"legacy:{_strip_md(agent)}",
            )
        )
    return records


_TAG_RULES: Final[tuple[tuple[str, str], ...]] = (
    ("timestamp", r"timestamp|tz|datetime|now\(\)|anchor"),
    ("partial-bar", r"partial|unclosed|forming|bucket"),
    ("duplicate-events", r"duplicate|dedup|double-count|overwrote"),
    ("py-js-parity", r"\bjs\b|engine\.js|parity|index\.html"),
    ("execution-gate-bypass", r"bypass|gate|submit_order"),
    ("capital-reservation", r"reservation|cash|exposure|friction"),
    ("session-rollover", r"multi-day|reset_daily|rollover|day 2"),
    ("test-isolation", r"pytest|mutat|untracked|isolation"),
    ("nan-inf-validation", r"nan|inf\b|validation"),
    ("ui-runtime", r"typeerror|ui |render|label"),
    ("eod-square-off", r"15:15|square-off|eod"),
    ("provenance", r"provenance|source|authoritative"),
)


def _infer_tags(text: str) -> list[str]:
    low = text.lower()
    return sorted({tag for tag, rx in _TAG_RULES if re.search(rx, low)})


def import_defect_register(kb: KnowledgeBase, register_path: Path) -> list[str]:
    """Import historical defects once (idempotent: existing ids are skipped, pre-validated before write)."""
    existing = kb.bugs()
    to_import = [
        rec
        for rec in parse_defect_register(register_path.read_text(encoding="utf-8"), register_path.name)
        if rec.bug_id not in existing
    ]
    for rec in to_import:
        rec.validate()
    imported: list[str] = []
    for rec in to_import:
        kb.record_bug(rec)
        imported.append(rec.bug_id)
    return imported


def write_json_atomic(path: Path, payload: Any) -> None:
    """Shared atomic JSON writer (temp file + rename) for all BEQC persisted records."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=False, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
