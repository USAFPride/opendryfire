import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel
from PySide6.QtCore import QEventLoop, QTimer

from opendryfire.gui import (
    IlluminationAnalyzer, InputEvent, MainWindow, PAGES, SessionClock, WebcamCaptureWorker,
)
from opendryfire.session import Rep, Session, ShotRecord


@pytest.fixture(autouse=True)
def isolated_gui_state(monkeypatch, tmp_path):
    from opendryfire import devices
    from opendryfire import gui
    from opendryfire import artwork
    monkeypatch.setattr(devices, "list_devices", lambda: [])
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(gui, "sessions_dir", lambda: tmp_path / "sessions")
    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "artwork-presets")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_first_run_requires_rendered_preview_before_saving_setup(app, tmp_path):
    import numpy as np

    from opendryfire.gui_preferences import load_gui_preferences

    window = MainWindow()
    assert "Camera preview" in window.setup_guide.text()
    assert not window.verify_preview_button.isEnabled()
    window.navigation.setCurrentRow(2)
    assert "select a verified camera" in window.setup_steps.text()
    window.open_preview_button.click()
    assert window.navigation.currentRow() == 0

    class FrameWorker:
        error = None
        width, height, fps = 1280, 720, 60
        delivery_status = (1280, 720, 30.0)
        def isRunning(self): return True
        def latest_frame(self): return np.zeros((20, 30, 3), dtype=np.uint8)
        def _elapsed(self, event): pass

    window._worker = FrameWorker()
    window._illumination_session_active = True
    window._consume_frame()
    assert "Camera preview: seen" in window.setup_guide.text()
    assert window.verify_preview_button.isEnabled()
    window._worker = None
    window._update_setup_guide()
    assert not window.verify_preview_button.isEnabled()
    window._worker = FrameWorker()
    window.verify_preview_button.click()
    assert load_gui_preferences(tmp_path / "gui.json").camera_index == 0
    assert window._setup_needed  # index mapping is checked again on next startup
    window._worker = None
    window.close()


def test_invalid_preview_configuration_fails_before_camera_open(app):
    window = MainWindow()
    window.resolution_selector.addItem("Unsupported", (123, 456))
    window.resolution_selector.setCurrentIndex(window.resolution_selector.count() - 1)
    window.start_preview()
    assert window._worker is None
    assert window.capture_status.text().endswith("Needs attention")
    assert "Unsupported preview settings" in window.preview.text()
    assert window.start_button.isEnabled()
    window.close()


def test_capture_error_keeps_start_locked_until_worker_completes(app):
    window = MainWindow()

    class FailingWorker:
        error = "camera unavailable"
        def latest_frame(self): return None
        def isRunning(self): return True
        def stop(self): pass

    worker = FailingWorker()
    window._worker = worker
    window.start_button.setEnabled(False)
    window._consume_frame()
    assert window.capture_status.text().endswith("Needs attention")
    assert not window.start_button.isEnabled()
    assert "check the camera" in window.preview.text()
    window._worker = None
    window.close()


def test_release_failure_is_reported_without_driver_details(monkeypatch):
    from opendryfire import camera as camera_module

    class Camera:
        stage_timings = []
        def __init__(self, index): pass
        def read(self): raise RuntimeError("driver path: private-device-id")
        def release(self): raise OSError("private-device-id")

    monkeypatch.setattr(camera_module, "Camera", Camera)
    worker = WebcamCaptureWorker()
    worker.run()
    assert worker.error == "Camera open or capture failed; check the index, connection and permissions."
    assert "private-device-id" not in worker.error


def test_failed_worker_completion_allows_another_preview(app, monkeypatch):
    from opendryfire import gui

    class FailingWorker(gui.WebcamCaptureWorker):
        def run(self):
            self.error = "camera unavailable"

    monkeypatch.setattr(gui, "WebcamCaptureWorker", FailingWorker)
    window = MainWindow()
    window.start_preview()
    assert _wait_for(lambda: window._worker is None)
    assert window.capture_status.text().endswith("Needs attention")
    assert window.start_button.isEnabled()

    class RetryWorker(gui.WebcamCaptureWorker):
        def run(self):
            self._stop_event.wait(0.02)

    monkeypatch.setattr(gui, "WebcamCaptureWorker", RetryWorker)
    window.start_preview()
    assert window._worker is not None
    window.stop_preview()
    assert _wait_for(lambda: window._worker is None)
    assert window.start_button.isEnabled()
    window.close()


def test_navigation_and_capture_status_are_visible(app):
    window = MainWindow()
    window.show()
    app.processEvents()
    assert window.navigation.width() > 170
    assert window.navigation.y() < window.pages.y()
    assert window.capture_status.text().endswith("Off")
    window._set_capture_state("Starting")
    assert window.capture_status.text().endswith("Opening")
    assert "Starting" in window.statusBar().currentMessage()
    window.close()


def test_top_navigation_stays_accessible_at_reduced_width(app):
    from PySide6.QtWidgets import QListView

    window = MainWindow()
    window.resize(400, 400)
    window.show()
    app.processEvents()
    assert window.navigation.flow() == QListView.Flow.LeftToRight
    assert window.navigation.y() < window.pages.y()
    assert window.navigation.horizontalScrollBar().maximum() > 0
    window.navigate("settings")
    app.processEvents()
    assert window.navigation.selectionModel().isSelected(window.navigation.currentIndex())
    window.navigation.scrollToItem(window.navigation.currentItem())
    app.processEvents()
    assert window.navigation.visualItemRect(window.navigation.currentItem()).intersects(
        window.navigation.viewport().rect())
    window.close()


def test_home_primary_controls_and_preview_use_available_space(app):
    from opendryfire.gui import ReferenceImagePreview

    window = MainWindow()
    window.resize(900, 600)
    window.show()
    app.processEvents()
    assert not hasattr(window, "home_shape_preview")
    assert not hasattr(window, "home_image_preview")
    assert not hasattr(window, "home_details_scroll")
    assert not hasattr(window, "open_configuration_button")
    assert not hasattr(window, "open_diagnostics_button")
    assert not hasattr(window, "home_artwork_button")
    assert not window.page_scroll_areas["Home"].isAncestorOf(window.camera_index)
    assert window.page_scroll_areas["Settings"].isAncestorOf(window.camera_index)
    assert window.page_scroll_areas["Settings"].isAncestorOf(window.discovered_devices)
    assert window.page_scroll_areas["Settings"].isAncestorOf(window.delivered_format)
    assert not window.cancel_preview_selection_button.isVisible()
    assert not window.preview_interaction_status.isVisible()
    assert "Camera" in window.capture_status.text()
    assert window.home_reference_status.text().startswith("Library geometry:")
    assert window.configuration_status.text().startswith("Calibration:")
    window.camera_index.setValue(7)
    assert "index" not in window.camera_choice.currentText().lower()
    assert len(window.findChildren(ReferenceImagePreview)) == 1
    assert window.page_scroll_areas["Home"].horizontalScrollBar().maximum() == 0
    for control in (window.camera_choice, window.refresh_cameras_button,
                    window.start_button, window.stop_button):
        assert control.parentWidget() is window.home_preview_host.parentWidget()
        assert control.geometry().bottom() < window.home_preview_host.geometry().top()
    assert not window.page_scroll_areas["Home"].isAncestorOf(window.live_events_start_button)
    assert window.page_scroll_areas["Play"].isAncestorOf(window.live_events_start_button)
    assert window.page_scroll_areas["Home"].verticalScrollBar().value() == 0
    assert window.preview.geometry().bottom() <= window.page_scroll_areas["Home"].viewport().height()
    window.zoom_in_button.click()
    assert window.preview.zoom > 1
    window.zoom_reset_button.click()
    assert window.preview.zoom == 1
    window.pan_mode_button.click()
    assert window.preview.pan_mode
    window.pan_mode_button.click()
    assert not window.preview.pan_mode
    initial_height = window.preview.height()
    window.resize(1200, 850)
    app.processEvents()
    assert window.preview.height() > initial_height
    window.resize(900, 600)
    app.processEvents()
    assert window.preview.height() <= initial_height + 1
    window.close()


def test_preview_zoom_pan_reset_only_change_display_mapping(app):
    import numpy as np
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtTest import QTest
    from opendryfire.gui import CalibrationPreview

    preview = CalibrationPreview()
    preview.resize(640, 480)
    preview.show()
    frame = np.zeros((480, 640, 3), np.uint8)
    markers = ((320.0, 240.0),)
    preview.set_frame(frame, markers)
    points = []
    preview.point_selected.connect(lambda x, y: points.append((x, y)))
    center = preview.rect().center()
    QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=center)
    assert points[-1] == pytest.approx((320, 240), abs=1)
    preview.zoom_by(2)
    assert preview._viewport_bounds()[2:] == (320, 240)
    preview.pan_by(0.1, 0)
    QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=center)
    assert points[-1] == pytest.approx((384, 240), abs=2)
    previous_center = preview.pan_center
    preview.set_pan_mode(True)
    QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=center)
    QTest.mouseMove(preview, center + QPoint(64, 0))
    QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=center + QPoint(64, 0))
    assert preview.pan_center != previous_center
    assert preview.source_size == (640, 480)
    assert np.array_equal(preview._source_frame, frame)
    assert preview._markers == markers
    preview.set_frame(frame, markers)
    assert preview.zoom == 2
    assert preview.pan_center != (0.5, 0.5)
    preview.reset_view()
    assert preview._viewport_bounds() == (0, 0, 640, 480)
    preview.set_pan_mode(False)
    QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=center)
    assert points[-1] == pytest.approx((320, 240), abs=1)
    preview.close()


def test_gui_backup_restore_rejects_invalid_file_without_changing_settings(
        app, tmp_path):
    from opendryfire.gui_preferences import load_gui_preferences

    window = MainWindow()
    window.camera_index.setValue(5)
    assert window.save_preferences()
    active = tmp_path / "gui.json"
    backup = tmp_path / "backup.json"
    assert window.backup_preferences_file(backup)
    window.camera_index.setValue(8)
    assert window.save_preferences()
    invalid = tmp_path / "invalid.json"
    invalid.write_text('{invalid', encoding="utf-8")
    assert not window.import_preferences_file(invalid)
    assert load_gui_preferences(active).camera_index == 8
    assert "kept" in window.preferences_status.text()
    assert window.import_preferences_file(backup)
    assert load_gui_preferences(active).camera_index == 5
    assert window.camera_index.value() == 5
    window.close()


def test_gui_restore_rejects_platform_incompatible_backup(app, monkeypatch, tmp_path):
    from opendryfire import gui
    from opendryfire.gui_preferences import GuiPreferences, load_gui_preferences, save_gui_preferences

    window = MainWindow()
    window.camera_index.setValue(6)
    assert window.save_preferences()
    backup = tmp_path / "windows-backup.json"
    save_gui_preferences(backup, GuiPreferences(2, "dshow_mjpg", 1920, 1080, 30))
    monkeypatch.setattr(gui.platform, "system", lambda: "Darwin")
    assert not window.import_preferences_file(backup)
    assert load_gui_preferences(tmp_path / "gui.json").camera_index == 6
    assert window.camera_index.value() == 6
    window.close()


def test_main_window_has_placeholder_navigation_and_switches_pages(app):
    window = MainWindow()
    assert window.navigation.count() == len(PAGES) == 6
    assert [window.navigation.item(i).text() for i in range(6)] == [p[0] for p in PAGES]
    window.navigation.setCurrentRow(3)
    assert window.pages.currentIndex() == 3
    label = window.pages.currentWidget().findChild(QLabel, "pageDescription")
    assert label.text() == PAGES[3][1]
    window.close()


def test_named_destinations_share_one_preview_and_keep_recording_on_play(app):
    from opendryfire.gui import PAGE_IDS, CalibrationPreview

    window = MainWindow()
    assert tuple(PAGE_IDS) == ("home", "play", "target_library", "game_library", "results", "settings")
    assert window.live_preview is window.preview
    assert len(window.findChildren(CalibrationPreview)) == 1
    assert window.home_start_recording_button is window.live_events_start_button
    window.navigate("settings")
    assert window.pages.currentIndex() == PAGE_IDS["settings"]
    window.navigate("play")
    window._start_home_recording()
    assert window.pages.currentIndex() == PAGE_IDS["play"]
    assert not window._live_events_active
    assert "confirm the live image" in window.live_event_status.text()
    window.close()


def test_home_play_navigation_keeps_selection_and_preview_state(app):
    import numpy as np
    from opendryfire.gui import PAGE_IDS

    window = MainWindow()
    window.resize(900, 600)
    window.show()
    app.processEvents()
    window.home_reference.setCurrentIndex(window.home_reference.findData("builtin:b8"))
    window.camera_index.setValue(7)
    preview = window.preview
    preview.set_frame(np.zeros((240, 320, 3), np.uint8))
    preview.zoom_by(2)
    preview.pan_by(0.1, 0.05)
    view = preview._viewport_bounds()
    assert window.page_scroll_areas["Home"].verticalScrollBar().maximum() == 0
    window.navigate("play")
    app.processEvents()
    assert window.pages.currentIndex() == PAGE_IDS["play"]
    assert preview.parentWidget() is window.play_preview_host
    for control in (window.live_events_start_button, window.live_events_stop_button,
                    window.session_start_button, window.session_clock_status,
                    window.live_event_count, window.live_event_history):
        assert window.page_scroll_areas["Play"].isAncestorOf(control)
        assert not window.page_scroll_areas["Home"].isAncestorOf(control)
    assert window.page_scroll_areas["Play"].verticalScrollBar().maximum() == 0
    assert preview._viewport_bounds() == view
    window.navigate("target_library")
    window.navigate("home")
    app.processEvents()
    assert window.preview is preview
    assert preview.parentWidget() is window.home_preview_host
    assert preview._viewport_bounds() == view
    assert window.home_reference.currentData() == "builtin:b8"
    assert window.camera_index.value() == 7
    window.close()


def test_home_and_play_remain_usable_at_reduced_window_size(app):
    window = MainWindow()
    window.resize(400, 400)
    window.show()
    app.processEvents()
    assert window.size().width() == 400
    assert window.size().height() == 400
    for page_id, control in (("home", window.start_button),
                             ("play", window.live_events_start_button)):
        window.navigate(page_id)
        app.processEvents()
        scroll = window.page_scroll_areas[window.navigation.currentItem().text()]
        assert scroll.horizontalScrollBar().maximum() == 0
        scroll.ensureWidgetVisible(control)
        app.processEvents()
        assert control.isVisible()
        assert window.preview.isVisible()
    assert window.navigation.horizontalScrollBar().maximum() > 0
    window.close()


def test_left_pan_mode_drags_by_displayed_crop_width(app):
    import numpy as np
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from opendryfire.gui import CalibrationPreview

    preview = CalibrationPreview()
    preview.resize(640, 480)
    preview.show()
    preview.set_frame(np.zeros((240, 640, 3), np.uint8))
    preview.zoom_by(2)
    preview.set_pan_mode(True)
    initial_left = preview._viewport_bounds()[0]
    shown_width = preview.pixmap().width()
    start = preview.rect().center()
    QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(preview, start + QPoint(64, 0))
    QTest.mouseMove(preview, start + QPoint(128, 0))
    QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=start + QPoint(128, 0))
    expected_shift = round(128 * 320 / shown_width)
    assert preview._viewport_bounds()[0] == pytest.approx(initial_left - expected_shift, abs=2)
    assert preview.source_size == (640, 240)
    preview.close()


def test_legacy_target_and_camera_choices_migrate_to_one_gui_file(app, monkeypatch, tmp_path):
    import json
    from opendryfire import devices
    from opendryfire.gui_preferences import load_gui_preferences

    monkeypatch.setattr(devices, "list_devices", lambda: [
        devices.VideoDevice(3, "Named camera", stable_id="device-a")])
    (tmp_path / "reference-choice.json").write_text(
        json.dumps({"version": 1, "reference": "builtin:b8"}), encoding="utf-8")
    (tmp_path / "camera-choice.json").write_text(json.dumps({
        "version": 1, "index": 3,
        "verified_label": "Named camera (verified index 3)", "stable_id": "device-a"
    }), encoding="utf-8")
    window = MainWindow()
    assert window.home_reference.currentData() == "builtin:b8"
    assert window.camera_choice.currentData() == 3
    prefs = load_gui_preferences(tmp_path / "gui.json")
    assert (prefs.target, prefs.camera_index, prefs.camera_stable_id) == (
        "builtin:b8", 3, "device-a")
    assert not prefs.setup_confirmed
    window.close()
    second = MainWindow()
    assert second.home_reference.currentData() == "builtin:b8"
    assert second.camera_choice.currentData() == 3
    second.close()


def test_unified_gui_selections_override_stale_legacy_files(app, tmp_path):
    import json
    from opendryfire.gui_preferences import GuiPreferences, save_gui_preferences

    save_gui_preferences(tmp_path / "gui.json", GuiPreferences(
        camera_index=7, target="builtin:uspsa", setup_confirmed=True))
    (tmp_path / "reference-choice.json").write_text(
        json.dumps({"version": 1, "reference": "builtin:b8"}), encoding="utf-8")
    (tmp_path / "camera-choice.json").write_text(
        json.dumps({"version": 1, "index": 3}), encoding="utf-8")
    window = MainWindow()
    assert window.home_reference.currentData() == "builtin:uspsa"
    assert window.camera_index.value() == 7
    assert window._setup_needed is True  # numeric mapping needs a fresh image check
    window.close()


def test_diagnostics_page_shows_versions_capture_metrics_and_recent_logs(app, caplog):
    import logging
    from opendryfire import gui
    caplog.set_level("INFO", logger="opendryfire.gui")

    window = MainWindow()
    assert "OpenDryFire" in window.diagnostic_versions.text()
    assert "OpenCV" in window.diagnostic_versions.text()
    assert "No preview session" in window.diagnostic_capture.text()

    class Worker:
        index = 3
        width, height, fps = 1920, 1080, 30
        actual_backend = "DSHOW"
        delivery_status = (1920, 1080, 29.9)
        startup_duration = 0.934
        read_failures_total = 2
        error = None
        def latest_frame(self): return None
        def isRunning(self): return False
        def wait(self): return True

    worker = Worker()
    window._worker = worker
    window._illumination_session_active = True
    gui._LOG.info("Preview worker opening camera index %s", 3)
    window.navigation.setCurrentRow(5)
    text = window.diagnostic_capture.text()
    assert "Camera index: 3" in text
    assert "Status: Idle" in text
    assert "Backend: DSHOW" in text
    assert "Requested: 1920×1080 at 30 FPS" in text
    assert "1920×1080" in text
    assert "29.9 FPS" in text
    assert "0.934 s" in text
    assert "Read failures: 2" in text
    assert "Preview worker opening camera index 3" in window.diagnostic_logs.toPlainText()
    window._worker_finished(worker)
    assert "Read failures: 2" in window.diagnostic_capture.text()
    assert "Status: Stopped" in window.diagnostic_capture.text()
    window.close()


def test_diagnostics_refresh_only_on_selected_page_and_retains_final_stats(app):
    window = MainWindow()
    assert not window._diagnostics_timer.isActive()

    class Worker:
        index = 1
        width, height, fps = 1280, 720, 30
        actual_backend = "MSMF"
        delivery_status = (1280, 720, 24.0)
        startup_duration = 1.2
        read_failures_total = 0
        error = None
        def latest_frame(self): return None
        def isRunning(self): return False
        def wait(self): return True

    worker = Worker()
    window._worker = worker
    window._refresh_diagnostics()
    assert "No preview session" in window.diagnostic_capture.text()
    window.navigation.setCurrentRow(5)
    assert window._diagnostics_timer.isActive()
    assert "24.0 FPS" in window.diagnostic_capture.text()
    window.navigation.setCurrentRow(0)
    assert not window._diagnostics_timer.isActive()
    worker.read_failures_total = 3
    window._refresh_diagnostics()
    assert "Read failures: 0" in window.diagnostic_capture.text()
    window._worker_finished(worker)
    window.navigation.setCurrentRow(5)
    assert "Status: Stopped" in window.diagnostic_capture.text()
    assert "Read failures: 3" in window.diagnostic_capture.text()
    window.close()


def test_illumination_analyzer_reports_brightness_variation_and_bounded_history():
    import numpy as np
    analyzer = IlluminationAnalyzer(history_size=3)
    dark = np.full((720, 1280, 3), 20, dtype=np.uint8)
    bright = np.full((720, 1280, 3), 180, dtype=np.uint8)
    assert analyzer.add_frame(dark, 1.0) == pytest.approx(20, abs=1)
    analyzer.add_frame(bright, 2.0)
    assert analyzer.peak_brightness == pytest.approx(180, abs=1)
    assert analyzer.variation == pytest.approx(160, abs=1)
    analyzer.add_frame(dark, 3.0)
    analyzer.add_frame(bright, 4.0)
    assert len(analyzer.history) == 3
    assert analyzer.history[0][0] == 2.0
    analyzer.reset()
    assert not analyzer.history and analyzer.peak_brightness is None


def test_illumination_view_tracks_delivered_frames_and_read_failures(app):
    import numpy as np
    window = MainWindow()

    class Worker:
        index = 0
        width, height, fps = 640, 480, 30
        actual_backend = "MSMF"
        delivery_status = (640, 480, 30.0)
        startup_duration = 0.5
        read_failures_total = 2
        error = None
        def __init__(self):
            self.pending = [np.full((40, 60, 3), value, np.uint8) for value in (30, 120)]
            self.events = []
        def latest_frame(self):
            return self.pending.pop(0) if self.pending else None
        def _elapsed(self, event): self.events.append(event)
        def isRunning(self): return True

    worker = Worker()
    window._worker = worker
    window._illumination_session_active = True
    window.navigation.setCurrentRow(5)
    window._consume_frame()
    window._consume_frame()
    window._refresh_diagnostics()
    assert "120.0/255" in window.illumination_current.text()
    assert "120.0/255" in window.illumination_peak.text()
    assert "90.0/255" in window.illumination_variation.text()
    assert "frame-read failures: 2" in window.illumination_timestamps.text()
    assert "Capture timestamps (monotonic seconds" in window.illumination_timestamps.text()
    window._worker = None
    window.close()


def test_session_browser_empty_state_and_open_saved_synthetic_record(app, tmp_path):
    from opendryfire import gui

    sessions = tmp_path / "sessions"
    sessions.mkdir()
    window = MainWindow()
    assert "No saved sessions" in window.session_status.text()
    assert window.session_list.count() == 0

    session = Session(
        block="Synthetic GUI test", started="2026-04-05T12:00:00",
        setup_key="synthetic", target_name="Test target", scale=0.2,
        stand_distance_ft=9, sim_distance_yd=15,
        reps=[Rep(index=1, first_shot_time=1.2,
                  shots=[ShotRecord(index=1, x=0.1, y=-0.2, zone="A", points=5,
                                    t=1.2, paired=True)])],
    )
    session_path = sessions / "synthetic-session.json"
    session.save(session_path)
    window.refresh_sessions()
    assert window.session_list.count() == 1
    window.session_list.setCurrentRow(0)
    window.open_session_button.click()
    view = window.session_detail.toPlainText()
    assert "Synthetic GUI test" in view
    assert "Rep 1: valid, 1.20s, 1 shot(s)" in view
    assert "zone A, 5 points" in view
    assert "Opened synthetic-session.json" in window.session_status.text()
    assert Session.load(session_path).to_dict() == session.to_dict()
    window.close()


def test_session_browser_reports_malformed_file_without_changing_it(app, tmp_path):
    from opendryfire import gui

    sessions = tmp_path / "sessions"
    sessions.mkdir()
    malformed = sessions / "broken.json"
    malformed.write_text("{broken", encoding="utf-8")
    window = MainWindow()
    window.session_list.setCurrentRow(0)
    window.open_session_button.click()
    assert "Could not open broken.json" in window.session_status.text()
    assert "invalid session JSON" in window.session_status.text()
    assert malformed.read_text(encoding="utf-8") == "{broken"
    window.close()


def test_configuration_profile_load_validate_atomic_save_and_failure_recovery(
        app, monkeypatch, tmp_path):
    import json
    import numpy as np
    from opendryfire import gui
    from opendryfire.geometry import TargetFrame

    path = tmp_path / "calibration" / "default.json"
    monkeypatch.setattr(gui, "calibration_path", lambda root=None, name="default": path)
    frame = TargetFrame(
        homography=np.eye(3), reference="synthetic", image_size=(640, 480),
        target_key="test", scale=0.2, stand_distance_ft=9,
    )
    path.parent.mkdir(parents=True)
    frame.save(path)
    monkeypatch.setattr(gui.QMessageBox, "question",
                        lambda *args: gui.QMessageBox.StandardButton.Yes)
    window = MainWindow()
    window.load_calibration()
    assert "Loaded calibration" in window.calibration_status.text()
    before = path.read_bytes()
    assert window.save_calibration()
    assert TargetFrame.load(path).to_dict() == frame.to_dict()
    saved_bytes = path.read_bytes()
    assert saved_bytes and json.loads(saved_bytes) == frame.to_dict()

    monkeypatch.setattr(gui, "atomic_write_json",
                        lambda *args: (_ for _ in ()).throw(OSError("disk full")))
    assert not window.save_calibration()
    assert "Could not save calibration" in window.calibration_status.text()
    assert path.read_bytes() == saved_bytes
    window.calibration_profile.setCurrentText("../escape")
    window.load_calibration()
    assert "Invalid profile name" in window.calibration_status.text()
    window.close()


def test_multiple_calibration_profiles_save_load_replace_cancel_and_restart(
        app, monkeypatch, tmp_path):
    import numpy as np
    from opendryfire import gui
    from opendryfire.geometry import TargetFrame

    profile_dir = tmp_path / "calibration"
    monkeypatch.setattr(
        gui, "calibration_path",
        lambda root=None, name="default": profile_dir / f"{name}.json")
    responses = []
    monkeypatch.setattr(
        gui.QMessageBox, "question",
        lambda *args: responses.pop(0) if responses else gui.QMessageBox.StandardButton.No)

    alpha = TargetFrame(np.eye(3), "synthetic alpha", (640, 480), target_key="alpha")
    beta_matrix = np.asarray(((1., 0., 12.), (0., 1., -4.), (0., 0., 1.)))
    beta = TargetFrame(beta_matrix, "synthetic beta", (800, 600), target_key="beta")
    changed_alpha = TargetFrame(
        np.asarray(((1., 0., 3.), (0., 1., 8.), (0., 0., 1.))),
        "updated alpha", (640, 480), target_key="alpha-updated")

    first = MainWindow()
    for name, frame in (("alpha", alpha), ("beta", beta)):
        first.calibration_profile.setEditText(name)
        first._calibration_draft = frame
        first.confirm_calibration()
        assert first.save_calibration()
    alpha_path, beta_path = profile_dir / "alpha.json", profile_dir / "beta.json"
    alpha_original, beta_original = alpha_path.read_bytes(), beta_path.read_bytes()
    assert [first.calibration_profile.itemText(i)
            for i in range(first.calibration_profile.count())] == ["default", "alpha", "beta"]
    first.close()

    restarted = MainWindow()
    assert {restarted.calibration_profile.itemText(i)
            for i in range(restarted.calibration_profile.count())} == {"default", "alpha", "beta"}
    restarted.calibration_profile.setCurrentText("beta")
    restarted.load_calibration_button.click()
    assert restarted._loaded_calibration.to_dict() == beta.to_dict()
    restarted.calibration_profile.setCurrentText("alpha")
    restarted.load_calibration_button.click()
    assert restarted._loaded_calibration.to_dict() == alpha.to_dict()

    restarted._calibration_draft = changed_alpha
    restarted.confirm_calibration()
    responses.append(gui.QMessageBox.StandardButton.No)
    assert not restarted.save_calibration()
    assert alpha_path.read_bytes() == alpha_original
    assert beta_path.read_bytes() == beta_original

    responses.append(gui.QMessageBox.StandardButton.Yes)
    assert restarted.save_calibration()
    assert TargetFrame.load(alpha_path).to_dict() == changed_alpha.to_dict()
    assert beta_path.read_bytes() == beta_original

    alpha_changed_bytes = alpha_path.read_bytes()
    restarted.calibration_profile.setCurrentText("beta")
    restarted._calibration_draft = TargetFrame(
        np.eye(3), "cancelled beta draft", (800, 600), target_key="cancelled")
    restarted._calibration_points = [(10., 10.)]
    restarted.cancel_calibration_button.setEnabled(True)
    restarted.cancel_calibration_button.click()
    assert alpha_path.read_bytes() == alpha_changed_bytes
    assert beta_path.read_bytes() == beta_original
    restarted.close()

    final_restart = MainWindow()
    final_restart.calibration_profile.setCurrentText("alpha")
    final_restart.load_calibration()
    assert final_restart._loaded_calibration.to_dict() == changed_alpha.to_dict()
    final_restart.calibration_profile.setCurrentText("beta")
    final_restart.load_calibration()
    assert final_restart._loaded_calibration.to_dict() == beta.to_dict()
    final_restart.close()


def test_shape_selector_renders_library_regions_without_changing_profile(app):
    from opendryfire import gui
    from opendryfire.targets import TARGETS, TargetSpec, Zone

    window = MainWindow()
    window.show()
    window.navigation.setCurrentRow(2)
    profile = window.calibration_profile.currentText()
    b8_index = window.shape_selector.findData("b8")
    assert b8_index >= 0
    window.shape_selector.setCurrentIndex(b8_index)
    app.processEvents()
    assert window.shape_preview.target_spec is TARGETS["b8"]
    assert window.calibration_profile.currentText() == profile
    b8_image = window.shape_preview.grab().toImage()
    assert not b8_image.isNull()
    assert len({b8_image.pixelColor(x, y).rgba()
                for y in range(0, b8_image.height(), 2)
                for x in range(0, b8_image.width(), 2)}) > 2

    polygon_spec = TargetSpec(
        "synthetic-polygon", "Synthetic polygon", 10, 10,
        (Zone("outer", 1, "poly", poly=((-4, -4), (4, -4), (0, 4))),),
        "outer",
    )
    window.shape_preview.set_target_spec(polygon_spec)
    app.processEvents()
    polygon_image = window.shape_preview.grab().toImage()
    assert not polygon_image.isNull()
    assert len({polygon_image.pixelColor(x, y).rgba()
                for y in range(0, polygon_image.height(), 2)
                for x in range(0, polygon_image.width(), 2)}) > 2
    window.close()


def test_reference_image_loads_preserves_ratio_and_renders_responsively(app):
    from pathlib import Path
    from opendryfire.gui import ReferenceImagePreview

    asset = Path(__file__).parents[2] / "docs" / "media" / "irl-demo.gif"
    source_bytes = asset.read_bytes()
    assert source_bytes[:6] in (b"GIF87a", b"GIF89a")
    source_width = int.from_bytes(source_bytes[6:8], "little")
    source_height = int.from_bytes(source_bytes[8:10], "little")
    assert (source_width, source_height) == (440, 248)

    preview = ReferenceImagePreview()
    preview.load_image(asset)
    preview.resize(440, 248)
    preview.show()
    app.processEvents()

    assert preview.movie.isValid()
    assert preview.original_size.width() == source_width
    assert preview.original_size.height() == source_height
    assert preview.aspect_ratio == pytest.approx(source_width / source_height)
    assert preview.movie.scaledSize().width() / preview.movie.scaledSize().height() == pytest.approx(
        preview.aspect_ratio)
    assert not preview.grab().toImage().isNull()

    preview.resize(300, 300)
    app.processEvents()
    scaled = preview.movie.scaledSize()
    assert scaled.width() <= preview.image_label.width()
    assert scaled.height() <= preview.image_label.height()
    # QMovie uses integer output dimensions; any remaining ratio error is
    # bounded to less than one output pixel.
    ratio_error_pixels = abs(
        scaled.width() * source_height - scaled.height() * source_width)
    assert ratio_error_pixels <= max(source_width, source_height)
    assert not preview.grab().toImage().isNull()
    preview.close()


def test_reference_image_shape_selector_loads_local_file_separately_from_profile(
        app, monkeypatch):
    from pathlib import Path

    window = MainWindow()
    window.show()
    window.navigation.setCurrentRow(2)
    shape_key = window.shape_selector.currentData()
    profile = window.calibration_profile.currentText()
    image_index = window.shape_selector.findData("reference:local")
    assert image_index >= 0
    window.shape_selector.setCurrentIndex(image_index)
    app.processEvents()
    assert window.reference_image_group.isVisible()
    assert window.reference_image_preview.movie is None
    assert "No physical dimensions or drawing scale are assumed" in window.reference_image_dimensions.text()

    source_path = Path(__file__).parents[2] / "docs" / "media" / "irl-demo.gif"
    monkeypatch.setattr(
        "opendryfire.gui.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(source_path), "Images (*.gif)"),
    )
    window.choose_reference_image_button.click()
    app.processEvents()
    assert window.reference_image_preview.isVisible()
    assert window.reference_image_preview.image_path == source_path
    assert "440 × 248 pixels" in window.reference_image_dimensions.text()
    assert "1.7742:1" in window.reference_image_dimensions.text()
    assert "physical dimensions and drawing scale are not inferred" in (
        window.reference_image_dimensions.text())
    assert window.calibration_profile.currentText() == profile
    assert "not interpreted" in window.reference_image_note.text()
    window.shape_selector.setCurrentIndex(window.shape_selector.findData(shape_key))
    app.processEvents()
    assert not window.reference_image_group.isVisible()
    assert window.shape_preview.isVisible()
    assert window.calibration_profile.currentText() == profile
    window.close()


def test_artwork_preset_review_save_load_edit_duplicate_and_source_recovery(
        app, monkeypatch, tmp_path):
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QMessageBox
    from opendryfire import artwork

    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "presets")
    source = tmp_path / "drawing.png"
    replacement = tmp_path / "replacement.png"
    assert QImage(200, 100, QImage.Format.Format_RGB32).save(str(source))
    assert QImage(200, 100, QImage.Format.Format_RGB32).save(str(replacement))
    window = MainWindow()
    window.show()
    window.navigation.setCurrentRow(2)
    window.shape_selector.setCurrentIndex(window.shape_selector.findData("reference:local"))
    profile = window.calibration_profile.currentText()
    window._set_artwork_source(source)
    assert window.reference_image_preview.aspect_ratio == pytest.approx(2)
    window.artwork_name.setText("Sketch A")
    window.artwork_horizontal.setText("50 mm")
    window.artwork_horizontal_span.setValue(100)
    window.artwork_vertical.setText("25 mm")
    window.artwork_vertical_span.setValue(50)
    assert not window.save_artwork_preset()
    window.artwork_horizontal_confirmed.setChecked(True)
    window.artwork_vertical_confirmed.setChecked(True)
    assert window.save_artwork_preset()
    assert "0.5 mm" in window.artwork_status.text()
    assert window.artwork_preset_selector.currentText() == "Sketch A"
    assert window.reference_image_preview.image_path == source
    assert window.calibration_profile.currentText() == profile
    window.artwork_horizontal.setText("incorrect")
    assert window.load_artwork_preset()
    assert window.artwork_horizontal.text() == "50 mm"
    window.artwork_not_to_scale.setChecked(True)
    window.artwork_vertical.setText("30 mm")
    assert not window.artwork_vertical_confirmed.isChecked()
    assert not window.save_artwork_preset()
    window.artwork_vertical_confirmed.setChecked(True)
    assert window.save_artwork_preset()
    assert artwork.load_preset("Sketch A").not_to_scale
    window.artwork_name.setText("Sketch B")
    assert window.duplicate_artwork_preset()
    assert set(artwork.list_presets()) == {"Sketch A", "Sketch B"}
    window.artwork_preset_selector.setCurrentText("Sketch A")
    assert window.artwork_name.text() == "Sketch A"
    assert window.reference_image_preview.image_path == source
    window.artwork_preset_selector.setCurrentText("Sketch B")
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    assert window.delete_artwork_preset()
    assert artwork.list_presets() == ["Sketch A"]
    window.artwork_preset_selector.setCurrentText("Sketch A")
    source.unlink()
    assert not window.load_artwork_preset()
    assert "missing" in window.artwork_status.text().lower()
    window._set_artwork_source(replacement)
    assert not window.artwork_horizontal_confirmed.isChecked()
    window.artwork_horizontal_confirmed.setChecked(True)
    window.artwork_vertical_confirmed.setChecked(True)
    assert window.save_artwork_preset()
    assert artwork.load_preset("Sketch A").source_path == str(replacement.resolve())
    window.close()


def test_artwork_span_picker_maps_responsive_preview_to_source_pixels(app, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest

    source = tmp_path / "landscape.bmp"
    assert QImage(200, 100, QImage.Format.Format_RGB32).save(str(source))
    window = MainWindow()
    window.show()
    window.navigation.setCurrentRow(2)
    window.shape_selector.setCurrentIndex(window.shape_selector.findData("reference:local"))
    window._set_artwork_source(source)
    app.processEvents()
    label = window.reference_image_preview.image_label
    pixmap = label.pixmap()
    left = (label.width() - pixmap.width()) / 2
    top = (label.height() - pixmap.height()) / 2
    def point(px, py):
        return QPoint(round(left + px * pixmap.width() / 200),
                      round(top + py * pixmap.height() / 100))
    window.artwork_pick_horizontal.click()
    QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=point(20, 50))
    QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=point(120, 50))
    assert window.artwork_horizontal_span.value() == pytest.approx(100, abs=2)
    window.artwork_pick_vertical.click()
    QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=point(40, 10))
    QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=point(40, 60))
    assert window.artwork_vertical_span.value() == pytest.approx(50, abs=2)
    window.close()


def test_saved_artwork_preset_restores_in_new_window(app, monkeypatch, tmp_path):
    from PySide6.QtGui import QImage
    from opendryfire import artwork

    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "presets")
    source = tmp_path / "new-reference.png"
    image = QImage(240, 120, QImage.Format.Format_RGB32)
    image.fill(0xFF224466)
    assert image.save(str(source))
    first = MainWindow()
    first._set_artwork_source(source)
    first.artwork_name.setText("New reference")
    first.artwork_horizontal.setText("60 mm")
    first.artwork_horizontal_span.setValue(120)
    first.artwork_vertical.setText("30 mm")
    first.artwork_vertical_span.setValue(60)
    first.artwork_horizontal_confirmed.setChecked(True)
    first.artwork_vertical_confirmed.setChecked(True)
    assert first.save_artwork_preset()
    assert artwork.preset_path("New reference").is_file()
    first.close()
    first.deleteLater()
    app.processEvents()

    second = MainWindow()
    assert second.artwork_preset_selector.findText("New reference") >= 0
    assert second.artwork_preset_selector.currentText() == "New reference"
    assert second.reference_image_preview.image_path == source
    assert second.artwork_name.text() == "New reference"
    assert second.artwork_horizontal.text() == "60 mm"
    assert second.artwork_vertical.text() == "30 mm"
    assert second.artwork_horizontal_span.value() == pytest.approx(120)
    assert second.artwork_vertical_span.value() == pytest.approx(60)
    assert second.artwork_horizontal_confirmed.isChecked()
    assert second.artwork_vertical_confirmed.isChecked()
    second.close()


def test_home_reference_selection_restores_and_links_to_workflow(app, monkeypatch, tmp_path):
    from PySide6.QtGui import QImage
    from opendryfire import artwork

    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "presets")
    image_path = tmp_path / "reference.png"
    image = QImage(100, 50, QImage.Format.Format_RGB32)
    image.fill(0xFF445566)
    assert image.save(str(image_path))
    preset = artwork.ArtworkPreset(
        "Plan view", str(image_path.resolve()), artwork.validate_source(image_path, 100, 50),
        (100, 50), True)
    artwork.save_preset(preset)
    first = MainWindow()
    first.show()
    assert first.navigation.item(0).text() == "Home"
    assert first.navigation.item(2).text() == "Target Library"
    assert first.home_reference.itemText(0) == "Built-in targets"
    assert first.home_reference.itemText(3) == "Imported targets"
    assert first.home_reference.model().item(0).isEnabled() is False
    assert first.home_reference.model().item(3).isEnabled() is False
    first.home_reference.setCurrentIndex(first.home_reference.findData("preset:Plan view"))
    assert "artwork 'Plan view'" in first.home_reference_status.text()
    assert not hasattr(first, "home_image_preview")
    assert not hasattr(first, "home_shape_preview")
    first.navigate("target_library")
    assert first.navigation.currentRow() == 2
    first.open_preview_button.click()
    assert first.navigation.currentRow() == 0
    first.close()
    second = MainWindow()
    assert second.home_reference.currentData() == "preset:Plan view"
    assert "artwork 'Plan view'" in second.home_reference_status.text()
    second.home_reference.setCurrentIndex(second.home_reference.findData("builtin:b8"))
    assert "Library geometry:" in second.home_reference_status.text()
    second.close()


def test_camera_refresh_preserves_explicit_selection_and_numeric_fallback(
        app, monkeypatch):
    from opendryfire import devices

    found = [devices.VideoDevice(2, "Camera A"), devices.VideoDevice(4, "Camera B")]
    monkeypatch.setattr(devices, "list_devices", lambda: found)
    first = MainWindow()
    assert first.camera_choice.count() == 3
    first.camera_choice.setCurrentIndex(first.camera_choice.findData(4))
    assert first._selected_preferences().camera_index == 4
    assert not first.camera_index.isEnabled()
    first.refresh_cameras_button.click()
    assert first.camera_choice.currentData() == 4
    active_camera = object()
    first._worker = active_camera
    first.refresh_camera_devices()
    assert first.camera_choice.currentData() == 4
    assert "Stop the active preview" in first.discovered_devices.text()
    first._worker = None
    found[:] = [devices.VideoDevice(2, "Camera A"), devices.VideoDevice(4, "Different camera")]
    first.refresh_cameras_button.click()
    assert first.camera_choice.currentData() == "missing"
    assert not first.start_button.isEnabled()
    assert first.camera_index.value() == 4
    assert "no longer verified" in first.discovered_devices.text()
    assert first._selected_preferences().camera_index == 4
    first.close()
    second = MainWindow()
    assert second.camera_choice.currentData() == "missing"
    assert second.camera_index.value() == 4
    second.camera_index.setValue(7)
    assert second.camera_choice.currentData() is None
    assert second._selected_preferences().camera_index == 7
    second.close()
    third = MainWindow()
    assert third.camera_index.value() == 7
    third.close()


def test_verified_camera_identity_restores_only_when_stable_id_matches(app, monkeypatch):
    from opendryfire import devices

    found = [devices.VideoDevice(3, "Named camera", stable_id="device-a")]
    monkeypatch.setattr(devices, "list_devices", lambda: found)
    first = MainWindow()
    first.camera_choice.setCurrentIndex(first.camera_choice.findData(3))
    first.close()
    second = MainWindow()
    assert second.camera_choice.currentData() == 3
    assert "Named camera" in second.camera_choice.currentText()
    found[:] = [devices.VideoDevice(3, "Named camera", stable_id="device-b")]
    second.refresh_camera_devices()
    assert second.camera_choice.currentData() == "missing"
    assert not second.start_button.isEnabled()
    second.close()
    third = MainWindow()
    assert third.camera_choice.currentData() == "missing"
    assert third.camera_index.value() == 3
    assert "no longer verified" in third.discovered_devices.text()
    third.close()


def test_duplicate_camera_names_keep_distinct_identity_and_block_reordered_mapping(
        app, monkeypatch):
    from opendryfire import devices

    found = [devices.VideoDevice(0, "Twin camera", stable_id="first"),
             devices.VideoDevice(1, "Twin camera", stable_id="second")]
    monkeypatch.setattr(devices, "list_devices", lambda: found)
    first = MainWindow()
    assert [first.camera_choice.itemText(i) for i in (1, 2)] == [
        "Twin camera (1)", "Twin camera (2)"]
    first.camera_choice.setCurrentIndex(first.camera_choice.findData(1))
    assert first.capture_status.text().startswith("Twin camera (2)")
    first.close()

    second = MainWindow()
    assert second.camera_choice.currentData() == 1
    found[:] = [devices.VideoDevice(0, "Twin camera", stable_id="second"),
                devices.VideoDevice(1, "Twin camera", stable_id="first")]
    second.refresh_camera_devices()
    assert second.camera_choice.currentData() == "missing"
    assert not second.start_button.isEnabled()
    second.close()


def test_unverified_windows_names_remain_diagnostics_only(app, monkeypatch):
    from opendryfire import devices

    monkeypatch.setattr(devices, "list_devices", lambda: [devices.VideoDevice(
        0, "USB webcam", stable_id="hardware-path",
        identity_status=devices.IdentityStatus.UNVERIFIED)])
    window = MainWindow()
    assert window.camera_choice.count() == 2
    assert "USB webcam" not in window.camera_choice.currentText()
    assert window.camera_choice.itemText(1) == "Unverified — USB webcam"
    assert "USB webcam" in window.discovered_devices.text()
    assert window.discovered_devices.parentWidget() is not None
    window.close()


def test_multiple_unverified_cameras_have_distinct_labels(app, monkeypatch):
    from opendryfire import devices

    monkeypatch.setattr(devices, "list_devices", lambda: [
        devices.VideoDevice(0, "USB Camera", stable_id="path-a",
                            identity_status=devices.IdentityStatus.UNVERIFIED),
        devices.VideoDevice(1, "USB Camera", stable_id="path-b",
                            identity_status=devices.IdentityStatus.UNVERIFIED),
        devices.VideoDevice(2, "Integrated camera", stable_id="path-c",
                            identity_status=devices.IdentityStatus.UNVERIFIED),
    ])
    window = MainWindow()
    assert [window.camera_choice.itemText(i) for i in range(window.camera_choice.count())] == [
        "Camera — check live image", "Unverified — USB Camera (1)",
        "Unverified — USB Camera (2)", "Unverified — Integrated camera"]
    assert all(window.camera_choice.itemData(i) is None
               for i in range(1, window.camera_choice.count()))
    window.close()


def test_missing_camera_identity_survives_other_preference_saves(app, monkeypatch, tmp_path):
    from opendryfire import devices
    from opendryfire.gui_preferences import load_gui_preferences

    found = [devices.VideoDevice(2, "Setup camera", stable_id="device-a")]
    monkeypatch.setattr(devices, "list_devices", lambda: found)
    first = MainWindow()
    first.camera_choice.setCurrentIndex(first.camera_choice.findData(2))
    class ActiveWorker:
        def isRunning(self): return True
    first._worker = ActiveWorker()
    first._setup_frame_seen = True
    first.confirm_setup()
    assert load_gui_preferences(tmp_path / "gui.json").setup_confirmed
    first._worker = None
    first.close()

    found.clear()
    second = MainWindow()
    assert second.camera_choice.currentData() == "missing"
    second.save_preferences_button.click()
    saved = load_gui_preferences(tmp_path / "gui.json")
    assert saved.camera_label == "Setup camera"
    assert saved.camera_stable_id == "device-a"
    assert not saved.setup_confirmed
    second.close()
    third = MainWindow()
    assert third.camera_choice.currentData() == "missing"
    assert not third.start_button.isEnabled()
    third.close()


@pytest.mark.parametrize("suffix", ["png", "jpg", "bmp"])
def test_static_raster_artwork_import_preserves_source_ratio(app, tmp_path, suffix):
    from PySide6.QtGui import QImage
    from opendryfire.gui import ReferenceImagePreview

    source = tmp_path / f"portrait.{suffix}"
    image = QImage(40, 80, QImage.Format.Format_RGB32)
    image.fill(0xFF336699)
    assert image.save(str(source))
    preview = ReferenceImagePreview()
    preview.resize(300, 200)
    preview.show()
    preview.load_image(source)
    app.processEvents()
    assert preview.original_size.width() == 40
    assert preview.original_size.height() == 80
    assert preview.aspect_ratio == pytest.approx(0.5)
    assert preview.image_label.pixmap().width() / preview.image_label.pixmap().height() == pytest.approx(0.5, abs=0.02)
    preview.close()


def test_loading_and_switching_calibration_profiles_restores_reference_markers(
        app, monkeypatch, tmp_path):
    import numpy as np
    from opendryfire import gui
    from opendryfire.geometry import TargetFrame

    profile_dir = tmp_path / "calibration"
    monkeypatch.setattr(
        gui, "calibration_path",
        lambda root=None, name="default": profile_dir / f"{name}.json")
    alpha_points = ((80., 60.), (560., 60.), (560., 420.), (80., 420.))
    beta_points = ((100., 90.), (700., 90.), (700., 510.), (100., 510.))
    target_points = ((0., 0.), (1., 0.), (1., 1.), (0., 1.))
    TargetFrame(np.eye(3), "alpha refs", (640, 480), image_points=alpha_points,
                target_points=target_points).save(
        profile_dir / "alpha.json")
    TargetFrame(np.eye(3), "beta refs", (800, 600), image_points=beta_points,
                target_points=target_points).save(
        profile_dir / "beta.json")

    window = MainWindow()
    window.show()
    window.navigation.setCurrentRow(2)
    window.preview.set_frame(np.zeros((480, 640, 3), np.uint8))
    window.calibration_profile.setCurrentText("alpha")
    window.load_calibration_button.click()
    assert window._calibration_points == list(alpha_points)
    assert window._calibration_source_size == (640, 480)
    assert window.preview._markers == alpha_points

    window.calibration_profile.setCurrentText("beta")
    window.load_calibration_button.click()
    assert window._calibration_points == list(beta_points)
    assert window._calibration_source_size == (800, 600)
    assert window.preview._marker_source_size == (800, 600)
    # The saved points retain their source coordinates while display scales to
    # the currently delivered 640x480 frame.
    window.navigation.setCurrentRow(0)
    app.processEvents()
    image = window.preview.pixmap().toImage()
    assert not image.isNull()
    assert window.preview._markers == beta_points
    assert any(
        (lambda color: color.red() > 220 and color.green() > 170
         and color.blue() < 60)(image.pixelColor(x, y))
        for y in range(image.height()) for x in range(image.width())
    )
    assert window.shape_selector.currentData() == "uspsa"
    window.close()


def _perspective_grid_frame(perspective=True):
    import numpy as np
    from opendryfire.geometry import TargetFrame, build_homography

    target_grid = [(x, y) for y in (0., 0.25, 0.5, 0.75, 1.)
                   for x in (0., 0.25, 0.5, 0.75, 1.)]
    target_corners = [(0., 0.), (1., 0.), (1., 1.), (0., 1.)]
    target_to_image = np.asarray(
        ((500., 50., 100.), (20., 420., 80.), (0.2, 0.1, 1.))
        if perspective else
        ((400., 0., 100.), (0., 400., 40.), (0., 0., 1.)), dtype=np.float64)

    def project(point):
        vector = target_to_image @ np.asarray((*point, 1.), dtype=np.float64)
        return float(vector[0] / vector[2]), float(vector[1] / vector[2])

    image_corners = [project(point) for point in target_corners]
    frame = TargetFrame(
        build_homography(image_corners, target_corners), "synthetic perspective grid",
        (640, 480), target_key="generic-playfield",
        image_points=tuple(image_corners), target_points=tuple(target_corners),
    )
    independent = [(x, y, *project((x, y))) for x, y in target_grid
                   if x not in (0., 1.) and y not in (0., 1.)]
    return frame, independent, project


@pytest.mark.parametrize("perspective", [False, True])
def test_calibration_maps_independent_rectangular_grid_points(perspective):
    frame, independent, _project = _perspective_grid_frame(perspective)
    assert len(independent) == 9
    errors = []
    for expected_x, expected_y, pixel_x, pixel_y in independent:
        mapped_x, mapped_y = frame.to_target(pixel_x, pixel_y)
        errors.append(((mapped_x - expected_x) ** 2 + (mapped_y - expected_y) ** 2) ** 0.5)
        assert mapped_x == pytest.approx(expected_x, abs=1e-7)
        assert mapped_y == pytest.approx(expected_y, abs=1e-7)
    assert max(errors) < 1e-7
    perturbed = frame.to_target(independent[4][2] + 4., independent[4][3] - 3.)
    assert ((perturbed[0] - independent[4][0]) ** 2
            + (perturbed[1] - independent[4][1]) ** 2) ** 0.5 > 0.005


def test_gui_grid_verification_reports_independent_point_errors_and_resolution_state(
        app, monkeypatch, tmp_path):
    import numpy as np
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtTest import QTest
    from opendryfire import gui

    frame, independent, project = _perspective_grid_frame()
    profile_path = tmp_path / "calibration" / "grid.json"
    frame.save(profile_path)
    monkeypatch.setattr(gui, "calibration_path",
                        lambda root=None, name="default": profile_path)
    window = MainWindow()
    window.show()
    window.navigation.setCurrentRow(2)
    window.calibration_profile.setCurrentText("grid")
    window.load_calibration_button.click()
    assert not window._calibration_compatible
    assert "Unverified" in window.calibration_compatibility.text()
    assert "Selected capture request" in window.calibration_compatibility.text()
    assert not window.verify_reference_button.isEnabled()

    class FrameWorker:
        error = None
        delivery_status = (640, 480, 30.0)
        width, height, fps = 640, 480, 30
        read_failures_total = 0
        def latest_frame(self): return np.zeros((480, 640, 3), dtype=np.uint8)
        def isRunning(self): return True
        def _elapsed(self, _event): pass

    window._worker = FrameWorker()
    window._consume_frame()
    window._capture_state = "Capturing"
    assert window._calibration_compatible
    assert "640×480" in window.calibration_compatibility.text()
    window.preview.resize(320, 240)
    app.processEvents()
    assert window._delivered_frame_size == (640, 480)
    assert window._calibration_compatible
    assert window.verify_reference_button.isEnabled()

    known_x, known_y, pixel_x, pixel_y = independent[4]
    window.verification_x.setValue(known_x)
    window.verification_y.setValue(known_y)
    window.verify_reference_button.click()
    assert window.navigation.currentRow() == 0
    assert window._verification_capture_active
    assert window.cancel_preview_selection_button.isEnabled()
    assert "Independent reference selection active" in window.preview_interaction_status.text()
    pixmap = window.preview.pixmap()
    scale = min(window.preview.width() / pixmap.width(),
                window.preview.height() / pixmap.height())
    left = (window.preview.width() - pixmap.width() * scale) / 2
    top = (window.preview.height() - pixmap.height() * scale) / 2
    click = QPoint(round(left + pixel_x * pixmap.width() * scale / 640),
                   round(top + pixel_y * pixmap.height() * scale / 480))
    QTest.mouseClick(window.preview, Qt.MouseButton.LeftButton, pos=click)
    assert "Independent points: 1" in window.verification_results.toPlainText()
    assert "RMS error" in window.verification_results.toPlainText()
    assert window.calibration_grid_preview.references
    assert window._verification_results[0][6] < 0.01
    assert window.calibration_grid_preview.grab().toImage().isNull() is False
    assert window.navigation.currentRow() == 5
    assert not window._verification_capture_active
    assert "Recorded independent point" in window.preview_interaction_status.text()
    window._worker = None
    window.close()


def test_configuration_links_and_verification_live_on_diagnostics(app):
    window = MainWindow()
    window.show()
    assert window.verification_group.parentWidget() is not window.device_settings_content
    assert window.page_scroll_areas["Settings"].widget().isAncestorOf(
        window.verification_group)
    assert "Calibration: none" in window.configuration_status.text()
    window.navigate("target_library")
    assert window.navigation.currentRow() == 2
    assert window.shape_selector.isVisible()
    assert window.calibration_profile.isVisible()
    window.open_preview_button.click()
    assert window.navigation.currentRow() == 0
    window.navigate("settings")
    assert window.navigation.currentRow() == 5
    assert window.verification_group.isVisible()
    assert "no calibration profile loaded" in window.diagnostics_setup_status.text().lower()
    window.diagnostics_open_profiles_button.click()
    assert window.navigation.currentRow() == 2
    window.close()


def test_reference_selection_cancel_restores_verification_page(app, monkeypatch, tmp_path):
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from opendryfire import gui
    from opendryfire.geometry import TargetFrame

    profile_path = tmp_path / "calibration" / "profile.json"
    TargetFrame(np.eye(3), "fixture", (640, 480),
                target_points=((0., 0.), (1., 0.), (1., 1.), (0., 1.))).save(profile_path)
    monkeypatch.setattr(gui, "calibration_path",
                        lambda root=None, name="default": profile_path)
    window = MainWindow()
    window.show()
    window.navigation.setCurrentRow(2)
    window._delivered_frame_size = (640, 480)
    window.load_calibration()
    window.preview.set_frame(np.zeros((480, 640, 3), dtype=np.uint8))

    class ActiveWorker:
        def isRunning(self): return True

    window._worker = ActiveWorker()
    window._capture_state = "Capturing"
    QTest.mouseClick(window.verify_reference_button, Qt.MouseButton.LeftButton)
    assert window.navigation.currentRow() == 0
    assert window._verification_capture_active
    assert "Independent reference selection active" in window.preview_interaction_status.text()
    QTest.mouseClick(window.cancel_preview_selection_button, Qt.MouseButton.LeftButton)
    assert window.navigation.currentRow() == 5
    assert not window._verification_capture_active
    assert window._verification_results == []
    assert "cancelled; no point was added" in window.calibration_status.text()
    window._worker = None
    window.close()


def test_reference_selection_reports_inactive_camera_without_navigation(app, monkeypatch, tmp_path):
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from opendryfire import gui
    from opendryfire.geometry import TargetFrame

    profile_path = tmp_path / "calibration" / "profile.json"
    TargetFrame(np.eye(3), "fixture", (640, 480),
                target_points=((0., 0.), (1., 0.), (1., 1.), (0., 1.))).save(profile_path)
    monkeypatch.setattr(gui, "calibration_path",
                        lambda root=None, name="default": profile_path)
    window = MainWindow()
    window.navigation.setCurrentRow(2)
    window._delivered_frame_size = (640, 480)
    window.load_calibration()
    assert window.verify_reference_button.isEnabled()
    QTest.mouseClick(window.verify_reference_button, Qt.MouseButton.LeftButton)
    assert window.navigation.currentRow() == 2
    assert not window._verification_capture_active
    assert "active camera preview is required" in window.calibration_compatibility.text()
    assert "Start camera preview" in window.calibration_status.text()
    window.close()


def test_device_settings_controls_are_scroll_accessible_in_constrained_window(app):
    from PySide6.QtCore import QPoint, QRect

    window = MainWindow()
    window.resize(620, 400)
    window.show()
    app.processEvents()
    assert window.width() == 620
    assert window.height() == 400
    page_controls = (
        (0, (window.preview, window.camera_choice, window.refresh_cameras_button,
             window.start_button, window.stop_button)),
        (1, (window.preview, window.live_events_start_button,
             window.live_events_stop_button, window.session_start_button,
             window.live_event_history)),
        (2, (window.shape_selector, window.calibration_profile,
             window.load_calibration_button, window.save_calibration_button,
             window.begin_calibration_button, window.cancel_calibration_button,
             window.calibration_compatibility)),
        (5, (window.verification_x, window.verification_y,
             window.verify_reference_button, window.calibration_grid_preview,
             window.verification_results)),
    )
    for page_index, controls in page_controls:
        window.navigation.setCurrentRow(page_index)
        app.processEvents()
        scroll = window.page_scroll_areas[window.navigation.item(page_index).text()]
        assert scroll.isVisible() and scroll.widgetResizable()
        if page_index in (2, 5):
            assert scroll.verticalScrollBar().maximum() > 0
        for control in controls:
            scroll.ensureWidgetVisible(control)
            app.processEvents()
            top_left = control.mapTo(scroll.viewport(), QPoint(0, 0))
            visible = QRect(top_left, control.size()).intersected(scroll.viewport().rect())
            assert control.isVisible() and not visible.isEmpty(), control.objectName()
    window.navigate("home")
    assert not hasattr(window, "home_details_scroll")
    for control in (window.verify_preview_button, window.home_reference_status,
                    window.setup_guide):
        assert control.isVisible()
    diagnostics_content = window.page_scroll_areas["Settings"].widget()
    grid_top = window.calibration_grid_preview.mapTo(
        diagnostics_content, QPoint(0, 0))
    result_top = window.verification_results.mapTo(
        diagnostics_content, QPoint(0, 0))
    grid_rect = QRect(grid_top, window.calibration_grid_preview.size())
    result_rect = QRect(result_top, window.verification_results.size())
    assert grid_rect.bottom() < result_rect.top()
    window.close()


def test_reference_grid_distinguishes_expected_mapped_and_error_connector(app):
    from opendryfire.gui import CalibrationGridPreview, TargetFrame
    import numpy as np

    frame = TargetFrame(np.eye(3), "grid fixture", (640, 480),
                        target_points=((0., 0.), (1., 0.), (1., 1.), (0., 1.)))
    grid = CalibrationGridPreview()
    grid.resize(500, 280)
    grid.set_verification(frame, [(40., 50., 0.2, 0.25, 0.72, 0.75, 0.72)])
    grid.show()
    app.processEvents()
    image = grid.grab().toImage()
    colors = [image.pixelColor(x, y) for y in range(image.height())
              for x in range(image.width())]
    assert any(color.green() > 150 and color.red() < 80 for color in colors)
    assert any(color.red() > 180 and color.green() < 130 for color in colors)
    assert any(90 < color.red() < 190 and 40 < color.blue() < 200 for color in colors)
    expected = grid.point_for_coordinates(0.2, 0.25)
    mapped = grid.point_for_coordinates(0.72, 0.75)
    assert expected != mapped
    grid.close()


def test_reference_grid_marks_outside_points_and_clear_button_resets_results(
        app, monkeypatch, tmp_path):
    import numpy as np
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtTest import QTest
    from opendryfire import gui
    from opendryfire.geometry import TargetFrame

    profile_path = tmp_path / "calibration" / "grid.json"
    frame = TargetFrame(
        np.asarray(((1 / 640, 0., 0.), (0., -1 / 480, 1.), (0., 0., 1.))),
        "grid fixture", (640, 480), target_key="generic-playfield",
        target_points=((0., 0.), (1., 0.), (1., 1.), (0., 1.)),
    )
    frame.save(profile_path)
    monkeypatch.setattr(gui, "calibration_path",
                        lambda root=None, name="default": profile_path)
    window = MainWindow()
    window.show()
    window.navigation.setCurrentRow(2)
    window._delivered_frame_size = (640, 480)
    window.calibration_profile.setCurrentText("grid")
    window.load_calibration_button.click()
    window.preview.set_frame(np.zeros((480, 640, 3), dtype=np.uint8))
    window.navigation.setCurrentRow(5)
    window.page_scroll_areas["Settings"].ensureWidgetVisible(
        window.calibration_grid_preview)
    app.processEvents()

    expected_grid_point = window.calibration_grid_preview.point_for_coordinates(0.3, 0.7)
    QTest.mouseClick(window.calibration_grid_preview, Qt.MouseButton.LeftButton,
                     pos=QPoint(round(expected_grid_point.x()), round(expected_grid_point.y())))
    assert window.verification_x.value() == pytest.approx(0.3, abs=0.01)
    assert window.verification_y.value() == pytest.approx(0.7, abs=0.01)
    assert "Expected grid coordinate selected" in window.verification_pick_status.text()
    assert "Expected reference" in window.calibration_grid_legend.text()
    assert "Mapped camera point" in window.calibration_grid_legend.text()
    assert "connector" in window.calibration_grid_legend.text()
    assert "outside grid" in window.calibration_grid_legend.text()

    class ActiveWorker:
        def isRunning(self): return True

    window._worker = ActiveWorker()
    window._capture_state = "Capturing"
    window.verify_reference_button.click()
    assert window.navigation.currentRow() == 0
    pixmap = window.preview.pixmap()
    scale = min(window.preview.width() / pixmap.width(),
                window.preview.height() / pixmap.height())
    left = (window.preview.width() - pixmap.width() * scale) / 2
    top = (window.preview.height() - pixmap.height() * scale) / 2
    click = QPoint(round(left + 192 * pixmap.width() * scale / 640),
                   round(top + 144 * pixmap.height() * scale / 480))
    QTest.mouseClick(window.preview, Qt.MouseButton.LeftButton, pos=click)
    assert len(window._verification_results) == 1
    assert window.navigation.currentRow() == 5

    window._verification_results[0] = (192., 144., 0.5, 0.5, 1.25, -0.2, 1.0)
    window.calibration_grid_preview.set_verification(frame, window._verification_results)
    assert window.calibration_grid_preview.out_of_bounds_indices == (1,)
    out_of_bounds_image = window.calibration_grid_preview.grab().toImage()
    assert any(
        (lambda color: color.red() > 200 and 90 < color.green() < 200
         and color.blue() < 80)(out_of_bounds_image.pixelColor(x, y))
        for y in range(out_of_bounds_image.height())
        for x in range(out_of_bounds_image.width())
    )
    window._record_reference_verification(192., 144.)
    assert "MAPPED POINT OUTSIDE GRID BOUNDS" in window.verification_results.toPlainText()
    assert "outside grid bounds: 1" in window.verification_results.toPlainText()
    window.clear_verification_button.click()
    assert window._verification_results == []
    assert window.verification_results.toPlainText() == ""
    assert window.calibration_grid_preview.references == ()
    assert window.calibration_grid_preview.out_of_bounds_indices == ()
    assert "cleared" in window.verification_pick_status.text()
    window._worker = None
    window.close()


def test_incompatible_capture_resolution_disables_calibration_verification(
        app, monkeypatch, tmp_path):
    import numpy as np
    from opendryfire import gui
    from opendryfire.geometry import TargetFrame

    profile_path = tmp_path / "calibration" / "profile.json"
    TargetFrame(np.eye(3), "640x480 fixture", (640, 480),
                target_points=((0., 0.), (1., 0.), (1., 1.), (0., 1.))).save(profile_path)
    monkeypatch.setattr(gui, "calibration_path",
                        lambda root=None, name="default": profile_path)
    window = MainWindow()
    window.calibration_profile.setCurrentText("profile")
    window.load_calibration()

    class FrameWorker:
        error = None
        delivery_status = (800, 600, 30.0)
        width, height, fps = 800, 600, 30
        read_failures_total = 0
        frames = [np.zeros((600, 800, 3), dtype=np.uint8),
                  np.zeros((480, 640, 3), dtype=np.uint8),
                  np.zeros((600, 800, 3), dtype=np.uint8)]
        def latest_frame(self): return self.frames.pop(0) if self.frames else None
        def _elapsed(self, _event): pass

    window._worker = FrameWorker()
    window._consume_frame()
    assert not window._calibration_compatible
    assert not window.verify_reference_button.isEnabled()
    assert "Incompatible calibration" in window.calibration_compatibility.text()
    assert "640x480" in window.calibration_compatibility.text()
    assert "800x600" in window.calibration_compatibility.text()
    window._consume_frame()
    assert window._calibration_compatible
    assert window.verify_reference_button.isEnabled()
    window.preview.resize(320, 240)
    app.processEvents()
    assert window._delivered_frame_size == (640, 480)
    assert window._calibration_compatible
    window._consume_frame()
    assert not window._calibration_compatible
    class SyntheticDetector:
        def push(self, _frame, _timestamp):
            return type("Optical", (), {"x": 15.0, "y": 20.0, "t_first": 1.0})()
    window._optical_detector = SyntheticDetector()
    window._process_optical_frame(np.zeros((600, 800, 3), dtype=np.uint8), 1.0)
    event_text = window.live_event_history.toPlainText()
    assert "pixel=(15.0,20.0)" in event_text
    assert "playfield=" not in event_text
    window._worker = None
    window.close()


def test_interactive_playfield_calibration_confirms_maps_and_persists(app, monkeypatch, tmp_path):
    import numpy as np
    from opendryfire import gui
    from opendryfire.geometry import TargetFrame

    path = tmp_path / "calibration" / "arcade.json"
    monkeypatch.setattr(gui, "calibration_path", lambda root=None, name="default": path)
    window = MainWindow()
    window._worker = object()  # Models the already-open shared preview worker.
    window.preview.setPixmap(gui.QPixmap(640, 480))
    window.preview.source_size = (640, 480)
    window.begin_calibration()
    corners = ((100, 80), (500, 80), (500, 400), (100, 400))
    for x, y in corners:
        window._calibration_point_clicked(x, y)
    assert window.confirm_calibration_button.isEnabled()
    assert "pixel (100.0, 80.0) -> (0.000, 0.000)" in window.calibration_detail.toPlainText()
    window.confirm_calibration()
    assert window.save_calibration()
    saved = TargetFrame.load(path)
    assert saved.image_size == (640, 480)
    assert saved.to_target(300, 240) == pytest.approx((0.5, 0.5))
    assert saved.target_key == "generic-playfield"
    window._worker = None
    window.close()


def test_interactive_calibration_cancel_and_invalid_geometry_do_not_persist(app, monkeypatch, tmp_path):
    import numpy as np
    from opendryfire import gui

    path = tmp_path / "calibration" / "default.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"original":true}', encoding="utf-8")
    monkeypatch.setattr(gui, "calibration_path", lambda root=None, name="default": path)
    window = MainWindow()
    window._worker = object()
    window.preview.setPixmap(gui.QPixmap(640, 480))
    window.preview.source_size = (640, 480)
    window.begin_calibration()
    for point in ((20, 20), (620, 20), (620, 460), (20, 460)):
        window._calibration_point_clicked(*point)
    window.cancel_calibration()
    assert path.read_text(encoding="utf-8") == '{"original":true}'
    assert window._calibration_draft is None

    window.begin_calibration()
    for point in ((10, 10), (20, 20), (30, 30), (40, 40)):
        window._calibration_point_clicked(*point)
    assert not window.confirm_calibration_button.isEnabled()
    assert "Invalid playfield geometry" in window.calibration_status.text()
    assert path.read_text(encoding="utf-8") == '{"original":true}'
    window._worker = None
    window.close()


def test_calibration_button_activates_visible_selection_on_live_preview(app):
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtTest import QTest
    from opendryfire import gui

    class ActiveWorker:
        error = None
        def isRunning(self): return True
        def latest_frame(self): return None

    window = MainWindow()
    window.show()
    window._worker = ActiveWorker()
    window.preview.source_size = (640, 480)
    window.preview.setPixmap(gui.QPixmap(640, 480))
    window.pan_mode_button.click()
    assert window.preview.pan_mode
    window.navigation.setCurrentRow(2)
    assert window.begin_calibration_button.isEnabled()

    # Exercise the connected widget signal while a mocked camera worker owns capture.
    QTest.mouseClick(window.begin_calibration_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert window.navigation.currentRow() == 0
    assert window.cancel_calibration_button.isEnabled()
    assert window.cancel_preview_selection_button.isVisible()
    assert window.preview_interaction_status.isVisible()
    assert not window.preview.pan_mode
    assert "Playfield calibration active" in window.statusBar().currentMessage()
    assert "Calibration selection active" in window.preview.toolTip()

    # A normal preview refresh must not remove the visible mode indicators.
    window._consume_frame()
    assert "Playfield calibration active" in window.statusBar().currentMessage()
    QTest.mouseClick(window.preview, Qt.MouseButton.LeftButton,
                     pos=QPoint(window.preview.width() // 2, window.preview.height() // 2))
    assert len(window._calibration_points) == 1
    assert "Selected corner 1/4" in window.statusBar().currentMessage()
    window.cancel_calibration()
    window._worker = None
    window.close()


def test_live_events_actual_start_control_opens_one_camera_and_renders_shared_frames(app, monkeypatch):
    import numpy as np
    from opendryfire import gui
    opens = []
    class FakeWorker(QObject):
        finished = Signal()
        error = None
        def __init__(self, index=0, *args, **kwargs):
            super().__init__(); opens.append(index); self.running = False
            self.frames = [np.full((48, 64, 3), 80, np.uint8)]
            self.delivery_status = (64, 48, 30.0)
            self.width, self.height, self.fps = 64, 48, 30
            self.startup_duration = 0.1; self.read_failures_total = 0
        def start(self): self.running = True
        def isRunning(self): return self.running
        def latest_frame(self): return self.frames.pop(0) if self.frames else None
        def stop(self): self.running = False
        def _elapsed(self, event): pass

    monkeypatch.setattr(gui, "WebcamCaptureWorker", FakeWorker)
    window = MainWindow()
    window.navigate("home")
    window.start_live_events()
    assert len(opens) == 1 and window._worker is not None
    assert window._live_events_active
    assert "Starting:" in window.live_event_status.text()
    window._capture_state = "Capturing"
    window._consume_frame()
    assert window.live_preview.pixmap() is not None
    assert "Running:" in window.live_event_status.text()
    window.stop_live_events()
    assert "Stopping" in window.live_event_status.text()
    if window._input_event_worker is not None:
        window._input_event_worker.stop()
        window._input_event_worker.wait(1000)
    window._worker = None
    window.close()


def test_live_events_actual_start_reuses_existing_camera_worker(app, monkeypatch):
    from opendryfire import gui
    constructions = []
    class FakeWorker(QObject):
        finished = Signal()
        error = None
        def __init__(self, *args, **kwargs):
            super().__init__(); constructions.append(1); self.running = True
        def start(self): self.running = True
        def isRunning(self): return self.running
        def latest_frame(self): return None
        def stop(self): self.running = False
        def _elapsed(self, event): pass

    monkeypatch.setattr(gui, "WebcamCaptureWorker", FakeWorker)
    window = MainWindow()
    window.navigate("play")
    active_camera = FakeWorker()
    window._worker = active_camera
    window._capture_state = "Capturing"
    window.home_start_recording_button.click()
    assert not window._live_events_active
    window._setup_frame_seen = True
    window.home_start_recording_button.click()
    assert len(constructions) == 1
    assert window._worker is active_camera and window._live_events_active
    assert window.navigation.currentRow() == 1
    assert "reusing the active camera" in window.live_event_status.text()
    window.stop_live_events()
    assert window._worker is active_camera
    assert window.navigation.currentRow() == 1
    assert window._preview_timer.isActive()
    if window._input_event_worker is not None:
        window._input_event_worker.stop()
        window._input_event_worker.wait(1000)
    window._worker = None
    window.close()


def test_calibration_markers_survive_preview_refresh_and_cancel_clears_them(app):
    import numpy as np
    window = MainWindow()
    window.show()
    window.preview.resize(640, 480)
    app.processEvents()
    class Worker:
        error = None
        delivery_status = (640, 480, 30.0)
        width, height, fps = 640, 480, 30
        def latest_frame(self): return np.zeros((480, 640, 3), np.uint8)
        def _elapsed(self, event): pass
    window._worker = Worker()
    window._calibration_points = [(120.0, 100.0), (500.0, 100.0)]
    window._calibration_source_size = (640, 480)
    window._consume_frame()
    first = window.preview.pixmap().toImage()
    def marker_pixels(image):
        return sum(
            1 for y in range(image.height()) for x in range(image.width())
            if (lambda color: color.red() > 220 and color.green() > 170
                and color.blue() < 60)(image.pixelColor(x, y)))
    assert marker_pixels(first) > 0
    window.preview.resize(320, 240)
    app.processEvents()
    assert marker_pixels(window.preview.pixmap().toImage()) > 0
    window._consume_frame()
    second = window.preview.pixmap().toImage()
    assert not second.isNull() and marker_pixels(second) > 0
    window.cancel_calibration()
    assert window._calibration_points == []
    assert marker_pixels(window.preview.pixmap().toImage()) == 0
    window._worker = None
    window.close()


def test_session_cancel_clears_detail_and_reporting(app, tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    Session(block="Synthetic", started="2026-01-01", setup_key="x",
            target_name="Test", scale=0.2, stand_distance_ft=9,
            sim_distance_yd=15, reps=[Rep(index=1)]).save(sessions / "s.json")
    window = MainWindow()
    window.session_list.setCurrentRow(0)
    window.open_selected_session()
    assert window.session_report.toPlainText()
    window.cancel_session_view_button.click()
    assert window.session_detail.toPlainText() == ""
    assert window.session_report.toPlainText() == ""
    assert "cancelled" in window.session_status.text().lower()
    window.close()


def test_live_optical_input_maps_detector_event_through_loaded_calibration(app, monkeypatch):
    import numpy as np
    from opendryfire import gui

    class SyntheticDetector:
        def push(self, frame, timestamp):
            return type("Optical", (), {"x": 12.0, "y": 8.0, "t_first": 4.25})()

    window = MainWindow()
    window._optical_detector = SyntheticDetector()
    window._loaded_calibration = gui.TargetFrame(
        homography=np.array([[0.5, 0, 0], [0, -0.25, 0], [0, 0, 1.0]]),
        reference="synthetic", image_size=(640, 480))
    window._delivered_frame_size = (640, 480)
    window._update_calibration_compatibility()
    window._process_optical_frame(np.zeros((480, 640, 3), dtype=np.uint8), 4.25)
    shown = window.live_event_history.toPlainText()
    assert "optical_flash" in shown
    assert "pixel=(12.0,8.0)" in shown
    assert "playfield=(6.00,-2.00) in" in shown
    window.close()


def test_live_events_show_synthetic_timestamped_history_and_clear(app):
    window = MainWindow()
    window.record_input_event(InputEvent("synthetic_press", 12.345, "fixture event"))
    window.record_input_event(InputEvent("synthetic_release", 12.678))
    assert window._live_event_count == 2
    assert "Event count: 2" == window.live_event_count.text()
    history = window.live_event_history.toPlainText()
    assert "12.345 | synthetic_press | fixture event" in history
    assert "12.678 | synthetic_release" in history
    window.clear_live_events()
    assert window._live_event_count == 0
    assert window.live_event_history.toPlainText() == ""
    window.close()


def test_general_session_clock_transitions_timing_cancel_restart_and_reset():
    now = [100.0]
    clock = SessionClock(lambda: now[0])
    clock.start()
    now[0] += 3.25
    assert clock.elapsed == pytest.approx(3.25)
    clock.add_event()
    assert clock.event_count == 1
    clock.pause()
    now[0] += 50
    assert clock.elapsed == pytest.approx(3.25)
    clock.resume()
    now[0] += 1.75
    clock.finish()
    assert clock.state == "finished"
    assert clock.elapsed == pytest.approx(5.0)
    with pytest.raises(ValueError):
        clock.pause()
    clock.start()
    assert clock.elapsed == 0
    assert clock.event_count == 0
    clock.cancel()
    assert clock.state == "cancelled"


def test_session_clock_summaries_are_frozen_and_distinguish_cancel_from_finish():
    now = [10.0]
    clock = SessionClock(lambda: now[0])
    clock.start()
    clock.add_event()
    now[0] += 2.5
    clock.finish()
    completed = clock.result_summary
    assert completed == "Session finished | elapsed 2.50 s | events 1"
    now[0] += 100
    assert clock.result_summary == completed
    clock.start()
    clock.add_event()
    now[0] += 1
    clock.cancel()
    assert clock.result_summary == "Session cancelled | elapsed 1.00 s | events 1"


def test_gui_session_controls_present_events_cancel_restart_and_shutdown(app):
    window = MainWindow()
    window.navigation.setCurrentRow(0)
    window.session_start_button.click()
    assert window._session_clock.state == "running"
    window.record_input_event(InputEvent("synthetic", 1.0))
    window._refresh_session_clock()
    assert "Events: 1" in window.session_clock_status.text()
    window.session_pause_button.click()
    assert window._session_clock.state == "paused"
    window.session_resume_button.click()
    assert window._session_clock.state == "running"
    window.session_cancel_button.click()
    assert window._session_clock.state == "cancelled"
    window.session_start_button.click()
    assert window._session_clock.state == "running"
    window.close()
    assert window._session_clock.state == "cancelled"
    assert not window._session_display_timer.isActive()


def test_gui_result_presentation_copy_reset_and_restart(app):
    window = MainWindow()
    now = [5.0]
    window._session_clock = SessionClock(lambda: now[0])
    window.start_general_session()
    window.record_input_event(InputEvent("hit", 5.1))
    now[0] += 3.25
    window.finish_general_session()
    result = window.session_result.text()
    assert result == "Session finished | elapsed 3.25 s | events 1"
    assert window.session_copy_button.isEnabled()
    window.copy_session_summary()
    assert QApplication.clipboard().text() == result
    now[0] += 50
    window._refresh_session_clock()
    assert window.session_result.text() == result
    window.session_reset_button.click()
    assert window.session_result.text() == "No completed session."
    assert not window.session_copy_button.isEnabled()
    window.start_general_session()
    window.cancel_general_session()
    assert window.session_result.text().startswith("Session cancelled |")
    assert window.session_result.text() != result
    window.start_general_session()
    assert window.session_result.text() == "Session running; no completed result yet."
    window.close()


def test_integrated_live_workflow_camera_events_configuration_and_results(app, monkeypatch, tmp_path):
    import threading
    import time
    import numpy as np
    from types import SimpleNamespace
    from opendryfire import camera as camera_module, gui
    from opendryfire.geometry import TargetFrame

    config = tmp_path / "calibration" / "default.json"
    config.parent.mkdir()
    TargetFrame(np.eye(3), "fixture", (64, 48)).save(config)
    monkeypatch.setattr(gui, "calibration_path", lambda root=None, name="default": config)
    camera_state = {"opens": 0, "releases": 0}

    class FakeCamera:
        stage_timings = []
        info = SimpleNamespace(backend="MSMF", width=64, height=48)
        def __init__(self, index): camera_state["opens"] += 1
        def read(self):
            time.sleep(0.005)
            return np.zeros((48, 64, 3), np.uint8), time.monotonic()
        def release(self): camera_state["releases"] += 1

    monkeypatch.setattr(camera_module, "Camera", FakeCamera)
    ready = threading.Event()
    class Producer:
        def __init__(self): self.n = 0
        def initialize(self): ready.set()
        def read_events(self, timeout):
            time.sleep(0.005); self.n += 1
            return [InputEvent("synthetic", float(self.n))]
        def close(self): pass

    window = MainWindow()
    window.navigate("home")
    preview = window.preview
    window._input_event_source = Producer()
    window.load_calibration()
    assert "Loaded calibration" in window.calibration_status.text()
    previous = config.read_bytes()
    window.cancel_calibration()
    assert config.read_bytes() == previous
    clock = SessionClock(lambda: 10.0 + window._live_event_count * 0.0)
    window._session_clock = clock
    window.start_general_session()
    window.start_live_events()
    assert window.navigation.currentRow() == 0
    assert window.preview is preview
    assert ready.wait(1)
    assert _wait_for(lambda: window._live_event_count >= 3)
    assert camera_state["opens"] == 1
    active_worker = window._worker
    window.navigate("play")
    assert preview.parentWidget() is window.play_preview_host
    assert window._worker is active_worker and window._live_events_active
    window.navigate("home")
    assert preview.parentWidget() is window.home_preview_host
    assert window._worker is active_worker and window._live_events_active
    assert camera_state == {"opens": 1, "releases": 0}
    window.pause_general_session(); window.resume_general_session()
    window.finish_general_session()
    summary = window.session_result.text()
    completed_count = window._session_clock.event_count
    assert completed_count >= 3
    assert f"finished | elapsed 0.00 s | events {completed_count}" in summary
    window.copy_session_summary()
    assert QApplication.clipboard().text() == summary
    window.stop_live_events()
    assert _wait_for(lambda: window._worker is None and window._input_event_worker is None)
    assert window.navigation.currentRow() == 0
    assert window.preview is preview
    assert camera_state == {"opens": 1, "releases": 1}

    window.start_general_session(); window.start_live_events()
    assert _wait_for(lambda: window._live_event_count > 3)
    window.cancel_general_session()
    assert "cancelled" in window.session_result.text()
    window.stop_live_events()
    assert _wait_for(lambda: window._worker is None and window._input_event_worker is None)
    window.close()
    assert camera_state == {"opens": 2, "releases": 2}


def test_live_event_source_polling_is_bounded_and_stop_waits_for_worker(app, monkeypatch):
    from opendryfire import gui
    monkeypatch.setenv("OPENDRYFIRE_PREVIEW_DIAGNOSTICS", "1")

    class FakeWorker(QObject):
        finished = Signal()
        error = None
        def __init__(self, *args, **kwargs):
            super().__init__()
            self.running = False
        def start(self): self.running = True
        def stop(self): self.running = False
        def isRunning(self): return self.running
        def latest_frame(self): return None
        def _elapsed(self, event): pass

    import threading
    class Source:
        def __init__(self):
            self.started = 0; self.stopped = 0; self.polled = 0
            self.ready = threading.Event(); self.closed = threading.Event()
        def initialize(self): self.started += 1; self.ready.set()
        def close(self): self.stopped += 1; self.closed.set()
        def read_events(self, timeout):
            self.polled += 1
            return [InputEvent("synthetic", float(self.polled))] if self.polled <= 2 else []

    monkeypatch.setattr(gui, "WebcamCaptureWorker", FakeWorker)
    window = MainWindow()
    source = Source()
    window._input_event_source = source
    window.start_live_events()
    assert window._preview_metrics.phase == "recording"
    assert source.ready.wait(1)
    assert window._live_events_active and source.started == 1
    assert _wait_for(lambda: source.polled >= 1)
    window._poll_live_events()
    window._poll_live_events()
    assert window._live_event_count == 2
    assert source.polled >= 1
    window.stop_live_events()
    assert window._preview_metrics.phase == "idle"
    assert not window._live_event_timer.isActive()
    assert _wait_for(lambda: source.stopped == 1)
    assert window._worker is not None
    assert not window.live_events_start_button.isEnabled()
    worker = window._worker
    worker.running = False
    window._worker_finished(worker)
    assert window._worker is None
    assert window.live_events_start_button.isEnabled()
    assert not window.live_events_stop_button.isEnabled()
    window.close()


def test_input_event_worker_initializes_delivers_bounded_events_and_cleans_up(app):
    import threading
    import time
    from opendryfire.gui import InputEventWorker

    ready = threading.Event()
    closed = threading.Event()

    class Producer:
        def initialize(self): ready.set()
        def read_events(self, timeout):
            time.sleep(min(timeout, 0.005))
            return [InputEvent("synthetic", time.monotonic())]
        def close(self): closed.set()

    worker = InputEventWorker(Producer())
    worker.start()
    assert ready.wait(1)
    assert _wait_for(lambda: worker.events.qsize() > 0)
    worker.stop()
    assert worker.wait(1000)
    assert closed.is_set()
    assert worker.events.maxsize == 100
    events = worker.latest_events(5)
    assert events and all(event.kind == "synthetic" for event in events)


def test_input_event_worker_propagates_source_errors_and_still_cleans_up(app):
    import threading
    from opendryfire.gui import InputEventWorker

    closed = threading.Event()

    class FailingProducer:
        def initialize(self): pass
        def read_events(self, timeout): raise RuntimeError("private driver text")
        def close(self): closed.set()

    worker = InputEventWorker(FailingProducer())
    worker.start()
    assert worker.wait(1000)
    assert "RuntimeError" in worker.error
    assert "private driver text" not in worker.error
    assert closed.is_set()


def test_live_event_source_can_restart_after_stop(app, monkeypatch):
    from opendryfire import gui

    class FakeWorker(QObject):
        finished = Signal()
        error = None
        def __init__(self, *args, **kwargs): super().__init__(); self.running = False
        def start(self): self.running = True
        def stop(self): self.running = False
        def isRunning(self): return self.running
        def latest_frame(self): return None
        def _elapsed(self, event): pass

    class Producer:
        def __init__(self): self.initialized = 0; self.closed = 0
        def initialize(self): self.initialized += 1
        def read_events(self, timeout): return []
        def close(self): self.closed += 1

    monkeypatch.setattr(gui, "WebcamCaptureWorker", FakeWorker)
    window = MainWindow()
    source = Producer()
    window._input_event_source = source
    for _ in range(2):
        window.start_live_events()
        event_worker = window._input_event_worker
        assert event_worker is not None
        window.stop_live_events()
        event_worker.wait(1000)
        window._input_event_worker_finished()
        camera_worker = window._worker
        camera_worker.running = False
        window._worker_finished(camera_worker)
        assert window._input_event_worker is None
    assert source.initialized == 2
    assert source.closed == 2
    window.close()


def test_live_events_reject_invalid_event_and_clean_up_source(app):
    window = MainWindow()
    with pytest.raises(TypeError, match="InputEvent"):
        window.record_input_event({"kind": "bad"})
    with pytest.raises(ValueError, match="timestamp"):
        window.record_input_event(InputEvent("bad", float("nan")))
    assert window._live_event_count == 0
    window.close()


def test_diagnostics_rejects_path_like_worker_metadata(app):
    window = MainWindow()
    private_path = r"C:\private\camera#serial"

    class Worker:
        index = private_path
        width, height, fps = private_path, 720, private_path
        actual_backend = private_path
        delivery_status = (private_path, 720, private_path)
        startup_duration = private_path
        read_failures_total = private_path

    window._worker = Worker()
    window.navigation.setCurrentRow(5)
    text = window.diagnostic_capture.text()
    assert private_path not in text
    assert "Backend: unknown" in text
    assert "Measured capture FPS: pending" in text
    window._worker = None
    window.close()


def test_recent_gui_logs_are_bounded():
    from opendryfire.gui import _RecentGuiLogs
    import logging

    handler = _RecentGuiLogs()
    for index in range(85):
        handler.handle(logging.LogRecord("opendryfire.gui", logging.INFO, "", 0,
                                         "Preview worker opening camera index %s",
                                         (index,), None))
    lines = handler.recent()
    assert len(lines) == 80
    assert lines[0] == "INFO: Preview worker opening camera index 5"
    assert lines[-1] == "INFO: Preview worker opening camera index 84"
    handler.handle(logging.LogRecord("opendryfire.gui", logging.INFO, "", 0,
                                     "Preview worker opening camera index %s",
                                     (r"\\?\usb#vid_1234#private-path",), None))
    assert handler.recent()[-1] == "INFO: [diagnostic details redacted]"
    handler.handle(logging.LogRecord("opendryfire.gui", logging.INFO, "", 0,
                                     "private-device-id", (), None))
    assert handler.recent()[-1] == "INFO: [diagnostic details redacted]"


def test_worker_counts_read_failures_and_records_startup(monkeypatch):
    import numpy as np
    from opendryfire import camera as camera_module

    class Camera:
        def __init__(self, index): self.reads = 0
        def read(self):
            self.reads += 1
            if self.reads in (1, 3): return None
            if self.reads == 4: worker.stop()
            return np.zeros((48, 96, 3), dtype=np.uint8), 0.0
        def release(self): pass

    monkeypatch.setattr(camera_module, "Camera", Camera)
    worker = WebcamCaptureWorker()
    worker.start()
    assert worker.wait(2000)
    assert worker.read_failures_total == 2
    assert worker.startup_duration is not None
    assert worker.startup_duration >= 0
    assert worker.delivery_status[:2] == (96, 48)


def test_camera_metadata_and_exception_paths_never_reach_gui_diagnostics(monkeypatch, caplog):
    import numpy as np
    from types import SimpleNamespace
    from opendryfire import camera as camera_module
    from opendryfire import gui

    caplog.set_level("INFO", logger="opendryfire.gui")
    private_path = r"C:\Users\private\camera-device-path"

    class Camera:
        stage_timings = []
        info = SimpleNamespace(backend=private_path, width=640, height=480,
                               summary=lambda: private_path)
        def __init__(self, index): pass
        def read(self):
            worker.stop()
            return np.zeros((480, 640, 3), dtype=np.uint8), 0.0
        def release(self): pass

    monkeypatch.setattr(camera_module, "Camera", Camera)
    worker = WebcamCaptureWorker()
    worker.start()
    assert worker.wait(2000)
    assert worker.actual_backend == "unknown"
    assert private_path not in caplog.text
    assert private_path not in "\n".join(gui._RECENT_LOGS.recent())

    def fail(index):
        raise RuntimeError(f"driver failed at {private_path}")

    monkeypatch.setattr(camera_module, "Camera", fail)
    failed = WebcamCaptureWorker()
    failed.start()
    assert failed.wait(2000)
    assert private_path not in failed.error
    assert private_path not in caplog.text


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
    assert "check file permissions" in window.preferences_status.text()
    assert "mock disk failure" not in window.preferences_status.text()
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
    assert not window.backup_preferences_button.isEnabled()
    assert not window.import_preferences_button.isEnabled()
    window.save_preferences()
    window.restore_defaults()
    assert not (tmp_path / "gui.json").exists()
    window.stop_preview()
    assert not window.save_preferences_button.isEnabled()
    assert not window.backup_preferences_button.isEnabled()
    assert _wait_for(lambda: window._worker is None)
    assert window.save_preferences_button.isEnabled()
    assert window.restore_defaults_button.isEnabled()
    assert window.backup_preferences_button.isEnabled()
    assert window.import_preferences_button.isEnabled()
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
    assert worker.error == "Camera open or capture failed; check the index, connection and permissions."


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
        devices.VideoDevice(1, "secret123", backend_hint="dshow",
                            identity_status=devices.IdentityStatus.UNVERIFIED,
                            stable_id=r"\\?\usb#private#secret123"),
    ])
    window = MainWindow()
    assert window.camera_choice.count() == 4
    assert window.camera_choice.itemData(1) == 2
    assert window.camera_choice.itemText(2) == "Unverified — C922 native"
    assert "C922 native" in window.discovered_devices.text()
    assert "private-device-path" not in window.discovered_devices.text()
    assert "secret123" not in window.discovered_devices.text()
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


def test_preview_metrics_separate_idle_and_recording_and_summarize_intervals():
    from opendryfire.gui import PreviewMetrics

    metrics = PreviewMetrics("Numeric index; runtime identity unverified", started_at=0.0)
    metrics.capture(0.1, (640, 480))
    metrics.capture(0.14, (640, 480))
    metrics.replace_frame()
    metrics.display(0.15, 0.004, 0.006)
    metrics.set_phase("recording", at=1.0)
    metrics.capture(1.1, (640, 480))
    metrics.capture(1.18, (640, 480))
    metrics.display(1.2, 0.012, 0.018)
    metrics.set_phase("idle", at=2.0)
    metrics.capture(2.1, (640, 480))
    metrics.display(2.2, 0.004, 0.006)
    metrics.repaint("home")
    metrics.resize("home")
    metrics.repaint("live")
    report = metrics.report(at=2.3)
    assert "Recording: captured 2" in report
    assert metrics.phases["idle"].captured == 3
    assert metrics.phases["idle"].displayed == 2
    assert metrics.phases["recording"].captured == 2
    assert metrics.phases["recording"].displayed == 1
    assert metrics.phases["idle"].seconds == 1.0
    assert metrics.phases["recording"].seconds == 1.0
    assert "Idle Home: captured 3" in report
    assert "0.8 paints/s" in report  # one idle paint over 1.3 cumulative idle seconds
    assert "replaced 1" in report
    assert "arrival avg/max 40.0/40.0 ms" in report
    assert "arrival avg/max 80.0/80.0 ms" in report
    assert metrics.phases["idle"].display_interval.count == 0
    assert metrics.phases["idle"].arrival.count == 1
    assert metrics.phases["recording"].display_interval.count == 0
    assert metrics.phases["recording"].arrival.count == 1
    assert "GUI prepare avg/max 4.0/4.0 ms" in report
    assert "home repaint/resize 1/1" in report
    assert "live repaint/resize 1/0" in report
    assert "Delivered: 640x480" in report


def test_worker_preview_metrics_count_open_close_and_replaced_frames(monkeypatch):
    import numpy as np
    from opendryfire import camera as camera_module
    from opendryfire.gui import PreviewMetrics

    class Camera:
        def __init__(self, index):
            self.reads = 0
        def read(self):
            self.reads += 1
            if self.reads == 4:
                worker.stop()
            return np.zeros((24, 32, 3), dtype=np.uint8), 0.0
        def release(self): pass

    monkeypatch.setattr(camera_module, "Camera", Camera)
    metrics = PreviewMetrics("Numeric index; runtime identity unverified")
    worker = WebcamCaptureWorker()
    worker.metrics = metrics
    worker.start()
    assert worker.wait(2000)
    assert metrics.open_attempts == metrics.open_successes == 1
    assert metrics.close_attempts == metrics.close_successes == 1
    assert metrics.phases["idle"].captured == 4
    assert metrics.phases["idle"].replaced == 3
    assert "worker opening" in metrics.report()


def test_opt_in_preview_metrics_appear_in_existing_diagnostics(app, monkeypatch):
    import numpy as np

    monkeypatch.setenv("OPENDRYFIRE_PREVIEW_DIAGNOSTICS", "1")
    window = MainWindow()
    window._begin_preview_metrics(0)

    class Worker:
        index, width, height, fps = 0, 1280, 720, 60
        delivery_status = (64, 48, 30.0)
        actual_backend = "MSMF"
        startup_duration = 0.1
        read_failures_total = 0
        error = None
        def latest_frame(self): return np.zeros((48, 64, 3), dtype=np.uint8)
        def _elapsed(self, event): pass
        def isRunning(self): return True

    window._worker = Worker()
    window._consume_frame()
    window._preview_metrics.set_phase("recording")
    window._live_events_active = True
    window._consume_frame()
    window._snapshot_capture_diagnostics()
    assert window._preview_metrics.phases["idle"].displayed == 1
    assert window._preview_metrics.phases["recording"].displayed == 1
    assert "Idle Home: captured 0" in window._last_capture_diagnostics
    assert "Recording: captured 0" in window._last_capture_diagnostics
    assert "runtime identity" in window._last_capture_diagnostics
    window._worker = None
    window._live_events_active = False
    window.close()


def test_preview_metrics_count_actual_qt_paint_and_resize_events(app):
    from opendryfire.gui import CalibrationPreview, PreviewMetrics

    metrics = PreviewMetrics("numeric index")
    preview = CalibrationPreview()
    preview.metrics = metrics
    preview.resize(360, 240)
    preview.show()
    app.processEvents()
    assert metrics.phases["idle"].home_repaints > 0
    assert metrics.phases["idle"].home_resizes > 0
    preview.close()


def test_preview_measurements_are_opt_in(app, monkeypatch):
    monkeypatch.delenv("OPENDRYFIRE_PREVIEW_DIAGNOSTICS", raising=False)
    window = MainWindow()
    window._begin_preview_metrics(0)
    assert window._preview_metrics is None
    assert window.preview.metrics is None
    assert window.live_preview.metrics is None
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
        def latest_frame(self): return None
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
        def latest_frame(self): return None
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
    window._capture_state = "Starting"
    window.resize(700, 500)
    window._consume_frame()
    assert window._capture_state == "Capturing"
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
    window._capture_state = "Starting"
    window._consume_frame()
    assert window._capture_state == "Failed"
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
    assert window._capture_state == "Starting"
    window.stop_preview()
    assert window._capture_state == "Stopping"
    assert window._worker is not None
    assert not window.start_button.isEnabled()
    assert _wait_for(lambda: window._worker is None)
    assert window._capture_state == "Stopped"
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
    assert window._capture_state == "Closing"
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
