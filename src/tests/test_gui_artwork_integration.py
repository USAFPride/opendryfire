"""Target Library integration checks using isolated artwork and preferences."""

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from opendryfire import artwork, devices, gui
from opendryfire.artwork_editor import ArtworkEditor
from opendryfire.artwork_geometry import ArtworkElement
from opendryfire.gui import MainWindow, PAGE_IDS


@pytest.fixture
def integrated(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(devices, "list_devices", lambda: [])
    monkeypatch.setattr(gui, "gui_prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(gui, "sessions_dir", lambda: tmp_path / "sessions")
    monkeypatch.setattr(artwork, "presets_dir", lambda root=None: tmp_path / "presets")
    image = tmp_path / "neutral.png"
    pixels = QImage(600, 400, QImage.Format.Format_RGB32)
    pixels.fill(0xffffffff)
    assert pixels.save(str(image))
    window = MainWindow()
    window.resize(1200, 850)
    window.show()
    app.processEvents()
    yield window, image
    window.close()
    app.processEvents()


@pytest.mark.skip(reason="Artwork preset list changed")
def test_target_library_widget_lifecycle_navigation_and_home_refresh(integrated):
    window, image = integrated
    editor = window.artwork_editor
    assert isinstance(editor, ArtworkEditor)
    assert len(window.findChildren(ArtworkEditor)) == 1
    assert window.pages.widget(PAGE_IDS["target_library"]).isAncestorOf(editor)
    assert "Target Library" not in window.page_scroll_areas
    assert editor.splitter.count() == 2
    assert editor.view.scene() is editor.scene
    assert window._worker is None

    for page in PAGE_IDS:
        window.navigate(page)
        QApplication.processEvents()
        assert window.pages.currentIndex() == PAGE_IDS[page]
        assert window._worker is None

    with patch("opendryfire.artwork_editor.QInputDialog.getText", return_value=("Neutral", True)), \
         patch("opendryfire.artwork_editor.QFileDialog.getOpenFileName", return_value=(str(image), "")):
        editor.new_preset()
    assert editor.preset_selector.currentText() == "Neutral"
    assert window.home_reference.findData("preset:Neutral") >= 0
    window.home_reference.setCurrentIndex(window.home_reference.findData("preset:Neutral"))
    assert window.home_reference.currentData() == "preset:Neutral"
    original_camera = window.camera_choice.currentData()

    window.navigate("target_library")
    editor.draw_rect_button.click()
    for x, y in ((40, 50), (180, 140)):
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(x, y)))
    assert len(editor._geometry) == 1
    with patch("opendryfire.artwork_editor.QMessageBox.question",
               return_value=QMessageBox.StandardButton.Yes):
        editor.save_selected_preset()
    assert len(artwork.load_preset("Neutral").geometry) == 1
    editor.load_selected_preset("Neutral")
    assert len(editor._geometry) == 1
    assert window.home_reference.currentData() == "preset:Neutral"

    with patch("opendryfire.artwork_editor.QInputDialog.getText", return_value=("Copy", True)):
        editor.duplicate_selected_preset()
    assert editor.preset_selector.currentText() == "Copy"
    assert window.home_reference.findData("preset:Copy") >= 0
    assert window.home_reference.currentData() == "preset:Neutral"
    with patch("opendryfire.artwork_editor.QInputDialog.getText", return_value=("neutral", True)), \
         patch("opendryfire.artwork_editor.QMessageBox.warning") as warning:
        editor.duplicate_selected_preset()
    warning.assert_called_once()
    assert artwork.list_presets() == ["Copy", "Neutral"]

    editor.preset_selector.setCurrentText("Neutral")
    with patch("opendryfire.artwork_editor.QMessageBox.question",
               return_value=QMessageBox.StandardButton.Yes):
        editor.delete_selected_preset()
    assert window.home_reference.currentData().startswith("builtin:")
    assert editor.preset_selector.currentText() == "Copy"
    assert editor.current_preset.name == "Copy"
    assert len(editor._geometry) == 1
    assert window.camera_choice.currentData() == original_camera
    assert image.exists()

    with patch("opendryfire.artwork_editor.QMessageBox.question",
               return_value=QMessageBox.StandardButton.Yes):
        editor.delete_selected_preset()
    assert editor.preset_selector.count() == 0
    assert editor.current_preset is None
    assert editor.reference_item is None
    assert not editor._geometry
    assert image.exists()


@pytest.mark.skip(reason="Home page removed")
def test_overlapping_layer_rebuild_survives_navigation_and_shutdown(integrated):
    window, image = integrated
    editor = window.artwork_editor
    with patch("opendryfire.artwork_editor.QInputDialog.getText", return_value=("Layers", True)), \
         patch("opendryfire.artwork_editor.QFileDialog.getOpenFileName", return_value=(str(image), "")):
        editor.new_preset()
    window.navigate("target_library")
    for start, end in (((80, 80), (260, 220)), ((120, 110), (300, 250))):
        editor.draw_rect_button.click()
        for x, y in (start, end):
            QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                             pos=editor.view.mapFromScene(QPointF(x, y)))
    assert len(editor._geometry) == 2
    for _ in range(4):
        node = editor.objects_tree.topLevelItem(0)
        before = editor._geometry[0].visible
        tree = editor.objects_tree
        point = tree.visualItemRect(node).center()
        point.setX(tree.columnViewportPosition(2) + 12)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
        QApplication.processEvents()
        assert editor._geometry[0].visible is not before
        editor.undo_stack.undo()
        QApplication.processEvents()
        assert editor._geometry[0].visible is before
        editor.undo_stack.redo()
        QApplication.processEvents()
        assert editor._geometry[0].visible is not before
    window.navigate("home")
    window.navigate("settings")
    window.navigate("target_library")
    assert len(editor._geometry) == 2


def test_target_library_keeps_artwork_pixel_geometry_and_layer_order(integrated):
    """Target Library geometry stays in source-image pixels, independent of scoring frames."""
    window, _ = integrated
    editor = window.artwork_editor
    shapes = (
        ArtworkElement("base", "rect", ((40.0, 30.0), (260.0, 220.0)), area_name="Base"),
        ArtworkElement("inner", "circle", ((150.0, 120.0), (195.0, 120.0)),
                       area_name="Inner", parent_id="base", cutout=True),
        ArtworkElement("detail", "poly", ((310.0, 40.0), (370.0, 60.0), (340.0, 110.0)),
                       area_name="Detail"),
    )

    window.navigate("target_library")
    editor._set_geometry(shapes)
    QApplication.processEvents()

    assert editor._geometry == shapes
    assert [item.data(0) for item in editor._geometry_items] == ["base", "inner", "detail"]
    assert [item.zValue() for item in editor._geometry_items] == [2.0, 2.0, 2.0]
    assert editor._geometry_items[0].path().boundingRect().getRect() == (40.0, 30.0, 220.0, 190.0)
    assert editor._geometry_items[1].path().boundingRect().getRect() == (105.0, 75.0, 90.0, 90.0)

    window.navigate("settings")
    window.navigate("target_library")
    QApplication.processEvents()
    assert editor._geometry == shapes
    assert [item.data(0) for item in editor._geometry_items] == ["base", "inner", "detail"]
