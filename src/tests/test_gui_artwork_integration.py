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
from PySide6.QtWidgets import QApplication, QMessageBox, QStyle, QStyleOptionViewItem

from opendryfire import artwork, devices, gui
from opendryfire.artwork import ArtworkPreset, Dimension
from opendryfire.artwork_editor import ArtworkEditor
from opendryfire.artwork_geometry import ArtworkElement
from opendryfire.gui import MainWindow, PAGE_IDS


@pytest.fixture
def integrated(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(artwork.Path, "home", lambda: tmp_path)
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


def test_scale_controls_show_axis_rates_warn_and_load_independent_mode(integrated, monkeypatch):
    from dataclasses import replace
    window, image = integrated
    tmp_path = image.parent
    source = tmp_path / "scale-reference.png"
    pixels = QImage(600, 400, QImage.Format.Format_RGB32)
    pixels.fill(0xffffffff)
    pixels.save(str(source))
    preset = ArtworkPreset("Scale check", str(source.resolve()), artwork.validate_source(source, 600, 400),
        (600, 400), False, Dimension("100 mm", 200, True), Dimension("100 mm", 100, True),
        scale_mode="independent")
    artwork.save_preset(preset, tmp_path)
    window.artwork_editor.refresh_presets("Scale check")
    editor = window.artwork_editor
    assert editor.scale_mode.currentData() == "independent"
    assert "X 0.5000 mm/px" in editor.scale_report.text()
    assert "Y 1.0000 mm/px" in editor.scale_report.text()
    assert "50.00%" in editor.scale_report.text()
    editor.scale_mode.setCurrentIndex(editor.scale_mode.findData("uniform"))
    assert "invalid" in editor.scale_report.text()
    with pytest.raises(ValueError, match="disagree"):
        replace(editor.current_preset, scale_mode="uniform").validate()
    editor.scale_mode.setCurrentIndex(editor.scale_mode.findData("independent"))
    assert "invalid" not in editor.scale_report.text()
    saved = replace(editor.current_preset, scale_mode="independent")
    artwork.save_preset(saved, tmp_path)
    editor.load_selected_preset("Scale check")
    assert editor.scale_mode.currentData() == "independent"


def test_feature_check_endpoints_geometry_warnings_edit_remove_and_reload(integrated, monkeypatch):
    window, image = integrated
    root = image.parent
    source = root / "feature-reference.png"
    pix = QImage(600, 400, QImage.Format.Format_RGB32)
    pix.fill(0xffffffff)
    pix.save(str(source))
    shape = ArtworkElement("head-box", "rect", ((100., 100.), (200., 200.)),
                           area_name="head-box")
    preset = ArtworkPreset("Feature test", str(source.resolve()),
        artwork.validate_source(source, 600, 400), (600, 400), False,
        Dimension("100 mm", 100, True), Dimension("100 mm", 100, True),
        geometry=(shape,))
    artwork.save_preset(preset, root)
    editor = window.artwork_editor
    editor.refresh_presets("Feature test")
    editor.feature_geometry.setCurrentText("head-box")
    editor.feature_axis.setCurrentIndex(editor.feature_axis.findData("horizontal"))
    editor.feature_dimension.setText("100 mm")
    editor.feature_select_button.click()
    editor._select_point(QPointF(100, 150))
    editor._select_point(QPointF(200, 150))
    assert "expected 100.0 mm" in editor.feature_report.text()
    assert "geometry 100.0 mm" in editor.feature_report.text()
    assert "0.00%" in editor.feature_report.text()

    edited = ArtworkElement("head-box", "rect", ((100., 100.), (197., 200.)),
                            area_name="head-box")
    editor._set_geometry((edited,))
    assert "geometry 97.0 mm" in editor.feature_report.text()
    assert "3.00%" in editor.feature_report.text()
    assert "warning" in editor.feature_report.text()
    edited = ArtworkElement("head-box", "rect", ((100., 100.), (190., 200.)),
                            area_name="head-box")
    editor._set_geometry((edited,))
    assert "geometry 90.0 mm" in editor.feature_report.text()
    assert "10.00%" in editor.feature_report.text()
    assert "acknowledgement required" in editor.feature_report.text()

    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    editor.save_selected_preset()
    reloaded = artwork.load_preset("Feature test", root)
    assert len(reloaded.feature_checks) == 1
    assert reloaded.feature_report()[0]["difference_percent"] == pytest.approx(10.0)

    editor.refresh_presets("Feature test")
    editor.feature_list.setCurrentIndex(0)
    editor.feature_dimension.setText("110 mm")
    editor._feature_endpoints = reloaded.feature_checks[0].endpoints
    editor._update_feature_report()
    assert "expected 110.0 mm" in editor.feature_report.text()
    updated = editor._edited_feature_checks()
    assert updated[0].millimetres == pytest.approx(110.0)
    editor.feature_remove_button.click()
    assert editor.current_preset.feature_checks == ()


def test_physical_geometry_resize_preserves_center_and_source_image(integrated):
    window, image = integrated
    root = image.parent
    source_hash = artwork.validate_source(image, 600, 400)
    shape = ArtworkElement("rect", "rect", ((100., 100.), (200., 200.)), area_name="rect")
    preset = ArtworkPreset("Resize test", str(image.resolve()), source_hash, (600, 400), False,
        Dimension("100 mm", 100, True), Dimension("50 mm", 50, True), geometry=(shape,),
        scale_mode="independent")
    artwork.save_preset(preset, root)
    editor = window.artwork_editor
    editor.refresh_presets("Resize test")
    editor._tree_selection_keys = {"rect"}
    editor.object_dimension_unit.setCurrentIndex(editor.object_dimension_unit.findData("in"))
    editor.object_width.setText("2")
    editor.object_height.setText("1")
    editor.resize_selected_physical()
    resized = editor._geometry[0]
    x, y, width, height = editor._bounds(resized)
    assert (x + width / 2, y + height / 2) == pytest.approx((150., 150.))
    assert width == pytest.approx(50.8)  # 2 in at 0.5 mm/px
    assert height == pytest.approx(25.4)  # 1 in at 1.0 mm/px
    assert artwork.validate_source(image, 600, 400) == source_hash


def test_polygon_bounds_scale_about_center_with_independent_axes(integrated):
    window, image = integrated
    root = image.parent
    polygon = ArtworkElement("triangle", "poly", ((50., 60.), (150., 60.), (100., 160.)))
    preset = ArtworkPreset("Polygon physical resize", str(image.resolve()),
        artwork.validate_source(image, 600, 400), (600, 400), False,
        Dimension("100 mm", 200, True), Dimension("100 mm", 100, True),
        geometry=(polygon,), scale_mode="independent")
    artwork.save_preset(preset, root)
    editor = window.artwork_editor
    editor.refresh_presets(preset.name)
    editor._tree_selection_keys = {"triangle"}
    editor.object_dimension_unit.setCurrentIndex(editor.object_dimension_unit.findData("mm"))
    editor.object_width.setText("100")
    editor.object_height.setText("100")
    editor.resize_selected_physical()
    resized = editor._geometry[0]
    assert editor._bounds(resized) == pytest.approx((0., 60., 200., 100.))
    for actual, expected in zip(resized.points_px, ((0., 60.), (200., 60.), (100., 160.))):
        assert actual == pytest.approx(expected)
    first = resized
    editor.resize_selected_physical()
    assert editor._geometry[0].points_px == first.points_px


def test_width_height_unit_display_and_repeated_resize_are_pixel_stable(integrated):
    window, image = integrated
    root = image.parent
    shape = ArtworkElement("rect", "rect", ((100., 100.), (200., 200.)), area_name="rect")
    preset = ArtworkPreset("Unit display test", str(image.resolve()),
        artwork.validate_source(image, 600, 400), (600, 400), False,
        Dimension("100 mm", 100, True), Dimension("50 mm", 50, True),
        geometry=(shape,), scale_mode="independent")
    artwork.save_preset(preset, root)
    editor = window.artwork_editor
    editor.refresh_presets("Unit display test")
    editor._geometry_items[0].setSelected(True)
    select = lambda unit: editor.object_dimension_unit.setCurrentIndex(
        editor.object_dimension_unit.findData(unit))
    original = editor._geometry
    assert editor.object_width.text() == "100.00"
    select("in")
    assert editor.object_width_label.text() == "Width in"
    # Fixture rates: X = 100 mm / 100 px = 1 mm/px; Y = 50 mm / 50 px = 1 mm/px.
    assert float(editor.object_width.text()) == pytest.approx(100 / 25.4, abs=0.005)
    assert float(editor.object_height.text()) == pytest.approx(100 / 25.4, abs=0.005)
    select("mm")
    assert editor.object_width_label.text() == "Width mm"
    assert float(editor.object_width.text()) == pytest.approx(100.0)
    assert float(editor.object_height.text()) == pytest.approx(100.0)
    select("px")
    assert editor.object_width_label.text() == "Width px"
    assert float(editor.object_width.text()) == pytest.approx(100.0)
    assert float(editor.object_height.text()) == pytest.approx(100.0)
    assert editor._geometry == original

    select("in")
    editor.object_width.setText("2")
    editor.object_height.setText("1")
    editor.resize_selected_physical()
    once = editor._geometry
    assert editor.object_dimension_unit.currentData() == "in"
    assert float(editor.object_width.text()) == pytest.approx(2.0)
    editor.resize_selected_physical()
    assert editor._geometry == once
    select("px")
    assert float(editor.object_width.text()) == pytest.approx(50.8)
    assert float(editor.object_height.text()) == pytest.approx(25.4)

    missing = artwork.replace(preset, name="No scale test", horizontal=None, vertical=None)
    artwork.save_preset(missing, root)
    editor.refresh_presets("No scale test")
    editor._geometry_items[0].setSelected(True)
    select("in")
    assert editor.object_width.text() == ""
    assert "Confirm valid" in editor.status_label.text()


def test_relative_center_position_preview_undo_and_reload(integrated):
    window, image = integrated
    root = image.parent
    reference = ArtworkElement("head", "circle", ((100., 100.), (110., 100.)), area_name="head-0")
    moving = ArtworkElement("body", "circle", ((100., 300.), (120., 300.)), area_name="body-0")
    preset = ArtworkPreset("Spacing test", str(image.resolve()), artwork.validate_source(image, 600, 400),
        (600, 400), False, Dimension("100 mm", 100, True), Dimension("100 mm", 100, True),
        geometry=(reference, moving), scale_mode="independent")
    artwork.save_preset(preset, root)
    editor = window.artwork_editor
    editor.refresh_presets("Spacing test")
    editor.position_reference.setCurrentIndex(editor.position_reference.findData("head"))
    editor.position_moving.setCurrentIndex(editor.position_moving.findData("body"))
    editor.object_dimension_unit.setCurrentIndex(editor.object_dimension_unit.findData("in"))
    editor.center_dx.setText("0")
    editor.center_dy.setText("9")
    assert "X 0.00 in" in editor.center_distances.text()
    assert "Y 7.87 in" in editor.center_distances.text()
    editor.apply_relative_position()
    new_body = next(s for s in editor._geometry if s.key == "body")
    assert new_body.points_px[0] == pytest.approx((100., 328.6))
    assert editor._bounds(new_body)[2:] == pytest.approx((40., 40.))
    assert editor._shape_center("head")[1] == pytest.approx((100., 100.))
    editor.undo_stack.undo()
    assert next(s for s in editor._geometry if s.key == "body").points_px == moving.points_px
    artwork.save_preset(artwork.replace(preset, geometry=editor._geometry), root)
    assert artwork.load_preset("Spacing test", root).geometry == preset.geometry


def test_center_offsets_convert_independent_axes_and_preserve_signed_geometry(integrated):
    window, image = integrated
    root = image.parent
    reference = ArtworkElement("ref", "circle", ((100., 100.), (110., 100.)), area_name="ref")
    moving = ArtworkElement("move", "circle", ((200., 250.), (220., 250.)), area_name="move")
    preset = ArtworkPreset("Offset units", str(image.resolve()), artwork.validate_source(image, 600, 400),
        (600, 400), False, Dimension("100 mm", 200, True), Dimension("100 mm", 100, True),
        geometry=(reference, moving), scale_mode="independent")
    artwork.save_preset(preset, root)
    editor = window.artwork_editor
    editor.refresh_presets("Offset units")
    editor.position_reference.setCurrentIndex(editor.position_reference.findData("ref"))
    editor.position_moving.setCurrentIndex(editor.position_moving.findData("move"))
    editor.center_dx.setText("-1")
    editor.center_dy.setText("2")
    original = editor._geometry

    select = lambda unit: editor.object_dimension_unit.setCurrentIndex(
        editor.object_dimension_unit.findData(unit))
    select("in")
    assert float(editor.center_dx.text()) == pytest.approx(-.5 / 25.4, abs=.005)
    assert float(editor.center_dy.text()) == pytest.approx(2 / 25.4, abs=.005)
    select("px")
    assert float(editor.center_dx.text()) == pytest.approx(-1, abs=.03)
    assert float(editor.center_dy.text()) == pytest.approx(2, abs=.03)
    assert editor._geometry == original

    select("mm")
    editor.center_dx.setText("-10")
    editor.center_dy.setText("20")
    editor.apply_relative_position()
    placed = next(shape for shape in editor._geometry if shape.key == "move")
    assert editor._shape_center("ref")[1] == pytest.approx((100., 100.))
    assert editor._shape_center("move")[1] == pytest.approx((80., 120.))
    assert editor._bounds(placed)[2:] == pytest.approx((40., 40.))
    assert editor.object_dimension_unit.currentData() == "mm"
    assert float(editor.center_dx.text()) == pytest.approx(-10)
    assert float(editor.center_dy.text()) == pytest.approx(20)
    assert "X -10.00 mm" in editor.center_distances.text()
    assert "Y 20.00 mm" in editor.center_distances.text()
    editor.apply_relative_position()
    assert editor._shape_center("move")[1] == pytest.approx((80., 120.))
    assert editor._bounds(next(shape for shape in editor._geometry if shape.key == "move"))[2:] == pytest.approx((40., 40.))

    no_scale = artwork.replace(preset, name="Offset without scales", horizontal=None, vertical=None)
    artwork.save_preset(no_scale, root)
    editor.refresh_presets("Offset without scales")
    editor.position_reference.setCurrentIndex(editor.position_reference.findData("ref"))
    editor.position_moving.setCurrentIndex(editor.position_moving.findData("move"))
    select("in")
    assert editor.center_dx.text() == ""
    assert editor.center_dy.text() == ""
    assert "confirmed width and height measurements are required" in editor.status_label.text().lower()
    unchanged = editor._geometry
    editor.center_dx.setText("12")
    editor.center_dy.setText("-8")
    editor.apply_relative_position()
    assert editor._geometry == unchanged
    assert "required" in editor.status_label.text().lower()
    select("px")
    editor.center_dx.setText("12")
    editor.center_dy.setText("-8")
    editor.apply_relative_position()
    assert editor._geometry != unchanged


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
    assert artwork.list_presets() == ["Copy", "IDPA", "Neutral", "USPSA"]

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
    assert editor.preset_selector.count() == 2
    assert editor.current_preset is not None
    assert editor.current_preset.name in {"IDPA", "USPSA"}
    assert editor.reference_item is not None
    assert editor._geometry
    assert image.exists()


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


@pytest.mark.parametrize("zoom", [1.0, 1.6])
def test_target_library_draw_edit_save_reload_keeps_source_coordinates(integrated, zoom):
    window, image = integrated
    root = image.parent
    editor = window.artwork_editor
    source_hash = artwork.validate_source(image, 600, 400)
    preset = ArtworkPreset("Source coordinate edit", str(image.resolve()),
        source_hash, (600, 400), True)
    artwork.save_preset(preset, root)
    editor.refresh_presets(preset.name)
    window.navigate("target_library")
    for _ in range(3):
        QApplication.processEvents()
    editor.view.zoom(zoom)
    editor.view.centerOn(QPointF(100, 80))
    for _ in range(3):
        QApplication.processEvents()
    editor.draw_rect_button.click()
    for point in ((40, 40), (160, 120)):
        viewport_point = editor.view.viewportTransform().map(QPointF(*point)).toPoint()
        assert editor.view.viewport().rect().contains(viewport_point)
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=viewport_point)
    shape = editor._geometry[0]
    assert shape.kind == "rect"
    tolerance_px = .5 / editor.view.viewportTransform().m11()
    for actual, expected in zip(shape.points_px, ((40., 40.), (160., 120.))):
        assert actual == pytest.approx(expected, abs=tolerance_px)
    assert editor._bounds(shape) == pytest.approx((40., 40., 120., 80.), abs=tolerance_px * 2)
    before = shape.points_px
    editor.undo_stack.undo()
    assert editor._geometry == ()
    editor.undo_stack.redo()
    assert editor._geometry[0].points_px == before
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        editor.save_selected_preset()
    editor.load_selected_preset(preset.name)
    assert editor._geometry[0].points_px == before
    assert artwork.validate_source(image, 600, 400) == source_hash


def test_target_library_object_properties_group_cutout_and_persistence(integrated):
    window, image = integrated
    root = image.parent
    editor = window.artwork_editor
    preset = ArtworkPreset("Object properties", str(image.resolve()),
        artwork.validate_source(image, 600, 400), (600, 400), True)
    artwork.save_preset(preset, root)
    editor.refresh_presets(preset.name)
    window.navigate("target_library")
    QApplication.processEvents()
    shapes = (
        ArtworkElement("base", "rect", ((50., 50.), (280., 280.))),
        ArtworkElement("inner", "circle", ((160., 160.), (195., 160.))),
    )
    editor._set_geometry(shapes)
    editor._geometry_items[0].setSelected(True)
    editor.area_name.setText("Outer area")
    editor.arcade_points.setText("25")
    editor.apply_object_button.click()
    assert editor._geometry[0].area_name == "Outer area"
    assert editor._geometry[0].default_arcade_points == 25
    editor.undo_stack.undo()
    assert editor._geometry[0].default_arcade_points == 0
    editor.undo_stack.redo()
    editor._geometry_items[0].setSelected(True)
    editor._geometry_items[1].setSelected(True)
    editor.group_button.click()
    assert editor._geometry[0].group_id == editor._geometry[1].group_id
    editor.compound_button.click()
    assert editor._geometry[1].parent_id == "base" and editor._geometry[1].cutout
    saved_geometry = editor._geometry
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        editor.save_selected_preset()
    editor.load_selected_preset(preset.name)
    assert editor._geometry == saved_geometry


def test_target_library_layers_selection_visibility_and_lock(integrated):
    window, image = integrated
    root = image.parent
    editor = window.artwork_editor
    preset = ArtworkPreset("Layer controls", str(image.resolve()),
        artwork.validate_source(image, 600, 400), (600, 400), True)
    artwork.save_preset(preset, root)
    editor.refresh_presets(preset.name)
    window.navigate("target_library")
    QApplication.processEvents()
    shapes = (
        ArtworkElement("base", "rect", ((40., 40.), (300., 300.))),
        ArtworkElement("inner", "circle", ((160., 160.), (205., 160.))),
        ArtworkElement("detail", "rect", ((340., 50.), (500., 180.))),
    )
    editor._set_geometry(shapes)
    tree = editor.objects_tree
    def click(key, column=0, modifier=Qt.KeyboardModifier.NoModifier):
        item = editor._tree_items[key]
        tree.scrollToItem(item)
        QApplication.processEvents()
        pos = tree.visualItemRect(item).center()
        pos.setX(max(tree.columnViewportPosition(0) + 8,
                     min(pos.x(), tree.columnViewportPosition(1) - 8)))
        if column:
            tree.horizontalScrollBar().setValue(tree.horizontalScrollBar().maximum())
            QApplication.processEvents()
            option = QStyleOptionViewItem()
            index = tree.indexFromItem(item, column)
            delegate = tree.itemDelegateForIndex(index)
            delegate.initStyleOption(option, index)
            option.rect = tree.visualRect(index)
            indicator = tree.style().subElementRect(
                QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, tree)
            assert indicator.isValid() and not indicator.isEmpty()
            pos = indicator.center()
            assert tree.itemAt(pos) is item
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, modifier, pos=pos)
        QApplication.processEvents()

    click("base")
    assert editor._selected_keys() == {"base"}
    click("inner", modifier=Qt.KeyboardModifier.ControlModifier)
    assert editor._selected_keys() == {"base", "inner"}
    click("inner", column=2)
    assert not editor._geometry[1].visible
    editor.undo_stack.undo()
    assert editor._geometry[1].visible
    click("inner", column=3)
    before = editor._geometry
    assert editor._geometry[1].locked
    editor.undo_stack.undo()
    assert editor._geometry == before[:1] + (artwork.replace(before[1], locked=False),) + before[2:]
    editor.undo_stack.redo()
    assert editor._geometry[1].locked


def test_target_library_layer_context_menu_groups_and_preserves_locked_geometry(integrated):
    window, image = integrated
    editor = window.artwork_editor
    window.navigate("target_library")
    QApplication.processEvents()
    shapes = (
        ArtworkElement("base", "rect", ((40., 40.), (300., 300.))),
        ArtworkElement("inner", "circle", ((160., 160.), (205., 160.))),
    )
    editor._set_geometry(shapes)
    tree = editor.objects_tree
    base_item = editor._tree_items["base"]
    tree.scrollToItem(base_item)
    QApplication.processEvents()
    base_item = editor._tree_items["base"]
    first_index = tree.indexFromItem(base_item, 0)
    first = tree.visualRect(first_index).center()
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=first)
    QApplication.processEvents()
    second_item = editor._tree_items["inner"]
    tree.scrollToItem(second_item)
    QApplication.processEvents()
    second_item = editor._tree_items["inner"]
    second_index = tree.indexFromItem(second_item, 0)
    second = tree.visualRect(second_index).center()
    second.setX(tree.columnViewportPosition(0) + 40)
    assert tree.itemAt(second) is second_item
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.ControlModifier, pos=second)
    assert editor._selected_keys() == {"base", "inner"}
    editor.toolbar_group_button.click()
    QApplication.processEvents()
    assert editor._geometry[0].group_id == editor._geometry[1].group_id
    assert tree.topLevelItemCount() == 1
    group_node = tree.topLevelItem(0)
    assert group_node.data(0, Qt.ItemDataRole.UserRole) is None
    menu = editor._build_object_menu()
    ungroup = next(action for action in menu.actions() if action.text() == "Ungroup")
    ungroup.trigger()
    assert editor._geometry[0].group_id is None
    assert editor._geometry[1].group_id is None
