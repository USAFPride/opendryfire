"""Optional PySide6-Essentials desktop shell and generic webcam preview."""

from __future__ import annotations

import sys
from collections import deque
from importlib.metadata import PackageNotFoundError, version
import queue
import threading
import logging
import math
import json
import os
import platform
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QFileSystemWatcher, QPoint, QPointF, QRect, QRectF, QSize, QThread, QTimer, Qt, Slot, Signal, qVersion
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPen, QPixmap, QPolygonF

from PySide6.QtWidgets import (
    QCheckBox,
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QListWidget,
    QListWidgetItem,
    QListView,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QPlainTextEdit,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .gui_preferences import (
    GuiPreferences, backup_gui_preferences, gui_prefs_path, load_gui_preferences,
    restore_gui_preferences, save_gui_preferences,
)
from .geometry import TargetFrame, build_homography, frame_size_problem
from .detect import LaserDetector
from .session import Session, calibration_path, sessions_dir
from .storage import atomic_write_json
from . import artwork
from .artwork_editor import ArtworkEditor
from .game_editor import GameEditor
from . import game_config, generic_session
from .simple_train import build_train_panel
from .targets import TARGETS

_LOG = logging.getLogger(__name__)
_DSHOW_MJPG = "dshow_mjpg"
_QT_FFMPEG = "qt_ffmpeg"
_BACKEND_NAMES = {"MSMF", "DSHOW", "AVFOUNDATION", "V4L2", "GSTREAMER", "FFMPEG",
                  "QT FFMPEG"}
_INIT_STAGES = {"VideoCapture opening", "property configuration and frame retries",
                "identity verification"}


@dataclass(frozen=True)
class InputEvent:
    """Generic GUI input event; deliberately carries no scoring semantics."""

    kind: str
    timestamp: float
    detail: str = ""


class SessionClock:
    """General in-memory session lifecycle using a monotonic clock."""

    STATES = {"idle", "running", "paused", "finished", "cancelled"}

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self.state = "idle"
        self._started_at: float | None = None
        self._segment_started: float | None = None
        self._elapsed = 0.0
        self.event_count = 0
        self.result_summary: str | None = None

    @property
    def elapsed(self) -> float:
        if self.state == "running" and self._segment_started is not None:
            return self._elapsed + max(0.0, self._clock() - self._segment_started)
        return self._elapsed

    def start(self) -> None:
        if self.state not in {"idle", "finished", "cancelled"}:
            raise ValueError(f"cannot start session from {self.state}")
        self._elapsed = 0.0
        self.event_count = 0
        self.result_summary = None
        self._started_at = self._segment_started = self._clock()
        self.state = "running"

    def pause(self) -> None:
        if self.state != "running":
            raise ValueError(f"cannot pause session from {self.state}")
        self._elapsed = self.elapsed
        self._segment_started = None
        self.state = "paused"

    def resume(self) -> None:
        if self.state != "paused":
            raise ValueError(f"cannot resume session from {self.state}")
        self._segment_started = self._clock()
        self.state = "running"

    def finish(self) -> None:
        if self.state not in {"running", "paused"}:
            raise ValueError(f"cannot finish session from {self.state}")
        self._elapsed = self.elapsed
        self._segment_started = None
        self.state = "finished"
        self.result_summary = self.summary()

    def cancel(self) -> None:
        if self.state not in {"running", "paused"}:
            raise ValueError(f"cannot cancel session from {self.state}")
        self._elapsed = self.elapsed
        self._segment_started = None
        self.state = "cancelled"
        self.result_summary = self.summary()

    def add_event(self) -> None:
        if self.state == "running":
            self.event_count += 1

    def summary(self) -> str:
        return (f"Session {self.state} | elapsed {self.elapsed:.2f} s | "
                f"events {self.event_count}")


class InputEventSource:
    """Blocking producer interface executed and owned by InputEventWorker."""

    def initialize(self) -> None:  # pragma: no cover - interface default is passive
        pass

    def read_events(self, timeout: float) -> list[InputEvent]:  # pragma: no cover
        """Return promptly or within timeout so stop requests are observed."""
        return []

    def close(self) -> None:  # pragma: no cover - interface default is passive
        pass


class InputEventWorker(QThread):
    """Own one event source and deliver events through a bounded latest queue."""

    def __init__(self, source: InputEventSource, parent=None) -> None:
        super().__init__(parent)
        self.source = source
        self.events: queue.Queue[InputEvent] = queue.Queue(maxsize=100)
        self.error: str | None = None
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def latest_events(self, limit: int = 25) -> list[InputEvent]:
        result = []
        while len(result) < limit:
            try:
                result.append(self.events.get_nowait())
            except queue.Empty:
                break
        return result

    def run(self) -> None:
        try:
            self.source.initialize()
            while not self._stop_event.is_set():
                events = self.source.read_events(0.05)
                for event in events:
                    if self._stop_event.is_set():
                        break
                    if not isinstance(event, InputEvent) or not math.isfinite(event.timestamp):
                        raise ValueError("input event source returned an invalid event")
                    try:
                        self.events.put_nowait(event)
                    except queue.Full:
                        try:
                            self.events.get_nowait()
                        except queue.Empty:
                            pass
                        self.events.put_nowait(event)
                if not events:
                    self._stop_event.wait(0.01)
        except Exception as exc:
            self.error = f"Input event source failed ({type(exc).__name__})."
        finally:
            try:
                self.source.close()
            except Exception as exc:
                if self.error is None:
                    self.error = f"Input event source cleanup failed ({type(exc).__name__})."


class IlluminationAnalyzer:
    """Bounded grayscale brightness diagnostics, independent of laser detection."""

    def __init__(self, history_size: int = 120) -> None:
        if history_size < 1:
            raise ValueError("history_size must be positive")
        self.history: deque[tuple[float, float]] = deque(maxlen=history_size)
        self.peak_brightness: float | None = None
        self.variation: float | None = None

    def add_frame(self, frame: np.ndarray, timestamp: float) -> float:
        if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0:
            raise ValueError("frame must be a non-empty image array")
        if frame.ndim == 2:
            gray = frame
        elif frame.ndim == 3 and frame.shape[2] >= 3:
            stride = max(1, math.ceil(max(frame.shape[:2]) / 320))
            gray = cv2.cvtColor(frame[::stride, ::stride, :3], cv2.COLOR_BGR2GRAY)
        else:
            raise ValueError("frame must have grayscale or color image dimensions")
        current = float(np.mean(gray, dtype=np.float64))
        if self.history:
            self.variation = abs(current - self.history[-1][1])
        self.peak_brightness = (current if self.peak_brightness is None
                                else max(self.peak_brightness, current))
        self.history.append((float(timestamp), current))
        return current

    def reset(self) -> None:
        self.history.clear()
        self.peak_brightness = None
        self.variation = None


@dataclass
class _TimingSummary:
    count: int = 0
    total_s: float = 0.0
    maximum_s: float = 0.0
    over_50ms: int = 0

    def add(self, seconds: float) -> None:
        self.count += 1
        self.total_s += seconds
        self.maximum_s = max(self.maximum_s, seconds)
        self.over_50ms += seconds > 0.05

    def brief(self) -> str:
        if not self.count:
            return "pending"
        return f"{1000 * self.total_s / self.count:.1f}/{1000 * self.maximum_s:.1f} ms"


@dataclass
class _PreviewPhase:
    captured: int = 0
    displayed: int = 0
    replaced: int = 0
    first_capture_at: float | None = None
    last_capture_at: float | None = None
    first_display_at: float | None = None
    last_display_at: float | None = None
    arrival: _TimingSummary = field(default_factory=_TimingSummary)
    display_interval: _TimingSummary = field(default_factory=_TimingSummary)
    gui_prepare: _TimingSummary = field(default_factory=_TimingSummary)
    gui_total: _TimingSummary = field(default_factory=_TimingSummary)
    home_paint: _TimingSummary = field(default_factory=_TimingSummary)
    live_paint: _TimingSummary = field(default_factory=_TimingSummary)
    home_repaints: int = 0
    home_resizes: int = 0
    live_repaints: int = 0
    live_resizes: int = 0
    seconds: float = 0.0

    @staticmethod
    def rate(count: int, first: float | None, last: float | None) -> str:
        if count < 2 or first is None or last is None or last <= first:
            return "pending"
        return f"{(count - 1) / (last - first):.1f}"


class PreviewMetrics:
    """Opt-in, bounded aggregates; no per-frame logs or retained frame data."""

    def __init__(self, identity: str, started_at: float | None = None) -> None:
        self.identity = identity
        self.started_at = time.monotonic() if started_at is None else started_at
        self.phase_started_at = self.started_at
        self.phase = "idle"
        self.phases = {name: _PreviewPhase() for name in ("idle", "recording")}
        self.transitions: deque[str] = deque(maxlen=16)
        self._transition_lock = threading.Lock()
        self.open_attempts = 0
        self.open_successes = 0
        self.close_attempts = 0
        self.close_successes = 0
        self.failed_reads = 0
        self.delivered_size: tuple[int, int] | None = None
        self.format_verified_at_open: bool | None = None
        self.backend = "pending"

    def set_phase(self, phase: str, at: float | None = None) -> None:
        if phase == self.phase:
            return
        now = time.monotonic() if at is None else at
        self.phases[self.phase].seconds += max(0.0, now - self.phase_started_at)
        # A later visit must not include time spent in another phase.
        self.phases[phase].last_capture_at = None
        self.phases[phase].last_display_at = None
        self.phase = phase
        self.phase_started_at = now
        self.transition(f"GUI {phase}")

    def transition(self, state: str) -> None:
        with self._transition_lock:
            if not self.transitions or self.transitions[-1] != state:
                self.transitions.append(state)

    def capture(self, at: float, size: tuple[int, int]) -> None:
        phase = self.phases[self.phase]
        if phase.last_capture_at is not None:
            phase.arrival.add(max(0.0, at - phase.last_capture_at))
        phase.first_capture_at = phase.first_capture_at if phase.first_capture_at is not None else at
        phase.last_capture_at = at
        phase.captured += 1
        self.delivered_size = size

    def replace_frame(self) -> None:
        self.phases[self.phase].replaced += 1

    def display(self, at: float, prepare_s: float, total_s: float) -> None:
        phase = self.phases[self.phase]
        if phase.last_display_at is not None:
            phase.display_interval.add(max(0.0, at - phase.last_display_at))
        phase.first_display_at = phase.first_display_at if phase.first_display_at is not None else at
        phase.last_display_at = at
        phase.displayed += 1
        phase.gui_prepare.add(prepare_s)
        phase.gui_total.add(total_s)

    def repaint(self, surface: str, seconds: float = 0.0) -> None:
        phase = self.phases[self.phase]
        if surface == "home":
            phase.home_repaints += 1
            phase.home_paint.add(seconds)
        else:
            phase.live_repaints += 1
            phase.live_paint.add(seconds)

    def resize(self, surface: str) -> None:
        phase = self.phases[self.phase]
        if surface == "home":
            phase.home_resizes += 1
        else:
            phase.live_resizes += 1

    def report(self, at: float | None = None) -> str:
        now = time.monotonic() if at is None else at
        size = (f"{self.delivered_size[0]}x{self.delivered_size[1]}"
                if self.delivered_size is not None else "pending")
        lines = [
            "Opt-in preview measurements (GUI prepare excludes the Qt paint event):",
            f"Identity: {self.identity} | Delivered: {size} from frames | "
            f"Initial format check: "
            f"{'verified' if self.format_verified_at_open is True else 'unverified' if self.format_verified_at_open is False else 'unavailable'} "
            f"| Backend: {self.backend}",
            f"Camera opens {self.open_successes}/{self.open_attempts}, "
            f"closes {self.close_successes}/{self.close_attempts}; failed reads {self.failed_reads}",
        ]
        for name, label in (("idle", "Idle Home"), ("recording", "Recording")):
            p = self.phases[name]
            duration = p.seconds + (max(0.0, now - self.phase_started_at)
                                    if self.phase == name else 0.0)
            paint_rate = p.home_repaints / duration if duration > 0 else 0.0
            live_paint_rate = p.live_repaints / duration if duration > 0 else 0.0
            lines.append(
                f"{label}: captured {p.captured} ({p.rate(p.captured, p.first_capture_at, p.last_capture_at)} FPS), "
                f"displayed {p.displayed} ({p.rate(p.displayed, p.first_display_at, p.last_display_at)} FPS), "
                f"replaced {p.replaced}; arrival avg/max {p.arrival.brief()} "
                f"(>50 ms {p.arrival.over_50ms}); display interval avg/max {p.display_interval.brief()}; "
                f"GUI prepare avg/max {p.gui_prepare.brief()}, total avg/max {p.gui_total.brief()}; "
                f"home repaint/resize {p.home_repaints}/{p.home_resizes} "
                f"({paint_rate:.1f} paints/s, paint avg/max {p.home_paint.brief()}), "
                f"live repaint/resize {p.live_repaints}/{p.live_resizes} "
                f"({live_paint_rate:.1f} paints/s, paint avg/max {p.live_paint.brief()})")
        with self._transition_lock:
            transitions = tuple(self.transitions)
        lines.append("States: " + (" > ".join(transitions) if transitions else "pending"))
        return "\n".join(lines)


class _MeasuredPreviewLabel(QLabel):
    """Count actual Qt paint and resize events only when measurement is enabled."""

    def __init__(self, text: str = "", parent=None, *, surface: str) -> None:
        super().__init__(text, parent)
        self.metrics: PreviewMetrics | None = None
        self.surface = surface

    def paintEvent(self, event) -> None:  # noqa: ANN001
        started = time.perf_counter() if self.metrics is not None else 0.0
        super().paintEvent(event)
        if self.metrics is not None:
            surface = "live" if self.metrics.phase == "recording" else self.surface
            self.metrics.repaint(surface, time.perf_counter() - started)

    def resizeEvent(self, event) -> None:  # noqa: ANN001
        if self.metrics is not None:
            self.metrics.resize(self.surface)
        super().resizeEvent(event)


class CalibrationPreview(_MeasuredPreviewLabel):
    """Aspect-preserving preview that maps clicks back to source pixels."""

    point_selected = Signal(float, float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent=parent, surface="home")
        self.source_size: tuple[int, int] | None = None
        self._source_frame: np.ndarray | None = None
        self._markers: tuple[tuple[float, float], ...] = ()
        self._laser: tuple[float, float] | None = None
        self._marker_source_size: tuple[int, int] | None = None
        self.zoom = 1.0
        self.pan_center = (0.5, 0.5)
        self._pan_drag_at: QPointF | None = None
        self.pan_mode = False
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def zoom_by(self, factor: float) -> None:
        if not math.isfinite(factor) or factor <= 0:
            return
        self.zoom = max(1.0, min(8.0, self.zoom * factor))
        self._redraw()

    def pan_by(self, dx: float, dy: float) -> None:
        if not math.isfinite(dx) or not math.isfinite(dy):
            return
        self.pan_center = (max(0.0, min(1.0, self.pan_center[0] + dx)),
                           max(0.0, min(1.0, self.pan_center[1] + dy)))
        self._redraw()

    def reset_view(self) -> None:
        self.zoom = 1.0
        self.pan_center = (0.5, 0.5)
        self._redraw()

    def set_pan_mode(self, enabled: bool) -> None:
        self.pan_mode = enabled
        self._pan_drag_at = None
        self.setCursor(Qt.CursorShape.OpenHandCursor if enabled else Qt.CursorShape.ArrowCursor)

    def set_calibration_cursor(self, enabled: bool) -> None:
        if not enabled:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        cursor_pixmap = QPixmap(31, 31)
        cursor_pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(cursor_pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(255, 220, 0, 155), 2))
        painter.drawLine(15, 1, 15, 10)
        painter.drawLine(15, 20, 15, 29)
        painter.drawLine(1, 15, 10, 15)
        painter.drawLine(20, 15, 29, 15)
        painter.end()
        self.setCursor(QCursor(cursor_pixmap, 15, 15))

    def _viewport_bounds(self) -> tuple[int, int, int, int]:
        if self.source_size is None:
            return 0, 0, 0, 0
        width, height = self.source_size
        view_width = max(1, round(width / self.zoom))
        view_height = max(1, round(height / self.zoom))
        left = max(0, min(width - view_width,
                          round(self.pan_center[0] * width - view_width / 2)))
        top = max(0, min(height - view_height,
                         round(self.pan_center[1] * height - view_height / 2)))
        return left, top, view_width, view_height

    def set_frame(self, frame: np.ndarray,
                  markers: tuple[tuple[float, float], ...] | list[tuple[float, float]] = (),
                  marker_source_size: tuple[int, int] | None = None) -> None:
        """Keep the unscaled frame and redraw overlays at the current widget size."""
        self._source_frame = frame.copy()
        height, width = self._source_frame.shape[:2]
        self.source_size = (width, height)
        self._markers = tuple(markers)
        self._marker_source_size = marker_source_size or (width, height)
        self._redraw()

    def set_markers(self, markers: tuple[tuple[float, float], ...] |
                    list[tuple[float, float]],
                    source_size: tuple[int, int] | None = None) -> None:
        self._markers = tuple(markers)
        self._marker_source_size = source_size or self.source_size
        self._redraw()

    def set_laser(self, point: tuple[float, float] | None) -> None:
        self._laser = point
        self._redraw()

    def clear_feedback(self) -> None:
        self._markers = ()
        self._laser = None
        self._marker_source_size = None
        self._redraw()

    def _redraw(self) -> None:
        if self._source_frame is None or self.width() <= 0 or self.height() <= 0:
            return
        left, top, view_width, view_height = self._viewport_bounds()
        rgb = cv2.cvtColor(
            self._source_frame[top:top + view_height, left:left + view_width],
            cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        image = QImage(rgb.data, width, height, rgb.strides[0],
                       QImage.Format.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(image).scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        has_laser = getattr(self, "_laser", None) is not None
        if self._markers or has_laser:
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(255, 220, 0), 1))
            radius = max(5, round(min(pixmap.width(), pixmap.height()) * 0.012))
            marker_width, marker_height = self._marker_source_size or self.source_size
            if marker_width <= 0 or marker_height <= 0:
                painter.end()
                self.setPixmap(pixmap)
                return
            for number, (source_x, source_y) in enumerate(self._markers, 1):
                frame_x = source_x * self.source_size[0] / marker_width
                frame_y = source_y * self.source_size[1] / marker_height
                if not (left <= frame_x < left + view_width and
                        top <= frame_y < top + view_height):
                    continue
                cx = round((frame_x - left) * pixmap.width() / view_width)
                cy = round((frame_y - top) * pixmap.height() / view_height)
                painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                painter.drawText(cx + radius, cy - radius, str(number))
            # Live laser: circle only, no number, so it never shifts shot numbers.
            if getattr(self, "_laser", None) is not None:
                lx, ly = self._laser
                frame_x = lx * self.source_size[0] / marker_width
                frame_y = ly * self.source_size[1] / marker_height
                if left <= frame_x < left + view_width and top <= frame_y < top + view_height:
                    cx = round((frame_x - left) * pixmap.width() / view_width)
                    cy = round((frame_y - top) * pixmap.height() / view_height)
                    painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
            painter.end()
        self.setPixmap(pixmap)

    def resizeEvent(self, event) -> None:  # noqa: ANN001
        super().resizeEvent(event)
        self._redraw()

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        if self.pan_mode and event.button() == Qt.MouseButton.LeftButton:
            self._pan_drag_at = event.globalPosition()
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        pixmap = self.pixmap()
        if self.source_size is not None and pixmap is not None and pixmap.width() and pixmap.height():
            scale = min(self.width() / pixmap.width(), self.height() / pixmap.height())
            shown_w, shown_h = pixmap.width() * scale, pixmap.height() * scale
            left, top = (self.width() - shown_w) / 2, (self.height() - shown_h) / 2
            px = (event.position().x() - left) / scale
            py = (event.position().y() - top) / scale
            if 0 <= px < pixmap.width() and 0 <= py < pixmap.height():
                left_source, top_source, view_width, view_height = self._viewport_bounds()
                self.point_selected.emit(
                    left_source + px * view_width / pixmap.width(),
                    top_source + py * view_height / pixmap.height())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: ANN001
        if self.pan_mode and self._pan_drag_at is not None and self.source_size is not None:
            dx = event.globalPosition().x() - self._pan_drag_at.x()
            dy = event.globalPosition().y() - self._pan_drag_at.y()
            self._pan_drag_at = event.globalPosition()
            _, _, view_width, view_height = self._viewport_bounds()
            shown = self.pixmap()
            shown_width = shown.width() if shown is not None else self.width()
            shown_height = shown.height() if shown is not None else self.height()
            self.pan_by(-dx * view_width / (max(1, shown_width) * self.source_size[0]),
                        -dy * view_height / (max(1, shown_height) * self.source_size[1]))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: ANN001
        if event.button() == Qt.MouseButton.LeftButton and self.pan_mode:
            self._pan_drag_at = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: ANN001
        self.zoom_by(1.25 if event.angleDelta().y() > 0 else 0.8)
        event.accept()


class CalibrationGridPreview(QWidget):
    """Target-space grid with independently observed and mapped references."""

    point_selected = Signal(float, float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.target_frame: TargetFrame | None = None
        self.references: tuple[tuple[float, float, float, float, float, float, float], ...] = ()
        self.out_of_bounds_indices: tuple[int, ...] = ()
        self._plot_rect = QRectF()
        self._grid_bounds = (0.0, 1.0, 0.0, 1.0)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMinimumHeight(210)

    def set_verification(self, frame: TargetFrame | None,
                         references: list[tuple[float, float, float, float,
                                                float, float, float]]) -> None:
        self.target_frame = frame
        self.references = tuple(references)
        if frame is not None:
            x_min, x_max, y_min, y_max = self._bounds(frame)
            self.out_of_bounds_indices = tuple(
                index for index, point in enumerate(self.references, 1)
                if not (x_min <= point[4] <= x_max and y_min <= point[5] <= y_max)
            )
        else:
            self.out_of_bounds_indices = ()
            self._plot_rect = QRectF()
        self.update()

    @staticmethod
    def _bounds(frame: TargetFrame) -> tuple[float, float, float, float]:
        points = frame.target_points or ((0.0, 0.0), (1.0, 0.0),
                                         (1.0, 1.0), (0.0, 1.0))
        x_values, y_values = [point[0] for point in points], [point[1] for point in points]
        x_min, x_max = min(x_values), max(x_values)
        y_min, y_max = min(y_values), max(y_values)
        return ((0.0, 1.0, 0.0, 1.0) if x_max <= x_min or y_max <= y_min
                else (x_min, x_max, y_min, y_max))

    def point_for_coordinates(self, x: float, y: float) -> QPointF:
        x_min, x_max, y_min, y_max = self._grid_bounds
        return QPointF(self._plot_rect.left() + (x - x_min) * self._plot_rect.width() /
                       (x_max - x_min),
                       self._plot_rect.top() + (y_max - y) * self._plot_rect.height() /
                       (y_max - y_min))

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        if event.button() == Qt.MouseButton.LeftButton and self._plot_rect.contains(event.position()):
            x_min, x_max, y_min, y_max = self._grid_bounds
            x = x_min + ((event.position().x() - self._plot_rect.left()) /
                         self._plot_rect.width() * (x_max - x_min))
            y = y_max - ((event.position().y() - self._plot_rect.top()) /
                         self._plot_rect.height() * (y_max - y_min))
            self.point_selected.emit(float(x), float(y))
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: ANN001
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().color(self.backgroundRole()))
        frame = self.target_frame
        if frame is None:
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "Load a verified calibration to view its reference grid")
            painter.end()
            return
        x_min, x_max, y_min, y_max = self._bounds(frame)
        self._grid_bounds = (x_min, x_max, y_min, y_max)
        margin = 28.0
        scale = min((self.width() - 2 * margin) / (x_max - x_min),
                    (self.height() - 2 * margin) / (y_max - y_min))
        if scale <= 0:
            painter.end()
            return
        grid_w, grid_h = (x_max - x_min) * scale, (y_max - y_min) * scale
        left, top = (self.width() - grid_w) / 2, (self.height() - grid_h) / 2
        self._plot_rect = QRectF(left, top, grid_w, grid_h)

        def to_point(x: float, y: float) -> QPointF:
            return QPointF(left + (x - x_min) * scale,
                           top + (y_max - y) * scale)

        painter.setPen(QPen(QColor(100, 110, 120), 1))
        painter.drawRect(QRectF(left, top, grid_w, grid_h))
        for index in range(1, 5):
            x = left + grid_w * index / 5
            y = top + grid_h * index / 5
            painter.drawLine(QPointF(x, top), QPointF(x, top + grid_h))
            painter.drawLine(QPointF(left, y), QPointF(left + grid_w, y))
        for index in range(6):
            x = x_min + (x_max - x_min) * index / 5
            y = y_min + (y_max - y_min) * index / 5
            painter.drawText(QPointF(left + grid_w * index / 5 - 12, top + grid_h + 18),
                             f"{x:.2f}")
            painter.drawText(QPointF(left - 27, top + grid_h - grid_h * index / 5 + 4),
                             f"{y:.2f}")
        for index, (_pixel_x, _pixel_y, expected_x, expected_y,
                    mapped_x, mapped_y, _error) in enumerate(self.references, 1):
            expected = to_point(expected_x, expected_y)
            outside = not (x_min <= mapped_x <= x_max and y_min <= mapped_y <= y_max)
            bounded_x = min(max(mapped_x, x_min), x_max)
            bounded_y = min(max(mapped_y, y_min), y_max)
            mapped = to_point(bounded_x, bounded_y)
            painter.setPen(QPen(QColor(130, 80, 170), 1.5, Qt.PenStyle.DashLine))
            painter.drawLine(expected, mapped)
            painter.setPen(QPen(QColor(30, 175, 80), 2))
            painter.drawEllipse(expected, 5, 5)
            painter.setPen(QPen(QColor(225, 70, 55), 2))
            painter.drawLine(QPointF(mapped.x() - 5, mapped.y() - 5),
                             QPointF(mapped.x() + 5, mapped.y() + 5))
            painter.drawLine(QPointF(mapped.x() - 5, mapped.y() + 5),
                             QPointF(mapped.x() + 5, mapped.y() - 5))
            painter.drawText(QPointF(expected.x() + 6, expected.y() - 5), str(index))
            if outside:
                dx = -1.0 if mapped_x < x_min else 1.0 if mapped_x > x_max else 0.0
                dy = 1.0 if mapped_y < y_min else -1.0 if mapped_y > y_max else 0.0
                length = math.hypot(dx, dy) or 1.0
                dx, dy = dx / length, dy / length
                tip = QPointF(mapped.x() + dx * 14, mapped.y() + dy * 14)
                normal_x, normal_y = -dy * 5, dx * 5
                arrow = QPolygonF((tip,
                                   QPointF(mapped.x() + normal_x, mapped.y() + normal_y),
                                   QPointF(mapped.x() - normal_x, mapped.y() - normal_y)))
                painter.setPen(QPen(QColor(230, 145, 20), 1))
                painter.setBrush(QColor(230, 145, 20))
                painter.drawPolygon(arrow)
                painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.end()
_RECENT_LOG_TEMPLATES = {
    "preview t=%.3fs index=%s event=%s",
    "Preview worker opening camera index %s",
    "Preview camera opened: index=%s backend=%s size=%sx%s",
    "Preview camera index %s: %s",
    "Preview worker failed for camera index %s: %s",
    "Preview camera index %s released",
    "Camera discovery unavailable; use a numeric index",
    "GUI preferences ignored; inspect gui.json",
    "Could not save GUI preferences; check file permissions",
    "Starting preview timer and worker for camera index %s",
    "Stopping preview worker",
    "completion slot early return: sender is missing",
    "Preview worker finished; closing window",
    "Preview worker finished; controls restored",
}


def _safe_backend(value: object) -> str:
    """Allow only known backend labels in diagnostics."""
    name = str(value).upper()
    return name if name in _BACKEND_NAMES else "unknown"


def _safe_nonnegative_int(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 100000 else None


def _display_nonnegative_int(value: object) -> str:
    safe = _safe_nonnegative_int(value)
    return str(safe) if safe is not None else "unknown"


def _safe_capture_error(exc: Exception) -> str:
    """Do not surface driver paths, device IDs or arbitrary exception text."""
    if isinstance(exc, RuntimeError):
        message = str(exc)
        if message == "DirectShow did not negotiate MJPG; try the default backend":
            return message
    return "Camera open or capture failed; check the index, connection and permissions."


class _RecentGuiLogs(logging.Handler):
    """Bounded, in-memory GUI events; never stores frame contents."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.lines: deque[str] = deque(maxlen=80)

    def emit(self, record: logging.LogRecord) -> None:
        if not isinstance(record.msg, str) or record.msg not in _RECENT_LOG_TEMPLATES:
            return
        # Known templates use numeric or allowlisted fields. Keep an additional
        # guard against a future call passing a path as one of those fields.
        message = record.getMessage()
        if any(marker in message.lower() for marker in
               ("\\", "/", "vid_", "pid_", "serial", "device path", "stable_id")):
            message = "[diagnostic details redacted]"
        self.lines.append(f"{record.levelname}: {message[:300]}")

    def recent(self) -> list[str]:
        self.acquire()
        try:
            return list(self.lines)
        finally:
            self.release()


_RECENT_LOGS = _RecentGuiLogs()
_LOG.addHandler(_RECENT_LOGS)


def _version_text() -> str:
    try:
        app_version = version("opendryfire")
    except PackageNotFoundError:
        app_version = "unavailable"
    return (f"OpenDryFire {app_version} | Python {platform.python_version()} | "
            f"OpenCV {cv2.__version__} | Qt {qVersion()} | NumPy {np.__version__}")


class DirectShowPreviewCamera:
    """GUI-only MJPG preview; never changes shared Camera defaults."""

    def __init__(self, index: int, width: int = 1920, height: int = 1080,
                 fps: int = 30) -> None:
        if platform.system() != "Windows":
            raise RuntimeError("DirectShow preview is available only on Windows")
        self.index = index
        self.stage_timings: list[tuple[str, float]] = []
        started = time.monotonic()
        self._cap = cv2.VideoCapture(index, cv2.CAP_DSHOW, [
            cv2.CAP_PROP_FRAME_WIDTH, width,
            cv2.CAP_PROP_FRAME_HEIGHT, height,
            cv2.CAP_PROP_FPS, fps,
            cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"),
        ])
        self.stage_timings.append(("VideoCapture opening", time.monotonic() - started))
        try:
            if not self._cap.isOpened():
                raise RuntimeError(f"DirectShow could not open camera index {index}")
            fourcc = int(self._cap.get(cv2.CAP_PROP_FOURCC))
            if fourcc != cv2.VideoWriter_fourcc(*"MJPG"):
                raise RuntimeError("DirectShow did not negotiate MJPG; try the default backend")
        except Exception:
            self.release()
            raise
        self._first_read = True
        self._requested_size = (width, height)

    def read(self):
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return None
        if self._first_read:
            self._first_read = False
            if frame.shape[:2] != (self._requested_size[1], self._requested_size[0]):
                self.release()
                raise RuntimeError(
                    f"DirectShow delivered {frame.shape[1]}x{frame.shape[0]} "
                    f"instead of {self._requested_size[0]}x{self._requested_size[1]}; "
                    "try another format or the default backend"
                )
        return frame, time.monotonic()

    def release(self) -> None:
        self._cap.release()


def _thread_identity() -> str:
    return (
        f"python_thread={threading.get_ident()} native_thread={threading.get_native_id()} "
        f"qt_thread={QThread.currentThread()!r} qt_main_thread={QThread.isMainThread()}"
    )


PAGES = (
    ("Train", "Lock the target and shoot the drill."),
    ("Target Library", "Create and edit artwork presets. Calibration profiles are in Settings."),
    ("Drills", "Configure neutral arcade objectives using existing artwork."),
    ("Results", "Browse saved session records."),
    ("Settings", "Camera options, preferences and diagnostics."),
)
PAGE_IDS = {name.lower().replace(" ", "_"): index for index, (name, _) in enumerate(PAGES)}


class WebcamCaptureWorker(QThread):
    """Capture frames off-thread, retaining only the newest unread frame."""

    def __init__(self, index: int = 0, parent=None, backend: str = "default",
                 width: int = 1280, height: int = 720, fps: int = 60) -> None:
        super().__init__(parent)
        self.index = index
        self.backend = backend
        self.width, self.height, self.fps = width, height, fps
        self.delivery_status: tuple[int, int, float | None] | None = None
        self._delivery_times: deque[float] = deque(maxlen=120)
        self.frames: queue.Queue = queue.Queue(maxsize=1)
        self.error: str | None = None
        self._stop_event = threading.Event()
        self.started_at = time.monotonic()
        self._first_frame_logged = False
        self.startup_duration: float | None = None
        self.actual_backend: str | None = None
        self.read_failures_total = 0
        self.metrics: PreviewMetrics | None = None
        # Observe the actual Qt signal in the emitting thread. This slot only
        # logs; the window's separate receiver handles GUI state.
        self.finished.connect(self._log_finished_emission, Qt.ConnectionType.DirectConnection)

    @Slot()
    def _log_finished_emission(self) -> None:
        # This slot is deliberately direct-connected so it records the
        # emitting thread. During QThread teardown, querying Qt's current
        # thread wrapper here can block the worker's finished signal.
        emitter = f"python_thread={threading.get_ident()} native_thread={threading.get_native_id()}"
        _LOG.debug(
            "QThread.finished emitted worker=%#x %s pending_frames=%d error=%s stop_requested=%s",
            id(self), emitter, self.frames.qsize(), bool(self.error),
            self._stop_event.is_set(),
        )

    def _elapsed(self, event: str) -> None:
        try:
            _LOG.info("preview t=%.3fs index=%s event=%s", time.monotonic() - self.started_at,
                      self.index, event)
        except Exception:
            pass  # Diagnostics must never interrupt capture.

    def stop(self) -> None:
        self._stop_event.set()
        if self.metrics is not None:
            self.metrics.transition("worker stop requested")

    def latest_frame(self):
        try:
            return self.frames.get_nowait()
        except queue.Empty:
            return None

    def run(self) -> None:
        from .camera import Camera

        camera = None
        metrics = self.metrics
        try:
            self._elapsed("worker_run_enter")
            init_started = time.monotonic()
            _LOG.info("Preview worker opening camera index %s", self.index)
            if metrics is not None:
                metrics.open_attempts += 1
                metrics.transition("worker opening")
            if self.backend == _DSHOW_MJPG:
                camera = DirectShowPreviewCamera(self.index, self.width, self.height, self.fps)
            elif (self.width, self.height, self.fps) == (1280, 720, 60):
                camera = Camera(self.index)
            else:
                camera = Camera(self.index, width=self.width, height=self.height, fps=self.fps)
            if metrics is not None:
                metrics.open_successes += 1
                metrics.transition("worker opened")
            self._elapsed(f"camera_constructed duration={time.monotonic()-init_started:.3f}s")
            try:
                for stage, duration in camera.stage_timings:
                    label = stage if stage in _INIT_STAGES else "initialization stage"
                    self._elapsed(f"{label} duration={duration:.3f}s")
                info = camera.info
                self.actual_backend = _safe_backend(info.backend)
                if metrics is not None:
                    metrics.backend = self.actual_backend
                    verified = getattr(info, "verified", None)
                    metrics.format_verified_at_open = verified if type(verified) is bool else None
                width = int(info.width)
                height = int(info.height)
                self._elapsed(f"backend_initialized backend={self.actual_backend!r} "
                              f"size={width}x{height}")
                _LOG.info("Preview camera opened: index=%s backend=%s size=%sx%s",
                          self.index, self.actual_backend, width, height)
            except Exception as exc:
                _LOG.debug("Optional camera metadata unavailable (%s)", type(exc).__name__)
            if self.backend == _DSHOW_MJPG:
                self.actual_backend = "DSHOW"
                if metrics is not None:
                    metrics.backend = "DSHOW"
            failed_reads = 0
            while not self._stop_event.is_set():
                result = camera.read()
                if result is None:
                    failed_reads += 1
                    self.read_failures_total += 1
                    if metrics is not None:
                        metrics.failed_reads += 1
                    if failed_reads >= 30:
                        self.error = "camera returned no frames for 30 consecutive reads"
                        _LOG.error("Preview camera index %s: %s", self.index, self.error)
                        break
                    self._stop_event.wait(0.03)
                    continue
                failed_reads = 0
                frame = result[0]
                now = time.monotonic()
                if metrics is not None:
                    metrics.capture(now, (frame.shape[1], frame.shape[0]))
                self._delivery_times.append(now)
                times = self._delivery_times
                measured = ((len(times) - 1) / (times[-1] - times[0])
                            if len(times) >= 2 and times[-1] > times[0] else None)
                self.delivery_status = (frame.shape[1], frame.shape[0], measured)
                if not self._first_frame_logged:
                    self._first_frame_logged = True
                    self.startup_duration = now - self.started_at
                    self._elapsed("first_successful_frame")
                try:
                    self.frames.put_nowait(frame)
                except queue.Full:
                    try:
                        self.frames.get_nowait()
                        if metrics is not None:
                            metrics.replace_frame()
                    except queue.Empty:
                        pass
                    self.frames.put_nowait(frame)
        except Exception as exc:  # surfaced for caller diagnostics
            self.error = _safe_capture_error(exc)
            _LOG.error("Preview worker failed for camera index %s: %s",
                       self.index, self.error)
        finally:
            if camera is not None:
                if metrics is not None:
                    metrics.close_attempts += 1
                    metrics.transition("worker releasing")
                try:
                    camera.release()
                except Exception as exc:
                    if self.error is None:
                        self.error = "Camera release failed; disconnect and reconnect the camera before retrying."
                    _LOG.error("Preview camera index %s: %s", self.index, self.error)
                    _LOG.debug("Camera release exception type: %s", type(exc).__name__)
                else:
                    if metrics is not None:
                        metrics.close_successes += 1
                    _LOG.info("Preview camera index %s released", self.index)
            if metrics is not None:
                metrics.transition("worker failed" if self.error else "worker closed")
            _LOG.debug("Preview run exiting worker=%#x %s", id(self), _thread_identity())



class _TargetReplay(QWidget):
    """Draws a saved string on a target outline, shots numbered in order."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._hits: list[dict] = []
        self._target = "idpa"
        self._target_scale = 1.0
        self._preset_snapshot: dict | None = None
        self.setMinimumWidth(220)

    def set_run(self, record: dict) -> None:
        self._hits = list(record.get("hits") or [])
        self._target = record.get("target", "idpa")
        self._target_scale = record.get("target_scale", 1.0)
        self._preset_snapshot = record.get("target_preset")
        self.update()

    @staticmethod
    def _hit_source_point(preset, x: float, y: float, target_scale: float) -> tuple[float, float]:
        """Map saved primary-zone-centered inches into preset source pixels."""
        ppx = preset.horizontal.span_px / preset.horizontal.millimetres * 25.4
        ppy = preset.vertical.span_px / preset.vertical.millimetres * 25.4
        zones = [s for s in preset.geometry
                 if s.visible and s.area_name.lower() != "silhouette"]
        def area(shape):
            pts = shape.points_px
            if shape.kind == "circle" and len(pts) == 2:
                radius = math.hypot((pts[1][0] - pts[0][0]) / ppx,
                                    (pts[1][1] - pts[0][1]) / ppy)
                return math.pi * radius * radius
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            return (max(xs) - min(xs)) / ppx * (max(ys) - min(ys)) / ppy
        primary = min(zones, key=area)
        if primary.kind == "circle":
            primary_x, primary_y = primary.points_px[0]
        else:
            primary_x = sum(p[0] for p in primary.points_px) / len(primary.points_px)
            primary_y = sum(p[1] for p in primary.points_px) / len(primary.points_px)
        return (primary_x + x / target_scale * ppx,
                primary_y - y / target_scale * ppy)

    def paintEvent(self, event) -> None:  # noqa: ANN001
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        from .artwork import ArtworkPreset, load_preset
        try:
            snapshot = getattr(self, "_preset_snapshot", None)
            preset = (ArtworkPreset.from_dict(snapshot) if snapshot else
                      load_preset(self._target.upper() if self._target else "IDPA"))
            shapes = list(preset.geometry) if preset else []
        except Exception:
            shapes = []
        if not shapes:
            painter.end()
            return
        all_pts = [p for s in shapes for p in s.points_px]
        min_x, max_x = min(p[0] for p in all_pts), max(p[0] for p in all_pts)
        min_y, max_y = min(p[1] for p in all_pts), max(p[1] for p in all_pts)
        span_x, span_y = max(max_x - min_x, 1), max(max_y - min_y, 1)
        aspect = span_x / span_y
        box_h = h - 24
        box_w = box_h * aspect
        if box_w > w - 16:
            box_w, box_h = w - 16, (w - 16) / aspect
        left, top = (w - box_w) / 2, 12

        def to_box(px, py):
            return left + (px - min_x) / span_x * box_w, top + (py - min_y) / span_y * box_h

        painter.setPen(QPen(QColor(100, 160, 160), 1))
        painter.setBrush(QColor(160, 200, 200, 40))
        for s in shapes:
            pts = s.points_px
            if len(pts) < 2:
                continue
            mapped = [to_box(px, py) for px, py in pts]
            if s.kind == "circle":
                cx, cy = mapped[0]
                r = ((mapped[1][0] - cx)**2 + (mapped[1][1] - cy)**2) ** 0.5
                painter.drawEllipse(QPointF(cx, cy), r, r)
            elif s.kind == "rect":
                x1, y1, x2, y2 = mapped[0][0], mapped[0][1], mapped[1][0], mapped[1][1]
                painter.drawRect(QRectF(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)))
            elif len(mapped) >= 3:
                painter.drawPolygon([QPointF(x, y) for x, y in mapped])

        # Saved x/y are printed inches, centered on the scoring primary zone.
        # Convert through the preset's measured source-pixel rates, then use the
        # same source-pixel-to-box transform as the artwork above.
        try:
            scale = float(getattr(self, "_target_scale", 1.0) or 1.0)
            ppx = preset.horizontal.span_px / preset.horizontal.millimetres * 25.4
            ppy = preset.vertical.span_px / preset.vertical.millimetres * 25.4
        except (AttributeError, ValueError, ZeroDivisionError):
            painter.end()
            return
        painter.setPen(QPen(QColor(220, 40, 40), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for i, hit in enumerate(self._hits, 1):
            if hit.get("location_known") is False or (
                "location_known" not in hit and hit.get("zone") == "miss"
                and hit.get("x", 0.0) == 0.0 and hit.get("y", 0.0) == 0.0
            ):
                continue
            source_x, source_y = self._hit_source_point(
                preset, hit.get("x", 0.0), hit.get("y", 0.0), scale
            )
            px, py = to_box(source_x, source_y)
            painter.drawEllipse(QPointF(px, py), 6, 6)
            painter.drawText(QRectF(px + 8, py - 8, 20, 14), str(i))
        painter.end()


class MainWindow(QMainWindow):
    @staticmethod
    def _available_screen(frame: QRect, available: list[QRect]) -> QRect | None:
        if not available:
            return None
        def intersection_area(screen: QRect) -> int:
            overlap = screen.intersected(frame)
            return overlap.width() * overlap.height() if not overlap.isEmpty() else 0
        if any(intersection_area(screen) for screen in available):
            return max(available, key=intersection_area)
        center = frame.center()
        return min(available, key=lambda screen: (
            max(screen.left() - center.x(), 0, center.x() - screen.right()) ** 2
            + max(screen.top() - center.y(), 0, center.y() - screen.bottom()) ** 2))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # The native frame margins are only reliable after the window is shown.
        QTimer.singleShot(0, self._keep_window_on_screen)

    def _keep_window_on_screen(self) -> None:
        if self.isMaximized() or self.isFullScreen():
            return
        available = [screen.availableGeometry() for screen in QApplication.screens()]
        bounds = self._available_screen(self.frameGeometry(), available)
        if bounds is None:
            return
        frame = self.frameGeometry()
        excess_width = max(0, frame.width() - bounds.width())
        excess_height = max(0, frame.height() - bounds.height())
        if excess_width or excess_height:
            self.resize(max(1, self.width() - excess_width),
                        max(1, self.height() - excess_height))
            frame = self.frameGeometry()
        x = max(bounds.left(), min(frame.left(), bounds.right() - frame.width() + 1))
        y = max(bounds.top(), min(frame.top(), bounds.bottom() - frame.height() + 1))
        self.move(self.pos() + QPoint(x - frame.left(), y - frame.top()))

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("OpenDryFire")
        self.resize(900, 600)
        self._worker: WebcamCaptureWorker | None = None
        self._preview_metrics: PreviewMetrics | None = None
        self._measure_preview = os.environ.get("OPENDRYFIRE_PREVIEW_DIAGNOSTICS") == "1"
        self._closing = False
        self._preview_diagnostic_signature = None
        self._overlay_exception_signature = None
        self._preview_diagnostic_worker_id = None
        self._preview_pending_since = None
        self._preview_pending_logged = False
        self._preview_first_frame_logged = False
        root = QWidget(self)
        layout = QVBoxLayout(root)
        self.navigation = QListWidget(root)
        self.navigation.setObjectName("topNavigation")
        self.navigation.setAccessibleName("Pages")
        self.navigation.setFlow(QListView.Flow.LeftToRight)
        self.navigation.setWrapping(False)
        self.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.navigation.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.navigation.setFixedHeight(52)
        self.navigation.setStyleSheet(
            "QListWidget::item:selected { background: palette(highlight); "
            "color: palette(highlighted-text); border-radius: 4px; }")
        self.pages = QStackedWidget(root)
        self.pages.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.page_scroll_areas: dict[str, QScrollArea] = {}
        self._train_binder = None
        for title, description in PAGES:
            self.navigation.addItem(title)
            self.navigation.item(self.navigation.count() - 1).setSizeHint(QSize(118, 32))
            page = QWidget(self.pages)
            page_layout = QVBoxLayout(page)
            if title in {"Home", "Play", "Settings"}:
                scroll = QScrollArea(page)
                scroll.setWidgetResizable(True)
                scroll.setHorizontalScrollBarPolicy(
                    Qt.ScrollBarPolicy.ScrollBarAsNeeded)
                scroll.setVerticalScrollBarPolicy(
                    Qt.ScrollBarPolicy.ScrollBarAsNeeded)
                content = QWidget()
                content.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                content_layout = QVBoxLayout(content)
                if title in {"Home", "Play"}:
                    content_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
                scroll.setWidget(content)
                page_layout.addWidget(scroll)
                self.page_scroll_areas[title] = scroll
                page_layout = content_layout
            if title == "Train":
                self.home_reference = QComboBox(page)
                self.home_reference.setObjectName("homeReference")
                self.home_reference.setAccessibleName("Target selection")
                self.home_reference.currentIndexChanged.connect(self._home_reference_changed)
                self.home_reference_status = QLabel("Select a target.", page)
                self.home_reference_status.setWordWrap(True)
                target_controls = QHBoxLayout()
                target_controls.addWidget(self.home_reference, 1)
                pass  # page_layout.addLayout(target_controls)
                self.camera_choice = QComboBox(page)
                self.camera_choice.setObjectName("previewCamera")
                self.camera_choice.setAccessibleName("Camera selection")
                self.camera_choice.setSizeAdjustPolicy(
                    QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                self.camera_choice.setMinimumContentsLength(12)
                self.camera_choice.addItem("Camera — check live image", None)
                self.camera_index = QSpinBox(page)
                self.camera_index.setObjectName("previewCameraIndex")
                self.camera_index.setRange(0, 99)
                self.discovered_devices = QLabel(page)
                self.discovered_devices.setWordWrap(True)
                self.refresh_cameras_button = QPushButton("Refresh", page)
                self.refresh_cameras_button.setAccessibleName("Refresh camera devices")
                self.refresh_cameras_button.clicked.connect(self.refresh_camera_devices)
                self.camera_choice.currentIndexChanged.connect(
                    lambda: self.camera_index.setEnabled(
                        self._worker is None and self.backend_selector.currentData() != _QT_FFMPEG
                        and self.camera_choice.currentData() in (None, "missing")))
                device_controls = QVBoxLayout()
                device_select = QHBoxLayout()
                device_select.addWidget(self.camera_choice, 1)
                device_select.addWidget(self.refresh_cameras_button)
                device_actions = QHBoxLayout()
                device_actions.setSpacing(0)
                device_controls.addLayout(device_select)
                device_controls.addLayout(device_actions)
                self.capture_status = QLabel("Camera: Idle", page)
                self.capture_status.setObjectName("captureStatus")
                self.capture_status.setWordWrap(True)
                self.capture_status.setSizePolicy(
                    QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                pass  # page_layout.addWidget(self.capture_status)
                self.setup_guide = QLabel(page)
                self.setup_guide.setObjectName("setupGuide")
                self.setup_guide.setWordWrap(True)
                self.configuration_status = QLabel("Configuration: no calibration profile loaded.", page)
                self.configuration_status.setObjectName("configurationStatus")
                self.configuration_status.setWordWrap(True)
                pass  # page_layout.addWidget(self.configuration_status)
                camera_controls_position = page_layout.count()
                pass  # page_layout.addLayout(device_controls)
                format_controls = QHBoxLayout()
                self.resolution_selector = QComboBox(page)
                self.resolution_selector.setObjectName("previewResolution")
                for width, height in ((640, 480), (1280, 720), (1920, 1080)):
                    self.resolution_selector.addItem(f"{width}×{height}", (width, height))
                self.resolution_selector.setCurrentIndex(1)
                self.fps_selector = QComboBox(page)
                self.fps_selector.setObjectName("previewFps")
                for fps in (30, 60):
                    self.fps_selector.addItem(f"{fps} FPS", fps)
                self.fps_selector.setCurrentIndex(1)
                format_controls.addWidget(self.resolution_selector)
                format_controls.addWidget(self.fps_selector)
                self.delivered_format = QLabel("Delivered: waiting for frames", page)
                self.delivered_format.setObjectName("deliveredFormat")
                self.delivered_format.setWordWrap(True)
                pass  # page_layout.addWidget(self.home_reference_status)
                pass  # page_layout.addWidget(self.setup_guide)
                self.preview_interaction_status = QLabel("No preview selection active.", page)
                self.preview_interaction_status.setObjectName("previewInteractionStatus")
                self.preview_interaction_status.setWordWrap(True)
                self.cancel_preview_selection_button = QPushButton(
                    "Cancel point selection", page)
                self.cancel_preview_selection_button.setEnabled(False)
                self.cancel_preview_selection_button.hide()
                self.preview_interaction_status.hide()
                self.cancel_preview_selection_button.clicked.connect(
                    self.cancel_preview_selection)
                pass  # page_layout.addWidget(self.preview_interaction_status)
                pass  # page_layout.addWidget(self.cancel_preview_selection_button)
                self.preview_interaction_status.hide()
                self.cancel_preview_selection_button.hide()
                self.preview = CalibrationPreview(page)
                self.live_preview = self.preview  # compatibility alias; one persistent widget
                if hasattr(self, "train_zoom_in"):
                    self.train_zoom_in.clicked.connect(lambda: self.preview.zoom_by(1.25))
                    self.train_zoom_out.clicked.connect(lambda: self.preview.zoom_by(0.8))
                    self.train_zoom_reset.clicked.connect(self.preview.reset_view)
                    self.train_pan.toggled.connect(self.preview.set_pan_mode)
                self.preview.setText(description)
                self.preview.setObjectName("cameraPreview")
                self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.preview.setMinimumSize(240, 160)
                self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
                self.preview.point_selected.connect(self._calibration_point_clicked)
                self.backend_selector = QComboBox(page)
                self.backend_selector.setObjectName("previewBackend")
                self.backend_selector.setSizeAdjustPolicy(
                    QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                self.backend_selector.setMinimumContentsLength(17)
                self.backend_selector.addItem("Default (MSMF on Windows)", "default")
                if platform.system() == "Windows":
                    self.backend_selector.addItem("DirectShow (MJPEG)", _DSHOW_MJPG)
                self.backend_selector.addItem("Qt Multimedia (FFmpeg)", _QT_FFMPEG)
                # DirectShow MJPEG is cleaner for laser detection.
                if platform.system() == "Windows":
                    self.backend_selector.setCurrentIndex(
                        self.backend_selector.findData(_DSHOW_MJPG))
                self.backend_selector.currentIndexChanged.connect(self._backend_changed)
                self.start_button = QPushButton("Start preview", page)
                self.stop_button = QPushButton("Stop preview", page)
                self.stop_button.setEnabled(False)
                self.verify_preview_button = QPushButton("Confirm image and save", page)
                self.verify_preview_button.setEnabled(False)
                device_actions.addWidget(self.start_button)
                device_actions.addWidget(self.stop_button)
                self.home_preview_host = QWidget(page)
                self.home_preview_host.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
                home_preview_layout = QVBoxLayout(self.home_preview_host)
                home_preview_layout.setContentsMargins(0, 0, 0, 0)
                home_preview_layout.addWidget(self.preview)
                None and page_layout.insertWidget(camera_controls_position + 1,
                                         self.home_preview_host, 3)
                zoom_controls = QHBoxLayout()
                zoom_controls.setSpacing(0)
                self.zoom_in_button = QPushButton("Zoom +", page)
                self.zoom_out_button = QPushButton("Zoom -", page)
                self.zoom_reset_button = QPushButton("Reset", page)
                self.pan_mode_button = QPushButton("Pan", page)
                self.pan_mode_button.setCheckable(True)
                self.pan_mode_button.setAccessibleName("Pan preview with left drag")
                self.zoom_in_button.setAccessibleName("Zoom in")
                self.zoom_out_button.setAccessibleName("Zoom out")
                self.zoom_reset_button.setAccessibleName("Reset preview view")
                for control in (self.zoom_in_button, self.zoom_out_button,
                                self.pan_mode_button, self.zoom_reset_button):
                    zoom_controls.addWidget(control)
                zoom_controls.addStretch(1)
                self.zoom_in_button.clicked.connect(lambda: self.preview.zoom_by(1.25))
                self.zoom_out_button.clicked.connect(lambda: self.preview.zoom_by(0.8))
                self.zoom_reset_button.clicked.connect(self.preview.reset_view)
                self.pan_mode_button.toggled.connect(self.preview.set_pan_mode)
                pass  # zoom_controls stays off the train page
                pass  # page_layout.addWidget(self.verify_preview_button)
                self.start_button.clicked.connect(self.start_preview)
                self.stop_button.clicked.connect(self.stop_preview)
                self.verify_preview_button.clicked.connect(self.confirm_setup)
                self._preview_timer = QTimer(self)
                self._preview_timer.setInterval(33)
                self._preview_timer.timeout.connect(self._consume_frame)
            elif title == "Play":
                self.play_preview_host = QWidget(page)
                self.play_preview_host.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
                play_preview_layout = QVBoxLayout(self.play_preview_host)
                play_preview_layout.setContentsMargins(0, 0, 0, 0)
                record_controls = QHBoxLayout()
                page_layout.addLayout(record_controls)
                self.live_event_status = QLabel("Events stopped.", page)
                self.live_event_status.setWordWrap(True)
                self.live_event_count = QLabel("Event count: 0", page)
                self.session_clock_status = QLabel("Session: idle | Elapsed: 0.0 s | Events: 0", page)
                self.session_clock_status.setWordWrap(True)
                self.session_result = QLabel("No completed session.", page)
                self.session_result.setObjectName("sessionResult")
                self.session_result.setWordWrap(True)
                self.live_event_history = QPlainTextEdit(page)
                self.live_event_history.setObjectName("liveEventHistory")
                self.live_event_history.setReadOnly(True)
                event_controls = QGridLayout()
                self.live_events_start_button = QPushButton("Record", page)
                self.live_events_start_button.setAccessibleName("Start recording events")
                self.home_start_recording_button = self.live_events_start_button
                self.live_events_start_button.clicked.connect(self._start_home_recording)
                self.live_events_stop_button = QPushButton("Stop recording", page)
                self.live_events_stop_button.setEnabled(False)
                self.live_events_clear_button = QPushButton("Clear", page)
                self.live_events_clear_button.setAccessibleName("Clear event history")
                self.session_start_button = QPushButton("Start session", page)
                self.session_pause_button = QPushButton("Pause", page)
                self.session_resume_button = QPushButton("Resume", page)
                self.session_finish_button = QPushButton("Finish", page)
                self.session_cancel_button = QPushButton("Cancel", page)
                self.session_reset_button = QPushButton("Reset", page)
                self.session_copy_button = QPushButton("Copy result", page)
                self.session_copy_button.setAccessibleName("Copy session summary")
                self.session_copy_button.setEnabled(False)
                self.session_pause_button.setEnabled(False)
                self.session_resume_button.setEnabled(False)
                self.session_finish_button.setEnabled(False)
                self.session_cancel_button.setEnabled(False)
                self.session_reset_button.setEnabled(False)
                event_buttons = (
                    self.live_events_clear_button, self.session_start_button,
                    self.session_pause_button, self.session_resume_button,
                    self.session_finish_button, self.session_cancel_button,
                    self.session_reset_button, self.session_copy_button,
                )
                for index, button in enumerate(event_buttons):
                    event_controls.addWidget(button, index // 2, index % 2)
                record_controls.addWidget(self.live_events_start_button)
                record_controls.addWidget(self.live_events_stop_button)
                page_layout.addWidget(self.live_event_status)
                page_layout.addWidget(self.live_event_count)
                page_layout.addWidget(self.session_clock_status)
                page_layout.addWidget(self.session_result)
                page_layout.addWidget(self.play_preview_host, 3)
                page_layout.addLayout(event_controls)
                page_layout.addWidget(self.live_event_history, 1)
                self.live_events_stop_button.clicked.connect(self.stop_live_events)
                self.live_events_clear_button.clicked.connect(self.clear_live_events)
                self.session_start_button.clicked.connect(self.start_general_session)
                self.session_pause_button.clicked.connect(self.pause_general_session)
                self.session_resume_button.clicked.connect(self.resume_general_session)
                self.session_finish_button.clicked.connect(self.finish_general_session)
                self.session_cancel_button.clicked.connect(self.cancel_general_session)
                self.session_reset_button.clicked.connect(self.reset_general_session)
                self.session_copy_button.clicked.connect(self.copy_session_summary)
            elif title != "Train":
                label = QLabel(description, page)
                label.setObjectName("pageDescription")
                label.setWordWrap(True)
                page_layout.addWidget(label)
                if title == "Game Library":
                    self.game_editor = GameEditor(page)
                    self.game_editor.games_changed.connect(self.refresh_generic_games)
                    page_layout.addWidget(self.game_editor, 1)
                    self.generic_group = QGroupBox("Generic session lifecycle (event input pending)", page)
                    generic_layout = QGridLayout(self.generic_group)
                    self.generic_game = QComboBox(self.generic_group)
                    self.generic_start = QPushButton("Start round", self.generic_group)
                    self.generic_stop = QPushButton("Stop and save", self.generic_group)
                    self.generic_reset = QPushButton("Reset", self.generic_group)
                    self.generic_status = QLabel("No generic session active.", self.generic_group)
                    for index, control in enumerate((self.generic_game, self.generic_start,
                                                     self.generic_stop, self.generic_reset)):
                        generic_layout.addWidget(control, index // 3, index % 3)
                    generic_layout.addWidget(self.generic_status, 2, 0, 1, 3)
                    page_layout.addWidget(self.generic_group)
                    self.generic_start.clicked.connect(self.start_generic_session)
                    self.generic_stop.clicked.connect(self.stop_generic_session)
                    self.generic_reset.clicked.connect(self.reset_generic_session)
                elif title == "Target Library":
                    self.artwork_editor = ArtworkEditor(parent=page)
                    self.artwork_editor.setObjectName("artworkEditor")
                    self.artwork_editor.presets_changed.connect(self._artwork_library_changed)
                    page_layout.addWidget(self.artwork_editor, 1)
                elif title == "Settings":
                    timing = QGroupBox("Timing and scoring", page)
                    timing_layout = QGridLayout(timing)
                    self.delay_min = QDoubleSpinBox(timing)
                    self.delay_min.setRange(1.0, 30.0)
                    from .simple_train import load_timing, save_timing
                    t = load_timing()
                    self.delay_min.setValue(t["start_min"])
                    self.delay_min.setSuffix(" s")
                    self.delay_max = QDoubleSpinBox(timing)
                    self.delay_max.setRange(1.0, 30.0)
                    self.delay_max.setValue(t["start_max"])
                    self.delay_max.setSuffix(" s")
                    self.after_last = QDoubleSpinBox(timing)
                    self.after_last.setRange(1.0, 30.0)
                    self.after_last.setValue(t["after_last"])
                    self.after_last.setSuffix(" s")
                    timing_layout.addWidget(QLabel("Start min"), 0, 0)
                    timing_layout.addWidget(self.delay_min, 0, 1)
                    timing_layout.addWidget(QLabel("Start max"), 0, 2)
                    timing_layout.addWidget(self.delay_max, 0, 3)
                    timing_layout.addWidget(QLabel("After last shot"), 1, 0)
                    timing_layout.addWidget(self.after_last, 1, 1)

                    page_layout.addWidget(timing)
                    def _push_timing():
                        ctrl = getattr(self, "_simple_train", None)
                        if ctrl is not None:
                            ctrl._timing = {
                                "min": self.delay_min.value(),
                                "max": self.delay_max.value(),
                                "after": self.after_last.value(),

                            }
                    def _save_timing():
                        save_timing({
                            "start_min": self.delay_min.value(),
                            "start_max": self.delay_max.value(),
                            "after_last": self.after_last.value(),
                        })
                    for box in (self.delay_min, self.delay_max, self.after_last):
                        box.valueChanged.connect(lambda _v: _save_timing())
                    for box in (self.delay_min, self.delay_max, self.after_last):
                        box.valueChanged.connect(lambda _: _push_timing())

                    self.setup_steps = QLabel(
                        "Pick the camera and options. Lock the target on Train; no calibration save is needed.", page)
                    self.setup_steps.setWordWrap(True)
                    self.open_preview_button = QPushButton("Open Home preview", page)
                    self.open_preview_button.clicked.connect(lambda: self.navigate("train"))
                    self.calibration_profile = QComboBox(page)
                    self.calibration_profile.setEditable(True)
                    self.calibration_profile.setObjectName("calibrationProfile")
                    self.calibration_profile.addItem("default")
                    self.calibration_profile.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                    self.load_calibration_button = QPushButton("Load calibration", page)
                    self.save_calibration_button = QPushButton("Save loaded calibration", page)
                    self.save_calibration_button.setEnabled(False)
                    self.begin_calibration_button = QPushButton("Select playfield corners from preview", page)
                    self.confirm_calibration_button = QPushButton("Confirm draft", page)
                    self.cancel_calibration_button = QPushButton("Cancel draft", page)
                    self.confirm_calibration_button.setEnabled(False)
                    self.cancel_calibration_button.setEnabled(False)
                    self.calibration_status = QLabel("Calibration not loaded.", page)
                    self.calibration_detail = QPlainTextEdit(page)
                    self.calibration_detail.setReadOnly(True)
                    self.calibration_compatibility = QLabel(
                        "Calibration resolution: not verified until a camera frame is delivered.", page)
                    self.calibration_compatibility.setWordWrap(True)
                    self.verification_group = QGroupBox("Independent reference-grid verification", page)
                    verification_layout = QVBoxLayout(self.verification_group)
                    reference_controls = QGridLayout()
                    self.verification_x = QDoubleSpinBox(self.verification_group)
                    self.verification_y = QDoubleSpinBox(self.verification_group)
                    for control in (self.verification_x, self.verification_y):
                        control.setRange(-100000.0, 100000.0)
                        control.setDecimals(4)
                        control.setSingleStep(0.05)
                    self.verification_x.setPrefix("Known X: ")
                    self.verification_y.setPrefix("Known Y: ")
                    self.verify_reference_button = QPushButton(
                        "Select independent point in preview", self.verification_group)
                    self.verify_reference_button.setEnabled(False)
                    self.clear_verification_button = QPushButton(
                        "Clear Verification Results", self.verification_group)
                    self.verification_instructions = QLabel(
                        "Click the grid to choose expected X/Y, or enter them manually. "
                        "Then select a matching point in the camera preview.", self.verification_group)
                    self.verification_instructions.setWordWrap(True)
                    self.verification_units = QLabel(
                        "Coordinates use units from the loaded calibration profile.",
                        self.verification_group)
                    self.verification_pick_status = QLabel(
                        "No expected grid coordinate selected.", self.verification_group)
                    self.verification_pick_status.setWordWrap(True)
                    reference_controls.addWidget(self.verification_x, 0, 0)
                    reference_controls.addWidget(self.verification_y, 0, 1)
                    reference_controls.addWidget(self.verify_reference_button, 1, 0)
                    reference_controls.addWidget(self.clear_verification_button, 1, 1)
                    self.calibration_grid_preview = CalibrationGridPreview(self.verification_group)
                    self.calibration_grid_preview.point_selected.connect(
                        self._grid_expected_selected)
                    self.calibration_grid_preview.setSizePolicy(
                        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
                    self.calibration_grid_preview.setMinimumHeight(170)
                    self.calibration_grid_legend = QLabel(
                        '<span style="color:#1eaf50">○ Expected reference</span> &nbsp; '
                        '<span style="color:#e14637">× Mapped camera point</span> &nbsp; '
                        '<span style="color:#8250aa">Dashed connector: mapping error</span> &nbsp; '
                        '<span style="color:#e69114">Arrow: mapped point outside grid</span>',
                        self.verification_group)
                    self.calibration_grid_legend.setWordWrap(True)
                    self.verification_results = QPlainTextEdit(self.verification_group)
                    self.verification_results.setReadOnly(True)
                    self.verification_results.setMaximumHeight(80)
                    verification_layout.addLayout(reference_controls)
                    verification_layout.addWidget(self.verification_instructions)
                    verification_layout.addWidget(self.verification_units)
                    verification_layout.addWidget(self.verification_pick_status)
                    verification_layout.addWidget(self.calibration_grid_preview, 1)
                    verification_layout.addWidget(self.calibration_grid_legend)
                    verification_layout.addWidget(self.verification_results, 0)
                    self.verify_reference_button.clicked.connect(
                        self.toggle_reference_verification)
                    self.clear_verification_button.clicked.connect(self.clear_verification_results)
                    self.load_calibration_button.clicked.connect(self.load_calibration)
                    self.save_calibration_button.clicked.connect(self.save_calibration)
                    self.begin_calibration_button.clicked.connect(self.begin_calibration)
                    self.confirm_calibration_button.clicked.connect(self.confirm_calibration)
                    self.cancel_calibration_button.clicked.connect(self.cancel_calibration)
                    page_layout.addWidget(self.setup_steps)
                    page_layout.addWidget(self.open_preview_button)
                    page_layout.addWidget(self.calibration_profile)
                    page_layout.addWidget(self.load_calibration_button)
                    page_layout.addWidget(self.save_calibration_button)
                    page_layout.addWidget(self.begin_calibration_button)
                    page_layout.addWidget(self.confirm_calibration_button)
                    page_layout.addWidget(self.cancel_calibration_button)
                    page_layout.addWidget(self.calibration_status)
                    page_layout.addWidget(self.calibration_detail)
                    page_layout.addWidget(self.calibration_compatibility)
                    self.advanced_camera_group = QGroupBox("Advanced camera options", page)
                    advanced_camera_layout = QVBoxLayout(self.advanced_camera_group)
                    advanced_camera_layout.addWidget(self.backend_selector)
                    advanced_camera_layout.addWidget(self.resolution_selector)
                    advanced_camera_layout.addWidget(self.fps_selector)
                    advanced_camera_layout.addWidget(QLabel("Numeric camera index", page))
                    advanced_camera_layout.addWidget(self.camera_index)
                    page_layout.addWidget(self.advanced_camera_group)
                    self.save_preferences_button = QPushButton("Save GUI preferences", page)
                    self.restore_defaults_button = QPushButton("Restore Defaults", page)
                    self.backup_preferences_button = QPushButton("Back up saved preferences", page)
                    self.import_preferences_button = QPushButton("Restore from backup", page)
                    self.preferences_status = QLabel("GUI preferences are saved separately from CLI configuration.", page)
                    self.preferences_status.setWordWrap(True)
                    for control in (self.save_preferences_button, self.restore_defaults_button,
                                    self.backup_preferences_button, self.import_preferences_button,
                                    self.preferences_status):
                        page_layout.addWidget(control)
                    self.save_preferences_button.clicked.connect(self.save_preferences)
                    self.restore_defaults_button.clicked.connect(self.restore_defaults)
                    self.backup_preferences_button.clicked.connect(self._choose_backup_path)
                    self.import_preferences_button.clicked.connect(self._choose_import_path)
                    self.diagnostics_setup_status = QLabel(
                        "Load a calibration profile in Settings and start the Home preview. "
                        "A delivered frame must match the saved resolution before verification.", page)
                    self.diagnostics_setup_status.setWordWrap(True)
                    self.diagnostics_open_preview_button = QPushButton("Open Home preview", page)
                    self.diagnostics_open_profiles_button = QPushButton("Open calibration profiles", page)
                    self.diagnostics_open_preview_button.clicked.connect(
                        lambda: self.navigate("home"))
                    self.diagnostics_open_profiles_button.clicked.connect(
                        lambda: self.navigate("settings"))
                    page_layout.addWidget(self.diagnostics_setup_status)
                    page_layout.addWidget(self.diagnostics_open_preview_button)
                    page_layout.addWidget(self.diagnostics_open_profiles_button)
                    page_layout.addWidget(self.verification_group)
                    self.diagnostic_versions = QLabel(_version_text(), page)
                    self.diagnostic_versions.setWordWrap(True)
                    self.diagnostic_capture = QLabel("No preview session yet.", page)
                    self.diagnostic_capture.setObjectName("diagnosticCapture")
                    self.diagnostic_capture.setWordWrap(True)
                    self.diagnostic_logs = QPlainTextEdit(page)
                    self.diagnostic_logs.setObjectName("diagnosticLogs")
                    self.diagnostic_logs.setReadOnly(True)
                    self.illumination_current = QLabel("Current frame brightness: waiting for frames", page)
                    self.illumination_current.setWordWrap(True)
                    self.illumination_peak = QLabel("Peak frame brightness: —", page)
                    self.illumination_peak.setWordWrap(True)
                    self.illumination_variation = QLabel("Frame-to-frame brightness variation: —", page)
                    self.illumination_variation.setWordWrap(True)
                    self.illumination_history = QProgressBar(page)
                    self.illumination_history.setRange(0, 255)
                    self.illumination_history.setFormat("Brightness history (newest): waiting")
                    self.illumination_timestamps = QLabel("Capture timestamps: —", page)
                    self.illumination_timestamps.setWordWrap(True)
                    page_layout.addWidget(self.diagnostic_versions)
                    page_layout.addWidget(self.delivered_format)
                    page_layout.addWidget(self.diagnostic_capture)
                    page_layout.addWidget(self.discovered_devices)
                    page_layout.addWidget(self.illumination_current)
                    page_layout.addWidget(self.illumination_peak)
                    page_layout.addWidget(self.illumination_variation)
                    page_layout.addWidget(self.illumination_history)
                    page_layout.addWidget(self.illumination_timestamps)
                    page_layout.addWidget(self.diagnostic_logs, 1)
                    for _w in (
                        getattr(self, "calibration_profile", None),
                        getattr(self, "load_calibration_button", None),
                        getattr(self, "save_calibration_button", None),
                        getattr(self, "begin_calibration_button", None),
                        getattr(self, "confirm_calibration_button", None),
                        getattr(self, "cancel_calibration_button", None),
                        getattr(self, "calibration_status", None),
                        getattr(self, "calibration_detail", None),
                        getattr(self, "calibration_compatibility", None),
                    ):
                        if _w is not None:
                            _w.hide()

                    for _name in (
                        "open_preview_button", "diagnostics_open_preview_button",
                        "calibration_profile", "load_calibration_button",
                        "save_calibration_button", "begin_calibration_button",
                        "confirm_calibration_button", "cancel_calibration_button",
                        "calibration_status", "calibration_detail",
                        "calibration_compatibility", "verification_group",
                        "backup_preferences_button", "import_preferences_button",
                        "diagnostics_open_preview_button", "diagnostics_open_profiles_button",
                        "illumination_timestamps",
                    ):
                        _w = getattr(self, _name, None)
                        if _w is not None:
                            _w.hide()
                elif title == "Drills":
                    from .simple_train import load_drills, save_drills
                    drills_layout = page_layout
                    self.drills_table = QTableWidget(0, 4, page)
                    self.drills_table.setHorizontalHeaderLabels(["Name", "Instructions", "Order", "Note"])
                    self.drills_table.horizontalHeader().setStretchLastSection(True)
                    self.drills_table.horizontalHeader().setSectionResizeMode(1, self.drills_table.horizontalHeader().ResizeMode.Stretch)
                    self.drills_table.verticalHeader().hide()
                    self.drills_table.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked | QTableWidget.EditTrigger.EditKeyPressed)
                    drills_layout.addWidget(self.drills_table, 1)
                    def _refresh_drills():
                        drills = load_drills()
                        self.drills_table.setRowCount(len(drills))
                        for i, d in enumerate(drills):
                            self.drills_table.setItem(i, 0, QTableWidgetItem(d.get("name", "")))
                            self.drills_table.setItem(i, 1, QTableWidgetItem(d.get("text", "")))
                            self.drills_table.setItem(i, 2, QTableWidgetItem("yes" if d.get("ordered") else ""))
                            self.drills_table.setItem(i, 3, QTableWidgetItem(d.get("note", "")))
                    _refresh_drills()
                    row = QHBoxLayout()
                    help_btn = QPushButton("Help", page)
                    def _show_help():
                        from PySide6.QtWidgets import QMessageBox
                        QMessageBox.information(page, "Drill instructions",
                            "General zones:\n"
                            "  3 head + 3 body\n"
                            "  5 body\n"
                            "  2 body + 1 head\n"
                            "  5 body, reload, 5 body\n\n"
                            "body = any body zone. head = any head zone.\n\n"
                            "Specific areas only:\n"
                            "  3 body-0   (only the -0 circle)\n"
                            "  3 body-1   (only the -1 region)\n"
                            "  3 body-3   (only the outer -3)\n"
                            "  3 head-0   (only the head -0 circle)\n"
                            "  3 head-box (only the head box)\n"
                            "  3 head-0 + 3 body-0\n\n"
                            "Order = yes if sequence matters.\n"
                            "A hit outside the named zone scores -5.")
                    help_btn.clicked.connect(_show_help)
                    new_btn = QPushButton("New", page)
                    copy_btn = QPushButton("Copy", page)
                    save_btn = QPushButton("Save", page)
                    del_btn = QPushButton("Delete", page)
                    def _new():
                        drills = load_drills()
                        drills.append({"name": "New drill", "text": "3 body", "ordered": False, "note": ""})
                        save_drills(drills)
                        _refresh_drills()
                    def _copy():
                        r = self.drills_table.currentRow()
                        if r < 0:
                            return
                        drills = load_drills()
                        if 0 <= r < len(drills):
                            c = dict(drills[r])
                            c["name"] = c.get("name", "Drill") + " copy"
                            drills.append(c)
                            save_drills(drills)
                            _refresh_drills()
                    def _save():
                        from .simple_train import load_drills
                        drills = []
                        for i in range(self.drills_table.rowCount()):
                            drills.append({
                                "name": self.drills_table.item(i, 0).text() if self.drills_table.item(i, 0) else "",
                                "text": self.drills_table.item(i, 1).text() if self.drills_table.item(i, 1) else "",
                                "ordered": (self.drills_table.item(i, 2).text().lower() == "yes") if self.drills_table.item(i, 2) else False,
                                "note": self.drills_table.item(i, 3).text() if self.drills_table.item(i, 3) else "",
                            })
                        save_drills(drills)
                        stage = self.findChild(QComboBox, "trainStage")
                        if stage is not None:
                            stage.clear()
                            for d in load_drills():
                                stage.addItem(d.get("name", "Drill"), d)
                    def _delete():
                        r = self.drills_table.currentRow()
                        if r < 0:
                            return
                        drills = load_drills()
                        if 0 <= r < len(drills):
                            del drills[r]
                            save_drills(drills)
                            _refresh_drills()
                    new_btn.clicked.connect(_new)
                    copy_btn.clicked.connect(_copy)
                    save_btn.clicked.connect(_save)
                    del_btn.clicked.connect(_delete)
                    row.addWidget(help_btn)
                    row.addWidget(new_btn)
                    row.addWidget(copy_btn)
                    row.addWidget(save_btn)
                    row.addWidget(del_btn)
                    drills_layout.addLayout(row)
                elif title == "Results":
                    self.results_tabs = QTabWidget(page)
                    page_layout.addWidget(self.results_tabs, 1)
                    self.generic_results_group = QWidget(self.results_tabs)
                    generic_results_layout = QVBoxLayout(self.generic_results_group)
                    results_splitter = QSplitter(Qt.Orientation.Horizontal, self.generic_results_group)
                    history_panel = QWidget(results_splitter)
                    history_layout = QVBoxLayout(history_panel)
                    history_layout.addWidget(QLabel("Session history", history_panel))
                    self.generic_results = QListWidget(history_panel)
                    self.generic_results.setObjectName("genericResults")
                    history_layout.addWidget(self.generic_results, 1)
                    results_splitter.addWidget(history_panel)
                    detail_panel = QWidget(results_splitter)
                    detail_layout = QVBoxLayout(detail_panel)
                    detail_layout.addWidget(QLabel("Selected session", detail_panel))
                    self.generic_result_detail = QLabel("Select a generic session.", detail_panel)
                    self.generic_result_detail.setWordWrap(True)
                    detail_layout.addWidget(self.generic_result_detail)
                    detail_layout.addWidget(QLabel("Rounds", detail_panel))
                    self.generic_rounds = QTableWidget(0, 3, detail_panel)
                    self.generic_rounds.setObjectName("genericRoundDetails")
                    self.generic_rounds.setHorizontalHeaderLabels(("Round", "Elapsed", "Events"))
                    self.generic_rounds.verticalHeader().hide()
                    self.generic_rounds.horizontalHeader().setSectionResizeMode(
                        QHeaderView.ResizeMode.Stretch)
                    self.generic_rounds.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
                    detail_layout.addWidget(self.generic_rounds, 1)
                    results_splitter.addWidget(detail_panel)
                    results_splitter.setStretchFactor(0, 2)
                    results_splitter.setStretchFactor(1, 3)
                    generic_results_layout.addWidget(results_splitter, 1)
                    generic_actions = QHBoxLayout()
                    self.generic_result_refresh = QPushButton("Refresh generic results", self.generic_results_group)
                    self.generic_result_delete = QPushButton("Delete selected", self.generic_results_group)
                    self.generic_result_export = QPushButton("Export CSV", self.generic_results_group)
                    for control in (self.generic_result_refresh, self.generic_result_delete,
                                    self.generic_result_export):
                        generic_actions.addWidget(control)
                    generic_results_layout.addLayout(generic_actions)
                    pass  # generic sessions removed
                    self.generic_results.currentItemChanged.connect(self.open_generic_result)
                    self.generic_result_refresh.clicked.connect(self.refresh_generic_results)
                    self.generic_result_delete.clicked.connect(self.delete_generic_result)
                    self.generic_result_export.clicked.connect(self.export_generic_results)
                    training_page = QWidget(self.results_tabs)
                    training_layout = QVBoxLayout(training_page)
                    self.session_list = QListWidget(training_page)
                    self.session_list.setObjectName("sessionList")
                    self.session_detail = QPlainTextEdit(training_page)
                    self.session_detail.setObjectName("sessionDetail")
                    self.session_detail.setReadOnly(True)
                    self.session_status = QLabel("No sessions loaded.", training_page)
                    session_controls = QGridLayout()
                    self.refresh_sessions_button = QPushButton("Refresh", training_page)
                    self.open_session_button = QPushButton("Open selected session", training_page)
                    self.cancel_session_view_button = QPushButton("Cancel selection", training_page)
                    self.session_report = QPlainTextEdit(training_page)
                    self.session_report.setReadOnly(True)
                    session_controls.addWidget(self.refresh_sessions_button, 0, 0)
                    session_controls.addWidget(self.open_session_button, 0, 1)
                    session_controls.addWidget(self.cancel_session_view_button, 1, 0, 1, 2)
                    training_layout.addWidget(self.session_status)
                    training_layout.addWidget(self.session_list, 1)
                    training_layout.addLayout(session_controls)
                    training_layout.addWidget(self.session_detail, 2)
                    training_layout.addWidget(self.session_report, 1)
                    pass  # training sessions removed
                    runs_page = QWidget(self.results_tabs)
                    runs_layout = QVBoxLayout(runs_page)
                    self.train_runs_table = QTableWidget(0, 6, runs_page)
                    self.train_runs_table.setHorizontalHeaderLabels(
                        ["When", "Drill", "Draw", "Time", "Points", "Combined"])
                    self.train_runs_table.verticalHeader().hide()
                    self.train_runs_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
                    delete_run = QPushButton("Delete selected", runs_page)
                    def _delete_selected():
                        from pathlib import Path
                        rows = sorted({i.row() for i in self.train_runs_table.selectedIndexes()}, reverse=True)
                        if not rows:
                            return
                        path = Path.home() / ".dryfire" / "results.jsonl"
                        if not path.exists():
                            return
                        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
                        for row in rows:
                            idx = len(lines) - 1 - row
                            if 0 <= idx < len(lines):
                                del lines[idx]
                        path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
                        self.refresh_train_runs()
                        if hasattr(self, "train_replay"):
                            self.train_replay.set_run({})
                    delete_run.clicked.connect(_delete_selected)
                    runs_layout.addWidget(delete_run)
                    self.train_runs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
                    self.train_runs_table.horizontalHeader().setSectionResizeMode(
                        QHeaderView.ResizeMode.Stretch)
                    runs_refresh = QPushButton("Refresh", runs_page)
                    runs_refresh.clicked.connect(self.refresh_train_runs)
                    split = QSplitter(Qt.Orientation.Horizontal, runs_page)
                    left = QWidget(split)
                    left_lay = QVBoxLayout(left)
                    left_lay.addWidget(runs_refresh)
                    left_lay.addWidget(self.train_runs_table, 1)
                    self.train_replay = _TargetReplay(split)
                    split.addWidget(left)
                    split.addWidget(self.train_replay)
                    split.setStretchFactor(0, 3)
                    split.setStretchFactor(1, 2)
                    runs_layout.addWidget(split, 1)
                    self.train_runs_table.cellClicked.connect(self._show_train_run)
                    self.results_tabs.addTab(runs_page, "Train runs")
                    self.refresh_train_runs()
                    self.generic_results_group.hide()
                    training_page.hide()
                    self.refresh_sessions_button.clicked.connect(self.refresh_sessions)
                    self.open_session_button.clicked.connect(self.open_selected_session)
                    self.cancel_session_view_button.clicked.connect(self.cancel_session_view)
                    self.session_list.itemDoubleClicked.connect(self.open_selected_session)
            if title == "Train":
                from PySide6.QtWidgets import QHBoxLayout as _HB
                split = QWidget(page)
                split_lay = _HB(split)
                split_lay.setContentsMargins(0, 0, 0, 0)
                preview_col = QWidget(split)
                preview_col_lay = QVBoxLayout(preview_col)
                preview_col_lay.setContentsMargins(0, 0, 0, 0)
                self.train_preview_host = QWidget(preview_col)
                self.train_preview_host.setLayout(QVBoxLayout())
                self.train_preview_host.layout().setContentsMargins(0, 0, 0, 0)
                view_bar = QHBoxLayout()
                self.train_zoom_in = QPushButton("Zoom +", preview_col)
                self.train_zoom_out = QPushButton("Zoom -", preview_col)
                self.train_zoom_reset = QPushButton("Reset", preview_col)
                self.train_pan = QPushButton("Pan", preview_col)
                self.train_pan.setCheckable(True)
                for b in (self.train_zoom_in, self.train_zoom_out, self.train_zoom_reset, self.train_pan):
                    view_bar.addWidget(b)
                view_bar.addStretch(1)
                preview_col_lay.addLayout(view_bar)
                preview_col_lay.addWidget(self.train_preview_host, 1)
                train_panel, train_binder = build_train_panel(split)
                split_lay.addWidget(preview_col, 1)
                split_lay.addWidget(train_panel)
                page_layout.addWidget(split, 1)
                self._train_binder = train_binder
                self.train_zoom_in.clicked.connect(lambda: self.preview.zoom_by(1.25))
                self.train_zoom_out.clicked.connect(lambda: self.preview.zoom_by(0.8))
                self.train_zoom_reset.clicked.connect(self.preview.reset_view)
                self.train_pan.toggled.connect(self.preview.set_pan_mode)
                for w in (
                    getattr(self, "home_reference", None),
                    getattr(self, "home_reference_status", None),
                    getattr(self, "camera_choice", None),
                    getattr(self, "refresh_cameras_button", None),
                    getattr(self, "start_button", None),
                    getattr(self, "stop_button", None),
                    getattr(self, "zoom_in_button", None),
                    getattr(self, "zoom_out_button", None),
                    getattr(self, "zoom_reset_button", None),
                    getattr(self, "pan_mode_button", None),
                    getattr(self, "verify_preview_button", None),
                    getattr(self, "capture_status", None),
                    getattr(self, "configuration_status", None),
                    getattr(self, "setup_guide", None),
                    getattr(self, "preview_interaction_status", None),
                    getattr(self, "cancel_preview_selection_button", None),
                    getattr(self, "discovered_devices", None),
                    getattr(self, "delivered_format", None),
                ):
                    if w is not None:
                        w.hide()
            self.pages.addWidget(page)
        self.navigation.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.navigation.currentRowChanged.connect(self._preview_page_changed)
        self.navigate("train")
        self._artwork_revision_watcher = QFileSystemWatcher(self)
        self._artwork_revision_timer = QTimer(self)
        self._artwork_revision_timer.setSingleShot(True)
        self._artwork_revision_timer.setInterval(120)
        self._artwork_revision_watcher.directoryChanged.connect(
            self._artwork_directory_changed
        )
        self._artwork_revision_watcher.fileChanged.connect(
            self._artwork_file_changed
        )
        self._artwork_revision_timer.timeout.connect(self._refresh_external_artwork)
        self._refresh_artwork_watch_paths()
        layout.addWidget(self.navigation)
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(root)
        self._last_capture_diagnostics = "No preview session yet."
        self._illumination = IlluminationAnalyzer()
        self._illumination_failures_seen = 0
        self._illumination_session_active = False
        self._input_event_source: InputEventSource = InputEventSource()
        self._input_event_worker: InputEventWorker | None = None
        self._loaded_calibration: TargetFrame | None = None
        self._loaded_calibration_profile: str | None = None
        self._calibration_points: list[tuple[float, float]] = []
        self._calibration_source_size: tuple[int, int] | None = None
        self._calibration_draft: TargetFrame | None = None
        self._delivered_frame_size: tuple[int, int] | None = None
        self._calibration_compatible = False
        self._calibration_compatibility_problem: str | None = None
        self._verification_capture_active = False
        self._verification_results: list[
            tuple[float, float, float, float, float, float, float]] = []
        self._optical_detector: LaserDetector | None = None
        self._live_events_active = False
        self._live_events_stopping = False
        self._live_events_owns_preview = False
        self._live_event_count = 0
        self._live_event_history: deque[str] = deque(maxlen=200)
        self._live_event_timer = QTimer(self)
        self._live_event_timer.setInterval(40)
        self._live_event_timer.timeout.connect(self._poll_live_events)
        self._session_clock = SessionClock()
        self._generic_session: generic_session.GenericSession | None = None
        self._generic_timer = QTimer(self)
        self._generic_timer.setInterval(100)
        self._generic_timer.timeout.connect(self._tick_generic_session)
        self._session_display_timer = QTimer(self)
        self._session_display_timer.setInterval(100)
        self._session_display_timer.timeout.connect(self._refresh_session_clock)
        self._capture_state = "Idle"
        self._set_capture_state("Idle")
        self._setup_frame_seen = False
        self._setup_needed = True
        self._camera_selection_blocked = False
        self._diagnostics_timer = QTimer(self)
        self._diagnostics_timer.setInterval(500)
        self._diagnostics_timer.timeout.connect(self._refresh_diagnostics)
        self.navigation.currentRowChanged.connect(self._diagnostics_page_changed)
        self._diagnostics_page_changed(self.navigation.currentRow())
        self._initializing_interface = True
        self._load_preferences()
        if self._train_binder is not None:
            self._train_binder(self)
        self._load_camera_selection()
        self.refresh_sessions()
        if hasattr(self, "generic_game"):
            self.refresh_generic_games()
        if hasattr(self, "generic_results"):
            self.refresh_generic_results()
        self.refresh_calibration_profiles()
        if hasattr(self, "home_reference"):
            self.refresh_home_references(restore=True)
        self.refresh_camera_devices()
        self._initializing_interface = False
        if getattr(self, "_migration_needed", False):
            try:
                self._persist_gui_selections()
            except (OSError, ValueError):
                self.preferences_status.setText("Could not migrate legacy GUI selections.")
        self.camera_choice.currentIndexChanged.connect(self._save_camera_selection)
        self.camera_index.valueChanged.connect(self._numeric_camera_changed)
        self.camera_index.valueChanged.connect(self._save_camera_selection)
        self.navigation.currentRowChanged.connect(self._home_page_changed)

    def navigate(self, page_id: str) -> None:
        self.navigation.setCurrentRow(PAGE_IDS[page_id])

    def _preview_page_changed(self, row: int) -> None:
        """Move the one preview widget without touching capture or session state."""
        if row == PAGE_IDS.get("train"):
            host = getattr(self, "train_preview_host", None)
        else:
            return
        if host is None:
            return
        if self.preview.parentWidget() is not host:
            host.layout().addWidget(self.preview)

    def _save_camera_selection(self, *_args) -> None:
        if self._worker is not None or getattr(self, "_applying_preferences", False):
            return
        if self.camera_choice.currentData() == "missing":
            return
        if (self.backend_selector.currentData() == _QT_FFMPEG
                and self.camera_choice.currentData() is None):
            self._camera_selection_blocked = True
            self.start_button.setEnabled(False)
            return
        self._camera_selection_blocked = False
        self.start_button.setEnabled(True)
        self._setup_needed = True
        self._setup_frame_seen = False
        self._update_setup_guide()
        self._set_capture_state(self._capture_state)
        try:
            self._persist_gui_selections()
        except (OSError, ValueError, TypeError):
            self.discovered_devices.setText(
                self.discovered_devices.text() + " Could not save camera selection.")

    def _update_numeric_camera_label(self, *_args) -> None:
        self.camera_choice.setItemText(
            self.camera_choice.findData(None), "Camera — check live image")

    def _numeric_camera_changed(self, *_args) -> None:
        self._update_numeric_camera_label()
        if self.camera_choice.currentData() == "missing" and not getattr(
                self, "_applying_preferences", False):
            self.camera_choice.setCurrentIndex(self.camera_choice.findData(None))

    def _load_camera_selection(self) -> None:
        if self._new_selection_schema:
            return
        try:
            data = json.loads(gui_prefs_path().with_name("camera-choice.json").read_text(encoding="utf-8"))
            if (not isinstance(data, dict) or
                    set(data) not in ({"version", "index"},
                                      {"version", "index", "verified_label"},
                                      {"version", "index", "verified_label", "stable_id"}) or
                    data["version"] != 1 or type(data["index"]) is not int or
                    not 0 <= data["index"] <= 99):
                return
            label = data.get("verified_label")
            stable_id = data.get("stable_id")
            self._pending_camera_identity = (
                data["index"], label, stable_id) if isinstance(label, str) and (
                    stable_id is None or isinstance(stable_id, str)) else None
            self.camera_choice.setCurrentIndex(0)
            self.camera_index.setValue(data["index"])
            self._migration_needed = True
        except (OSError, ValueError, TypeError):
            pass

    def _persist_gui_selections(self) -> None:
        prefs = self._selected_preferences()
        save_gui_preferences(gui_prefs_path(), prefs)
        self._gui_preferences = prefs

    def _home_page_changed(self, row: int) -> None:
        if "home" in PAGE_IDS and row == PAGE_IDS["home"]:
            self.refresh_home_references()

    def _start_home_recording(self) -> None:
        if (not self._setup_frame_seen or self._worker is None or
                not self._worker.isRunning() or self._capture_state != "Capturing"):
            message = ("Start the camera preview on Home and confirm the live image "
                       "before recording. Keep the preview running during Play.")
            self.preview_interaction_status.setText(message)
            self.live_event_status.setText(message)
            return
        self.start_live_events()

    def _reference_choice_path(self) -> Path:
        return gui_prefs_path().with_name("reference-choice.json")

    def refresh_home_references(self, *, restore: bool = False,
                                selected: str | None = None) -> None:
        if not hasattr(self, "home_reference"):
            return
        choice = selected or self.home_reference.currentData()
        if restore:
            choice = self._gui_preferences.target
            try:
                if choice is None and not self._new_selection_schema:
                    data = json.loads(self._reference_choice_path().read_text(encoding="utf-8"))
                    choice = data["reference"] if set(data) == {"version", "reference"} and data["version"] == 1 and isinstance(data["reference"], str) else None
                    self._migration_needed = choice is not None or self._migration_needed
            except (OSError, ValueError, TypeError, KeyError):
                pass
        self.home_reference.blockSignals(True)
        self.home_reference.clear()
        self.home_reference.addItem("Built-in targets", None)
        self.home_reference.model().item(self.home_reference.count() - 1).setEnabled(False)
        for key, spec in TARGETS.items():
            self.home_reference.addItem(spec.name, f"builtin:{key}")
        self.home_reference.addItem("Imported targets", None)
        self.home_reference.model().item(self.home_reference.count() - 1).setEnabled(False)
        for name in artwork.list_presets():
            self.home_reference.addItem(name, f"preset:{name}")
        index = self.home_reference.findData(choice) if choice else -1
        if index < 0:
            index = 1
        self.home_reference.setCurrentIndex(index)
        self.home_reference.blockSignals(False)
        self._home_reference_changed(index, persist=False)

    def _home_reference_changed(self, index: int, *, persist: bool = True) -> None:
        choice = self.home_reference.itemData(index) if index >= 0 else None
        if not isinstance(choice, str):
            return
        if choice.startswith("builtin:"):
            spec = TARGETS.get(choice.removeprefix("builtin:"))
            self.home_reference_status.setText(
                f"Library geometry: {spec.name}" if spec else "Library geometry: unavailable")
        elif choice.startswith("preset:"):
            name = choice.removeprefix("preset:")
            try:
                preset = artwork.load_preset(name)
                problem = preset.source_problem()
                if problem:
                    raise ValueError(problem)
            except (OSError, ValueError) as exc:
                self.home_reference_status.setText(
                    f"Library geometry: artwork needs review ({exc})")
            else:
                scale = preset.millimetres_per_pixel
                self.home_reference_status.setText(
                    f"Library geometry: artwork '{name}' (visual only)" +
                    ("" if scale is None else f"; {scale:.5g} mm/pixel"))
        if persist:
            try:
                self._persist_gui_selections()
            except OSError:
                self.home_reference_status.setText(
                    self.home_reference_status.text() + " Could not save the last-used reference.")

    def refresh_camera_devices(self) -> None:
        if self._worker is not None:
            self.discovered_devices.setText("Stop the active preview before refreshing camera devices.")
            return
        if self.backend_selector.currentData() == _QT_FFMPEG:
            self._refresh_qt_camera_devices()
            return
        self._camera_list_backend = "opencv"
        previous = self.camera_choice.currentData()
        previous_label = self.camera_choice.currentText()
        previous_stable_id = self.camera_choice.currentData(
            Qt.ItemDataRole.UserRole.value + 1)
        numeric = self.camera_index.value()
        self.camera_choice.blockSignals(True)
        self.camera_index.blockSignals(True)
        self.camera_choice.clear()
        self.camera_choice.addItem("Camera — check live image", None)
        try:
            from .devices import IdentityStatus, list_devices
            unverified = []
            devices_found = list_devices()
            counts: dict[str, int] = {}
            totals: dict[str, int] = {}
            for device in devices_found:
                if device.identity_status == IdentityStatus.VERIFIED:
                    totals[device.name] = totals.get(device.name, 0) + 1
            for device in devices_found:
                if device.identity_status == IdentityStatus.VERIFIED:
                    counts[device.name] = counts.get(device.name, 0) + 1
                    label = device.name
                    if totals[device.name] > 1:
                        label = f"{device.name} ({counts[device.name]})"
                    self.camera_choice.addItem(
                        label, device.index)
                    self.camera_choice.setItemData(
                        self.camera_choice.count() - 1, device.stable_id,
                        Qt.ItemDataRole.UserRole.value + 1)
                else:
                    name = device.name
                    if device.stable_id and name.lower() in device.stable_id.lower():
                        name = "Camera (name unavailable)"
                    unverified.append(name)
            if unverified:
                counts: dict[str, int] = {}
                totals: dict[str, int] = {}
                for name in unverified:
                    totals[name] = totals.get(name, 0) + 1
                for name in unverified:
                    counts[name] = counts.get(name, 0) + 1
                    label = (f"{name} ({counts[name]})" if totals[name] > 1 else name)
                    self.camera_choice.addItem(f"Unverified — {label}", None)
            self.discovered_devices.setText(
                "Discovered, index unverified: " + ", ".join(unverified)
                if unverified else "Select a verified camera or use an explicit numeric index.")
        except Exception:
            _LOG.warning("Camera discovery unavailable; use a numeric index")
            self.discovered_devices.setText("Camera discovery unavailable; use a numeric index.")
        index = self.camera_choice.findData(previous) if type(previous) is int else 0
        missing = previous == "missing"
        pending = getattr(self, "_pending_camera_identity", None)
        if pending is not None:
            pending_index = self.camera_choice.findData(pending[0])
            if (pending_index >= 0 and pending[1] in (
                    self.camera_choice.itemText(pending_index),
                    f"{self.camera_choice.itemText(pending_index)} (verified index {pending[0]})")
                    and self.camera_choice.itemData(
                        pending_index, Qt.ItemDataRole.UserRole.value + 1) == pending[2]):
                index = pending_index
            else:
                missing = True
                self.discovered_devices.setText(
                    f"Previously selected camera index {pending[0]} is no longer verified. "
                    "Choose a camera and confirm its live image.")
            self._pending_camera_identity = None
        if type(previous) is int and (
                index < 0 or self.camera_choice.itemText(index) != previous_label or
                self.camera_choice.itemData(index, Qt.ItemDataRole.UserRole.value + 1)
                != previous_stable_id):
            self.camera_index.setValue(previous)
            self.discovered_devices.setText(
                f"Previously selected camera index {previous} is no longer verified. "
                "Choose a camera and confirm its live image.")
            index = 0
            missing = True
        if missing:
            self.camera_choice.insertItem(0, "Saved camera unavailable — choose camera", "missing")
            index = 0
            self._camera_selection_blocked = True
            self._setup_needed = True
            self._setup_frame_seen = False
            self.setup_guide.setText("Camera selection changed. Choose a camera and check its image.")
        else:
            self._camera_selection_blocked = False
        self.camera_choice.setCurrentIndex(index)
        self.camera_index.setValue(numeric if previous is None else self.camera_index.value())
        self.camera_choice.blockSignals(False)
        self.camera_index.blockSignals(False)
        self._update_numeric_camera_label()
        self.camera_index.setEnabled(self.camera_choice.currentData() in (None, "missing"))
        self.start_button.setEnabled(not missing)
        self._set_capture_state(self._capture_state)

    def _refresh_qt_camera_devices(self) -> None:
        """Resolve Qt devices by persistent ID, never by OpenCV index."""
        from .qt_camera import available_cameras

        previous = (self.camera_choice.currentData()
                    if getattr(self, "_camera_list_backend", None) == _QT_FFMPEG
                    else None)
        if previous in (None, "missing") and self._gui_preferences.backend == _QT_FFMPEG:
            previous = self._gui_preferences.qt_device_id
        self._camera_list_backend = _QT_FFMPEG
        self._pending_camera_identity = None
        self.camera_choice.blockSignals(True)
        self.camera_choice.clear()
        self.camera_choice.addItem("Choose a Qt camera", None)
        try:
            devices = available_cameras()
            counts: dict[str, int] = {}
            totals: dict[str, int] = {}
            for name, _device_id in devices:
                totals[name] = totals.get(name, 0) + 1
            for name, device_id in devices:
                counts[name] = counts.get(name, 0) + 1
                label = f"{name} ({counts[name]})" if totals[name] > 1 else name
                self.camera_choice.addItem(label, device_id)
            self.discovered_devices.setText(
                "Select a native camera and confirm its live image."
                if devices else "No Qt cameras found; reconnect the selected camera and refresh.")
        except Exception:
            self.discovered_devices.setText("Qt camera discovery unavailable.")
        index = self.camera_choice.findData(previous) if isinstance(previous, str) else 0
        missing = isinstance(previous, str) and previous not in ("missing", "") and index < 0
        if missing:
            self.camera_choice.insertItem(0, "Saved Qt camera unavailable — choose camera", "missing")
            index = 0
        self.camera_choice.setCurrentIndex(max(0, index))
        self.camera_choice.blockSignals(False)
        self._camera_selection_blocked = missing or self.camera_choice.currentData() is None
        self.camera_index.setEnabled(False)
        self.start_button.setEnabled(not self._camera_selection_blocked)
        self._set_capture_state(self._capture_state)

    def refresh_calibration_profiles(self, selected: str | None = None) -> None:
        """Refresh profile names from the existing calibration storage directory."""
        current = selected if selected is not None else self.calibration_profile.currentText().strip()
        try:
            directory = calibration_path(name="default").parent
            names = {
                path.stem for path in directory.glob("*.json")
                if path.is_file() and path.stem and len(path.stem) <= 80
                and all(char in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
                        for char in path.stem)
            }
        except OSError:
            names = set()
        names.add("default")
        ordered = ["default", *sorted(names - {"default"}, key=str.casefold)]
        self.calibration_profile.clear()
        self.calibration_profile.addItems(ordered)
        self.calibration_profile.setCurrentText(current if current else "default")

    def _artwork_library_changed(self, event: str, name: str) -> None:
        """Keep the Home choice stable across library edits and recover after deletion."""
        controller = getattr(self, "_simple_train", None)
        if controller is not None:
            controller.refresh_target_compatibility(
                f"artwork {event}", preset_name=name
            )
        previous = self.home_reference.currentData()
        self.refresh_home_references()
        current = self.home_reference.currentData()
        if event == "deleted" and previous == f"preset:{name}" and current != previous:
            self._home_reference_changed(self.home_reference.currentIndex())
        if hasattr(self, "game_editor"):
            self.game_editor.refresh_artworks()
            if self.game_editor.current is not None:
                self.game_editor.load_selected(self.game_editor.current.name)

    def _refresh_artwork_watch_paths(self) -> None:
        watched = set(self._artwork_revision_watcher.directories())
        watched_files = set(self._artwork_revision_watcher.files())
        presets = artwork.presets_dir()
        candidates = (presets.parent, presets)
        for path in candidates:
            value = str(path)
            if path.is_dir() and value not in watched:
                self._artwork_revision_watcher.addPath(value)
        if presets.is_dir():
            for preset_path in presets.glob("*.json"):
                value = str(preset_path)
                if preset_path.is_file() and value not in watched_files:
                    self._artwork_revision_watcher.addPath(value)

    def _artwork_directory_changed(self, _path: str) -> None:
        self._refresh_artwork_watch_paths()
        self._artwork_revision_timer.start()

    def _artwork_file_changed(self, _path: str) -> None:
        # Replacements can remove the file watch; the debounced refresh re-arms it.
        self._artwork_revision_timer.start()

    def _refresh_external_artwork(self) -> None:
        controller = getattr(self, "_simple_train", None)
        if controller is not None:
            controller.refresh_target_compatibility("external artwork change")
        self._refresh_artwork_watch_paths()

    def _update_calibration_compatibility(self) -> None:
        frame = self._loaded_calibration
        units_message = (
            "Coordinates are normalized playfield units (0 to 1)."
            if frame is not None and frame.target_key == "generic-playfield"
            else "Coordinates use target-space units stored in this calibration profile."
        )
        problem: str | None = None
        compatible = False
        if frame is None:
            message = "No calibration profile loaded."
        elif frame.image_size[0] <= 0 or frame.image_size[1] <= 0:
            problem = "This profile has no recorded source-image resolution; its geometry cannot be verified."
            message = f"Unverified: {problem}"
        elif self._delivered_frame_size is None:
            problem = "Waiting for an actual camera frame to verify capture resolution."
            requested = self.resolution_selector.currentData()
            requested_text = (f" Selected capture request: {requested[0]}×{requested[1]}."
                              if requested else "")
            message = (f"Unverified: {problem}{requested_text} Actual delivered frames, "
                       "not preview-widget resizing, determine compatibility.")
        else:
            problem = frame_size_problem(frame, self._delivered_frame_size)
            compatible = problem is None
            if problem:
                message = f"Incompatible calibration: {problem}"
            else:
                width, height = self._delivered_frame_size
                message = f"Verified: calibration matches delivered camera frames ({width}×{height})."
        self._calibration_compatible = compatible
        self._calibration_compatibility_problem = problem
        if self.calibration_compatibility.text() != message:
            self.calibration_compatibility.setText(message)
        profile_name = self._loaded_calibration_profile or "none"
        readiness = ("No profile" if frame is None else "Ready" if compatible else
                     "Waiting for camera frame" if self._delivered_frame_size is None else
                     "Needs review")
        self.configuration_status.setText(
            f"Calibration: {profile_name} — {readiness}")
        self.diagnostics_setup_status.setText(
            f"Profile: {profile_name}. {message} "
            "Enter a known target coordinate below, then select its image point in the Home preview.")
        self.verification_units.setText(units_message)
        self.verify_reference_button.setEnabled(compatible)
        if not compatible and self._verification_capture_active:
            self._verification_capture_active = False
            self.verify_reference_button.setText("Select independent point in preview")
            self.cancel_preview_selection_button.setEnabled(False)
            self.cancel_preview_selection_button.hide()
            self.preview_interaction_status.hide()
            self.preview.setToolTip("")
            self.preview_interaction_status.setText(
                "Target selection cancelled because the delivered camera resolution changed.")
            self.statusBar().clearMessage()
            self.navigate("settings")
        self.calibration_grid_preview.set_verification(frame, self._verification_results)

    def _grid_expected_selected(self, x: float, y: float) -> None:
        self.verification_x.setValue(x)
        self.verification_y.setValue(y)
        self.verification_pick_status.setText(
            f"Expected grid coordinate selected: X={self.verification_x.value():.4f}, "
            f"Y={self.verification_y.value():.4f}. Click Select independent point in preview.")

    def clear_verification_results(self) -> None:
        self._verification_results.clear()
        self.verification_results.clear()
        self.calibration_grid_preview.set_verification(
            self._loaded_calibration, self._verification_results)
        self.verification_pick_status.setText("Verification results cleared.")

    def _clear_delivered_frame_size(self) -> None:
        if self._delivered_frame_size is not None:
            self._delivered_frame_size = None
            self._update_calibration_compatibility()

    def toggle_reference_verification(self) -> None:
        if self._verification_capture_active:
            self.cancel_preview_selection()
            return
        worker = self._worker
        if worker is None or not worker.isRunning() or self._capture_state != "Capturing":
            self.calibration_status.setText(
                "Start camera preview and wait for its first frame before selecting a reference point.")
            self.calibration_compatibility.setText(
                "Target selection unavailable: an active camera preview is required.")
            self.statusBar().showMessage("Start camera preview before selecting a reference point.")
            return
        if not self._calibration_compatible or self._loaded_calibration is None:
            self.calibration_status.setText(
                "Target selection unavailable: the loaded calibration must match delivered camera frames.")
            return
        self._verification_capture_active = True
        self.pan_mode_button.setChecked(False)
        self.verify_reference_button.setText("Stop point selection")
        self.cancel_preview_selection_button.setEnabled(True)
        self.cancel_preview_selection_button.show()
        self.preview_interaction_status.show()
        self.preview.setToolTip(
            "Independent reference selection active: click the entered known grid coordinate.")
        self.preview_interaction_status.setText(
            f"Independent reference selection active. Known X={self.verification_x.value():.4f}, "
            f"Y={self.verification_y.value():.4f}; click that point in the camera preview.")
        self.statusBar().showMessage(
            "Enter known grid X/Y, then click that independent reference location in the preview.")
        self.navigate("home")

    def cancel_preview_selection(self) -> None:
        corner_selection = self.cancel_calibration_button.isEnabled()
        verification_selection = self._verification_capture_active
        self._verification_capture_active = False
        self.verify_reference_button.setText("Select independent point in preview")
        self.cancel_preview_selection_button.setEnabled(False)
        self.cancel_preview_selection_button.hide()
        self.preview_interaction_status.hide()
        self.preview.setToolTip("")
        if corner_selection:
            self.cancel_calibration()
            status = "Playfield corner selection cancelled. Saved calibration is unchanged."
        elif verification_selection:
            status = "Independent reference selection cancelled; no point was added."
            self.preview_interaction_status.setText(status)
            self.calibration_status.setText(status)
        else:
            status = "No preview selection is active."
            self.preview_interaction_status.setText(status)
        self.statusBar().clearMessage()
        self.navigate("settings")

    def _record_reference_verification(self, pixel_x: float, pixel_y: float) -> None:
        frame = self._loaded_calibration
        if frame is None or not self._calibration_compatible:
            self._verification_capture_active = False
            self.verify_reference_button.setText("Select independent point in preview")
            return
        expected_x, expected_y = self.verification_x.value(), self.verification_y.value()
        mapped_x, mapped_y = frame.to_target(pixel_x, pixel_y)
        error = math.hypot(mapped_x - expected_x, mapped_y - expected_y)
        self._verification_results.append(
            (pixel_x, pixel_y, expected_x, expected_y, mapped_x, mapped_y, error))
        if len(self._verification_results) > 100:
            self._verification_results.pop(0)
        self.calibration_grid_preview.set_verification(frame, self._verification_results)
        errors = [point[6] for point in self._verification_results]
        rms = math.sqrt(sum(value * value for value in errors) / len(errors))
        lines = [
            f"Point {index}: observed pixel ({observed_x:.1f}, {observed_y:.1f}); "
            f"known ({expected_x:.4f}, {expected_y:.4f}); "
            f"mapped ({mapped_x:.4f}, {mapped_y:.4f}); error {error:.4f} profile units"
            + ("; MAPPED POINT OUTSIDE GRID BOUNDS"
               if index in self.calibration_grid_preview.out_of_bounds_indices else "")
            for index, (observed_x, observed_y, expected_x, expected_y,
                        mapped_x, mapped_y, error) in enumerate(self._verification_results, 1)
        ]
        outside_count = len(self.calibration_grid_preview.out_of_bounds_indices)
        lines.append(f"Independent points: {len(errors)} | RMS error {rms:.4f} | "
                     f"maximum error {max(errors):.4f} profile units | "
                     f"outside grid bounds: {outside_count}")
        self.verification_results.setPlainText("\n".join(lines))

    def refresh_generic_games(self) -> None:
        if not hasattr(self, "generic_game"):
            return
        choice = self.generic_game.currentText()
        self.generic_game.clear()
        self.generic_game.addItems(game_config.list_games())
        index = self.generic_game.findText(choice)
        if index >= 0:
            self.generic_game.setCurrentIndex(index)

    def start_generic_session(self) -> None:
        name = self.generic_game.currentText()
        try:
            config = game_config.load_game(name)
            config.validate()
            session = generic_session.GenericSession(
                config.name, config.round_duration_s, config.repeat_delay_s)
            session.start()
        except (OSError, ValueError) as exc:
            self.generic_status.setText(f"Cannot start generic session: {exc}")
            return
        self._generic_session = session
        self._generic_timer.start()
        self._tick_generic_session()

    def add_generic_event(self) -> None:
        if self._generic_session is not None:
            self._generic_session.add_event()
            self._tick_generic_session()

    def _tick_generic_session(self) -> None:
        session = self._generic_session
        if session is None:
            return
        session.tick()
        self.generic_status.setText(
            f"{session.state} | {session.elapsed_s:.1f} s | "
            f"Rounds: {len(session.rounds)} | Events: "
            f"{sum(item.event_count for item in session.rounds) + session.round_events}")

    def stop_generic_session(self) -> None:
        if self._generic_session is None:
            return
        try:
            record = self._generic_session.stop()
            generic_session.save_record(record)
        except (OSError, ValueError) as exc:
            self.generic_status.setText(f"Could not save generic result: {exc}")
            return
        self._generic_timer.stop()
        self._tick_generic_session()
        self.refresh_generic_results(record.id)

    def reset_generic_session(self) -> None:
        self._generic_timer.stop()
        self._generic_session = None
        self.generic_status.setText("No generic session active.")

    def refresh_generic_results(self, selected: str | None = None) -> None:
        if not hasattr(self, "generic_results"):
            return
        choice = selected or (self.generic_results.currentItem().data(Qt.ItemDataRole.UserRole)
                              if self.generic_results.currentItem() else None)
        self.generic_results.clear()
        for identifier in generic_session.list_records():
            try:
                record = generic_session.load_record(identifier)
                label = (f"{record.started[:16]}  |  {record.game_name}  |  "
                         f"{len(record.rounds)} rounds  |  {record.event_count} events")
            except (OSError, ValueError):
                label = f"Unreadable record  |  {identifier}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, identifier)
            self.generic_results.addItem(item)
            if identifier == choice:
                self.generic_results.setCurrentItem(item)
        if not self.generic_results.currentItem():
            self.generic_result_detail.setText("Select a generic session.")
            self.generic_rounds.setRowCount(0)

    def open_generic_result(self, item, _previous=None) -> None:
        if item is None:
            return
        try:
            record = generic_session.load_record(item.data(Qt.ItemDataRole.UserRole))
        except (OSError, ValueError) as exc:
            self.generic_result_detail.setText(f"Could not open generic result: {exc}")
            self.generic_rounds.setRowCount(0)
            return
        self.generic_result_detail.setText(
            f"{record.game_name} | Started {record.started} | "
            f"Elapsed {record.elapsed_s:.1f} s | "
            f"{len(record.rounds)} rounds | {record.event_count} events")
        self.generic_rounds.setRowCount(len(record.rounds))
        for row, round_record in enumerate(record.rounds):
            for column, value in enumerate((str(row + 1),
                                             f"{round_record.elapsed_s:.1f} s",
                                             str(round_record.event_count))):
                self.generic_rounds.setItem(row, column, QTableWidgetItem(value))

    def delete_generic_result(self) -> None:
        item = self.generic_results.currentItem()
        if item is None:
            return
        identifier = item.data(Qt.ItemDataRole.UserRole)
        if QMessageBox.question(self, "Delete generic result", f"Delete result {identifier}?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            generic_session.delete_record(identifier)
        except OSError as exc:
            self.generic_result_detail.setText(f"Could not delete generic result: {exc}")
            return
        self.refresh_generic_results()

    def export_generic_results(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, "Export generic results", "", "CSV (*.csv)")
        if not filename:
            return
        records = []
        for identifier in generic_session.list_records():
            try:
                records.append(generic_session.load_record(identifier))
            except (OSError, ValueError) as exc:
                self.generic_result_detail.setText(f"Skipped malformed result {identifier}: {exc}")
        try:
            generic_session.export_csv(records, Path(filename))
        except (OSError, ValueError) as exc:
            self.generic_result_detail.setText(f"Could not export generic results: {exc}")
            return
        self.generic_result_detail.setText(f"Exported {len(records)} generic results.")



    def _show_train_run(self, row: int, _col: int) -> None:
        import json
        from pathlib import Path
        path = Path.home() / ".dryfire" / "results.jsonl"
        if not path.exists():
            return
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        rows.reverse()
        if 0 <= row < len(rows):
            self.train_replay.set_run(rows[row])

    def refresh_train_runs(self) -> None:
        """Show saved Train strings from ~/.dryfire/results.jsonl."""
        import json
        from pathlib import Path
        table = getattr(self, "train_runs_table", None)
        if table is None:
            return
        path = Path.home() / ".dryfire" / "results.jsonl"
        rows = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        rows.reverse()
        table.setRowCount(len(rows))
        for i, rec in enumerate(rows):
            when = rec.get("when", "")
            try:
                from datetime import datetime
                dt = datetime.fromisoformat(when)
                if dt.tzinfo is not None:
                    dt = dt.astimezone()
                when = dt.strftime("%Y-%m-%d %H:%M")
            except ValueError:
                when = when[:16].replace("T", " ")
            table.setItem(i, 0, QTableWidgetItem(when))
            table.setItem(i, 1, QTableWidgetItem(rec.get("drill", "")))
            table.setItem(i, 2, QTableWidgetItem(f"{rec.get('draw_s', 0):.2f}"))
            table.setItem(i, 3, QTableWidgetItem(f"{rec.get('time_s', 0):.2f}"))
            table.setItem(i, 4, QTableWidgetItem(str(rec.get("points", 0))))
            table.setItem(i, 5, QTableWidgetItem(f"{rec.get('combined', 0):.2f}"))

    def refresh_sessions(self) -> None:
        """List saved JSON records without opening or rewriting them."""
        self.session_list.clear()
        root = sessions_dir()
        try:
            paths = sorted(root.glob("*.json"), key=lambda path: path.name.casefold())
        except OSError as exc:
            self.session_status.setText(f"Could not list saved sessions: {exc}")
            return
        if not paths:
            self.session_status.setText("No saved sessions found.")
            self.session_detail.clear()
            return
        for path in paths:
            self.session_list.addItem(path.name)
        self.session_status.setText(f"{len(paths)} saved session(s). Select one and open it.")

    def load_calibration(self) -> None:
        profile = self.calibration_profile.currentText().strip()
        self._verification_capture_active = False
        self.verify_reference_button.setText("Select independent point in preview")
        self.cancel_preview_selection_button.setEnabled(False)
        self.cancel_preview_selection_button.hide()
        self.preview_interaction_status.hide()
        self._loaded_calibration = None
        self._loaded_calibration_profile = None
        self.save_calibration_button.setEnabled(False)
        self._calibration_draft = None
        self._calibration_points.clear()
        self._calibration_source_size = None
        self.preview.clear_feedback()
        self.confirm_calibration_button.setEnabled(False)
        self.cancel_calibration_button.setEnabled(False)
        self.preview.setToolTip("")
        self.statusBar().clearMessage()
        self._verification_capture_active = False
        self._verification_results.clear()
        self.verification_results.clear()
        self._update_calibration_compatibility()
        if (not profile or len(profile) > 80 or
                any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in profile)):
            self.calibration_status.setText("Invalid profile name; use letters, numbers, '_' or '-'.")
            return
        path = calibration_path(name=profile)
        try:
            frame = TargetFrame.load(path)
        except (OSError, ValueError, TypeError) as exc:
            self.calibration_status.setText(f"Could not load calibration '{profile}': {exc}")
            self.calibration_detail.clear()
            return
        self.calibration_status.setText(f"Loaded calibration profile '{profile}'.")
        self._loaded_calibration = frame
        self._loaded_calibration_profile = profile
        self._calibration_draft = None
        self._calibration_points = list(frame.image_points)
        self._calibration_source_size = frame.image_size
        self.preview.set_markers(self._calibration_points, frame.image_size)
        self.confirm_calibration_button.setEnabled(False)
        self.cancel_calibration_button.setEnabled(False)
        self.preview.setToolTip("")
        self.statusBar().clearMessage()
        self.cancel_preview_selection_button.setEnabled(False)
        self.cancel_preview_selection_button.hide()
        self.preview_interaction_status.hide()
        self.preview_interaction_status.setText("No preview selection active.")
        self.save_calibration_button.setEnabled(True)
        self._update_calibration_compatibility()
        self.calibration_detail.setPlainText(
            f"Reference: {frame.reference}\nTarget key: {frame.target_key or 'unspecified'}\n"
            f"Image size: {frame.image_size[0]}×{frame.image_size[1]}\n"
            f"Scale: {frame.scale:g}\nStand distance: {frame.stand_distance_ft:g} ft\n"
            f"Reprojection error: {frame.reprojection_error():.4f} in")

    def save_calibration(self) -> bool:
        """Validate and atomically persist the loaded record in existing format."""
        frame = self._loaded_calibration
        profile = self._loaded_calibration_profile
        if frame is None or profile is None or self.calibration_profile.currentText().strip() != profile:
            self.calibration_status.setText("Load the selected calibration profile before saving.")
            return False
        path = calibration_path(name=profile)
        if path.exists():
            answer = QMessageBox.question(
                self, "Replace calibration profile?",
                f"Profile '{profile}' already exists. Replace this profile?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.calibration_status.setText(
                    f"Save cancelled; calibration profile '{profile}' was not changed.")
                return False
        try:
            validated = TargetFrame.from_dict(frame.to_dict())
            atomic_write_json(path, validated.to_dict())
        except (OSError, TypeError, ValueError) as exc:
            self.calibration_status.setText(f"Could not save calibration '{profile}': {exc}")
            return False
        self._loaded_calibration = validated
        self._loaded_calibration_profile = profile
        self.refresh_calibration_profiles(profile)
        self.calibration_status.setText(f"Saved calibration profile '{profile}'.")
        return True

    def begin_calibration(self) -> None:
        self.pan_mode_button.setChecked(False)
        if self._worker is None or not self.preview.pixmap():
            self.calibration_status.setText("Start camera preview and wait for a frame first.")
            self.preview_interaction_status.setText(
                "Corner selection unavailable: start camera preview and wait for a frame.")
            return
        self._verification_capture_active = False
        self.verify_reference_button.setText("Select independent point in preview")
        self._calibration_points.clear()
        self.preview.set_markers(())
        self._calibration_draft = None
        self._calibration_source_size = self.preview.source_size
        self.confirm_calibration_button.setEnabled(False)
        self.cancel_calibration_button.setEnabled(True)
        self.cancel_preview_selection_button.setEnabled(True)
        self.cancel_preview_selection_button.show()
        self.preview_interaction_status.show()
        self.calibration_status.setText("Click four playfield corners in order: top-left, top-right, bottom-right, bottom-left.")
        self.preview.setToolTip("Calibration selection active: click top-left, top-right, bottom-right, then bottom-left.")
        self.preview_interaction_status.setText(
            "Playfield corner selection active: click top-left, top-right, bottom-right, then bottom-left.")
        self.statusBar().showMessage("Playfield calibration active: select four ordered corners in the camera preview.")
        self.navigate("home")

    def _calibration_point_clicked(self, x: float, y: float) -> None:
        ctrl = getattr(self, "_simple_train", None)
        if ctrl is not None and getattr(ctrl.state, "phase", None) is not None:
            from .simple_train import TrainPhase
            if ctrl.state.phase == TrainPhase.LOCKING:
                _LOG.info(
                    "Calibration click accepted point=(%.1f, %.1f) index=%d/5 "
                    "frame_size=%r lock_present=%s",
                    x, y, len(ctrl.state.corners) + 1, getattr(ctrl, "_frame_size", None),
                    ctrl.state.lock is not None,
                )
                self.preview.set_calibration_cursor(True)
                ctrl.add_corner(x, y)
                return
        if self._verification_capture_active:
            previous_count = len(self._verification_results)
            self._record_reference_verification(x, y)
            if len(self._verification_results) == previous_count:
                return
            result = self._verification_results[-1]
            observed_x, observed_y, _known_x, _known_y, _mapped_x, _mapped_y, error = result
            status = (f"Recorded independent point at pixel ({observed_x:.1f}, {observed_y:.1f}); "
                      f"mapping error {error:.4f} profile units. Verification results are ready.")
            self._verification_capture_active = False
            self.verify_reference_button.setText("Select independent point in preview")
            self.cancel_preview_selection_button.setEnabled(False)
            self.cancel_preview_selection_button.hide()
            self.preview_interaction_status.hide()
            self.preview.setToolTip("")
            self.preview_interaction_status.setText(status)
            self.calibration_status.setText(status)
            self.statusBar().clearMessage()
            self.navigate("settings")
            return
        if not self.cancel_calibration_button.isEnabled():
            return
        self._calibration_points.append((float(x), float(y)))
        self.preview.set_markers(self._calibration_points, self._calibration_source_size)
        if len(self._calibration_points) < 4:
            message = f"Selected corner {len(self._calibration_points)}/4 at ({x:.1f}, {y:.1f}); select the next corner."
            self.calibration_status.setText(message)
            self.statusBar().showMessage(message)
            return
        try:
            self._build_calibration_draft()
        except (ValueError, np.linalg.LinAlgError) as exc:
            self.calibration_status.setText(f"Invalid playfield geometry: {exc}. Cancel and select again.")
            self._calibration_points.clear()
            self.preview.clear_feedback()
            return
        self.confirm_calibration_button.setEnabled(True)
        self.cancel_preview_selection_button.setEnabled(False)
        self.cancel_preview_selection_button.hide()
        self.preview_interaction_status.hide()
        self.calibration_status.setText("Four corners selected. Review mapped coordinates, then confirm or cancel.")
        self.preview_interaction_status.setText("Four corners selected; review the calibration in Settings.")
        self.statusBar().showMessage("Four playfield corners selected; review mapping on Settings.")
        self.navigate("settings")

    def _build_calibration_draft(self) -> None:
        if len(self._calibration_points) != 4 or self._calibration_source_size is None:
            raise ValueError("select four corners from a delivered preview frame")
        width, height = self._calibration_source_size
        points = np.asarray(self._calibration_points, dtype=np.float64)
        if width <= 0 or height <= 0 or not np.isfinite(points).all():
            raise ValueError("preview geometry is invalid")
        if abs(cv2.contourArea(points.astype(np.float32))) < width * height * 0.01:
            raise ValueError("playfield corners must enclose at least 1% of the frame")
        destination = np.asarray(((0., 0.), (1., 0.), (1., 1.), (0., 1.)), dtype=np.float64)
        homography = build_homography(self._calibration_points, destination.tolist())
        self._calibration_draft = TargetFrame(
            homography=homography, reference="GUI selected playfield corners",
            image_size=(width, height), target_key="generic-playfield", scale=1.0,
            image_points=tuple(self._calibration_points),
            target_points=tuple(tuple(p) for p in destination.tolist()),
        )
        mapped = [self._calibration_draft.to_target(x, y) for x, y in self._calibration_points]
        mapped = [tuple(0.0 if abs(value) < 1e-9 else value for value in point)
                  for point in mapped]
        self.calibration_detail.setPlainText(
            "Mapped corner confirmation (source pixels -> normalized playfield):\n" +
            "\n".join(
                f"Corner {i + 1}: pixel ({px:.1f}, {py:.1f}) -> ({tx:.3f}, {ty:.3f})"
                for i, ((px, py), (tx, ty)) in enumerate(zip(self._calibration_points, mapped))))

    def confirm_calibration(self) -> None:
        draft = self._calibration_draft
        if draft is None:
            self.calibration_status.setText("No valid calibration draft to confirm.")
            return
        profile = self.calibration_profile.currentText().strip()
        if (not profile or len(profile) > 80 or
                any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for char in profile)):
            self.calibration_status.setText("Invalid profile name; use letters, numbers, '_' or '-'.")
            return
        self._loaded_calibration = TargetFrame.from_dict(draft.to_dict())
        self._loaded_calibration_profile = profile
        self._verification_results.clear()
        self.verification_results.clear()
        self._update_calibration_compatibility()
        self._calibration_draft = None
        self.confirm_calibration_button.setEnabled(False)
        self.cancel_calibration_button.setEnabled(False)
        self.save_calibration_button.setEnabled(True)
        self.preview.setToolTip("")
        self.statusBar().clearMessage()
        self.calibration_status.setText("Calibration confirmed in memory. Save to persist this profile.")
        self.preview_interaction_status.setText("No preview selection active.")
        self.cancel_preview_selection_button.setEnabled(False)
        self.cancel_preview_selection_button.hide()
        self.preview_interaction_status.hide()

    def cancel_calibration(self) -> None:
        self._calibration_points.clear()
        self._calibration_draft = None
        self._calibration_source_size = None
        self._verification_capture_active = False
        self.preview.clear_feedback()
        self.confirm_calibration_button.setEnabled(False)
        self.cancel_calibration_button.setEnabled(False)
        self.cancel_preview_selection_button.setEnabled(False)
        self.cancel_preview_selection_button.hide()
        self.preview_interaction_status.hide()
        self.verify_reference_button.setText("Select independent point in preview")
        self.preview.setToolTip("")
        self.preview_interaction_status.setText("Playfield corner selection cancelled; saved profile is unchanged.")
        self.statusBar().clearMessage()
        self.calibration_status.setText("Calibration draft cancelled; saved profile is unchanged.")

    def start_live_events(self) -> None:
        """Start the existing asynchronous preview and generic event source."""
        if self._live_events_active:
            return
        self._live_events_active = True
        if self._preview_metrics is not None:
            self._preview_metrics.set_phase("recording")
        self._live_events_stopping = False
        self._live_events_owns_preview = self._worker is None
        self._optical_detector = LaserDetector()
        self.live_events_start_button.setEnabled(False)
        self.live_events_stop_button.setEnabled(True)
        self.live_event_status.setText("Starting: waiting for camera and event source.")
        self._live_event_timer.start()
        event_worker = InputEventWorker(self._input_event_source, self)
        self._input_event_worker = event_worker
        event_worker.finished.connect(self._input_event_worker_finished)
        event_worker.start()
        if self._worker is None:
            self.start_preview()
        else:
            if not self._preview_timer.isActive():
                self._preview_timer.start()
            state = "Running" if self._capture_state == "Capturing" else "Starting"
            self.live_event_status.setText(f"{state}: reusing the active camera preview.")
        if self._worker is None:
            self._live_events_active = False
            self._live_event_timer.stop()
            event_worker.stop()
            self._live_events_owns_preview = False
            self.live_event_status.setText(
                "Error: camera preview could not start; check the selected settings.")
            self.live_events_start_button.setEnabled(True)
            self.live_events_stop_button.setEnabled(False)
            self._finish_live_event_shutdown_if_ready()

    def stop_live_events(self) -> None:
        """Stop polling immediately and defer control restoration until release."""
        if not self._live_events_active and self._worker is None:
            self.live_events_start_button.setEnabled(True)
            self.live_events_stop_button.setEnabled(False)
            return
        self._live_events_active = False
        if self._preview_metrics is not None:
            self._preview_metrics.set_phase("idle")
        self._live_events_stopping = True
        self._live_event_timer.stop()
        try:
            event_worker = self._input_event_worker
            if event_worker is not None and event_worker.isRunning():
                event_worker.stop()
        except RuntimeError:
            self.live_event_status.setText("Input event source shutdown failed.")
        self.live_events_start_button.setEnabled(False)
        self.live_events_stop_button.setEnabled(False)
        self.live_event_status.setText("Stopping live events; waiting for camera release.")
        if self._live_events_owns_preview:
            self.stop_preview()
        self._finish_live_event_shutdown_if_ready()

    def clear_live_events(self) -> None:
        self._live_event_history.clear()
        self._live_event_count = 0
        self.live_event_history.clear()
        self.live_event_count.setText("Event count: 0")

    def start_general_session(self) -> None:
        self._session_clock.start()
        self.session_result.setText("Session running; no completed result yet.")
        self.session_copy_button.setEnabled(False)
        self._session_display_timer.start()
        self._refresh_session_clock()

    def pause_general_session(self) -> None:
        self._session_clock.pause()
        self._refresh_session_clock()

    def resume_general_session(self) -> None:
        self._session_clock.resume()
        self._session_display_timer.start()
        self._refresh_session_clock()

    def finish_general_session(self) -> None:
        self._session_clock.finish()
        self._session_display_timer.stop()
        self._refresh_session_clock()
        self._present_session_result()

    def cancel_general_session(self) -> None:
        self._session_clock.cancel()
        self._session_display_timer.stop()
        self._refresh_session_clock()
        self._present_session_result()

    def reset_general_session(self) -> None:
        if self._session_clock.state in {"running", "paused"}:
            self._session_clock.cancel()
        self._session_clock = SessionClock()
        self._session_display_timer.stop()
        self.session_result.setText("No completed session.")
        self.session_copy_button.setEnabled(False)
        self._refresh_session_clock()

    def _present_session_result(self) -> None:
        summary = self._session_clock.result_summary
        if summary is None:
            self.session_result.setText("No completed session.")
            self.session_copy_button.setEnabled(False)
        else:
            self.session_result.setText(summary)
            self.session_copy_button.setEnabled(True)

    def copy_session_summary(self) -> None:
        summary = self._session_clock.result_summary
        if summary is None:
            return
        QApplication.clipboard().setText(summary)

    def _refresh_session_clock(self) -> None:
        clock = self._session_clock
        self.session_clock_status.setText(
            f"Session: {clock.state} | Elapsed: {clock.elapsed:.1f} s | Events: {clock.event_count}")
        active = clock.state in {"running", "paused"}
        self.session_start_button.setEnabled(not active)
        self.session_pause_button.setEnabled(clock.state == "running")
        self.session_resume_button.setEnabled(clock.state == "paused")
        self.session_finish_button.setEnabled(active)
        self.session_cancel_button.setEnabled(active)
        self.session_reset_button.setEnabled(clock.state != "idle")

    def record_input_event(self, event: InputEvent) -> None:
        """Append a generic synthetic/source event to bounded GUI history."""
        if not isinstance(event, InputEvent):
            raise TypeError("event source must return InputEvent records")
        if not math.isfinite(event.timestamp):
            raise ValueError("event timestamp must be finite")
        stamp = f"{event.timestamp:.3f}"
        detail = " ".join(str(event.detail).split())[:160]
        line = f"{stamp} | {event.kind[:48]}" + (f" | {detail}" if detail else "")
        self._live_event_history.append(line)
        self._live_event_count += 1
        self._session_clock.add_event()
        self.live_event_history.setPlainText("\n".join(self._live_event_history))
        self.live_event_count.setText(f"Event count: {self._live_event_count}")

    def _poll_live_events(self) -> None:
        if not self._live_events_active:
            return
        try:
            event_worker = self._input_event_worker
            events = event_worker.latest_events(25) if event_worker is not None else []
            for event in events:
                self.record_input_event(event)
            if event_worker is not None and event_worker.error:
                self.live_event_status.setText(event_worker.error)
                self.stop_live_events()
        except (TypeError, ValueError):
            self.live_event_status.setText("Input event source returned invalid event data.")
            self.stop_live_events()

        worker = self._worker
        if worker is None:
            self.live_event_status.setText("Starting: camera worker is initializing.")
        elif worker.error:
            self.live_event_status.setText(f"Error: {worker.error}")
            self.stop_live_events()
        elif self._capture_state == "Capturing":
            self.live_event_status.setText("Running: camera and event source active.")

    def _process_optical_frame(self, frame: np.ndarray, timestamp: float) -> None:
        detector = self._optical_detector
        if detector is None:
            return
        optical = detector.push(frame, timestamp)
        if optical is None:
            return
        target_point = (self._loaded_calibration.to_target(optical.x, optical.y)
                        if self._loaded_calibration is not None
                        and self._calibration_compatible else None)
        detail = f"pixel=({optical.x:.1f},{optical.y:.1f})"
        if target_point is not None:
            detail += f" playfield=({target_point[0]:.2f},{target_point[1]:.2f}) in"
        self.record_input_event(InputEvent("optical_flash", optical.t_first, detail))

    def _input_event_worker_finished(self) -> None:
        worker = self._input_event_worker
        if worker is None:
            return
        for event in worker.latest_events(100):
            self.record_input_event(event)
        if worker.error:
            self.live_event_status.setText(worker.error)
            if self._live_events_active:
                self.stop_live_events()
        if not self._live_events_active:
            self._input_event_worker = None
            self._finish_live_event_shutdown_if_ready()

    def _finish_live_event_shutdown_if_ready(self) -> None:
        event_worker = self._input_event_worker
        if self._live_events_active or (self._live_events_owns_preview and self._worker is not None):
            return
        if event_worker is not None and event_worker.isRunning():
            return
        if event_worker is not None:
            self._input_event_worker = None
        self._live_events_stopping = False
        self._live_events_owns_preview = False
        self.live_events_start_button.setEnabled(True)
        self.live_events_stop_button.setEnabled(False)
        if self.live_event_status.text().startswith("Stopping"):
            self.live_event_status.setText("Live events stopped.")

    def open_selected_session(self, *_args) -> None:
        item = self.session_list.currentItem()
        if item is None:
            self.session_status.setText("Select a session to open.")
            return
        path = sessions_dir() / item.text()
        try:
            # Resolve and contain the selected path so a crafted list item cannot
            # make the read escape the sessions directory.
            root = sessions_dir().resolve()
            selected = path.resolve(strict=True)
            if selected.parent != root or selected.suffix.lower() != ".json":
                raise ValueError("selected record is outside the sessions folder")
            session = Session.load(selected)
        except (OSError, ValueError) as exc:
            self.session_status.setText(f"Could not open {item.text()}: {exc}")
            return
        self.session_detail.setPlainText(self._format_session(session))
        self.session_report.setPlainText(session.summary())
        self.session_status.setText(f"Opened {item.text()}.")

    def cancel_session_view(self) -> None:
        self.session_list.clearSelection()
        self.session_detail.clear()
        self.session_report.clear()
        self.session_status.setText("Session view cancelled.")

    @staticmethod
    def _format_session(session: Session) -> str:
        """Render saved record fields without changing the persisted format."""
        lines = [
            f"Block: {session.block}", f"Started: {session.started}",
            f"Finished: {session.finished or 'not recorded'}",
            f"Target: {session.target_name} ({session.scale:g} scale)",
            f"Setup: {session.setup_key}",
            f"Distance: {session.stand_distance_ft:g} ft / {session.sim_distance_yd:g} yd simulated",
            f"Summary: {session.summary()}", f"Notes: {session.notes or 'none'}", "",
        ]
        for rep in session.reps:
            timing = (f"{rep.first_shot_time:.2f}s" if rep.first_shot_time is not None
                      else "no first-shot time")
            status = "valid" if rep.valid else "discarded"
            lines.append(f"Rep {rep.index}: {status}, {timing}, {len(rep.shots)} shot(s)")
            if rep.note:
                lines.append(f"  Note: {rep.note}")
            for shot in rep.shots:
                lines.append(
                    f"  Shot {shot.index}: zone {shot.zone}, {shot.points} points, "
                    f"x={shot.x:.2f} in, y={shot.y:.2f} in, t={shot.t:.2f}s, "
                    f"paired={'yes' if shot.paired else 'no'}")
        return "\n".join(lines)

    def _set_capture_state(self, state: str) -> None:
        self._capture_state = state
        metrics = getattr(self, "_preview_metrics", None)
        if metrics is not None:
            metrics.transition(f"GUI {state.lower()}")
        camera_label = {
            "Idle": "Off", "Starting": "Opening", "Capturing": "Ready",
            "Stopping": "Stopping", "Closing": "Closing", "Stopped": "Off",
            "Failed": "Needs attention",
        }.get(state, "Needs attention")
        self.capture_status.setText(
            f"{self.camera_choice.currentText()} · {camera_label}")
        if hasattr(self, "configuration_status"):
            self._update_calibration_compatibility()
        self.statusBar().showMessage(f"Camera: {state}")

    def _update_setup_guide(self) -> None:
        if getattr(self, "_camera_selection_blocked", False):
            self.setup_guide.setText("Saved camera unavailable. Choose a camera and check its image.")
        elif not self._setup_needed:
            self.setup_guide.setText("Camera preferences: saved; calibration is separate.")
        elif self._setup_frame_seen:
            self.setup_guide.setText("Camera preview: seen. Stop preview to save preferences.")
        else:
            self.setup_guide.setText("Camera preview: check the live image.")
        self.verify_preview_button.setEnabled(
            self._setup_needed and self._setup_frame_seen and self._worker is not None
            and (not hasattr(self._worker, "isRunning") or self._worker.isRunning())
            and not self._camera_selection_blocked)

    def _diagnostics_page_changed(self, row: int) -> None:
        if row == PAGE_IDS["settings"]:
            self._refresh_diagnostics()
            self._diagnostics_timer.start()
        else:
            self._diagnostics_timer.stop()

    def _snapshot_capture_diagnostics(self) -> None:
        worker = self._worker
        if worker is None:
            return
        status = getattr(worker, "delivery_status", None)
        if not isinstance(status, tuple) or len(status) != 3:
            status = None
        size = (f"{_display_nonnegative_int(status[0])}×{_display_nonnegative_int(status[1])}"
                if status is not None else "pending")
        rate = (f"{status[2]:.1f} FPS" if status is not None
                and isinstance(status[2], (int, float)) and math.isfinite(status[2])
                else "pending")
        startup = getattr(worker, "startup_duration", None)
        startup_text = (f"{startup:.3f} s" if isinstance(startup, (int, float))
                        and math.isfinite(startup) else "pending")
        backend = _safe_backend(getattr(worker, "actual_backend", None))
        failures = _display_nonnegative_int(getattr(worker, "read_failures_total", 0))
        requested_fps = _display_nonnegative_int(getattr(worker, "fps", None))
        requested_size = (f"{_display_nonnegative_int(worker.width)}×"
                          f"{_display_nonnegative_int(worker.height)}"
                          if hasattr(worker, "width") and hasattr(worker, "height")
                          else "unknown")
        camera_identity = ("Native Qt camera selected" if backend == "QT FFMPEG" else
                           f"Camera index: {_display_nonnegative_int(getattr(worker, 'index', None))}")
        self._last_capture_diagnostics = (
            f"Status: {self._capture_state} | {camera_identity} "
            f"| Backend: {backend}\n"
            f"Requested: {requested_size} at {requested_fps} FPS | "
            f"Delivered resolution: {size} | Measured capture FPS: {rate}\n"
            f"Startup to first captured frame: {startup_text} | Read failures: {failures}"
        )
        if self._preview_metrics is not None:
            self._last_capture_diagnostics += "\n" + self._preview_metrics.report()

    def _begin_preview_metrics(self, index: int) -> None:
        """Start a new opt-in measurement period without altering capture settings."""
        if not self._measure_preview:
            self._preview_metrics = None
        else:
            if self.backend_selector.currentData() == _QT_FFMPEG:
                identity = "native Qt camera ID selected; runtime format checked"
            else:
                selection = ("verified name/index mapping at selection"
                             if self.camera_choice.currentData() is not None else
                             "explicit numeric index")
                identity = (f"{selection}; runtime identity unverified "
                            f"(camera opened by index {index})")
            self._preview_metrics = PreviewMetrics(identity)
            if self._live_events_active:
                self._preview_metrics.set_phase("recording")
        self.preview.metrics = self._preview_metrics

    def _refresh_diagnostics(self) -> None:
        if self.pages.currentIndex() != PAGE_IDS["settings"]:
            return
        self._snapshot_capture_diagnostics()
        self.diagnostic_capture.setText(self._last_capture_diagnostics)
        history = tuple(self._illumination.history)
        current = history[-1][1] if history else None
        self.illumination_current.setText(
            f"Current frame brightness: {current:.1f}/255" if current is not None
            else "Current frame brightness: waiting for frames")
        peak = self._illumination.peak_brightness
        self.illumination_peak.setText(
            f"Peak frame brightness: {peak:.1f}/255" if peak is not None
            else "Peak frame brightness: —")
        variation = self._illumination.variation
        self.illumination_variation.setText(
            f"Frame-to-frame brightness variation: {variation:.1f}/255" if variation is not None
            else "Frame-to-frame brightness variation: —")
        if current is not None:
            self.illumination_history.setValue(round(current))
            self.illumination_history.setFormat("Brightness history (newest): %v/255")
        recent = [f"{stamp:.3f}: {brightness:.1f}" for stamp, brightness in list(history)[-6:]]
        failures = self._illumination_failures_seen
        if self._worker is not None:
            worker_failures = _safe_nonnegative_int(
                getattr(self._worker, "read_failures_total", 0))
            if worker_failures is not None:
                failures = max(failures, worker_failures)
        self.illumination_timestamps.setText(
            "Capture timestamps (monotonic seconds; newest 6): "
            + (", ".join(recent) if recent else "—")
            + f" | frame-read failures: {failures}")
        lines = "\n".join(_RECENT_LOGS.recent())
        if self.diagnostic_logs.toPlainText() != lines:
            self.diagnostic_logs.setPlainText(lines)

    def _load_preferences(self) -> None:
        path = gui_prefs_path()
        self._gui_preferences = GuiPreferences()
        self._migration_needed = False
        self._new_selection_schema = False
        try:
            prefs = load_gui_preferences(path)
            if path.exists():
                self._new_selection_schema = "target" in json.loads(
                    path.read_text(encoding="utf-8"))
            if prefs.backend == _DSHOW_MJPG and platform.system() != "Windows":
                raise ValueError("DirectShow preference is unavailable on this platform")
            self._apply_preferences(prefs)
            self._setup_needed = not prefs.setup_confirmed or prefs.camera_label is None
        except ValueError:
            _LOG.warning("GUI preferences ignored; inspect gui.json")
            self.preferences_status.setText("GUI preferences ignored; inspect gui.json.")
            self._setup_needed = True
        self._update_setup_guide()

    def _apply_preferences(self, prefs: GuiPreferences) -> None:
        self._gui_preferences = prefs
        self._applying_preferences = True
        self.camera_choice.setCurrentIndex(0)
        self.camera_index.setValue(prefs.camera_index)
        self._pending_camera_identity = (
            prefs.camera_index, prefs.camera_label, prefs.camera_stable_id
        ) if prefs.camera_label is not None and prefs.backend != _QT_FFMPEG else None
        self.backend_selector.setCurrentIndex(self.backend_selector.findData(prefs.backend))
        for row in range(self.resolution_selector.count()):
            if tuple(self.resolution_selector.itemData(row)) == (prefs.width, prefs.height):
                self.resolution_selector.setCurrentIndex(row)
                break
        self.fps_selector.setCurrentIndex(self.fps_selector.findData(prefs.fps))
        if not getattr(self, "_initializing_interface", False):
            self.refresh_home_references(
                selected=prefs.target or f"builtin:{next(iter(TARGETS))}")
            self.refresh_camera_devices()
        self._applying_preferences = False
        if prefs.window_geometry is not None:
            rect = QRect(*prefs.window_geometry)
            if any(screen.availableGeometry().intersects(rect)
                   for screen in QApplication.screens()):
                self.setGeometry(rect)
            else:
                self.preferences_status.setText("Saved window position is off screen; using default.")
        if prefs.window_maximized:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        else:
            if self.isMaximized():
                self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMaximized)
            if self.isVisible():
                QTimer.singleShot(0, self._keep_window_on_screen)

    def save_preferences(self, *, confirm_setup: bool = False) -> bool:
        if self._worker is not None:
            return False
        try:
            prefs = self._selected_preferences(include_geometry=True,
                                               confirm_setup=confirm_setup)
            save_gui_preferences(gui_prefs_path(), prefs)
            self._gui_preferences = prefs
        except (OSError, ValueError):
            _LOG.warning("Could not save GUI preferences; check file permissions")
            self.preferences_status.setText("Could not save GUI preferences; check file permissions.")
            return False
        self.preferences_status.setText("GUI preferences saved.")
        return True

    def _selected_preferences(self, *, include_geometry: bool = False,
                              confirm_setup: bool = False) -> GuiPreferences:
        width, height = self.resolution_selector.currentData()
        window_rect = self.normalGeometry() if self.isMaximized() else QRect(
            self.x(), self.y(), self.width(), self.height())
        prefs = GuiPreferences(
            camera_index=(self.camera_index.value() if self.backend_selector.currentData() == _QT_FFMPEG
                          or self.camera_choice.currentData() in (None, "missing")
                          else self.camera_choice.currentData()),
            backend=self.backend_selector.currentData(), width=width, height=height,
            fps=self.fps_selector.currentData(),
            window_geometry=(window_rect.x(), window_rect.y(),
                             window_rect.width(), window_rect.height())
            if include_geometry else self._gui_preferences.window_geometry,
            window_maximized=self.isMaximized() if include_geometry else self._gui_preferences.window_maximized,
            target=self.home_reference.currentData() or self._gui_preferences.target,
            camera_label=(self._gui_preferences.camera_label
                          if self.camera_choice.currentData() == "missing" else
                          self.camera_choice.currentText()
                          if type(self.camera_choice.currentData()) is int
                          or (self.backend_selector.currentData() == _QT_FFMPEG
                              and isinstance(self.camera_choice.currentData(), str)) else None),
            camera_stable_id=(self._gui_preferences.camera_stable_id
                              if self.camera_choice.currentData() == "missing" else
                              self.camera_choice.currentData(
                                  Qt.ItemDataRole.UserRole.value + 1)),
            setup_confirmed=confirm_setup or (
                self._gui_preferences.setup_confirmed and not self._setup_needed),
            qt_device_id=(self._gui_preferences.qt_device_id
                          if self.camera_choice.currentData() == "missing" else
                          self.camera_choice.currentData()
                          if self.backend_selector.currentData() == _QT_FFMPEG else None),
        )
        return GuiPreferences.from_dict(prefs.to_dict())

    def confirm_setup(self) -> None:
        if (not self._setup_needed or not self._setup_frame_seen or self._worker is None
                or (hasattr(self._worker, "isRunning") and not self._worker.isRunning())
                or self._camera_selection_blocked):
            return
        try:
            preferences = self._selected_preferences(include_geometry=True, confirm_setup=True)
            save_gui_preferences(gui_prefs_path(), preferences)
        except (OSError, ValueError):
            self.preferences_status.setText("Could not save GUI preferences; check file permissions.")
            return
        self._gui_preferences = preferences
        self.preferences_status.setText("GUI preferences saved.")
        if preferences.camera_label is None:
            # Numeric fallback requires a live image check each time it is opened.
            self._setup_needed = True
            self._setup_frame_seen = False
        else:
            self._setup_needed = False
        self._update_setup_guide()

    def _choose_backup_path(self) -> None:
        if self._worker is not None:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "Back up GUI preferences", "gui-backup.json", "JSON files (*.json)")
        if filename:
            self.backup_preferences_file(Path(filename))

    def _choose_import_path(self) -> None:
        if self._worker is not None:
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Restore GUI preferences", "", "JSON files (*.json)")
        if filename:
            self.import_preferences_file(Path(filename))

    def backup_preferences_file(self, destination: Path) -> bool:
        if self._worker is not None:
            return False
        try:
            backup_gui_preferences(gui_prefs_path(), destination)
        except (OSError, ValueError):
            self.preferences_status.setText("Backup failed; saved GUI preferences were not changed.")
            return False
        self.preferences_status.setText("Saved GUI preferences backed up.")
        return True

    def import_preferences_file(self, source: Path) -> bool:
        if self._worker is not None:
            return False
        try:
            # Reject platform-specific values before writing the active file.
            prefs = load_gui_preferences(source)
            if not source.exists() or (prefs.backend == _DSHOW_MJPG
                                       and platform.system() != "Windows"):
                raise ValueError("backup is missing or unsupported on this platform")
            restore_gui_preferences(source, gui_prefs_path())
        except (OSError, ValueError):
            self.preferences_status.setText("Restore failed; current GUI preferences were kept.")
            return False
        self._apply_preferences(prefs)
        self._setup_needed = (not prefs.setup_confirmed or prefs.camera_label is None
                              or self._camera_selection_blocked)
        self._update_setup_guide()
        self.preferences_status.setText("GUI preferences restored from backup.")
        return True

    def restore_defaults(self) -> None:
        if self._worker is not None:
            return
        self._apply_preferences(GuiPreferences())
        self.resize(900, 600)
        self.move(0, 0)
        self.preferences_status.setText("Defaults restored. Click Save to keep them.")

    def _backend_changed(self) -> None:
        if self._worker is not None:
            return
        if self.backend_selector.currentData() == _DSHOW_MJPG:
            self.resolution_selector.setCurrentIndex(2)
            self.fps_selector.setCurrentIndex(0)
        self.refresh_camera_devices()

    def start_preview(self) -> None:
        if self._worker is not None:
            return
        if getattr(self, "_camera_selection_blocked", False):
            self.setup_guide.setText("Choose a camera before starting preview.")
            return
        try:
            selection = self._selected_preferences()
            if selection.backend == _DSHOW_MJPG and platform.system() != "Windows":
                raise ValueError("DirectShow preview is unavailable on this platform")
        except (TypeError, ValueError):
            self._set_capture_state("Failed")
            self.preview.setText("Unsupported preview settings; choose a listed camera format.")
            return
        self._begin_preview_metrics(selection.camera_index)
        self._set_capture_state("Starting")
        self._clear_delivered_frame_size()
        self._illumination.reset()
        self._illumination_failures_seen = 0
        self._illumination_session_active = True
        self._setup_frame_seen = False
        self._update_setup_guide()
        self.preview.setText("Starting camera…")
        backend = selection.backend
        index = selection.camera_index
        width, height, fps = selection.width, selection.height, selection.fps
        if backend == _QT_FFMPEG:
            from .qt_camera import QtMultimediaCaptureWorker
            self._worker = QtMultimediaCaptureWorker(
                selection.qt_device_id, self, width=width, height=height, fps=fps)
        elif (backend, width, height, fps) == ("default", 1280, 720, 60):
            self._worker = WebcamCaptureWorker(index, self)
        else:
            self._worker = WebcamCaptureWorker(
                index, self, backend=backend, width=width, height=height, fps=fps)
        self.delivered_format.setText(
            f"Requested: {width}×{height} at {fps} FPS | Delivered: waiting for frames")
        self._render_timed = False
        self._worker._elapsed("start_requested")
        worker = self._worker
        worker.metrics = self._preview_metrics
        worker.finished.connect(self._worker_finished_signal)
        _LOG.debug("completion receiver connected worker=%#x %s receiver_thread=%r",
                  id(worker), _thread_identity(), self.thread())
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.backend_selector.setEnabled(False)
        self.camera_choice.setEnabled(False)
        self.refresh_cameras_button.setEnabled(False)
        self.camera_index.setEnabled(False)
        self.resolution_selector.setEnabled(False)
        self.fps_selector.setEnabled(False)
        self.save_preferences_button.setEnabled(False)
        self.restore_defaults_button.setEnabled(False)
        self.backup_preferences_button.setEnabled(False)
        self.import_preferences_button.setEnabled(False)
        self._preview_timer.start()
        _LOG.info("Starting preview timer and worker for camera index %s", index)
        self._worker.start()

    def stop_preview(self) -> None:
        self._preview_timer.stop()
        worker = self._worker
        _LOG.debug("stop requested active=%r %s timer_active=%s closing=%s",
                  worker, _thread_identity(), self._preview_timer.isActive(), self._closing)
        if worker is not None:
            if worker.isRunning():
                self._set_capture_state("Closing" if self._closing else "Stopping")
                _LOG.info("Stopping preview worker")
                worker.stop()
                self.preview.setText("Stopping camera…")
                self.start_button.setEnabled(False)
                self.stop_button.setEnabled(False)
                self.backend_selector.setEnabled(False)
                self.camera_choice.setEnabled(False)
                self.camera_index.setEnabled(False)
                self.resolution_selector.setEnabled(False)
                self.fps_selector.setEnabled(False)
                self.save_preferences_button.setEnabled(False)
                self.restore_defaults_button.setEnabled(False)
                self.backup_preferences_button.setEnabled(False)
                self.import_preferences_button.setEnabled(False)
                _LOG.debug("stop returning while awaiting completion worker=%#x", id(worker))
                return
            self._set_capture_state("Failed" if worker.error else "Stopped")
            if worker.error:
                self._setup_frame_seen = False
            self._snapshot_capture_diagnostics()
            self._worker = None
            self._refresh_diagnostics()
            _LOG.debug("stop cleared already finished worker=%#x", id(worker))
        self._clear_delivered_frame_size()
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.backend_selector.setEnabled(True)
        self.camera_choice.setEnabled(True)
        self.refresh_cameras_button.setEnabled(True)
        self.camera_index.setEnabled(self.backend_selector.currentData() != _QT_FFMPEG
                                     and self.camera_choice.currentData() is None)
        self.resolution_selector.setEnabled(True)
        self.fps_selector.setEnabled(True)
        self.save_preferences_button.setEnabled(True)
        self.restore_defaults_button.setEnabled(True)
        self.backup_preferences_button.setEnabled(True)
        self.import_preferences_button.setEnabled(True)
        self._update_setup_guide()
        self.preview.clear()
        self.preview.setText("Preview stopped")
        _LOG.debug("stop restored controls timer_active=%s start_enabled=%s stop_enabled=%s",
                  self._preview_timer.isActive(), self.start_button.isEnabled(),
                  self.stop_button.isEnabled())

    def _consume_frame(self) -> None:
        worker = self._worker
        if worker is None:
            return
        frame = worker.latest_frame()
        if frame is None:
            worker_id = id(worker)
            if worker_id != self._preview_diagnostic_worker_id:
                self._preview_diagnostic_worker_id = worker_id
                self._preview_pending_since = time.monotonic()
                self._preview_pending_logged = False
                self._preview_first_frame_logged = False
            if worker.error:
                self._set_capture_state("Failed")
                self._setup_frame_seen = False
                self._update_setup_guide()
                self._preview_timer.stop()
                self.preview.setText(f"Camera error: {worker.error} Stop, check the camera, then retry.")
            elif worker.isRunning() and self.preview.text().startswith("Starting camera"):
                self.preview.setText("Initializing camera… first frame pending")
            if (worker.isRunning() and not self._preview_pending_logged
                    and self._preview_pending_since is not None
                    and time.monotonic() - self._preview_pending_since >= 2.0):
                _LOG.warning(
                    "Preview worker has delivered no frame after 2 seconds worker=%s "
                    "worker_id=%#x error=%r",
                    type(worker).__name__, worker_id, worker.error,
                )
                self._preview_pending_logged = True
            return
        worker_id = id(worker)
        if worker_id != self._preview_diagnostic_worker_id:
            self._preview_diagnostic_worker_id = worker_id
            self._preview_first_frame_logged = False
        if not self._preview_first_frame_logged:
            _LOG.info(
                "Preview first frame delivered worker=%s worker_id=%#x shape=%r dtype=%s",
                type(worker).__name__, worker_id, frame.shape, frame.dtype,
            )
            self._preview_first_frame_logged = True
        self._preview_pending_since = None
        metrics = self._preview_metrics
        gui_started = time.perf_counter() if metrics is not None else 0.0
        ctrl = getattr(self, "_simple_train", None)
        if ctrl is not None:
            if getattr(ctrl, "_frame_size", None) is None:
                h, w = frame.shape[:2]
                ctrl.set_camera_live(camera_name="preview", width=w, height=h)
            ctrl.on_frame(frame, time.time())
        if self._illumination_session_active:
            try:
                self._illumination.add_frame(frame, time.monotonic())
            except (TypeError, ValueError, cv2.error):
                _LOG.debug("Could not analyze preview brightness for delivered frame")
        height, width = frame.shape[:2]
        delivered_size = (width, height)
        if self._delivered_frame_size != delivered_size:
            self._delivered_frame_size = delivered_size
            self._update_calibration_compatibility()
        render_started = time.perf_counter() if metrics is not None else 0.0
        markers = list(self._calibration_points)
        ctrl = getattr(self, "_simple_train", None)
        display_frame = frame
        if ctrl is not None:
            # Numbered lock guide: corners already clicked.
            if getattr(ctrl.state, "phase", None) == "locking":
                markers.extend(ctrl.state.corners)
            # Live laser on the same marker path that was drawing last night.
            laser = getattr(ctrl, "last_laser_pixel", None)
            if laser is not None:
                markers.append(laser)
            # Chronological shots.
            shots = list(getattr(ctrl.state, "shot_pixels", None) or [])
            if shots:
                markers.extend(shots)
            # Project the locked IDPA zones onto the live view so alignment is visible.
            if hasattr(ctrl, "draw_overlay") and ctrl.state.lock is not None:
                try:
                    display_frame = ctrl.draw_overlay(frame)
                    self._overlay_exception_signature = None
                except Exception:
                    failure = sys.exc_info()[1]
                    failure_signature = (
                        type(failure).__name__, str(failure),
                        getattr(getattr(ctrl.state, "phase", None), "value", ctrl.state.phase),
                        getattr(ctrl, "target_key", None),
                        getattr(getattr(ctrl.state.lock, "frame", None), "target_key", None),
                    )
                    if failure_signature != self._overlay_exception_signature:
                        _LOG.exception("Preview overlay rendering failed")
                        self._overlay_exception_signature = failure_signature
                    display_frame = frame
            phase = getattr(ctrl.state.phase, "value", ctrl.state.phase)
            lock_frame = getattr(ctrl.state.lock, "frame", None)
            lock_target = getattr(lock_frame, "target_key", None)
            overlay_checkbox = getattr(self, "_simple_train_overlay_checkbox", None)
            checkbox_checked = (overlay_checkbox.isChecked()
                                if overlay_checkbox is not None else None)
            diagnostic_signature = (
                phase, bool(ctrl.state.show_overlay), bool(ctrl.state.lock),
                tuple(ctrl.state.lock_problems), len(ctrl.state.corners),
                getattr(ctrl, "target_key", None), lock_target,
                checkbox_checked, (width, height),
            )
            if diagnostic_signature != self._preview_diagnostic_signature:
                try:
                    effective_target = ctrl.target()
                    effective_identity = effective_target.spec.key
                    zone_count = len(effective_target.spec.zones)
                except Exception as exc:
                    effective_identity = f"ERROR:{type(exc).__name__}: {exc}"
                    zone_count = 0
                _LOG.info(
                    "Preview overlay state phase=%s enabled=%s lock=%s lock_problems=%r "
                    "lock_target=%r selected_target=%r effective_target=%r zones=%d "
                    "checkbox=%r corners=%d frame=%dx%d",
                    phase, bool(ctrl.state.show_overlay), bool(ctrl.state.lock),
                    tuple(ctrl.state.lock_problems), lock_target,
                    getattr(ctrl, "target_key", None), effective_identity, zone_count,
                    checkbox_checked, len(ctrl.state.corners), width, height,
                )
                self._preview_diagnostic_signature = diagnostic_signature
        self.preview.set_frame(
            display_frame, markers,
            self._calibration_source_size if markers else None,
        )
        if self._live_events_active:
            if metrics is not None:
                gui_prepared = time.perf_counter()
            self.live_event_status.setText("Running: camera and event source active.")
            self._process_optical_frame(frame, time.monotonic())
        elif metrics is not None:
            gui_prepared = time.perf_counter()
        if self._capture_state == "Starting":
            self._set_capture_state("Capturing")
        if not self._setup_frame_seen:
            self._setup_frame_seen = True
            self._update_setup_guide()
        status = getattr(worker, "delivery_status", None)
        measured = status[2] if status is not None else None
        rate = f"{measured:.1f} FPS measured" if measured is not None else "measuring FPS"
        requested_size = (f"{worker.width}×{worker.height}"
                          if hasattr(worker, "width") and hasattr(worker, "height")
                          else "unknown")
        requested_fps = getattr(worker, "fps", "unknown")
        self.delivered_format.setText(
            f"Requested: {requested_size} at {requested_fps} FPS | "
            f"Delivered: {width}×{height}, {rate}")
        if not getattr(self, "_render_timed", False):
            self._render_timed = True
            worker._elapsed("first_gui_render")
        if metrics is not None:
            ended = time.perf_counter()
            metrics.display(time.monotonic(), gui_prepared - render_started,
                            ended - gui_started)

    @Slot()
    def _worker_finished_signal(self) -> None:
        worker = self.sender()
        _LOG.debug(
            "completion slot entered %s sender=%r active=%r receiver_thread_match=%s",
            _thread_identity(), worker, self._worker, QThread.currentThread() == self.thread(),
        )
        if worker is not None:
            self._worker_finished(worker)
        else:
            _LOG.warning("completion slot early return: sender is missing")

    def _worker_finished(self, worker: WebcamCaptureWorker | None = None) -> None:
        _LOG.debug("completion handler entered %s arg=%r", _thread_identity(), worker)
        active_worker = self._worker
        completed_worker = active_worker if worker is None else worker
        if active_worker is None or completed_worker is not active_worker:
            _LOG.debug("completion handler stale/duplicate return active=%r completed=%r",
                         active_worker, completed_worker)
            return
        # Snapshot state before clearing the active reference. The finished
        # callback may be duplicated or arrive late after another session.
        error = completed_worker.error
        self._illumination_failures_seen = max(
            self._illumination_failures_seen,
            _safe_nonnegative_int(getattr(completed_worker, "read_failures_total", 0)) or 0,
        )
        self._illumination_session_active = False
        if error:
            self._setup_frame_seen = False
        frame = completed_worker.latest_frame() if not error else None
        _LOG.debug(
            "completion snapshot error=%r pending_frame=%s closing=%s timer_active=%s "
            "start_enabled=%s stop_enabled=%s",
            error, frame is not None, self._closing, self._preview_timer.isActive(),
            self.start_button.isEnabled(), self.stop_button.isEnabled(),
        )
        self._set_capture_state("Closing" if self._closing else "Failed" if error else "Stopped")
        self._snapshot_capture_diagnostics()
        self._worker = None
        self._clear_delivered_frame_size()
        if self._live_events_active or self._live_events_stopping:
            if error:
                self.live_event_status.setText(f"Error: {error}")
            elif self._live_events_active:
                self.live_event_status.setText("Stopping: camera preview ended.")
            self._live_events_active = False
            self._live_events_stopping = True
            self._live_event_timer.stop()
            try:
                event_worker = self._input_event_worker
                if event_worker is not None and event_worker.isRunning():
                    event_worker.stop()
                elif event_worker is not None:
                    self._input_event_worker = None
            except RuntimeError:
                self.live_event_status.setText("Input event source shutdown failed.")
            self._finish_live_event_shutdown_if_ready()
        self._refresh_diagnostics()
        _LOG.debug("completion cleared worker reference")
        if self._closing:
            self._closing = False
            _LOG.info("Preview worker finished; closing window")
            self.close()
            return
        # The worker has released the camera. No timer can consume another
        # frame after the reference is cleared, including one returned by an
        # in-flight read after Stop. Restore controls on every terminal path.
        self._preview_timer.stop()
        if error:
            self.preview.setText(f"Camera error: {error}")
        elif frame is None and not getattr(self, "_render_timed", False):
            self.preview.setText("Camera stopped before a frame arrived")
        else:
            self.preview.setText("Preview stopped")
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.backend_selector.setEnabled(True)
        self.camera_choice.setEnabled(True)
        self.refresh_cameras_button.setEnabled(True)
        self.camera_index.setEnabled(self.backend_selector.currentData() != _QT_FFMPEG
                                     and self.camera_choice.currentData() is None)
        self.resolution_selector.setEnabled(True)
        self.fps_selector.setEnabled(True)
        self.save_preferences_button.setEnabled(True)
        self.restore_defaults_button.setEnabled(True)
        self.backup_preferences_button.setEnabled(True)
        self.import_preferences_button.setEnabled(True)
        self._update_setup_guide()
        _LOG.info("Preview worker finished; controls restored")
        _LOG.debug("completion restored controls pending_frame_discarded=%s", frame is not None)
        _LOG.debug("completion exit active=%r timer_active=%s start_enabled=%s stop_enabled=%s",
                  self._worker, self._preview_timer.isActive(),
                  self.start_button.isEnabled(), self.stop_button.isEnabled())

    def closeEvent(self, event) -> None:  # noqa: ANN001
        self._session_display_timer.stop()
        self._generic_timer.stop()
        if self._session_clock.state in {"running", "paused"}:
            self._session_clock.cancel()
        if getattr(self, "_live_events_active", False):
            self.stop_live_events()
        worker = self._worker
        if worker is not None and worker.isRunning():
            self._closing = True
            self.stop_preview()
            event.ignore()
            return
        event_worker = getattr(self, "_input_event_worker", None)
        if event_worker is not None and event_worker.isRunning():
            event_worker.stop()
            event_worker.wait(1000)
        self._input_event_worker = None
        self.stop_preview()
        self._diagnostics_timer.stop()
        self._live_event_timer.stop()
        event.accept()


def main(argv: list[str] | None = None) -> int:
    """Create the Qt application, show the shell, and return its exit status."""
    logging.basicConfig(
        level=logging.DEBUG if os.environ.get("OPENDRYFIRE_GUI_DEBUG") == "1" else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stderr)],
        force=True,
    )
    app = QApplication.instance() or QApplication(argv or sys.argv)
    window = MainWindow()
    window.show()
    # Keep a Python reference until the event loop exits; Qt then owns normal
    # close-event and top-level window teardown behavior.
    app._opendryfire_window = window
    return app.exec()
