"""GUI preview state stays separate from CLI config and rejects bad files."""

import json

import pytest

from opendryfire.gui_preferences import (
    GuiPreferences, gui_prefs_path, load_gui_preferences, save_gui_preferences,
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
