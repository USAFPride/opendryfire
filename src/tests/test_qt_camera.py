"""Synthetic checks for the optional Qt FFmpeg acquisition contract."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
pytest.importorskip("PySide6")
from PySide6.QtCore import QSize
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QVideoFrame
from PySide6.QtWidgets import QApplication

from opendryfire import qt_camera
from opendryfire.gui_preferences import GuiPreferences, load_gui_preferences


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_qt_identifier_and_exact_format_selection(monkeypatch):
    raw = b"native-camera-identity"
    identifier = qt_camera.encode_device_id(raw)
    assert qt_camera.decode_device_id(identifier) == raw
    with pytest.raises(ValueError, match="identifier"):
        qt_camera.decode_device_id("bad id")

    class Format:
        def __init__(self, name, size=(1280, 720), rate=30):
            self._name, self._size, self._rate = name, size, rate
        def resolution(self): return QSize(*self._size)
        def minFrameRate(self): return 5
        def maxFrameRate(self): return self._rate
        def pixelFormat(self):
            return type("Pixel", (), {"name": self._name})()

    class Device:
        def __init__(self, identity): self.identity = identity
        def id(self): return self.identity
        def videoFormats(self):
            return [Format("Format_Jpeg"), Format("Format_NV12"),
                    Format("Format_NV12", rate=60)]

    monkeypatch.setattr(qt_camera, "QMediaDevices",
                        type("Devices", (), {"videoInputs": staticmethod(
                            lambda: [Device(b"other"), Device(raw)])}))
    device, fmt = qt_camera.select_camera(identifier, 1280, 720, 30)
    assert device.id() == raw and fmt.pixelFormat().name == "Format_NV12"
    with pytest.raises(ValueError, match="unavailable"):
        qt_camera.select_camera(qt_camera.encode_device_id(b"missing"), 1280, 720, 30)
    with pytest.raises(ValueError, match="advertise"):
        qt_camera.select_camera(identifier, 1920, 1080, 30)


def test_qt_frame_conversion_owns_pixels_and_rejects_wrong_size(app):
    image = QImage(2, 1, QImage.Format.Format_RGB32)
    image.setPixel(0, 0, 0xffff0000)
    image.setPixel(1, 0, 0xff0000ff)
    frame = QVideoFrame(image)
    bgr = qt_camera.frame_to_bgr(frame, 2, 1, frame.pixelFormat())
    assert bgr.dtype == np.uint8
    assert bgr.tolist() == [[[0, 0, 255], [255, 0, 0]]]
    image.setPixel(0, 0, 0xff00ff00)
    assert bgr[0, 0].tolist() == [0, 0, 255]
    with pytest.raises(ValueError, match="size"):
        qt_camera.frame_to_bgr(frame, 3, 1, frame.pixelFormat())


def test_qt_gui_selection_persists_and_missing_id_blocks_preview(app, monkeypatch, tmp_path):
    from opendryfire import artwork, devices, gui

    monkeypatch.setattr(artwork.Path, "home", lambda: tmp_path)
    identifier = qt_camera.encode_device_id(b"sample-one")
    found = [("Sample camera", identifier)]
    monkeypatch.setattr(devices, "list_devices", lambda: [])
    monkeypatch.setattr(qt_camera, "available_cameras", lambda: found)
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(gui, "sessions_dir", lambda: tmp_path / "sessions")
    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "presets")
    first = gui.MainWindow()
    first.backend_selector.setCurrentIndex(first.backend_selector.findData("qt_ffmpeg"))
    first.camera_choice.setCurrentIndex(first.camera_choice.findData(identifier))
    assert first._selected_preferences().qt_device_id == identifier
    assert first.save_preferences()
    assert load_gui_preferences(tmp_path / "gui.json").qt_device_id == identifier
    first._worker = SimpleNamespace(actual_backend="Qt FFmpeg", delivery_status=None,
                                    startup_duration=None, read_failures_total=0,
                                    width=1280, height=720, fps=30, index=0)
    first._snapshot_capture_diagnostics()
    assert "Native Qt camera selected" in first._last_capture_diagnostics
    assert "Camera index: 0" not in first._last_capture_diagnostics
    first._worker = None
    first.close()

    second = gui.MainWindow()
    assert second.backend_selector.currentData() == "qt_ffmpeg"
    assert second.camera_choice.currentData() == identifier
    second.close()
    found.clear()
    third = gui.MainWindow()
    assert third.camera_choice.currentData() == "missing"
    assert not third.start_button.isEnabled()
    third.start_preview()
    assert third._worker is None
    third.close()


def test_qt_worker_missing_camera_finishes_without_substitution(app, monkeypatch):
    monkeypatch.setattr(qt_camera, "select_camera",
                        lambda *_args: (_ for _ in ()).throw(ValueError("Selected Qt camera is unavailable")))
    worker = qt_camera.QtMultimediaCaptureWorker(qt_camera.encode_device_id(b"gone"),
                                                  width=640, height=480, fps=30)
    finished = []
    worker.finished.connect(lambda: finished.append(True))
    worker.start()
    app.processEvents()
    assert worker.error == "Selected Qt camera is unavailable"
    assert not worker.isRunning()
    assert finished == [True]
    assert worker.latest_frame() is None


def test_qt_worker_delivers_latest_owned_frame_and_releases(app, monkeypatch):
    image = QImage(2, 1, QImage.Format.Format_RGB32)
    image.fill(0xff0000ff)
    frame = QVideoFrame(image)

    class Format:
        def pixelFormat(self): return frame.pixelFormat()

    class Camera(QObject):
        errorOccurred = Signal(object, str)
        def __init__(self, _device, parent):
            super().__init__(parent)
            self.active = False
            cameras.append(self)
        def setCameraFormat(self, _format): pass
        def start(self): self.active = True
        def stop(self): self.active = False

    class Session(QObject):
        def setCamera(self, _camera): pass
        def setVideoSink(self, _sink): pass

    class Sink(QObject):
        videoFrameChanged = Signal(QVideoFrame)
        def __init__(self, parent):
            super().__init__(parent)
            sinks.append(self)

    cameras, sinks = [], []
    monkeypatch.setattr(qt_camera, "select_camera", lambda *_args: (object(), Format()))
    monkeypatch.setattr(qt_camera, "QCamera", Camera)
    monkeypatch.setattr(qt_camera, "QMediaCaptureSession", Session)
    monkeypatch.setattr(qt_camera, "QVideoSink", Sink)
    worker = qt_camera.QtMultimediaCaptureWorker(qt_camera.encode_device_id(b"sample"),
                                                  width=2, height=1, fps=30)
    finished = []
    worker.finished.connect(lambda: finished.append(True))
    worker.start()
    assert worker.isRunning() and cameras[0].active
    sinks[0].videoFrameChanged.emit(frame)
    image.fill(0xff00ff00)
    sinks[0].videoFrameChanged.emit(QVideoFrame(image))
    assert worker.frames.qsize() == 1
    assert worker.latest_frame()[0, 0].tolist() == [0, 255, 0]
    assert worker.delivery_status[:2] == (2, 1)
    worker.stop()
    app.processEvents()
    assert not worker.isRunning() and not cameras[0].active
    assert finished == [True]


def test_qt_preferences_require_explicit_native_device():
    with pytest.raises(ValueError, match="identifier"):
        GuiPreferences.from_dict({**GuiPreferences().to_dict(), "backend": "qt_ffmpeg"})
