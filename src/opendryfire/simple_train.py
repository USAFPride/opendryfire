"""Simple Train page: camera → lock target → drill → start.

This is the intentional first-run path. Advanced Home/Play/Settings stay available
but are not required to complete a string.
"""

from __future__ import annotations

import random
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from .audio import ShotTimer
from .detect import DetectorConfig, LaserDetector
from .geometry import TargetFrame, calibrate_from_head_box, signature
from .session import pair_events
from .simple_drill import DrillProgress, SimpleDrill, parse_drill
from .target_lock import (
    TargetLock,
    build_lock,
    lock_path,
    validate_lock_against_camera,
    validate_lock_against_target,
    target_geometry_revision,
    validate_lock_scene,
)
from .targets import TARGETS, ScaledTarget

ROOT = Path.home() / ".dryfire"
_LOG = logging.getLogger(__name__)


class TrainPhase(str, Enum):
    NEED_CAMERA = "need_camera"
    NEED_LOCK = "need_lock"
    LOCKING = "locking"  # collecting four corners
    READY = "ready"
    DELAYING = "delaying"
    COLLECTING = "collecting"
    DONE = "done"


@dataclass
class TrainHit:
    zone: str
    x: float
    y: float
    accepted: bool
    reason: str
    time_s: float = 0.0
    points: int = 0
    event_id: int | None = None


@dataclass
class SimpleTrainState:
    phase: TrainPhase = TrainPhase.NEED_CAMERA
    lock: TargetLock | None = None
    lock_problems: list[str] = field(default_factory=list)
    corners: list[tuple[float, float]] = field(default_factory=list)
    drill: SimpleDrill | None = None
    progress: DrillProgress | None = None
    hits: list[TrainHit] = field(default_factory=list)
    status: str = "Start the camera, then lock the target."
    delay_remaining: float = 0.0
    show_overlay: bool = True
    show_hits: bool = True
    # Persistent hit markers (image pixels) until cleared.
    hit_pixels: list[tuple[float, float]] = field(default_factory=list)
    miss_pixels: list[tuple[float, float]] = field(default_factory=list)
    shot_pixels: list[tuple[float, float]] = field(default_factory=list)
    reload_after: list[int] = field(default_factory=list)
    show_misses: bool = True
    sensitivity: int = 40
    # Wall-clock times for the beep-to-last-hit clock.
    beep_wall: float | None = None
    last_hit_wall: float | None = None


class SimpleTrainController:
    """State machine for the Simple Train flow. GUI-agnostic."""

    CORNER_LABELS = (
        "top-left",
        "top-right",
        "bottom-right",
        "bottom-left",
    )

    def __init__(
        self,
        *,
        root: Path | None = None,
        profile: str = "default",
        target_key: str = "idpa",
        scale: float = 1.0,
        stand_distance_ft: float = 15.0,
        on_change: Callable[[SimpleTrainState], None] | None = None,
    ) -> None:
        self.root = root or ROOT
        self.profile = profile
        self.target_key = target_key
        self.scale = scale
        self.stand_distance_ft = stand_distance_ft
        self.on_change = on_change
        self.state = SimpleTrainState()
        self._detector: LaserDetector | None = None
        self._flashes: list[tuple[float, float, float, float, int]] = []
        self._flash_pixels: list[tuple[float, float]] = []
        self._flash_event_ids: list[int] = []
        self._miss_events: list[tuple[float, TrainHit, tuple[float, float]]] = []
        self._event_diagnostics = os.environ.get("OPENDRYFIRE_EVENT_DIAGNOSTICS") == "1"
        self._event_sequence = 0
        self._beep_wall: float | None = None
        self._timer_thread: threading.Thread | None = None
        self._timed_rep = None
        self._delay_deadline: float | None = None
        self._listen_s = 8.0
        self._after_last_s = 5.0
        self._collect_started: float | None = None
        self._frame_size: tuple[int, int] | None = None
        self._camera_name = ""
        self._camera_index: int | None = None
        self._backend = ""
        self._last_frame = None
        self.last_laser_pixel: tuple[float, float] | None = None
        self._target_cache_key: tuple[str, float, float] | None = None
        self._effective_target: ScaledTarget | None = None
        self._effective_preset_path: str | None = None
        self._preset_file_signature: tuple | None = None
        self._effective_geometry_revision: str | None = None
        self._compatibility_log_signature: tuple | None = None
        self._pending_target_cache: tuple[
            tuple[str, float, float], ScaledTarget, str, str
        ] | None = None
        self.try_load_lock()

    def _emit(self) -> None:
        if self.on_change is not None:
            self.on_change(self.state)

    def target(self) -> ScaledTarget:
        key = self.target_key if self.target_key in TARGETS else "idpa"
        cache_key = (key, self.scale, self.stand_distance_ft)
        if self._effective_target is not None and self._target_cache_key == cache_key:
            return self._effective_target
        # Prefer a saved artwork preset so the user's edited zones score.
        from . import artwork
        from .targets import from_artwork
        preset_name = {"uspsa": "USPSA", "idpa": "IDPA"}.get(key, key.upper())
        spec = from_artwork(preset_name, self.root)
        if spec is None:
            spec = TARGETS[key]
        target = ScaledTarget(
            spec,
            scale=self.scale,
            stand_distance_ft=self.stand_distance_ft,
        )
        self._target_cache_key = cache_key
        self._effective_target = target
        self._effective_preset_path = str(artwork.preset_path(preset_name, self.root))
        self._preset_file_signature = self._file_signature(artwork.preset_path(preset_name, self.root))
        self._effective_geometry_revision = target_geometry_revision(target)
        return target

    @staticmethod
    def _file_signature(path: Path) -> tuple:
        try:
            info = path.stat()
        except OSError:
            return (False,)
        return (True, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)

    def _log_target_compatibility(
        self, reason: str, *, preset_path: str | None = None,
        effective_revision: str | None = None, target: ScaledTarget | None = None,
    ) -> None:
        target = target or self.target()
        preset_path = preset_path or self._effective_preset_path
        effective_revision = effective_revision or self._effective_geometry_revision
        lock = self.state.lock
        saved_revision = getattr(lock, "geometry_revision", None)
        compatible = lock is not None and not self.state.lock_problems
        signature = (
            self.target_key,
            preset_path,
            effective_revision,
            saved_revision,
            compatible,
            tuple(self.state.lock_problems),
        )
        if signature == self._compatibility_log_signature:
            return
        self._compatibility_log_signature = signature
        _LOG.info(
            "Target overlay compatibility event=%s target=%s preset_path=%s "
            "effective_revision=%s saved_lock_revision=%s compatible=%s problems=%r",
            reason, target.spec.key, preset_path, effective_revision,
            saved_revision, compatible,
            tuple(self.state.lock_problems),
        )

    def refresh_target_compatibility(
        self, reason: str, *, preset_name: str | None = None,
    ) -> None:
        """Refresh the cached artwork target after an explicit library event."""
        selected_name = {"uspsa": "USPSA", "idpa": "IDPA"}.get(
            self.target_key, self.target_key.upper()
        )
        if preset_name is not None and preset_name.casefold() != selected_name.casefold():
            return
        from . import artwork
        preset_path = artwork.preset_path(selected_name, self.root)
        file_signature = self._file_signature(preset_path)
        if file_signature == self._preset_file_signature:
            return
        previous_cache = (
            self._target_cache_key, self._effective_target,
            self._effective_preset_path, self._effective_geometry_revision,
        )
        self._effective_target = None
        self._target_cache_key = None
        target = self.target()
        new_cache = (
            self._target_cache_key, self._effective_target,
            self._effective_preset_path, self._effective_geometry_revision,
        )
        lock = self.state.lock
        if lock is not None:
            problems = []
            if self._frame_size is not None:
                problems.extend(validate_lock_against_camera(
                    lock,
                    camera_name=self._camera_name,
                    width=self._frame_size[0],
                    height=self._frame_size[1],
                    camera_index=self._camera_index,
                ))
            problems.extend(validate_lock_against_target(
                lock, target_key=self.target_key, target=target
            ))
            self.state.lock_problems = problems
            active = self.state.phase in (TrainPhase.DELAYING, TrainPhase.COLLECTING)
            if problems and active:
                self._pending_target_cache = new_cache
                (self._target_cache_key, self._effective_target,
                 self._effective_preset_path, self._effective_geometry_revision) = previous_cache
                self.state.status = (
                    "Target artwork changed during this drill. The current drill will "
                    "finish using its locked geometry; re-lock before starting another."
                )
                self._log_target_compatibility(
                    reason, preset_path=new_cache[2],
                    effective_revision=new_cache[3], target=new_cache[1],
                )
                self._emit()
                return
            self._pending_target_cache = None
            if problems:
                self.state.phase = TrainPhase.NEED_LOCK
                self.state.status = problems[0] + ". Re-lock the target."
            elif self.state.phase == TrainPhase.NEED_LOCK and self._frame_size is not None:
                self.state.phase = TrainPhase.READY
                self.state.status = "Camera and lock OK. Enter a drill and press Start."
        self._log_target_compatibility(reason)
        self._emit()

    def _apply_pending_target_cache(self) -> None:
        pending = self._pending_target_cache
        if pending is None:
            return
        (self._target_cache_key, self._effective_target,
         self._effective_preset_path, self._effective_geometry_revision) = pending
        self._pending_target_cache = None
        if self.state.lock is not None:
            problems = []
            if self._frame_size is not None:
                problems.extend(validate_lock_against_camera(
                    self.state.lock,
                    camera_name=self._camera_name,
                    width=self._frame_size[0],
                    height=self._frame_size[1],
                    camera_index=self._camera_index,
                ))
            problems.extend(validate_lock_against_target(
                self.state.lock, target_key=self.target_key, target=self.target()
            ))
            self.state.lock_problems = problems
            if self.state.lock_problems:
                self.state.phase = TrainPhase.NEED_LOCK
                self.state.status = self.state.lock_problems[0] + ". Re-lock the target."
        self._log_target_compatibility("active drill finished after artwork change")

    def try_load_lock(self) -> None:
        path = lock_path(self.profile, self.root)
        if not path.exists():
            self.state.lock = None
            self.state.lock_problems = []
            if self.state.phase not in (
                TrainPhase.LOCKING,
                TrainPhase.DELAYING,
                TrainPhase.COLLECTING,
            ):
                self.state.phase = TrainPhase.NEED_LOCK
                self.state.status = "No saved lock. Click Lock target, then four corners of the head box."
            self._log_target_compatibility("lock load: none")
            self._emit()
            return
        try:
            lock = TargetLock.load(path)
        except ValueError as exc:
            self.state.lock = None
            self.state.lock_problems = [str(exc)]
            self.state.phase = TrainPhase.NEED_LOCK
            self.state.status = f"Saved lock invalid: {exc}"
            self._log_target_compatibility("lock load: invalid")
            self._emit()
            return
        self.state.lock = lock
        self.state.lock_problems = validate_lock_against_target(
            lock, target_key=self.target_key, target=self.target())
        if self.state.lock_problems:
            self.state.phase = TrainPhase.NEED_LOCK
            self.state.status = self.state.lock_problems[0] + "."
        elif self.state.phase in (TrainPhase.NEED_LOCK, TrainPhase.NEED_CAMERA, TrainPhase.READY):
            self.state.phase = TrainPhase.READY
            self.state.status = (
                f"Lock loaded ({lock.width}x{lock.height}). "
                "Enter a drill and press Start."
            )
        self._log_target_compatibility("lock load")
        self._emit()

    def set_camera_live(
        self,
        *,
        camera_name: str,
        width: int,
        height: int,
        camera_index: int | None = None,
        backend: str = "",
    ) -> None:
        self._camera_name = camera_name or "camera"
        self._camera_index = camera_index
        self._backend = backend
        self._frame_size = (width, height)
        self._effective_target = None
        self._target_cache_key = None
        if self.state.lock is not None:
            problems = validate_lock_against_camera(
                self.state.lock,
                camera_name=self._camera_name,
                width=width,
                height=height,
                camera_index=camera_index,
            )
            self.state.lock_problems = problems
            problems.extend(validate_lock_against_target(
                self.state.lock, target_key=self.target_key, target=self.target()))
            if problems:
                self.state.phase = TrainPhase.NEED_LOCK
                self.state.status = problems[0] + " — re-lock the target."
            elif self.state.phase in (TrainPhase.NEED_CAMERA, TrainPhase.NEED_LOCK):
                self.state.phase = TrainPhase.READY
                self.state.status = "Camera and lock OK. Enter a drill and press Start."
        else:
            if self.state.phase == TrainPhase.NEED_CAMERA:
                self.state.phase = TrainPhase.NEED_LOCK
                self.state.status = "Camera live. Click Lock target, then four corners of the head box."
        self._log_target_compatibility("camera live")
        self._emit()

    def begin_lock(self) -> None:
        if self._frame_size is None:
            self.state.status = "Start the camera first."
            self._emit()
            return
        # Keep the previous lock so Cancel can restore it and the overlay stays available.
        self._lock_backup = self.state.lock
        self.state.corners.clear()
        self.state.phase = TrainPhase.LOCKING
        self.state.status = f"Click {self.CORNER_LABELS[0]} corner of the head box (1/4)."
        self._emit()

    def add_corner(self, x: float, y: float) -> None:
        if self.state.phase != TrainPhase.LOCKING:
            return
        self.state.corners.append((float(x), float(y)))
        n = len(self.state.corners)
        if n < 4:
            self.state.status = f"Click {self.CORNER_LABELS[n]} corner of the silhouette ({n + 1}/4)."
            self._emit()
            return
        if n == 4:
            self.state.status = "Click the center of the body-0 circle (5/5)."
            self._emit()
            return
        self._finish_lock()

    def cancel_lock(self) -> None:
        self.state.corners.clear()
        backup = getattr(self, "_lock_backup", None)
        if backup is not None:
            self.state.lock = backup
            self._lock_backup = None
        if self.state.lock is not None and not self.state.lock_problems:
            self.state.phase = TrainPhase.READY
            self.state.status = "Lock cancelled; previous lock still in use."
        else:
            self.state.phase = TrainPhase.NEED_LOCK
            self.state.status = "Lock cancelled."
        self._emit()

    def _finish_lock(self) -> None:
        import numpy as np
        assert self._frame_size is not None
        target = self.target()
        try:
            # First 4 corners for the plane, 5th is body-0 center.
            corners = self.state.corners[:4]
            body_center = self.state.corners[4] if len(self.state.corners) > 4 else None
            frame = calibrate_from_head_box(
                corners, target, self._frame_size, reference="silhouette corners"
            )
            # origin_offset is the measured-minus-artwork translation in
            # primary-zone-centered printed inches. Scoring remains in that
            # basis; to_target subtracts it and to_image adds it back.
            if body_center is not None:
                body = next((z for z in target.spec.zones if z.name in ("body-0", "-0")), None)
                if body is None:
                    raise ValueError("Selected target has no body-0 zone for fifth-click calibration.")
                measured = frame.homography @ np.array([body_center[0], body_center[1], 1.0])
                measured = (float(measured[0] / measured[2]), float(measured[1] / measured[2]))
                artwork_body = target.definition_to_printed(body.cx, body.cy)
                frame.origin_offset = (measured[0] - artwork_body[0], measured[1] - artwork_body[1])
            if self._last_frame is not None:
                try:
                    mask = frame.scoring_mask(self._last_frame.shape)
                    frame.drift_signature = signature(self._last_frame, mask)
                except Exception:
                    frame.drift_signature = signature(self._last_frame)
            lock = build_lock(
                frame,
                camera_name=self._camera_name or "camera",
                width=self._frame_size[0],
                height=self._frame_size[1],
                camera_index=self._camera_index,
                backend=self._backend,
                profile=self.profile,
                target_key=self.target_key,
                target_scale=target.scale,
                geometry_revision=target_geometry_revision(target),
            )
            path = lock.save(root=self.root)
            # Also write legacy calibration so advanced pages stay compatible.
            try:
                from .session import calibration_path

                frame.save(calibration_path(self.root, self.profile))
            except Exception:
                pass
        except (ValueError, RuntimeError) as exc:
            self.state.corners.clear()
            self.state.phase = TrainPhase.NEED_LOCK
            self.state.status = f"Lock rejected: {exc}"
            self._emit()
            return
        self.state.lock = lock
        self.state.lock_problems = []
        self.state.corners.clear()
        self.state.phase = TrainPhase.READY
        self.state.status = f"Target locked and saved ({path.name}). Enter a drill and press Start."
        self._log_target_compatibility("target relocked")
        self._emit()

    def set_drill_text(
        self,
        text: str,
        *,
        ordered: bool = False,
        repeat: bool = False,
        delay_min_s: float = 3.0,
        delay_max_s: float = 6.0,
    ) -> str | None:
        import re as _re
        # Shots required before each reload, so we can time the reload.
        before = 0
        self.state.reload_after = []
        for part in _re.split(r"\breloads?\b", text, flags=_re.IGNORECASE):
            self.state.reload_after.append(before)
            nums = [int(n) for n in _re.findall(r"(\d+)", part)]
            before += sum(nums)
        self.state.reload_after = [n for n in self.state.reload_after if n > 0]
        try:
            self.state.drill = parse_drill(
                text,
                ordered=ordered,
                repeat=repeat,
                delay_min_s=delay_min_s,
                delay_max_s=delay_max_s,
                target_key=self.target_key,
            )
            return None
        except ValueError as exc:
            self.state.drill = None
            return str(exc)

    def start_drill(self) -> None:
        if self.state.phase not in (TrainPhase.READY, TrainPhase.DONE):
            self.state.status = "Finish camera + lock first."
            self._emit()
            return
        # Apply timing and scoring settings if the GUI set them.
        if hasattr(self, "_timing"):
            t = self._timing
            if self.state.drill is not None:
                self.state.drill.delay_min_s = t.get("min", 3.0)
                self.state.drill.delay_max_s = t.get("max", 6.0)
                self.state.drill.limited = t.get("limited", True)
            self._after_last_s = t.get("after_last", t.get("after", 5.0))
        if self.state.lock is None or self.state.lock_problems:
            self.state.phase = TrainPhase.NEED_LOCK
            self.state.status = "Need a valid target lock before starting."
            self._emit()
            return
        if self.state.drill is None:
            self.state.status = "Enter a drill, e.g. 3 body + 1 head"
            self._emit()
            return
        delay = random.uniform(
            self.state.drill.delay_min_s, self.state.drill.delay_max_s
        )
        self.state.hits.clear()
        self.state.hit_pixels.clear()
        self.state.miss_pixels.clear()
        self.state.shot_pixels.clear()
        self.state.progress = DrillProgress(self.state.drill)
        self._flashes.clear()
        self._flash_pixels.clear()
        self._flash_event_ids.clear()
        self._miss_events.clear()
        self._event_sequence = 0
        self._timed_rep = None
        self._beep_wall = None
        self._delay_deadline = time.perf_counter() + delay
        self.state.delay_remaining = delay
        self.state.phase = TrainPhase.DELAYING
        self.state.status = f"Wait… beep in {delay:.1f}s"
        self._emit()

    def tick(self, now: float | None = None) -> None:
        """Advance delay / collection timers. Call from a UI timer (~10–20 Hz)."""
        now = now if now is not None else time.perf_counter()
        if self.state.phase == TrainPhase.DELAYING and self._delay_deadline is not None:
            remaining = self._delay_deadline - now
            self.state.delay_remaining = max(0.0, remaining)
            if remaining > 0:
                self.state.status = f"Wait… beep in {remaining:.1f}s"
                self._emit()
                return
            self._begin_collect()
            return
        if self.state.phase == TrainPhase.COLLECTING and self._collect_started is not None:
            # End 3 seconds after the last shot, or after the max window.
            last = getattr(self, "_last_shot_wall", None) or self._collect_started
            after = getattr(self, "_after_last_s", 5.0)
            if now - last >= after or now - self._collect_started >= self._listen_s:
                self._finish_collect()

    def _load_detector(self) -> LaserDetector:
        import json

        path = self.root / "detector.json"
        cfg = DetectorConfig()
        if path.exists():
            try:
                cfg = DetectorConfig.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        # Sensitivity slider: 0 = strict, 100 = very sensitive.
        s = max(0, min(100, getattr(self.state, "sensitivity", 40)))
        # Same curve as the live circle so a visible dot is a recorded shot.
        bright = int(245 - s * 0.7)          # 245 .. 175
        margin = 20.0 - s * 0.15             # 20 .. 5
        cfg = DetectorConfig(
            bright_threshold=bright,
            red_margin=margin,
            min_area=1 if s > 60 else 2,
            max_area=cfg.max_area,
            dilate_px=cfg.dilate_px,
            gap_frames=2,
            link_radius_px=cfg.link_radius_px,
            max_pulse_s=0.18,
            refractory_s=0.08,
        )
        return LaserDetector(cfg)

    def _begin_collect(self) -> None:
        assert self.state.drill is not None
        self._listen_s = max(8.0, 2.5 * self.state.drill.total_hits)
        self._detector = self._load_detector()
        self._flashes.clear()
        self._flash_pixels.clear()
        self._flash_event_ids.clear()
        self._miss_events.clear()
        self._event_sequence = 0
        self.state.hit_pixels = []
        self.state.miss_pixels = []
        self.state.shot_pixels = []
        self.state.beep_wall = time.time()
        self.state.last_hit_wall = None
        self.state.progress = DrillProgress(self.state.drill)
        self.state.hits.clear()
        self.state.phase = TrainPhase.COLLECTING
        self.state.status = f"BEEP — {self.state.progress.status_line()}"
        self._collect_started = time.perf_counter()
        self._beep_wall = None
        self._timed_rep = None

        def _run() -> None:
            self._beep_wall = time.perf_counter()
            try:
                self._timed_rep = ShotTimer().run_rep(self._listen_s, delay=0.0)
            except Exception:
                self._timed_rep = None

        self._timer_thread = threading.Thread(target=_run, daemon=True)
        self._timer_thread.start()
        self._emit()



    def _save_run(self) -> None:
        """Append the finished string to ~/.dryfire/results.jsonl."""
        import json
        from datetime import datetime
        if not self.state.hits:
            return
        path = self.root / "results.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        draw = self.state.hits[0].time_s
        total_time = max(h.time_s for h in self.state.hits)
        total_pts = sum(h.points for h in self.state.hits)
        record = {
            "when": datetime.now().isoformat(),
            "drill": getattr(self.state.drill, "label", "") if self.state.drill else "",
            "draw_s": round(draw, 3),
            "time_s": round(total_time, 3),
            "points": total_pts,
            "combined": round(total_time + abs(total_pts), 3),
            "target": self.target_key,
            "target_scale": self.scale,
            # Keep the exact artwork used by this run. Results must not silently
            # move old marks when the operator edits a preset later.
            "target_preset": self._result_preset_snapshot(),
            "hits": [
                {"zone": h.zone, "points": h.points, "time_s": round(h.time_s, 3),
                 "x": round(h.x, 2), "y": round(h.y, 2), "accepted": h.accepted,
                 "location_known": i < len(self.state.shot_pixels),
                 "px": round(self.state.shot_pixels[i][0], 1) if i < len(self.state.shot_pixels) else None,
                 "py": round(self.state.shot_pixels[i][1], 1) if i < len(self.state.shot_pixels) else None}
                for i, h in enumerate(self.state.hits)
            ],
        }
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        if self._event_diagnostics:
            for index, hit in enumerate(self.state.hits):
                pixel = self.state.shot_pixels[index] if index < len(self.state.shot_pixels) else (None, None)
                _LOG.info(
                    "session_event stage=persisted event_id=%s record=%s index=%s "
                    "zone=%s points=%s accepted=%s pixel=(%s,%s)",
                    hit.event_id, path.name, index, hit.zone, hit.points,
                    hit.accepted, pixel[0], pixel[1],
                )

    def _result_preset_snapshot(self) -> dict | None:
        """Return the validated artwork snapshot used to score this run."""
        try:
            from .artwork import load_preset
            preset_name = {"idpa": "IDPA", "uspsa": "USPSA"}.get(
                self.target_key, self.target_key.upper()
            )
            return load_preset(preset_name, self.root).to_dict()
        except (OSError, ValueError):
            return None

    def draw_overlay(self, frame):
        """Draw the locked target zones onto the camera frame so alignment is visible.

        Returns a new frame with the IDPA zones projected through the current lock.
        Overlay is suppressed once the drill is running so shots are visible on the real target.
        """
        import cv2
        import numpy as np

        # Never draw if the user turned the overlay off.
        if not getattr(self.state, "show_overlay", True):
            return frame
        if self.state.phase in (TrainPhase.LOCKING, TrainPhase.DELAYING, TrainPhase.COLLECTING):
            return frame
        if (self.state.lock is None or self.state.lock.frame is None or
                self.state.lock_problems):
            return frame
        out = frame.copy()
        tf = self.state.lock.frame
        target = self.target()
        # Outer bounding rectangle of the full target
        hw = target.printed_width / 2
        hh = target.printed_height / 2
        outer = [(-hw, hh), (hw, hh), (hw, -hh), (-hw, -hh)]
        pts = []
        for x, y in outer:
            ix, iy = tf.to_image(x, y)
            pts.append([int(round(ix)), int(round(iy))])
        pts = np.array(pts, dtype=np.int32)
        # Outer box removed — zones show the scoring areas.

        # Zones
        colors = {
            "head": (0, 255, 0),
            "head-1": (255, 255, 0),
            "-0": (0, 200, 0),
            "-1": (0, 165, 255),
            "-3": (0, 80, 255),
            "A": (0, 255, 0),
            "A-head": (0, 255, 0),
            "C": (0, 165, 255),
            "D": (0, 80, 255),
        }
        for zone in target.spec.zones:
            color = colors.get(zone.name, (200, 200, 200))
            if zone.kind == "rect":
                corners = [
                    target.definition_to_printed(zone.cx-zone.w/2, zone.cy+zone.h/2),
                    target.definition_to_printed(zone.cx+zone.w/2, zone.cy+zone.h/2),
                    target.definition_to_printed(zone.cx+zone.w/2, zone.cy-zone.h/2),
                    target.definition_to_printed(zone.cx-zone.w/2, zone.cy-zone.h/2),
                ]
                zpts = []
                for x, y in corners:
                    ix, iy = tf.to_image(x, y)
                    zpts.append([int(round(ix)), int(round(iy))])
                zpts = np.array(zpts, dtype=np.int32)
                overlay = out.copy()
                cv2.fillPoly(overlay, [zpts], color)
                cv2.addWeighted(overlay, 0.15, out, 0.85, 0, out)
            elif zone.kind == "poly" and zone.poly:
                zpts = []
                for x, y in zone.poly:
                    ix, iy = tf.to_image(*target.definition_to_printed(x, y))
                    zpts.append([int(round(ix)), int(round(iy))])
                if len(zpts) >= 3:
                    zpts = np.array(zpts, dtype=np.int32)
                    overlay = out.copy()
                    cv2.fillPoly(overlay, [zpts], color)
                    cv2.addWeighted(overlay, 0.15, out, 0.85, 0, out)
                    cv2.polylines(out, [zpts], True, color, 1)
                cv2.polylines(out, [zpts], True, color, 1)
                # label
                lx, ly = tf.to_image(*target.definition_to_printed(zone.cx, zone.cy))
                cv2.putText(out, zone.name, (int(lx) - 10, int(ly)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA)
            elif zone.kind == "circle":
                # Approximate the definition-space circle with a polygon.
                r = zone.r
                zpts = []
                for a in range(0, 360, 15):
                    rad = np.deg2rad(a)
                    x, y = target.definition_to_printed(zone.cx + r*np.cos(rad), zone.cy + r*np.sin(rad))
                    ix, iy = tf.to_image(x, y)
                    zpts.append([int(round(ix)), int(round(iy))])
                zpts = np.array(zpts, dtype=np.int32)
                overlay = out.copy()
                cv2.fillPoly(overlay, [zpts], color)
                cv2.addWeighted(overlay, 0.15, out, 0.85, 0, out)
                cv2.polylines(out, [zpts], True, color, 1)
                lx, ly = tf.to_image(*target.definition_to_printed(zone.cx, zone.cy))
                cv2.putText(out, zone.name, (int(lx) - 10, int(ly)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA)
        return out


    def _in_target_region(self, x: float, y: float) -> bool:
        """True if the pixel is inside the locked target expanded by 1/3 width.

        Filters far-away noise while still accepting near misses.
        """
        lock = self.state.lock
        if lock is None or lock.frame is None:
            return True
        tf = lock.frame
        target = self.target()
        # The target definition's rectangle is centered on its own origin,
        # while the lock frame is centered on the scoring primary zone. Build
        # the expanded rectangle in definition coordinates, then convert it
        # into the lock frame before projecting it to the camera image.
        hw = target.spec.width / 2
        hh = target.spec.height / 2
        pad = target.spec.width / 2
        definition_corners = [
            (-hw - pad, hh + pad),
            (hw + pad, hh + pad),
            (hw + pad, -hh - pad),
            (-hw - pad, -hh - pad),
        ]
        pts = []
        for tx, ty in definition_corners:
            tx, ty = target.definition_to_printed(tx, ty)
            ix, iy = tf.to_image(tx, ty)
            pts.append((ix, iy))
        # Axis-aligned bounds of those projected corners.
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys)

    def on_frame(self, frame, timestamp: float) -> None:
        """Feed a live BGR frame. Call from the preview path."""
        self._last_frame = frame
        # Live circle follows the laser anywhere. Thresholds come from the
        # sensitivity slider so 0 is strict and 100 is permissive.
        s = max(0, min(100, getattr(self.state, "sensitivity", 40)))
        # Primary tracker: slider controls both brightness and margin.
        tracker = getattr(self, "_tracker", None)
        tracker_s = getattr(self, "_tracker_s", None)
        if tracker is None or tracker_s != s:
            tracker = LaserDetector(DetectorConfig(
                bright_threshold=int(230 - s * 0.9),   # 230 .. 140
                red_margin=30.0 - s * 0.26,            # 30 .. 4
                min_area=1,
                max_area=4000,
                dilate_px=3,
                gap_frames=1,
            ))
            self._tracker = tracker
            self._tracker_s = s
        blobs = tracker.find_blobs(frame, timestamp)
        # Fallback: a very bright spot with a low red margin. Catches the
        # laser on a light wall where the camera washes the color toward white,
        # without lowering the bar for dim noise.
        if not blobs and s > 20:
            fallback = getattr(self, "_tracker_fb", None)
            fb_s = getattr(self, "_tracker_fb_s", None)
            if fallback is None or fb_s != s:
                fallback = LaserDetector(DetectorConfig(
                    bright_threshold=int(240 - s * 0.5),
                    red_margin=8.0,
                    min_area=2,
                    max_area=80,
                    dilate_px=1,
                    gap_frames=1,
                ))
                self._tracker_fb = fallback
                self._tracker_fb_s = s
            blobs = fallback.find_blobs(frame, timestamp)
        if blobs:
            # Prefer a blob inside the noise fence; ignore far noise.
            inside = [b for b in blobs if self._in_target_region(b.x, b.y)]
            best = max(inside or blobs, key=lambda b: b.area)
            if inside:
                self.last_laser_pixel = (best.x, best.y)
            else:
                self.last_laser_pixel = None
        else:
            self.last_laser_pixel = None
        if self.state.phase != TrainPhase.COLLECTING or self._detector is None:
            return
        if self.state.lock is not None:
            problem = validate_lock_scene(self.state.lock, frame)
            if problem:
                self.state.status = problem
        shot = self._detector.push(frame, timestamp)
        if shot is None:
            return
        self._record_flash(shot.t_first, shot.x, shot.y, shot.drift, shot.frames)


    def _record_miss(self, t: float, x_px: float, y_px: float) -> None:
        """Record an off-target shot as a -5 miss."""
        progress = self.state.progress
        if progress is None:
            return
        if progress.drill.limited:
            progress._fired = getattr(progress, "_fired", 0) + 1
        # A miss spends the current ordered slot.
        if progress.drill.ordered:
            progress.accept("-5")
        x_in, y_in = self.state.lock.frame.to_target(x_px, y_px)
        beep = self.state.beep_wall or t
        self.state.miss_pixels.append((x_px, y_px))
        self.state.shot_pixels.append((x_px, y_px))
        self._event_sequence += 1
        miss = TrainHit(
            zone="miss", x=x_in, y=y_in, accepted=False, reason="miss (-5)",
            time_s=t - beep, points=-5, event_id=self._event_sequence,
        )
        if self._event_diagnostics:
            _LOG.info(
                "session_event stage=classified event_id=%s kind=miss wall_time=%.6f "
                "pixel=(%.2f,%.2f) zone=%s points=%d accepted=%s reason=%s",
                miss.event_id, t, x_px, y_px, miss.zone, miss.points,
                miss.accepted, miss.reason,
            )
        self.state.hits.append(miss)
        self._miss_events.append((t, miss, (x_px, y_px)))
        self.state.last_hit_wall = time.time()
        self._emit()

    def _record_flash(
        self, t: float, x_px: float, y_px: float, drift: float, frames: int
    ) -> None:
        if self.state.lock is None or self.state.progress is None:
            return
        # Off the cardboard is a miss. Still record it.
        if not self._in_target_region(x_px, y_px):
            self._record_miss(t, x_px, y_px)
            return
        x_in, y_in = self.state.lock.frame.to_target(x_px, y_px)
        self._flashes.append((t, x_in, y_in, drift, frames))
        self._flash_pixels.append((x_px, y_px))
        self.state.last_hit_wall = time.time()
        zone, _pts = self.target().score(x_in, y_in)
        self._event_sequence += 1
        event_id = self._event_sequence
        if zone == "-5":
            self.state.miss_pixels.append((x_px, y_px))
        else:
            self.state.hit_pixels.append((x_px, y_px))
        self.state.shot_pixels.append((x_px, y_px))
        # Provisional — final accept after click fusion at end of window.
        self.state.status = (
            f"Seen {zone} ({x_in:+.1f},{y_in:+.1f}) — "
            f"{self.state.progress.status_line()}"
        )
        if self._event_diagnostics:
            _LOG.info(
                "session_event stage=classified event_id=%s kind=flash wall_time=%.6f "
                "pixel=(%.2f,%.2f) target=(%.4f,%.4f) zone=%s",
                event_id, t, x_px, y_px, x_in, y_in, zone,
            )
        self._flash_event_ids.append(event_id)
        self._emit()

    def _finish_collect(self) -> None:
        if self._timer_thread is not None and self._timer_thread.is_alive():
            self._timer_thread.join(timeout=2.0)
        if self._detector is not None:
            final = self._detector.flush()
            if final is not None:
                self._record_flash(
                    final.t_first, final.x, final.y, final.drift, final.frames
                )
            self._detector = None

        clicks_wall: list[float] = []
        rep = self._timed_rep
        if rep is not None and rep.beep_sample is not None and self._beep_wall is not None:
            for click in rep.clicks:
                clicks_wall.append(
                    self._beep_wall + (click.sample - rep.beep_sample) / rep.rate
                )

        assert self.state.drill is not None
        progress = DrillProgress(self.state.drill)
        flash_events = sorted(
            zip(self._flashes, self._flash_pixels, self._flash_event_ids),
            key=lambda event: event[0][0],
        )
        hits_with_pixels: list[tuple[float, TrainHit, tuple[float, float]]] = []
        # Prefer a matched click when one is present, but accept the laser flash
        # alone. SIRT strings can be faster than the microphone can resolve, and
        # the detector was originally tuned for real pistols that cannot fire
        # again until the slide cycles.
        # TODO: make laser-only vs required-click fusion a per-trainer option.
        # Rapid trainers (SIRT) want laser-only; real laser cartridges should keep
        # click fusion as confirmation.
        pairs = pair_events(
            [flash for flash, _pixel, _event_id in flash_events], clicks_wall, window=0.25
        )
        # pair_events returns one pair per flash in timestamp order, followed by
        # unmatched click-only pairs. Keep the parallel pixel association with
        # each flash rather than indexing into the chronological marker list.
        flash_pairs = [pair for pair in pairs if pair[0] is not None]
        for ((t, x_in, y_in, _d, _f), pixel, event_id), (_flash, _click) in zip(
            flash_events, flash_pairs
        ):
            zone, pts = self.target().score(x_in, y_in)
            # Map artwork zone names to the names the drill expects.
            # Body zones (-0/-1/-3) all satisfy a body requirement ("-0").
            # Head circle/box satisfies "head"; head-1 satisfies "head-1".
            drill_zone = zone
            low = zone.lower()
            if low.startswith("body") or low in ("-0", "-1", "-3"):
                drill_zone = "-0"
            elif low in ("head-0", "head-box", "head", "a-head"):
                drill_zone = "head"
            elif low == "head-1":
                drill_zone = "head-1"
            beep = self.state.beep_wall or t
            self._last_shot_wall = t
            hits_with_pixels.append(
                (
                    t,
                    TrainHit(
                        zone=zone, x=x_in, y=y_in, accepted=False, reason="pending finalization",
                        time_s=t - beep, points=pts, event_id=event_id,
                    ),
                    pixel,
                )
            )

        # Fence-rejected flashes were already recorded as -5 TrainHit values.
        # Merge those with finalized scored flashes in event-time order so the
        # result rows and their pixel markers remain one-to-one.
        ordered_events = sorted(
            [
                *self._miss_events,
                *hits_with_pixels,
            ],
            key=lambda event: event[0],
        )
        # Rebuild drill progression from the same chronological stream that
        # supplies finalized rows and markers. Misses are retained events too:
        # ordered drills must spend their slots before later classified hits.
        for _event_time, hit, _pixel in ordered_events:
            if hit.zone in ("miss", "-5"):
                if progress.drill.ordered:
                    progress.accept("-5")
                elif progress.drill.limited:
                    progress._fired = getattr(progress, "_fired", 0) + 1
                hit.accepted = False
                hit.reason = "miss (-5)"
                hit.points = -5
                if self._event_diagnostics:
                    _LOG.info(
                        "session_event stage=finalized event_id=%s zone=%s points=%d "
                        "accepted=%s reason=%s pixel=(%.2f,%.2f)",
                        hit.event_id, hit.zone, hit.points, hit.accepted, hit.reason,
                        _pixel[0], _pixel[1],
                    )
                continue
            drill_zone = hit.zone
            low = hit.zone.lower()
            if low.startswith("body") or low in ("-0", "-1", "-3"):
                drill_zone = "-0"
            elif low in ("head-0", "head-box", "head", "a-head"):
                drill_zone = "head"
            elif low == "head-1":
                drill_zone = "head-1"
            ok, reason = progress.accept(drill_zone)
            hit.accepted = ok
            hit.reason = reason if ok else "miss (-5): " + reason
            if not ok:
                hit.points = -5
            if self._event_diagnostics:
                _LOG.info(
                    "session_event stage=finalized event_id=%s zone=%s points=%d "
                    "accepted=%s reason=%s pixel=(%.2f,%.2f) target=(%.4f,%.4f)",
                    hit.event_id, hit.zone, hit.points, hit.accepted, hit.reason,
                    _pixel[0], _pixel[1], hit.x, hit.y,
                )
        self.state.hits = [hit for _t, hit, _pixel in ordered_events]
        self.state.shot_pixels = [pixel for _t, _hit, pixel in ordered_events]
        # A completed rep is expected to contain the drill's required number
        # of shots. If the optical detector missed flashes, preserve the
        # shortfall as explicit misses. Their order and pixels are unknown, so
        # append them after the events that were actually observed.
        missing_shots = max(0, self.state.drill.total_hits - len(ordered_events))
        last_time_s = max((hit.time_s for hit in self.state.hits), default=0.0)
        for _ in range(missing_shots):
            self._event_sequence += 1
            self.state.hits.append(TrainHit(
                zone="miss", x=0.0, y=0.0, accepted=False,
                reason="undetected expected shot; order unknown (-5)",
                time_s=last_time_s, points=-5, event_id=self._event_sequence,
            ))
        self.state.progress = progress
        self.state.phase = TrainPhase.DONE
        self._save_run()
        accepted = sum(1 for h in self.state.hits if h.accepted)
        elapsed = ""
        if self.state.beep_wall is not None and self.state.last_hit_wall is not None:
            dt = self.state.last_hit_wall - self.state.beep_wall
            elapsed = f"  {dt:.2f}s beep→last"
        self.state.status = (
            f"Done — {accepted}/{self.state.drill.total_hits} counted. "
            f"{progress.status_line()}{elapsed}"
        )
        if self.state.drill.repeat:
            self.state.status += "  Press Start to repeat."
            self.state.phase = TrainPhase.READY
        self._apply_pending_target_cache()
        self._emit()



WARMUP = "2 body, 1 head, reload, 2 body, 1 head"

def drills_path(root=None):
    from pathlib import Path
    return (root if root is not None else Path.home() / ".dryfire") / "drills.json"

def load_drills(root=None):
    """Built-in drills plus any the user saved."""
    import json
    from pathlib import Path
    builtins = [
        {"name": "Warmup", "text": WARMUP, "ordered": False, "note": "4 body + 2 head, any order"},
        {"name": "Mozambique", "text": "2 body + 1 head", "ordered": True, "note": "2 body then 1 head"},
        {"name": "5x5 String 1", "text": "5 body", "ordered": False, "note": "both hands, body center"},
        {"name": "5x5 String 2", "text": "5 body", "ordered": False, "note": "dominant hand only"},
        {"name": "5x5 String 3", "text": "5 body, reload, 5 body", "ordered": False, "note": "slide-lock reload"},
        {"name": "5x5 String 4", "text": "4 body + 1 head", "ordered": True, "note": "4 body then 1 head"},
    ]
    path = drills_path(root)
    if not path.exists():
        return builtins
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(saved, list):
            return saved
    except (json.JSONDecodeError, OSError):
        pass
    return builtins

def save_drills(drills, root=None):
    import json
    path = drills_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(drills, indent=2), encoding="utf-8")

def timing_path(root=None):
    from pathlib import Path
    return (root if root is not None else Path.home() / ".dryfire") / "timing.json"

def load_timing(root=None):
    import json
    path = timing_path(root)
    defaults = {"start_min": 3.0, "start_max": 6.0, "after_last": 5.0}
    if not path.exists():
        return defaults
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {**defaults, **{k: float(data[k]) for k in defaults if k in data}}
    except (json.JSONDecodeError, OSError, ValueError, TypeError):
        return defaults

def save_timing(values, root=None):
    import json
    path = timing_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values), encoding="utf-8")


def build_train_panel(parent):
    """Side-panel Train controls. Returns (widget, binder)."""
    from PySide6.QtCore import QTimer, Qt as _Qt
    from PySide6.QtWidgets import (
        QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
        QVBoxLayout, QWidget, QSlider, QComboBox, QToolButton,
        QMenu, QWidgetAction, QTableWidget, QTableWidgetItem,
        QHeaderView, QGroupBox,
    )
    from .simple_drill import IDPA_5X5, MOZAMBIQUE


    panel = QWidget(parent)
    panel.setMaximumWidth(340)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(6, 6, 6, 6)
    layout.setSpacing(6)

    phase = QLabel("Ready", panel)
    phase.setObjectName("simpleTrainPhase")
    phase.setStyleSheet("font-size: 16px; font-weight: 600;")
    clock = QLabel("", panel)
    clock.setObjectName("simpleTrainClock")
    head = QHBoxLayout()
    head.addWidget(phase)
    head.addStretch(1)
    head.addWidget(clock)
    layout.addLayout(head)

    status = QLabel("Start camera, lock the head box, then Start.", panel)
    status.setWordWrap(True)
    status.setObjectName("simpleTrainStatus")
    layout.addWidget(status)

    # Target
    target_pick = QComboBox(panel)
    target_pick.addItem("IDPA", "idpa")
    target_pick.addItem("USPSA", "uspsa")
    target_pick.setObjectName("simpleTrainTarget")
    layout.addWidget(target_pick)

    # Stage
    stage = QComboBox(panel)
    stage.setObjectName("trainStage")
    for d in load_drills():
        stage.addItem(d.get("name", "Drill"), d)
    layout.addWidget(stage)

    drill_edit = QLineEdit(panel)
    drill_edit.setReadOnly(True)
    first = load_drills()
    drill_edit.setText(first[0]["text"] if first else WARMUP)
    drill_edit.setObjectName("simpleTrainDrill")
    layout.addWidget(drill_edit)

    ordered = QCheckBox("Require order", panel)
    limited = QCheckBox("Limited", panel)
    limited.setChecked(True)
    row = QHBoxLayout()
    row.addWidget(ordered)
    row.addWidget(limited)
    layout.addLayout(row)

    note = QLabel("body = -0/-1/-3 · head = head box · off target = -5", panel)
    note.setWordWrap(True)
    note.setObjectName("simpleTrainNote")
    layout.addWidget(note)

    # Buttons
    start_cam = QPushButton("Start camera", panel)
    lock_btn = QPushButton("Lock target", panel)
    lock_btn.setObjectName("simpleTrainLock")
    start_drill = QPushButton("Start", panel)
    start_drill.setDefault(True)
    cancel_btn = QPushButton("Cancel lock", panel)
    cancel_btn.setEnabled(False)
    clear_hits = QPushButton("Clear", panel)
    layout.addWidget(start_cam)
    lock_row = QHBoxLayout()
    lock_row.addWidget(lock_btn)
    lock_row.addWidget(cancel_btn)
    layout.addLayout(lock_row)
    layout.addWidget(start_drill)
    layout.addWidget(clear_hits)

    # View group
    view = QGroupBox("View", panel)
    view_lay = QVBoxLayout(view)
    show_overlay = QCheckBox("Show overlay", view)
    show_overlay.setObjectName("simpleTrainShowOverlay")
    show_hits = QCheckBox("Show hits", view)
    show_hits.setChecked(True)
    show_misses = QCheckBox("Show misses", view)
    show_misses.setChecked(True)
    view_lay.addWidget(show_overlay)
    view_lay.addWidget(show_hits)
    view_lay.addWidget(show_misses)
    sens_row = QHBoxLayout()
    sens_row.addWidget(QLabel("Sensitivity", view))
    sens = QSlider(_Qt.Horizontal, view)
    sens.setRange(0, 100)
    sens.setValue(40)
    sens_val = QLabel("40", view)
    sens_row.addWidget(sens)
    sens_row.addWidget(sens_val)
    view_lay.addLayout(sens_row)
    layout.addWidget(view)

    # Results table
    table = QTableWidget(0, 4, panel)
    table.setHorizontalHeaderLabels(["Zone", "Score", "Time", "XY"])
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
    table.setObjectName("simpleTrainTable")
    layout.addWidget(table, 1)

    def binder(window) -> SimpleTrainController:
        PHASE_LABEL = {
            TrainPhase.NEED_CAMERA: "Camera",
            TrainPhase.NEED_LOCK: "Lock",
            TrainPhase.LOCKING: "Locking",
            TrainPhase.READY: "Ready",
            TrainPhase.DELAYING: "Waiting",
            TrainPhase.COLLECTING: "Go",
            TrainPhase.DONE: "Done",
        }

        def _refresh(s: SimpleTrainState) -> None:
            phase.setText(PHASE_LABEL.get(s.phase, s.phase.value))
            status.setText(s.status)
            locking = s.phase == TrainPhase.LOCKING
            cancel_btn.setEnabled(locking)
            lock_btn.setText("Re-lock" if s.lock and not locking else "Lock target")
            lock_btn.setEnabled(s.phase not in (TrainPhase.DELAYING, TrainPhase.COLLECTING))
            start_drill.setEnabled(
                s.phase in (TrainPhase.READY, TrainPhase.DONE)
                and s.lock is not None and not s.lock_problems
            )
            if s.beep_wall is not None and s.last_hit_wall is not None:
                clock.setText(f"{s.last_hit_wall - s.beep_wall:.2f}s")
            elif s.beep_wall is not None and s.phase == TrainPhase.COLLECTING:
                clock.setText(f"{time.time() - s.beep_wall:.2f}s")
            else:
                clock.setText("")
            # Running score while collecting.
            if s.phase == TrainPhase.COLLECTING and s.hits:
                pts = sum(h.points for h in s.hits)
                status.setText(f"{s.status}  ·  {pts}")
            table.setVisible(bool(s.hits))
            if not s.hits and s.phase in (TrainPhase.NEED_CAMERA, TrainPhase.NEED_LOCK):
                status.setText("Start camera, lock the head box, press Start.")
            table.setColumnCount(4)
            table.setHorizontalHeaderLabels(["Zone", "Score", "Draw", "Time"])
            table.verticalHeader().setVisible(False)
            reloads = getattr(s, "reload_after", []) or []
            extra = 1 if s.hits else 0
            table.setRowCount(len(s.hits) + extra + len(reloads))
            total_pts = 0
            total_time = 0.0
            draw = s.hits[0].time_s if s.hits else 0.0
            row = 0
            for i, h in enumerate(s.hits):
                table.setItem(row, 0, QTableWidgetItem(h.zone))
                table.setItem(row, 1, QTableWidgetItem(str(h.points)))
                table.setItem(row, 2, QTableWidgetItem(f"{draw:.2f}" if i == 0 else ""))
                table.setItem(row, 3, QTableWidgetItem(f"{h.time_s:.2f}"))
                total_pts += h.points
                total_time = max(total_time, h.time_s)
                row += 1
                if (i + 1) in reloads and i + 1 < len(s.hits):
                    gap = s.hits[i + 1].time_s - h.time_s
                    table.setItem(row, 0, QTableWidgetItem("reload"))
                    table.setItem(row, 1, QTableWidgetItem(""))
                    table.setItem(row, 2, QTableWidgetItem(""))
                    table.setItem(row, 3, QTableWidgetItem(f"{gap:.2f}"))
                    row += 1
            if s.hits:
                combined = total_time + abs(total_pts)
                font = QTableWidgetItem().font()
                font.setBold(True)
                label = QTableWidgetItem("Total")
                label.setFont(font)
                table.setItem(row, 0, label)
                pts = QTableWidgetItem(f"{total_pts}")
                pts.setFont(font)
                pts.setTextAlignment(_Qt.AlignmentFlag.AlignCenter)
                table.setItem(row, 1, pts)
                comb = QTableWidgetItem(f"{combined:.2f}")
                comb.setFont(font)
                comb.setTextAlignment(_Qt.AlignmentFlag.AlignCenter)
                table.setItem(row, 2, comb)
                tm = QTableWidgetItem(f"{total_time:.2f}")
                tm.setFont(font)
                tm.setTextAlignment(_Qt.AlignmentFlag.AlignCenter)
                table.setItem(row, 3, tm)

        controller = SimpleTrainController(on_change=_refresh)
        window._simple_train = controller
        window._simple_train_overlay_checkbox = show_overlay
        # Overlay off once a lock exists.
        if controller.state.lock is not None:
            controller.state.show_overlay = False
            show_overlay.setChecked(False)

        def on_start_cam() -> None:
            if start_cam.text() == "Stop camera":
                if hasattr(window, "stop_preview"):
                    window.stop_preview()
                start_cam.setText("Start camera")
                return
            if hasattr(window, "start_preview"):
                window.navigate("train")
                window.start_preview()
                start_cam.setText("Stop camera")

        def on_lock() -> None:
            pan_button = getattr(window, "train_pan", None)
            if pan_button is not None:
                pan_button.setChecked(False)
            if hasattr(window, "preview"):
                window.preview.set_pan_mode(False)
                window.preview.set_calibration_cursor(True)
            controller.begin_lock()
            if hasattr(window, "navigate"):
                window.navigate("train")

        def on_start() -> None:
            err = controller.set_drill_text(drill_edit.text(), ordered=ordered.isChecked())
            if not hasattr(controller, "_timing"):
                controller._timing = {}
            controller._timing["limited"] = limited.isChecked()
            if err:
                status.setText(err)
                return
            controller.state.show_overlay = False
            show_overlay.setChecked(False)
            controller.start_drill()

        def on_stage(index: int) -> None:
            data = stage.itemData(index)
            if not data:
                return
            drill_edit.setText(data["text"])
            ordered.setChecked(bool(data.get("ordered")))
            note.setText(data.get("note", ""))

        def on_clear() -> None:
            controller.state.hit_pixels = []
            controller.state.miss_pixels = []
            controller.state.shot_pixels = []
            controller.state.hits = []
            controller.state.last_hit_wall = None
            controller._emit()

        def on_target(index: int) -> None:
            key = target_pick.itemData(index)
            if key:
                previous = controller.target_key
                controller.target_key = key
                lock_target = getattr(getattr(controller.state.lock, "frame", None), "target_key", None)
                if controller.state.lock is not None:
                    _LOG.info(
                        "Train target selected previous=%r selected=%r saved_lock_target=%r; "
                        "saved lock retained",
                        previous, key, lock_target,
                    )
                    problems = validate_lock_against_target(
                        controller.state.lock, target_key=key, target=controller.target())
                    if controller._frame_size is not None:
                        problems = validate_lock_against_camera(
                            controller.state.lock,
                            camera_name=controller._camera_name,
                            width=controller._frame_size[0], height=controller._frame_size[1],
                            camera_index=controller._camera_index,
                        ) + problems
                    controller.state.lock_problems = problems
                    if problems:
                        controller.state.phase = TrainPhase.NEED_LOCK
                        controller.state.status = problems[0] + ". Re-lock the target."
                    elif (controller.state.phase == TrainPhase.NEED_LOCK
                          and controller._frame_size is not None):
                        controller.state.phase = TrainPhase.READY
                        controller.state.status = "Camera and lock OK. Enter a drill and press Start."
                controller._log_target_compatibility("target selection")
                controller._emit()

        target_pick.currentIndexChanged.connect(on_target)
        start_cam.clicked.connect(on_start_cam)
        lock_btn.clicked.connect(on_lock)
        cancel_btn.clicked.connect(controller.cancel_lock)
        start_drill.clicked.connect(on_start)
        clear_hits.clicked.connect(on_clear)
        stage.currentIndexChanged.connect(on_stage)
        def on_overlay_toggled(checked: bool) -> None:
            controller.state.show_overlay = bool(checked)
            _LOG.info(
                "Overlay checkbox changed checked=%s phase=%s lock=%s selected_target=%r",
                checked, getattr(controller.state.phase, "value", controller.state.phase),
                controller.state.lock is not None, controller.target_key,
            )
            controller._emit()

        show_overlay.toggled.connect(on_overlay_toggled)
        show_hits.toggled.connect(lambda c: setattr(controller.state, "show_hits", bool(c)) or controller._emit())
        show_misses.toggled.connect(lambda c: setattr(controller.state, "show_misses", bool(c)) or controller._emit())
        sens.valueChanged.connect(lambda v: (
            setattr(controller.state, "sensitivity", int(v)),
            sens_val.setText(str(v)),
            setattr(controller, "_detector", None),
            setattr(controller, "_tracker", None),
            setattr(controller, "_tracker_fb", None),
        ))

        timer = QTimer(panel)
        timer.setInterval(100)
        timer.timeout.connect(lambda: controller.tick())
        timer.start()
        window._simple_train_timer = timer
        _refresh(controller.state)
        return controller

    return panel, binder
