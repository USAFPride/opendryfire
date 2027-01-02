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
    from opendryfire import simple_train, cli
    monkeypatch.setattr(artwork.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(devices, "list_devices", lambda: [])
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(gui, "sessions_dir", lambda: tmp_path / "sessions")
    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "artwork-presets")
    monkeypatch.setattr(simple_train, "ROOT", tmp_path / ".dryfire")
    monkeypatch.setattr(cli, "ROOT", tmp_path / ".dryfire")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])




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


def test_preview_click_coordinates_remain_camera_pixels_across_zoom_and_pan(app):
    import numpy as np
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from opendryfire.gui import CalibrationPreview

    preview = CalibrationPreview()
    preview.resize(640, 480)
    preview.show()
    preview.set_frame(np.zeros((480, 640, 3), np.uint8))
    points = []
    preview.point_selected.connect(lambda x, y: points.append((x, y)))
    for zoom, pan, widget_point in (
        (1.0, (0.5, 0.5), QPoint(100, 120)),
        (2.0, (0.5, 0.5), QPoint(320, 240)),
        (2.0, (0.65, 0.4), QPoint(240, 180)),
        (3.0, (0.3, 0.7), QPoint(400, 300)),
    ):
        preview.reset_view()
        preview.zoom = zoom
        preview.pan_center = pan
        preview._redraw()
        left, top, crop_w, crop_h = preview._viewport_bounds()
        pixmap = preview.pixmap()
        scale = min(preview.width() / pixmap.width(), preview.height() / pixmap.height())
        shown_w, shown_h = pixmap.width() * scale, pixmap.height() * scale
        pad_x, pad_y = (preview.width() - shown_w) / 2, (preview.height() - shown_h) / 2
        expected = (left + (widget_point.x() - pad_x) / scale * crop_w / pixmap.width(),
                    top + (widget_point.y() - pad_y) / scale * crop_h / pixmap.height())
        QTest.mouseClick(preview, Qt.MouseButton.LeftButton, pos=widget_point)
        assert points[-1] == pytest.approx(expected, abs=1.0)
        assert 0 <= points[-1][0] < 640 and 0 <= points[-1][1] < 480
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




@pytest.mark.parametrize("invalid", [{"kind": "bad"}, InputEvent("bad", float("nan"))])
def test_input_event_worker_rejects_invalid_events_and_cleans_up(app, invalid):
    """The retained event-source interface rejects bad records at its boundary."""
    import threading
    from opendryfire.gui import InputEventWorker

    closed = threading.Event()

    class InvalidProducer:
        def initialize(self):
            pass

        def read_events(self, timeout):
            return [invalid]

        def close(self):
            closed.set()

    worker = InputEventWorker(InvalidProducer())
    worker.start()
    assert worker.wait(1000)
    assert "ValueError" in worker.error
    assert worker.latest_events() == []
    assert closed.is_set()


def test_retired_pages_and_generic_result_widgets_are_not_constructed(app):
    window = MainWindow()
    assert tuple(window.navigation.item(i).text() for i in range(window.navigation.count())) == (
        "Train", "Target Library", "Drills", "Results", "Settings"
    )
    assert window.results_tabs.count() == 1
    assert window.results_tabs.tabText(0) == "Train runs"
    assert not hasattr(window, "generic_results_group")
    assert not hasattr(window, "play_preview_host")
    assert not hasattr(window, "game_editor")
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


def test_window_frame_is_clamped_inside_available_screen(app, monkeypatch, tmp_path):
    from opendryfire import gui
    from opendryfire.gui_preferences import GuiPreferences, save_gui_preferences
    from PySide6.QtCore import QRect

    available = app.primaryScreen().availableGeometry()
    path = tmp_path / 'gui.json'
    save_gui_preferences(path, GuiPreferences(window_geometry=(
        available.right() - 80, available.top() - 10, 700, 500)))
    monkeypatch.setattr(gui, 'gui_prefs_path', lambda: path)
    window = MainWindow()
    window.show(); app.processEvents()
    frame = window.frameGeometry()
    assert available.contains(frame), (available, frame)
    assert window.width() == 700 and window.height() == 500
    window.close()


def test_window_screen_choice_and_saved_maximized_state(app, monkeypatch, tmp_path):
    from opendryfire import gui
    from opendryfire.gui_preferences import GuiPreferences, save_gui_preferences
    from PySide6.QtCore import QRect

    screens = [QRect(-1920, 0, 1920, 1040), QRect(0, 0, 1920, 1040)]
    assert MainWindow._available_screen(QRect(-100, 50, 600, 500), screens) == screens[1]
    assert MainWindow._available_screen(QRect(-1800, 50, 600, 500), screens) == screens[0]
    path = tmp_path / 'gui.json'
    save_gui_preferences(path, GuiPreferences(window_geometry=(80, 80, 700, 500),
                                               window_maximized=True))
    monkeypatch.setattr(gui, 'gui_prefs_path', lambda: path)
    window = MainWindow()
    window.show(); app.processEvents()
    assert window.isMaximized()
    window.save_preferences()
    saved = gui.load_gui_preferences(path)
    assert saved.window_maximized
    window._apply_preferences(GuiPreferences(window_geometry=(80, 80, 700, 500)))
    app.processEvents()
    assert not window.isMaximized()
    assert window.width() == 700 and window.height() == 500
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


def test_idpa_fifth_click_overlay_reaches_preview_pixmap(app, tmp_path, monkeypatch, capsys):
    import numpy as np
    from opendryfire import artwork
    from opendryfire import simple_train

    monkeypatch.setattr(simple_train, "ROOT", tmp_path / "dryfire")
    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "dryfire" / "artwork-presets")
    monkeypatch.setattr(artwork.Path, "home", lambda: tmp_path)
    artwork.seed_idpa_preset(tmp_path / "dryfire")

    window = MainWindow()
    ctrl = window._simple_train
    ctrl.set_camera_live(camera_name="synthetic", width=640, height=480)
    class Worker:
        error = None
        running = True
        frame = np.full((480, 640, 3), 80, np.uint8)
        def isRunning(self): return self.running
        def _elapsed(self, event): pass
        def latest_frame(self): return self.frame
    window._worker = Worker()
    window._capture_state = "Starting"
    # Exercise the bound checkbox, preview signal, and frame-driven marker refresh.
    overlay = window.findChild(__import__("PySide6.QtWidgets", fromlist=["QCheckBox"]).QCheckBox,
                               "simpleTrainShowOverlay")
    assert overlay is not None
    overlay.setChecked(True)
    window.train_pan.setChecked(True)
    assert window.preview.pan_mode
    window.findChild(__import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton,
                     "simpleTrainLock").click()
    assert not window.train_pan.isChecked() and not window.preview.pan_mode
    cursor_image = window.preview.cursor().pixmap().toImage()
    assert cursor_image.width() == 31
    assert cursor_image.pixelColor(15, 15).alpha() == 0
    points = [(100., 80.), (220., 80.), (220., 200.), (100., 200.), (160., 347.5)]
    marker_pixel_counts = []
    for count, (x, y) in enumerate(points[:4], 1):
        window.preview.point_selected.emit(x, y)
        window._consume_frame()
        image = window.preview.pixmap().toImage()
        marker_pixel_counts.append(sum(
            image.pixelColor(px, py).red() > 245
            and 200 <= image.pixelColor(px, py).green() <= 235
            and image.pixelColor(px, py).blue() < 20
            for py in range(image.height()) for px in range(image.width())))
        assert ctrl.state.corners and len(ctrl.state.corners) == count
    assert all(count > 0 for count in marker_pixel_counts)
    window.preview.point_selected.emit(*points[4])
    window._consume_frame()
    window._consume_frame()
    assert ctrl.state.lock is not None
    assert window.preview._source_frame.shape == (480, 640, 3)
    assert window.preview.pixmap() is not None
    assert ctrl.state.phase == simple_train.TrainPhase.READY
    assert ctrl.state.corners == []
    assert np.any(window.preview._source_frame != window._worker.frame)
    window._worker.running = False
    window.close()


def test_custom_idpa_head_overlay_preserves_body0_fifth_click_origin(app, tmp_path, monkeypatch):
    import numpy as np
    from opendryfire import artwork
    from opendryfire.simple_train import SimpleTrainController
    from opendryfire.geometry import calibrate_from_head_box

    root = tmp_path / "dryfire"
    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "dryfire" / "artwork-presets")
    monkeypatch.setattr(artwork.Path, "home", lambda: tmp_path)
    artwork.seed_idpa_preset(root)
    ctrl = SimpleTrainController(root=root, target_key="idpa", scale=1.0, stand_distance_ft=0.0)
    target = ctrl.target()
    assert target.spec.primary_zone == "head-0"

    clicks = [(100., 80.), (220., 80.), (220., 200.), (100., 200.), (160., 347.5)]
    ctrl.set_camera_live(camera_name="synthetic", width=640, height=480)
    ctrl.begin_lock()
    for point in clicks:
        ctrl.add_corner(*point)
    frame = ctrl.state.lock.frame

    # Independently derive artwork centers from the customized preset geometry.
    preset = artwork.load_preset("IDPA", root)
    head = target.spec.zone("head-0")
    body = target.spec.zone("body-0")
    head_def = (head.cx, head.cy)
    body_def = (body.cx, body.cy)
    artwork_delta = np.linalg.inv(frame.homography) @ np.array([head_def[0] - body_def[0], head_def[1] - body_def[1], 0.])
    expected_head = (clicks[4][0] + artwork_delta[0], clicks[4][1] + artwork_delta[1])
    body_projection = frame.to_image(*target.definition_to_printed(*body_def))
    head_projection = frame.to_image(*target.definition_to_printed(*head_def))
    assert body_projection == pytest.approx(clicks[4])
    assert head_projection == pytest.approx(expected_head)
    assert frame.to_target(*body_projection) == pytest.approx(target.definition_to_printed(*body_def))
    saved = frame.to_dict()
    from opendryfire.geometry import TargetFrame
    reloaded = TargetFrame.from_dict(saved)
    assert reloaded.to_image(*target.definition_to_printed(*body_def)) == pytest.approx(body_projection)
    assert reloaded.to_image(*target.definition_to_printed(*head_def)) == pytest.approx(head_projection)


def test_train_overlay_rejects_saved_calibration_after_live_artwork_revision_change(
    app, tmp_path, caplog, monkeypatch
):
    import numpy as np
    from dataclasses import replace
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QCheckBox
    from opendryfire import artwork
    from opendryfire import targets
    from opendryfire.simple_train import TrainPhase

    caplog.set_level("INFO", logger="opendryfire.simple_train")
    window = MainWindow()
    window.setAttribute(Qt.WA_DeleteOnClose)
    window.navigate("train")
    window.show()
    app.processEvents()
    controller = window._simple_train
    root = controller.root
    artwork.seed_idpa_preset(root)
    controller.set_camera_live(camera_name="synthetic", width=640, height=480)
    controller.begin_lock()
    for point in [(100., 80.), (220., 80.), (220., 200.), (100., 200.), (160., 347.5)]:
        controller.add_corner(*point)
    assert controller.state.lock is not None
    assert not controller.state.lock_problems

    class Worker:
        error = None

        def isRunning(self):
            return True

        def _elapsed(self, _event):
            pass

        def latest_frame(self):
            return np.full((480, 640, 3), 80, np.uint8)

        def stop(self):
            pass

        def wait(self):
            return True

    window._worker = Worker()
    window._capture_state = "Capturing"
    checkbox = window.findChild(QCheckBox, "simpleTrainShowOverlay")
    assert checkbox is not None
    checkbox.setChecked(True)
    window._consume_frame()
    initial_overlay = window.preview._source_frame.copy()
    assert np.any(initial_overlay != window._worker.latest_frame())

    checkbox.setChecked(False)
    window._consume_frame()
    checkbox.setChecked(True)
    window._consume_frame()
    assert np.array_equal(window.preview._source_frame, initial_overlay)

    original_from_artwork = targets.from_artwork
    target_loads = []

    def counted_from_artwork(name, target_root=None):
        if target_root == root:
            target_loads.append(name)
        return original_from_artwork(name, target_root)

    monkeypatch.setattr(targets, "from_artwork", counted_from_artwork)
    checkbox.setChecked(False)
    window._consume_frame()
    checkbox.setChecked(True)
    window._consume_frame()
    unchanged_revision_loads = len(target_loads)

    preset = artwork.load_preset("IDPA", root)
    changed_shape = next(shape for shape in preset.geometry if shape.kind == "circle")
    changed_points = (
        (changed_shape.points_px[0][0] + 12.0, changed_shape.points_px[0][1]),
        changed_shape.points_px[1],
    )
    changed_shape = replace(changed_shape, points_px=changed_points)
    artwork.save_preset(replace(
        preset,
        geometry=tuple(changed_shape if shape.key == changed_shape.key else shape
                       for shape in preset.geometry),
    ), root)
    # This is an external writer: no Target Library signal is emitted.
    QTest.qWait(300)
    checkbox.setChecked(False)
    window._consume_frame()
    checkbox.setChecked(True)
    window._consume_frame()
    assert np.array_equal(window.preview._source_frame, window._worker.latest_frame())
    assert unchanged_revision_loads == 0
    assert target_loads == ["IDPA"]
    assert controller.state.phase == TrainPhase.NEED_LOCK
    assert any("geometry changed" in problem for problem in controller.state.lock_problems)
    assert controller.state.lock.geometry_revision != controller._effective_geometry_revision
    controller.start_drill()
    assert controller.state.phase == TrainPhase.NEED_LOCK
    assert "preset_path=" in caplog.text
    assert "effective_revision=" in caplog.text
    assert "saved_lock_revision=" in caplog.text
    assert "compatible=False" in caplog.text
    assert f"effective_revision={controller._effective_geometry_revision}" in caplog.text
    assert f"saved_lock_revision={controller.state.lock.geometry_revision}" in caplog.text
    compatibility_log_count = sum(
        "Target overlay compatibility" in record.message for record in caplog.records
    )
    assert compatibility_log_count >= 1
    assert target_loads == ["IDPA"]
    checkbox.setChecked(False)
    window._consume_frame()
    checkbox.setChecked(True)
    window._consume_frame()
    assert sum("Target overlay compatibility" in record.message
               for record in caplog.records) == compatibility_log_count
    assert target_loads == ["IDPA"]
    window.close()


def test_external_preset_invalid_delete_and_recreate_revalidate_calibration(app, tmp_path):
    from dataclasses import replace
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from opendryfire import artwork
    from opendryfire.simple_train import TrainPhase
    from opendryfire.target_lock import target_geometry_revision
    from opendryfire.targets import TARGETS, ScaledTarget, from_artwork

    window = MainWindow()
    window.setAttribute(Qt.WA_DeleteOnClose)
    window.navigate("train")
    window.show()
    app.processEvents()
    controller = window._simple_train
    root = controller.root
    artwork.seed_idpa_preset(root)
    original = artwork.load_preset("IDPA", root)
    controller.set_camera_live(camera_name="synthetic", width=640, height=480)
    controller.begin_lock()
    for point in [(100., 80.), (220., 80.), (220., 200.), (100., 200.), (160., 347.5)]:
        controller.add_corner(*point)
    original_revision = target_geometry_revision(controller.target())
    preset_path = artwork.preset_path("IDPA", root)

    def wait_for_revision(expected):
        for _ in range(40):
            app.processEvents()
            if controller._effective_geometry_revision == expected:
                return
            QTest.qWait(25)
        assert controller._effective_geometry_revision == expected

    changed_circle = next(shape for shape in original.geometry if shape.kind == "circle")
    changed_circle = replace(
        changed_circle,
        points_px=((changed_circle.points_px[0][0] + 12.0,
                    changed_circle.points_px[0][1]), changed_circle.points_px[1]),
    )
    changed = replace(
        original,
        geometry=tuple(changed_circle if shape.key == changed_circle.key else shape
                       for shape in original.geometry),
    )
    # save_preset writes through a sibling temporary file and atomically replaces the JSON.
    artwork.save_preset(changed, root)
    changed_revision = target_geometry_revision(ScaledTarget(
        from_artwork("IDPA", root),
        scale=controller.scale,
        stand_distance_ft=controller.stand_distance_ft,
    ))
    wait_for_revision(changed_revision)
    assert changed_revision != original_revision
    assert controller.state.phase == TrainPhase.NEED_LOCK

    # A non-atomic external writer can briefly leave invalid JSON; it must fail closed.
    preset_path.write_text("{ temporarily invalid", encoding="utf-8")
    for _ in range(40):
        app.processEvents()
        if controller._effective_geometry_revision != changed_revision:
            break
        QTest.qWait(25)
    invalid_revision = controller._effective_geometry_revision
    expected_fallback_revision = target_geometry_revision(ScaledTarget(
        TARGETS["idpa"],
        scale=controller.scale,
        stand_distance_ft=controller.stand_distance_ft,
    ))
    assert invalid_revision == expected_fallback_revision
    assert invalid_revision != changed_revision
    assert controller.state.phase == TrainPhase.NEED_LOCK
    assert controller.state.lock_problems

    # Repairing the same preset is observed without an editor signal.
    artwork.save_preset(changed, root)
    wait_for_revision(changed_revision)
    assert controller.state.phase == TrainPhase.NEED_LOCK

    # Deletion selects the built-in fallback and remains calibration-incompatible.
    preset_path.unlink()
    for _ in range(40):
        app.processEvents()
        if (not controller._file_signature(preset_path)[0]
                and controller._effective_geometry_revision != changed_revision):
            break
        QTest.qWait(25)
    assert not controller._file_signature(preset_path)[0]
    fallback_revision = expected_fallback_revision
    wait_for_revision(fallback_revision)
    assert fallback_revision != changed_revision
    assert controller.state.phase == TrainPhase.NEED_LOCK

    # Creation is picked up by the watched presets directory and compatible geometry recovers.
    artwork.save_preset(original, root)
    wait_for_revision(original_revision)
    assert controller.state.phase == TrainPhase.READY
    assert not controller.state.lock_problems
    window.close()


def test_simple_train_final_rows_markers_and_saved_events_stay_aligned(app, tmp_path):
    import json
    from types import SimpleNamespace
    from PySide6.QtWidgets import QTableWidget
    from opendryfire.artwork import seed_idpa_preset
    from opendryfire.simple_drill import DrillProgress, parse_drill
    from opendryfire.simple_train import TrainPhase

    window = MainWindow()
    controller = window._simple_train
    root = controller.root
    seed_idpa_preset(root)

    class TargetFrame:
        def to_target(self, _x, _y):
            return (0.0, -10.0)

        def to_image(self, x, y):
            return (x, y)

    controller.state.drill = parse_drill("4 body", ordered=False, target_key="idpa")
    controller.state.drill.limited = False
    controller.state.progress = DrillProgress(controller.state.drill)
    controller.state.lock = SimpleNamespace(frame=TargetFrame())
    controller.state.beep_wall = 100.0
    controller._in_target_region = lambda _x, _y: True

    events = [
        ("miss", (105.0, 205.0)),
        ("hit", (115.0, 208.0)),
        ("miss", (125.0, 211.0)),
        ("hit", (135.0, 214.0)),
    ]
    for index, (kind, pixel) in enumerate(events):
        timestamp = 101.0 + index
        if kind == "miss":
            controller._record_miss(timestamp, *pixel)
        else:
            controller._record_flash(timestamp, *pixel, drift=0.0, frames=1)
    controller._finish_collect()

    assert controller.state.phase == TrainPhase.DONE
    assert controller.state.shot_pixels == [pixel for _, pixel in events]
    table = window.findChild(QTableWidget, "simpleTrainTable")
    assert table is not None
    assert table.rowCount() == len(events) + 1
    assert [table.item(row, 0).text() for row in range(len(events))] == [
        hit.zone for hit in controller.state.hits
    ]
    assert [hit.zone for hit in controller.state.hits if hit.zone == "miss"] == [
        "miss", "miss"
    ]

    class Worker:
        error = None

        def isRunning(self):
            return True

        def _elapsed(self, _event):
            pass

        def latest_frame(self):
            import numpy as np
            return np.full((480, 640, 3), 80, np.uint8)

        def stop(self):
            pass

        def wait(self):
            return True

    controller.state.lock = None
    window._worker = Worker()
    window._capture_state = "Capturing"
    window._consume_frame()
    assert window.preview._markers == tuple(controller.state.shot_pixels)

    record = json.loads((root / "results.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert record["target_scale"] == controller.scale
    assert record["target_preset"]["name"] == "IDPA"
    assert len(record["hits"]) == len(events)
    for index, ((kind, pixel), result, saved) in enumerate(
        zip(events, controller.state.hits, record["hits"])
    ):
        assert (saved["px"], saved["py"]) == pytest.approx(pixel)
        assert saved["location_known"] is True
        assert saved["zone"] == result.zone
        assert saved["points"] == result.points
        assert (saved["x"], saved["y"]) == pytest.approx((0.0, -10.0))
        assert (result.zone == "miss") == (kind == "miss")
        assert table.item(index, 0).text() == saved["zone"]
    window.close()


def test_results_replay_maps_primary_origin_and_scaled_hits_to_artwork(app, tmp_path):
    from opendryfire.artwork import load_preset, seed_idpa_preset
    from opendryfire.gui import _TargetReplay

    root = tmp_path / "dryfire"
    seed_idpa_preset(root)
    preset = load_preset("IDPA", root)
    primary = next(s for s in preset.geometry if s.area_name == "head-0")
    center = primary.points_px[0]

    # Saved coordinates are centered on head-0 and use printed inches. At
    # 1:5 scale, a 1 printed inch displacement is five full-size inches.
    assert _TargetReplay._hit_source_point(preset, 0.0, 0.0, 0.2) == pytest.approx(center)
    ppx = preset.horizontal.span_px / preset.horizontal.millimetres * 25.4
    ppy = preset.vertical.span_px / preset.vertical.millimetres * 25.4
    assert _TargetReplay._hit_source_point(preset, 0.2, -0.4, 0.2) == pytest.approx(
        (center[0] + ppx, center[1] + 2 * ppy)
    )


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
        assert f"python_thread={emission.thread}" in emission.message
        assert "native_thread=" in emission.message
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
