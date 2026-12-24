"""Optional PySide6-Essentials desktop shell with placeholder navigation."""

from __future__ import annotations

import sys
import queue
import threading
import logging
import os
import platform
import time

import cv2
import numpy as np
from PySide6.QtCore import QThread, QTimer, Qt, Slot
from PySide6.QtGui import QImage, QPixmap

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

_LOG = logging.getLogger(__name__)
_DSHOW_MJPG = "dshow_mjpg"


class DirectShowPreviewCamera:
    """GUI-only 1080p/30 MJPG preview; never changes shared Camera defaults."""

    def __init__(self, index: int) -> None:
        if platform.system() != "Windows":
            raise RuntimeError("DirectShow preview is available only on Windows")
        self.index = index
        self.stage_timings: list[tuple[str, float]] = []
        started = time.monotonic()
        self._cap = cv2.VideoCapture(index, cv2.CAP_DSHOW, [
            cv2.CAP_PROP_FRAME_WIDTH, 1920,
            cv2.CAP_PROP_FRAME_HEIGHT, 1080,
            cv2.CAP_PROP_FPS, 30,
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

    def read(self):
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return None
        if self._first_read:
            self._first_read = False
            if frame.shape[:2] != (1080, 1920):
                self.release()
                raise RuntimeError(
                    f"DirectShow delivered {frame.shape[1]}x{frame.shape[0]} "
                    "instead of 1920x1080; try the default backend"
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
    ("Camera preview", "Camera preview is not implemented yet."),
    ("Device settings", "Device settings are not implemented yet."),
    ("Preferences", "Preferences are not implemented yet."),
    ("Diagnostics", "Diagnostics are not implemented yet."),
)


class WebcamCaptureWorker(QThread):
    """Capture frames off-thread, retaining only the newest unread frame."""

    def __init__(self, index: int = 0, parent=None, backend: str = "default") -> None:
        super().__init__(parent)
        self.index = index
        self.backend = backend
        self.frames: queue.Queue = queue.Queue(maxsize=1)
        self.error: str | None = None
        self._stop_event = threading.Event()
        self.started_at = time.monotonic()
        self._first_frame_logged = False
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
            camera = (DirectShowPreviewCamera(self.index) if self.backend == _DSHOW_MJPG
                      else Camera(self.index))
            self._elapsed(f"camera_constructed duration={time.monotonic()-init_started:.3f}s")
            try:
                for stage, duration in camera.stage_timings:
                    self._elapsed(f"{stage} duration={duration:.3f}s")
                info = camera.info
                self._elapsed(f"backend_initialized backend={info.backend!r} "
                              f"size={info.width}x{info.height}")
                _LOG.info("Preview camera opened: %s", info.summary())
            except Exception:
                _LOG.debug("Optional camera metadata unavailable", exc_info=True)
            failed_reads = 0
            while not self._stop_event.is_set():
                result = camera.read()
                if result is None:
                    failed_reads += 1
                    if failed_reads >= 30:
                        self.error = "camera returned no frames for 30 consecutive reads"
                        _LOG.error("Preview camera index %s: %s", self.index, self.error)
                        break
                    continue
                failed_reads = 0
                frame = result[0]
                if not self._first_frame_logged:
                    self._first_frame_logged = True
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
            self.error = str(exc)
            _LOG.exception("Preview worker failed for camera index %s", self.index)
        finally:
            if camera is not None:
                try:
                    camera.release()
                finally:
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
        layout = QVBoxLayout(root)
        self.navigation = QListWidget(root)
        self.pages = QStackedWidget(root)
        for title, description in PAGES:
            self.navigation.addItem(title)
            page = QWidget(self.pages)
            page_layout = QVBoxLayout(page)
            if title == "Camera preview":
                self.preview = QLabel(description, page)
                self.preview.setObjectName("cameraPreview")
                self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.preview.setMinimumSize(320, 200)
                controls = QHBoxLayout()
                self.backend_selector = QComboBox(page)
                self.backend_selector.setObjectName("previewBackend")
                self.backend_selector.addItem("Default (MSMF on Windows)", "default")
                if platform.system() == "Windows":
                    self.backend_selector.addItem("DirectShow (MJPEG 1080p/30)", _DSHOW_MJPG)
                self.start_button = QPushButton("Start preview", page)
                self.stop_button = QPushButton("Stop preview", page)
                self.stop_button.setEnabled(False)
                controls.addWidget(self.backend_selector)
                controls.addWidget(self.start_button)
                controls.addWidget(self.stop_button)
                page_layout.addWidget(self.preview, 1)
                page_layout.addLayout(controls)
                self.start_button.clicked.connect(self.start_preview)
                self.stop_button.clicked.connect(self.stop_preview)
                self._preview_timer = QTimer(self)
                self._preview_timer.setInterval(33)
                self._preview_timer.timeout.connect(self._consume_frame)
            else:
                label = QLabel(description, page)
                label.setObjectName("pageDescription")
                page_layout.addWidget(label)
            self.pages.addWidget(page)
        self.navigation.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.navigation.setCurrentRow(0)
        layout.addWidget(self.navigation)
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(root)

    def start_preview(self) -> None:
        if self._worker is not None:
            return
        self.preview.setText("Starting camera…")
        backend = self.backend_selector.currentData()
        self._worker = (WebcamCaptureWorker(0, self, backend=backend)
                        if backend == _DSHOW_MJPG else WebcamCaptureWorker(0, self))
        self._render_timed = False
        self._worker._elapsed("start_requested")
        worker = self._worker
        worker.finished.connect(self._worker_finished_signal)
        _LOG.debug("completion receiver connected worker=%#x %s receiver_thread=%r",
                  id(worker), _thread_identity(), self.thread())
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.backend_selector.setEnabled(False)
        self._preview_timer.start()
        _LOG.info("Starting preview timer and worker for camera index 0")
        self._worker.start()

    def stop_preview(self) -> None:
        self._preview_timer.stop()
        worker = self._worker
        _LOG.debug("stop requested active=%r %s timer_active=%s closing=%s",
                  worker, _thread_identity(), self._preview_timer.isActive(), self._closing)
        if worker is not None:
            if worker.isRunning():
                _LOG.info("Stopping preview worker")
                worker.stop()
                self.preview.setText("Stopping camera…")
                self.start_button.setEnabled(False)
                self.stop_button.setEnabled(False)
                self.backend_selector.setEnabled(False)
                _LOG.debug("stop returning while awaiting completion worker=%#x", id(worker))
                return
            self._worker = None
            _LOG.debug("stop cleared already finished worker=%#x", id(worker))
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.backend_selector.setEnabled(True)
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
                self._preview_timer.stop()
                self.preview.setText(f"Camera error: {worker.error}")
                self.start_button.setEnabled(True)
                self.stop_button.setEnabled(False)
            elif worker.isRunning() and self.preview.text().startswith("Starting camera"):
                self.preview.setText("Initializing camera… first frame pending")
            return
        _LOG.debug("Rendering latest preview frame")
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        image = QImage(rgb.data, width, height, rgb.strides[0],
                       QImage.Format.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(image).scaled(
            self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview.setPixmap(pixmap)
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
        frame = completed_worker.latest_frame() if not error else None
        _LOG.debug(
            "completion snapshot error=%r pending_frame=%s closing=%s timer_active=%s "
            "start_enabled=%s stop_enabled=%s",
            error, frame is not None, self._closing, self._preview_timer.isActive(),
            self.start_button.isEnabled(), self.stop_button.isEnabled(),
        )
        self._worker = None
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
        _LOG.info("Preview worker finished; controls restored")
        _LOG.debug("completion restored controls pending_frame_discarded=%s", frame is not None)
        _LOG.debug("completion exit active=%r timer_active=%s start_enabled=%s stop_enabled=%s",
                  self._worker, self._preview_timer.isActive(),
                  self.start_button.isEnabled(), self.stop_button.isEnabled())

    def closeEvent(self, event) -> None:  # noqa: ANN001
        worker = self._worker
        if worker is not None and worker.isRunning():
            self._closing = True
            self.stop_preview()
            event.ignore()
            return
        self.stop_preview()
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
