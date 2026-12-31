"""Persistent target lock: save, load, and refuse mismatched views."""

from __future__ import annotations

import numpy as np
import pytest

from opendryfire.geometry import TargetFrame, calibrate_from_points
from opendryfire.target_lock import (
    TargetLock,
    build_lock,
    lock_from_corners,
    validate_lock_against_camera,
    validate_lock_against_target,
    target_geometry_revision,
)
from opendryfire.targets import TARGETS, ScaledTarget


@pytest.fixture
def scaled_uspsa() -> ScaledTarget:
    return ScaledTarget(TARGETS["uspsa"], scale=0.2, stand_distance_ft=9.0)


@pytest.fixture
def sample_frame(scaled_uspsa: ScaledTarget) -> TargetFrame:
    # Synthetic corners that form a real quad in image space.
    image_points = [(100.0, 80.0), (400.0, 90.0), (390.0, 500.0), (110.0, 490.0)]
    return calibrate_from_points(image_points, scaled_uspsa, (640, 480))


def test_build_and_round_trip_lock(tmp_path, sample_frame, scaled_uspsa):
    lock = build_lock(
        sample_frame,
        camera_name="Test Cam",
        width=640,
        height=480,
        camera_index=0,
        backend="MSMF",
        profile="basement",
    )
    path = lock.save(root=tmp_path)
    loaded = TargetLock.load(path)
    assert loaded.camera_name == "Test Cam"
    assert loaded.width == 640 and loaded.height == 480
    assert loaded.profile == "basement"
    assert loaded.frame.image_size == (640, 480)
    x, y = loaded.frame.to_target(250.0, 250.0)
    assert np.isfinite(x) and np.isfinite(y)


def test_validate_rejects_format_and_camera_mismatch(sample_frame):
    lock = build_lock(
        sample_frame,
        camera_name="Logitech C920",
        width=640,
        height=480,
        camera_index=1,
    )
    problems = validate_lock_against_camera(
        lock, camera_name="Logitech C920", width=1280, height=720
    )
    assert problems and any("1280x720" in p or "640x480" in p for p in problems)

    problems = validate_lock_against_camera(
        lock, camera_name="Other Camera", width=640, height=480
    )
    assert problems and any("Other Camera" in p for p in problems)

    problems = validate_lock_against_camera(
        lock, camera_name="Logitech C920", width=640, height=480, camera_index=1
    )
    assert problems == []


def test_lock_from_corners_stamps_signature(scaled_uspsa):
    image_points = [(50.0, 40.0), (300.0, 45.0), (295.0, 400.0), (55.0, 395.0)]
    frame_bgr = np.zeros((480, 640, 3), dtype=np.uint8)
    frame_bgr[:] = (40, 50, 60)
    lock = lock_from_corners(
        image_points,
        scaled_uspsa,
        image_size=(640, 480),
        camera_name="Built-in",
        frame_bgr=frame_bgr,
    )
    assert lock.frame.drift_signature
    assert len(lock.frame.drift_signature) == 256


def test_build_lock_rejects_size_mismatch(sample_frame):
    with pytest.raises(ValueError, match="640x480"):
        build_lock(
            sample_frame,
            camera_name="Cam",
            width=1280,
            height=720,
        )


def test_lock_target_scale_and_geometry_revision_compatibility(sample_frame, scaled_uspsa):
    lock = build_lock(
        sample_frame, camera_name="Cam", width=640, height=480,
        target_key="uspsa", target_scale=scaled_uspsa.scale,
        geometry_revision=target_geometry_revision(scaled_uspsa),
    )
    assert validate_lock_against_target(lock, target_key="uspsa", target=scaled_uspsa) == []
    restored = TargetLock.from_dict(lock.to_dict())
    assert restored.target_key == "uspsa"
    assert restored.target_scale == pytest.approx(scaled_uspsa.scale)
    assert restored.geometry_revision == lock.geometry_revision
    other_scale = ScaledTarget(TARGETS["uspsa"], scale=0.3, stand_distance_ft=9.0)
    assert any("scale" in p for p in validate_lock_against_target(
        lock, target_key="uspsa", target=other_scale))
    assert any("selected target" in p for p in validate_lock_against_target(
        lock, target_key="idpa", target=scaled_uspsa))
    changed_geometry = ScaledTarget(
        TARGETS["uspsa"].__class__(**{
            **TARGETS["uspsa"].__dict__, "width": TARGETS["uspsa"].width + 0.1,
        }), scale=scaled_uspsa.scale, stand_distance_ft=9.0)
    assert target_geometry_revision(changed_geometry) != lock.geometry_revision
    assert any("geometry changed" in p for p in validate_lock_against_target(
        lock, target_key="uspsa", target=changed_geometry))


def test_legacy_lock_without_compatibility_metadata_requires_relock(sample_frame, scaled_uspsa):
    lock = build_lock(sample_frame, camera_name="Cam", width=640, height=480)
    assert validate_lock_against_target(
        lock, target_key="uspsa", target=scaled_uspsa) == [
            "saved lock lacks target compatibility metadata; re-lock the target"]
