"""Qt rendering and selection for the workbench canvas."""

from math import ceil, floor, log10

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Signal, Qt, QSignalBlocker
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsScene, QGraphicsView

from .document import Drawing
from .geometry import Arc, BezierPath, Circle, Line, Polyline, arc_span, bulge_span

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
    def __init__(self, item, color: QColor):
        super().__init__(drawing_path(item.geometry))
        self.entity_id = item.id
        self.color = color
        self.setFlag(self.GraphicsItemFlag.ItemIsSelectable)
        pen = QPen(color, 0.9)
        pen.setCosmetic(True)
        self.setPen(pen)

    def paint(self, painter, option, widget=None):
        painter.setPen(QPen(SELECTED_COLOR, 2.0) if self.isSelected() else self.pen())
        if self.isSelected():
            pen = painter.pen()
            pen.setCosmetic(True)
            painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self.path())


class Canvas(QGraphicsView):
    selection_updated = Signal(list)
    position_updated = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.setObjectName("canvas")
        self.setAccessibleName("二维图形画布")
        self.setScene(QGraphicsScene(self))
        self.scene().selectionChanged.connect(self._selection_changed)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(self.DragMode.RubberBandDrag)
        self.setRubberBandSelectionMode(Qt.ItemSelectionMode.ContainsItemShape)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(self.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.items_by_id: dict[str, ContourItem] = {}
        self._drawing = None
        self._pan_from = None
        self._directional_box_start = None
        self._pick_callback = None
        self._pick_generation = 0
        self._pressed_pick = None
        self._consume_left_release = False
        self._snap_query = None
        self._reference_ids = None
        self._reference_points = False
        self._reference_filter = None
        self._reference_ambiguous = None
        self._snap_marker = None
        self._accept_pick = None
        self._hover_pick = None
        self._preview = ()
        self._preview_references = ()
        self._cam_paths = ()
        self._cam_travel = ()
        self._marked = ()
        self.selection_candidate_marks = ()
        self.orthogonal_channel_mark = None
        self._orthogonal_channel_owner = None
        self._frame = None
        self._trace_image = None
        self._trace_image_transform = None
        self._trace_image_bounds = None
        self._trace_opacity = 0.55
        self._trace_paths = ()

    @property
    def picking(self) -> bool:
        return self._pick_callback is not None

    @property
    def pick_generation(self) -> int:
        return self._pick_generation

    def begin_pick(self, callback, *, snap_query=None, reference_ids=None, reference_points=False,
                   reference_filter=None, reference_ambiguous=None, accept=None, hover=None):
        self._end_directional_box()
        self._pick_generation += 1
        self.clear_snap_marker()
        self._pick_callback = callback
        self._pressed_pick = None
        self._snap_query = snap_query
        self._reference_ids = reference_ids
        self._reference_points = reference_points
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
        self._pressed_pick = None
        self._snap_query = None
        self._reference_ids = None
        self._reference_points = False
        self._reference_filter = None
        self._reference_ambiguous = None
        self._accept_pick = None
        self._hover_pick = None
        self._set_snap_marker(None)
        if self._pan_from is None:
            self.viewport().unsetCursor()

    def set_preview(self, geometries=(), *, fit=False, references=()):
        self._preview = tuple(drawing_path(geometry) for geometry in geometries)
        self._preview_references = tuple(drawing_path(geometry) for geometry in references)
        if fit and self._preview:
            bounds = self._preview[0].boundingRect()
            for path in self._preview[1:]:
                bounds = bounds.united(path.boundingRect())
            if not self.viewport().rect().contains(self.mapFromScene(bounds).boundingRect()):
                target = self._fit_bounds(bounds)
                self.setSceneRect(self.sceneRect().united(target))
                self.fitInView(target, Qt.AspectRatioMode.KeepAspectRatio)
        self.viewport().update()

    def clear_command_preview(self):
        """Clear transient CAD overlays, not the frame, trace or selected items."""
        self._end_directional_box()
        self._preview = ()
        self._preview_references = ()
        self._marked = ()
        self.set_selection_candidate_marks()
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
            self.fitInView(self._fit_bounds(bounds), Qt.AspectRatioMode.KeepAspectRatio)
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

    def clear_snap_marker(self):
        self._set_snap_marker(None)

    def _world_position(self, viewport_position):
        scene_point = self.viewportTransform().inverted()[0].map(viewport_position)
        return (scene_point.x(), -scene_point.y())

    def _snap_at(self, point):
        if self._snap_query is None:
            return None
        return self._snap_query(point, SNAP_PIXELS / self.transform().m11())

    def _point_feedback(self, point):
        if self._pan_from is not None:
            return point
        owner, drawing = self._pick_generation, self._drawing
        hit = self._snap_at(point)
        if owner != self._pick_generation or drawing is not self._drawing or self._pan_from is not None:
            return point
        self._set_snap_marker(hit)
        snapped = tuple(hit["point_mm"]) if hit is not None else point
        if self._hover_pick is not None:
            self._hover_pick(snapped)
        return snapped if owner == self._pick_generation and drawing is self._drawing else point

    def clear_pointer_feedback(self):
        self.clear_snap_marker()
        if self._hover_pick is not None:
            self._hover_pick(None)

    def _reference_at(self, viewport_position):
        position = viewport_position.toPoint()
        search = QRect(position - QPoint(4, 4), position + QPoint(4, 4))
        stroker = QPainterPathStroker()
        stroker.setWidth(8)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        workpiece_point = self._world_position(viewport_position)
        tolerance = SNAP_PIXELS / self.transform().m11()
        owner, drawing = self._pick_generation, self._drawing
        match, ambiguous, reference_ids = self._reference_filter, self._reference_ambiguous, self._reference_ids

        def current():
            return owner == self._pick_generation and drawing is self._drawing and self._pan_from is None

        # Qt items become invalid when a callback opens or redraws a document.
        # Collect only their immutable IDs before invoking any caller's filter.
        hits = []
        for item in self.items(search):
            if not isinstance(item, ContourItem) or item.entity_id not in (reference_ids or ()):
                continue
            path = self.mapFromScene(item.mapToScene(item.path()))
            if stroker.createStroke(path).contains(viewport_position):
                hits.append(item.entity_id)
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
        if drawing is not self._drawing:
            self.clear_command_preview()
            with QSignalBlocker(self.scene()):
                self.scene().clear()
                layers = {layer.name.casefold(): layer for layer in drawing.layers}
                self.items_by_id.clear()
                for entity in drawing.entities:
                    layer = layers[entity.layer.casefold()]
                    if not layer.visible:
                        continue
                    aci = entity.color if 1 <= entity.color <= 255 else layer.color
                    item = ContourItem(entity, line_color(aci))
                    self.scene().addItem(item)
                    self.items_by_id[entity.id] = item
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
            self.fit_all()

    def _selection_changed(self):
        selected = {item.entity_id for item in self.scene().selectedItems()}
        self.selection_updated.emit([entity_id for entity_id in self.items_by_id if entity_id in selected])

    def select_all(self):
        if self.picking:
            return
        with QSignalBlocker(self.scene()):
            for item in self.items_by_id.values():
                item.setSelected(True)
        self._selection_changed()

    def _extents(self) -> QRectF:
        bounds = self.scene().itemsBoundingRect() if self.items_by_id else None
        for extra in (self._frame, self._trace_image_bounds):
            if extra is not None:
                bounds = extra if bounds is None else bounds.united(extra)
        return bounds if bounds is not None else QRectF(-100, -80, 200, 160)

    def _update_scene_rect(self):
        extents = self._extents()
        margin = max(extents.width(), extents.height(), 100)
        self.setSceneRect(extents.adjusted(-margin, -margin, margin, margin))

    @staticmethod
    def _fit_bounds(bounds):
        margin = max(bounds.width(), bounds.height(), 5) * 0.1
        return bounds.adjusted(-margin, -margin, margin, margin)

    def fit_all(self):
        self.fitInView(self._fit_bounds(self._extents()), Qt.AspectRatioMode.KeepAspectRatio)

    def zoom(self, factor: float):
        scale = self.transform().m11()
        if 0.00001 <= scale * factor <= 10000:
            self.scale(factor, factor)

    def wheelEvent(self, event):
        self.zoom(1.2 ** (event.angleDelta().y() / 120))
        if self.picking and self._pan_from is None:
            self._point_feedback(self._world_position(event.position()))
        event.accept()

    def _end_directional_box(self):
        if self._directional_box_start is not None:
            self._directional_box_start = None
            self.setRubberBandSelectionMode(Qt.ItemSelectionMode.ContainsItemShape)
            # A canceled native band must not resume on a held button in the next tool.
            if self.dragMode() == self.DragMode.RubberBandDrag:
                self.setDragMode(self.DragMode.NoDrag)
                self.setDragMode(self.DragMode.RubberBandDrag)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and (self.picking or self._pan_from is not None):
            self._consume_left_release = True
            self._pressed_pick = self._pick_generation if self._pan_from is None else None
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._end_directional_box()
            # An interleaved pan also retires any in-flight snap/release callback,
            # without canceling the tool, its accepted points or its parameters.
            self._pick_generation += 1
            self._pressed_pick = None
            self._pan_from = event.position()
            self.clear_pointer_feedback()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._consume_left_release = False
            self._end_directional_box()
            if self._pan_from is None and not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                # Ctrl keeps Qt's existing additive containment gesture.
                self._directional_box_start = self.mapToScene(event.position().toPoint())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pan_from is not None:
            delta = event.position() - self._pan_from
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - round(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - round(delta.y()))
            self._pan_from = event.position()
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
        point = self._world_position(event.position())
        if self.picking and self._pan_from is None:
            point = self._point_feedback(point)
        self.position_updated.emit(*point)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and (
                self.picking or self._consume_left_release or self._pan_from is not None):
            event.accept()
            owner, self._pressed_pick = self._pressed_pick, None
            self._consume_left_release = False
            drawing = self._drawing

            def current():
                return (self.picking and owner == self._pick_generation
                        and drawing is self._drawing and self._pan_from is None)

            # Only a fresh press/release in the same pick generation can enter a point.
            if not current():
                return
            if self._reference_ids is None:
                point = self._world_position(event.position())
                hit = self._snap_at(point)
                if current():
                    self._finish_pick(tuple(hit["point_mm"]) if hit is not None else point)
            else:
                reference_id = self._reference_at(event.position())
                if reference_id is not None and current():
                    if self._reference_points:
                        where = self._world_position(event.position())
                        self._finish_pick((reference_id, where, SNAP_PIXELS / self.transform().m11()))
                    else:
                        self._finish_pick(reference_id)
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = None
            if self.picking:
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
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.accept_pick():
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.cancel_pick():
            event.accept()
            return
        super().keyPressEvent(event)

    def leaveEvent(self, event):
        self.clear_pointer_feedback()
        super().leaveEvent(event)

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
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
        if self._preview or self._preview_references or self._frame or self._marked:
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

