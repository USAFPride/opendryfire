import json

import numpy as np
import pytest

from opendryfire.geometry import TargetFrame, azone_reference_points, calibrate_from_head_box
from opendryfire.plans import load_plan
from opendryfire.targets import ScaledTarget, TARGETS


TARGET = load_plan().setup("f-15")


def _legacy(reference, points):
    return {
        "homography": np.eye(3).tolist(),
        "reference": reference,
        "image_size": [640, 480],
        "target_key": TARGET.spec.key,
        "scale": TARGET.scale,
        "stand_distance_ft": TARGET.stand_distance_ft,
        "image_points": [[0, 0], [1, 0], [1, 1], [0, 1]],
        "target_points": points,
    }


def test_legacy_a_zone_points_identify_primary_centered_frame():
    frame = TargetFrame.from_dict(_legacy("a-zone corners", azone_reference_points(TARGET)))
    assert frame.coordinate_frame == "primary-zone-centered-v1"


def test_legacy_outer_corner_points_identify_target_origin_frame():
    points = [[-TARGET.printed_width/2, TARGET.printed_height/2],
              [TARGET.printed_width/2, TARGET.printed_height/2],
              [TARGET.printed_width/2, -TARGET.printed_height/2],
              [-TARGET.printed_width/2, -TARGET.printed_height/2]]
    frame = TargetFrame.from_dict(_legacy("outer corners", points))
    assert frame.coordinate_frame == "target-origin-printed-v1"


def test_legacy_head_box_points_identify_target_origin_frame():
    z = TARGET.spec.zone("head")
    s = TARGET.scale
    points = [[(z.cx-z.w/2)*s, (z.cy+z.h/2)*s],
              [(z.cx+z.w/2)*s, (z.cy+z.h/2)*s],
              [(z.cx+z.w/2)*s, (z.cy-z.h/2)*s],
              [(z.cx-z.w/2)*s, (z.cy-z.h/2)*s]]
    frame = TargetFrame.from_dict(_legacy("head box corners", points))
    assert frame.coordinate_frame == "target-origin-printed-v1"


def test_ambiguous_legacy_rejects_coordinate_use_without_rewriting_file(tmp_path):
    data = _legacy("unknown", [[0, 0]] * 4)
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    frame = TargetFrame.load(path)
    with pytest.raises(ValueError, match="ambiguous.*recalibrate"):
        frame.to_target(10, 20)
    assert path.read_bytes() == before
    np.testing.assert_array_equal(frame.homography, np.eye(3))


def test_malformed_versioned_coordinate_frame_is_rejected():
    data = _legacy("a-zone corners", azone_reference_points(TARGET))
    data["schema_version"] = 99
    data["coordinate_frame"] = "whatever"
    with pytest.raises(ValueError, match="unsupported calibration coordinate schema"):
        TargetFrame.from_dict(data)


def test_malformed_legacy_homography_is_rejected():
    data = _legacy("a-zone corners", azone_reference_points(TARGET))
    data["homography"] = [[1, 2], [3, 4]]
    with pytest.raises(ValueError, match="finite 3x3 matrix"):
        TargetFrame.from_dict(data)


def test_primary_centered_frame_offset_round_trips_for_overlays():
    frame = TargetFrame(np.eye(3), "a-zone corners", (640, 480),
                        origin_offset=(0.3, -0.4), target_key="uspsa", scale=0.2)
    point = (123.0, 456.0)
    assert frame.to_image(*frame.to_target(*point)) == pytest.approx(point)


def test_idpa_full_size_fifth_click_translation_round_trips():
    target = ScaledTarget(TARGETS["idpa"], 1.0, 0.0)
    # IDPA head box is 6 x 6 in; center-to-body-0 separation is
    # 12.375 - 2 = 10.375 in. At 20 px/in that is 207.5 px.
    head_image = [(100., 80.), (220., 80.), (220., 200.), (100., 200.)]
    frame = calibrate_from_head_box(head_image, target, (640, 480))
    body0_image = (167., 347.5)
    baseline_homography = frame.homography.copy()
    frame.origin_offset = frame.to_target(*body0_image)
    assert frame.to_target(*body0_image) == pytest.approx((0., 0.), abs=1e-9)
    assert frame.to_image(0., 0.) == pytest.approx(body0_image, abs=1e-7)
    assert frame.to_image(0., 10.375) == pytest.approx((167., 140.), abs=1e-7)
    assert frame.homography == pytest.approx(baseline_homography, abs=0.)


def test_idpa_primary_center_and_scoring_are_preserved():
    target = ScaledTarget(TARGETS["idpa"], 0.2, 9.0)
    assert target.primary_center == (0.0, 2.0)
    assert target.score(0.0, 0.0)[0] == "-0"
    assert target.printed_to_definition(0.0, 0.0) == (0.0, 2.0)
    assert target.definition_to_printed(0.0, 2.0) == (0.0, 0.0)
    head_center = target.definition_to_printed(0.0, 12.375)
    assert head_center == pytest.approx((0.0, 2.075))


def test_b8_primary_scoring_remains_centered():
    target = ScaledTarget(TARGETS["b8"], 1 / 3, 7.0)
    assert target.primary_center == (0.0, 0.0)
    assert target.score(0.0, 0.0)[0] == "X"
    assert target.printed_to_definition(0.0, 0.0) == (0.0, 0.0)


def test_uspsa_primary_conversion_uses_offset_definition_center():
    target = TARGET
    assert target.primary_center == (0.0, 2.0)
    assert target.printed_to_definition(0.0, 0.0) == (0.0, 2.0)
    assert target.score(0.0, 0.0)[0] == "A"
    assert target.score(0.0, 1.2)[0] != "A"
