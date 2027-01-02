"""Offscreen interaction checks for the standalone artwork editor."""

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from opendryfire import artwork


@pytest.fixture
def editor(tmp_path):
    path = Path(__file__).resolve().parents[2] / "tools" / "artwork_editor_prototype.py"
    spec = importlib.util.spec_from_file_location("artwork_editor_prototype", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    app = QApplication.instance() or QApplication([])
    image = tmp_path / "neutral.png"
    canvas = QImage(600, 400, QImage.Format.Format_RGB32)
    canvas.fill(0xffffffff)
    assert canvas.save(str(image))
    root = tmp_path / "presets"
    preset = artwork.ArtworkPreset("Neutral", str(image.resolve()),
                                  artwork.validate_source(image, 600, 400), (600, 400), True)
    artwork.save_preset(preset, root)
    window = module.EditorWindow(preset_root=root)
    window.show()
    app.processEvents()
    yield window, root, image
    window.close()


def _position(window, x, y):
    return window.view.mapFromScene(QPointF(x, y))


def _click(window, x, y):
    QTest.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton,
                     pos=_position(window, x, y))
    QApplication.processEvents()


def _control_click(window, x, y):
    QTest.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.ControlModifier, pos=_position(window, x, y))
    QApplication.processEvents()


def _drag(window, start, end):
    QTest.mousePress(window.view.viewport(), Qt.MouseButton.LeftButton,
                     pos=_position(window, *start))
    QApplication.processEvents()
    QTest.mouseMove(window.view.viewport(), pos=_position(window, *end), delay=20)
    QApplication.processEvents()
    QTest.mouseRelease(window.view.viewport(), Qt.MouseButton.LeftButton,
                       pos=_position(window, *end))
    QApplication.processEvents()




def test_opacity_steps_mouse_and_keyboard_and_pan_cursor(editor):
    window, _, _ = editor
    slider = window.opacity
    assert slider.value() == 100 and window.opacity_label.text() == "100%"
    slider.setValue(83)
    assert slider.value() == 85 and window.opacity_label.text() == "85%"
    slider.setValue(97)
    assert slider.value() == 95 and window.opacity_label.text() == "95%"
    slider.setFocus()
    QTest.keyClick(slider, Qt.Key.Key_Left)
    assert slider.value() == 90 and window.reference_item.opacity() == .9
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton,
                     pos=slider.rect().center())
    assert slider.value() % 5 == 0
    _drag_slider = slider.rect().center()
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=_drag_slider)
    QTest.mouseMove(slider, pos=slider.rect().topLeft(), delay=20)
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=slider.rect().topLeft())
    assert slider.value() % 5 == 0 and window.opacity_label.text() == f"{slider.value()}%"
    window.pan_button.click()
    assert window.view.viewport().cursor().shape() == Qt.CursorShape.OpenHandCursor
    window.pan_button.click()
    assert window.view.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor


def test_panning_keeps_geometry_in_source_coordinates(editor):
    window, _, _ = editor
    existing_keys = {shape.key for shape in window._geometry}
    window.draw_rect_button.click()
    # The neutral preset already contains shapes around the canvas center.
    # Place this regression rectangle in an exposed area so another item
    # cannot intercept the drag after zooming and panning.
    _click(window, 420, 260)
    _click(window, 500, 340)
    drawn = next(shape for shape in window._geometry if shape.key not in existing_keys)
    drawn_key = drawn.key
    original = drawn.points_px
    window.view.zoom(2.5)
    window.pan_button.click()
    assert window.view.viewport().cursor().shape() == Qt.CursorShape.OpenHandCursor
    _drag(window, (150, 120), (180, 140))
    window.pan_button.click()
    drawn = next(shape for shape in window._geometry if shape.key == drawn_key)
    assert drawn.points_px == original
    start = drawn.points_px[0]
    _drag(window, start, (start[0] + 12, start[1] + 8))
    drawn = next(shape for shape in window._geometry if shape.key == drawn_key)
    assert drawn.points_px != original
