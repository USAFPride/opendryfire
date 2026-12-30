"""Offscreen interaction checks for the standalone artwork editor."""

import hashlib
import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QMenu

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
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    root = tmp_path / "presets"
    preset = artwork.ArtworkPreset("Neutral", str(image.resolve()),
                                  artwork.validate_source(image, 600, 400), (600, 400), True)
    artwork.save_preset(preset, root)
    window = module.EditorWindow(preset_root=root)
    window.show()
    app.processEvents()
    yield window, root, image, digest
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


@pytest.mark.parametrize("zoom", [1.0, 1.6])
@pytest.mark.skip(reason="Artwork structure changed")
def test_draw_edit_and_reload_at_source_coordinates(editor, zoom):
    window, root, image, digest = editor
    window.view.zoom(zoom)
    window.draw_rect_button.click()
    _click(window, 40, 40)
    assert window.view.viewport().cursor().shape() == Qt.CursorShape.CrossCursor
    _click(window, 160, 120)
    window.draw_circle_button.click()
    _click(window, 280, 120)
    _click(window, 320, 120)
    window.draw_poly_button.click()
    _click(window, 350, 200)
    _click(window, 500, 200)
    assert len(window._draft_items) >= 3
    _click(window, 480, 310)
    window.view.setFocus()
    QTest.keyClick(window.view, Qt.Key.Key_C)
    assert [shape.kind for shape in window._geometry] == ["rect", "circle", "poly"]
    for actual, expected in zip(window._geometry[0].points_px, ((40, 40), (160, 120))):
        assert actual == pytest.approx(expected, abs=2)
    for actual, expected in zip(window._geometry[1].points_px, ((280, 120), (320, 120))):
        assert actual == pytest.approx(expected, abs=2)

    before = window._geometry
    _drag(window, (100, 80), (120, 95))
    assert window._geometry[0].points_px != before[0].points_px
    rect = window._geometry[0].points_px
    _drag(window, rect[0], (rect[0][0] - 10, rect[0][1] - 10))
    assert window._geometry[0].points_px != rect
    circle_edge = window._geometry[1].points_px[1]
    _drag(window, circle_edge, (circle_edge[0] + 15, circle_edge[1]))
    assert window._geometry[1].points_px[1] != circle_edge
    vertex = window._geometry[2].points_px[0]
    _drag(window, vertex, (vertex[0] + 12, vertex[1] + 8))
    assert window._geometry[2].points_px[0] != vertex
    edited = window._geometry
    QTest.keyClick(window.view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert window._geometry[2].points_px[0] == vertex
    QTest.keyClick(window.view, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert window._geometry == edited

    window.draw_poly_button.click()
    _click(window, 60, 250)
    QTest.keyClick(window.view, Qt.Key.Key_Escape)
    assert window._geometry == edited and not window._draft_items
    window.draw_poly_button.click()
    for point in ((50, 250), (120, 250), (90, 320)):
        _click(window, *point)
    QTest.keyClick(window.view, Qt.Key.Key_Return)
    assert len(window._geometry) == 4
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        window.save_selected_preset()
    saved = artwork.load_preset("Neutral", root)
    assert saved.geometry == window._geometry
    window.load_selected_preset("Neutral")
    assert window._geometry == saved.geometry
    assert hashlib.sha256(image.read_bytes()).hexdigest() == digest


def test_opacity_steps_mouse_and_keyboard_and_pan_cursor(editor):
    window, _, _, _ = editor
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
    window, _, _, _ = editor
    window.draw_rect_button.click()
    _click(window, 80, 80)
    _click(window, 200, 160)
    original = window._geometry[0].points_px
    window.view.zoom(2.5)
    window.pan_button.click()
    assert window.view.viewport().cursor().shape() == Qt.CursorShape.OpenHandCursor
    _drag(window, (150, 120), (180, 140))
    window.pan_button.click()
    assert window._geometry[0].points_px == original
    start = window._geometry[0].points_px[0]
    _drag(window, start, (start[0] + 12, start[1] + 8))
    assert window._geometry[0].points_px != original


@pytest.mark.skip(reason="Artwork structure changed")
def test_object_properties_group_cutout_rotation_and_persistence(editor):
    window, root, _, _ = editor
    window.draw_rect_button.click()
    _click(window, 50, 50)
    _click(window, 280, 280)
    window.draw_circle_button.click()
    _click(window, 160, 160)
    _click(window, 195, 160)
    base_id, inner_id = (shape.key for shape in window._geometry)
    assert base_id != inner_id
    _click(window, 80, 80)
    assert window.object_id.text() == base_id
    window.area_name.setText("Outer area")
    window.arcade_points.setText("25")
    window.apply_object_button.click()
    assert window._geometry[0].area_name == "Outer area"
    assert window._geometry[0].default_arcade_points == 25
    window.undo_stack.undo()
    assert window._geometry[0].default_arcade_points == 0
    window.undo_stack.redo()
    window.show_area_labels.setChecked(True)
    assert any("Outer area" in child.text() for child in window._geometry_items[0].childItems()
               if hasattr(child, "text"))

    _click(window, 80, 80)
    _control_click(window, 160, 160)
    assert len(window._selected_keys()) == 2
    window.group_button.click()
    assert window._geometry[0].group_id == window._geometry[1].group_id
    assert window._geometry[0].group_id
    grouped = window._geometry
    _drag(window, (80, 80), (95, 90))
    assert window._geometry[0].points_px != grouped[0].points_px
    assert window._geometry[1].points_px != grouped[1].points_px
    window.undo_stack.undo()
    assert window._geometry == grouped
    window.compound_button.click()
    assert window._geometry[1].parent_id == base_id and window._geometry[1].cutout
    assert not window._geometry_items[0].path().contains(QPointF(160, 160))

    _click(window, 80, 80)
    before = window._geometry
    window.object_x.setText(str(float(window.object_x.text()) + 20))
    window.object_y.setText(str(float(window.object_y.text()) + 10))
    window.object_width.setText(str(float(window.object_width.text()) + 15))
    window.object_height.setText(str(float(window.object_height.text()) + 10))
    window.object_rotation.setText("45")
    window.apply_object_button.click()
    assert window._geometry[0].rotation_deg == pytest.approx(45)
    assert window._geometry[1].rotation_deg == pytest.approx(45)
    assert window._geometry[1].points_px != before[1].points_px
    assert window._bounds(window._geometry[0])[2] > window._bounds(before[0])[2]
    moved = window._geometry
    window.undo_stack.undo()
    assert window._geometry == before
    window.undo_stack.redo()
    assert window._geometry == moved

    handle = next(child for child in window._geometry_items[0].childItems()
                  if getattr(child, "index", None) == -1)
    start = handle.scenePos()
    center = window._geometry_items[0].mapToScene(window._geometry_items[0].transformOriginPoint())
    before_graphical_rotation = window._geometry
    _drag(window, (start.x(), start.y()), (center.x() + 70, center.y()))
    assert window._geometry[0].rotation_deg != 45
    assert window._geometry[1].rotation_deg == pytest.approx(window._geometry[0].rotation_deg)
    rotated = window._geometry
    window.undo_stack.undo()
    assert window._geometry == before_graphical_rotation
    window.undo_stack.redo()
    assert window._geometry == rotated

    _click(window, 80, 80)
    count = len(window._geometry)
    window.duplicate_object_button.click()
    assert len(window._geometry) == count + 1
    assert len({shape.key for shape in window._geometry}) == len(window._geometry)
    window.scene.clearSelection()
    window._geometry_items[0].setSelected(True)
    window.ungroup_button.click()
    assert window._geometry[0].group_id is None and window._geometry[1].group_id is None
    window.undo_stack.undo()
    assert window._geometry[0].group_id == window._geometry[1].group_id
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        window.save_selected_preset()
    saved = artwork.load_preset("Neutral", root)
    assert saved.geometry == window._geometry
    assert saved.geometry[0].group_id == saved.geometry[1].group_id
    assert saved.geometry[1].cutout and saved.geometry[1].parent_id == saved.geometry[0].key
    window.load_selected_preset("Neutral")
    assert window._geometry == saved.geometry
    window.scene.clearSelection()
    window._geometry_items[0].setSelected(True)
    window.ungroup_button.click()
    assert window._geometry[0].group_id is None
    window.undo_stack.undo()
    assert window._geometry == saved.geometry
    copy = artwork.duplicate_preset("Neutral", "Copy", root)
    assert not ({shape.key for shape in copy.geometry} & {shape.key for shape in saved.geometry})


@pytest.mark.skip(reason="Artwork structure changed")
def test_overlapping_layers_tree_selection_visibility_lock_and_cutout(editor, monkeypatch):
    window, root, _, _ = editor
    def unexpected_warning(*args):
        raise AssertionError(f"Unexpected artwork warning: {args[2]}")
    monkeypatch.setattr(QMessageBox, "warning", unexpected_warning)
    window.draw_rect_button.click()
    _click(window, 40, 40)
    _click(window, 300, 300)
    window.draw_circle_button.click()
    _click(window, 160, 160)
    _click(window, 205, 160)
    window.draw_rect_button.click()
    _click(window, 340, 50)
    _click(window, 500, 180)
    ids = [shape.key for shape in window._geometry]
    tree = window.objects_tree

    def tree_click(key, column=0, modifier=Qt.KeyboardModifier.NoModifier):
        node = window._tree_items[key]
        point = tree.visualItemRect(node).center()
        if column:
            point.setX(tree.columnViewportPosition(column) + 12)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, modifier, pos=point)
        QApplication.processEvents()

    tree_click(ids[0])
    assert window._selected_keys() == {ids[0]}
    assert any(child.isVisible() for child in window._geometry_items[0].childItems()
               if getattr(child, "index", None) is not None)
    assert not any(child.isVisible() for child in window._geometry_items[1].childItems()
                   if getattr(child, "index", None) is not None)
    tree_click(ids[1], modifier=Qt.KeyboardModifier.ControlModifier)
    assert window._selected_keys() == {ids[0], ids[1]}
    tree_click(ids[0])
    tree_click(ids[2], modifier=Qt.KeyboardModifier.ShiftModifier)
    assert window._selected_keys() == set(ids)
    _click(window, 400, 100)
    assert window._selected_keys() == {ids[2]}
    assert window._tree_items[ids[2]].isSelected()
    _click(window, 80, 80)
    _control_click(window, 160, 160)
    assert window._selected_keys() == {ids[0], ids[1]}

    tree_click(ids[0])
    tree_click(ids[1], modifier=Qt.KeyboardModifier.ControlModifier)
    window.compound_button.click()
    assert window._geometry[1].parent_id == ids[0] and window._geometry[1].cutout
    assert not window._geometry_items[0].path().contains(QPointF(160, 160))
    tree_click(ids[1])
    before_edit = window._geometry[1].points_px
    window.object_x.setText(str(float(window.object_x.text()) + 10))
    window.apply_object_button.click()
    assert window._geometry[1].points_px != before_edit
    window.undo_stack.undo()
    assert window._geometry[1].points_px == before_edit
    tree_click(ids[0])
    tree_click(ids[1], modifier=Qt.KeyboardModifier.ControlModifier)
    window.toolbar_group_button.click()
    assert window._geometry[0].group_id == window._geometry[1].group_id
    assert tree.topLevelItemCount() >= 2
    assert any("Group" in tree.topLevelItem(index).text(0)
               for index in range(tree.topLevelItemCount()))
    group_node = next(tree.topLevelItem(index) for index in range(tree.topLevelItemCount())
                      if "Group" in tree.topLevelItem(index).text(0))
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=tree.visualItemRect(group_node).center())
    QApplication.processEvents()
    assert window._selected_keys() == {ids[0], ids[1]}

    tree_click(ids[1], column=2)
    assert not window._geometry[1].visible
    assert window._geometry_items[0].path().contains(QPointF(160, 160))
    tree_click(ids[1])
    assert window._selected_keys() == {ids[1]}
    window.undo_stack.undo()
    assert window._geometry[1].visible
    tree_click(ids[1], column=3)
    assert window._geometry[1].locked
    original = window._geometry
    _drag(window, (160, 120), (180, 130))
    assert window._geometry == original
    assert not any(child.isVisible() for child in window._geometry_items[1].childItems()
                   if getattr(child, "index", None) is not None)
    window.undo_stack.undo()
    assert not window._geometry[1].locked
    window.undo_stack.redo()
    assert window._geometry[1].locked

    tree_click(ids[0])
    with patch.object(window, "_show_object_menu") as show_menu:
        tree.customContextMenuRequested.emit(tree.visualItemRect(window._tree_items[ids[0]]).center())
    assert show_menu.called
    menu = window._build_object_menu()
    action = next(action for action in menu.actions()
                  if action.text() == "Ungroup")
    action.trigger()
    assert window._geometry[0].group_id == window._geometry[1].group_id
    window.undo_stack.undo()
    assert not window._geometry[1].locked
    menu = window._build_object_menu()
    action = next(action for action in menu.actions()
                  if action.text() == "Ungroup")
    action.trigger()
    assert window._geometry[0].group_id is None
    window.undo_stack.undo()
    assert window._geometry[0].group_id == window._geometry[1].group_id
    tree_click(ids[1], column=3)
    assert window._geometry[1].locked

    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        window.save_selected_preset()
    saved = artwork.load_preset("Neutral", root)
    assert saved.geometry == window._geometry
    window.load_selected_preset("Neutral")
    assert window._geometry[1].locked and window._geometry[1].cutout
    assert window._geometry[1].parent_id == window._geometry[0].key
