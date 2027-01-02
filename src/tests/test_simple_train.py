"""Simple Train finalization tests for event/result coordinate association."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from opendryfire.artwork import seed_idpa_preset
from opendryfire import artwork
from opendryfire.simple_drill import DrillProgress, parse_drill
from opendryfire.simple_train import SimpleTrainController, TrainPhase
from opendryfire.target_lock import target_geometry_revision


class _IdentityTargetFrame:
    def to_target(self, x, y):
        return (0.0, -10.0)


def _run_events(root, kinds, event_times=None, click_times=None):
    seed_idpa_preset(root)
    controller = SimpleTrainController(root=root, target_key="idpa")
    controller.state.drill = parse_drill("5 body", ordered=False, target_key="idpa")
    controller.state.drill.limited = False
    controller.state.progress = DrillProgress(controller.state.drill)
    controller.state.lock = SimpleNamespace(frame=_IdentityTargetFrame())
    controller.state.beep_wall = 100.0
    controller._in_target_region = lambda _x, _y: True
    if click_times is not None:
        controller._beep_wall = 100.0
        controller._timed_rep = SimpleNamespace(
            beep_sample=0.0,
            rate=10.0,
            clicks=[SimpleNamespace(sample=(timestamp - 100.0) * 10.0)
                    for timestamp in click_times],
        )

    observed_events = []
    for index, kind in enumerate(kinds):
        pixel = (100.0 + index * 10, 200.0 + index * 3)
        event_time = event_times[index] if event_times is not None else 101.0 + index
        observed_events.append((event_time, kind, pixel))
        if kind == "miss":
            controller._record_miss(event_time, *pixel)
        else:
            controller._record_flash(event_time, *pixel, drift=0.0, frames=1)

    controller._finish_collect()
    records = []
    results_path = root / "results.jsonl"
    if results_path.exists():
        records = [json.loads(line) for line in results_path.read_text(encoding="utf-8").splitlines()]
    ordered_events = sorted(observed_events, key=lambda event: event[0])
    return controller, ordered_events, records


@pytest.mark.parametrize(
    "kinds",
    [
        ["miss"],
        ["miss", "hit", "miss", "hit", "hit", "miss"],
        ["miss", "miss", "hit", "miss", "miss"],
    ],
    ids=["miss-only", "misses-before-between-after-hits", "consecutive-misses"],
)
def test_finalization_retains_events_and_associates_each_result_with_its_marker(tmp_path, kinds):
    controller, ordered_events, records = _run_events(tmp_path, kinds)

    assert controller.state.phase == TrainPhase.DONE
    assert controller.state.shot_pixels == [pixel for _, _, pixel in ordered_events]
    assert len(controller.state.hits) == max(5, len(kinds))
    assert len(records) == 1
    saved_hits = records[0]["hits"]
    assert len(saved_hits) == max(5, len(kinds))
    observed_saved = [hit for hit in saved_hits if hit["px"] is not None]
    assert len(observed_saved) == len(kinds)

    for index, (_, kind, pixel) in enumerate(ordered_events):
        result = controller.state.hits[index]
        saved = observed_saved[index]
        assert (saved["px"], saved["py"]) == pytest.approx(pixel)
        assert saved["zone"] == result.zone
        assert saved["points"] == result.points
        if kind == "miss":
            assert result.zone == "miss"
            assert result.points == -5
            assert not result.accepted
        else:
            assert result.zone != "miss"
            assert result.accepted


def test_finalization_preserves_existing_event_pairing_behavior(tmp_path):
    controller, _, records = _run_events(
        tmp_path, ["hit", "hit"], event_times=[101.0, 102.0],
        click_times=[101.1, 150.0],
    )
    assert len(records) == 1
    # One flash is paired and one is laser-only; the unrelated click-only event
    # is ignored, preserving the existing trainer behavior.
    assert len(controller.state.hits) == 5
    assert all(hit.accepted for hit in controller.state.hits[:2])
    assert all(not hit.accepted for hit in controller.state.hits[2:])
    assert len(records[0]["hits"]) == 5
    assert sum(hit["px"] is not None for hit in records[0]["hits"]) == 2


def test_finalization_keeps_pixels_with_flashes_when_timestamps_arrive_out_of_order(tmp_path):
    controller, ordered_events, records = _run_events(
        tmp_path, ["hit", "miss", "hit"], event_times=[103.0, 101.0, 102.0]
    )

    assert controller.state.shot_pixels == [pixel for _, _, pixel in ordered_events]
    assert [hit.time_s for hit in controller.state.hits[:3]] == pytest.approx([1.0, 2.0, 3.0])
    observed_saved = [hit for hit in records[0]["hits"] if hit["px"] is not None]
    assert [
        (hit["px"], hit["py"]) for hit in observed_saved
    ] == pytest.approx([pixel for _, _, pixel in ordered_events])
    assert len(records[0]["hits"]) == 5
    assert sum(hit["px"] is None for hit in records[0]["hits"]) == 2


def test_finalization_replays_retained_miss_before_ordered_flashes(tmp_path):
    """A prior live miss consumes the first Mozambique slot at finalization too."""
    seed_idpa_preset(tmp_path)
    controller = SimpleTrainController(root=tmp_path, target_key="idpa")
    controller.state.drill = parse_drill(
        "2 body + 1 head", ordered=True, target_key="idpa"
    )
    controller.state.drill.limited = True
    controller.state.progress = DrillProgress(controller.state.drill)

    class BodyThenHeadFrame:
        def to_target(self, x_px, _y_px):
            return (0.0, -10.0) if x_px < 150 else (0.0, 0.0)

    controller.state.lock = SimpleNamespace(frame=BodyThenHeadFrame())
    controller.state.beep_wall = 100.0
    controller._in_target_region = lambda _x, _y: True

    controller._record_miss(101.0, 70.0, 210.0)
    live_after_miss = list(controller.state.progress.hits)
    controller._record_flash(102.0, 100.0, 210.0, drift=0.0, frames=1)
    controller._record_flash(103.0, 200.0, 210.0, drift=0.0, frames=1)

    controller._finish_collect()

    assert live_after_miss == ["-0"]
    assert [hit.zone for hit in controller.state.hits] == [
        "miss", "body-0", "head-0"
    ]
    assert [hit.accepted for hit in controller.state.hits] == [False, True, True]
    assert [hit.points for hit in controller.state.hits] == [-5, 0, 0]
    assert controller.state.progress.hits == ["-0", "-0", "head"]

    record = json.loads((tmp_path / "results.jsonl").read_text(encoding="utf-8"))
    assert [hit["accepted"] for hit in record["hits"]] == [False, True, True]
    assert [hit["points"] for hit in record["hits"]] == [-5, 0, 0]
    assert [(hit["px"], hit["py"]) for hit in record["hits"]] == pytest.approx(
        [(70, 210), (100, 210), (200, 210)]
    )


def test_new_session_start_clears_previous_rows_and_markers_without_deleting_history(tmp_path):
    seed_idpa_preset(tmp_path)
    controller = SimpleTrainController(root=tmp_path, target_key="idpa")
    controller.state.drill = parse_drill("1 body", target_key="idpa")
    controller.state.lock = SimpleNamespace(frame=_IdentityTargetFrame())
    controller.state.phase = TrainPhase.DONE
    controller.state.hits = [SimpleNamespace(zone="body-0", points=0)]
    controller.state.hit_pixels = [(10.0, 20.0)]
    controller.state.miss_pixels = [(30.0, 40.0)]
    controller.state.shot_pixels = [(10.0, 20.0), (30.0, 40.0)]
    controller.state.drill.delay_min_s = 0.0
    controller.state.drill.delay_max_s = 0.0
    history_path = tmp_path / "results.jsonl"
    history_path.write_text('{"prior":"saved"}\n', encoding="utf-8")

    controller.start_drill()

    assert controller.state.phase == TrainPhase.DELAYING
    assert controller.state.hits == []
    assert controller.state.hit_pixels == []
    assert controller.state.miss_pixels == []
    assert controller.state.shot_pixels == []
    assert history_path.read_text(encoding="utf-8") == '{"prior":"saved"}\n'


@pytest.mark.parametrize("enabled", [False, True])
def test_session_event_diagnostics_are_opt_in_and_correlated(tmp_path, monkeypatch, caplog, enabled):
    import logging

    if enabled:
        monkeypatch.setenv("OPENDRYFIRE_EVENT_DIAGNOSTICS", "1")
        caplog.set_level(logging.INFO, logger="opendryfire.simple_train")
    else:
        monkeypatch.delenv("OPENDRYFIRE_EVENT_DIAGNOSTICS", raising=False)

    _run_events(tmp_path, ["miss", "hit"])
    lines = [record.message for record in caplog.records if "session_event" in record.message]
    if not enabled:
        assert lines == []
        return

    assert any("stage=classified" in line for line in lines)
    assert any("stage=finalized" in line for line in lines)
    assert any("stage=persisted" in line for line in lines)
    event_ids = {
        line.split("event_id=", 1)[1].split()[0]
        for line in lines
        if "event_id=" in line
    }
    assert event_ids == {"1", "2", "3", "4", "5"}


def test_artwork_change_during_collection_defers_new_geometry_until_session_finishes(tmp_path):
    seed_idpa_preset(tmp_path)
    controller = SimpleTrainController(root=tmp_path, target_key="idpa")
    old_target = controller.target()
    old_revision = target_geometry_revision(old_target)
    controller.state.lock = SimpleNamespace(
        frame=_IdentityTargetFrame(),
        target_key="idpa",
        target_scale=controller.scale,
        geometry_revision=old_revision,
    )
    controller.state.phase = TrainPhase.COLLECTING
    controller.state.drill = parse_drill("1 body", target_key="idpa")
    controller.state.drill.limited = False
    controller.state.progress = DrillProgress(controller.state.drill)
    controller.state.beep_wall = 100.0
    controller._in_target_region = lambda _x, _y: True

    preset = artwork.load_preset("IDPA", tmp_path)
    circle = next(shape for shape in preset.geometry if shape.kind == "circle")
    moved_circle = replace(
        circle,
        points_px=((circle.points_px[0][0] + 12.0, circle.points_px[0][1]),
                   circle.points_px[1]),
    )
    artwork.save_preset(replace(
        preset,
        geometry=tuple(moved_circle if shape.key == circle.key else shape
                       for shape in preset.geometry),
    ), tmp_path)

    controller.refresh_target_compatibility("artwork saved", preset_name="IDPA")
    assert controller.state.phase == TrainPhase.COLLECTING
    assert controller.target() is old_target
    assert controller.state.lock_problems

    controller._record_flash(101.0, 140.0, 212.0, drift=0.0, frames=1)
    controller._finish_collect()
    assert len(controller.state.hits) == 1
    assert controller.state.phase == TrainPhase.NEED_LOCK
    assert any("geometry changed" in problem for problem in controller.state.lock_problems)
