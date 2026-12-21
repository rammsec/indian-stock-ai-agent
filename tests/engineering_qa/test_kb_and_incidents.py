"""Cycle 1 & 3 tests for persistent engineering KB, defect-register import, coverage gaps, and 10-step incidents."""

from __future__ import annotations

from pathlib import Path

import pytest

from trader.engineering_qa import (
    REPAIR_STEPS,
    BugRecord,
    BugStatus,
    IncidentKind,
    IncidentStore,
    KnowledgeBase,
    NoteRecord,
    ProcessViolationError,
    import_defect_register,
    normalize_error_signature,
    parse_defect_register,
    scan_logs,
)
from trader.engineering_qa.safety import REPO_ROOT


def test_kb_validation_failed_fixes_similarity_and_corruption_fail_closed(tmp_path: Path) -> None:
    kb = KnowledgeBase(tmp_path / "kb")

    # FIXED without root cause / resolution / regression test is rejected
    with pytest.raises(ProcessViolationError):
        kb.record_bug(BugRecord(bug_id="B-1", title="x", symptom="KeyError: '1m'", status=BugStatus.FIXED))

    # Record a valid FIXED bug
    rec = kb.record_bug(
        BugRecord(
            bug_id="B-1",
            title="1m timeframe KeyError",
            symptom="Traceback (most recent call last):\n  File \"/repo/trader/timing/paper_feed_session.py\", line 149, in run\nKeyError: '1m'",
            status=BugStatus.FIXED,
            root_cause="Timeframe map omitted '1m'",
            affected_modules=["trader/timing/paper_feed_session.py"],
            resolution="Added '1m' branch",
            regression_tests=["test_py05_paper_feed_session_supports_primary_timeframe_1m"],
            pattern_tags=["timeframe"],
        )
    )
    assert rec.revision == 1

    # Recording a failed fix reopens FIXED -> DIAGNOSED and retains failed-fix history across later revisions
    reopened = kb.record_failed_fix("B-1", "Quick dict.get fallback", "Masked missing bar data silently")
    assert reopened.status is BugStatus.DIAGNOSED
    assert len(reopened.failed_fixes) == 1

    reopened.status = BugStatus.FIXED
    final = kb.record_bug(reopened)
    assert final.revision == 3
    assert len(final.failed_fixes) == 1

    # Similar error lookup finds B-1 even with different line numbers / literal keys
    hits = kb.similar_to_error(
        'File "/x/trader/timing/paper_feed_session.py", line 222, in run\nKeyError: \'5m\'',
        modules=["trader/timing/paper_feed_session.py"],
    )
    assert hits and hits[0].bug.bug_id == "B-1"

    # Notes persistence
    n = kb.record_note(NoteRecord(note_id="N-1", kind="tech_debt", title="Legacy path", detail="Isolated"))
    assert kb.notes()["N-1"].note_id == n.note_id

    # Corrupt JSONL line fails closed
    (tmp_path / "kb" / "bugs.jsonl").write_text("{corrupt json\n", encoding="utf-8")
    with pytest.raises(ProcessViolationError, match="corrupt knowledge-base line"):
        kb.bugs()


def test_defect_register_import_handles_slash_ids_and_wildcard_tests_beqc_002_beqc_003(tmp_path: Path) -> None:
    """Regression test for BEQC-002 (slash IDs + pre-validation) and BEQC-003 (wildcard coverage gaps)."""
    sample_md = """
| ID | Agent | Severity | File & Line | Summary | Status | Test Coverage |
|---|---|---|---|---|---|---|
| `JS-004/005` | A3 | P2 | `docs/candle-agent/index.html:10` | Grouped UI bug | **FIXED** | `test_ui_grouped` |
| `D6-10` | A6 | P2 | `tick_recorder.py:5` | Holiday check | **FIXED** | `test_d6_12_*` |
| `DEF-7.3` | A7 | P1 | `walkforward_optimizer.py:631` | EOD open fill | **FIXED** | `walkforward_optimizer.py` |
"""
    reg_file = tmp_path / "DEFECTS.md"
    reg_file.write_text(sample_md, encoding="utf-8")
    parsed = parse_defect_register(sample_md, "DEFECTS.md")
    by_id = {r.bug_id: r for r in parsed}
    assert "JS-004_005" in by_id
    # DEF-7.3 had only a non-test .py file in coverage, so it must NOT claim FIXED
    assert by_id["DEF-7.3"].status is BugStatus.DOCUMENTED

    kb = KnowledgeBase(tmp_path / "kb")
    imported = import_defect_register(kb, reg_file)
    assert set(imported) == {"JS-004_005", "D6-10", "DEF-7.3"}
    # Idempotent re-import imports 0 duplicates
    assert import_defect_register(kb, reg_file) == []

    # Fake tests directory with wildcard match and exact match -> 0 gaps
    fake_tests = tmp_path / "repo" / "tests"
    fake_tests.mkdir(parents=True)
    (fake_tests / "test_sample.py").write_text(
        "def test_ui_grouped():\n    pass\n"
        "def test_d6_12_nse_clamp():\n    pass\n",
        encoding="utf-8",
    )
    assert kb.coverage_gaps(repo_root=tmp_path / "repo") == []

    # Removing the wildcard-matched test causes D6-10 to be reported as a coverage gap
    (fake_tests / "test_sample.py").write_text("def test_ui_grouped():\n    pass\n", encoding="utf-8")
    gaps = kb.coverage_gaps(repo_root=tmp_path / "repo")
    assert [g.bug_id for g in gaps] == ["D6-10"]


def test_seeded_repository_knowledge_base_has_zero_corruption_and_zero_coverage_gaps() -> None:
    kb = KnowledgeBase()
    bugs = kb.bugs()
    assert len(bugs) >= 42
    assert kb.coverage_gaps(repo_root=REPO_ROOT) == []
    patterns = kb.repeated_patterns(threshold=2)
    assert patterns["pattern_tags"]


def test_incident_10_step_repair_kb_search_blocking_and_log_scan(tmp_path: Path) -> None:
    kb = KnowledgeBase(tmp_path / "kb")
    kb.record_bug(
        BugRecord(
            bug_id="PAST-1",
            title="Duplicate tick double count",
            symptom="ValueError: duplicate tick volume mismatch",
            status=BugStatus.FIXED,
            root_cause="Tick deduplication missed identical timestamps",
            affected_modules=["trader/data/tick_recorder.py"],
            resolution="Added dedup key",
            regression_tests=["test_dedup"],
        )
    )
    store = IncidentStore(root=tmp_path / "incidents", kb=kb)
    inc = store.capture(
        IncidentKind.PYTHON_EXCEPTION,
        "Duplicate tick error",
        "Traceback (most recent call last):\n  File \"/x/trader/data/tick_recorder.py\", line 90, in add\nValueError: duplicate tick volume mismatch",
        modules=["trader/data/tick_recorder.py"],
    )
    assert inc.similar_bugs and inc.similar_bugs[0]["bug_id"] == "PAST-1"
    assert normalize_error_signature(inc.error_text).startswith("ValueError:")

    # Out-of-order step completion rejected
    with pytest.raises(ProcessViolationError):
        inc.complete_step("implement_minimal_fix", "jumped ahead", "diff")

    # Complete remaining 9 steps in order
    for step_name in REPAIR_STEPS[1:]:
        inc.complete_step(step_name, f"done {step_name}", f"ev:{step_name}")

    fix_bug = BugRecord(
        bug_id="NEW-1",
        title="Duplicate tick edge case",
        symptom=inc.error_text,
        status=BugStatus.FIXED,
        root_cause="Late duplicate after flush",
        affected_modules=["trader/data/tick_recorder.py"],
        resolution="Track flushed buckets",
        regression_tests=["test_late_dup"],
    )
    resolved = store.resolve(inc, fix_bug)
    assert resolved.status == "RESOLVED"
    assert "PAST-1" in kb.get("NEW-1").related_bugs

    # BLOCKED incident workflow
    inc2 = store.capture(IncidentKind.RUNTIME_TIMEOUT, "External hang", "TimeoutError: broker unreachable")
    blocked = store.block(inc2, "Requires live network outside offline sandbox")
    assert blocked.status == "BLOCKED"

    # Log scanning catches tracebacks and ERROR lines
    log = tmp_path / "app.log"
    log.write_text(
        "INFO starting\n"
        "ERROR failed to load checkpoint\n"
        "Traceback (most recent call last):\n"
        "  File \"/x/trader/risk/engine.py\", line 42, in check\n"
        "RuntimeError: negative equity\n",
        encoding="utf-8",
    )
    scanned = scan_logs([log])
    assert len(scanned) >= 2
