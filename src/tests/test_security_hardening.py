import numpy as np
import pytest

from opendryfire.geometry import TargetFrame
from opendryfire.vault import VaultPaths


@pytest.mark.parametrize(
    "name",
    [
        "../outside.md",
        "sub/../../outside.md",
        "C:/outside.md",
        "C:outside.md",
        "/outside.md",
        r"\\server\share\outside.md",
        "//server/share/outside.md",
    ],
)
def test_vault_tracker_rejects_paths_outside_root(tmp_path, name):
    paths = VaultPaths(root=tmp_path / "vault", tracker_name=name)

    with pytest.raises(ValueError, match="relative path|outside"):
        _ = paths.tracker


def test_vault_allows_nested_relative_paths(tmp_path):
    paths = VaultPaths(
        root=tmp_path / "vault",
        tracker_name="notes/tracker.md",
        session_folder="sessions/archive",
    )

    assert paths.tracker == (tmp_path / "vault" / "notes" / "tracker.md").resolve()
    assert paths.sessions == (tmp_path / "vault" / "sessions" / "archive").resolve()


def test_vault_rejects_symlink_escape(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (root / "sessions").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"host does not permit symlink creation: {exc}")
    paths = VaultPaths(root=root, session_folder="sessions")

    with pytest.raises(ValueError, match="outside"):
        _ = paths.sessions


def test_calibration_rejects_wrong_homography_shape():
    with pytest.raises(ValueError, match="3x3"):
        TargetFrame.from_dict({"homography": [[1, 0], [0, 1]]})


def test_calibration_rejects_non_finite_scale():
    with pytest.raises(ValueError, match="finite"):
        TargetFrame.from_dict({"homography": np.eye(3).tolist(), "scale": float("inf")})


def test_calibration_rejects_malformed_image_size():
    with pytest.raises(ValueError, match="image_size"):
        TargetFrame.from_dict({"homography": np.eye(3).tolist(), "image_size": [640, "480"]})
