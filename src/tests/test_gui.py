import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel
from PySide6.QtCore import QEventLoop, QTimer

from opendryfire.gui import MainWindow, PAGES, WebcamCaptureWorker


@pytest.fixture(autouse=True)
def isolated_gui_state(monkeypatch, tmp_path):
    from opendryfire import devices
    from opendryfire import gui
    monkeypatch.setattr(devices, "list_devices", lambda: [])
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: tmp_path / "gui.json")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_main_window_has_placeholder_navigation_and_switches_pages(app):
    window = MainWindow()
    assert window.navigation.count() == len(PAGES) == 4
    assert [window.navigation.item(i).text() for i in range(4)] == [p[0] for p in PAGES]
    window.navigation.setCurrentRow(2)
    assert window.pages.currentIndex() == 2
    label = window.pages.currentWidget().findChild(QLabel, "pageDescription")
    assert label.text() == PAGES[2][1]
    window.close()


def test_gui_save_and_restore_defaults_without_touching_cli_config(app, monkeypatch, tmp_path):
    import json
    from opendryfire import gui

    monkeypatch.setattr(gui.platform, "system", lambda: "Windows")
    path = tmp_path / "gui.json"
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: path)
    cli_config = tmp_path / "config.json"
    cli_config.write_text('{"camera": 9}', encoding="utf-8")
    window = MainWindow()
    window.camera_index.setValue(4)
    window.backend_selector.setCurrentIndex(1)
    window.resolution_selector.setCurrentIndex(0)
    window.fps_selector.setCurrentIndex(0)
    window.resize(700, 500)
    window.save_preferences_button.click()
    assert "saved" in window.preferences_status.text().lower()
    assert json.loads(path.read_text(encoding="utf-8"))["camera_index"] == 4
    assert cli_config.read_text(encoding="utf-8") == '{"camera": 9}'
    window.close()

    restored = MainWindow()
    assert restored.camera_index.value() == 4
    assert restored.backend_selector.currentData() == "dshow_mjpg"
    assert restored.resolution_selector.currentData() == (640, 480)
    assert restored.fps_selector.currentData() == 30
    assert restored.size().width() == 700
    assert restored.size().height() == 500
    restored.restore_defaults_button.click()
    assert restored.camera_index.value() == 0
    assert restored.backend_selector.currentData() == "default"
    assert restored.resolution_selector.currentData() == (1280, 720)
    assert restored.fps_selector.currentData() == 60
    assert restored.size().width() == 900
    assert "Click Save" in restored.preferences_status.text()
    assert json.loads(path.read_text(encoding="utf-8"))["camera_index"] == 4
    restored.close()


def test_invalid_gui_preferences_show_warning_and_keep_defaults(app, monkeypatch, tmp_path):
    from opendryfire import gui

    path = tmp_path / "gui.json"
    path.write_text('{broken', encoding="utf-8")
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: path)
    window = MainWindow()
    assert window.camera_index.value() == 0
    assert window.backend_selector.currentData() == "default"
    assert "ignored" in window.preferences_status.text()
    assert path.read_text(encoding="utf-8") == '{broken'
    window.close()


def test_gui_preferences_save_failure_is_visible(app, monkeypatch, tmp_path):
    from opendryfire import gui

    def fail(*args):
        raise OSError("mock disk failure")

    monkeypatch.setattr(gui, "save_gui_preferences", fail)
    window = MainWindow()
    window.save_preferences_button.click()
    assert "mock disk failure" in window.preferences_status.text()
    assert not (tmp_path / "gui.json").exists()
    window.close()


def test_directshow_preference_on_other_platform_uses_defaults(app, monkeypatch, tmp_path):
    from opendryfire import gui
    from opendryfire.gui_preferences import GuiPreferences, save_gui_preferences

    path = tmp_path / "gui.json"
    save_gui_preferences(path, GuiPreferences(2, "dshow_mjpg", 1920, 1080, 30))
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: path)
    monkeypatch.setattr(gui.platform, "system", lambda: "Darwin")
    window = MainWindow()
    assert window.backend_selector.currentData() == "default"
    assert window.camera_index.value() == 0
    assert "ignored" in window.preferences_status.text()
    window.close()


def test_saved_window_position_off_screen_is_ignored(app, monkeypatch, tmp_path):
    from opendryfire import gui
    from opendryfire.gui_preferences import GuiPreferences, save_gui_preferences

    path = tmp_path / "gui.json"
    save_gui_preferences(path, GuiPreferences(window_geometry=(10000, 10000, 700, 500)))
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: path)
    window = MainWindow()
    assert window.size().width() == 900
    assert "off screen" in window.preferences_status.text()
    window.close()


def test_preference_controls_remain_disabled_until_worker_finishes(app, monkeypatch, tmp_path):
    from opendryfire import gui

    class QuickWorker(gui.WebcamCaptureWorker):
        def run(self):
            self._stop_event.wait(0.03)

    monkeypatch.setattr(gui, "WebcamCaptureWorker", QuickWorker)
    window = MainWindow()
    window.start_preview()
    assert not window.save_preferences_button.isEnabled()
    assert not window.restore_defaults_button.isEnabled()
    window.save_preferences()
    window.restore_defaults()
    assert not (tmp_path / "gui.json").exists()
    window.stop_preview()
    assert not window.save_preferences_button.isEnabled()
    assert _wait_for(lambda: window._worker is None)
    assert window.save_preferences_button.isEnabled()
    assert window.restore_defaults_button.isEnabled()
    window.close()


def test_capture_worker_stops_and_releases_camera(monkeypatch):
    import numpy as np
    from opendryfire import camera as camera_module

    class FakeCamera:
        released = False

        def __init__(self, index):
            self.calls = 0

        def read(self):
            self.calls += 1
            if self.calls == 1:
                return np.zeros((60, 120, 3), dtype=np.uint8), 0.0
            worker.stop()
            return None

        def release(self):
            FakeCamera.released = True

    monkeypatch.setattr(camera_module, "Camera", FakeCamera)
    worker = WebcamCaptureWorker(2)
    worker.start()
    assert worker.wait(2000)
    assert FakeCamera.released
    assert worker.latest_frame() is not None
    assert worker.latest_frame() is None


def test_capture_worker_reports_open_failure(monkeypatch):
    from opendryfire import camera as camera_module

    def fail(index):
        raise RuntimeError("mock camera failure")

    monkeypatch.setattr(camera_module, "Camera", fail)
    worker = WebcamCaptureWorker()
    worker.start()
    assert worker.wait(2000)
    assert worker.error == "mock camera failure"


def test_directshow_preview_negotiates_mjpg_and_releases(monkeypatch):
    import numpy as np
    import cv2
    from opendryfire import gui

    monkeypatch.setattr(gui.platform, "system", lambda: "Windows")
    captures = []

    class Capture:
        def __init__(self, index, backend, params):
            assert (index, backend) == (0, cv2.CAP_DSHOW)
            assert params == [cv2.CAP_PROP_FRAME_WIDTH, 1920,
                              cv2.CAP_PROP_FRAME_HEIGHT, 1080,
                              cv2.CAP_PROP_FPS, 30,
                              cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG")]
            self.released = False
            captures.append(self)

        def isOpened(self): return True
        def get(self, prop): return cv2.VideoWriter_fourcc(*"MJPG")
        def read(self): return True, np.zeros((1080, 1920, 3), dtype=np.uint8)
        def release(self): self.released = True

    monkeypatch.setattr(gui.cv2, "VideoCapture", Capture)
    camera = gui.DirectShowPreviewCamera(0)
    assert camera.read()[0].shape[:2] == (1080, 1920)
    camera.release()
    assert captures[0].released


def test_directshow_preview_uses_selected_format(monkeypatch):
    import cv2
    from opendryfire import gui

    monkeypatch.setattr(gui.platform, "system", lambda: "Windows")
    opened = []

    class Capture:
        def __init__(self, index, backend, params):
            opened.append((index, backend, params))
        def isOpened(self): return True
        def get(self, prop): return cv2.VideoWriter_fourcc(*"MJPG")
        def release(self): pass

    monkeypatch.setattr(gui.cv2, "VideoCapture", Capture)
    camera = gui.DirectShowPreviewCamera(4, 640, 480, 30)
    assert opened == [(4, cv2.CAP_DSHOW, [
        cv2.CAP_PROP_FRAME_WIDTH, 640, cv2.CAP_PROP_FRAME_HEIGHT, 480,
        cv2.CAP_PROP_FPS, 30,
        cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG")])]
    camera.release()


@pytest.mark.parametrize("fourcc,shape", [
    ("YUY2", (1080, 1920, 3)),
    ("MJPG", (720, 1280, 3)),
])
def test_directshow_preview_rejects_unverified_format_and_releases(
    monkeypatch, fourcc, shape,
):
    import numpy as np
    import cv2
    from opendryfire import gui

    monkeypatch.setattr(gui.platform, "system", lambda: "Windows")
    captures = []

    class Capture:
        def __init__(self, *args):
            self.released = False
            captures.append(self)
        def isOpened(self): return True
        def get(self, prop): return cv2.VideoWriter_fourcc(*fourcc)
        def read(self): return True, np.zeros(shape, dtype=np.uint8)
        def release(self): self.released = True

    monkeypatch.setattr(gui.cv2, "VideoCapture", Capture)
    if fourcc != "MJPG":
        with pytest.raises(RuntimeError, match="did not negotiate MJPG"):
            gui.DirectShowPreviewCamera(0)
    else:
        camera = gui.DirectShowPreviewCamera(0)
        with pytest.raises(RuntimeError, match="instead of 1920x1080"):
            camera.read()
    assert captures[0].released


def test_backend_selection_is_gui_only_and_locked_during_async_stop(app, monkeypatch):
    from opendryfire import gui

    monkeypatch.setattr(gui.platform, "system", lambda: "Windows")

    class QuickWorker(gui.WebcamCaptureWorker):
        def run(self):
            self._stop_event.wait(0.03)

    monkeypatch.setattr(gui, "WebcamCaptureWorker", QuickWorker)
    window = MainWindow()
    assert window.backend_selector.currentData() == "default"
    window.backend_selector.setCurrentIndex(1)
    window.start_preview()
    assert window._worker.backend == "dshow_mjpg"
    assert not window.backend_selector.isEnabled()
    window.stop_preview()
    assert not window.backend_selector.isEnabled()
    assert _wait_for(lambda: window._worker is None)
    assert window.backend_selector.isEnabled()
    window.close()


def test_camera_choices_separate_verified_names_from_unverified_discovery(app, monkeypatch):
    from opendryfire import devices
    monkeypatch.setattr(devices, "list_devices", lambda: [
        devices.VideoDevice(2, "Verified camera"),
        devices.VideoDevice(0, "C922 native", backend_hint="dshow",
                            identity_status=devices.IdentityStatus.UNVERIFIED,
                            stable_id="private-device-path"),
    ])
    window = MainWindow()
    assert window.camera_choice.count() == 2
    assert window.camera_choice.itemData(1) == 2
    assert "C922 native" in window.discovered_devices.text()
    assert "private-device-path" not in window.discovered_devices.text()
    assert window.camera_index.isEnabled()
    window.camera_choice.setCurrentIndex(1)
    assert not window.camera_index.isEnabled()
    window.close()


def test_preview_passes_selected_index_format_and_locks_settings(app, monkeypatch):
    from opendryfire import gui
    from opendryfire import devices

    monkeypatch.setattr(devices, "list_devices", lambda: [
        devices.VideoDevice(3, "Verified camera"),
    ])

    class QuickWorker(gui.WebcamCaptureWorker):
        def run(self):
            self._stop_event.wait(0.03)

    monkeypatch.setattr(gui, "WebcamCaptureWorker", QuickWorker)
    window = MainWindow()
    window.camera_choice.setCurrentIndex(1)
    window.resolution_selector.setCurrentIndex(0)
    window.fps_selector.setCurrentIndex(0)
    window.start_preview()
    worker = window._worker
    assert (worker.index, worker.width, worker.height, worker.fps) == (3, 640, 480, 30)
    assert all(not control.isEnabled() for control in (
        window.camera_choice, window.camera_index, window.resolution_selector,
        window.fps_selector, window.backend_selector))
    window.camera_choice.setCurrentIndex(0)
    assert not window.camera_index.isEnabled()
    window.stop_preview()
    assert not window.resolution_selector.isEnabled()
    assert _wait_for(lambda: window._worker is None)
    assert window.resolution_selector.isEnabled()
    window.camera_choice.setCurrentIndex(0)
    window.camera_index.setValue(7)
    window.start_preview()
    assert window._worker.index == 7
    window.close()
    assert _wait_for(lambda: not window.isVisible())


def test_worker_measures_delivery_rate_and_gui_shows_frame_dimensions(app, monkeypatch):
    import numpy as np
    import time
    from opendryfire import camera as camera_module

    class Camera:
        def __init__(self, index):
            self.reads = 0
        def read(self):
            self.reads += 1
            time.sleep(0.02)
            if self.reads == 3:
                worker.stop()
            return np.zeros((48, 96, 3), dtype=np.uint8), 0.0
        def release(self): pass

    monkeypatch.setattr(camera_module, "Camera", Camera)
    worker = WebcamCaptureWorker()
    worker.start()
    assert worker.wait(2000)
    assert worker.delivery_status is not None
    assert worker.delivery_status[:2] == (96, 48)
    assert worker.delivery_status[2] is not None
    window = MainWindow()
    window._worker = worker
    window._consume_frame()
    assert "Delivered: 96×48" in window.delivered_format.text()
    assert "FPS measured" in window.delivered_format.text()
    window.close()


def test_capture_worker_reports_repeated_empty_reads_and_releases(monkeypatch):
    from opendryfire import camera as camera_module

    class EmptyCamera:
        released = False
        def __init__(self, index): self.reads = 0
        @property
        def info(self):
            from types import SimpleNamespace
            return SimpleNamespace(summary=lambda: "mock camera")
        def read(self):
            self.reads += 1
            return None
        def release(self): EmptyCamera.released = True

    monkeypatch.setattr(camera_module, "Camera", EmptyCamera)
    worker = WebcamCaptureWorker()
    worker.start()
    assert worker.wait(2000)
    assert worker.error == "camera returned no frames for 30 consecutive reads"
    assert EmptyCamera.released


def test_worker_elapsed_diagnostics_are_monotonic(monkeypatch, caplog):
    caplog.set_level("INFO", logger="opendryfire.gui")
    from opendryfire.gui import WebcamCaptureWorker
    worker = WebcamCaptureWorker()
    worker._elapsed("start_requested")
    assert "preview t=" in caplog.text
    assert "event=start_requested" in caplog.text


def test_worker_logs_first_frame_once(monkeypatch, caplog):
    import numpy as np
    caplog.set_level("INFO", logger="opendryfire.gui")
    from opendryfire import camera as camera_module

    class Camera:
        def __init__(self, index): self.reads = 0
        @property
        def info(self):
            from types import SimpleNamespace
            return SimpleNamespace(summary=lambda: "mock")
        def read(self):
            self.reads += 1
            if self.reads == 4: worker.stop()
            return np.zeros((60, 120, 3), dtype=np.uint8), 0.0
        def release(self): pass

    monkeypatch.setattr(camera_module, "Camera", Camera)
    worker = WebcamCaptureWorker()
    worker.start()
    assert worker.wait(2000)
    assert caplog.text.count("event=first_successful_frame") == 1


def test_each_preview_session_resets_first_render_tracking(app):
    from opendryfire import gui
    class IdleWorker(QObject):
        finished = Signal()
        def __init__(self, *args):
            super().__init__()
            self.error = None
        def isRunning(self): return False
        def _elapsed(self, event): pass
        def start(self): pass
        def stop(self): pass
        def wait(self): return True
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(gui, "WebcamCaptureWorker", IdleWorker)
    window = MainWindow()
    window._render_timed = True
    class DoneWorker:
        error = "open failed"
        def isRunning(self): return False
        def latest_frame(self): return None
    window._worker = DoneWorker()
    window._worker_finished()
    window.start_preview()
    assert window._render_timed is False
    window.stop_preview()
    window.close()
    monkeypatch.undo()


def test_initialization_status_is_visible_while_worker_runs(app, monkeypatch):
    from opendryfire import gui
    class IdleWorker(QObject):
        finished = Signal()
        def __init__(self, *args):
            super().__init__()
            self.error = None
        def isRunning(self): return True
        def _elapsed(self, event): pass
        def start(self): pass
        def stop(self): pass
        def wait(self): return True
    monkeypatch.setattr(gui, "WebcamCaptureWorker", IdleWorker)
    window = MainWindow()
    window.start_preview()
    assert "Starting camera" in window.preview.text()
    window.stop_preview()
    window.close()


def test_preview_consumes_frame_with_aspect_preservation_and_owned_image(app, monkeypatch):
    import numpy as np
    from PySide6.QtCore import Qt
    from opendryfire.gui import WebcamCaptureWorker

    window = MainWindow()

    class FakeWorker:
        error = None
        def _elapsed(self, event): self.last_event = event
        def isRunning(self): return True
        def stop(self): self.stopped = True
        def wait(self): return True
        def latest_frame(self): return np.zeros((60, 120, 3), dtype=np.uint8)

    window._worker = FakeWorker()
    window.resize(700, 500)
    window._consume_frame()
    pixmap = window.preview.pixmap()
    assert pixmap is not None
    assert pixmap.width() / pixmap.height() == pytest.approx(2.0)
    window.close()


def test_preview_reports_worker_error(app):
    window = MainWindow()

    class FailedWorker:
        error = "camera unavailable"
        def _elapsed(self, event): self.last_event = event
        def isRunning(self): return False
        def stop(self): raise AssertionError("finished worker should not be stopped")
        def wait(self): raise AssertionError("finished worker should not be waited")
        def latest_frame(self): return None

    window._worker = FailedWorker()
    window._consume_frame()
    assert "camera unavailable" in window.preview.text()
    assert window.start_button.isEnabled()
    assert not window.stop_button.isEnabled()
    window.close()


def test_shutdown_is_safe_before_start_and_after_repeated_stop(app):
    window = MainWindow()
    window.stop_preview()
    window.stop_preview()
    window.close()


def test_shutdown_after_worker_error_is_safe_and_idempotent(app):
    window = MainWindow()

    class FailedWorker:
        error = "camera unavailable"
        def _elapsed(self, event): self.last_event = event
        def isRunning(self): return False
        def stop(self): raise AssertionError("finished worker should not be stopped")
        def wait(self): raise AssertionError("finished worker should not be waited")
        def latest_frame(self): return None

    window._worker = FailedWorker()
    window._consume_frame()
    window.stop_preview()
    window.stop_preview()
    assert window._worker is None
    window.close()


def test_worker_finished_ignores_missing_duplicate_and_stale_workers(app, monkeypatch):
    from opendryfire import gui
    window = MainWindow()
    window._worker_finished(None)
    assert window._worker is None

    class IdleWorker(QObject):
        finished = Signal()
        error = None
        def __init__(self, *args): super().__init__()
        def isRunning(self): return False
        def _elapsed(self, event): pass
        def start(self): pass
        def stop(self): pass
        def wait(self): return True
        def latest_frame(self): return None

    monkeypatch.setattr(gui, "WebcamCaptureWorker", IdleWorker)
    window.start_preview()
    old = window._worker
    window._worker_finished(old)
    assert window._worker is None
    window.start_preview()
    current = window._worker
    window._worker_finished(old)
    assert window._worker is current
    window._worker_finished(current)
    assert window._worker is None
    window._worker_finished(current)
    assert window._worker is None
    window.close()


def _wait_for(predicate, timeout_ms=1000):
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(5)
    timer.timeout.connect(lambda: loop.quit() if predicate() else None)
    QTimer.singleShot(timeout_ms, loop.quit)
    timer.start()
    loop.exec()
    timer.stop()
    return predicate()


def test_qthread_finished_event_restores_controls_asynchronously(app, monkeypatch):
    import time
    from opendryfire import gui

    class QuickWorker(gui.WebcamCaptureWorker):
        def run(self):
            self._stop_event.wait(0.03)

    monkeypatch.setattr(gui, "WebcamCaptureWorker", QuickWorker)
    window = MainWindow()
    window.start_preview()
    window.stop_preview()
    assert window._worker is not None
    assert not window.start_button.isEnabled()
    assert _wait_for(lambda: window._worker is None)
    assert window.start_button.isEnabled()
    assert window.preview.text() == "Camera stopped before a frame arrived"
    window.close()


def test_repeated_start_stop_and_async_close_complete_on_gui_thread(app, monkeypatch):
    from opendryfire import gui

    class QuickWorker(gui.WebcamCaptureWorker):
        def run(self):
            self._stop_event.wait(0.03)

    monkeypatch.setattr(gui, "WebcamCaptureWorker", QuickWorker)
    window = MainWindow()
    window.start_preview()
    first = window._worker
    window.start_preview()
    assert window._worker is first
    window.stop_preview()
    assert _wait_for(lambda: window._worker is None)
    window.start_preview()
    second = window._worker
    assert second is not first
    window.close()
    assert _wait_for(lambda: not window.isVisible())
    assert second.wait(1000)


def test_stop_with_frame_arriving_during_shutdown_restores_controls(app, monkeypatch, caplog):
    import threading
    import numpy as np
    from opendryfire import camera as camera_module

    caplog.set_level("DEBUG", logger="opendryfire.gui")
    read_entered = threading.Event()
    finish_read = threading.Event()
    released = threading.Event()

    class InFlightCamera:
        def __init__(self, index):
            assert index == 0

        def read(self):
            read_entered.set()
            if not finish_read.wait(2):
                raise RuntimeError("mock read timed out")
            return np.zeros((60, 120, 3), dtype=np.uint8), 0.0

        def release(self):
            released.set()

    monkeypatch.setattr(camera_module, "Camera", InFlightCamera)
    window = MainWindow()
    window.start_button.click()
    worker = window._worker
    try:
        assert _wait_for(read_entered.is_set)
        # Stop disables the display timer while a read is still in progress.
        window.stop_button.click()
        assert window._worker is worker
        assert not window._preview_timer.isActive()
        assert not window.start_button.isEnabled()
        assert not window.stop_button.isEnabled()

        # Model a driver returning its last frame after cancellation.
        finish_read.set()
        assert _wait_for(lambda: window._worker is None)
        assert released.is_set()

        assert "QThread.finished emitted" in caplog.text
        assert "completion slot entered" in caplog.text
        assert "receiver_thread_match=True" in caplog.text
        assert "pending_frame=True" in caplog.text
        assert "completion cleared worker reference" in caplog.text
        assert "completion restored controls pending_frame_discarded=True" in caplog.text
        assert any(r.levelname == "INFO" and "Preview worker finished; controls restored" in r.message
                   for r in caplog.records)
        emission = next(r for r in caplog.records if "QThread.finished emitted" in r.message)
        delivery = next(r for r in caplog.records if "completion slot entered" in r.message)
        assert emission.levelname == delivery.levelname == "DEBUG"
        assert emission.thread != threading.get_ident()
        assert delivery.thread == threading.get_ident()
        assert "qt_main_thread=False" in emission.message
        assert "qt_main_thread=True" in delivery.message
        assert window.start_button.isEnabled()
        assert not window.stop_button.isEnabled()
        assert not window._preview_timer.isActive()
        assert window.preview.text() == "Preview stopped"
    finally:
        finish_read.set()
        worker.stop()
        assert worker.wait(2000)
        window.close()
