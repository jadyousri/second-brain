import json
from datetime import datetime, timezone

from brain import metrics
from brain.setup import init_vault

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def test_timer_records_phases_and_status_shows_slowest_and_percentiles(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    rows = [{"at": NOW.isoformat(), "total": t, "phases": {}} for t in (2, 3, 4, 5, 60)]
    (v / ".brain" / "metrics.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "{broken\n")
    t = metrics.Timer()
    t.phases = {"routing": 1.0, "questions": 30.0}
    out = metrics.performance(v, NOW, t)
    assert "slowest: questions 30 s" in out and "median 4 s, p95 60 s (5 runs)" in out
    metrics.record(v, NOW, t)
    assert len((v / ".brain" / "metrics.jsonl").read_text().splitlines()) == 7


def test_routing_accuracy_counts_reviewed_notes_and_later_changes_to_auto_filed(tmp_path):
    v = tmp_path / "v"; v.mkdir(); init_vault(v)
    (v / "Notes" / "a.md").write_text("---\nsubjects: ['[[Plantly]]']\n---\nx\n")       # auto, kept
    (v / "Notes" / "b.md").write_text("---\nsubjects: ['[[Sport]]']\n---\ny\n")         # auto, changed by owner
    fb = [
        {"at": "2026-12-20T10:00:00", "item": "t1", "proposed": ["Plantly"], "final": ["Plantly"], "corrected": False, "via": "tick"},
        {"at": "2026-12-20T10:00:00", "item": "t2", "proposed": ["Plantly"], "final": ["Sport"], "corrected": True, "via": "tick"},
        {"at": "2026-12-20T10:00:00", "item": "t3", "proposed": ["Sport"], "final": ["Sport"], "corrected": False},  # old: no via
        {"at": "2026-12-20T10:00:00", "item": "a", "proposed": ["Plantly"], "final": ["Plantly"], "corrected": False, "via": "auto"},
        {"at": "2026-12-20T10:00:00", "item": "b", "proposed": ["Culture"], "final": ["Culture"], "corrected": False, "via": "auto"},
        {"at": "2026-12-20T10:00:00", "item": "c", "proposed": ["X"], "final": ["X"], "corrected": False, "via": "clean"},
        {"at": "2026-10-01T10:00:00", "item": "old", "proposed": ["X"], "final": ["Y"], "corrected": True, "via": "tick"},
    ]
    (v / ".brain" / "feedback.jsonl").write_text("".join(json.dumps(r) + "\n" for r in fb))
    out = metrics.routing(v, NOW)
    assert "reviewed: 50% kept as proposed (1/2)" in out and "1 older filing(s) not scored" in out
    assert "auto-filed: 1/2 changed later by you" in out and "last 30 days" in out
