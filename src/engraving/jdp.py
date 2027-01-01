"""Read the verified planar records in JDPaint 5.21 (0x5021) projects."""

from dataclasses import dataclass, field
from math import cos, degrees, dist, isclose, isfinite, pi, sin, tan, tau
import mmap
import os
from pathlib import Path
from struct import Struct
from typing import Callable, Iterator, TypeVar
from uuid import uuid4

from ezdxf.colors import DXF_DEFAULT_COLORS, int2rgb

from .document import Drawing, Entity, Layer, WorkbenchError
from .geometry import (MAX_BEZIER_POINTS, Arc, ArcSpan, BezierPath, Circle, Geometry, Point, Polyline, Vertex,
                       make_bezier_path, validate_extents)


_HEADER_SIZE = 0x118
_VERSION = 0x5021
_UINT16 = Struct("<H")
_UINT32 = Struct("<I")
_PAIR = Struct("<II")
_LAYER = Struct("<H6IHI32sI")
_OBJECT = Struct("<9I")
_LINE = Struct("<HHffHffH")
_ARC = Struct("<5f")
_CURVE_POINT = Struct("<ffH")
_FLOAT32 = Struct("<f")
_COMPOSITE_KIND = 1
_ROUND_KIND = 3
_LINE_SEGMENT = 1
_CURVE_SEGMENT = 3
_ARC_SEGMENT = 5
_VISIBLE = 0x04
_LOCKED = 0x10
_JOINT_TOLERANCE_MM = 0.005
_MAX_GAP_MM = 0.1
_CARDINAL_QUADRANTS = {
    _FLOAT32.unpack(_FLOAT32.pack(i * pi / 2))[0]: i for i in range(-4, 5)
}
_RADIAL = ((1, 0), (0, 1), (-1, 0), (0, -1))
_MAX_CARDINAL_DECODE_ERROR_MM = 0.00001
_MAX_REPORTED_LAYERS = 64
_MAX_REPORTED_ISSUES = 20
_MAX_REPORTED_ISSUE_TYPES = 32
JDP_BLOCKER_DEFAULT_PAGE = 20
JDP_BLOCKER_MAX_PAGE = 64
JDP_BLOCKER_MAX_OFFSET = 0xFFFFFFFF
JDP_LAYER_NAME_LIMIT = 32
# Aggregate per composite, not a format rule.
_MAX_CURVE_POINTS = MAX_BEZIER_POINTS
_MAX_INSPECT_SEGMENTS = 512
_T = TypeVar("_T")
_PALETTE = tuple((aci, int2rgb(color)) for aci, color in enumerate(DXF_DEFAULT_COLORS) if aci)


def _invalid(offset: int, message: str) -> WorkbenchError:
    error = WorkbenchError("INVALID_FILE", f"JDP 偏移 0x{offset:X}。{message}")
    error.offset = offset
    return error


class _JdpUnsupported(WorkbenchError):
    def __init__(self, offset: int, message: str, *, segment_type: int | None = None,
                 known_segment_type: int | None = None):
        super().__init__("UNSUPPORTED_GEOMETRY",
                         f"JDP 偏移 0x{offset:X}。{message}请在 JDPaint 中导出 R12 DXF。")
        self.offset = offset
        self.segment_type = segment_type
        self.known_segment_type = known_segment_type


def _unsupported(offset: int, message: str, *, segment_type: int | None = None,
                 known_segment_type: int | None = None) -> _JdpUnsupported:
    return _JdpUnsupported(offset, message, segment_type=segment_type, known_segment_type=known_segment_type)


@dataclass
class _Preflight:
    declared_layer_count: int = 0
    layer_count: int = 0
    object_count: int = 0
    readable_count: int = 0
    issue_count: int = 0
    unlisted_type_issue_count: int = 0
    issue_types: dict[tuple[str, int, int | None], int] = field(default_factory=dict)
    first_by_type: list[dict] = field(default_factory=list)
    layers: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)

    def layer(self, name: str, count: int, readable: int) -> None:
        self.layer_count += 1
        self.object_count += count
        self.readable_count += readable
        if len(self.layers) < _MAX_REPORTED_LAYERS:
            self.layers.append(dict(name=name, object_count=count, readable_count=readable,
                                    blocked_count=count - readable))

    def issue(self, error: _JdpUnsupported, category: str, **details) -> None:
        self.issue_count += 1
        key = (category, details["object_type"], error.segment_type)
        if key in self.issue_types:
            self.issue_types[key] += 1
        elif len(self.issue_types) < _MAX_REPORTED_ISSUE_TYPES:
            self.issue_types[key] = 1
            self.first_by_type.append(dict(category=category, segment_type=error.segment_type,
                                           offset=error.offset, **details))
        else:
            self.unlisted_type_issue_count += 1
        if len(self.issues) < _MAX_REPORTED_ISSUES:
            row = dict(category=category, code=error.code, offset=error.offset, message=str(error), **details)
            if error.segment_type is not None:
                row["segment_type"] = error.segment_type
            self.issues.append(row)

    def result(self) -> dict:
        return dict(format="JDP", jdp_version=f"0x{_VERSION:04X}", units="mm",
                    importable=self.issue_count == 0, declared_layer_count=self.declared_layer_count,
                    layer_count=self.layer_count, layers=self.layers,
                    omitted_layer_count=self.layer_count - len(self.layers),
                    object_count=self.object_count, readable_count=self.readable_count,
                    blocked_count=self.object_count - self.readable_count,
                    issue_count=self.issue_count, issues=self.issues,
                    omitted_issue_count=self.issue_count - len(self.issues),
                    issue_type_counts=[
                        dict(category=category, object_type=kind, segment_type=child, issue_count=count)
                        for (category, kind, child), count in self.issue_types.items()
                    ],
                    issue_type_first_examples=self.first_by_type,
                    unlisted_type_issue_count=self.unlisted_type_issue_count)


@dataclass
class _LayerBlockers:
    name: str
    offset: int
    limit: int
    object_count: int | None = None
    readable_count: int = 0
    blocked_count: int = 0
    records: list[dict] = field(default_factory=list)

    def record(self, index: int, start: int, end: int, kind: int, error: _JdpUnsupported) -> None:
        blocked_index = self.blocked_count
        self.blocked_count += 1
        if self.offset <= blocked_index < self.offset + self.limit:
            self.records.append(dict(
                object_index=index, parent_start=start, parent_end_exclusive=end,
                parent_length=end - start, issue_offset=error.offset,
                object_type=kind if kind in (_COMPOSITE_KIND, _ROUND_KIND) else None,
                segment_type=error.known_segment_type,
                code=error.code, message=str(error),
            ))

    def result(self) -> dict:
        if self.object_count is None:
            raise WorkbenchError("LAYER_NOT_FOUND", "未找到这个确切名称的原文件图层。")
        following = self.offset + len(self.records)
        return dict(format="JDP", jdp_version=f"0x{_VERSION:04X}", layer=self.name,
                    object_count=self.object_count, readable_count=self.readable_count,
                    blocked_count=self.blocked_count, offset=self.offset, limit=self.limit,
                    next_offset=following if following < self.blocked_count else None,
                    blockers=self.records)


def _read(layout: Struct, data: mmap.mmap | bytes, offset: int, limit: int) -> tuple:
    if offset < 0 or offset + layout.size > limit:
        raise _invalid(offset, "记录超出所在区段。")
    return layout.unpack_from(data, offset)


def _aci(color_ref: int, offset: int) -> int:
    if color_ref > 0xFFFFFF:
        raise _unsupported(offset, "未覆盖的颜色编码。")
    rgb = (color_ref & 0xFF, (color_ref >> 8) & 0xFF, color_ref >> 16)
    if rgb in ((0, 0, 0), (255, 255, 255)):
        return 7
    return min(_PALETTE, key=lambda row: dist(row[1], rgb))[0]


@dataclass(frozen=True, slots=True)
class _Segment:
    start: Point
    end: Point
    # Match project vertices on reload so a straight segment keeps its CAM hash.
    bulge: float = 0.0
    arc: ArcSpan | None = None
    source_angles_rad: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class _Composite:
    closed: bool
    segments: tuple[_Segment, ...]


@dataclass(frozen=True, slots=True)
class _Type3PointStream:
    # No semantic point roles are assigned by the 0x5021 framing alone.
    points: tuple[tuple[float, float, int], ...]


def _undecoded_curve(offset: int, message: str) -> _JdpUnsupported:
    return _unsupported(offset, message, segment_type=_CURVE_SEGMENT, known_segment_type=_CURVE_SEGMENT)


def _open_cubic_points(stream: _Type3PointStream, offset: int) -> BezierPath:
    count = len(stream.points)
    if count < 4 or count % 3 != 1:
        raise _undecoded_curve(offset + 2, "类型 3 点数不符合已确认的开放三次 Bézier 布局。")
    # Recognize complete storage patterns, not a universal meaning for any bit.
    # In both patterns, roles come from position: anchor, two handles, next anchor.
    uniform_interior, marked_anchors = True, True
    for i, (_, _, flag) in enumerate(stream.points):
        uniform_interior &= flag == (0 if i in (0, count - 1) else 2)
        marked_anchors &= flag == (1 if i == 0 else 0 if i == count - 1 or i % 3 else 2)
        if not (uniform_interior or marked_anchors):
            raise _undecoded_curve(offset + 4 + i * _CURVE_POINT.size + 8,
                                   "类型 3 点标记不符合已确认的组合，节点与控制点角色未确认。")
    points = tuple((x, y) for x, y, _ in stream.points)
    for i in range(3, count, 3):
        if points[i] == points[i - 3] or (i == count - 1 and points[i] == points[0]):
            raise _undecoded_curve(offset + 4 + i * _CURVE_POINT.size,
                                   "开放 Bézier 的相邻节点或首尾节点重合。")
    return make_bezier_path(points)


def _type3_points(data: mmap.mmap | bytes, start: int, end: int,
                  budget: int) -> tuple[_Type3PointStream, int]:
    count_offset = start + _UINT16.size
    count, = _read(_UINT16, data, count_offset, end)
    first = count_offset + _UINT16.size
    limit = first + count * _CURVE_POINT.size
    if count == 0:
        raise _invalid(count_offset, "类型 3 子段不含坐标记录。")
    if limit > end:
        raise _invalid(count_offset, "类型 3 子段点数超出父记录；点记录截断。")
    if count > budget:
        raise _unsupported(count_offset, f"同一复合对象的类型 3 点记录超过 {_MAX_CURVE_POINTS} 个。",
                           segment_type=_CURVE_SEGMENT, known_segment_type=_CURVE_SEGMENT)
    points = []
    for offset in range(first, limit, _CURVE_POINT.size):
        x, y, flag = _read(_CURVE_POINT, data, offset, limit)
        if not isfinite(x) or not isfinite(y):
            raise _invalid(offset, "类型 3 子段点坐标无效。")
        points.append((x, y, flag))
    return _Type3PointStream(tuple(points)), limit


def _arc_values(data: mmap.mmap | bytes, offset: int, limit: int) -> tuple[float, ...]:
    x, y, radius, start, end = _read(_ARC, data, offset, limit)
    if not all(isfinite(value) for value in (x, y, radius, start, end)) or radius <= 0:
        raise _invalid(offset, "圆弧坐标、角度或半径无效。")
    sweep = end - start
    if not 0 < abs(sweep) <= tau + 1e-6:
        raise _invalid(offset, "圆弧角度范围无效。")
    return x, y, radius, start, end


def _segment(data: mmap.mmap | bytes, offset: int, limit: int) -> tuple[_Segment, int]:
    kind, = _read(_UINT16, data, offset, limit)
    if kind == _LINE_SEGMENT:
        _, point_count, x, y, start_flags, dx, dy, end_flags = _read(_LINE, data, offset, limit)
        if (point_count, start_flags, end_flags) != (2, 0, 0):
            raise _unsupported(offset, "未覆盖的直线段记录。", known_segment_type=kind)
        if not all(isfinite(value) for value in (x, y, dx, dy)):
            raise _invalid(offset, "直线段坐标无效。")
        return _Segment((x, y), (dx, dy)), offset + _LINE.size
    if kind == _ARC_SEGMENT:
        x, y, radius, start, end = _arc_values(data, offset + _UINT16.size, limit)
        if isclose(abs(end - start), tau, rel_tol=0, abs_tol=1e-6):
            raise _unsupported(offset, "圆形子段须通过完整圆记录导入。", known_segment_type=kind)
        first = (x + radius * cos(start), y + radius * sin(start))
        last = (x + radius * cos(end), y + radius * sin(end))
        arc = ArcSpan((x, y), radius, degrees(min(start, end)) % 360, degrees(abs(end - start)))
        return _Segment(first, last, tan((end - start) / 4), arc, (start, end)), offset + _UINT16.size + _ARC.size
    raise _unsupported(offset, f"未支持的多段线子段类型 {kind}。", segment_type=kind)


def _exact_cardinal_outline(segments: tuple[_Segment, ...]) -> Polyline | None:
    """Decode an eight-segment convex ring only if its written lines prove each cardinal join."""
    if len(segments) != 8 or any(bool(s.arc) == bool(segments[i - 1].arc) for i, s in enumerate(segments)):
        return None
    corners = set()
    turns = set()
    radii = set()
    vertices = []
    for i, edge in enumerate(segments):
        arc = edge.arc
        if arc is None:
            vertices.append(Vertex(*edge.start))
            continue
        if edge.source_angles_rad is None:
            return None
        a, b = (_CARDINAL_QUADRANTS.get(value) for value in edge.source_angles_rad)
        if a is None or b is None or abs(b - a) != 1:
            return None
        turn = b - a
        before, after = segments[i - 1], segments[(i + 1) % 8]
        at_start, at_end = _RADIAL[a % 4], _RADIAL[b % 4]
        x, y = arc.center
        r = arc.radius
        start = (x + at_start[0] * r, y + at_start[1] * r)
        end = (x + at_end[0] * r, y + at_end[1] * r)
        if (start == end or any(c + r == c or c - r == c for c in arc.center)
                or before.end != start or after.start != end
                or max(dist(start, edge.start), dist(end, edge.end)) > _MAX_CARDINAL_DECODE_ERROR_MM):
            return None
        # Check recorded straight directions against both exact arc tangents.
        # Endpoint proximity alone would also accept a genuine skew or cusp.
        for line, (rx, ry) in ((before, at_start), (after, at_end)):
            lx, ly = line.end[0] - line.start[0], line.end[1] - line.start[1]
            tx, ty = -ry * turn, rx * turn
            if lx * ty - ly * tx != 0 or lx * tx + ly * ty <= 0:
                return None
        corners.add(a % 4)
        turns.add(turn)
        radii.add(r)
        vertices.append(Vertex(*start, tan(turn * pi / 8)))
    if len(corners) != 4 or len(turns) != 1 or len(radii) != 1:
        return None
    return Polyline(tuple(vertices), True)


def _composite_header(data: mmap.mmap | bytes, start: int, end: int) -> tuple[bool, int, int]:
    closed, count = _read(_PAIR, data, start, end)
    offset = start + _PAIR.size
    # Require space for each tag, then validate each tagged payload at its own
    # offset. A fixed minimum body size would mask where a child was truncated.
    if closed not in (0, 1) or not 1 <= count <= (end - offset) // _UINT16.size:
        raise _invalid(start, "多段线闭合值或子段数无效。")
    return bool(closed), count, offset


def _composite_parts(data: mmap.mmap | bytes, offset: int, end: int,
                     count: int) -> Iterator[tuple[int, int, int, _Segment | _Type3PointStream]]:
    remaining_points = _MAX_CURVE_POINTS
    for _ in range(count):
        start = offset
        kind, = _read(_UINT16, data, start, end)
        if kind == _CURVE_SEGMENT:
            segment, offset = _type3_points(data, start, end, remaining_points)
            remaining_points -= len(segment.points)
        else:
            segment, offset = _segment(data, start, end)
        yield kind, start, offset, segment
    if offset != end:
        raise _unsupported(offset, "多段线有未识别的附加记录。")


def _composite(data: mmap.mmap | bytes, start: int, end: int) -> tuple[Polyline | BezierPath, _Composite | None]:
    closed, count, offset = _composite_header(data, start, end)
    segments = []
    first_type3 = None
    for _, child_start, _, segment in _composite_parts(data, offset, end, count):
        if isinstance(segment, _Type3PointStream):
            if first_type3 is None:
                first_type3 = child_start, segment
        elif first_type3 is None:
            segments.append(segment)
    if first_type3 is not None:
        curve_start, curve = first_type3
        if closed or count != 1:
            raise _undecoded_curve(curve_start, "类型 3 只导入开放、仅含一个曲线子段的复合对象。")
        return _open_cubic_points(curve, curve_start), None
    raw = _Composite(closed, tuple(segments))
    if closed and (cardinal := _exact_cardinal_outline(raw.segments)) is not None:
        # The raw reader (084) still receives every original float and endpoint.
        return cardinal, raw
    if count == 1:
        segment = segments[0]
        return Polyline((Vertex(*segment.start, segment.bulge), Vertex(*segment.end)), closed), raw

    vertices = []
    for index, segment in enumerate(segments):
        if index or closed:
            previous = segments[index - 1]
            gap = dist(previous.end, segment.start)
            if gap > _MAX_GAP_MM:
                raise _unsupported(start, f"多段线子段间存在 {gap:.3f} mm 的间隙。")
            if gap > _JOINT_TOLERANCE_MM:
                # Keep both measured endpoints when the legacy primitives do not meet.
                vertices.append(Vertex(*previous.end))
        vertices.append(Vertex(*segment.start, segment.bulge))
    if not closed:
        vertices.append(Vertex(*segments[-1].end))
    if closed and vertices[0].xy == vertices[-1].xy and vertices[-1].bulge == 0:
        vertices.pop()
    return Polyline(tuple(vertices), closed), raw


def _object_header(data: mmap.mmap | bytes, offset: int, limit: int) -> tuple:
    fields = _read(_OBJECT, data, offset, limit)
    if not offset + _OBJECT.size < fields[1] <= limit:
        raise _invalid(offset, "对象结束位置无效。")
    return fields


def _drawable_object_header(data: mmap.mmap | bytes, offset: int, limit: int) -> tuple[int, int, int]:
    kind, end, _, flags, _, meta_first, meta_second, color, _ = _object_header(data, offset, limit)
    if not flags & _VISIBLE or flags & _LOCKED:
        raise _unsupported(offset, "独立对象带隐藏或锁定状态。")
    if (meta_first, meta_second) != (1, 1):
        raise _unsupported(offset, "未覆盖的对象属性。")
    return kind, end, color


def _inspect_curve_object(data: mmap.mmap | bytes, offset: int, limit: int, *,
                          allow_linear_arcs: bool = False) -> tuple[dict, int]:
    kind, end, color = _drawable_object_header(data, offset, limit)
    if kind != _COMPOSITE_KIND:
        raise _unsupported(offset, "指定对象不是包含类型 3 子段的复合对象。")
    closed, count, first = _composite_header(data, offset + _OBJECT.size, end)
    if count > _MAX_INSPECT_SEGMENTS:
        raise _unsupported(first, f"复合对象超过 {_MAX_INSPECT_SEGMENTS} 个可检查的子段。")
    rows = []
    curves = confirmed = 0
    for child_kind, start, stop, segment in _composite_parts(data, first, end, count):
        row = dict(segment_type=child_kind, start_offset=start, end_offset_exclusive=stop)
        if isinstance(segment, _Type3PointStream):
            curves += 1
            row["points"] = [dict(xy_mm=[x, y], flag_raw=flag) for x, y, flag in segment.points]
            if not closed:
                try:
                    path = _open_cubic_points(segment, start)
                except _JdpUnsupported as error:
                    row["semantics_issue_offset"] = error.offset
                else:
                    confirmed += 1
                    row["cubic_spans_mm"] = [[list(p) for p in span] for span in path.spans()]
        elif segment.arc is not None:
            row.update(center_mm=list(segment.arc.center), radius_mm=segment.arc.radius,
                       angles_rad=list(segment.source_angles_rad))
        else:
            row.update(start_mm=list(segment.start), end_mm=list(segment.end))
        rows.append(row)
    if not curves and not allow_linear_arcs:
        raise _unsupported(offset, "指定复合对象不含类型 3 子段。")
    _aci(color, offset + 28)
    result = dict(parent_start=offset, parent_end_exclusive=end, closed=closed, segments=rows,
                  curve_semantics=("no_type3" if not curves else "cubic_bezier" if confirmed == curves else "unverified"))
    if not allow_linear_arcs:
        result["importable"] = count == confirmed == 1
    return result, end


def _object(
    data: mmap.mmap | bytes, offset: int, limit: int, layer_name: str, layer_color: int,
    *, section_review=None
) -> tuple[Entity, int, _Composite | None]:
    kind, next_offset, color = _drawable_object_header(data, offset, limit)
    payload = offset + _OBJECT.size
    geometry: Geometry
    composite = None
    if kind == _COMPOSITE_KIND:
        try:
            geometry, composite = _composite(data, payload, next_offset)
        except _JdpUnsupported as error:
            if section_review is None or error.known_segment_type not in (_LINE_SEGMENT, _CURVE_SEGMENT):
                raise
            geometry = section_review.decode(data, payload, next_offset)
    elif kind == _ROUND_KIND:
        if next_offset != payload + _ARC.size:
            raise _unsupported(offset, "圆记录长度超出已验证范围。")
        x, y, radius, start, end = _arc_values(data, payload, next_offset)
        if isclose(abs(end - start), tau, rel_tol=0, abs_tol=1e-6):
            geometry = Circle((x, y), radius)
        else:
            first, last = sorted((start, end))
            geometry = Arc((x, y), radius, degrees(first), degrees(last))
    else:
        raise _unsupported(offset, f"未支持的二维对象类型 {kind}。")
    color = 256 if color == layer_color else _aci(color, offset + 28)
    try:
        validate_extents(geometry)
    except (ValueError, OverflowError) as error:
        raise _invalid(offset, "对象几何范围无效。") from error
    return Entity(uuid4().hex, geometry, layer_name, color), next_offset, composite


def _drawing(data: mmap.mmap | bytes, audit: _Preflight | None = None, *,
             layer_blockers: _LayerBlockers | None = None,
             inspect_curve: tuple[str, int] | None = None,
             select_layer: str | None = None,
             raw_composite: bool = False,
             require_visible_composite_layer: bool = False) -> Drawing | dict | _Composite | Geometry:
    diagnostic = audit is not None or layer_blockers is not None or inspect_curve is not None
    size = len(data)
    if size < _HEADER_SIZE or data[:8] != b"JDPAINT\0":
        raise _invalid(0, "文件签名或头部长度无效。")
    version, = _read(_UINT32, data, 0x14, size)
    if version != _VERSION:
        raise WorkbenchError(
            "UNSUPPORTED_JDP_VERSION", f"当前仅导入 JDPaint 5.21 的 0x5021 工程，文件版本为 0x{version:X}。"
            "请在对应版本的 JDPaint 中导出 R12 DXF。"
        )
    count_table, layer_table = _read(_PAIR, data, 0xE4, size)
    layer_section, next_section = _read(_PAIR, data, 0x24, size)
    if not _HEADER_SIZE <= layer_section == layer_table - _PAIR.size < layer_table < next_section <= count_table:
        raise _invalid(0x24, "二维图层区段位置无效。")
    count_entries, _ = _read(_PAIR, data, count_table, size)
    first_count = count_table + _PAIR.size
    if first_count + count_entries * _PAIR.size != size:
        raise _invalid(count_table, "对象统计表长度与文件字节数不一致。")
    for offset in range(first_count, size, _PAIR.size):
        count, kind = _read(_PAIR, data, offset, size)
        if count:
            error = _unsupported(offset, f"工程含其他模型或加工对象，类型 {kind}，数量 {count}。")
            if not diagnostic:
                raise error
            if audit is not None:
                audit.issue(error, "declared_extra_objects", object_type=kind, declared_count=count)
    section_type, linked_table = _read(_PAIR, data, layer_section, next_section)
    if section_type != 0 or linked_table != layer_table:
        raise _unsupported(layer_section, "未覆盖的二维模型区段。")
    layer_count, = _read(_UINT32, data, layer_table, next_section)
    offset = layer_table + _UINT32.size
    if layer_count > (next_section - offset) // _LAYER.size:
        raise _invalid(layer_table, "图层数量超出区段长度。")

    if audit is not None:
        audit.declared_layer_count = layer_count
    layers: dict[str, Layer] = {}
    entities = []
    selected_count = 0
    selected_shape = None
    curve_layer_found = False
    curve_report = None
    for _ in range(layer_count):
        layer_start = offset
        _, _, flags, _, meta_first, meta_second, color, index, _, raw_name, count = _read(
            _LAYER, data, offset, next_section
        )
        if (meta_first, meta_second) != (1, 1):
            raise _unsupported(offset, "未覆盖的图层属性。")
        try:
            name = raw_name.split(b"\0", 1)[0].decode("gbk")
        except UnicodeError as error:
            raise _invalid(offset + 32, "图层名称编码无效。") from error
        if not name and not count:
            # JDPaint appends an empty unnamed layer slot alongside imported named layers.
            offset += _LAYER.size
            continue
        selected = layer_blockers if layer_blockers is not None and name == layer_blockers.name else None
        # Compare the recorded name before assigning a display label to an unnamed layer.
        selected_source_name = select_layer is not None and name == select_layer
        curve_here = inspect_curve is not None and name == inspect_curve[0]
        curve_layer_found |= curve_here
        if selected_source_name and require_visible_composite_layer and not flags & _VISIBLE:
            raise WorkbenchError("COMPARE_HIDDEN_LAYER", "JDP 指定图层不可见。")
        name = name or f"图层{index}"
        key = name.casefold()
        if key in layers:
            raise _unsupported(offset, "图层名称重复。")
        layers[key] = Layer(name, _aci(color, offset + 22), off=not flags & _VISIBLE,
                            locked=bool(flags & _LOCKED))
        offset += _LAYER.size
        if count > (next_section - offset) // _OBJECT.size:
            raise _invalid(layer_start + 64, "对象数量超出图层区段。")
        readable = 0
        for object_index in range(count):
            if curve_here and object_index == inspect_curve[1]:
                curve_report, offset = _inspect_curve_object(data, offset, next_section)
                continue
            try:
                entity, offset, composite = _object(data, offset, next_section, name, color)
            except _JdpUnsupported as error:
                if not diagnostic:
                    raise
                # Resume at the validated parent end. A child with unknown framing
                # makes the whole object unreadable; never seek through its payload.
                kind, end, *_ = _object_header(data, offset, next_section)
                if audit is not None:
                    audit.issue(error, "blocked_object", layer=name, object_type=kind)
                if selected is not None:
                    selected.record(object_index, offset, end, kind, error)
                offset = end
            else:
                if selected_source_name:
                    selected_count += 1
                    selected_shape = composite if raw_composite else entity.geometry
                if not diagnostic and select_layer is None:
                    entities.append(entity)
                readable += 1
        if audit is not None:
            audit.layer(name, count, readable)
        if selected is not None:
            selected.object_count = count
            selected.readable_count = readable
    if offset != next_section:
        raise _unsupported(offset, "二维图层之后有未识别的记录。")
    if inspect_curve is not None:
        if not curve_layer_found:
            raise WorkbenchError("LAYER_NOT_FOUND", "未找到这个确切名称的原文件图层。")
        if curve_report is None:
            raise WorkbenchError("OBJECT_NOT_FOUND", "指定原文件图层没有这个顶层对象序号。")
        return dict(format="JDP", jdp_version=f"0x{_VERSION:04X}", units="mm",
                    layer=inspect_curve[0], object_index=inspect_curve[1], **curve_report)
    if layer_blockers is not None:
        return layer_blockers.result()
    if audit is not None:
        return audit.result()
    if select_layer is not None:
        if selected_count != 1:
            raise WorkbenchError("COMPARE_ENTITY_COUNT", "JDP 指定图层必须恰有一个实体。")
        if selected_shape is None:
            raise WorkbenchError("COMPARE_ROUNDED_RECTANGLE", "JDP 指定图层的实体必须是闭合复合轮廓。")
        return selected_shape
    layers.setdefault("0", Layer("0"))
    return Drawing(tuple(layers.values()), tuple(entities))


def _load(path: Path, source_unit: str | None, reader: Callable[[mmap.mmap], _T]) -> _T:
    path = Path(path)
    if path.suffix.lower() != ".jdp":
        raise WorkbenchError("INVALID_FILE", "请选择 .jdp 文件。")
    if source_unit is not None and (not isinstance(source_unit, str) or source_unit.lower() != "mm"):
        raise WorkbenchError("UNIT_MISMATCH", "此版本的 JDP 二维坐标使用毫米。")
    try:
        with path.open("rb") as source:
            if os.fstat(source.fileno()).st_size < _HEADER_SIZE:
                raise _invalid(0, "文件头不完整。")
            with mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
                return reader(data)
    except FileNotFoundError as error:
        raise WorkbenchError("FILE_NOT_FOUND", f"找不到文件 {path.name}。") from error
    except (OSError, ValueError) as error:
        raise WorkbenchError("INVALID_FILE", f"无法读取 JDP 文件 {path.name}。") from error


def read_jdp(path: Path, source_unit: str | None = None) -> Drawing:
    """Read one supported millimetre JDP. Return a drawing only after full validation."""
    return _load(path, source_unit, _drawing).with_import_source(
        "jdp", "mm", "explicit" if source_unit is not None else "known_format")


def _read_selected_geometry(path: Path, layer: str) -> Geometry:
    """Strictly validate the full JDP and select one shape by original layer name."""
    return _load(path, "mm", lambda data: _drawing(data, select_layer=layer))


def _read_selected_composite(path: Path, layer: str, *, snapshot: bytes | None = None,
                             require_visible_layer: bool = False) -> _Composite:
    """Strictly read all records, but return the chosen raw segment geometry before join normalization."""
    def parse(data):
        return _drawing(data, select_layer=layer, raw_composite=True,
                        require_visible_composite_layer=require_visible_layer)

    return parse(snapshot) if snapshot is not None else _load(path, "mm", parse)


def preflight_jdp(path: Path, source_unit: str | None = None) -> dict:
    """Count individually readable top-level records without importing them."""
    return _load(path, source_unit, lambda data: _drawing(data, _Preflight()))


def inspect_jdp_layer_blockers(path: Path, layer: str, *, offset: int = 0,
                               limit: int = JDP_BLOCKER_DEFAULT_PAGE) -> dict:
    """Locate blocked top-level records of one explicitly named 0x5021 layer, without importing."""
    if type(layer) is not str or not 1 <= len(layer) <= JDP_LAYER_NAME_LIMIT or "\0" in layer:
        raise WorkbenchError("INVALID_ARGUMENT", "请提供 1 至 32 个字符、无 NUL 的确切图层名称。")
    if type(offset) is not int or not 0 <= offset <= JDP_BLOCKER_MAX_OFFSET:
        raise WorkbenchError("INVALID_ARGUMENT", "阻塞记录偏移须为 0 至 4294967295 的整数。")
    if type(limit) is not int or not 1 <= limit <= JDP_BLOCKER_MAX_PAGE:
        raise WorkbenchError("INVALID_ARGUMENT", "阻塞记录页大小须为 1 至 64 的整数。")
    return _load(path, None, lambda data: _drawing(data, layer_blockers=_LayerBlockers(layer, offset, limit)))


def inspect_jdp_curve_record(path: Path, layer: str, object_index: int) -> dict:
    """Read one exact composite's stored curve rows, not a drawing or a toolpath."""
    if type(layer) is not str or not 1 <= len(layer) <= JDP_LAYER_NAME_LIMIT or "\0" in layer:
        raise WorkbenchError("INVALID_ARGUMENT", "请提供 1 至 32 个字符、无 NUL 的确切图层名称。")
    if type(object_index) is not int or not 0 <= object_index <= JDP_BLOCKER_MAX_OFFSET:
        raise WorkbenchError("INVALID_ARGUMENT", "顶层对象序号须为 0 至 4294967295 的整数。")
    return _load(path, None, lambda data: _drawing(data, inspect_curve=(layer, object_index)))
