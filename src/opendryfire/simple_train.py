"""Simple Train page: camera → lock target → drill → start.

This is the intentional first-run path. Advanced Home/Play/Settings stay available
but are not required to complete a string.
"""

from __future__ import annotations

import random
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
    validate_lock_scene,
)
from .targets import TARGETS, ScaledTarget

ROOT = Path.home() / ".dryfire"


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
        self._beep_wall: float | None = None
        self._timer_thread: threading.Thread | None = None
        self._timed_rep = None
        self._delay_deadline: float | None = None
        self._listen_s = 8.0
        self._collect_started: float | None = None
        self._frame_size: tuple[int, int] | None = None
        self._camera_name = ""
        self._camera_index: int | None = None
        self._backend = ""
        self._last_frame = None
        self.last_laser_pixel: tuple[float, float] | None = None
        self.try_load_lock()

    def _emit(self) -> None:
        if self.on_change is not None:
            self.on_change(self.state)

    def target(self) -> ScaledTarget:
        key = self.target_key if self.target_key in TARGETS else "idpa"
        return ScaledTarget(
            TARGETS[key],
            scale=self.scale,
            stand_distance_ft=self.stand_distance_ft,
        )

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
            self._emit()
            return
        try:
            lock = TargetLock.load(path)
        except ValueError as exc:
            self.state.lock = None
            self.state.lock_problems = [str(exc)]
            self.state.phase = TrainPhase.NEED_LOCK
            self.state.status = f"Saved lock invalid: {exc}"
            self._emit()
            return
        self.state.lock = lock
        self.state.lock_problems = []
        if self.state.phase in (TrainPhase.NEED_LOCK, TrainPhase.NEED_CAMERA, TrainPhase.READY):
            self.state.phase = TrainPhase.READY
            self.state.status = (
                f"Lock loaded ({lock.width}x{lock.height}). "
                "Enter a drill and press Start."
            )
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
        if self.state.lock is not None:
            problems = validate_lock_against_camera(
                self.state.lock,
                camera_name=self._camera_name,
                width=width,
                height=height,
                camera_index=camera_index,
            )
            self.state.lock_problems = problems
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
        self._emit()

    def begin_lock(self) -> None:
        if self._frame_size is None:
            self.state.status = "Start the camera first."
            self._emit()
            return
        # Clear any existing lock so the overlay disappears while re-locking.
        self.state.lock = None
        self.state.lock_problems = []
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
            self.state.status = (
                f"Click {self.CORNER_LABELS[n]} corner of the head box ({n + 1}/4)."
            )
            self._emit()
            return
        self._finish_lock()

    def cancel_lock(self) -> None:
        self.state.corners.clear()
        if self.state.lock is not None and not self.state.lock_problems:
            self.state.phase = TrainPhase.READY
            self.state.status = "Lock cancelled; previous lock still in use."
        else:
            self.state.phase = TrainPhase.NEED_LOCK
            self.state.status = "Lock cancelled."
        self._emit()

    def _finish_lock(self) -> None:
        assert self._frame_size is not None
        target = self.target()
        try:
            frame = calibrate_from_head_box(
                self.state.corners, target, self._frame_size, reference="head box corners"
            )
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
        self._emit()

    def set_drill_text(
        self,
        text: str,
        *,
        ordered: bool = False,
        repeat: bool = False,
        delay_min_s: float = 5.0,
        delay_max_s: float = 10.0,
    ) -> str | None:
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
        self.state.progress = DrillProgress(self.state.drill)
        self._flashes.clear()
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
            if now - self._collect_started >= self._listen_s:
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
        bright = int(245 - s * 0.7)          # 245 .. 175
        margin = 20.0 - s * 0.15             # 20 .. 5  (low enough for washed-out wall dots)
        cfg = DetectorConfig(
            bright_threshold=bright,
            red_margin=margin,
            min_area=1 if s > 60 else 2,
            max_area=cfg.max_area,
            dilate_px=cfg.dilate_px,
            gap_frames=1,
            link_radius_px=cfg.link_radius_px,
            max_pulse_s=0.25,
            refractory_s=0.03,
        )
        return LaserDetector(cfg)

    def _begin_collect(self) -> None:
        assert self.state.drill is not None
        self._listen_s = max(8.0, 2.5 * self.state.drill.total_hits)
        self._detector = self._load_detector()
        self._flashes.clear()
        self.state.hit_pixels = []
        self.state.miss_pixels = []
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
        if self.state.phase in (TrainPhase.DELAYING, TrainPhase.COLLECTING, TrainPhase.DONE):
            return frame
        if self.state.lock is None or self.state.lock.frame is None:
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
        cv2.polylines(out, [pts], True, (0, 255, 255), 3)  # cyan outer

        # Zones
        colors = {
            "head": (0, 255, 0),
            "-0": (0, 200, 0),
            "-1": (0, 165, 255),
            "-3": (0, 80, 255),
        }
        for zone in target.spec.zones:
            color = colors.get(zone.name, (200, 200, 200))
            if zone.kind == "rect":
                cx, cy = zone.cx * target.scale, zone.cy * target.scale
                w, h = zone.w * target.scale, zone.h * target.scale
                corners = [
                    (cx - w / 2, cy + h / 2),
                    (cx + w / 2, cy + h / 2),
                    (cx + w / 2, cy - h / 2),
                    (cx - w / 2, cy - h / 2),
                ]
                zpts = []
                for x, y in corners:
                    ix, iy = tf.to_image(x, y)
                    zpts.append([int(round(ix)), int(round(iy))])
                zpts = np.array(zpts, dtype=np.int32)
                overlay = out.copy()
                cv2.fillPoly(overlay, [zpts], color)
                cv2.addWeighted(overlay, 0.15, out, 0.85, 0, out)
                cv2.polylines(out, [zpts], True, color, 3)
                # label
                lx, ly = tf.to_image(cx, cy)
                cv2.putText(out, zone.name, (int(lx) - 10, int(ly)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA)
            elif zone.kind == "circle":
                cx, cy = zone.cx * target.scale, zone.cy * target.scale
                # approximate circle with polygon
                r = zone.r * target.scale
                zpts = []
                for a in range(0, 360, 15):
                    rad = np.deg2rad(a)
                    x = cx + r * np.cos(rad)
                    y = cy + r * np.sin(rad)
                    ix, iy = tf.to_image(x, y)
                    zpts.append([int(round(ix)), int(round(iy))])
                zpts = np.array(zpts, dtype=np.int32)
                overlay = out.copy()
                cv2.fillPoly(overlay, [zpts], color)
                cv2.addWeighted(overlay, 0.15, out, 0.85, 0, out)
                cv2.polylines(out, [zpts], True, color, 3)
                lx, ly = tf.to_image(cx, cy)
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
        hw = target.printed_width / 2
        hh = target.printed_height / 2
        pad = target.printed_width / 3
        # Four corners of the expanded rectangle in target inches.
        corners = [
            (-hw - pad, hh + pad),
            (hw + pad, hh + pad),
            (hw + pad, -hh - pad),
            (-hw - pad, -hh - pad),
        ]
        pts = []
        for tx, ty in corners:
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
                bright_threshold=int(245 - s * 0.7),   # 245 .. 175
                red_margin=45.0 - s * 0.3,             # 45 .. 15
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
        if not blobs:
            fallback = getattr(self, "_tracker_fb", None)
            if fallback is None:
                fallback = LaserDetector(DetectorConfig(
                    bright_threshold=230,
                    red_margin=4.0,
                    min_area=1,
                    max_area=80,
                    dilate_px=2,
                    gap_frames=1,
                ))
                self._tracker_fb = fallback
            blobs = fallback.find_blobs(frame, timestamp)
        if blobs:
            best = max(blobs, key=lambda b: b.area)
            if self._in_target_region(best.x, best.y):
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
        if shot is not None:
            self._last_scorer_t = timestamp
            self._record_flash(shot.t_first, shot.x, shot.y, shot.drift, shot.frames)
            return
        # Scorer missed it. If the live tracker sees an in-region laser and the
        # scorer has been quiet, record one miss. Long debounce avoids doubles.
        if (
            self.last_laser_pixel is not None
            and self._in_target_region(*self.last_laser_pixel)
            and timestamp - getattr(self, "_last_scorer_t", 0.0) > 0.3
            and timestamp - getattr(self, "_last_fallback_t", 0.0) > 0.35
        ):
            self._last_fallback_t = timestamp
            x, y = self.last_laser_pixel
            self._record_flash(timestamp, x, y, 0.0, 1)

    def _record_flash(
        self, t: float, x_px: float, y_px: float, drift: float, frames: int
    ) -> None:
        if self.state.lock is None or self.state.progress is None:
            return
        if not self._in_target_region(x_px, y_px):
            return
        x_in, y_in = self.state.lock.frame.to_target(x_px, y_px)
        self._flashes.append((t, x_in, y_in, drift, frames))
        self.state.last_hit_wall = time.time()
        zone, _pts = self.target().score(x_in, y_in)
        if zone == "-5":
            self.state.miss_pixels.append((x_px, y_px))
        else:
            self.state.hit_pixels.append((x_px, y_px))
        # Provisional — final accept after click fusion at end of window.
        self.state.status = (
            f"Seen {zone} ({x_in:+.1f},{y_in:+.1f}) — "
            f"{self.state.progress.status_line()}"
        )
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
        hits: list[TrainHit] = []
        # Prefer a matched click when one is present, but accept the laser flash
        # alone. SIRT strings can be faster than the microphone can resolve, and
        # the detector was originally tuned for real pistols that cannot fire
        # again until the slide cycles.
        # TODO: make laser-only vs required-click fusion a per-trainer option.
        # Rapid trainers (SIRT) want laser-only; real laser cartridges should keep
        # click fusion as confirmation.
        pairs = pair_events(self._flashes, clicks_wall, window=0.25)
        for flash, click in pairs:
            if flash is None:
                continue
            _t, x_in, y_in, _d, _f = flash
            zone, _pts = self.target().score(x_in, y_in)
            # Off-target (-5) is recorded and keeps the clock running, but
            # does not satisfy a body or head requirement.
            if zone == "-5":
                ok, reason = False, "miss (-5)"
            else:
                ok, reason = progress.accept(zone)
            hits.append(
                TrainHit(zone=zone, x=x_in, y=y_in, accepted=ok, reason=reason)
            )

        self.state.hits = hits
        self.state.progress = progress
        self.state.phase = TrainPhase.DONE
        accepted = sum(1 for h in hits if h.accepted)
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
        self._emit()


def build_train_panel(parent):
    """Build the Simple Train Qt controls. Returns (widget, binder).

    binder(main_window) connects buttons to a SimpleTrainController stored on
    the window as ``_simple_train``.
    """
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import (
        QCheckBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    panel = QWidget(parent)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)

    title = QLabel("Train — camera, lock target, shoot the drill", panel)
    title.setWordWrap(True)
    status = QLabel("Start the camera on this page (or Home), then lock the target.", panel)
    status.setObjectName("simpleTrainStatus")
    status.setWordWrap(True)

    drill_edit = QLineEdit(panel)
    drill_edit.setPlaceholderText("3 body + 1 head")
    drill_edit.setText("3 body + 1 head")
    drill_edit.setObjectName("simpleTrainDrill")

    ordered = QCheckBox("Require listed order", panel)
    repeat = QCheckBox("Repeat after each string", panel)
    show_overlay = QCheckBox("Show overlay", panel)
    show_overlay.setChecked(True)
    show_hits = QCheckBox("Show hits", panel)
    show_misses = QCheckBox("Show misses", panel)
    show_misses.setChecked(True)

    from PySide6.QtWidgets import QSlider
    from PySide6.QtCore import Qt as _Qt
    sens_row = QHBoxLayout()
    sens_label = QLabel("Sensitivity", panel)
    sens = QSlider(_Qt.Horizontal, panel)
    sens.setRange(0, 100)
    sens.setValue(40)
    sens.setObjectName("simpleTrainSensitivity")
    sens_val = QLabel("40", panel)
    sens_row.addWidget(sens_label)
    sens_row.addWidget(sens)
    sens_row.addWidget(sens_val)
    show_hits.setChecked(True)

    row = QHBoxLayout()
    start_cam = QPushButton("Start camera", panel)
    lock_btn = QPushButton("Lock target", panel)
    start_drill = QPushButton("Start", panel)
    start_drill.setDefault(True)
    cancel_btn = QPushButton("Cancel lock", panel)
    cancel_btn.setEnabled(False)
    clear_hits = QPushButton("Clear hits", panel)
    for b in (start_cam, lock_btn, start_drill, cancel_btn, clear_hits):
        row.addWidget(b)

    clock = QLabel("", panel)
    clock.setObjectName("simpleTrainClock")

    hits = QLabel("", panel)
    hits.setObjectName("simpleTrainHits")
    hits.setWordWrap(True)

    layout.addWidget(title)
    layout.addWidget(status)
    layout.addWidget(QLabel("Drill", panel))
    layout.addWidget(drill_edit)
    opts = QHBoxLayout()
    for w in (ordered, repeat, show_overlay, show_hits, show_misses):
        opts.addWidget(w)
    layout.addLayout(opts)
    layout.addLayout(sens_row)
    layout.addLayout(row)
    layout.addWidget(clock)
    layout.addWidget(hits)

    def binder(window) -> SimpleTrainController:
        def _refresh(s: SimpleTrainState) -> None:
            status.setText(s.status)
            locking = s.phase == TrainPhase.LOCKING
            cancel_btn.setEnabled(locking)
            lock_btn.setEnabled(
                s.phase not in (TrainPhase.DELAYING, TrainPhase.COLLECTING)
            )
            start_drill.setEnabled(
                s.phase in (TrainPhase.READY, TrainPhase.DONE)
                and s.lock is not None
                and not s.lock_problems
            )
            if s.beep_wall is not None and s.last_hit_wall is not None:
                clock.setText(f"Beep → last hit: {s.last_hit_wall - s.beep_wall:.2f}s")
            elif s.beep_wall is not None and s.phase == TrainPhase.COLLECTING:
                clock.setText(f"Beep → … {time.time() - s.beep_wall:.2f}s")
            else:
                clock.setText("")
            if s.hits:
                lines = [
                    f"{'OK' if h.accepted else '—'}  {h.zone:7s}  "
                    f"({h.x:+.2f}, {h.y:+.2f})  {h.reason}"
                    for h in s.hits
                ]
                hits.setText("\n".join(lines))
            elif s.phase == TrainPhase.DONE:
                hits.setText("No paired hits (need laser + click together).")
            else:
                hits.setText("")

        # Build controller only after _refresh exists — __init__ emits via try_load_lock.
        controller = SimpleTrainController(on_change=_refresh)
        window._simple_train = controller

        def on_start_cam() -> None:
            if hasattr(window, "start_preview"):
                window.navigate("train")
                window.start_preview()
            status.setText("Starting camera…")

        def on_lock() -> None:
            controller.begin_lock()
            if hasattr(window, "navigate"):
                window.navigate("train")

        def on_cancel() -> None:
            controller.cancel_lock()

        def on_start() -> None:
            err = controller.set_drill_text(
                drill_edit.text(),
                ordered=ordered.isChecked(),
                repeat=repeat.isChecked(),
            )
            if err:
                status.setText(err)
                return
            controller.start_drill()

        def on_overlay(checked: bool) -> None:
            controller.state.show_overlay = bool(checked)
            controller._emit()
            if hasattr(window, "preview") and getattr(window.preview, "update", None):
                window.preview.update()

        def on_show_hits(checked: bool) -> None:
            controller.state.show_hits = bool(checked)
            controller._emit()
            if hasattr(window, "preview") and getattr(window.preview, "update", None):
                window.preview.update()

        def on_show_misses(checked: bool) -> None:
            controller.state.show_misses = bool(checked)
            controller._emit()
            if hasattr(window, "preview") and getattr(window.preview, "update", None):
                window.preview.update()

        def on_clear_hits() -> None:
            controller.state.hit_pixels = []
            controller.state.miss_pixels = []
            controller.state.hits = []
            controller.state.last_hit_wall = None
            controller._emit()

        def on_start_hide() -> None:
            # Overlay vanishes the moment Start is clicked.
            controller.state.show_overlay = False
            show_overlay.setChecked(False)
            on_start()

        start_cam.clicked.connect(on_start_cam)
        lock_btn.clicked.connect(on_lock)
        cancel_btn.clicked.connect(on_cancel)
        start_drill.clicked.connect(on_start_hide)
        show_overlay.toggled.connect(on_overlay)
        show_hits.toggled.connect(on_show_hits)
        show_misses.toggled.connect(on_show_misses)

        def on_sens(value: int) -> None:
            controller.state.sensitivity = int(value)
            sens_val.setText(str(value))
            controller._detector = None

        sens.valueChanged.connect(on_sens)
        clear_hits.clicked.connect(on_clear_hits)

        timer = QTimer(panel)
        timer.setInterval(100)
        timer.timeout.connect(lambda: controller.tick())
        timer.start()
        window._simple_train_timer = timer

        _refresh(controller.state)
        return controller

    return panel, binder
