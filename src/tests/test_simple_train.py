"""Simple Train finalization tests for event/result coordinate association."""

import json
from types import SimpleNamespace

import pytest

from opendryfire.artwork import seed_idpa_preset
from opendryfire.simple_drill import DrillProgress, parse_drill
from opendryfire.simple_train import SimpleTrainController, TrainPhase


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
    assert len(controller.state.hits) == len(kinds)
    assert len(records) == 1
    saved_hits = records[0]["hits"]
    assert len(saved_hits) == len(kinds)

    for index, (_, kind, pixel) in enumerate(ordered_events):
        result = controller.state.hits[index]
        saved = saved_hits[index]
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
    assert len(controller.state.hits) == 2
    assert all(hit.accepted for hit in controller.state.hits)
    assert len(records[0]["hits"]) == 2


def test_finalization_keeps_pixels_with_flashes_when_timestamps_arrive_out_of_order(tmp_path):
    controller, ordered_events, records = _run_events(
        tmp_path, ["hit", "miss", "hit"], event_times=[103.0, 101.0, 102.0]
    )

    assert controller.state.shot_pixels == [pixel for _, _, pixel in ordered_events]
    assert [hit.time_s for hit in controller.state.hits] == pytest.approx([1.0, 2.0, 3.0])
    assert [
        (hit["px"], hit["py"]) for hit in records[0]["hits"]
    ] == pytest.approx([pixel for _, _, pixel in ordered_events])
