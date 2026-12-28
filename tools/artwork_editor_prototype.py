"""Standalone PySide6 artwork workspace prototype (no application integration)."""

from __future__ import annotations

import sys
import math
from pathlib import Path

from opendryfire import artwork

from PySide6.QtCore import Qt, QRectF, Signal, QPointF
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QPolygonF, QShortcut, QKeySequence, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QGraphicsPixmapItem, QGraphicsScene,
    QInputDialog, QMessageBox,
    QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton, QSlider,
    QSplitter, QVBoxLayout, QWidget, QScrollArea, QGraphicsEllipseItem,
)
from opendryfire.artwork_geometry import ArtworkElement


class ArtworkView(QGraphicsView):
    point_selected = Signal(QPointF)
    polygon_finished = Signal()
    drawing_cancelled = Signal()
    selection_deleted = Signal()
    cursor_moved = Signal(QPointF)

    def __init__(self, scene: QGraphicsScene, parent=None) -> None:
        super().__init__(scene, parent)
        self.setObjectName("artworkWorkspace")
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._pressed_item = None
        self._pressed_pos = None
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self._zoom = 1.0
        self._initial_fit_pending = True

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._initial_fit_pending:
            self._initial_fit_pending = False
            # The first fit in load_reference can run before the splitter has
            # assigned a real viewport. Fit again once this view is laid out.
            self.fit_artwork()

    def wheelEvent(self, event) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.zoom(factor)
        event.accept()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.selection_active():
            self.point_selected.emit(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        self._pressed_item = self.itemAt(event.position().toPoint())
        self._pressed_pos = self._pressed_item.scenePos() if self._pressed_item is not None else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.selection_active():
            self.cursor_moved.emit(self.mapToScene(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if self._pressed_item is not None and self._pressed_pos is not None:
            self.drag_finished(self._pressed_item, self._pressed_pos)
        self._pressed_item = None
        self._pressed_pos = None

    def mouseDoubleClickEvent(self, event) -> None:
        if self.selection_active():
            self.polygon_finished.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.drawing_cancelled.emit()
            event.accept()
        elif event.key() in (Qt.Key.Key_C, Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.selection_active():
            self.polygon_finished.emit()
            event.accept()
        elif event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.selection_deleted.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


    def zoom(self, factor: float) -> None:
        if factor > 1 and self._zoom >= 12 or factor < 1 and self._zoom <= 0.08:
            return
        self.scale(factor, factor)
        self._zoom *= factor

    def fit_artwork(self) -> None:
        rect = self.scene().itemsBoundingRect()
        if not rect.isEmpty():
            self.fitInView(rect.adjusted(-24, -24, 24, 24), Qt.AspectRatioMode.KeepAspectRatio)
            self._zoom = 1.0


class GeometryChange(QUndoCommand):
    def __init__(self, window, before, after, label):
        super().__init__(label)
        self.window, self.before, self.after = window, before, after

    def redo(self):
        self.window._set_geometry(self.after)

    def undo(self):
        self.window._set_geometry(self.before)


class GeometryHandle(QGraphicsEllipseItem):
    def __init__(self, key: str, index: int, x: float, y: float, parent):
        super().__init__(-5, -5, 10, 10, parent)
        self.key = key
        self.index = index
        self.setPos(x, y)
        self.setBrush(QColor("white"))
        self.setPen(QPen(QColor("#008577"), 2))
        self.setFlag(self.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(self.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setZValue(4)

    def mousePressEvent(self, event) -> None:
        self.parentItem().setSelected(True)
        super().mousePressEvent(event)


class EditorWindow(QMainWindow):
    def __init__(self, sample_path: Path | None = None, preset_root: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Generic Artwork Editor Prototype")
        self.resize(1200, 850)
        self.preset_root = preset_root
        root = QWidget(self)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(6)
        toolbar = QWidget(root)
        toolbar.setObjectName("topToolbar")
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(4, 2, 4, 2)
        self.open_button = QPushButton("Open reference…", toolbar)
        self.preset_selector = QComboBox(toolbar)
        self.preset_selector.setObjectName("presetSelector")
        self.duplicate_button = QPushButton("Duplicate Preset", toolbar)
        self.new_button = QPushButton("New", toolbar)
        self.save_button = QPushButton("Save", toolbar)
        self.delete_button = QPushButton("Delete", toolbar)
        self.fit_button = QPushButton("Fit", toolbar)
        self.pan_button = QPushButton("Pan", toolbar)
        self.pan_button.setCheckable(True)
        self.zoom_out_button = QPushButton("−", toolbar)
        self.zoom_in_button = QPushButton("+", toolbar)
        self.zoom_out_button.setAccessibleName("Zoom out")
        self.zoom_in_button.setAccessibleName("Zoom in")
        self.reference_toggle = QCheckBox("Reference", toolbar)
        self.reference_toggle.setChecked(True)
        self.opacity = QSlider(Qt.Orientation.Horizontal, toolbar)
        self.opacity.setObjectName("referenceOpacity")
        self.opacity.setRange(0, 100)
        self.opacity.setSingleStep(5)
        self.opacity.setPageStep(5)
        self.opacity.setValue(100)
        self.opacity.setFixedWidth(130)
        self.opacity_label = QLabel("100%", toolbar)
        for widget in (QLabel("Preset", toolbar), self.preset_selector, self.new_button, self.save_button, self.delete_button,
                       self.duplicate_button, self.open_button, self.fit_button, self.pan_button, self.zoom_out_button,
                       self.zoom_in_button, self.reference_toggle,
                       QLabel("Opacity", toolbar), self.opacity, self.opacity_label):
            bar.addWidget(widget)
        bar.addStretch(1)
        self.scene = QGraphicsScene(self)
        self.scene.setSceneRect(0, 0, 1000, 700)
        self.view = ArtworkView(self.scene, root)
        self.view.setBackgroundBrush(QColor("#eceff2"))
        self.canvas = self.view
        self.properties = QWidget(root)
        self.properties.setObjectName("propertiesPanel")
        self.properties.setMinimumWidth(240)
        properties_layout = QVBoxLayout(self.properties)
        properties_layout.setContentsMargins(12, 12, 12, 12)
        properties_layout.addWidget(QLabel("Properties", self.properties))
        self.preset_name = QLabel("—", self.properties)
        self.preset_width = QLineEdit(self.properties)
        self.preset_height = QLineEdit(self.properties)
        self.preset_width.setPlaceholderText("—")
        self.preset_height.setPlaceholderText("—")
        self.select_width_button = QPushButton("Select Width", self.properties)
        self.select_height_button = QPushButton("Select Height", self.properties)
        for title, value in (("Name", self.preset_name), ("Width", self.preset_width), ("Height", self.preset_height)):
            properties_layout.addWidget(QLabel(title, self.properties))
            properties_layout.addWidget(value)
            if title == "Width":
                properties_layout.addWidget(self.select_width_button)
            elif title == "Height":
                properties_layout.addWidget(self.select_height_button)
        self.draw_rect_button = QPushButton("Rectangle", self.properties)
        self.draw_circle_button = QPushButton("Circle", self.properties)
        self.draw_poly_button = QPushButton("Polygon", self.properties)
        self.finish_poly_button = QPushButton("Finish Polygon", self.properties)
        self.cancel_draw_button = QPushButton("Cancel Drawing", self.properties)
        self.delete_shape_button = QPushButton("Delete Selection", self.properties)
        self.undo_button = QPushButton("Undo", self.properties)
        self.redo_button = QPushButton("Redo", self.properties)
        for button in (self.draw_rect_button, self.draw_circle_button, self.draw_poly_button,
                       self.finish_poly_button, self.cancel_draw_button, self.delete_shape_button,
                       self.undo_button, self.redo_button):
            properties_layout.addWidget(button)
        properties_layout.addStretch(1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, root)
        self.splitter.setObjectName("workspaceSplitter")
        self.splitter.addWidget(self.view)
        self.splitter.addWidget(self.properties)
        self.splitter.setStretchFactor(0, 7)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes([840, 360])
        toolbar_scroll = QScrollArea(root)
        toolbar_scroll.setWidget(toolbar)
        toolbar_scroll.setWidgetResizable(False)
        toolbar_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        toolbar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        toolbar_scroll.setFixedHeight(toolbar.sizeHint().height() + 8)
        root_layout.addWidget(toolbar_scroll)
        root_layout.addWidget(self.splitter, 1)
        self.setCentralWidget(root)
        self.reference_item: QGraphicsPixmapItem | None = None
        self.current_preset: artwork.ArtworkPreset | None = None
        self._selecting_axis: str | None = None
        self._first_point: tuple[float, float] | None = None
        self._endpoints: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}
        self._measurement_items = []
        self._geometry: tuple[ArtworkElement, ...] = ()
        self._geometry_items = []
        self._drawing_kind: str | None = None
        self._drawing_points: list[tuple[float, float]] = []
        self._draft_items = []
        self._draft_cursor: QPointF | None = None
        self.undo_stack = QUndoStack(self)
        self.view.point_selected.connect(self._select_point)
        self.view.cursor_moved.connect(self._preview_cursor)
        self.view.drag_finished = self._commit_drag
        self.view.selection_active = lambda: self._selecting_axis is not None or self._drawing_kind is not None
        self.view.drawing_cancelled.connect(self.cancel_drawing)
        self.view.selection_deleted.connect(self.delete_selection)
        self.view.polygon_finished.connect(self.finish_polygon)
        self.draw_rect_button.clicked.connect(lambda: self.start_drawing("rect"))
        self.draw_circle_button.clicked.connect(lambda: self.start_drawing("circle"))
        self.draw_poly_button.clicked.connect(lambda: self.start_drawing("poly"))
        self.finish_poly_button.clicked.connect(self.finish_polygon)
        self.cancel_draw_button.clicked.connect(self.cancel_drawing)
        self.delete_shape_button.clicked.connect(self.delete_selection)
        self.undo_button.clicked.connect(self.undo_stack.undo)
        self.redo_button.clicked.connect(self.undo_stack.redo)
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self.undo_stack.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, activated=self.undo_stack.redo)
        self.select_width_button.clicked.connect(lambda: self._start_selection("horizontal"))
        self.select_height_button.clicked.connect(lambda: self._start_selection("vertical"))
        self.open_button.clicked.connect(self.open_reference)
        self.preset_selector.currentTextChanged.connect(self.load_selected_preset)
        self.duplicate_button.clicked.connect(self.duplicate_selected_preset)
        self.new_button.clicked.connect(self.new_preset)
        self.save_button.clicked.connect(self.save_selected_preset)
        self.delete_button.clicked.connect(self.delete_selected_preset)
        self.fit_button.clicked.connect(self.view.fit_artwork)
        self.pan_button.toggled.connect(self._set_pan_mode)
        self.zoom_in_button.clicked.connect(lambda: self.view.zoom(1.25))
        self.zoom_out_button.clicked.connect(lambda: self.view.zoom(0.8))
        self.reference_toggle.toggled.connect(self._set_visible)
        self.opacity.valueChanged.connect(self._set_opacity)
        self.statusBar().showMessage("Ready · import an image as the reference layer")
        self.refresh_presets()
        if sample_path is not None:
            self.load_reference(sample_path)

    def refresh_presets(self) -> None:
        self.preset_selector.blockSignals(True)
        self.preset_selector.clear()
        self.preset_selector.addItems(artwork.list_presets(self.preset_root))
        self.preset_selector.blockSignals(False)
        if self.preset_selector.count():
            self.load_selected_preset(self.preset_selector.currentText())
        else:
            self.current_preset = None
            self._clear_measurements()
            self._set_geometry(())
            self.undo_stack.clear()
            if self.reference_item is not None:
                self.scene.removeItem(self.reference_item)
                self.reference_item = None
            self.scene.setSceneRect(QRectF(0, 0, 1000, 700))
            self.preset_name.setText("—")
            self.preset_width.clear()
            self.preset_height.clear()

    def load_selected_preset(self, name: str) -> None:
        if not name:
            return
        try:
            preset = artwork.load_preset(name, self.preset_root)
        except (OSError, ValueError) as exc:
            self.statusBar().showMessage(f"Could not load preset: {exc}")
            return
        problem = preset.source_problem()
        if problem:
            self.statusBar().showMessage(problem)
            return
        if not self.load_reference(Path(preset.source_path)):
            return
        self.current_preset = preset
        self._restore_endpoints(preset)
        self._set_geometry(preset.geometry)
        self.undo_stack.clear()
        self.preset_name.setText(preset.name)
        self.preset_width.setText(preset.horizontal.text if preset.horizontal else "")
        self.preset_height.setText(preset.vertical.text if preset.vertical else "")
        self.statusBar().showMessage(f"Loaded schema-1 preset: {preset.name}")

    def duplicate_selected_preset(self) -> None:
        source_name = self.preset_selector.currentText()
        if not source_name:
            return
        new_name, accepted = QInputDialog.getText(self, "Duplicate Preset", "New preset name:")
        if not accepted:
            return
        new_name = new_name.strip()
        if not new_name:
            QMessageBox.warning(self, "Invalid preset name", "Enter a preset name.")
            return
        if new_name in artwork.list_presets(self.preset_root):
            QMessageBox.warning(self, "Preset already exists", "Choose a name that does not already exist.")
            return
        try:
            artwork.duplicate_preset(source_name, new_name, self.preset_root)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not duplicate preset", str(exc))
            return
        self.refresh_presets()
        self.preset_selector.setCurrentText(new_name)
        self.statusBar().showMessage(f"Duplicated preset: {new_name}")

    def new_preset(self) -> None:
        name, accepted = QInputDialog.getText(self, "New Preset", "Preset name:")
        if not accepted:
            return
        name = name.strip()
        if not name:
            QMessageBox.warning(self, "Invalid preset name", "Enter a preset name.")
            return
        if name.casefold() in {item.casefold() for item in artwork.list_presets(self.preset_root)}:
            QMessageBox.warning(self, "Preset already exists", "Choose a name that does not already exist.")
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Choose reference artwork", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif)")
        if not filename:
            return
        path = Path(filename)
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            QMessageBox.warning(self, "Invalid reference", "Could not load the selected image.")
            return
        try:
            fingerprint = artwork.validate_source(path, pixmap.width(), pixmap.height())
            preset = artwork.ArtworkPreset(
                name=name, source_path=str(path.resolve()), fingerprint=fingerprint,
                image_size=(pixmap.width(), pixmap.height()), not_to_scale=True)
            artwork.save_preset(preset, self.preset_root)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not create preset", str(exc))
            return
        self.refresh_presets()
        self.preset_selector.setCurrentText(name)
        self.statusBar().showMessage(f"Created preset: {name}")

    def save_selected_preset(self) -> None:
        name = self.preset_selector.currentText()
        if not name or self.current_preset is None:
            self.statusBar().showMessage("Load a preset before saving.")
            return
        def edited_dimension(text: str, saved: artwork.Dimension | None, axis: str) -> artwork.Dimension | None:
            text = text.strip()
            if not text:
                return None
            artwork.parse_measurement(text)
            endpoints = self._endpoints.get("horizontal" if axis == "Width" else "vertical")
            if endpoints is not None:
                span = math.dist(*endpoints)
            elif saved is not None:
                span = saved.span_px
            else:
                raise ValueError(f"{axis} needs a measured pixel span before its dimension can be saved.")
            dimension = artwork.Dimension(text, span, confirmed=True)
            dimension.validate()
            return dimension

        try:
            preset = artwork.replace(
                self.current_preset, name=name,
                horizontal=edited_dimension(self.preset_width.text(), self.current_preset.horizontal, "Width"),
                vertical=edited_dimension(self.preset_height.text(), self.current_preset.vertical, "Height"),
                horizontal_points=self._endpoints.get("horizontal"),
                vertical_points=self._endpoints.get("vertical"),
                geometry=self._geometry,
            )
            preset.validate()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid measurement", str(exc))
            return
        if (preset.horizontal != self.current_preset.horizontal or
                preset.vertical != self.current_preset.vertical):
            if QMessageBox.question(
                self, "Confirm measurements", "Confirm the entered dimensions and selected pixel spans?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
        if QMessageBox.question(
            self, "Overwrite preset", f"Overwrite the existing preset '{name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            artwork.save_preset(preset, self.preset_root)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not save preset", str(exc))
            return
        self.current_preset = preset
        self.refresh_presets()
        self.preset_selector.setCurrentText(name)
        self.statusBar().showMessage(f"Saved preset: {name}")

    def delete_selected_preset(self) -> None:
        name = self.preset_selector.currentText()
        if not name:
            self.statusBar().showMessage("Select a preset to delete.")
            return
        if QMessageBox.question(
            self, "Delete preset", f"Delete preset '{name}'? The reference image file will be kept.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            artwork.delete_preset(name, self.preset_root)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not delete preset", str(exc))
            return
        self.current_preset = None
        self._clear_measurements()
        self._set_geometry(())
        self.undo_stack.clear()
        if self.reference_item is not None:
            self.scene.removeItem(self.reference_item)
            self.reference_item = None
        self.scene.setSceneRect(QRectF(0, 0, 1000, 700))
        self.preset_name.setText("—")
        self.preset_width.clear()
        self.preset_height.clear()
        self.refresh_presets()
        self.statusBar().showMessage(f"Deleted preset: {name}")

    def _set_visible(self, visible: bool) -> None:
        if self.reference_item is not None:
            self.reference_item.setVisible(visible)

    def _clear_measurements(self) -> None:
        self._selecting_axis = None
        self._first_point = None
        self._endpoints.clear()
        for item in self._measurement_items:
            self.scene.removeItem(item)
        self._measurement_items.clear()
        self.select_width_button.setText("Select Width")
        self.select_height_button.setText("Select Height")

    def _draw_measurements(self) -> None:
        for item in self._measurement_items:
            self.scene.removeItem(item)
        self._measurement_items.clear()
        for axis, (start, end) in self._endpoints.items():
            pen = QPen(QColor("#d32f2f" if axis == "horizontal" else "#1565c0"), 2)
            line = self.scene.addLine(*start, *end, pen)
            line.setZValue(10)
            self._measurement_items.append(line)
            for x, y in (start, end):
                marker = self.scene.addEllipse(x - 4, y - 4, 8, 8, pen)
                marker.setZValue(11)
                self._measurement_items.append(marker)

    def _start_selection(self, axis: str) -> None:
        if self.reference_item is None:
            self.statusBar().showMessage("Load a reference image before selecting measurements.")
            return
        if self._drawing_kind is not None:
            self.cancel_drawing()
        self.pan_button.setChecked(False)
        if self._selecting_axis == axis:
            self._selecting_axis = None
            self._first_point = None
        else:
            self._selecting_axis = axis
            self._first_point = None
        self.select_width_button.setText("Cancel Width" if self._selecting_axis == "horizontal" else "Select Width")
        self.select_height_button.setText("Cancel Height" if self._selecting_axis == "vertical" else "Select Height")
        self._update_interaction()

    def _set_pan_mode(self, active: bool) -> None:
        if active:
            self.cancel_drawing()
        self._update_interaction()

    def _update_interaction(self) -> None:
        selecting = self._selecting_axis is not None or self._drawing_kind is not None
        panning = self.pan_button.isChecked() and not selecting
        self.view.setInteractive(not panning)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag if panning else QGraphicsView.DragMode.NoDrag)
        cursor = (Qt.CursorShape.CrossCursor if selecting else
                  Qt.CursorShape.OpenHandCursor if panning else Qt.CursorShape.ArrowCursor)
        self.view.viewport().setCursor(cursor)

    def _select_point(self, point: QPointF) -> None:
        if self._drawing_kind is not None:
            self._draw_point(point)
            return
        axis = self._selecting_axis
        if axis is None or self.reference_item is None:
            return
        rect = self.reference_item.boundingRect()
        if not rect.contains(point):
            self.statusBar().showMessage("Select a point on the reference image.")
            return
        selected = (point.x(), point.y())
        if self._first_point is None:
            self._first_point = selected
            self.statusBar().showMessage("Select the second endpoint, or cancel selection.")
            return
        if math.dist(self._first_point, selected) <= 0:
            self.statusBar().showMessage("Select two distinct endpoints.")
            return
        self._endpoints[axis] = (self._first_point, selected)
        self._draw_measurements()
        self._start_selection(axis)
        self.statusBar().showMessage(f"Selected {axis} span: {math.dist(*self._endpoints[axis]):.1f} px")

    def start_drawing(self, kind: str) -> None:
        if self.reference_item is None:
            self.statusBar().showMessage("Load a reference image before drawing.")
            return
        self._selecting_axis = None
        self._first_point = None
        self.select_width_button.setText("Select Width")
        self.select_height_button.setText("Select Height")
        self._drawing_kind = kind
        self._drawing_points.clear()
        self.pan_button.setChecked(False)
        self._draft_cursor = None
        self._render_draft()
        self._update_interaction()
        self.statusBar().showMessage("Click two points for rectangle/circle; for polygon click vertices then press C or Enter. Escape cancels.")

    def cancel_drawing(self) -> None:
        self._drawing_kind = None
        self._drawing_points.clear()
        self._draft_cursor = None
        self._render_draft()
        self._selecting_axis = None
        self._first_point = None
        self.select_width_button.setText("Select Width")
        self.select_height_button.setText("Select Height")
        self._update_interaction()

    def _preview_cursor(self, point: QPointF) -> None:
        if self._drawing_kind is not None and self._drawing_points:
            self._draft_cursor = point
            self._render_draft()

    def _render_draft(self) -> None:
        for item in self._draft_items:
            self.scene.removeItem(item)
        self._draft_items.clear()
        if not self._drawing_points:
            return
        pen = QPen(QColor("#e65100"), 2, Qt.PenStyle.DashLine)
        points = self._drawing_points
        for x, y in points:
            marker = self.scene.addEllipse(x - 4, y - 4, 8, 8, pen)
            marker.setZValue(20)
            marker.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._draft_items.append(marker)
        segments = list(zip(points, points[1:]))
        if self._drawing_kind == "poly" and len(points) >= 3:
            segments.append((points[-1], points[0]))
        if self._draft_cursor is not None:
            segments.append((points[-1], (self._draft_cursor.x(), self._draft_cursor.y())))
        for start, end in segments:
            line = self.scene.addLine(*start, *end, pen)
            line.setZValue(19)
            line.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._draft_items.append(line)

    def _draw_point(self, point: QPointF) -> None:
        if self.reference_item is None or not self.reference_item.boundingRect().contains(point):
            return
        selected = (point.x(), point.y())
        if self._drawing_points and math.dist(self._drawing_points[-1], selected) < 2:
            return
        self._drawing_points.append(selected)
        self._draft_cursor = None
        self._render_draft()
        if self._drawing_kind != "poly" and len(self._drawing_points) == 2:
            self._finish_shape()

    def finish_polygon(self) -> None:
        if self._drawing_kind == "poly":
            if len(self._drawing_points) < 3:
                self.statusBar().showMessage("Polygon needs at least three vertices.")
            else:
                self._finish_shape()

    def _finish_shape(self) -> None:
        kind = self._drawing_kind
        if kind is None:
            return
        key = f"Shape {max((int(item.key.split()[-1]) for item in self._geometry
                            if item.key.startswith('Shape ') and item.key.split()[-1].isdigit()), default=0) + 1}"
        shape = ArtworkElement(key, kind, tuple(self._drawing_points))
        try:
            shape.validate()
            after = self._geometry + (shape,)
            artwork.validate_elements(after)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc))
            self.cancel_drawing()
            return
        self.undo_stack.push(GeometryChange(self, self._geometry, after, f"Add {kind}"))
        self.cancel_drawing()

    def _set_geometry(self, geometry: tuple[ArtworkElement, ...]) -> None:
        for item in self._geometry_items:
            self.scene.removeItem(item)
        self._geometry_items.clear()
        self._geometry = geometry
        pen = QPen(QColor("#008577"), 2)
        for shape in geometry:
            points = shape.points_px
            if shape.kind == "rect":
                a, b = points
                item = self.scene.addRect(QRectF(QPointF(*a), QPointF(*b)).normalized(), pen)
                rect = item.rect()
                vertices = ((rect.left(), rect.top()), (rect.right(), rect.top()),
                            (rect.right(), rect.bottom()), (rect.left(), rect.bottom()))
            elif shape.kind == "circle":
                center, edge = points
                radius = math.dist(center, edge)
                item = self.scene.addEllipse(center[0] - radius, center[1] - radius,
                                             2 * radius, 2 * radius, pen)
                vertices = points
            else:
                item = self.scene.addPolygon(QPolygonF([QPointF(*point) for point in points]), pen)
                vertices = points
            item.setData(0, shape.key)
            item.setBrush(QColor(0, 133, 119, 18))
            item.setFlag(item.GraphicsItemFlag.ItemIsSelectable, True)
            item.setFlag(item.GraphicsItemFlag.ItemIsMovable, True)
            item.setZValue(2)
            self._geometry_items.append(item)
            for index, (x, y) in enumerate(vertices):
                GeometryHandle(shape.key, index, x, y, item)

    def _commit_drag(self, item, original: QPointF) -> None:
        if self._drawing_kind is not None or self._selecting_axis is not None or self.pan_button.isChecked():
            return
        if isinstance(item, GeometryHandle):
            key = item.key
            selected = next((shape for shape in self._geometry if shape.key == key), None)
            if selected is None:
                return
            moved = item.scenePos()
            if math.dist((original.x(), original.y()), (moved.x(), moved.y())) < 0.01:
                return
            point = (moved.x(), moved.y())
            if selected.kind == "rect":
                parent = item.parentItem()
                rect = parent.rect()
                corners = ((rect.left(), rect.top()), (rect.right(), rect.top()),
                           (rect.right(), rect.bottom()), (rect.left(), rect.bottom()))
                opposite = corners[(item.index + 2) % 4]
                points = (point, opposite)
            else:
                points = list(selected.points_px)
                points[item.index] = point
                points = tuple(points)
            replacement = artwork.replace(selected, points_px=tuple(points))
        else:
            key = item.data(0)
            selected = next((shape for shape in self._geometry if shape.key == key), None)
            if selected is None:
                return
            offset = item.pos()
            if math.dist((0, 0), (offset.x(), offset.y())) < 0.01:
                return
            replacement = artwork.replace(selected, points_px=tuple(
                (x + offset.x(), y + offset.y()) for x, y in selected.points_px))
        try:
            replacement.validate()
            if self.reference_item is not None:
                bounds = self.reference_item.boundingRect()
                if any(not bounds.contains(QPointF(*point)) for point in replacement.points_px):
                    raise ValueError("Edited vertices must stay on the reference image.")
        except ValueError as exc:
            self.statusBar().showMessage(str(exc))
            self._set_geometry(self._geometry)
            return
        after = tuple(replacement if shape.key == key else shape for shape in self._geometry)
        self.undo_stack.push(GeometryChange(self, self._geometry, after, "Edit shape"))

    def delete_selection(self) -> None:
        keys = {item.data(0) for item in self.scene.selectedItems() if item.data(0)}
        if keys:
            after = tuple(item for item in self._geometry if item.key not in keys)
            self.undo_stack.push(GeometryChange(self, self._geometry, after, "Delete shape"))

    def _restore_endpoints(self, preset: artwork.ArtworkPreset) -> None:
        self._clear_measurements()
        if preset.horizontal_points is not None:
            self._endpoints["horizontal"] = preset.horizontal_points
        if preset.vertical_points is not None:
            self._endpoints["vertical"] = preset.vertical_points
        self._draw_measurements()

    def _set_opacity(self, value: int) -> None:
        snapped = max(0, min(100, ((value + 2) // 5) * 5))
        if value != snapped:
            self.opacity.setValue(snapped)
            return
        self.opacity_label.setText(f"{snapped}%")
        if self.reference_item is not None:
            self.reference_item.setOpacity(snapped / 100)

    def load_reference(self, path: Path) -> bool:
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            self.statusBar().showMessage(f"Could not load reference: {path}")
            return False
        self._clear_measurements()
        self.cancel_drawing()
        self._set_geometry(())
        self.undo_stack.clear()
        if self.reference_item is not None:
            self.scene.removeItem(self.reference_item)
        self.reference_item = self.scene.addPixmap(pixmap)
        self.reference_item.setZValue(-10)
        self.reference_item.setVisible(self.reference_toggle.isChecked())
        self.reference_item.setOpacity(self.opacity.value() / 100)
        self.scene.setSceneRect(QRectF(pixmap.rect()))
        self.statusBar().showMessage(f"Reference loaded · {path.name} · {pixmap.width()} × {pixmap.height()} px")
        self.view.fit_artwork()
        return True

    def open_reference(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open reference artwork", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif)")
        if filename:
            self.load_reference(Path(filename))


def make_neutral_sample(path: Path) -> None:
    image = QImage(1000, 700, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#59636e"), 4))
    painter.setBrush(QColor("#f2f4f6"))
    painter.drawRect(140, 80, 720, 540)
    painter.setPen(QPen(QColor("#75818d"), 3))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(330, 180, 340, 340))
    painter.drawRect(QRectF(390, 240, 220, 220))
    painter.end()
    image.save(str(path), "PNG")


def main() -> int:
    app = QApplication(sys.argv)
    window = EditorWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
