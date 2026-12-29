"""Qt rendering and selection for the workbench canvas."""

from html import escape
from math import ceil, floor, isclose, isfinite, log10, hypot

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Signal, Qt, QSignalBlocker, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen, QTransform
from PySide6.QtWidgets import QApplication, QGraphicsPathItem, QGraphicsScene, QGraphicsView, QRubberBand

from .design_paint_display import project as project_design_paints
from . import dimension_display
from .document import Drawing
from .editable_text import EditableText
from .editable_text_display import Display, _frame, render_text
from .path_text import PathText
from .path_text_workflow import baseline_state
from .geometry import Arc, BezierPath, CurveChain, Circle, DesignPoint, Ellipse, Line, Polyline, arc_span, bulge_span, point
from .view_geometry import (
    ANCHOR_ERROR_PX, MAX_SCALE, MIN_SCALE, SCROLL_RADIUS_PX, ViewState, anchored_zoom, fit_state,
    scroll_bounds, valid_state,
)

CANVAS_COLOR = QColor("#ffffff")
GRID_COLOR = QColor("#edf0f4")
AXIS_COLOR = QColor("#b6c7dd")
SELECTED_COLOR = QColor("#1760be")
DEFAULT_LINE = QColor("#263548")
SNAP_PIXELS = 8

ACI = {
    1: "#b54148", 2: "#8a6d18", 3: "#247553", 4: "#277681",
    5: "#374f9a", 6: "#984978", 7: "#263548", 8: "#5a626e", 9: "#747d8b",
}


def _pt(position) -> QPointF:
    return QPointF(position[0], -position[1])


def _rect(center, radius) -> QRectF:
    return QRectF(center[0] - radius, -center[1] - radius, 2 * radius, 2 * radius)


def drawing_path(geometry) -> QPainterPath:
    path = QPainterPath()
    match geometry:
        case EditableText():
            return render_text(geometry).path
        case DesignPoint(location):
            path.moveTo(_pt(location))  # position only; pixel glyphs are never model geometry
        case Line(start, end):
            first, last = _pt(start), _pt(end)
            path.moveTo(first)
            path.lineTo(last)
            if path.elementCount() == 1 and start != end:
                # Qt can discard a short line at large absolute coordinates.
                path = QPainterPath(QPointF())
                path.lineTo(QPointF(1, 0))
                path.setElementPositionAt(0, first.x(), first.y())
                path.setElementPositionAt(1, last.x(), last.y())
        case Ellipse((cx, cy), (ux, uy), _):
            vx, vy = geometry.minor_axis
            path.addEllipse(QRectF(-1, -1, 2, 2))
            path = QTransform(ux, -uy, vx, -vy, cx, -cy).map(path)
        case Circle(center, radius):
            path.addEllipse(_rect(center, radius))
        case Arc():
            span = arc_span(geometry)
            rectangle = _rect(span.center, span.radius)
            path.arcMoveTo(rectangle, span.start)
            path.arcTo(rectangle, span.start, span.sweep)
        case Polyline():
            path.moveTo(_pt(geometry.vertices[0].xy))
            for first, second in geometry.segments():
                span = bulge_span(first, second)
                if span is None:
                    path.lineTo(_pt(second.xy))
                else:
                    path.arcTo(_rect(span.center, span.radius), span.start, span.sweep)
        case CurveChain():
            path.moveTo(_pt(geometry.start))
            for part in geometry.pieces():
                if isinstance(part, Line):
                    path.lineTo(_pt(part.end))
                elif isinstance(part, Polyline):
                    span = bulge_span(*part.vertices)
                    path.arcTo(_rect(span.center, span.radius), span.start, span.sweep)
                else:
                    _, a, b, end = part.points
                    path.cubicTo(_pt(a), _pt(b), _pt(end))
            if geometry.closed:
                path.closeSubpath()
        case BezierPath():
            path.moveTo(_pt(geometry.points[0]))
            for _, first, second, end in geometry.spans():
                path.cubicTo(_pt(first), _pt(second), _pt(end))
    return path


def line_color(color: int) -> QColor:
    if color in ACI:
        return QColor(ACI[color])
    if 10 <= color < 250:
        hue = ((color - 10) // 10) * 15
        saturation = 160 if color % 2 else 215
        value = max(92, 156 - (color % 10 // 2) * 16)
        return QColor.fromHsv(hue % 360, saturation, value)
    return DEFAULT_LINE


class ContourItem(QGraphicsPathItem):
    def __init__(self, item, color: QColor, *, available_text_elements=120_000, text_link_state="current"):
        if isinstance(item.geometry, PathText) and text_link_state != "current":
            display = Display(_frame(item.geometry), {
                "used_family": None, "missing_codepoints": [], "status": "stale_baseline",
                "baseline_state": text_link_state,
                "message": "沿线文字的基线已删除或改变；此框仅标出上次排版范围，请重绑或解除。",
            })
        else:
            display = (render_text(item.geometry, available_elements=available_text_elements)
                       if isinstance(item.geometry, EditableText) else None)
        super().__init__(display.path if display is not None else drawing_path(item.geometry))
        self.text_report = None if display is None else display.report
        self._text_box = None
        if display is not None:
            l, b, r, t = item.geometry.layout_box_mm()
            self._text_box = QRectF(l, -t, r-l, t-b)
            msg = display.report["message"]
            extras = " ".join(display.report["missing_codepoints"])
            self.setToolTip("<p>可编辑设计文字<br>" + escape(msg + " " + extras) + "</p>")
        self.is_design_point = isinstance(item.geometry, DesignPoint)
        if self.is_design_point:
            mark = QPainterPath()
            mark.addEllipse(QPointF(), 3, 3)
            mark.moveTo(-4, 0)
            mark.lineTo(4, 0)
            mark.moveTo(0, -4)
            mark.lineTo(0, 4)
            self.setPath(mark)
            self.setPos(_pt(item.geometry.location))
            self.setFlag(self.GraphicsItemFlag.ItemIgnoresTransformations)
        self._design_face = None
        self._appearance = None
        self._design_hit = None
        self.entity_id = item.id
        self.color = color
        self.setFlag(self.GraphicsItemFlag.ItemIsSelectable)
        pen = QPen(color, 0.9)
        pen.setCosmetic(True)
        self.setPen(pen)

    def apply_design_paint(self, style, face, slot):
        # Styling is a scene projection: never write into the source geometry.
        # Leave the QGraphicsPathItem pen (and hence its bounds) unchanged.
        self.prepareGeometryChange()
        self._appearance = style
        self._design_face = face
        self.setZValue(slot)
        if self.text_report is None:
            stroker = QPainterPathStroker(self.pen())
            edge_hit = stroker.createStroke(self.path())
            # Keep true edges selectable for editing even when their ink is off.
            self._design_hit = (edge_hit.united(face) if face is not None and style.opacity else edge_hit)
        self.update()

    def shape(self):
        cached = getattr(self, "_design_hit", None)
        return super().shape() if cached is None else cached

    def contains(self, point):
        hit = getattr(self, "_design_hit", None)
        return super().contains(point) if hit is None else hit.contains(point)

    def boundingRect(self):
        rect = super().boundingRect()
        box = getattr(self, "_text_box", None)
        return rect if box is None else rect.united(box)

    def paint(self, painter, option, widget=None):
        style = self._appearance
        color = QColor(style.stroke_rgb) if style and style.stroke_rgb is not None else QColor(self.color)
        if style:
            color.setAlphaF(style.opacity / 100 if style.stroke_visible else 0.)
        if self.isSelected():
            color = SELECTED_COLOR
        if self.text_report is not None:
            painter.save()
            if self.text_report["used_family"] is not None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
            else:
                pen = QPen(color if self.isSelected() else QColor("#945900"), 1.1)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self.path())
            if self.isSelected():
                pen = QPen(SELECTED_COLOR, 1.0, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(self._text_box)
            painter.restore()
            return
        painter.save()
        if self._design_face is not None and style.opacity:
            fill = QColor(style.fill_rgb)
            fill.setAlphaF(style.opacity / 100)
            painter.fillPath(self._design_face, fill)
        if self.isSelected() or not style or (style.stroke_visible and style.opacity):
            pen = QPen(color, 2.0 if self.isSelected() else self.pen().widthF())
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self.path())
        painter.restore()


class Canvas(QGraphicsView):
    selection_updated = Signal(list)
    position_updated = Signal(float, float)
    position_cleared = Signal()
    capture_feedback_changed = Signal()
    view_changed = Signal()
    view_message = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("canvas")
        self.setAccessibleName("二维图形画布")
        self.setScene(QGraphicsScene(self))
        self.scene().selectionChanged.connect(self._selection_changed)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(self.DragMode.RubberBandDrag)
        self.setRubberBandSelectionMode(Qt.ItemSelectionMode.ContainsItemShape)
        self.setTransformationAnchor(self.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(self.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.items_by_id: dict[str, ContourItem] = {}
        self._design_topology = {}
        self._dimension_overlays = ()
        self._has_visible_design_points = False
        self._drawing = None
        self._pan_from = None
        self._pan_initial_view = None
        self._pointer = None
        self._feedback_projection = None
        self._view_history = []
        self._view_applying = False
        self._previous_projection = None
        self._last_zoom_anchor = None
        self._navigation_extents = None
        self._window_view = False
        self._window_generation = 0
        self._window_pressed = None
        self._window_press_projection = None
        self._window_first = None
        self._window_hover = None
        self._window_eat_right = False
        self._pressed_pick_projection = None
        self._directional_box_start = None
        self._add_press = None
        self._add_band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
        self._add_band.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._observed_selection = ()
        self._selection_serial = 0
        self._pick_callback = None
        self._drag_pair = False
        self._drag_start_mm = None
        self._pick_generation = 0
        self._pressed_pick = None
        self._consume_left_release = False
        self._snap_query = None
        self._reference_ids = None
        self._reference_points = False
        self._reference_hits = False
        self._reference_filter = None
        self._reference_ambiguous = None
        self._snap_marker = None
        self._capture_feedback = None
        # Coalesce display notification after picker setup/teardown has finished.
        # The receiver reads the current state, not a queued stale hit.
        self._capture_timer = QTimer(self)
        self._capture_timer.setSingleShot(True)
        self._capture_timer.timeout.connect(self.capture_feedback_changed.emit)
        self._accept_pick = None
        self._hover_pick = None
        self._preview_points = ()
        self._preview = ()
        self._preview_references = ()
        self._cam_paths = ()
        self._cam_travel = ()
        self.node_guides = ()
        self._marked = ()
        self.selection_candidate_marks = ()
        self.handoff_mark = None
        self._handoff_owner = None
        self.orthogonal_channel_mark = None
        self._orthogonal_channel_owner = None
        self._frame = None
        self._trace_image = None
        self._trace_image_transform = None
        self._trace_image_bounds = None
        self._trace_opacity = 0.55
        self._trace_paths = ()
        self._view_timer = QTimer(self)
        self._view_timer.setSingleShot(True)
        self._view_timer.timeout.connect(self._publish_view)
        self.horizontalScrollBar().valueChanged.connect(self._schedule_view)
        self.verticalScrollBar().valueChanged.connect(self._schedule_view)

    @property
    def picking(self) -> bool:
        return self._pick_callback is not None

    @property
    def pick_generation(self) -> int:
        return self._pick_generation

    @property
    def point_picking(self) -> bool:
        return self.picking and self._reference_ids is None

    def capture_feedback(self):
        return None if self._capture_feedback is None else {
            **self._capture_feedback,
            "point_mm": list(self._capture_feedback["point_mm"]),
            **({"entity_ids": list(self._capture_feedback["entity_ids"])}
               if "entity_ids" in self._capture_feedback else {}),
        }

    def submit_point(self, point_mm, generation: int) -> bool:
        """Desktop typed point. Do not round to viewport pixels or snap it again."""
        if (not self.point_picking or self._pan_from is not None
                or generation != self._pick_generation):
            return False
        self._finish_pick(point(point_mm))
        return True

    def invalidate_pick_feedback(self):
        # Settings may change while a snap query or left press is still active.
        # Retire only that input; retain the active picker and accepted points.
        self._pick_generation += 1
        self._pressed_pick = None
        self._pressed_pick_projection = None
        self._feedback_projection = None
        self.clear_pointer_feedback()
        self._publish_position()

    def begin_pick(self, callback, *, snap_query=None, reference_ids=None, reference_points=False,
                   reference_filter=None, reference_ambiguous=None, reference_hits=False, accept=None, hover=None, drag_pair=False):
        self.cancel_window_observation()
        self._end_directional_box()
        self._pick_generation += 1
        self.clear_snap_marker()
        self._pick_callback = callback
        self._drag_pair = drag_pair
        self._drag_start_mm = None
        self._pressed_pick = None
        self._snap_query = snap_query
        self._reference_ids = reference_ids
        self._reference_points = reference_points
        self._reference_hits = reference_hits
        self._reference_filter = reference_filter
        self._reference_ambiguous = reference_ambiguous
        self._accept_pick = accept
        self._hover_pick = hover
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor if self._pan_from is not None
                                  else Qt.CursorShape.CrossCursor)
        self.setFocus()

    def accept_pick(self) -> bool:
        accept = self._accept_pick
        if accept is None:
            return False
        self._reset_pick()
        accept()
        return True

    def cancel_pick(self) -> bool:
        if not self.picking:
            return False
        self._finish_pick(None)
        return True

    def _finish_pick(self, value):
        callback = self._pick_callback
        self._reset_pick()
        callback(value)

    def _reset_pick(self):
        self._pick_generation += 1
        self._pick_callback = None
        self._drag_pair = False
        self._drag_start_mm = None
        self._pressed_pick = None
        self._snap_query = None
        self._reference_ids = None
        self._reference_points = False
        self._reference_hits = False
        self._reference_filter = None
        self._reference_ambiguous = None
        self._accept_pick = None
        self._hover_pick = None
        self.clear_snap_marker()
        if self._pan_from is None:
            self.viewport().unsetCursor()

    def set_preview(self, geometries=(), *, fit=False, references=()):
        geometries = tuple(geometries)
        self._preview_points = tuple(_pt(g.location) for g in geometries if isinstance(g, DesignPoint))
        self._preview = tuple(drawing_path(g) for g in geometries if not isinstance(g, DesignPoint))
        self._preview_references = tuple(drawing_path(geometry) for geometry in references)
        if fit and (self._preview or self._preview_points):
            boxes = [path.boundingRect() for path in self._preview] + [
                QRectF(p, p) for p in self._preview_points]
            bounds = self._union_extents(boxes)
            visible = self._visible_scene()
            if visible is None or not visible.contains(bounds):
                self._fit_scene(bounds, record=False)
        self.viewport().update()

    def clear_command_preview(self):
        """Clear transient CAD overlays, not the frame, trace or selected items."""
        self.cancel_window_observation()
        self._end_directional_box()
        self._preview_points = ()
        self._preview = ()
        self._preview_references = ()
        self.node_guides = ()
        self._marked = ()
        self.set_selection_candidate_marks()
        self.clear_handoff_mark()
        self.clear_orthogonal_channel_mark()
        self.clear_snap_marker()
        self.viewport().update()

    def set_cam_preview(self, paths=(), travel=()):
        self._cam_paths = tuple(drawing_path(shape) for shape in paths)
        self._cam_travel = tuple(drawing_path(shape) for shape in travel)
        self.viewport().update()

    def mark_positions(self, points=()):
        self._marked = tuple(_pt(position) for position in points)
        self.viewport().update()

    def set_selection_candidate_marks(self, marks=()):
        """Overlay evidence in drawing millimeters; never add items or modify picking."""
        marks = tuple(marks)
        if marks != self.selection_candidate_marks:
            self.selection_candidate_marks = marks
            self.viewport().update()

    def set_handoff_mark(self, owner, entity_id, selection_index):
        item = self.items_by_id.get(entity_id)
        if item is None:
            return False
        # Reuse the displayed geometry; no new pickable scene item.
        self._handoff_owner = owner
        path = QPainterPath(item.pos()) if item.is_design_point else item.path()
        self.handoff_mark = (entity_id, selection_index, path)
        self.viewport().update()
        return True

    def clear_handoff_mark(self, owner=None):
        if owner is None or owner is self._handoff_owner:
            self._handoff_owner = None
            self.handoff_mark = None
            self.viewport().update()

    def set_orthogonal_channel_mark(self, owner, mark):
        """Display one geometric witness without creating pickable scene items."""
        self._orthogonal_channel_owner = owner
        self.orthogonal_channel_mark = mark
        self.viewport().update()

    def clear_orthogonal_channel_mark(self, owner=None):
        if self.orthogonal_channel_mark is not None and (owner is None or owner is self._orthogonal_channel_owner):
            self._orthogonal_channel_owner = None
            self.orthogonal_channel_mark = None
            self.viewport().update()

    def set_trace_image(self, image=None, transform=None, *, opacity=0.55, fit=False):
        bounds = transform.mapRect(QRectF(image.rect())) if image is not None else None
        changed_bounds = bounds != self._trace_image_bounds
        self._trace_image = image
        self._trace_image_transform = transform
        self._trace_image_bounds = bounds
        self._trace_opacity = opacity
        if changed_bounds:
            self._update_scene_rect()
        if fit and bounds is not None:
            self._fit_scene(bounds, record=False)
        self.viewport().update()

    def set_trace_paths(self, paths=()):
        self._trace_paths = tuple(paths)
        self.viewport().update()

    def set_layout_frame(self, minimum=None, maximum=None):
        self._frame = None if minimum is None else QRectF(_pt(minimum), _pt(maximum)).normalized()
        self._update_scene_rect()
        self.viewport().update()

    def _set_snap_marker(self, hit):
        if hit != self._snap_marker:
            self._snap_marker = hit
            self.viewport().update()

    def _record_capture(self, feedback):
        self._capture_feedback = feedback
        if not self._capture_timer.isActive():
            self._capture_timer.start(0)

    def clear_snap_marker(self):
        self._set_snap_marker(None)
        self._record_capture(None)

    def _world_position(self, viewport_position):
        scene_point = self._scene_position(viewport_position)
        return None if scene_point is None else (scene_point.x(), -scene_point.y())

    def _snap_at(self, point):
        if self._snap_query is None or point is None:
            return None
        return self._snap_query(point, SNAP_PIXELS / self.transform().m11())

    def _point_feedback(self, point):
        if self._pan_from is not None or point is None:
            return point
        owner, drawing, projection = self._pick_generation, self._drawing, self._projection()

        def current():
            return (owner == self._pick_generation and drawing is self._drawing
                    and projection == self._projection() and self._pan_from is None)

        hit = self._snap_at(point)
        if not current():
            return point
        snapped = tuple(hit["point_mm"]) if hit is not None else point
        if self._hover_pick is not None:
            self._hover_pick(snapped)
        if not current():
            return point
        self._set_snap_marker(hit)
        if self.point_picking:
            self._record_capture(hit if hit is not None else {"kind": "free", "point_mm": list(snapped)})
        return snapped

    def clear_pointer_feedback(self):
        self.clear_snap_marker()
        if self._hover_pick is not None:
            self._hover_pick(None)

    def _stroke_hits(self, viewport_position, reference_ids):
        position = viewport_position.toPoint()
        search = QRect(position - QPoint(4, 4), position + QPoint(4, 4))
        stroker = QPainterPathStroker()
        stroker.setWidth(8)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        # Same screen-space stroke test for specialised reference picking and
        # explicit candidate review. No bounding-box or fill-area approximation.
        hits = []
        for item in self.items(search):
            if not isinstance(item, ContourItem) or item.entity_id not in (reference_ids or ()):
                continue
            path = (item.deviceTransform(self.viewportTransform()).map(item.path()) if item.is_design_point
                    else self.mapFromScene(item.mapToScene(item.path())))
            if (item.text_report is not None and item.text_report["used_family"] is not None
                    and path.contains(viewport_position)) or stroker.createStroke(path).contains(viewport_position):
                hits.append(item.entity_id)
        return tuple(hits)

    def _reference_at(self, viewport_position):
        workpiece_point = self._world_position(viewport_position)
        if workpiece_point is None or self._current_view() is None:
            return None
        tolerance = SNAP_PIXELS / self.transform().m11()
        owner, drawing = self._pick_generation, self._drawing
        match, ambiguous, reference_ids = self._reference_filter, self._reference_ambiguous, self._reference_ids

        def current():
            return owner == self._pick_generation and drawing is self._drawing and self._pan_from is None

        # Collect only immutable IDs before invoking a caller's filter.
        hits = self._stroke_hits(viewport_position, reference_ids)
        if ambiguous is not None and len(hits) > 1:
            # Count all visible hits before application of role or lock filters.
            if current():
                ambiguous()
            return None
        for key in hits:
            if not current():
                return None
            accepted = match is None or match(key, workpiece_point, tolerance)
            if not current():
                return None
            if accepted:
                return key
        return None

    def render(self, drawing: Drawing, selection: tuple[str, ...], *, fit: bool):
        if selection != self._observed_selection:
            self._observed_selection = selection
            self._selection_serial += 1
            self._cancel_add_selection()
        if fit:
            self._cancel_add_selection()
        if drawing is not self._drawing:
            self.clear_command_preview()
            with QSignalBlocker(self.scene()):
                self.scene().clear()
                layers = {layer.name.casefold(): layer for layer in drawing.layers}
                self.items_by_id.clear()
                self._has_visible_design_points = False
                text_budget = 500_000  # bound native font geometry retained across the scene
                text_count = 0
                by_id = {e.id: e for e in drawing.entities} if drawing.dimensions or drawing.design_paints or any(isinstance(e.geometry, PathText) for e in drawing.entities) else {}
                for entity in drawing.entities:
                    layer = layers[entity.layer.casefold()]
                    if not layer.visible:
                        continue
                    aci = entity.color if 1 <= entity.color <= 255 else layer.color
                    item = ContourItem(entity, line_color(aci),
                                       available_text_elements=text_budget if text_count < 256 else 0,
                                       text_link_state=baseline_state(entity.geometry, by_id) if isinstance(entity.geometry, PathText) else "current")
                    if item.text_report is not None:
                        text_count += 1
                        text_budget -= item.path().elementCount()
                    self.scene().addItem(item)
                    self.items_by_id[entity.id] = item
                    if item.is_design_point:
                        self._has_visible_design_points = True
                self._design_topology = project_design_paints(
                    drawing.design_paints, by_id, self.items_by_id, self._design_topology)
                self._dimension_overlays = dimension_display.overlays(drawing, by_id, self.items_by_id)
                for entity_id in selection:
                    if entity_id in self.items_by_id:
                        self.items_by_id[entity_id].setSelected(True)
            self._drawing = drawing
            self._update_scene_rect()
        else:
            selected = set(selection)
            with QSignalBlocker(self.scene()):
                for item in self.scene().selectedItems():
                    if item.entity_id not in selected:
                        item.setSelected(False)
                for entity_id in selected:
                    if entity_id in self.items_by_id:
                        self.items_by_id[entity_id].setSelected(True)
        if fit:
            self.cancel_window_observation()
            self._view_history.clear()
            self._fit_scene(self._extents(), record=False)
        self._schedule_view()

    def _selection_changed(self):
        selected = {item.entity_id for item in self.scene().selectedItems()}
        if selected == set(self._observed_selection):
            return  # A native no-op must not reorder an explicitly ordered S28 selection.
        ordered = tuple(entity_id for entity_id in self.items_by_id if entity_id in selected)
        self._observed_selection = ordered
        self._selection_serial += 1
        self._cancel_add_selection()
        self.selection_updated.emit(list(ordered))

    def select_all(self):
        if self.picking:
            return
        with QSignalBlocker(self.scene()):
            for item in self.items_by_id.values():
                item.setSelected(True)
        self._selection_changed()

    @staticmethod
    def _union_extents(boxes):
        # QRectF.united skips null rectangles; point-only views must keep their locations.
        return QRectF(QPointF(min(b.left() for b in boxes), min(b.top() for b in boxes)),
                      QPointF(max(b.right() for b in boxes), max(b.bottom() for b in boxes)))

    @staticmethod
    def _item_extent(item):
        return QRectF(item.pos(), item.pos()) if item.is_design_point else item.sceneBoundingRect()

    def _extents(self) -> QRectF:
        boxes = ([self._item_extent(item) for item in self.items_by_id.values()] if self._has_visible_design_points
                 else [self.scene().itemsBoundingRect()] if self.items_by_id else [])
        boxes.extend(b for b in (self._frame, self._trace_image_bounds) if b is not None)
        return self._union_extents(boxes) if boxes else QRectF(-100, -80, 200, 160)

    def _viewport_size(self):
        return self.viewport().width(), self.viewport().height()

    def _viewport_center(self):
        w, h = self._viewport_size()
        return QPointF(w / 2, h / 2)

    def _projection(self):
        t = self.viewportTransform()
        return (t.m11(), t.m12(), t.m21(), t.m22(), t.dx(), t.dy(), *self._viewport_size())

    def _scene_position(self, pixel):
        inverse, ok = self.viewportTransform().inverted()
        if not ok:
            return None
        mapped = inverse.map(QPointF(pixel))
        if isfinite(mapped.x()) and isfinite(mapped.y()):
            return mapped
        return None

    def _current_view(self):
        t = self.viewportTransform()
        if t.m12() or t.m21() or t.m11() != t.m22() or t.m11() <= 0:
            return None
        center = self._scene_position(self._viewport_center())
        if center is None:
            return None
        result = ViewState((center.x(), center.y()), t.m11())
        return result if valid_state(result, self._viewport_size()) else None

    def _visible_scene(self):
        w, h = self._viewport_size()
        a, b = self._scene_position(QPointF()), self._scene_position(QPointF(w, h))
        if a is not None and b is not None and self._current_view() is not None:
            return QRectF(a, b).normalized()
        return None

    def view_summary(self):
        state, visible = self._current_view(), self._visible_scene()
        if state is None or visible is None:
            return None
        return {"center_mm": (state.center[0], -state.center[1]),
                "visible_bounds_mm": (visible.left(), -visible.bottom(), visible.right(), -visible.top()),
                "logical_pixels_per_mm": state.scale, "units": "mm",
                "can_previous": bool(self._view_history), "window_observation": self._window_view,
                "last_zoom_anchor": dict(self._last_zoom_anchor) if self._last_zoom_anchor is not None else None}

    def _schedule_view(self, *_):
        if hasattr(self, "_view_timer"):
            self._view_timer.start(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_view()

    def _publish_view(self):
        projection = self._projection()
        changed = projection != self._previous_projection
        self._previous_projection = projection
        if self._add_press is not None and projection != self._add_press[2]:
            self._cancel_add_selection()
        if changed and self._feedback_projection != projection:
            # Feedback computed at the old pixel is not a claim about the new view.
            # Do not clear a newer marker if a real mouse event arrived before the timer.
            self.clear_snap_marker()
            self._publish_position()
        self.view_changed.emit()

    def _publish_position(self, pixel=None, *, feedback=False):
        if pixel is not None:
            self._pointer = QPointF(pixel)
        pixel = self._pointer
        if pixel is None or not self.viewport().rect().contains(pixel.toPoint()):
            self.clear_snap_marker()
            self.position_cleared.emit()
            return
        point = self._world_position(pixel) if self._current_view() is not None else None
        if point is None:
            self.clear_snap_marker()
            self.position_cleared.emit()
            return
        if feedback and self.picking and self._pan_from is None:
            stamp = self._projection(), self._pick_generation, self._drawing
            point = self._point_feedback(point)
            if (stamp[0] != self._projection() or stamp[1] != self._pick_generation
                    or stamp[2] is not self._drawing):
                self._publish_position()
                return
            self._feedback_projection = stamp[0]
        else:
            self._feedback_projection = None
        self.position_updated.emit(*point)

    def _view_error(self):
        self.view_message.emit("当前范围或缩放超过二维视口可表示精度；保留原观察，图形不变。")
        return False

    @staticmethod
    def _same_view(a, b):
        return (a is not None and b is not None and isclose(a.scale, b.scale, rel_tol=1e-12)
                and hypot(a.center[0]-b.center[0], a.center[1]-b.center[1]) * b.scale <= 0.5)

    def _remember_view(self, before):
        now = self._current_view()
        if before is not None and now is not None and not self._same_view(before, now):
            if not self._view_history or not self._same_view(before, self._view_history[-1]):
                self._view_history.append(before)
                del self._view_history[:-32]
        self.view_changed.emit()

    def _apply_view(self, state, *, record=False, notify=True, anchor=None):
        if self._view_applying or state is None or not valid_state(state, self._viewport_size()):
            return self._view_error() if notify else False
        before = self._current_view()
        old_transform, old_rect = self.transform(), self.sceneRect()
        hbar, vbar = self.horizontalScrollBar(), self.verticalScrollBar()
        old_scroll = hbar.value(), vbar.value()
        if self._navigation_extents is None:
            self._navigation_extents = self._extents()
        extent = self._navigation_extents
        rect = scroll_bounds(state, self._viewport_size(), (extent.left(), extent.top(), extent.right(), extent.bottom()))
        x, y = state.center
        scale = state.scale
        self._view_applying = True
        try:
            # Translate the view matrix around the current scene center. The scene itself
            # remains at exact world coordinates, including all existing transient overlays.
            self.setSceneRect(QRectF(QPointF(*rect[:2]), QPointF(*rect[2:])))
            self.setTransform(QTransform(scale, 0, 0, scale, -x * scale, -y * scale))
            self.centerOn(QPointF(x, y))
            # Compensate for Qt's integer scrollbar truncation (0.5 px drift on odd viewport sizes).
            vp_center = self._viewport_center()
            mapped = self.viewportTransform().map(QPointF(x, y))
            rx, ry = vp_center.x() - mapped.x(), vp_center.y() - mapped.y()
            if abs(rx) <= 1.0 and abs(ry) <= 1.0 and (rx or ry):
                scroll = hbar.value(), vbar.value()
                self.setTransform(QTransform(scale, 0, 0, scale, -x * scale + rx, -y * scale + ry))
                hbar.setValue(scroll[0])
                vbar.setValue(scroll[1])
            actual = self._current_view()
            anchor_report = None
            anchor_ok = True
            if anchor is not None:
                point, pixel, kind = anchor
                projected = self.viewportTransform().map(point)
                error = hypot(projected.x()-pixel.x(), projected.y()-pixel.y())
                anchor_ok = isfinite(error) and error <= ANCHOR_ERROR_PX
                anchor_report = {"kind": kind, "world_mm": (point.x(), -point.y()),
                                 "viewport_px": (pixel.x(), pixel.y()), "error_px": error}
            if (actual is None or not anchor_ok or not isclose(actual.scale, scale, rel_tol=1e-12)
                    or hypot(actual.center[0]-x, actual.center[1]-y) * scale > ANCHOR_ERROR_PX):
                self.setTransform(old_transform)
                self.setSceneRect(old_rect)
                hbar.setValue(old_scroll[0])
                vbar.setValue(old_scroll[1])
                return self._view_error() if notify else False
        finally:
            self._view_applying = False
        self._last_zoom_anchor = anchor_report
        if before is not None and not self._same_view(before, self._current_view()):
            if self._pressed_pick is not None:
                self._pick_generation += 1
                self._pressed_pick = None
            if self._window_pressed is not None:
                self._window_generation += 1
                self._window_pressed = None
        if record:
            self._remember_view(before)
        self._publish_view()
        return True

    def _update_scene_rect(self):
        self._navigation_extents = self._extents()
        current = self._current_view()
        if current is None:
            return
        extent = self._navigation_extents
        bounds = scroll_bounds(current, self._viewport_size(),
                               (extent.left(), extent.top(), extent.right(), extent.bottom()))
        rect = QRectF(QPointF(*bounds[:2]), QPointF(*bounds[2:]))
        if rect == self.sceneRect():
            return
        # Ordinary geometry changes need only refresh the finite scroll envelope, not
        # rebase the view matrix. Retain existing exact transform on read-only workflows.
        mapped = self.transform().mapRect(rect)
        if all(isfinite(v) and abs(v) <= 3 * SCROLL_RADIUS_PX
               for v in (mapped.left(), mapped.top(), mapped.right(), mapped.bottom())):
            self.setSceneRect(rect)
            self.centerOn(QPointF(*current.center))
            after = self._current_view()
            if (after is not None and hypot(after.center[0]-current.center[0], after.center[1]-current.center[1])
                    * current.scale <= ANCHOR_ERROR_PX):
                self._publish_view()
                return
        self._apply_view(current, notify=False)

    @staticmethod
    def _fit_bounds(bounds):
        margin = max(bounds.width(), bounds.height(), 5) * 0.1
        return bounds.adjusted(-margin, -margin, margin, margin)

    def _fit_scene(self, bounds, *, record=True):
        target = self._fit_bounds(bounds)
        state = fit_state((target.left(), target.top(), target.right(), target.bottom()), self._viewport_size())
        return self._apply_view(state, record=record)

    def fit_all(self):
        return self._fit_scene(self._extents())

    def fit_dimension_review(self, key, reference_ids):
        """Private proof view: include the label only when representable. Main fit stays geometric."""
        row = next((row for row in self._dimension_overlays if row.id == key), None)
        items = [self.items_by_id[k] for k in reference_ids if k in self.items_by_id]
        boxes = [self._item_extent(item) for item in items]
        if row is not None:
            position = _pt(row.placement)
            boxes.append(QRectF(position, position))
        return bool(boxes and self._fit_scene(self._union_extents(boxes), record=False))

    def fit_selection(self):
        items = [item for item in self.items_by_id.values() if item.isSelected()]
        if not items:
            self.view_message.emit("选择观察需要至少一个可见选中对象。")
            return False
        return self._fit_scene(self._union_extents([self._item_extent(item) for item in items]))

    def previous_view(self):
        if not self._view_history:
            self.view_message.emit("没有更早的观察位置。")
            return False
        if self._apply_view(self._view_history[-1]):
            self._view_history.pop()
            self.view_changed.emit()
            return True
        return False

    def redraw_view(self):
        self.viewport().update()  # deliberately no model render, picker refresh or preview invalidation
        self._publish_view()

    def zoom(self, factor: float, *, anchor=None):
        before = self._current_view()
        if before is None or not isfinite(factor) or factor <= 0:
            return self._view_error()
        scale = min(MAX_SCALE, max(MIN_SCALE, before.scale * factor))
        if scale == before.scale:
            return False
        pixel = self._viewport_center() if anchor is None else QPointF(anchor)
        position = self._scene_position(pixel)
        if position is None:
            return self._view_error()
        desired = anchored_zoom(before, scale, (pixel.x(), pixel.y()), (position.x(), position.y()), self._viewport_size())
        return self._apply_view(desired, record=True,
                                anchor=(position, pixel, "center" if anchor is None else "cursor"))

    def wheelEvent(self, event):
        # Menu zoom uses the view center; wheel zoom explicitly fixes the event position.
        steps = max(-100, min(100, event.angleDelta().y() / 120))
        self._pointer = QPointF(event.position())
        if steps:
            self.zoom(1.2 ** steps, anchor=event.position())
        self._publish_position(event.position(), feedback=True)
        event.accept()

    def begin_window_observation(self):
        if self.picking or self._pan_from is not None:
            self.view_message.emit("正在取点或平移；请完成或取消当前取点后再开始窗口观察。")
            return False
        self._end_directional_box()
        self._window_generation += 1
        self._window_view = True
        self._window_first = self._window_hover = self._window_pressed = None
        self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        self.setFocus()
        self.view_message.emit("窗口观察：点第一角，再点对角。Esc 或右键退出。")
        self.view_changed.emit()
        return True

    def cancel_window_observation(self):
        if not self._window_view:
            return False
        self._window_generation += 1
        self._window_view = False
        self._window_first = self._window_hover = self._window_pressed = None
        if not self.picking and self._pan_from is None:
            self.viewport().unsetCursor()
        self.viewport().update()
        self.view_changed.emit()
        return True

    def _window_click(self, pixel):
        where = self._scene_position(pixel)
        if where is None:
            self._view_error()
            return
        if self._window_first is None:
            self._window_first = where
            self._window_hover = where
            self.view_message.emit("窗口观察：点对角。")
        else:
            bounds = QRectF(self._window_first, where).normalized()
            scale = self.transform().m11()
            if min(bounds.width(), bounds.height()) * scale < 2:
                self.view_message.emit("观察框太小，请重新指定第二角。")
                return
            if self._fit_scene(bounds):
                self._window_first = self._window_hover = None
                self.view_message.emit("窗口观察：可继续点第一角，Esc 或右键退出。")
        self.viewport().update()

    def _cancel_add_selection(self):
        if self._add_press is not None:
            self._add_press = None
            self._add_band.hide()
            self._consume_left_release = True

    def _add_is_current(self):
        if self._add_press is None:
            return False
        _, drawing, projection, serial = self._add_press
        return (drawing is self._drawing and serial == self._selection_serial
                and projection == self._projection() and self._current_view() is not None
                and not self.picking and not self._window_view and self._pan_from is None)

    def _finish_add_selection(self, position):
        active = self._add_is_current()
        pending = self._add_press
        self._cancel_add_selection()
        self._consume_left_release = False
        if not active:
            return
        start = pending[0]
        if (position - start).manhattanLength() < QApplication.startDragDistance():
            hits = [item for item in self.items(position) if isinstance(item, ContourItem)][:1]
        else:
            mode = (Qt.ItemSelectionMode.IntersectsItemShape if position.x() < start.x()
                    else Qt.ItemSelectionMode.ContainsItemShape)
            hits = [item for item in self.items(QRect(start, position).normalized(), mode)
                    if isinstance(item, ContourItem)]
        with QSignalBlocker(self.scene()):
            for item in hits:
                item.setSelected(True)
        self._selection_changed()

    def _end_directional_box(self):
        self._cancel_add_selection()
        if self._directional_box_start is not None:
            self._directional_box_start = None
            self.setRubberBandSelectionMode(Qt.ItemSelectionMode.ContainsItemShape)
            # A canceled native band must not resume on a held button in the next tool.
            if self.dragMode() == self.DragMode.RubberBandDrag:
                self.setDragMode(self.DragMode.NoDrag)
                self.setDragMode(self.DragMode.RubberBandDrag)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton and not self._window_view:
            self._window_eat_right = False
        if self._window_view and event.button() == Qt.MouseButton.RightButton:
            self._window_eat_right = True
            self.cancel_window_observation()
            self.view_message.emit("已退出窗口观察")
            event.accept()
            return
        if self._window_view and event.button() == Qt.MouseButton.LeftButton:
            self._consume_left_release = True
            self._window_pressed = self._window_generation if self._pan_from is None else None
            self._window_press_projection = self._projection()
            self._pressed_pick = None
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and (self.picking or self._pan_from is not None):
            self._consume_left_release = True
            self._drag_start_mm = self._world_position(event.position()) if self.picking and self._drag_pair else None
            self._pressed_pick = self._pick_generation if self._pan_from is None else None
            self._pressed_pick_projection = self._projection()
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._end_directional_box()
            # An interleaved pan also retires any in-flight snap/release callback,
            # without canceling the tool, its accepted points or its parameters.
            self._pick_generation += 1
            self._pressed_pick = None
            self._window_generation += 1
            self._window_pressed = None
            self._pan_from = event.position()
            self._pan_initial_view = self._current_view()
            self.clear_pointer_feedback()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._end_directional_box()
            self._consume_left_release = False
            modifiers = event.modifiers()
            if (modifiers & Qt.KeyboardModifier.ShiftModifier
                    and not modifiers & Qt.KeyboardModifier.ControlModifier):
                self._consume_left_release = True
                if self._current_view() is not None:
                    self._add_press = (event.position().toPoint(), self._drawing,
                                       self._projection(), self._selection_serial)
                    self.setFocus()
                event.accept()
                return
            if self._pan_from is None and not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                # Ctrl keeps Qt's existing additive containment gesture.
                self._directional_box_start = self.mapToScene(event.position().toPoint())
        super().mousePressEvent(event)

    def _pan_delta(self, delta):
        before = self._current_view()
        if before is None or not (delta.x() or delta.y()):
            return False
        target = ViewState((before.center[0] - delta.x()/before.scale,
                            before.center[1] - delta.y()/before.scale), before.scale)
        if not valid_state(target, self._viewport_size()):
            return self._view_error()
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        previous = h.value(), v.value()
        wanted = previous[0]-round(delta.x()), previous[1]-round(delta.y())
        if h.minimum() <= wanted[0] <= h.maximum() and v.minimum() <= wanted[1] <= v.maximum():
            # Keep native scrollbar semantics on ordinary drags, including existing V1 tests.
            h.setValue(wanted[0])
            v.setValue(wanted[1])
            after = self._current_view()
            if (after is not None and hypot(after.center[0]-target.center[0], after.center[1]-target.center[1])
                    * target.scale <= ANCHOR_ERROR_PX):
                self._last_zoom_anchor = None
                self._publish_view()
                return True
            h.setValue(previous[0])
            v.setValue(previous[1])
        # Only rebase when native scroll range is exhausted or cannot realize the drag.
        return self._apply_view(target)

    def mouseMoveEvent(self, event):
        if self._pan_from is not None:
            delta = event.position() - self._pan_from
            self._pan_delta(delta)
            self._pan_from = event.position()
        elif self._window_view:
            self._window_hover = self._scene_position(event.position())
            self.viewport().update()
            event.accept()
        elif self._add_press is not None:
            if not self._add_is_current() or not event.buttons() & Qt.MouseButton.LeftButton:
                self._cancel_add_selection()
            else:
                start = self._add_press[0]
                if (event.position().toPoint() - start).manhattanLength() >= QApplication.startDragDistance():
                    self._add_band.setGeometry(QRect(start, event.position().toPoint()).normalized())
                    self._add_band.show()
                else:
                    self._add_band.hide()
            event.accept()
        else:
            if self._directional_box_start is not None:
                if event.buttons() & Qt.MouseButton.LeftButton:
                    start = self.mapFromScene(self._directional_box_start)
                    mode = (Qt.ItemSelectionMode.IntersectsItemShape
                            if event.position().toPoint().x() < start.x()
                            else Qt.ItemSelectionMode.ContainsItemShape)
                    self.setRubberBandSelectionMode(mode)
                else:
                    self._end_directional_box()
            if self._consume_left_release and not self.picking and event.buttons() & Qt.MouseButton.LeftButton:
                event.accept()
            else:
                super().mouseMoveEvent(event)
        self._publish_position(event.position(), feedback=True)

    def mouseReleaseEvent(self, event):
        if self._window_eat_right and event.button() == Qt.MouseButton.RightButton:
            self._window_eat_right = False
            event.accept()
            return
        if self._window_view and event.button() == Qt.MouseButton.LeftButton:
            owner, self._window_pressed = self._window_pressed, None
            self._consume_left_release = False
            if (owner == self._window_generation and self._pan_from is None
                    and self._window_press_projection == self._projection()):
                self._window_click(event.position())
            event.accept()
            return
        if self._add_press is not None and event.button() == Qt.MouseButton.LeftButton:
            self._finish_add_selection(event.position().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and (
                self.picking or self._consume_left_release or self._pan_from is not None):
            event.accept()
            owner, self._pressed_pick = self._pressed_pick, None
            self._consume_left_release = False
            drawing = self._drawing

            def current():
                return (self.picking and owner == self._pick_generation
                        and drawing is self._drawing and self._pan_from is None
                        and self._pressed_pick_projection == self._projection())

            # Only a fresh press/release in the same pick generation can enter a point.
            if not current():
                return
            if self._reference_ids is None:
                point = self._world_position(event.position())
                if point is None or self._current_view() is None:
                    return
                if self._drag_pair:
                    if self._drag_start_mm is not None and current():
                        self._finish_pick((self._drag_start_mm,point))
                    return
                hit = self._snap_at(point)
                if current():
                    self._finish_pick(tuple(hit["point_mm"]) if hit is not None else point)
            elif self._reference_hits:
                # A one-shot overlap query is a list of exact hits, even if empty.
                # It has no effect on ordinary specialised single-reference picks.
                if self._world_position(event.position()) is None or self._current_view() is None:
                    return
                hits = set(self._stroke_hits(event.position(), self._reference_ids))
                if current():
                    self._finish_pick(tuple(key for key in self.items_by_id if key in hits))
            else:
                reference_id = self._reference_at(event.position())
                if reference_id is not None and current():
                    if self._reference_points:
                        where = self._world_position(event.position())
                        if where is not None and self._current_view() is not None:
                            self._finish_pick((reference_id, where, SNAP_PIXELS / self.transform().m11()))
                    else:
                        self._finish_pick(reference_id)
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = None
            self._remember_view(self._pan_initial_view)
            self._pan_initial_view = None
            self._publish_position(event.position())
            if self.picking or self._window_view:
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            else:
                self.viewport().unsetCursor()
            event.accept()
            return
        try:
            super().mouseReleaseEvent(event)
        finally:
            if event.button() == Qt.MouseButton.LeftButton:
                self._end_directional_box()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.cancel_window_observation():
            self.view_message.emit("已退出窗口观察")
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.accept_pick():
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.cancel_pick():
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event):
        if hasattr(self, "_window_view"):
            self.cancel_window_observation()
            self._pointer = None
            self._feedback_projection = None
            self.position_cleared.emit()
        super().hideEvent(event)

    def leaveEvent(self, event):
        self._pointer = None
        self._feedback_projection = None
        self.position_cleared.emit()
        self.clear_pointer_feedback()
        super().leaveEvent(event)

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        dimension_display.paint(painter, self._dimension_overlays)
        if self.node_guides:
            painter.save()
            pen = QPen(QColor("#234b86"), 1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            radius = 4 / abs(self.transform().m11())
            painter.setBrush(QColor("#e4eeff"))
            for anchor, pos, handle in self.node_guides:
                a, p = _pt(anchor), _pt(pos)
                if handle:
                    painter.drawLine(a,p)
                    painter.drawRect(QRectF(p.x()-radius,p.y()-radius,2*radius,2*radius))
                else:
                    painter.drawEllipse(p,radius,radius)
            painter.restore()
        if self._window_view and self._window_first is not None and self._window_hover is not None:
            painter.save()
            band = QPen(SELECTED_COLOR, 1.4, Qt.PenStyle.DashLine)
            band.setCosmetic(True)
            painter.setPen(band)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(self._window_first, self._window_hover).normalized())
            painter.restore()
        if self._trace_paths:
            painter.save()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for path, color, width in self._trace_paths:
                trace_pen = QPen(color, width)
                trace_pen.setCosmetic(True)
                painter.setPen(trace_pen)
                painter.drawPath(path)
            painter.restore()
        if self._cam_paths or self._cam_travel:
            painter.save()
            for paths, color, style in ((self._cam_travel, "#785695", Qt.PenStyle.DashLine),
                                        (self._cam_paths, "#00826d", Qt.PenStyle.SolidLine)):
                pen = QPen(QColor(color), 1.8, style)
                pen.setCosmetic(True)
                painter.setPen(pen)
                for path in paths:
                    painter.drawPath(path)
            painter.restore()
        if self._preview or self._preview_points or self._preview_references or self._frame or self._marked:
            painter.save()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if self._preview_references:
                pen = QPen(QColor("#ac5b14"), 2.2, Qt.PenStyle.DotLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                for path in self._preview_references:
                    painter.drawPath(path)
            pen = QPen(QColor("#0e8075"), 1.8, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            for path in self._preview:
                painter.drawPath(path)
            for location in self._preview_points:
                radius = 4 / self.transform().m11()
                painter.drawEllipse(location, radius, radius)
            if self._frame:
                painter.drawRect(self._frame)
            pen = QPen(QColor("#a33b31"), 1.6)
            pen.setCosmetic(True)
            painter.setPen(pen)
            radius = 5 / self.transform().m11()
            for point in self._marked:
                painter.drawEllipse(point, radius, radius)
            painter.restore()
        if self.orthogonal_channel_mark is not None:
            self._draw_orthogonal_channel_mark(painter)
        if self.selection_candidate_marks:
            self._draw_selection_candidate_marks(painter)
        if self.handoff_mark is not None:
            self._draw_handoff_mark(painter)
        if self._snap_marker is None:
            return
        center = _pt(self._snap_marker["point_mm"])
        radius = 5 / self.transform().m11()
        painter.save()
        pen = QPen(SELECTED_COLOR, 1.5)
        pen.setCosmetic(True)
        painter.setPen(pen)
        if self._snap_marker["kind"] == "endpoint":
            painter.drawRect(QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius))
        elif self._snap_marker["kind"] == "midpoint":
            marker = QPainterPath(center + QPointF(0, -radius))
            marker.lineTo(center + QPointF(radius, radius))
            marker.lineTo(center + QPointF(-radius, radius))
            marker.closeSubpath()
            painter.drawPath(marker)
        elif self._snap_marker["kind"] == "intersection":
            painter.drawLine(center + QPointF(-radius, -radius), center + QPointF(radius, radius))
            painter.drawLine(center + QPointF(radius, -radius), center + QPointF(-radius, radius))
        elif self._snap_marker["kind"] == "orthogonal":
            painter.drawEllipse(center, radius / 2, radius / 2)
            direction = (QPointF(radius * 1.5, 0) if self._snap_marker["orthogonal_axis"] == "horizontal"
                         else QPointF(0, radius * 1.5))
            painter.drawLine(center - direction, center + direction)
        else:
            painter.drawEllipse(center, radius, radius)
        painter.restore()

    def _draw_orthogonal_channel_mark(self, painter):
        status, (left, bottom, right, top), walls, center = self.orthogonal_channel_mark
        color, style = {
            "locally_closed": ("#af4019", Qt.PenStyle.DashLine),
            "candidate": ("#3458a2", Qt.PenStyle.DashDotLine),
            "unknown": ("#686575", Qt.PenStyle.DotLine),
        }[status]
        painter.save()
        pen = QPen(QColor(color), 1.5, style)
        pen.setCosmetic(True)
        painter.setPen(pen)
        # Only a provably closed band is shaded. The candidate rectangle
        # locates a checked open band, not an area proved to fit a cutter.
        shade = QColor(color)
        shade.setAlpha(35)
        painter.setBrush(shade if status == "locally_closed" else Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(_pt((left, top)), _pt((right, bottom))))
        pen = QPen(QColor(color), 3.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for a, b in walls:
            painter.drawLine(_pt(a), _pt(b))
        if center is not None:
            radius = 3.5 / self.transform().m11()
            painter.setBrush(QColor(color))
            painter.drawEllipse(_pt(center), radius, radius)
        painter.restore()

    def _draw_handoff_mark(self, painter):
        key, index, path = self.handoff_mark
        item = self.items_by_id.get(key)
        is_point = item is not None and item.is_design_point
        anchor = painter.worldTransform().map(item.pos() if is_point else path.boundingRect().topLeft())
        painter.save()
        pen = QPen(QColor("#8744bc"), 3.0, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.resetTransform()
        if is_point:
            painter.drawEllipse(anchor, 6, 6)
        painter.setPen(QColor("#62318e"))
        painter.drawText(anchor + QPointF(5, -16), f"复核 {index + 1}")
        painter.restore()

    def _draw_selection_candidate_marks(self, painter):
        # Match the row numbers even when several distinct IDs share one box.
        boxes = {}
        for _, drawing_index, bounds in self.selection_candidate_marks:
            boxes.setdefault(bounds, []).append(str(drawing_index + 1))
        transform = painter.worldTransform()
        view_scale = self.transform().m11()
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(QColor("#ad490d"), 1.6, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        for min_x, min_y, max_x, max_y in boxes:
            first, last = _pt((min_x, max_y)), _pt((max_x, min_y))
            if min_x < max_x and min_y < max_y:
                painter.drawRect(QRectF(first, last))
            elif first != last:
                painter.drawLine(first, last)
            else:
                radius = 4 / view_scale
                painter.drawEllipse(first, radius, radius)
        # Draw numbered tags in viewport pixels to stay legible when zoomed.
        painter.resetTransform()
        text_pen = QPen(QColor("#873d12"))
        painter.setPen(text_pen)
        for (min_x, _, _, max_y), numbers in boxes.items():
            painter.drawText(transform.map(_pt((min_x, max_y))) + QPointF(3, -4), " / ".join(numbers))
        painter.restore()

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, CANVAS_COLOR)
        scale = max(self.transform().m11(), 1e-10)
        spacing = 10 ** floor(log10(48 / scale))
        if spacing * scale < 14:
            spacing *= 5
        spacing = max(spacing, rect.width() / 180, rect.height() / 180)
        grid = QPen(GRID_COLOR, 1)
        grid.setCosmetic(True)
        painter.setPen(grid)
        for column in range(floor(rect.left() / spacing), ceil(rect.right() / spacing) + 1):
            x = column * spacing
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        for row in range(floor(rect.top() / spacing), ceil(rect.bottom() / spacing) + 1):
            y = row * spacing
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        axis = QPen(AXIS_COLOR, 1)
        axis.setCosmetic(True)
        painter.setPen(axis)
        if rect.left() <= 0 <= rect.right():
            painter.drawLine(QPointF(0, rect.top()), QPointF(0, rect.bottom()))
        if rect.top() <= 0 <= rect.bottom():
            painter.drawLine(QPointF(rect.left(), 0), QPointF(rect.right(), 0))
        if self._trace_image is not None and self._trace_opacity > 0:
            painter.save()
            painter.setOpacity(self._trace_opacity)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setWorldTransform(self._trace_image_transform, True)
            painter.drawImage(QPointF(), self._trace_image)
            painter.restore()
