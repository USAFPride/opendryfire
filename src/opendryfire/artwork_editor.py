"""Reusable artwork editor widget for the Target Library and standalone harness."""

from __future__ import annotations

import math
import uuid
from dataclasses import replace
from pathlib import Path

from . import artwork

from PySide6.QtCore import Qt, QRectF, Signal, QPointF, QSignalBlocker, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QPolygonF, QShortcut, QKeySequence, QUndoCommand, QUndoStack, QPainterPath, QTransform
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGraphicsPixmapItem, QGraphicsScene,
    QInputDialog, QMessageBox,
    QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider,
    QSplitter, QVBoxLayout, QWidget, QScrollArea, QGraphicsPathItem,
    QFormLayout, QGroupBox, QGridLayout, QGraphicsSimpleTextItem,
    QTreeWidget, QTreeWidgetItem, QAbstractItemView, QMenu,
)
from .artwork_geometry import ArtworkElement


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


class GeometryHandle(QGraphicsPathItem):
    def __init__(self, key: str, index: int, x: float, y: float, parent, kind: str):
        super().__init__(parent)
        self.key = key
        self.index = index
        path = QPainterPath()
        if index == -1:
            path.moveTo(0, -7)
            path.lineTo(7, 0)
            path.lineTo(0, 7)
            path.lineTo(-7, 0)
            path.closeSubpath()
        elif kind == "poly":
            path.addEllipse(QPointF(0, 0), 5, 5)
        else:
            path.addRect(-5, -5, 10, 10)
        self.setPath(path)
        self.setPos(x, y)
        owner_colors = ("#136fbb", "#7a39a8", "#b54b24", "#267754")
        owner_color = QColor(owner_colors[sum(key.encode("utf-8")) % len(owner_colors)])
        self.setBrush(QColor(0, 0, 0, 0))
        self.setPen(QPen(QColor(255, 60, 0, 230), 2))
        self.setFlag(self.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(self.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setCursor(Qt.CursorShape.CrossCursor if index == -1 else
                       Qt.CursorShape.SizeVerCursor if kind == "poly" else
                       Qt.CursorShape.SizeFDiagCursor)
        self.setZValue(4)

    def mousePressEvent(self, event) -> None:
        self.parentItem().setSelected(True)
        self.parentItem().setFlag(self.GraphicsItemFlag.ItemIsMovable, False)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        self.parentItem().setFlag(self.GraphicsItemFlag.ItemIsMovable, True)


class ArtworkEditor(QWidget):
    presets_changed = Signal(str, str)
    def __init__(self, sample_path: Path | None = None, preset_root: Path | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.preset_root = preset_root
        root = self
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(6)
        toolbar = QWidget(root)
        toolbar.setObjectName("topToolbar")
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(4, 1, 4, 1)
        self.open_button = QPushButton("Open reference…", toolbar)
        self.preset_selector = QComboBox(toolbar)
        self.preset_selector.setObjectName("presetSelector")
        self.duplicate_button = QPushButton("Duplicate Preset", toolbar)
        self.new_button = QPushButton("New", toolbar)
        self.save_button = QPushButton("Save", toolbar)
        self.delete_button = QPushButton("Delete", toolbar)
        self.fit_button = QPushButton("Fit", toolbar)
        self.toolbar_group_button = QPushButton("Group", toolbar)
        self.toolbar_ungroup_button = QPushButton("Ungroup", toolbar)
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
                       self.duplicate_button, self.toolbar_group_button, self.toolbar_ungroup_button,
                       self.open_button, self.fit_button, self.pan_button, self.zoom_out_button,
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
        self.scale_mode = QComboBox(self.properties)
        self.scale_mode.setObjectName("artworkScaleMode")
        self.scale_mode.addItem("Uniform X/Y scale", "uniform")
        self.scale_mode.addItem("Independent X/Y scales", "independent")
        self.scale_report = QLabel("Measure width and height to calculate X/Y scale.", self.properties)
        self.scale_report.setObjectName("artworkScaleReport")
        self.scale_report.setWordWrap(True)
        properties_layout.addWidget(QLabel("Artwork scale", self.properties))
        properties_layout.addWidget(self.scale_mode)
        properties_layout.addWidget(self.scale_report)
        self.feature_list = QComboBox(self.properties)
        self.feature_name = QLineEdit(self.properties)
        self.feature_name.setPlaceholderText("Feature name")
        self.feature_geometry = QComboBox(self.properties)
        self.feature_axis = QComboBox(self.properties)
        self.feature_axis.addItem("Width", "horizontal")
        self.feature_axis.addItem("Height", "vertical")
        self.feature_dimension = QLineEdit(self.properties)
        self.feature_dimension.setPlaceholderText("Known feature size, e.g. 6 in")
        self.feature_select_button = QPushButton("Select feature endpoints", self.properties)
        self.feature_remove_button = QPushButton("Remove feature check", self.properties)
        self.feature_report = QLabel("Feature checks are optional.", self.properties)
        self.feature_report.setWordWrap(True)
        for widget in (QLabel("Optional feature check", self.properties), self.feature_list,
                       self.feature_name, self.feature_geometry, self.feature_axis,
                       self.feature_dimension, self.feature_select_button,
                       self.feature_remove_button, self.feature_report):
            properties_layout.addWidget(widget)
        self._feature_endpoints = None
        self.draw_rect_button = QPushButton("Rectangle", self.properties)
        self.draw_circle_button = QPushButton("Circle", self.properties)
        self.draw_poly_button = QPushButton("Polygon", self.properties)
        self.finish_poly_button = QPushButton("Finish Polygon", self.properties)
        self.cancel_draw_button = QPushButton("Cancel Drawing", self.properties)
        self.redraw_button = QPushButton("Redraw", self.properties)
        self.add_vertex_button = QPushButton("Add vertex", self.properties)
        self.delete_shape_button = QPushButton("Delete Selection", self.properties)
        self.undo_button = QPushButton("Undo", self.properties)
        self.redo_button = QPushButton("Redo", self.properties)
        drawing_actions = QGridLayout()
        for index, button in enumerate((self.draw_rect_button, self.draw_circle_button,
                                        self.draw_poly_button, self.finish_poly_button,
                                        self.cancel_draw_button, self.redraw_button, self.add_vertex_button, self.delete_shape_button,
                                        self.undo_button, self.redo_button)):
            drawing_actions.addWidget(button, index // 2, index % 2)
        properties_layout.addLayout(drawing_actions)
        properties_layout.addWidget(QLabel("Objects / Layers", self.properties))
        self.objects_tree = QTreeWidget(self.properties)
        self.objects_tree.setObjectName("objectsLayers")
        self.objects_tree.setColumnCount(4)
        self.objects_tree.setHeaderLabels(["Object", "Shape", "Show", "Lock"])
        self.objects_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.objects_tree.setFixedHeight(138)
        self.objects_tree.setColumnWidth(0, 145)
        self.objects_tree.setColumnWidth(1, 55)
        self.objects_tree.setColumnWidth(2, 45)
        self.objects_tree.setColumnWidth(3, 45)
        self.objects_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        properties_layout.addWidget(self.objects_tree)
        self.show_area_labels = QCheckBox("Show area names and points", self.properties)
        properties_layout.addWidget(self.show_area_labels)
        self.object_panel = QGroupBox("Selected object", self.properties)
        object_layout = QVBoxLayout(self.object_panel)
        self.object_summary = QLabel("No object selected", self.object_panel)
        object_layout.addWidget(self.object_summary)
        form = QFormLayout()
        self.object_id = QLineEdit(self.object_panel)
        self.object_id.setReadOnly(True)
        self.area_name = QLineEdit(self.object_panel)
        self.arcade_points = QLineEdit(self.object_panel)
        self.object_x = QLineEdit(self.object_panel)
        self.object_y = QLineEdit(self.object_panel)
        self.object_width = QLineEdit(self.object_panel)
        self.object_height = QLineEdit(self.object_panel)
        self.object_width_label = QLabel("Width px", self.object_panel)
        self.object_height_label = QLabel("Height px", self.object_panel)
        self.object_dimension_unit = QComboBox(self.object_panel)
        self.object_dimension_unit.addItem("px", "px")
        self.object_dimension_unit.addItem("in", "in")
        self.object_dimension_unit.addItem("mm", "mm")
        self.object_rotation = QLineEdit(self.object_panel)
        for label, field in (("Area ID", self.object_id), ("Area name", self.area_name),
                             ("Points", self.arcade_points),
                             ("X px", self.object_x), ("Y px", self.object_y),
                             (self.object_width_label, self.object_width),
                             (self.object_height_label, self.object_height),
                             ("Rotation °", self.object_rotation)):
            form.addRow(label, field)
        object_layout.addLayout(form)
        object_layout.addWidget(self.object_dimension_unit)
        self.object_dimension_unit.currentIndexChanged.connect(self._on_dimension_unit_changed)
        self.resize_physical_button = QPushButton("Resize preview using dimensions", self.object_panel)
        object_layout.addWidget(self.resize_physical_button)
        self.resize_physical_button.clicked.connect(self.resize_selected_physical)
        self.position_reference = QComboBox(self.object_panel)
        self.position_moving = QComboBox(self.object_panel)
        self.center_dx = QLineEdit(self.object_panel)
        self.center_dy = QLineEdit(self.object_panel)
        self.center_dx_label = QLabel("Center offset X px", self.object_panel)
        self.center_dy_label = QLabel("Center offset Y px", self.object_panel)
        self._offset_display_unit = "px"
        self.center_distances = QLabel("Center distances unavailable.", self.object_panel)
        self.position_apply_button = QPushButton("Apply position preview", self.object_panel)
        for widget in (QLabel("Reference geometry", self.object_panel), self.position_reference,
                       QLabel("Geometry to reposition", self.object_panel), self.position_moving,
                       self.center_dx_label, self.center_dx,
                       self.center_dy_label, self.center_dy,
                       self.center_distances, self.position_apply_button):
            object_layout.addWidget(widget)
        self.position_reference.currentIndexChanged.connect(self._update_center_distances)
        self.position_moving.currentIndexChanged.connect(self._update_center_distances)
        self.center_dx.textChanged.connect(self._update_center_distances)
        self.center_dy.textChanged.connect(self._update_center_distances)
        self.position_apply_button.clicked.connect(self.apply_relative_position)
        self.cutout_check = QCheckBox("Interior cutout", self.object_panel)
        object_layout.addWidget(self.cutout_check)
        self.apply_object_button = QPushButton("Apply Object Properties", self.object_panel)
        object_layout.addWidget(self.apply_object_button)
        actions = QGridLayout()
        self.duplicate_object_button = QPushButton("Duplicate Object", self.object_panel)
        self.group_button = QPushButton("Group", self.object_panel)
        self.ungroup_button = QPushButton("Ungroup", self.object_panel)
        self.compound_button = QPushButton("Make Cutout", self.object_panel)
        self.cutout_hint = QLabel("Select base, then Ctrl+select interior; Make Cutout.", self.object_panel)
        self.cutout_hint.setWordWrap(True)
        object_layout.addWidget(self.cutout_hint)
        for index, button in enumerate((self.duplicate_object_button, self.group_button,
                                        self.ungroup_button, self.compound_button)):
            actions.addWidget(button, index // 2, index % 2)
        object_layout.addLayout(actions)
        properties_layout.addWidget(self.object_panel)
        properties_layout.addStretch(1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, root)
        self.splitter.setObjectName("workspaceSplitter")
        self.splitter.addWidget(self.view)
        self.properties_scroll = QScrollArea(root)
        self.properties_scroll.setWidget(self.properties)
        self.properties_scroll.setWidgetResizable(True)
        self.properties_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.properties_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.splitter.addWidget(self.properties_scroll)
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
        self.status_label = QLabel(self)
        self.status_label.setObjectName("artworkEditorStatus")
        root_layout.addWidget(self.status_label)
        self.reference_item: QGraphicsPixmapItem | None = None
        self.current_preset: artwork.ArtworkPreset | None = None
        self._selecting_axis: str | None = None
        self._first_point: tuple[float, float] | None = None
        self._endpoints: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}
        self._measurement_items = []
        self._geometry: tuple[ArtworkElement, ...] = ()
        self._geometry_items = []
        self._tree_items: dict[str, QTreeWidgetItem] = {}
        self._tree_selection_keys: set[str] = set()
        self._rebuilding_geometry = False
        self._selecting_from_tree = False
        self._selection_anchor: str | None = None
        self._drawing_kind: str | None = None
        self._drawing_points: list[tuple[float, float]] = []
        self._draft_items = []
        self._draft_cursor: QPointF | None = None
        self.undo_stack = QUndoStack(self)
        self.scene.selectionChanged.connect(self._update_object_context)
        self.objects_tree.itemSelectionChanged.connect(self._select_from_tree)
        self.objects_tree.itemChanged.connect(self._tree_item_changed)
        self.objects_tree.customContextMenuRequested.connect(self._show_tree_menu)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._show_canvas_menu)
        self.show_area_labels.toggled.connect(lambda _: self._set_geometry(self._geometry))
        self.apply_object_button.clicked.connect(self.apply_object_properties)
        self.duplicate_object_button.clicked.connect(self.duplicate_selected_objects)
        self.group_button.clicked.connect(self.group_selected_objects)
        self.ungroup_button.clicked.connect(self.ungroup_selected_objects)
        self.toolbar_group_button.clicked.connect(self.group_selected_objects)
        self.toolbar_ungroup_button.clicked.connect(self.ungroup_selected_objects)
        self.compound_button.clicked.connect(self.make_cutout)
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
        self.redraw_button.clicked.connect(self.redraw_selected)
        self.add_vertex_button.clicked.connect(self.add_vertex)
        self.delete_shape_button.clicked.connect(self.delete_selection)
        self.undo_button.clicked.connect(self.undo_stack.undo)
        self.redo_button.clicked.connect(self.undo_stack.redo)
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self.undo_stack.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, activated=self.undo_stack.redo)
        self.select_width_button.clicked.connect(lambda: self._start_selection("horizontal"))
        self.select_height_button.clicked.connect(lambda: self._start_selection("vertical"))
        self.scale_mode.currentIndexChanged.connect(self._update_scale_report)
        self.preset_width.textChanged.connect(self._update_scale_report)
        self.preset_height.textChanged.connect(self._update_scale_report)
        self.feature_select_button.clicked.connect(self._start_feature_selection)
        self.feature_list.currentIndexChanged.connect(self._load_feature_check)
        self.feature_remove_button.clicked.connect(self._remove_feature_check)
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
        self._show_status("Ready · import an image as the reference layer")
        self.refresh_presets()
        if sample_path is not None:
            self.load_reference(sample_path)

    def _show_status(self, message: str) -> None:
        self.status_label.setText(message)

    def refresh_presets(self, selected: str | None = None) -> None:
        choice = selected if selected is not None else self.preset_selector.currentText()
        self.preset_selector.blockSignals(True)
        self.preset_selector.clear()
        artwork.seed_uspsa_preset(self.preset_root)
        artwork.seed_idpa_preset(self.preset_root)
        self.preset_selector.addItems(artwork.list_presets(self.preset_root))
        index = self.preset_selector.findText(choice)
        if index >= 0:
            self.preset_selector.setCurrentIndex(index)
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
            self._show_status(f"Could not load preset: {exc}")
            return
        problem = preset.source_problem()
        if problem:
            self._show_status(problem)
            return
        if not self.load_reference(Path(preset.source_path)):
            return
        self.current_preset = preset
        if self.object_dimension_unit.currentData() != "px" and not self._valid_offset_scales():
            self.center_dx.clear()
            self.center_dy.clear()
            self._show_status("Confirmed width and height measurements are required for physical center offsets; pixel positioning remains available.")
        self._restore_endpoints(preset)
        self._set_geometry(preset.geometry)
        self.undo_stack.clear()
        self.preset_name.setText(preset.name)
        self.preset_width.setText(preset.horizontal.text if preset.horizontal else "")
        self.preset_height.setText(preset.vertical.text if preset.vertical else "")
        self.scale_mode.setCurrentIndex(max(0, self.scale_mode.findData(preset.scale_mode)))
        self._refresh_feature_controls(preset)
        self._update_scale_report()
        self._show_status(f"Loaded schema-{preset.version} preset: {preset.name}")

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
        if new_name.casefold() in {item.casefold() for item in artwork.list_presets(self.preset_root)}:
            QMessageBox.warning(self, "Preset already exists", "Choose a name that does not already exist.")
            return
        try:
            artwork.duplicate_preset(source_name, new_name, self.preset_root)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not duplicate preset", str(exc))
            return
        self.refresh_presets(new_name)
        self._show_status(f"Duplicated preset: {new_name}")
        self.presets_changed.emit("duplicated", new_name)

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
        self.refresh_presets(name)
        self._show_status(f"Created preset: {name}")
        self.presets_changed.emit("created", name)

    def save_selected_preset(self) -> None:
        name = self.preset_selector.currentText()
        if not name or self.current_preset is None:
            self._show_status("Load a preset before saving.")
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
                scale_mode=self.scale_mode.currentData(),
                feature_checks=self._edited_feature_checks(),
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
        reports = preset.feature_report()
        severe = [item for item in reports if item["difference_percent"] is not None
                  and item["difference_percent"] > 5]
        if severe and QMessageBox.question(
                self, "Acknowledge feature discrepancy",
                "One or more feature checks differ by more than 5%. Save this acknowledged approximation?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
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
        self.refresh_presets(name)
        self._show_status(f"Saved preset: {name}")
        self.presets_changed.emit("saved", name)

    def _refresh_feature_controls(self, preset=None) -> None:
        preset = preset or self.current_preset
        checks = () if preset is None else preset.feature_checks
        self.feature_list.blockSignals(True)
        self.feature_list.clear()
        for check in checks:
            self.feature_list.addItem(f"{check.area_name} ({check.axis})", check)
        self.feature_list.blockSignals(False)
        self.feature_geometry.clear()
        for shape in self._geometry:
            label = shape.area_name or shape.key
            if label and self.feature_geometry.findText(label) < 0:
                self.feature_geometry.addItem(label)
        self._feature_endpoints = None
        self._load_feature_check()
        self._update_feature_report()

    def _edited_feature_checks(self):
        checks = list(self.current_preset.feature_checks if self.current_preset else ())
        check = getattr(self, "_editing_feature", None)
        if check is not None:
            checks = [item for item in checks if item.area_name != check.area_name or item.axis != check.axis]
        if self._feature_endpoints is not None:
            checks.append(artwork.FeatureCheck(self.feature_geometry.currentText(),
                self.feature_axis.currentData(), self.feature_dimension.text().strip(),
                self._feature_endpoints, True))
        return tuple(checks)

    def _load_feature_check(self, *_args):
        check = self.feature_list.currentData()
        self._editing_feature = check
        if check is not None:
            self.feature_name.setText(check.area_name)
            self.feature_dimension.setText(check.text)
            self.feature_axis.setCurrentIndex(max(0, self.feature_axis.findData(check.axis)))
            self._feature_endpoints = check.endpoints
            index = self.feature_geometry.findText(check.area_name)
            if index >= 0:
                self.feature_geometry.setCurrentIndex(index)
        self._update_feature_report()

    def _start_feature_selection(self):
        name = self.feature_geometry.currentText()
        dimension = self.feature_dimension.text().strip()
        if not name or not dimension:
            self._show_status("Choose geometry and enter its known physical dimension first.")
            return
        artwork.parse_measurement(dimension)
        self._editing_feature = self.feature_list.currentData()
        self._start_selection("feature")
        self._show_status("Select two endpoints for the optional feature measurement.")

    def _remove_feature_check(self):
        check = self.feature_list.currentData()
        if check is None:
            return
        self.current_preset = artwork.replace(self.current_preset,
            feature_checks=tuple(item for item in self.current_preset.feature_checks if item != check))
        self._refresh_feature_controls()

    def _update_feature_report(self):
        if self.current_preset is None:
            self.feature_report.setText("Feature checks are optional.")
            return
        try:
            checks = self._edited_feature_checks()
            candidate = artwork.replace(self.current_preset, geometry=self._geometry,
                feature_checks=checks, scale_mode=self.scale_mode.currentData())
            parts = []
            for item in candidate.feature_report():
                if item["actual_mm"] is None:
                    parts.append(f"{item['area_name']}: geometry or scale unavailable")
                else:
                    diff = item["difference_percent"]
                    warning = " — warning" if diff > 2 else ""
                    if diff > 5:
                        warning = " — acknowledgement required to save"
                    parts.append(f"{item['area_name']}: expected {item['expected_mm']:.1f} mm; "
                        f"geometry {item['actual_mm']:.1f} mm; difference {diff:.2f}%{warning}")
            self.feature_report.setText("\n".join(parts) if parts else "Feature checks are optional.")
        except ValueError as exc:
            self.feature_report.setText(f"Feature check needs review: {exc}")

    def _update_scale_report(self, *_args) -> None:
        preset = self.current_preset
        if preset is None:
            self.scale_report.setText("Measure width and height to calculate X/Y scale.")
            return
        try:
            def scale(text, saved, axis):
                if not text.strip() or saved is None:
                    return None
                dimension = artwork.Dimension(text, math.dist(*self._endpoints[axis])
                    if axis in self._endpoints else saved.span_px, True)
                return dimension.millimetres / dimension.span_px
            xscale = scale(self.preset_width.text(), preset.horizontal, "horizontal")
            yscale = scale(self.preset_height.text(), preset.vertical, "vertical")
            if xscale is None or yscale is None:
                self.scale_report.setText("Measure width and height to calculate X/Y scale.")
                return
            difference = abs(xscale - yscale) / max(xscale, yscale) * 100
            if preset.not_to_scale:
                prefix = "Legacy not-to-scale preset; existing scale behavior is retained. "
            else:
                prefix = ""
            warning = (" Uniform mode is invalid above 2%; select independent scaling or correct measurements."
                       if difference > 2 and self.scale_mode.currentData() == "uniform" else "")
            self.scale_report.setText(
                f"{prefix}X {xscale:.4f} mm/px; Y {yscale:.4f} mm/px; "
                f"axis difference {difference:.2f}%.{warning}")
        except ValueError as exc:
            self.scale_report.setText(f"Check width/height measurements: {exc}")

    def delete_selected_preset(self) -> None:
        name = self.preset_selector.currentText()
        if not name:
            self._show_status("Select a preset to delete.")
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
        self._show_status(f"Deleted preset: {name}")
        self.presets_changed.emit("deleted", name)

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
            pen = QPen(QColor("#d32f2f" if axis == "horizontal" else "#1565c0"), 1)
            line = self.scene.addLine(*start, *end, pen)
            line.setZValue(10)
            self._measurement_items.append(line)
            for x, y in (start, end):
                marker = self.scene.addEllipse(x - 4, y - 4, 8, 8, pen)
                marker.setZValue(11)
                self._measurement_items.append(marker)

    def _start_selection(self, axis: str) -> None:
        if self.reference_item is None:
            self._show_status("Load a reference image before selecting measurements.")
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
            self._show_status("Select a point on the reference image.")
            return
        selected = (point.x(), point.y())
        if self._first_point is None:
            self._first_point = selected
            self._show_status("Select the second endpoint, or cancel selection.")
            return
        if math.dist(self._first_point, selected) <= 0:
            self._show_status("Select two distinct endpoints.")
            return
        if axis == "feature":
            self._feature_endpoints = (self._first_point, selected)
            self._selecting_axis = None
            self._first_point = None
            self.feature_name.setText(self.feature_geometry.currentText())
            self._update_feature_report()
            self._show_status(f"Selected feature span: {math.dist(*self._feature_endpoints):.1f} px")
            return
        self._endpoints[axis] = (self._first_point, selected)
        self._draw_measurements()
        self._start_selection(axis)
        self._show_status(f"Selected {axis} span: {math.dist(*self._endpoints[axis]):.1f} px")

    def start_drawing(self, kind: str) -> None:
        if self.reference_item is None:
            self._show_status("Load a reference image before drawing.")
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
        self._show_status("Click two points for rectangle/circle; for polygon click vertices then press C or Enter. Escape cancels.")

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
        pen = QPen(QColor("#e65100"), 1, Qt.PenStyle.DashLine)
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
                self._show_status("Polygon needs at least three vertices.")
            else:
                self._finish_shape()

    def _finish_shape(self) -> None:
        kind = self._drawing_kind
        if kind is None:
            return
        redraw = getattr(self, "_redraw_key", None)
        if redraw:
            # Replace the points of the existing shape.
            new_kind = "poly" if len(self._drawing_points) > 2 else kind
            self._geometry = tuple(
                replace(s, points_px=tuple(self._drawing_points), kind=new_kind)
                if s.key == redraw else s
                for s in self._geometry
            )
            self._redraw_key = None
            self._drawing_kind = None
            self._drawing_points = []
            self._set_geometry(self._geometry)
            self._show_status("Shape redrawn.")
            return
        key = uuid.uuid4().hex
        shape = ArtworkElement(key, kind, tuple(self._drawing_points),
                               area_name=f"Area {len(self._geometry) + 1}")
        try:
            shape.validate()
            after = self._geometry + (shape,)
            artwork.validate_elements(after)
        except ValueError as exc:
            self._show_status(str(exc))
            self.cancel_drawing()
            return
        self.undo_stack.push(GeometryChange(self, self._geometry, after, f"Add {kind}"))
        self.cancel_drawing()

    def _set_geometry(self, geometry: tuple[ArtworkElement, ...]) -> None:
        selected_keys = self._selected_keys()
        selected_keys &= {shape.key for shape in geometry}
        self._tree_selection_keys = set(selected_keys)
        self._rebuilding_geometry = True
        for item in self._geometry_items:
            self.scene.removeItem(item)
        self._geometry_items.clear()
        self._geometry = geometry
        if hasattr(self, "feature_geometry"):
            selected_feature = self.feature_geometry.currentText()
            self.feature_geometry.clear()
            for shape in geometry:
                label = shape.area_name or shape.key
                if label and self.feature_geometry.findText(label) < 0:
                    self.feature_geometry.addItem(label)
            index = self.feature_geometry.findText(selected_feature)
            if index >= 0:
                self.feature_geometry.setCurrentIndex(index)
            self._update_feature_report()
            selected_reference = self.position_reference.currentData()
            selected_moving = self.position_moving.currentData()
            for combo, selected in ((self.position_reference, selected_reference),
                                    (self.position_moving, selected_moving)):
                combo.clear()
                for shape in geometry:
                    combo.addItem(shape.area_name or shape.key, shape.key)
                if selected is not None:
                    index = combo.findData(selected)
                    if index >= 0:
                        combo.setCurrentIndex(index)
            self._update_center_distances()
        pen = QPen(QColor("#008577"), 1)
        redrawing = getattr(self, "_redraw_key", None)
        for shape in geometry:
            if shape.key == redrawing:
                continue
            points = shape.points_px
            path = self._shape_path(shape)
            children = [child for child in geometry if child.parent_id == shape.key and child.cutout and child.visible]
            if children:
                parent_inverse = self._shape_transform(shape).inverted()[0]
                for child in children:
                    hole = parent_inverse.map(self._shape_transform(child).map(self._shape_path(child)))
                    path = path.subtracted(hole)
            if shape.kind == "rect" and len(points) == 2:
                a, b = points
                rect = QRectF(QPointF(*a), QPointF(*b)).normalized()
                vertices = ((rect.left(), rect.top()), (rect.right(), rect.top()),
                            (rect.right(), rect.bottom()), (rect.left(), rect.bottom()))
            elif shape.kind == "circle":
                center, edge = points
                vertices = points
            else:
                vertices = points
            item = self.scene.addPath(path, pen)
            item.setData(0, shape.key)
            item.setVisible(shape.visible)
            item.setBrush(Qt.BrushStyle.NoBrush if shape.cutout else QColor(0, 133, 119, 30))
            if shape.cutout:
                item.setPen(QPen(QColor("#b54335"), 1, Qt.PenStyle.DashLine))
            item.setFlag(item.GraphicsItemFlag.ItemIsSelectable, True)
            item.setFlag(item.GraphicsItemFlag.ItemIsMovable, not shape.locked)
            item.setCursor(Qt.CursorShape.SizeAllCursor if not shape.locked else Qt.CursorShape.ArrowCursor)
            bounds = item.boundingRect()
            item.setTransformOriginPoint(bounds.center())
            item.setRotation(shape.rotation_deg)
            item.setZValue(2)
            self._geometry_items.append(item)
            for index, (x, y) in enumerate(vertices):
                handle = GeometryHandle(shape.key, index, x, y, item, shape.kind)
                handle.setToolTip(f"{shape.area_name or shape.key}: {'vertex' if shape.kind == 'poly' else 'resize'}")
                handle.setVisible(shape.key in selected_keys and not shape.locked)
            rotate_handle = GeometryHandle(shape.key, -1, bounds.center().x(),
                                           bounds.top() - max(22, bounds.height() * .12), item, shape.kind)
            rotate_handle.setToolTip(f"Rotate {shape.area_name or shape.key}")
            rotate_handle.setVisible(shape.key in selected_keys and not shape.locked)
            connector = self.scene.addLine(bounds.center().x(), bounds.top(),
                                           bounds.center().x(), rotate_handle.pos().y(),
                                           QPen(QColor("#f6a623"), 1, Qt.PenStyle.DashLine))
            connector.setParentItem(item)
            connector.setData(1, "rotationConnector")
            connector.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            connector.setVisible(shape.key in selected_keys and not shape.locked)
            if self.show_area_labels.isChecked():
                label = QGraphicsSimpleTextItem(f"{shape.area_name or shape.key[:8]}  {shape.default_arcade_points}", item)
                label.setBrush(QColor("#173b38"))
                label.setPos(bounds.center() - label.boundingRect().center())
                label.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                label.setZValue(5)
            if shape.key in selected_keys:
                item.setSelected(True)
        self._rebuilding_geometry = False
        self._rebuild_tree(selected_keys)
        self._update_object_context(from_tree=True)

    def _rebuild_tree(self, selected_keys: set[str] | None = None) -> None:
        if selected_keys is None:
            selected_keys = self._selected_keys()
        with QSignalBlocker(self.objects_tree):
            self.objects_tree.clear()
            self._tree_items.clear()
            groups: dict[str, QTreeWidgetItem] = {}
            for shape in self._geometry:
                if shape.group_id and shape.group_id not in groups:
                    group = QTreeWidgetItem(self.objects_tree, [f"Group {shape.group_id[:6]}", "Group"])
                    group.setData(0, Qt.ItemDataRole.UserRole, None)
                    groups[shape.group_id] = group
                parent = self._tree_items.get(shape.parent_id)
                if parent is None:
                    parent = groups.get(shape.group_id)
                node = QTreeWidgetItem(parent if parent is not None else self.objects_tree,
                                       [shape.area_name or shape.key[:8], shape.kind.title()])
                node.setData(0, Qt.ItemDataRole.UserRole, shape.key)
                node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                node.setCheckState(2, Qt.CheckState.Checked if shape.visible else Qt.CheckState.Unchecked)
                node.setCheckState(3, Qt.CheckState.Checked if shape.locked else Qt.CheckState.Unchecked)
                self._tree_items[shape.key] = node
                if shape.key in selected_keys:
                    node.setSelected(True)
            self.objects_tree.expandAll()

    def _select_from_tree(self) -> None:
        if self._rebuilding_geometry:
            return
        keys = set()
        def collect(node: QTreeWidgetItem, include_descendants: bool) -> None:
            key = node.data(0, Qt.ItemDataRole.UserRole)
            if key:
                keys.add(key)
                if not include_descendants:
                    return
            for index in range(node.childCount()):
                collect(node.child(index), include_descendants)
        for node in self.objects_tree.selectedItems():
            collect(node, node.data(0, Qt.ItemDataRole.UserRole) is None)
        self._selecting_from_tree = True
        self._tree_selection_keys = keys
        self.scene.clearSelection()
        for item in self._geometry_items:
            if item.data(0) in keys:
                item.setSelected(True)
        self._selecting_from_tree = False
        self._update_object_context(from_tree=True)

    def _tree_item_changed(self, node: QTreeWidgetItem, column: int) -> None:
        key = node.data(0, Qt.ItemDataRole.UserRole)
        if not key or column not in (2, 3):
            return
        shape = next(item for item in self._geometry if item.key == key)
        field = "visible" if column == 2 else "locked"
        value = node.checkState(column) == Qt.CheckState.Checked
        if getattr(shape, field) == value:
            return
        # Qt still owns `node` during itemChanged. Rebuilding the tree here
        # destroys the clicked item while its mouse event is on the C++ stack.
        QTimer.singleShot(0, self, lambda: self._apply_layer_change(key, field, value))

    def _apply_layer_change(self, key: str, field: str, value: bool) -> None:
        current = next((item for item in self._geometry if item.key == key), None)
        if current is None or getattr(current, field) == value:
            return
        after = tuple(artwork.replace(item, **{field: value}) if item.key == key else item
                      for item in self._geometry)
        self.undo_stack.push(GeometryChange(self, self._geometry, after, f"Set {field}"))

    def _build_object_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction("Group", self.group_selected_objects)
        menu.addAction("Ungroup", self.ungroup_selected_objects)
        menu.addAction("Make Cutout", self.make_cutout)
        return menu

    def _show_object_menu(self, position) -> None:
        self._active_object_menu = self._build_object_menu()
        self._active_object_menu.popup(position)

    def _show_tree_menu(self, position) -> None:
        self._show_object_menu(self.objects_tree.viewport().mapToGlobal(position))

    def _show_canvas_menu(self, position) -> None:
        item = self.view.itemAt(position)
        if item is not None and item.data(0) and not item.isSelected():
            self.scene.clearSelection()
            item.setSelected(True)
        self._show_object_menu(self.view.viewport().mapToGlobal(position))

    @staticmethod
    def _shape_path(shape: ArtworkElement) -> QPainterPath:
        path = QPainterPath()
        if shape.kind == "rect":
            path.addRect(QRectF(QPointF(*shape.points_px[0]), QPointF(*shape.points_px[1])).normalized())
        elif shape.kind == "circle":
            center, edge = shape.points_px
            radius = math.dist(center, edge)
            path.addEllipse(QPointF(*center), radius, radius)
        else:
            path.addPolygon(QPolygonF([QPointF(*point) for point in shape.points_px]))
            path.closeSubpath()
        return path

    @classmethod
    def _shape_transform(cls, shape: ArtworkElement) -> QTransform:
        x, y, width, height = cls._bounds(shape)
        center = QPointF(x + width / 2, y + height / 2)
        transform = QTransform()
        transform.translate(center.x(), center.y())
        transform.rotate(shape.rotation_deg)
        transform.translate(-center.x(), -center.y())
        return transform

    def _selected_keys(self) -> set[str]:
        return ({item.data(0) for item in self.scene.selectedItems() if item.data(0)} |
                self._tree_selection_keys)

    @staticmethod
    def _bounds(shape: ArtworkElement) -> tuple[float, float, float, float]:
        if shape.kind == "circle":
            (cx, cy), edge = shape.points_px
            radius = math.dist((cx, cy), edge)
            return cx - radius, cy - radius, 2 * radius, 2 * radius
        xs = [point[0] for point in shape.points_px]
        ys = [point[1] for point in shape.points_px]
        return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)

    def _update_object_context(self, from_tree: bool = False) -> None:
        if self._rebuilding_geometry:
            return
        if not from_tree and not self._selecting_from_tree:
            self._tree_selection_keys = {item.data(0) for item in self.scene.selectedItems() if item.data(0)}
        keys = self._selected_keys()
        if len(keys) == 1:
            self._selection_anchor = next(iter(keys))
        if not self._selecting_from_tree and not from_tree:
            with QSignalBlocker(self.objects_tree):
                for key, node in self._tree_items.items():
                    node.setSelected(key in keys)
        for item in self._geometry_items:
            key = item.data(0)
            shape = next((shape for shape in self._geometry if shape.key == key), None)
            if shape is None:
                continue
            selected = key in keys
            color = QColor("#e46b00") if selected else QColor("#b54335" if shape.cutout else "#008577")
            item.setPen(QPen(color, 1,
                             Qt.PenStyle.DashLine if shape.cutout else Qt.PenStyle.SolidLine))
            for child in item.childItems():
                if isinstance(child, GeometryHandle) or child.data(1) == "rotationConnector":
                    child.setVisible(selected and not shape.locked and shape.visible)
        shapes = [shape for shape in self._geometry if shape.key in keys]
        single = len(shapes) == 1
        fields = (self.area_name, self.arcade_points, self.object_x, self.object_y,
                  self.object_width, self.object_height, self.object_rotation, self.cutout_check)
        for field in fields:
            field.setEnabled(single and not shapes[0].locked)
        self.apply_object_button.setEnabled(single and not shapes[0].locked)
        self.duplicate_object_button.setEnabled(bool(shapes))
        editable = bool(shapes) and all(not shape.locked for shape in shapes)
        self.group_button.setEnabled(len(shapes) > 1 and editable)
        self.toolbar_group_button.setEnabled(len(shapes) > 1 and editable)
        selected_groups = {shape.group_id for shape in shapes if shape.group_id}
        can_ungroup = editable and bool(selected_groups) and not any(
            shape.locked for shape in self._geometry if shape.group_id in selected_groups)
        self.ungroup_button.setEnabled(can_ungroup)
        self.toolbar_ungroup_button.setEnabled(can_ungroup)
        self.compound_button.setEnabled(len(shapes) >= 2 and editable)
        if not single:
            self.object_summary.setText(f"{len(shapes)} objects selected" if shapes else "No object selected")
            self.object_id.clear()
            for field in fields:
                if isinstance(field, QLineEdit):
                    field.clear()
            self.cutout_check.setChecked(False)
            return
        shape = shapes[0]
        self.object_summary.setText(f"{shape.kind.title()} · image pixels (not verified physical size)")
        self.object_id.setText(shape.key)
        self.area_name.setText(shape.area_name)
        self.arcade_points.setText(str(shape.default_arcade_points))
        x, y, width, height = self._bounds(shape)
        if shape.kind == "circle":
            x, y = shape.points_px[0]
        for field, value in ((self.object_x, x), (self.object_y, y),
                             (self.object_rotation, shape.rotation_deg)):
            field.setText(f"{value:.2f}")
        self._refresh_dimension_display()
        self.object_height.setEnabled(shape.kind != "circle")
        self.cutout_check.setChecked(shape.cutout)

    def _refresh_dimension_display(self, *_args) -> None:
        keys = self._selected_keys()
        shape = next((item for item in self._geometry if item.key in keys), None) if len(keys) == 1 else None
        unit = self.object_dimension_unit.currentData()
        self.object_width_label.setText(f"Width {unit}")
        self.object_height_label.setText(f"Height {unit}")
        if shape is None:
            return
        _, _, width_px, height_px = self._bounds(shape)
        if unit == "px":
            width, height = width_px, height_px
        else:
            scales = self.current_preset.millimetres_per_pixel_xy if self.current_preset else None
            if scales is None or any(not math.isfinite(v) or v <= 0 for v in scales):
                self.object_width.clear()
                self.object_height.clear()
                self._show_status("Confirm valid horizontal and vertical measurements before displaying physical dimensions.")
                return
            width = width_px * scales[0]
            height = height_px * scales[1]
            if unit == "in":
                width, height = width / 25.4, height / 25.4
        self.object_width.setText(f"{width:.2f}")
        self.object_height.setText(f"{height:.2f}")

    def _on_dimension_unit_changed(self, *_args) -> None:
        old_unit = self._offset_display_unit
        new_unit = self.object_dimension_unit.currentData()
        self.center_dx_label.setText(f"Center offset X {new_unit}")
        self.center_dy_label.setText(f"Center offset Y {new_unit}")
        scales = self.current_preset.millimetres_per_pixel_xy if self.current_preset else None
        valid_scales = scales is not None and all(math.isfinite(v) and v > 0 for v in scales)
        if new_unit != "px" and not valid_scales:
            self.center_dx.clear()
            self.center_dy.clear()
            self._show_status("Confirmed width and height measurements are required for physical center offsets; pixel positioning remains available.")
        if old_unit != new_unit:
            missing_scale_conversion = False
            for field, scale in ((self.center_dx, scales[0] if valid_scales else None),
                                 (self.center_dy, scales[1] if valid_scales else None)):
                try:
                    value = float(field.text())
                except ValueError:
                    continue
                if old_unit == "px" and new_unit != "px":
                    if scale is None:
                        field.clear()
                        missing_scale_conversion = True
                        continue
                    value *= scale
                    if new_unit == "in":
                        value /= 25.4
                elif old_unit != "px" and new_unit == "px":
                    if scale is None:
                        field.clear()
                        missing_scale_conversion = True
                        continue
                    if old_unit == "in":
                        value *= 25.4
                    value /= scale
                elif old_unit == "in" and new_unit == "mm":
                    value *= 25.4
                elif old_unit == "mm" and new_unit == "in":
                    value /= 25.4
                field.setText(f"{value:.2f}")
            if missing_scale_conversion:
                self._show_status("Confirmed width and height measurements are required to convert center offsets; pixel offsets remain available.")
        self._offset_display_unit = new_unit
        self._refresh_dimension_display()

    def _valid_offset_scales(self):
        scales = self.current_preset.millimetres_per_pixel_xy if self.current_preset else None
        return scales is not None and all(math.isfinite(value) and value > 0 for value in scales)

    def _related_keys(self, key: str) -> set[str]:
        selected = next(shape for shape in self._geometry if shape.key == key)
        keys = {key}
        if selected.group_id:
            keys.update(shape.key for shape in self._geometry if shape.group_id == selected.group_id)
        while True:
            children = {shape.key for shape in self._geometry if shape.parent_id in keys}
            if children <= keys:
                break
            keys.update(children)
        return keys

    def _rotate_related(self, key: str, delta: float) -> tuple[ArtworkElement, ...]:
        keys = self._related_keys(key)
        members = [shape for shape in self._geometry if shape.key in keys]
        centers = [self._bounds(shape) for shape in members]
        left = min(x for x, _, _, _ in centers)
        top = min(y for _, y, _, _ in centers)
        right = max(x + w for x, _, w, _ in centers)
        bottom = max(y + h for _, y, _, h in centers)
        pivot = ((left + right) / 2, (top + bottom) / 2)
        radians = math.radians(delta)
        result = []
        for shape in self._geometry:
            if shape.key not in keys:
                result.append(shape)
                continue
            x, y, width, height = self._bounds(shape)
            center = (x + width / 2, y + height / 2)
            dx, dy = center[0] - pivot[0], center[1] - pivot[1]
            moved = (pivot[0] + dx * math.cos(radians) - dy * math.sin(radians),
                     pivot[1] + dx * math.sin(radians) + dy * math.cos(radians))
            shift = (moved[0] - center[0], moved[1] - center[1])
            result.append(artwork.replace(shape,
                points_px=tuple((px + shift[0], py + shift[1]) for px, py in shape.points_px),
                rotation_deg=(shape.rotation_deg + delta) % 360))
        return tuple(result)

    def _translate_related(self, key: str, dx: float, dy: float) -> tuple[ArtworkElement, ...]:
        keys = self._related_keys(key)
        return tuple(artwork.replace(shape, points_px=tuple((x + dx, y + dy)
                      for x, y in shape.points_px)) if shape.key in keys else shape
                      for shape in self._geometry)

    def apply_object_properties(self) -> None:
        keys = self._selected_keys()
        if len(keys) != 1:
            return
        key = next(iter(keys))
        shape = next(item for item in self._geometry if item.key == key)
        if shape.locked:
            return
        try:
            name = self.area_name.text().strip()
            points = int(self.arcade_points.text().strip())
            x, y = float(self.object_x.text()), float(self.object_y.text())
            width = float(self.object_width.text())
            height = width if shape.kind == "circle" else float(self.object_height.text())
            rotation = float(self.object_rotation.text())
            if (not name or any(not math.isfinite(v) for v in (x, y, width, height, rotation)) or
                    width <= 0 or height <= 0):
                raise ValueError("Enter a name, finite image-pixel coordinates and positive dimensions.")
            old_x, old_y, old_w, old_h = self._bounds(shape)
            if shape.kind == "rect":
                new_points = ((x, y), (x + width, y + height))
            elif shape.kind == "circle":
                new_points = ((x, y), (x + width / 2, y))
            else:
                if old_w <= 0 or old_h <= 0:
                    raise ValueError("Polygon bounding dimensions must be positive.")
                new_points = tuple((x + (px - old_x) * width / old_w,
                                    y + (py - old_y) * height / old_h) for px, py in shape.points_px)
            if self.cutout_check.isChecked() and not shape.parent_id:
                raise ValueError("Select a base and interior object, then use Make Cutout.")
            replacement = artwork.replace(shape, points_px=new_points, area_name=name,
                                           default_arcade_points=points,
                                           cutout=self.cutout_check.isChecked(),
                                           parent_id=shape.parent_id if self.cutout_check.isChecked() else None)
            replacement.validate()
            if self.reference_item is not None and any(
                    not self.reference_item.boundingRect().contains(QPointF(*point)) for point in new_points):
                raise ValueError("Object vertices must stay on the reference image.")
            after = tuple(replacement if item.key == key else item for item in self._geometry)
            if shape.group_id or any(item.parent_id == key for item in self._geometry):
                old_center = self._bounds(shape)
                new_center = self._bounds(replacement)
                dx = new_center[0] + new_center[2] / 2 - old_center[0] - old_center[2] / 2
                dy = new_center[1] + new_center[3] / 2 - old_center[1] - old_center[3] / 2
                if dx or dy:
                    before_translation = self._geometry
                    self._geometry = after
                    after = self._translate_related(key, dx, dy)
                    after = tuple(replacement if item.key == key else item for item in after)
                    self._geometry = before_translation
            if rotation != shape.rotation_deg:
                before_rotation = self._geometry
                self._geometry = after
                after = self._rotate_related(key, rotation - shape.rotation_deg)
                self._geometry = before_rotation
            artwork.validate_elements(after)
        except (ValueError, OverflowError) as exc:
            QMessageBox.warning(self, "Invalid object properties", str(exc))
            return
        self.undo_stack.push(GeometryChange(self, self._geometry, after, "Edit object properties"))

    def resize_selected_physical(self) -> None:
        keys = self._selected_keys()
        if len(keys) != 1 or self.current_preset is None:
            return
        shape = next((item for item in self._geometry if item.key == next(iter(keys))), None)
        if shape is None or shape.locked:
            return
        scales = self.current_preset.millimetres_per_pixel_xy
        if scales is None:
            self._show_status("Enter and confirm width and height measurements first.")
            return
        unit = self.object_dimension_unit.currentData()
        try:
            width_text = self.object_width.text().strip()
            height_text = self.object_height.text().strip()
            if unit == "px":
                width = float(width_text)
                height = width if shape.kind == "circle" else float(height_text)
            else:
                width = artwork.physical_dimension_to_pixels(f"{width_text} {unit}", scales[0])
                height = width if shape.kind == "circle" else artwork.physical_dimension_to_pixels(
                    f"{height_text} {unit}", scales[1])
            if not all(math.isfinite(v) and v > 0 for v in (width, height)):
                raise ValueError("Enter positive finite dimensions.")
            x, y, old_width, old_height = self._bounds(shape)
            cx, cy = x + old_width / 2, y + old_height / 2
            if shape.kind == "circle":
                points = ((cx, cy), (cx + width / 2, cy))
            elif shape.kind == "rect":
                points = ((cx - width / 2, cy - height / 2), (cx + width / 2, cy + height / 2))
            else:
                points = tuple((cx + (px - cx) * width / old_width,
                                cy + (py - cy) * height / old_height) for px, py in shape.points_px)
            after = tuple(artwork.replace(item, points_px=points) if item.key == shape.key else item
                          for item in self._geometry)
            artwork.validate_elements(after)
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            QMessageBox.warning(self, "Invalid physical dimensions", str(exc))
            return
        self.undo_stack.push(GeometryChange(self, self._geometry, after, "Resize geometry"))
        self._refresh_dimension_display()

    def _shape_center(self, key):
        shape = next((item for item in self._geometry if item.key == key), None)
        if shape is None:
            return None
        x, y, width, height = self._bounds(shape)
        return shape, (x + width / 2, y + height / 2)

    def _update_center_distances(self, *_args):
        reference = self._shape_center(self.position_reference.currentData())
        moving = self._shape_center(self.position_moving.currentData())
        if reference is None or moving is None:
            self.center_distances.setText("Center distances unavailable.")
            return
        dx, dy = moving[1][0] - reference[1][0], moving[1][1] - reference[1][1]
        scales = self.current_preset.millimetres_per_pixel_xy if self.current_preset else None
        unit = self.object_dimension_unit.currentData()
        if unit == "px" or not scales:
            values = dx, dy
        else:
            factor = 25.4 if unit == "in" else 1.0
            values = dx * scales[0] / factor, dy * scales[1] / factor
        self.center_distances.setText(f"Current center offset ({unit}): X {values[0]:.2f} {unit}, Y {values[1]:.2f} {unit}")

    def apply_relative_position(self):
        reference = self._shape_center(self.position_reference.currentData())
        moving = self._shape_center(self.position_moving.currentData())
        if reference is None or moving is None or reference[0].key == moving[0].key:
            self._show_status("Choose two different geometries.")
            return
        scales = self.current_preset.millimetres_per_pixel_xy if self.current_preset else None
        if self.object_dimension_unit.currentData() != "px" and (scales is None or
                any(not math.isfinite(value) or value <= 0 for value in scales)):
            self._show_status("Confirmed width and height measurements are required.")
            return
        try:
            unit = self.object_dimension_unit.currentData()
            dx, dy = artwork.relative_center_translation(reference[1], moving[1],
                self.center_dx.text(), self.center_dy.text(), unit, scales)
            target = moving[1][0] + dx, moving[1][1] + dy
            shape = moving[0]
            after = tuple(artwork.replace(item, points_px=tuple((x+dx, y+dy) for x,y in item.points_px))
                          if item.key == shape.key else item for item in self._geometry)
            artwork.validate_elements(after)
        except (ValueError, OverflowError) as exc:
            QMessageBox.warning(self, "Invalid center offset", str(exc))
            return
        self.undo_stack.push(GeometryChange(self, self._geometry, after, "Reposition geometry"))
        self._update_center_distances()
        self.center_dx.setText(f"{(target[0] - reference[1][0]) * (scales[0] if unit != 'px' else 1) / (25.4 if unit == 'in' else 1):.2f}")
        self.center_dy.setText(f"{(target[1] - reference[1][1]) * (scales[1] if unit != 'px' else 1) / (25.4 if unit == 'in' else 1):.2f}")

    def duplicate_selected_objects(self) -> None:
        keys = self._selected_keys()
        if not keys:
            return
        originals = tuple(item for item in self._geometry if item.key in keys)
        copies = tuple(artwork.replace(item, points_px=tuple((x + 12, y + 12) for x, y in item.points_px))
                       for item in artwork.duplicate_elements(originals))
        after = self._geometry + copies
        try:
            artwork.validate_elements(after)
        except ValueError as exc:
            QMessageBox.warning(self, "Could not duplicate objects", str(exc))
            return
        self.undo_stack.push(GeometryChange(self, self._geometry, after, "Duplicate objects"))

    def group_selected_objects(self) -> None:
        keys = self._selected_keys()
        if len(keys) < 2 or any(item.locked for item in self._geometry if item.key in keys):
            return
        group = uuid.uuid4().hex
        after = tuple(artwork.replace(item, group_id=group) if item.key in keys else item
                      for item in self._geometry)
        self.undo_stack.push(GeometryChange(self, self._geometry, after, "Group objects"))

    def ungroup_selected_objects(self) -> None:
        keys = self._selected_keys()
        groups = {item.group_id for item in self._geometry if item.key in keys and item.group_id}
        if any(item.locked for item in self._geometry if item.group_id in groups):
            return
        if groups:
            after = tuple(artwork.replace(item, group_id=None) if item.group_id in groups else item
                          for item in self._geometry)
            self.undo_stack.push(GeometryChange(self, self._geometry, after, "Ungroup objects"))

    def make_cutout(self) -> None:
        keys = self._selected_keys()
        if len(keys) < 2:
            return
        if any(item.locked for item in self._geometry if item.key in keys):
            QMessageBox.warning(self, "Could not make cutout", "Unlock selected objects before editing them.")
            return
        base = next((item for item in self._geometry if item.key == self._selection_anchor and
                     item.key in keys and not item.cutout), None)
        if base is None:
            base = next((item for item in self._geometry if item.key in keys and not item.cutout), None)
        if base is None:
            QMessageBox.warning(self, "Could not make cutout", "Select a base shape and an interior shape.")
            return
        base_path = self._shape_transform(base).map(self._shape_path(base))
        for interior in self._geometry:
            if interior.key in keys and interior.key != base.key:
                interior_path = self._shape_transform(interior).map(self._shape_path(interior))
                if not base_path.contains(interior_path):
                    QMessageBox.warning(self, "Could not make cutout",
                                        "Each cutout must fit completely inside its base shape.")
                    return
        after = tuple(artwork.replace(item, parent_id=base.key, cutout=True)
                      if item.key in keys and item.key != base.key else item for item in self._geometry)
        try:
            artwork.validate_elements(after)
        except ValueError as exc:
            QMessageBox.warning(self, "Could not make cutout", str(exc))
            return
        self.undo_stack.push(GeometryChange(self, self._geometry, after, "Make cutout"))

    def _commit_drag(self, item, original: QPointF) -> None:
        if self._drawing_kind is not None or self._selecting_axis is not None or self.pan_button.isChecked():
            return
        if isinstance(item, GeometryHandle):
            key = item.key
            selected = next((shape for shape in self._geometry if shape.key == key), None)
            if selected is None:
                return
            if any(shape.locked for shape in self._geometry if shape.key in self._related_keys(key)):
                self._set_geometry(self._geometry)
                return
            moved = item.scenePos()
            if math.dist((original.x(), original.y()), (moved.x(), moved.y())) < 0.01:
                return
            if item.index == -1:
                center = item.parentItem().mapToScene(item.parentItem().transformOriginPoint())
                angle = math.degrees(math.atan2(moved.x() - center.x(), center.y() - moved.y())) % 360
                after = self._rotate_related(key, angle - selected.rotation_deg)
                self.undo_stack.push(GeometryChange(self, self._geometry, after, "Rotate objects"))
                return
            local = item.parentItem().mapFromScene(moved)
            point = (local.x(), local.y())
            if selected.kind == "rect":
                x, y, width, height = self._bounds(selected)
                corners = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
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
            if any(shape.locked for shape in self._geometry if shape.key in self._related_keys(key)):
                self._set_geometry(self._geometry)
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
            self._show_status(str(exc))
            self._set_geometry(self._geometry)
            return
        if not isinstance(item, GeometryHandle) and (selected.group_id or
                any(shape.parent_id == key for shape in self._geometry)):
            after = self._translate_related(key, offset.x(), offset.y())
        else:
            after = tuple(replacement if shape.key == key else shape for shape in self._geometry)
        self.undo_stack.push(GeometryChange(self, self._geometry, after, "Edit shape"))



    def add_vertex(self) -> None:
        """Insert a new point at the midpoint of the longest edge of the selected polygon."""
        keys = self._selected_keys()
        if len(keys) != 1:
            self._show_status("Select one polygon to add a vertex.")
            return
        key = next(iter(keys))
        shape = next((s for s in self._geometry if s.key == key), None)
        if shape is None or shape.kind != "poly" or len(shape.points_px) < 3:
            self._show_status("Add vertex works on polygons with at least 3 points.")
            return
        pts = list(shape.points_px)
        # Find the longest edge and insert a midpoint.
        best, best_len = 0, -1.0
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            length = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
            if length > best_len:
                best, best_len = i, length
        a, b = pts[best], pts[(best + 1) % len(pts)]
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        pts.insert(best + 1, mid)
        self._geometry = tuple(
            replace(s, points_px=tuple(pts)) if s.key == key else s
            for s in self._geometry
        )
        self._set_geometry(self._geometry)
        self._show_status("Vertex added. Drag it into place.")

    def redraw_selected(self) -> None:
        """Re-enter the points of the selected shape, keeping its name."""
        keys = self._selected_keys()
        if len(keys) != 1:
            self._show_status("Select exactly one shape to redraw.")
            return
        key = next(iter(keys))
        shape = next((s for s in self._geometry if s.key == key), None)
        if shape is None:
            return
        self._redraw_key = key
        self._drawing_kind = shape.kind
        self._drawing_points = []
        self._set_geometry(self._geometry)
        self._show_status(f"Redrawing {shape.area_name or key}. Click the new points, then Finish.")

    def delete_selection(self) -> None:
        keys = {item.data(0) for item in self.scene.selectedItems() if item.data(0)}
        if keys:
            while True:
                children = {shape.key for shape in self._geometry if shape.parent_id in keys}
                if children <= keys:
                    break
                keys.update(children)
            if any(shape.locked for shape in self._geometry if shape.key in keys):
                self._show_status("Unlock selected objects before deleting them.")
                return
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
            self._show_status(f"Could not load reference: {path}")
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
        self._show_status(f"Reference loaded · {path.name} · {pixmap.width()} × {pixmap.height()} px")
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


