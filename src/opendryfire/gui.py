"""Optional PySide6-Essentials desktop shell and generic webcam preview."""

from __future__ import annotations

import sys
from collections import deque
from importlib.metadata import PackageNotFoundError, version
import queue
import threading
import logging
import math
import os
import platform
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, QThread, QTimer, Qt, Slot, Signal, qVersion
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QPolygonF

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QPlainTextEdit,
    QRadioButton,
    QStackedWidget,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .gui_preferences import (
    GuiPreferences, backup_gui_preferences, gui_prefs_path, load_gui_preferences,
    restore_gui_preferences, save_gui_preferences,
)
from .geometry import TargetFrame, build_homography
from .detect import LaserDetector
from .session import Session, calibration_path, sessions_dir
from .storage import atomic_write_json
from .targets import TARGETS, TargetSpec

_LOG = logging.getLogger(__name__)
_DSHOW_MJPG = "dshow_mjpg"
_BACKEND_NAMES = {"MSMF", "DSHOW", "AVFOUNDATION", "V4L2", "GSTREAMER", "FFMPEG"}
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


class CalibrationPreview(QLabel):
    """Aspect-preserving preview that maps clicks back to source pixels."""

    point_selected = Signal(float, float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.source_size: tuple[int, int] | None = None
        self._source_frame: np.ndarray | None = None
        self._markers: tuple[tuple[float, float], ...] = ()
        self._marker_source_size: tuple[int, int] | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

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

    def clear_feedback(self) -> None:
        self._markers = ()
        self._marker_source_size = None
        self._redraw()

    def _redraw(self) -> None:
        if self._source_frame is None or self.width() <= 0 or self.height() <= 0:
            return
        rgb = cv2.cvtColor(self._source_frame, cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        image = QImage(rgb.data, width, height, rgb.strides[0],
                       QImage.Format.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(image).scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        if self._markers:
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(255, 220, 0), 3))
            radius = max(7, round(min(pixmap.width(), pixmap.height()) * 0.018))
            marker_width, marker_height = self._marker_source_size or (width, height)
            if marker_width <= 0 or marker_height <= 0:
                painter.end()
                self.setPixmap(pixmap)
                return
            for number, (source_x, source_y) in enumerate(self._markers, 1):
                cx = round(source_x * pixmap.width() / marker_width)
                cy = round(source_y * pixmap.height() / marker_height)
                painter.drawEllipse(cx - radius, cy - radius, radius * 2, radius * 2)
                painter.drawText(cx + radius, cy - radius, str(number))
            painter.end()
        self.setPixmap(pixmap)

    def resizeEvent(self, event) -> None:  # noqa: ANN001
        super().resizeEvent(event)
        self._redraw()

    def mousePressEvent(self, event) -> None:  # noqa: ANN001
        pixmap = self.pixmap()
        if self.source_size is not None and pixmap is not None and pixmap.width() and pixmap.height():
            scale = min(self.width() / pixmap.width(), self.height() / pixmap.height())
            shown_w, shown_h = pixmap.width() * scale, pixmap.height() * scale
            left, top = (self.width() - shown_w) / 2, (self.height() - shown_h) / 2
            px = (event.position().x() - left) / scale
            py = (event.position().y() - top) / scale
            if 0 <= px < pixmap.width() and 0 <= py < pixmap.height():
                sw, sh = self.source_size
                self.point_selected.emit(px * sw / pixmap.width(), py * sh / pixmap.height())
        super().mousePressEvent(event)


class GeometryShapePreview(QWidget):
    """Draw an existing TargetSpec and its geometric regions without scoring."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.target_spec: TargetSpec | None = None
        self.setMinimumHeight(180)

    def set_target_spec(self, spec: TargetSpec | None) -> None:
        self.target_spec = spec
        self.update()

    def paintEvent(self, event) -> None:  # noqa: ANN001
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().color(self.backgroundRole()))
        spec = self.target_spec
        if spec is None or spec.width <= 0 or spec.height <= 0:
            painter.end()
            return

        margin = 18.0
        scale = min((self.width() - margin * 2) / spec.width,
                    (self.height() - margin * 2) / spec.height)
        if scale <= 0:
            painter.end()
            return
        center_x, center_y = self.width() / 2.0, self.height() / 2.0

        def to_point(x: float, y: float) -> QPointF:
            return QPointF(center_x + x * scale, center_y - y * scale)

        bounds = QPolygonF((
            to_point(-spec.width / 2, spec.height / 2),
            to_point(spec.width / 2, spec.height / 2),
            to_point(spec.width / 2, -spec.height / 2),
            to_point(-spec.width / 2, -spec.height / 2),
        ))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(130, 145, 160), 1.5))
        painter.drawPolygon(bounds)
        for zone in reversed(spec.zones):
            color = QColor(30, 155, 210) if zone.name == spec.primary_zone else QColor(105, 115, 125)
            painter.setPen(QPen(color, 1.5))
            if zone.kind == "rect":
                polygon = QPolygonF((
                    to_point(zone.cx - zone.w / 2, zone.cy + zone.h / 2),
                    to_point(zone.cx + zone.w / 2, zone.cy + zone.h / 2),
                    to_point(zone.cx + zone.w / 2, zone.cy - zone.h / 2),
                    to_point(zone.cx - zone.w / 2, zone.cy - zone.h / 2),
                ))
                painter.drawPolygon(polygon)
            elif zone.kind == "circle":
                point = to_point(zone.cx, zone.cy)
                radius = zone.r * scale
                painter.drawEllipse(QRectF(point.x() - radius, point.y() - radius,
                                           radius * 2, radius * 2))
            elif zone.kind == "poly":
                painter.drawPolygon(QPolygonF([to_point(x, y) for x, y in zone.poly]))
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
    ("Camera preview", "Select a camera and verify its preview."),
    ("Device settings", "First-run setup and camera selection guidance."),
    ("Preferences", "Save, back up or restore preview preferences."),
    ("Diagnostics", "Current capture status and recent GUI logs."),
    ("Sessions", "Browse saved session records."),
    ("Live Events", "View camera preview and generic input events."),
)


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
        # Observe the actual Qt signal in the emitting thread. This slot only
        # logs; the window's separate receiver handles GUI state.
        self.finished.connect(self._log_finished_emission, Qt.ConnectionType.DirectConnection)

    @Slot()
    def _log_finished_emission(self) -> None:
        _LOG.debug(
            "QThread.finished emitted worker=%#x %s pending_frames=%d error=%s stop_requested=%s",
            id(self), _thread_identity(), self.frames.qsize(), bool(self.error),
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

    def latest_frame(self):
        try:
            return self.frames.get_nowait()
        except queue.Empty:
            return None

    def run(self) -> None:
        from .camera import Camera

        camera = None
        try:
            self._elapsed("worker_run_enter")
            init_started = time.monotonic()
            _LOG.info("Preview worker opening camera index %s", self.index)
            if self.backend == _DSHOW_MJPG:
                camera = DirectShowPreviewCamera(self.index, self.width, self.height, self.fps)
            elif (self.width, self.height, self.fps) == (1280, 720, 60):
                camera = Camera(self.index)
            else:
                camera = Camera(self.index, width=self.width, height=self.height, fps=self.fps)
            self._elapsed(f"camera_constructed duration={time.monotonic()-init_started:.3f}s")
            try:
                for stage, duration in camera.stage_timings:
                    label = stage if stage in _INIT_STAGES else "initialization stage"
                    self._elapsed(f"{label} duration={duration:.3f}s")
                info = camera.info
                self.actual_backend = _safe_backend(info.backend)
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
            failed_reads = 0
            while not self._stop_event.is_set():
                result = camera.read()
                if result is None:
                    failed_reads += 1
                    self.read_failures_total += 1
                    if failed_reads >= 30:
                        self.error = "camera returned no frames for 30 consecutive reads"
                        _LOG.error("Preview camera index %s: %s", self.index, self.error)
                        break
                    self._stop_event.wait(0.03)
                    continue
                failed_reads = 0
                frame = result[0]
                now = time.monotonic()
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
                    except queue.Empty:
                        pass
                    self.frames.put_nowait(frame)
                _LOG.debug("Preview frame queued for camera index %s", self.index)
        except Exception as exc:  # surfaced for caller diagnostics
            self.error = _safe_capture_error(exc)
            _LOG.error("Preview worker failed for camera index %s: %s",
                       self.index, self.error)
        finally:
            if camera is not None:
                try:
                    camera.release()
                except Exception as exc:
                    if self.error is None:
                        self.error = "Camera release failed; disconnect and reconnect the camera before retrying."
                    _LOG.error("Preview camera index %s: %s", self.index, self.error)
                    _LOG.debug("Camera release exception type: %s", type(exc).__name__)
                else:
                    _LOG.info("Preview camera index %s released", self.index)
            _LOG.debug("Preview run exiting worker=%#x %s", id(self), _thread_identity())


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("OpenDryFire")
        self.resize(900, 600)
        self._worker: WebcamCaptureWorker | None = None
        self._closing = False
        root = QWidget(self)
        layout = QHBoxLayout(root)
        self.navigation = QListWidget(root)
        self.navigation.setFixedWidth(170)
        self.pages = QStackedWidget(root)
        for title, description in PAGES:
            self.navigation.addItem(title)
            page = QWidget(self.pages)
            page_layout = QVBoxLayout(page)
            if title == "Camera preview":
                self.camera_choice = QComboBox(page)
                self.camera_choice.setObjectName("previewCamera")
                self.camera_choice.addItem("Numeric camera index", None)
                self.camera_index = QSpinBox(page)
                self.camera_index.setObjectName("previewCameraIndex")
                self.camera_index.setRange(0, 99)
                self.discovered_devices = QLabel(page)
                self.discovered_devices.setWordWrap(True)
                try:
                    from .devices import IdentityStatus, list_devices
                    devices = list_devices()
                    unverified = []
                    for device in devices:
                        if device.identity_status == IdentityStatus.VERIFIED:
                            self.camera_choice.addItem(
                                f"{device.name} (verified index {device.index})", device.index)
                        else:
                            name = device.name
                            if device.stable_id and name.lower() in device.stable_id.lower():
                                name = "Camera (name unavailable)"
                            unverified.append(name)
                    self.discovered_devices.setText(
                        "Discovered, index unverified: " + ", ".join(unverified)
                        if unverified else "Use a numeric index if your camera is not listed.")
                except Exception:
                    _LOG.warning("Camera discovery unavailable; use a numeric index")
                    self.discovered_devices.setText(
                        "Camera discovery unavailable; use a numeric index.")
                self.camera_choice.currentIndexChanged.connect(
                    lambda: self.camera_index.setEnabled(
                        self._worker is None and self.camera_choice.currentData() is None))
                device_controls = QHBoxLayout()
                device_controls.addWidget(self.camera_choice)
                device_controls.addWidget(self.camera_index)
                page_layout.addLayout(device_controls)
                page_layout.addWidget(self.discovered_devices)
                self.setup_guide = QLabel(page)
                self.setup_guide.setObjectName("setupGuide")
                self.setup_guide.setWordWrap(True)
                page_layout.addWidget(self.setup_guide)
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
                page_layout.addLayout(format_controls)
                self.delivered_format = QLabel("Delivered: waiting for frames", page)
                self.delivered_format.setObjectName("deliveredFormat")
                page_layout.addWidget(self.delivered_format)
                self.capture_status = QLabel("Status: Idle", page)
                self.capture_status.setObjectName("captureStatus")
                page_layout.addWidget(self.capture_status)
                self.preview = CalibrationPreview(page)
                self.preview.setText(description)
                self.preview.setObjectName("cameraPreview")
                self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.preview.setMinimumSize(320, 200)
                self.preview.point_selected.connect(self._calibration_point_clicked)
                controls = QHBoxLayout()
                self.backend_selector = QComboBox(page)
                self.backend_selector.setObjectName("previewBackend")
                self.backend_selector.addItem("Default (MSMF on Windows)", "default")
                if platform.system() == "Windows":
                    self.backend_selector.addItem("DirectShow (MJPEG)", _DSHOW_MJPG)
                    self.backend_selector.currentIndexChanged.connect(self._backend_changed)
                self.start_button = QPushButton("Start preview", page)
                self.stop_button = QPushButton("Stop preview", page)
                self.stop_button.setEnabled(False)
                self.verify_preview_button = QPushButton("Confirm preview and save setup", page)
                self.verify_preview_button.setEnabled(False)
                controls.addWidget(self.backend_selector)
                controls.addWidget(self.start_button)
                controls.addWidget(self.stop_button)
                page_layout.addWidget(self.preview, 1)
                page_layout.addLayout(controls)
                page_layout.addWidget(self.verify_preview_button)
                self.start_button.clicked.connect(self.start_preview)
                self.stop_button.clicked.connect(self.stop_preview)
                self.verify_preview_button.clicked.connect(self.confirm_setup)
                self._preview_timer = QTimer(self)
                self._preview_timer.setInterval(33)
                self._preview_timer.timeout.connect(self._consume_frame)
            else:
                label = QLabel(description, page)
                label.setObjectName("pageDescription")
                page_layout.addWidget(label)
                if title == "Preferences":
                    self.save_preferences_button = QPushButton("Save", page)
                    self.restore_defaults_button = QPushButton("Restore Defaults", page)
                    self.backup_preferences_button = QPushButton("Back up saved preferences", page)
                    self.import_preferences_button = QPushButton("Restore from backup", page)
                    self.preferences_status = QLabel("GUI preferences are saved separately.", page)
                    page_layout.addWidget(self.save_preferences_button)
                    page_layout.addWidget(self.restore_defaults_button)
                    page_layout.addWidget(self.backup_preferences_button)
                    page_layout.addWidget(self.import_preferences_button)
                    page_layout.addWidget(self.preferences_status)
                    self.save_preferences_button.clicked.connect(self.save_preferences)
                    self.restore_defaults_button.clicked.connect(self.restore_defaults)
                    self.backup_preferences_button.clicked.connect(self._choose_backup_path)
                    self.import_preferences_button.clicked.connect(self._choose_import_path)
                elif title == "Device settings":
                    self.setup_steps = QLabel(
                        "1. Open Camera preview and select a verified camera or numeric index.\n"
                        "2. Choose a backend and format, then Start preview.\n"
                        "3. Check the image and delivered format, then Stop preview.\n"
                        "4. Confirm preview to save the GUI setup.", page)
                    self.setup_steps.setWordWrap(True)
                    self.open_preview_button = QPushButton("Open camera preview", page)
                    self.open_preview_button.clicked.connect(lambda: self.navigation.setCurrentRow(0))
                    self.calibration_profile = QComboBox(page)
                    self.calibration_profile.setEditable(True)
                    self.calibration_profile.setObjectName("calibrationProfile")
                    self.calibration_profile.addItem("default")
                    self.calibration_profile.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                    self.shape_group = QGroupBox("Geometric shape preview", page)
                    shape_layout = QVBoxLayout(self.shape_group)
                    self.shape_selector = QComboBox(self.shape_group)
                    self.shape_selector.setObjectName("geometricShapeSelector")
                    for key, spec in TARGETS.items():
                        self.shape_selector.addItem(spec.name, key)
                    self.shape_preview = GeometryShapePreview(self.shape_group)
                    self.shape_selector.currentIndexChanged.connect(self._shape_selection_changed)
                    shape_layout.addWidget(self.shape_selector)
                    shape_layout.addWidget(self.shape_preview)
                    self.shape_selector.setCurrentIndex(0)
                    self._shape_selection_changed(0)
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
                    self.load_calibration_button.clicked.connect(self.load_calibration)
                    self.save_calibration_button.clicked.connect(self.save_calibration)
                    self.begin_calibration_button.clicked.connect(self.begin_calibration)
                    self.confirm_calibration_button.clicked.connect(self.confirm_calibration)
                    self.cancel_calibration_button.clicked.connect(self.cancel_calibration)
                    page_layout.addWidget(self.setup_steps)
                    page_layout.addWidget(self.open_preview_button)
                    page_layout.addWidget(self.shape_group)
                    page_layout.addWidget(self.calibration_profile)
                    page_layout.addWidget(self.load_calibration_button)
                    page_layout.addWidget(self.save_calibration_button)
                    page_layout.addWidget(self.begin_calibration_button)
                    page_layout.addWidget(self.confirm_calibration_button)
                    page_layout.addWidget(self.cancel_calibration_button)
                    page_layout.addWidget(self.calibration_status)
                    page_layout.addWidget(self.calibration_detail)
                elif title == "Diagnostics":
                    self.diagnostic_versions = QLabel(_version_text(), page)
                    self.diagnostic_versions.setWordWrap(True)
                    self.diagnostic_capture = QLabel("No preview session yet.", page)
                    self.diagnostic_capture.setObjectName("diagnosticCapture")
                    self.diagnostic_capture.setWordWrap(True)
                    self.diagnostic_logs = QPlainTextEdit(page)
                    self.diagnostic_logs.setObjectName("diagnosticLogs")
                    self.diagnostic_logs.setReadOnly(True)
                    self.illumination_current = QLabel("Current frame brightness: waiting for frames", page)
                    self.illumination_peak = QLabel("Peak frame brightness: —", page)
                    self.illumination_variation = QLabel("Frame-to-frame brightness variation: —", page)
                    self.illumination_history = QProgressBar(page)
                    self.illumination_history.setRange(0, 255)
                    self.illumination_history.setFormat("Brightness history (newest): waiting")
                    self.illumination_timestamps = QLabel("Capture timestamps: —", page)
                    self.illumination_timestamps.setWordWrap(True)
                    page_layout.addWidget(self.diagnostic_versions)
                    page_layout.addWidget(self.diagnostic_capture)
                    page_layout.addWidget(self.illumination_current)
                    page_layout.addWidget(self.illumination_peak)
                    page_layout.addWidget(self.illumination_variation)
                    page_layout.addWidget(self.illumination_history)
                    page_layout.addWidget(self.illumination_timestamps)
                    page_layout.addWidget(self.diagnostic_logs, 1)
                elif title == "Sessions":
                    self.session_list = QListWidget(page)
                    self.session_list.setObjectName("sessionList")
                    self.session_detail = QPlainTextEdit(page)
                    self.session_detail.setObjectName("sessionDetail")
                    self.session_detail.setReadOnly(True)
                    self.session_status = QLabel("No sessions loaded.", page)
                    session_controls = QHBoxLayout()
                    self.refresh_sessions_button = QPushButton("Refresh", page)
                    self.open_session_button = QPushButton("Open selected session", page)
                    self.cancel_session_view_button = QPushButton("Cancel selection", page)
                    self.session_report = QPlainTextEdit(page)
                    self.session_report.setReadOnly(True)
                    session_controls.addWidget(self.refresh_sessions_button)
                    session_controls.addWidget(self.open_session_button)
                    session_controls.addWidget(self.cancel_session_view_button)
                    page_layout.addWidget(self.session_status)
                    page_layout.addWidget(self.session_list, 1)
                    page_layout.addLayout(session_controls)
                    page_layout.addWidget(self.session_detail, 2)
                    page_layout.addWidget(self.session_report)
                    self.refresh_sessions_button.clicked.connect(self.refresh_sessions)
                    self.open_session_button.clicked.connect(self.open_selected_session)
                    self.cancel_session_view_button.clicked.connect(self.cancel_session_view)
                    self.session_list.itemDoubleClicked.connect(self.open_selected_session)
                elif title == "Live Events":
                    self.live_preview = QLabel("Live event preview stopped", page)
                    self.live_preview.setObjectName("liveEventPreview")
                    self.live_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.live_preview.setMinimumSize(320, 200)
                    self.live_event_status = QLabel("Events stopped.", page)
                    self.live_event_count = QLabel("Event count: 0", page)
                    self.session_clock_status = QLabel("Session: idle | Elapsed: 0.0 s | Events: 0", page)
                    self.session_result = QLabel("No completed session.", page)
                    self.session_result.setObjectName("sessionResult")
                    self.session_result.setWordWrap(True)
                    self.live_event_history = QPlainTextEdit(page)
                    self.live_event_history.setObjectName("liveEventHistory")
                    self.live_event_history.setReadOnly(True)
                    event_controls = QHBoxLayout()
                    self.live_events_start_button = QPushButton("Start live events", page)
                    self.live_events_stop_button = QPushButton("Stop live events", page)
                    self.live_events_stop_button.setEnabled(False)
                    self.live_events_clear_button = QPushButton("Clear history", page)
                    self.session_start_button = QPushButton("Start session", page)
                    self.session_pause_button = QPushButton("Pause", page)
                    self.session_resume_button = QPushButton("Resume", page)
                    self.session_finish_button = QPushButton("Finish", page)
                    self.session_cancel_button = QPushButton("Cancel", page)
                    self.session_reset_button = QPushButton("Reset", page)
                    self.session_copy_button = QPushButton("Copy summary", page)
                    self.session_copy_button.setEnabled(False)
                    self.session_pause_button.setEnabled(False)
                    self.session_resume_button.setEnabled(False)
                    self.session_finish_button.setEnabled(False)
                    self.session_cancel_button.setEnabled(False)
                    self.session_reset_button.setEnabled(False)
                    event_controls.addWidget(self.live_events_start_button)
                    event_controls.addWidget(self.live_events_stop_button)
                    event_controls.addWidget(self.live_events_clear_button)
                    for button in (self.session_start_button, self.session_pause_button,
                                   self.session_resume_button, self.session_finish_button,
                                   self.session_cancel_button, self.session_reset_button,
                                   self.session_copy_button):
                        event_controls.addWidget(button)
                    page_layout.addWidget(self.live_preview, 2)
                    page_layout.addWidget(self.live_event_status)
                    page_layout.addWidget(self.live_event_count)
                    page_layout.addWidget(self.session_clock_status)
                    page_layout.addWidget(self.session_result)
                    page_layout.addLayout(event_controls)
                    page_layout.addWidget(self.live_event_history, 1)
                    self.live_events_start_button.clicked.connect(self.start_live_events)
                    self.live_events_stop_button.clicked.connect(self.stop_live_events)
                    self.live_events_clear_button.clicked.connect(self.clear_live_events)
                    self.session_start_button.clicked.connect(self.start_general_session)
                    self.session_pause_button.clicked.connect(self.pause_general_session)
                    self.session_resume_button.clicked.connect(self.resume_general_session)
                    self.session_finish_button.clicked.connect(self.finish_general_session)
                    self.session_cancel_button.clicked.connect(self.cancel_general_session)
                    self.session_reset_button.clicked.connect(self.reset_general_session)
                    self.session_copy_button.clicked.connect(self.copy_session_summary)
            self.pages.addWidget(page)
        self.navigation.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.navigation.setCurrentRow(0)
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
        self._session_display_timer = QTimer(self)
        self._session_display_timer.setInterval(100)
        self._session_display_timer.timeout.connect(self._refresh_session_clock)
        self._capture_state = "Idle"
        self._set_capture_state("Idle")
        self._setup_frame_seen = False
        self._setup_needed = True
        self._diagnostics_timer = QTimer(self)
        self._diagnostics_timer.setInterval(500)
        self._diagnostics_timer.timeout.connect(self._refresh_diagnostics)
        self.navigation.currentRowChanged.connect(self._diagnostics_page_changed)
        self._diagnostics_page_changed(self.navigation.currentRow())
        self._load_preferences()
        self.refresh_sessions()
        self.refresh_calibration_profiles()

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

    def _shape_selection_changed(self, _index: int) -> None:
        key = self.shape_selector.currentData()
        spec = TARGETS.get(key) if key is not None else None
        self.shape_preview.set_target_spec(spec)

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
        self.save_calibration_button.setEnabled(True)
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
        if self._worker is None or not self.preview.pixmap():
            self.calibration_status.setText("Start camera preview and wait for a frame first.")
            return
        self._calibration_points.clear()
        self.preview.set_markers(())
        self._calibration_draft = None
        self._calibration_source_size = self.preview.source_size
        self.confirm_calibration_button.setEnabled(False)
        self.cancel_calibration_button.setEnabled(True)
        self.calibration_status.setText("Click four playfield corners in order: top-left, top-right, bottom-right, bottom-left.")
        self.preview.setToolTip("Calibration selection active: click top-left, top-right, bottom-right, then bottom-left.")
        self.statusBar().showMessage("Playfield calibration active: select four ordered corners in the camera preview.")
        self.navigation.setCurrentRow(0)

    def _calibration_point_clicked(self, x: float, y: float) -> None:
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
        self.calibration_status.setText("Four corners selected. Review mapped coordinates, then confirm or cancel.")
        self.statusBar().showMessage("Four playfield corners selected; review mapping on Device settings.")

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
        self._calibration_draft = None
        self.confirm_calibration_button.setEnabled(False)
        self.cancel_calibration_button.setEnabled(False)
        self.save_calibration_button.setEnabled(True)
        self.preview.setToolTip("")
        self.statusBar().clearMessage()
        self.calibration_status.setText("Calibration confirmed in memory. Save to persist this profile.")

    def cancel_calibration(self) -> None:
        self._calibration_points.clear()
        self._calibration_draft = None
        self._calibration_source_size = None
        self.preview.clear_feedback()
        self.confirm_calibration_button.setEnabled(False)
        self.cancel_calibration_button.setEnabled(False)
        self.preview.setToolTip("")
        self.statusBar().clearMessage()
        self.calibration_status.setText("Calibration draft cancelled; saved profile is unchanged.")

    def start_live_events(self) -> None:
        """Start the existing asynchronous preview and generic event source."""
        if self._live_events_active:
            return
        self._live_events_active = True
        self._live_events_stopping = False
        self._live_events_owns_preview = self._worker is None
        self._optical_detector = LaserDetector()
        self.live_events_start_button.setEnabled(False)
        self.live_events_stop_button.setEnabled(True)
        self.live_preview.setText("Starting live camera preview…")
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
        self.navigation.setCurrentRow(5)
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
                        if self._loaded_calibration is not None else None)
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
        self.capture_status.setText(f"Status: {state}")
        self.statusBar().showMessage(f"Camera: {state}")

    def _update_setup_guide(self) -> None:
        if not self._setup_needed:
            self.setup_guide.setText("GUI setup saved. You can change the preview settings anytime.")
        elif self._setup_frame_seen:
            self.setup_guide.setText("Preview displayed. Stop the camera, then confirm to save setup.")
        else:
            self.setup_guide.setText(
                "First run: select a verified camera or numeric index, start preview, "
                "and check the image and delivered format. See Device settings for steps.")
        self.verify_preview_button.setEnabled(
            self._setup_needed and self._setup_frame_seen and self._worker is None)

    def _diagnostics_page_changed(self, row: int) -> None:
        if row == 3:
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
        self._last_capture_diagnostics = (
            f"Status: {self._capture_state} | Camera index: "
            f"{_display_nonnegative_int(getattr(worker, 'index', None))} "
            f"| Backend: {backend}\n"
            f"Requested: {requested_size} at {requested_fps} FPS | "
            f"Delivered resolution: {size} | Measured capture FPS: {rate}\n"
            f"Startup to first captured frame: {startup_text} | Read failures: {failures}"
        )

    def _refresh_diagnostics(self) -> None:
        if self.pages.currentIndex() != 3:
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
        try:
            prefs = load_gui_preferences(path)
            if prefs.backend == _DSHOW_MJPG and platform.system() != "Windows":
                raise ValueError("DirectShow preference is unavailable on this platform")
            self._apply_preferences(prefs)
            self._setup_needed = not path.exists()
        except ValueError:
            _LOG.warning("GUI preferences ignored; inspect gui.json")
            self.preferences_status.setText("GUI preferences ignored; inspect gui.json.")
            self._setup_needed = True
        self._update_setup_guide()

    def _apply_preferences(self, prefs: GuiPreferences) -> None:
        self.camera_choice.setCurrentIndex(0)
        self.camera_index.setValue(prefs.camera_index)
        self.backend_selector.setCurrentIndex(self.backend_selector.findData(prefs.backend))
        for row in range(self.resolution_selector.count()):
            if tuple(self.resolution_selector.itemData(row)) == (prefs.width, prefs.height):
                self.resolution_selector.setCurrentIndex(row)
                break
        self.fps_selector.setCurrentIndex(self.fps_selector.findData(prefs.fps))
        if prefs.window_geometry is not None:
            rect = QRect(*prefs.window_geometry)
            if any(screen.availableGeometry().intersects(rect)
                   for screen in QApplication.screens()):
                self.setGeometry(rect)
            else:
                self.preferences_status.setText("Saved window position is off screen; using default.")

    def save_preferences(self) -> bool:
        if self._worker is not None:
            return False
        try:
            prefs = self._selected_preferences(include_geometry=True)
            save_gui_preferences(gui_prefs_path(), prefs)
        except (OSError, ValueError):
            _LOG.warning("Could not save GUI preferences; check file permissions")
            self.preferences_status.setText("Could not save GUI preferences; check file permissions.")
            return False
        self.preferences_status.setText("GUI preferences saved.")
        return True

    def _selected_preferences(self, *, include_geometry: bool = False) -> GuiPreferences:
        width, height = self.resolution_selector.currentData()
        prefs = GuiPreferences(
            camera_index=(self.camera_index.value() if self.camera_choice.currentData() is None
                          else self.camera_choice.currentData()),
            backend=self.backend_selector.currentData(), width=width, height=height,
            fps=self.fps_selector.currentData(),
            window_geometry=(self.x(), self.y(), self.width(), self.height())
            if include_geometry else None,
        )
        return GuiPreferences.from_dict(prefs.to_dict())

    def confirm_setup(self) -> None:
        if not self._setup_needed or not self._setup_frame_seen or self._worker is not None:
            return
        if self.save_preferences():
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
        self._setup_needed = False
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

    def start_preview(self) -> None:
        if self._worker is not None:
            return
        try:
            selection = self._selected_preferences()
            if selection.backend == _DSHOW_MJPG and platform.system() != "Windows":
                raise ValueError("DirectShow preview is unavailable on this platform")
        except (TypeError, ValueError):
            self._set_capture_state("Failed")
            self.preview.setText("Unsupported preview settings; choose a listed camera format.")
            return
        self._set_capture_state("Starting")
        self._illumination.reset()
        self._illumination_failures_seen = 0
        self._illumination_session_active = True
        self._setup_frame_seen = False
        self._update_setup_guide()
        self.preview.setText("Starting camera…")
        backend = selection.backend
        index = selection.camera_index
        width, height, fps = selection.width, selection.height, selection.fps
        if (backend, width, height, fps) == ("default", 1280, 720, 60):
            self._worker = WebcamCaptureWorker(index, self)
        else:
            self._worker = WebcamCaptureWorker(
                index, self, backend=backend, width=width, height=height, fps=fps)
        self.delivered_format.setText(
            f"Requested: {width}×{height} at {fps} FPS | Delivered: waiting for frames")
        self._render_timed = False
        self._worker._elapsed("start_requested")
        worker = self._worker
        worker.finished.connect(self._worker_finished_signal)
        _LOG.debug("completion receiver connected worker=%#x %s receiver_thread=%r",
                  id(worker), _thread_identity(), self.thread())
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.backend_selector.setEnabled(False)
        self.camera_choice.setEnabled(False)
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
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.backend_selector.setEnabled(True)
        self.camera_choice.setEnabled(True)
        self.camera_index.setEnabled(self.camera_choice.currentData() is None)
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
            if worker.error:
                self._set_capture_state("Failed")
                self._setup_frame_seen = False
                self._update_setup_guide()
                self._preview_timer.stop()
                self.preview.setText(f"Camera error: {worker.error} Stop, check the camera, then retry.")
            elif worker.isRunning() and self.preview.text().startswith("Starting camera"):
                self.preview.setText("Initializing camera… first frame pending")
            return
        if self._illumination_session_active:
            try:
                self._illumination.add_frame(frame, time.monotonic())
            except (TypeError, ValueError, cv2.error):
                _LOG.debug("Could not analyze preview brightness for delivered frame")
        _LOG.debug("Rendering latest preview frame")
        height, width = frame.shape[:2]
        self.preview.set_frame(
            frame, self._calibration_points,
            self._calibration_source_size if self._calibration_points else None,
        )
        pixmap = self.preview.pixmap()
        if self._live_events_active:
            if pixmap is not None:
                self.live_preview.setPixmap(pixmap.scaled(
                    self.live_preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation))
            self.live_event_status.setText("Running: camera and event source active.")
            self._process_optical_frame(frame, time.monotonic())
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
        self.camera_index.setEnabled(self.camera_choice.currentData() is None)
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
