"""Persistent four-corner target lock for the MVP training loop.

A lock is a TargetFrame plus enough camera identity and format metadata that a
later session can refuse to score through it when the view has changed, instead
of producing plausible wrong inches.

The v1 path is still a one-time (or occasional) four-corner click. Full automatic
silhouette detection is out of scope here.
"""

from __future__ import annotations

import json
import hashlib
from dataclasses import asdict
from dataclasses import dataclass, field
from pathlib import Path

from .geometry import TargetFrame, drift_score, frame_size_problem, signature
from .storage import atomic_write_json
from .targets import ScaledTarget

LOCK_VERSION = 1
DEFAULT_PROFILE = "default"


def locks_dir(root: Path | None = None) -> Path:
    return (root or Path.home() / ".dryfire") / "locks"


def lock_path(profile: str = DEFAULT_PROFILE, root: Path | None = None) -> Path:
    safe = "".join(c for c in profile if c.isalnum() or c in "-_") or DEFAULT_PROFILE
    return locks_dir(root) / f"{safe}.json"


@dataclass
class TargetLock:
    """A saved target plane ready to score against."""

    frame: TargetFrame
    camera_name: str
    camera_index: int | None
    width: int
    height: int
    backend: str = ""
    profile: str = DEFAULT_PROFILE
    version: int = LOCK_VERSION
    notes: str = ""
    target_key: str | None = None
    target_scale: float | None = None
    geometry_revision: str | None = None

    def image_size(self) -> tuple[int, int]:
        return (self.width, self.height)

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "profile": self.profile,
            "camera_name": self.camera_name,
            "camera_index": self.camera_index,
            "width": self.width,
            "height": self.height,
            "backend": self.backend,
            "notes": self.notes,
            "target_key": self.target_key,
            "target_scale": self.target_scale,
            "geometry_revision": self.geometry_revision,
            "frame": self.frame.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: object) -> "TargetLock":
        if not isinstance(data, dict):
            raise ValueError("target lock must be a JSON object")
        version = data.get("version", 0)
        if type(version) is not int or version != LOCK_VERSION:
            raise ValueError(f"unsupported target lock version {version!r}")
        required = {"frame", "camera_name", "width", "height"}
        missing = required - set(data)
        if missing:
            raise ValueError(f"target lock missing fields: {sorted(missing)}")
        width, height = data["width"], data["height"]
        if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
            raise ValueError("lock width/height must be positive integers")
        name = data["camera_name"]
        if type(name) is not str or not name.strip():
            raise ValueError("lock camera_name must be non-empty text")
        index = data.get("camera_index")
        if index is not None and (type(index) is not int or index < 0):
            raise ValueError("lock camera_index must be a non-negative integer or null")
        frame = TargetFrame.from_dict(data["frame"])
        if tuple(frame.image_size) not in ((0, 0), (width, height)):
            # Prefer explicit lock size; frame should match when recorded correctly.
            if tuple(frame.image_size) != (0, 0) and tuple(frame.image_size) != (width, height):
                raise ValueError(
                    f"lock records {width}x{height} but frame image_size is "
                    f"{frame.image_size[0]}x{frame.image_size[1]}"
                )
        return cls(
            frame=frame,
            camera_name=name.strip(),
            camera_index=index,
            width=width,
            height=height,
            backend=str(data.get("backend", "")),
            profile=str(data.get("profile", DEFAULT_PROFILE)),
            version=version,
            notes=str(data.get("notes", "")),
            target_key=data.get("target_key"),
            target_scale=data.get("target_scale"),
            geometry_revision=data.get("geometry_revision"),
        )

    def save(self, path: Path | None = None, root: Path | None = None) -> Path:
        dest = path or lock_path(self.profile, root)
        atomic_write_json(dest, self.to_dict())
        return dest

    @classmethod
    def load(cls, path: Path | None = None, profile: str = DEFAULT_PROFILE,
             root: Path | None = None) -> "TargetLock":
        dest = path or lock_path(profile, root)
        if not dest.exists():
            raise FileNotFoundError(f"no target lock at {dest}")
        return cls.from_dict(json.loads(dest.read_text(encoding="utf-8")))


def build_lock(
    frame: TargetFrame,
    *,
    camera_name: str,
    width: int,
    height: int,
    camera_index: int | None = None,
    backend: str = "",
    profile: str = DEFAULT_PROFILE,
    notes: str = "",
    target_key: str | None = None,
    target_scale: float | None = None,
    geometry_revision: str | None = None,
) -> TargetLock:
    """Attach camera/format identity to a calibrated TargetFrame."""
    if not camera_name.strip():
        raise ValueError("camera_name is required")
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")
    if tuple(frame.image_size) not in ((0, 0), (width, height)):
        raise ValueError(
            f"frame was built at {frame.image_size[0]}x{frame.image_size[1]} "
            f"but lock claims {width}x{height}"
        )
    # Ensure the stored frame records the size we will enforce later.
    if tuple(frame.image_size) == (0, 0):
        frame.image_size = (width, height)
    return TargetLock(
        frame=frame,
        camera_name=camera_name.strip(),
        camera_index=camera_index,
        width=width,
        height=height,
        backend=backend,
        profile=profile,
        notes=notes,
        target_key=target_key,
        target_scale=target_scale,
        geometry_revision=geometry_revision,
    )


def target_geometry_revision(target: ScaledTarget) -> str:
    """Stable revision for the effective scoring geometry used by a lock."""
    payload = json.dumps(asdict(target.spec), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_lock_against_target(
    lock: TargetLock, *, target_key: str, target: ScaledTarget,
) -> list[str]:
    """Reject locks calibrated against another target, scale, or artwork geometry."""
    problems: list[str] = []
    if lock.target_key is None or lock.target_scale is None or lock.geometry_revision is None:
        return ["saved lock lacks target compatibility metadata; re-lock the target"]
    if lock.target_key != target_key:
        problems.append(f"lock target is {lock.target_key!r}; selected target is {target_key!r}")
    if abs(lock.target_scale - target.scale) > 1e-9:
        problems.append(f"lock scale is {lock.target_scale:g}; selected target scale is {target.scale:g}")
    current_revision = target_geometry_revision(target)
    if lock.geometry_revision != current_revision:
        problems.append("effective target artwork geometry changed; re-lock the target")
    return problems


def validate_lock_against_camera(
    lock: TargetLock,
    *,
    camera_name: str,
    width: int,
    height: int,
    camera_index: int | None = None,
) -> list[str]:
    """Return human-readable problems, or an empty list if the lock still fits.

    Problems are reasons to force a re-click, not soft warnings.
    """
    problems: list[str] = []
    size_problem = frame_size_problem(lock.frame, (width, height))
    if size_problem:
        problems.append(size_problem)
    elif (width, height) != (lock.width, lock.height):
        problems.append(
            f"lock was saved at {lock.width}x{lock.height} but the camera is "
            f"delivering {width}x{height}"
        )

    # Name match is preferred; index alone is not trusted across reconnects.
    if camera_name and lock.camera_name:
        left = camera_name.casefold()
        right = lock.camera_name.casefold()
        if left != right and left not in right and right not in left:
            problems.append(
                f"lock was built on camera {lock.camera_name!r}; current camera "
                f"is {camera_name!r}"
            )
    elif camera_index is not None and lock.camera_index is not None:
        if camera_index != lock.camera_index:
            problems.append(
                f"lock camera index was {lock.camera_index}; current index is "
                f"{camera_index}"
            )
    return problems


def validate_lock_scene(
    lock: TargetLock,
    frame_bgr,
    threshold: float = 0.06,
) -> str | None:
    """Compare a live frame signature to the lock's drift signature, if any.

    Returns a problem string when the scene has shifted enough to invalidate
    the calibration, or None when the check passes or cannot be performed.
    """
    sig = lock.frame.drift_signature
    if not sig:
        return None
    mask = lock.frame.scoring_mask(frame_bgr.shape)
    live = signature(frame_bgr, mask)
    score = drift_score(sig, live)
    if score > threshold:
        return (
            f"target or camera appears to have moved (drift score {score:.3f} > "
            f"{threshold:.3f}); re-run four-corner calibration"
        )
    return None


def lock_from_corners(
    image_points: list[tuple[float, float]],
    target: ScaledTarget,
    *,
    image_size: tuple[int, int],
    camera_name: str,
    camera_index: int | None = None,
    backend: str = "",
    profile: str = DEFAULT_PROFILE,
    frame_bgr=None,
) -> TargetLock:
    """Build and optionally stamp a scene signature from four corner clicks."""
    from .geometry import calibrate_from_points

    frame = calibrate_from_points(
        image_points, target, image_size, reference="a-zone corners"
    )
    if frame_bgr is not None:
        mask = frame.scoring_mask(frame_bgr.shape)
        frame.drift_signature = signature(frame_bgr, mask)
    return build_lock(
        frame,
        camera_name=camera_name,
        width=image_size[0],
        height=image_size[1],
        camera_index=camera_index,
        backend=backend,
        profile=profile,
    )
