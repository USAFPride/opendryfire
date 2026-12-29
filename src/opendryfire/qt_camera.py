"""Optional Qt FFmpeg camera source for the shared GUI preview contract."""

from __future__ import annotations

import base64
from collections import deque
import logging
import os
import queue
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage
# The optional production path is qualified for FFmpeg only.
os.environ["QT_MEDIA_BACKEND"] = "ffmpeg"
from PySide6.QtMultimedia import (QCamera, QMediaCaptureSession, QMediaDevices,
                                  QVideoFrame, QVideoFrameFormat, QVideoSink)

_LOG = logging.getLogger(__name__)


def encode_device_id(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_device_id(value: str) -> bytes:
    if not value or len(value) > 2048:
        raise ValueError("Qt camera identifier is invalid")
    try:
        raw = base64.b64decode(value, altchars=b"-_", validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ValueError("Qt camera identifier is invalid") from exc
    if not raw or encode_device_id(raw) != value:
        raise ValueError("Qt camera identifier is invalid")
    return raw


def available_cameras() -> list[tuple[str, str]]:
    return [(device.description(), encode_device_id(bytes(device.id())))
            for device in QMediaDevices.videoInputs()]


def select_camera(device_id: str, width: int, height: int, fps: int):
    raw_id = decode_device_id(device_id)
    matches = [device for device in QMediaDevices.videoInputs()
               if bytes(device.id()) == raw_id]
    if len(matches) != 1:
        raise ValueError("Selected Qt camera is unavailable; choose a connected camera")
    formats = [fmt for fmt in matches[0].videoFormats()
               if (fmt.resolution().width(), fmt.resolution().height()) == (width, height)
               and fmt.minFrameRate() <= fps <= fmt.maxFrameRate()]
    preference = {"Format_NV12": 0, "Format_YUYV": 1, "Format_Jpeg": 2}
    formats = [fmt for fmt in formats if fmt.pixelFormat().name in preference]
    if not formats:
        raise ValueError("Selected Qt camera does not advertise the requested size and frame rate")
    selected = min(formats, key=lambda fmt: (preference[fmt.pixelFormat().name],
                                             fmt.maxFrameRate()))
    return matches[0], selected


def frame_to_bgr(frame: QVideoFrame, width: int, height: int, pixel_format) -> np.ndarray:
    if not frame.isValid() or frame.size().width() != width or frame.size().height() != height:
        raise ValueError("Qt camera delivered an invalid frame size")
    if frame.pixelFormat() != pixel_format:
        raise ValueError("Qt camera delivered an unexpected pixel format")
    image = frame.toImage()
    if image.isNull() and pixel_format == QVideoFrameFormat.PixelFormat.Format_Jpeg:
        if not frame.map(QVideoFrame.MapMode.ReadOnly):
            raise ValueError("Qt camera JPEG frame could not be mapped")
        try:
            encoded = bytes(frame.bits(0)[:frame.mappedBytes(0)])
        finally:
            frame.unmap()
        image = QImage.fromData(encoded, "JPEG")
    if image.isNull():
        raise ValueError("Qt camera frame could not be decoded")
    image = image.convertToFormat(QImage.Format.Format_BGR888)
    if image.isNull() or (image.width(), image.height()) != (width, height):
        raise ValueError("Qt camera frame conversion changed its size")
    rows = np.frombuffer(image.constBits(), dtype=np.uint8,
                         count=image.sizeInBytes()).reshape(height, image.bytesPerLine())
    return rows[:, :width * 3].reshape(height, width, 3).copy()


class QtMultimediaCaptureWorker(QObject):
    """Main-thread Qt camera with the existing worker's bounded BGR-frame API."""

    finished = Signal()

    def __init__(self, device_id: str, parent=None, *, width: int, height: int,
                 fps: int) -> None:
        super().__init__(parent)
        self.device_id = device_id
        self.index = 0  # GUI diagnostics retain the legacy numeric field.
        self.width, self.height, self.fps = width, height, fps
        self.frames: queue.Queue[np.ndarray] = queue.Queue(maxsize=1)
        self.error: str | None = None
        self.metrics = None
        self.delivery_status: tuple[int, int, float | None] | None = None
        self._delivery_times: deque[float] = deque(maxlen=120)
        self.started_at = time.monotonic()
        self.startup_duration: float | None = None
        self.actual_backend = "Qt FFmpeg"
        self.read_failures_total = 0
        self._running = False
        self._camera = None
        self._session = None
        self._sink = None
        self._pixel_format = None

    def _elapsed(self, event: str) -> None:
        _LOG.info("preview t=%.3fs backend=qt_ffmpeg event=%s",
                  time.monotonic() - self.started_at, event)

    def isRunning(self) -> bool:
        return self._running

    def latest_frame(self):
        try:
            return self.frames.get_nowait()
        except queue.Empty:
            return None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        metrics = self.metrics
        if metrics is not None:
            metrics.open_attempts += 1
            metrics.transition("worker opening")
        try:
            device, fmt = select_camera(self.device_id, self.width, self.height, self.fps)
            self._pixel_format = fmt.pixelFormat()
            self._session = QMediaCaptureSession(self)
            self._sink = QVideoSink(self)
            self._camera = QCamera(device, self)
            self._session.setCamera(self._camera)
            self._session.setVideoSink(self._sink)
            self._camera.setCameraFormat(fmt)
            self._sink.videoFrameChanged.connect(self._on_frame)
            self._camera.errorOccurred.connect(self._on_camera_error)
            if metrics is not None:
                metrics.open_successes += 1
                metrics.backend = self.actual_backend
                metrics.format_verified_at_open = True
                metrics.transition("worker opened")
            self._camera.start()
        except Exception as exc:
            self.error = str(exc) if isinstance(exc, ValueError) else "Qt camera could not start"
            self.stop()

    def _on_camera_error(self, _code, _message: str) -> None:
        if self._running:
            self.error = "Qt camera failed or was disconnected; check the selected device"
            self.stop()

    def _on_frame(self, frame: QVideoFrame) -> None:
        if not self._running:
            return
        try:
            bgr = frame_to_bgr(frame, self.width, self.height, self._pixel_format)
        except ValueError as exc:
            self.read_failures_total += 1
            if self.metrics is not None:
                self.metrics.failed_reads += 1
            self.error = str(exc)
            QTimer.singleShot(0, self.stop)
            return
        now = time.monotonic()
        if self.metrics is not None:
            self.metrics.capture(now, (self.width, self.height))
        self._delivery_times.append(now)
        times = self._delivery_times
        measured = ((len(times) - 1) / (times[-1] - times[0])
                    if len(times) >= 2 and times[-1] > times[0] else None)
        self.delivery_status = (self.width, self.height, measured)
        if self.startup_duration is None:
            self.startup_duration = now - self.started_at
            self._elapsed("first_successful_frame")
        try:
            self.frames.put_nowait(bgr)
        except queue.Full:
            self.frames.get_nowait()
            if self.metrics is not None:
                self.metrics.replace_frame()
            self.frames.put_nowait(bgr)

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        metrics = self.metrics
        if metrics is not None:
            metrics.close_attempts += 1
            metrics.transition("worker releasing")
        camera, session, sink = self._camera, self._session, self._sink
        self._camera = self._session = self._sink = None
        try:
            if sink is not None:
                sink.videoFrameChanged.disconnect(self._on_frame)
            if camera is not None:
                camera.stop()
            if session is not None:
                session.setVideoSink(None)
                session.setCamera(None)
            if metrics is not None:
                metrics.close_successes += 1
                metrics.transition("worker released")
        except Exception:
            self.error = self.error or "Qt camera release failed"
        finally:
            for item in (camera, sink, session):
                if item is not None:
                    item.deleteLater()
            QTimer.singleShot(0, self.finished.emit)
