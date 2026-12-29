"""Validated, GUI-only webcam preview preferences."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .storage import atomic_write_json


RESOLUTIONS = ((640, 480), (1280, 720), (1920, 1080))
FRAME_RATES = (30, 60)


def gui_prefs_path(root: Path | None = None) -> Path:
    return (root if root is not None else Path.home() / ".dryfire") / "gui.json"


@dataclass(frozen=True)
class GuiPreferences:
    camera_index: int = 0
    backend: str = "default"
    width: int = 1280
    height: int = 720
    fps: int = 60
    window_geometry: tuple[int, int, int, int] | None = None
    target: str | None = None
    camera_label: str | None = None
    camera_stable_id: str | None = None
    setup_confirmed: bool = False
    window_maximized: bool = False
    qt_device_id: str | None = None

    @classmethod
    def from_dict(cls, data: object) -> "GuiPreferences":
        required = {
            "camera_index", "backend", "width", "height", "fps", "window_geometry"
        }
        optional = {"target", "camera_label", "camera_stable_id", "setup_confirmed",
                    "window_maximized", "qt_device_id"}
        if not isinstance(data, dict) or not required <= set(data) or set(data) - required - optional:
            raise ValueError("gui.json must contain exactly the supported settings")
        for field_name in optional:
            if field_name in {"setup_confirmed", "window_maximized"}:
                continue
            value = data.get(field_name)
            limit = 2048 if field_name == "qt_device_id" else 256
            if value is not None and (not isinstance(value, str) or len(value) > limit):
                raise ValueError(f"gui.json {field_name} is invalid")
        confirmed = data.get("setup_confirmed", True)
        if type(confirmed) is not bool:
            raise ValueError("gui.json setup_confirmed is invalid")
        maximized = data.get("window_maximized", False)
        if type(maximized) is not bool:
            raise ValueError("gui.json window_maximized is invalid")
        index, backend = data["camera_index"], data["backend"]
        width, height, fps = data["width"], data["height"], data["fps"]
        geometry = data["window_geometry"]
        if type(index) is not int or not 0 <= index <= 99:
            raise ValueError("gui.json camera_index must be between 0 and 99")
        if backend not in ("default", "dshow_mjpg", "qt_ffmpeg"):
            raise ValueError("gui.json backend is unsupported")
        if backend == "qt_ffmpeg" and not data.get("qt_device_id"):
            raise ValueError("gui.json Qt camera identifier is missing")
        if type(width) is not int or type(height) is not int or (width, height) not in RESOLUTIONS:
            raise ValueError("gui.json resolution is unsupported")
        if type(fps) is not int or fps not in FRAME_RATES:
            raise ValueError("gui.json fps is unsupported")
        if geometry is not None:
            if (not isinstance(geometry, list) or len(geometry) != 4
                    or any(type(v) is not int for v in geometry)):
                raise ValueError("gui.json window_geometry must contain four integers")
            x, y, w, h = geometry
            if not (-32768 <= x <= 32767 and -32768 <= y <= 32767
                    and 400 <= w <= 4096 and 300 <= h <= 4096):
                raise ValueError("gui.json window_geometry is out of range")
            geometry = tuple(geometry)
        return cls(index, backend, width, height, fps, geometry,
                   data.get("target"), data.get("camera_label"),
                   data.get("camera_stable_id"), confirmed, maximized,
                   data.get("qt_device_id"))

    def to_dict(self) -> dict:
        return {
            "camera_index": self.camera_index,
            "backend": self.backend,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "window_geometry": list(self.window_geometry) if self.window_geometry else None,
            "target": self.target,
            "camera_label": self.camera_label,
            "camera_stable_id": self.camera_stable_id,
            "setup_confirmed": self.setup_confirmed,
            "window_maximized": self.window_maximized,
            "qt_device_id": self.qt_device_id,
        }


def load_gui_preferences(path: Path) -> GuiPreferences:
    if not path.exists():
        return GuiPreferences()
    try:
        return GuiPreferences.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"invalid {path.name}: {exc}") from exc


def save_gui_preferences(path: Path, prefs: GuiPreferences) -> None:
    atomic_write_json(path, GuiPreferences.from_dict(prefs.to_dict()).to_dict())


def backup_gui_preferences(source: Path, destination: Path) -> None:
    """Export only a validated saved GUI configuration, atomically."""
    if source.resolve() == destination.resolve():
        raise ValueError("backup destination must differ from GUI preferences")
    if not source.exists():
        raise ValueError("no saved GUI preferences to back up")
    save_gui_preferences(destination, load_gui_preferences(source))


def restore_gui_preferences(source: Path, destination: Path) -> GuiPreferences:
    """Validate before replacing the active file; return the imported values."""
    prefs = load_gui_preferences(source)
    if not source.exists():
        raise ValueError("backup file does not exist")
    if source.resolve() != destination.resolve():
        save_gui_preferences(destination, prefs)
    return prefs
