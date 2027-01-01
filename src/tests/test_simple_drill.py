"""Simple drill parsing and progress tracking."""

from __future__ import annotations

import pytest

from opendryfire.simple_drill import DrillProgress, parse_drill


def test_parse_three_body_one_head():
    drill = parse_drill("3 body + 1 head")
    assert drill.total_hits == 4
    assert [(r.label, r.count, r.zone) for r in drill.requirements] == [
        ("body", 3, "A"),
        ("head", 1, "A-head"),
    ]
    assert "3 body + 1 head" in drill.describe()


def test_parse_accepts_commas_and_a_zone_aliases():
    drill = parse_drill("2 A, 1 head")
    assert drill.total_hits == 3
    assert drill.requirements[0].zone == "A"
    assert drill.requirements[1].zone == "A-head"


def test_parse_rejects_unknown_tokens():
    with pytest.raises(ValueError, match="unrecognized|could not parse"):
        parse_drill("3 body + 1 torso")


def test_unordered_progress_completes_any_order():
    drill = parse_drill("2 body + 1 head")
    progress = DrillProgress(drill)
    assert progress.accept("A-head")[0] is True
    assert progress.accept("A")[0] is True
    assert progress.accept("A")[0] is True
    assert progress.complete
    assert progress.accept("A")[0] is False


def test_ordered_progress_enforces_sequence():
    drill = parse_drill("2 body + 1 head", ordered=True)
    progress = DrillProgress(drill)
    ok, reason = progress.accept("A-head")
    assert ok is False and "expected" in reason
    assert progress.hits == ["A-head"]  # An out-of-order miss consumes that slot.

    progress = DrillProgress(drill)
    assert progress.accept("A")[0] is True
    assert progress.accept("A")[0] is True
    ok, reason = progress.accept("A")
    assert ok is False and "expected A-head" in reason
    assert progress.hits == ["A", "A", "A"]
    progress = DrillProgress(drill)
    assert progress.accept("A")[0] is True
    assert progress.accept("A")[0] is True
    assert progress.accept("A-head")[0] is True
    assert progress.complete


def test_status_line_shows_remaining():
    drill = parse_drill("3 body + 1 head")
    progress = DrillProgress(drill)
    progress.accept("A")
    line = progress.status_line()
    assert "2" in line and "A" in line
    assert "1" in line and "A-head" in line
