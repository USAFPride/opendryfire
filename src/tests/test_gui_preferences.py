"""GUI preview state stays separate from CLI config and rejects bad files."""

import json

import pytest

from opendryfire.gui_preferences import (
    GuiPreferences, backup_gui_preferences, gui_prefs_path, load_gui_preferences,
    restore_gui_preferences, save_gui_preferences,
)


def test_gui_preferences_round_trip_and_separate_file(tmp_path):
    cli_config = tmp_path / "config.json"
    cli_config.write_text('{"camera": 5}', encoding="utf-8")
    path = gui_prefs_path(tmp_path)
    prefs = GuiPreferences(3, "dshow_mjpg", 1920, 1080, 30, (20, 30, 800, 600))
    save_gui_preferences(path, prefs)
    assert load_gui_preferences(path) == prefs
    assert cli_config.read_text(encoding="utf-8") == '{"camera": 5}'


@pytest.mark.parametrize("data", [
    [], {"camera_index": -1},
    {"camera_index": True, "backend": "default", "width": 1280,
     "height": 720, "fps": 60, "window_geometry": None},
    {"camera_index": 0, "backend": "unknown", "width": 1280,
     "height": 720, "fps": 60, "window_geometry": None},
    {"camera_index": 0, "backend": "default", "width": 123,
     "height": 720, "fps": 60, "window_geometry": None},
    {"camera_index": 0, "backend": "default", "width": 1280,
     "height": 720, "fps": 999, "window_geometry": None},
    {"camera_index": 0, "backend": "default", "width": 1280,
     "height": 720, "fps": 60, "window_geometry": [0, 0, 2, 3]},
])
def test_invalid_gui_preferences_are_rejected(tmp_path, data):
    path = gui_prefs_path(tmp_path)
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="gui.json"):
        load_gui_preferences(path)
    assert json.loads(path.read_text(encoding="utf-8")) == data


def test_missing_gui_preferences_use_defaults(tmp_path):
    assert load_gui_preferences(gui_prefs_path(tmp_path)) == GuiPreferences()


def test_legacy_gui_preferences_migrate_without_losing_preview_options(tmp_path):
    path = gui_prefs_path(tmp_path)
    legacy = GuiPreferences(4, "default", 640, 480, 30, (20, 30, 800, 600)).to_dict()
    for field in ("target", "camera_label", "camera_stable_id", "setup_confirmed"):
        legacy.pop(field)
    path.write_text(json.dumps(legacy), encoding="utf-8")
    loaded = load_gui_preferences(path)
    assert loaded.camera_index == 4
    assert loaded.setup_confirmed
    assert loaded.target is None
    save_gui_preferences(path, loaded)
    assert load_gui_preferences(path) == loaded


def test_backup_and_restore_validated_gui_preferences(tmp_path):
    active = gui_prefs_path(tmp_path)
    backup = tmp_path / "backup.json"
    original = GuiPreferences(3, "default", 640, 480, 30)
    save_gui_preferences(active, original)
    backup_gui_preferences(active, backup)
    save_gui_preferences(active, GuiPreferences(camera_index=8))
    assert restore_gui_preferences(backup, active) == original
    assert load_gui_preferences(active) == original


def test_invalid_backup_never_replaces_existing_preferences(tmp_path):
    active = gui_prefs_path(tmp_path)
    backup = tmp_path / "backup.json"
    save_gui_preferences(active, GuiPreferences(camera_index=7))
    before = active.read_bytes()
    backup.write_text('{"camera_index": "private-device-id"}', encoding="utf-8")
    with pytest.raises(ValueError, match="backup.json"):
        restore_gui_preferences(backup, active)
    assert active.read_bytes() == before


def test_failed_atomic_restore_keeps_existing_preferences(tmp_path, monkeypatch):
    from opendryfire import gui_preferences

    active = gui_prefs_path(tmp_path)
    backup = tmp_path / "backup.json"
    save_gui_preferences(active, GuiPreferences(camera_index=7))
    save_gui_preferences(backup, GuiPreferences(camera_index=2))
    before = active.read_bytes()

    def fail(*args):
        raise OSError("disk failure")

    monkeypatch.setattr(gui_preferences, "atomic_write_json", fail)
    with pytest.raises(OSError, match="disk failure"):
        restore_gui_preferences(backup, active)
    assert active.read_bytes() == before
