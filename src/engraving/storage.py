"""Read supported DXF geometry and commit project files atomically."""

from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from hashlib import file_digest, sha256
from io import StringIO
import json
from math import isfinite, tau
import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import NamedTuple
from uuid import uuid4

import ezdxf
from ezdxf import units
from ezdxf.filemanagement import dxf_stream_info
from ezdxf.lldxf.const import DXFError, POLYLINE_CLOSED, POLYLINE_GENERATE_LINETYPE_PATTERN

from .document import (
    MAX_PROJECT_METADATA_ROWS, PROJECT_UNITS, CamOperation, Drawing, DrawingGroup, DrawingSource,
    Entity, KeepoutReliefOperation, LReliefOperation, Layer, ReliefOperation, SavedMixedRecipePairPlan,
    RoughBallReliefOperation, TwoToolReliefOperation, WorkbenchError, validate_project_metadata,
)
from . import file_exchange, spatial_design
from . import capsule_contour_plan, convex_line_contour_plan, engraving_recipe_pair_preset, mixed_recipe_pair_plan, rectangle_contour_plan, split_convex_recipe_pair_plan
from . import design_paint, dimension_records, r12_source_index, r12_trace_plan
from .path_text import PathText
from .height_grid import MAX_HEIGHT_GRIDS, read_grid_rows
from .machining_setup import check_geometry as check_setup_geometry, check_shared_identities, normalize as normalize_machining_setup
from .dxf_blocks import (
    BLOCK_TYPES, MAX_BLOCK_ENTITIES, MAX_BLOCK_POLYLINE_VERTICES, MAX_EXPANDED_ENTITIES,
    MAX_EXPANDED_VERTICES, MAX_MODELSPACE_ENTITIES, BlockPlacement, block_definition, millimetre_factor,
)
from .dxf_ellipse import (
    MAX_FILE_ELLIPSE_VERTICES, checked_ellipse_tolerance, ellipse_arc_polyline, ellipse_parameters, ellipse_polyline,
)
from .dxf_spline import MAX_FILE_SPLINE_VERTICES, checked_tolerance, cubic_polyline
from .geometry import (
    Arc, BezierPath, CurveChain, Circle, DesignPoint, EditableText, Ellipse, Geometry, Line, Polyline, Vertex, arc_span, bulge_span, geometry_from_dict, number,
    positive_radius, validate_extents,
)

UNIT_CODES = {"mm": 4, "cm": 5, "m": 6, "in": 1, "ft": 2}
PLANAR_TYPES = {"POINT", "LINE", "CIRCLE", "ARC", "POLYLINE", "LWPOLYLINE"}
_R12_PLANAR_POLYLINE_FLAGS = POLYLINE_CLOSED | POLYLINE_GENERATE_LINETYPE_PATTERN


def _input_file(path: Path, suffix: str) -> None:
    if not path.name.lower().endswith(suffix):
        raise WorkbenchError("INVALID_FILE", f"请选择 {suffix} 文件。")
    if not path.is_file():
        raise WorkbenchError("FILE_NOT_FOUND", f"找不到文件 {path.name}。")


def _display_color(value: object, *, layer: bool = False) -> int:
    minimum, maximum = (1, 255) if layer else (0, 256)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("ACI 色号超出范围。")
    return value


def _scale(document, source_unit: str | None) -> float:
    file_unit = document.header.get("$INSUNITS", 0)
    explicit = UNIT_CODES.get(source_unit.lower()) if isinstance(source_unit, str) else None
    if source_unit is not None and explicit is None:
        raise WorkbenchError("UNIT_REQUIRED", "请选择毫米、厘米、米、英寸或英尺。")
    if not file_unit and explicit is None:
        raise WorkbenchError("UNIT_REQUIRED", "DXF 缺少单位。请明确选择来源单位。")
    if file_unit and explicit is not None and file_unit != explicit:
        raise WorkbenchError("UNIT_MISMATCH", "所选单位与 DXF 文件标注的单位不同。")
    try:
        return millimetre_factor(file_unit or explicit)
    except (TypeError, ValueError, KeyError, IndexError, ZeroDivisionError) as error:
        raise WorkbenchError("UNIT_REQUIRED", "无法换算 DXF 标注的单位。") from error


def _mapped_xy(x, y, scale: float, placement: BlockPlacement | None) -> tuple[float, float]:
    if placement is None:
        return number(x * scale), number(y * scale)
    return placement.xy_mm(x, y, scale)


def _xy(vector, scale: float, placement: BlockPlacement | None = None, *, exact_plane: bool = False) -> tuple[float, float]:
    bound = 0 if exact_plane or placement is not None else 1e-9
    if abs(number(vector.z)) > bound:
        raise ValueError("含非零 Z 坐标。")
    return _mapped_xy(vector.x, vector.y, scale, placement)


def _check_block_geometry(geometry: Geometry, *, scaled: bool) -> None:
    def radius_collapsed(center, radius) -> bool:
        # A nonzero radius must have a distinct extent in both XY directions.
        return any(not number(c - radius) < c < number(c + radius) for c in center)

    collapsed = False
    if isinstance(geometry, Line):
        collapsed = geometry.start == geometry.end
    elif isinstance(geometry, Polyline):
        for a, b in geometry.segments():
            if a.xy == b.xy:
                collapsed = True
                break
            if a.bulge:
                span = bulge_span(a, b)
                if (span is None or not 0 < abs(span.sweep) < 360
                        or radius_collapsed(span.center, span.radius)
                        or span.at(span.start) == span.at(span.start + span.sweep)):
                    collapsed = True
                    break
    elif isinstance(geometry, (Arc, Circle)):
        collapsed = radius_collapsed(geometry.center, geometry.radius)
        if isinstance(geometry, Arc):
            span = arc_span(geometry)
            sweep = number(span.sweep)
            # Preserve the existing explicitly zero-sweep, unscaled ARC.
            # A previously nonzero arc may never collapse during placement.
            collapsed = (collapsed or (scaled and sweep == 0)
                         or (0 < sweep < 360 and span.at(span.start) == span.at(span.start + sweep)))
    else:
        raise ValueError("该类型不能作为已验证的图块几何展开。")
    if collapsed:
        raise ValueError("图块展开后的线段、凸度圆弧、圆或圆弧无法按当前坐标精度表示，几何退化。")


def _check_r12_geometry(geometry: Geometry) -> None:
    """Refuse circular geometry the workbench cannot render as supplied."""
    if isinstance(geometry, (Circle, Arc)):
        r = geometry.radius
        number(2 * r)
        if any(not number(c - r) < c < number(c + r) for c in geometry.center):
            raise ValueError("圆或圆弧在原坐标的精度下无法表示。")
        if isinstance(geometry, Arc):
            difference = abs(number(geometry.end_angle - geometry.start_angle))
            if not 0 < difference <= 360:
                raise ValueError("圆弧需要非零角差，且不能超过一周。")
            span = arc_span(geometry)
            if difference != 360 and span.at(span.start) == span.at(span.start + span.sweep):
                raise ValueError("圆弧端点在原坐标的精度下重合。")
    elif isinstance(geometry, Polyline):
        # Only an actual outgoing segment uses a bulge; retain an open last vertex unchanged.
        for index, (a, b) in enumerate(geometry.segments(), 1):
            if not a.bulge:
                continue
            span = bulge_span(a, b)
            if span is None or not 0 < abs(span.sweep) < 360:
                raise ValueError(f"第 {index} 段凸度对应的圆弧无法表示。")
            try:
                radius = positive_radius(span.radius)
                number(2 * radius)
                if span.at(span.start) == span.at(span.start + span.sweep):
                    raise ValueError("凸度圆弧端点重合。")
                for c in span.center:
                    number(c - radius)
                    number(c + radius)
            except ValueError as error:
                raise ValueError(f"第 {index} 段凸度对应的圆弧无法表示。") from error


def _geometry(entity, scale: float, tolerance: float | None, remaining: int, *, ellipse_arc: bool,
              placement: BlockPlacement | None = None, exact_r12: bool = False):
    kind = entity.dxftype()
    if entity.dxf.hasattr("true_color"):
        raise ValueError("含 R12 无法保留的真彩色。")
    if tuple(entity.dxf.get("extrusion", (0, 0, 1))) != (0, 0, 1):
        raise ValueError("实体平面法向不是 +Z。")
    if kind not in {"SPLINE", "ELLIPSE"} and entity.dxf.get("thickness", 0):
        raise ValueError("实体具有三维厚度。")

    match kind:
        case "POINT":
            if entity.dxf.get("angle", 0):
                raise ValueError("设计点不保留 DXF 点符号的单独旋转角。")
            geometry = DesignPoint(_xy(entity.dxf.location, scale, placement, exact_plane=True))
        case "LINE":
            geometry = Line(_xy(entity.dxf.start, scale, placement, exact_plane=exact_r12),
                            _xy(entity.dxf.end, scale, placement, exact_plane=exact_r12))
        case "CIRCLE" | "ARC":
            center = _xy(entity.dxf.center, scale, placement, exact_plane=exact_r12)
            radius = entity.dxf.radius
            radius = (positive_radius(radius * scale) if placement is None
                      else placement.radius_mm(radius, scale))
            if kind == "CIRCLE":
                geometry = Circle(center, radius)
            else:
                start, end = entity.dxf.start_angle, entity.dxf.end_angle
                angles = placement.arc_angles(start, end) if placement is not None else (number(start), number(end))
                geometry = Arc(center, radius, *angles)
        case "POLYLINE":
            if not entity.is_2d_polyline or entity.dxf.flags & 6:
                raise ValueError("需要普通二维多段线。")
            if entity.dxf.elevation.z or entity.dxf.default_start_width or entity.dxf.default_end_width:
                raise ValueError("多段线包含标高或线宽。")
            if exact_r12 and (entity.dxf.flags & ~_R12_PLANAR_POLYLINE_FLAGS or entity.dxf.get("smooth_type", 0)):
                raise ValueError("R12 多段线包含网格、曲面拟合或不支持的标志。")
            vertices = []
            for index, vertex in enumerate(entity.vertices, 1):
                if exact_r12 and vertex.dxf.flags:
                    raise ValueError(f"第 {index} 个 R12 顶点含拟合、网格或不支持的标志。")
                if vertex.dxf.start_width or vertex.dxf.end_width:
                    raise ValueError(f"第 {index} 个顶点包含线宽。")
                vertices.append(Vertex(*_xy(vertex.dxf.location, scale, exact_plane=exact_r12),
                                       number(vertex.dxf.bulge)))
            geometry = Polyline(tuple(vertices), entity.is_closed)
        case "LWPOLYLINE":
            if entity.dxf.elevation or entity.dxf.const_width:
                raise ValueError("多段线包含标高或线宽。")
            vertices = []
            for x, y, start, end, bulge in entity.get_points("xyseb"):
                if start or end:
                    raise ValueError("顶点包含线宽。")
                vertices.append(Vertex(*_mapped_xy(x, y, scale, placement), number(bulge)))
            geometry = Polyline(tuple(vertices), entity.closed)
        case "SPLINE" if tolerance is not None:
            geometry = cubic_polyline(entity, scale, tolerance, remaining)
        case "ELLIPSE" if tolerance is not None:
            convert = ellipse_arc_polyline if ellipse_arc else ellipse_polyline
            geometry = convert(entity, scale, tolerance, remaining)
        case _:
            raise ValueError("首版未实现该实体。")
    if isinstance(geometry, Polyline) and len(geometry.vertices) < 2:
        raise ValueError("多段线缺少顶点。")
    if exact_r12:
        _check_r12_geometry(geometry)
    validate_extents(geometry)
    if placement is not None:
        # Translation and rigid rotation can lose detail too, even at unit scale.
        _check_block_geometry(geometry, scaled=placement.xy_scale != 1)
    return geometry


@contextmanager
def _dxf_input(path: Path, *, errors: str = "surrogateescape", snapshot: bytes | None = None):
    if snapshot is None:
        _input_file(path, ".dxf")
    try:
        if snapshot is None:
            yield ezdxf.readfile(path, errors=errors)
        else:
            # Evidence checks are limited to text DXF. Decode the same immutable
            # bytes that were fingerprinted; do not let ezdxf reopen the path.
            if b"\x00" in snapshot:
                raise WorkbenchError("INVALID_FILE", "证据预检仅支持文本 DXF。")
            info = dxf_stream_info(StringIO(snapshot.decode("latin1"), newline=None))
            yield ezdxf.read(StringIO(snapshot.decode(info.encoding, errors=errors), newline=None))
    except WorkbenchError:
        raise
    except (DXFError, OSError, ValueError, UnicodeError, TypeError, OverflowError, StopIteration) as error:
        raise WorkbenchError("INVALID_FILE", f"无法读取 DXF 文件 {path.name}。") from error


def dxf_source_sha256(path: Path, *, max_bytes: int | None = None) -> str:
    """Fingerprint the source without rewriting it or loading a second copy in memory."""
    try:
        _input_file(path, ".dxf")
        with path.open("rb") as stream:
            if max_bytes is None:
                return file_digest(stream, "sha256").hexdigest()
            digest = sha256()
            while chunk := stream.read(min(256 * 1024, max_bytes + 1)):
                max_bytes -= len(chunk)
                if max_bytes < 0:
                    break
                digest.update(chunk)
            else:
                return digest.hexdigest()
    except (OSError, WorkbenchError) as error:
        raise WorkbenchError("DXF_SOURCE_CHANGED", "无法核对 DXF 源文件，请重新预检。") from error
    raise WorkbenchError("DXF_SOURCE_CHANGED", "DXF 源文件超过预检字节上限，请重新预检。")


def require_dxf_source(path: Path, expected_sha256: str, *, max_bytes: int | None = None) -> None:
    if dxf_source_sha256(path, max_bytes=max_bytes) != expected_sha256:
        raise WorkbenchError("DXF_SOURCE_CHANGED", "DXF 源文件已变化，请重新预检。")


def _dxf_layers(source) -> dict[str, Layer]:
    return {layer.dxf.name.casefold(): Layer(
        layer.dxf.name, _display_color(layer.color, layer=True),
        off=layer.is_off(), frozen=layer.is_frozen(), locked=layer.is_locked(),
    ) for layer in source.layers}


class _DxfEntity(NamedTuple):
    geometry: Geometry
    layer: str
    color: int


class _DxfChecked(NamedTuple):
    entities: tuple[_DxfEntity, ...]
    block_name: str | None = None
    insert_mm: tuple[float, float] | None = None
    rotation_deg: int = 0
    scale_factor: float = 1.0


def _block_layer(source, layers, name: str) -> Layer:
    layer = layers.get(name.casefold())
    if layer is None or name not in source.layers:
        raise ValueError("图块引用了没有定义的图层。")
    if not layer.visible or layer.locked:
        raise ValueError("图块引用或块内对象的图层隐藏、冻结或锁定。")
    dxf = source.layers.get(layer.name).dxf
    if dxf.hasattr("true_color") or dxf.hasattr("color_name"):
        raise ValueError("图块图层含 R12 无法保留的颜色。")
    return layer


def _expand_block(source, layers, item, scale, remaining_entities, remaining_vertices, *,
                  allow_quarter_turn_blocks, allow_uniform_scale_blocks):
    block, placement = block_definition(source, item, scale, allow_quarter_turn_blocks=allow_quarter_turn_blocks,
                                        allow_uniform_scale_blocks=allow_uniform_scale_blocks)
    if not 1 <= len(block) <= min(MAX_BLOCK_ENTITIES, remaining_entities):
        raise ValueError("图块为空或展开实体数超出单块、整图上限。")
    if (item.dxf.get("invisible", 0) or item.dxf.hasattr("true_color")
            or item.dxf.hasattr("color_name") or item.dxf.hasattr("transparency")):
        raise ValueError("图块引用包含隐藏状态、真彩色或透明度。")
    insertion = _block_layer(source, layers, item.dxf.layer)
    parent_color = _display_color(item.dxf.color)
    if parent_color == 0:
        raise ValueError("顶层图块引用的 BYBLOCK 色号无法可靠展开。")
    inherited_color = insertion.color if parent_color == 256 else parent_color
    result = []
    cost = 0
    for child in block:
        kind = child.dxftype()
        if kind not in BLOCK_TYPES:
            raise ValueError(f"图块中包含不支持的 {kind}，不展开部分内容。")
        if (child.dxf.get("invisible", 0) or child.dxf.hasattr("color_name")
                or child.dxf.hasattr("transparency") or child.has_extension_dict):
            raise ValueError("块内对象包含隐藏状态、扩展显示属性或透明度。")
        src_layer = _block_layer(source, layers, child.dxf.layer)
        layer = insertion if src_layer.name == "0" else src_layer
        child_cost = len(child) if kind == "LWPOLYLINE" else 2 if kind == "LINE" else 1
        if child_cost > MAX_BLOCK_POLYLINE_VERTICES or cost + child_cost > remaining_vertices:
            raise ValueError("图块多段线或整图展开顶点超出上限。")
        geometry = _geometry(child, scale, None, 0, ellipse_arc=False, placement=placement,
                             exact_r12=source.dxfversion == "AC1009")
        color = _display_color(child.dxf.color)
        result.append(_DxfEntity(geometry, layer.name, inherited_color if color == 0 else color))
        cost += child_cost
    return _DxfChecked(tuple(result), block.name, _xy(item.dxf.insert, scale),
                       placement.rotation_deg, float(placement.xy_scale)), cost


def _dxf_checks(source, layers, scale, preserve_layer_state, tolerances,
                flatten_translated_blocks, allow_quarter_turn_blocks, allow_uniform_scale_blocks):
    """Yield one accounted result per modelspace entity for both preflight and import."""
    remaining = {"SPLINE": MAX_FILE_SPLINE_VERTICES, "ELLIPSE": MAX_FILE_ELLIPSE_VERTICES}
    modelspace = source.modelspace()
    exact_r12 = source.dxfversion == "AC1009"
    if flatten_translated_blocks and len(modelspace) > MAX_MODELSPACE_ENTITIES:
        raise WorkbenchError("DXF_BLOCK_LIMIT", "源模型空间对象数超出图块展开预检上限。")
    block_entities = MAX_EXPANDED_ENTITIES
    block_vertices = MAX_EXPANDED_VERTICES
    for item in modelspace:
        kind = item.dxftype()
        layer_name = "0"
        try:
            layer_name = getattr(item.dxf, "layer", "0")
            if kind == "INSERT" and flatten_translated_blocks:
                checked = None
                if scale is not None:
                    checked, cost = _expand_block(
                        source, layers, item, scale, block_entities, block_vertices,
                        allow_quarter_turn_blocks=allow_quarter_turn_blocks,
                        allow_uniform_scale_blocks=allow_uniform_scale_blocks)
                    block_entities -= len(checked.entities)
                    block_vertices -= cost
                yield kind, layer_name, None, checked
                continue
            ellipse_arc = (kind == "ELLIPSE" and tolerances["ELLIPSE_ARC"] is not None
                           and ellipse_parameters(item) != (0, tau))
            tolerance = tolerances.get("ELLIPSE_ARC" if ellipse_arc else kind)
            if kind not in PLANAR_TYPES and tolerance is None:
                yield kind, layer_name, ("UNSUPPORTED_TYPE", "不在工作台支持的二维实体范围。"), None
                continue
            layer = layers.setdefault(layer_name.casefold(), Layer(layer_name))
            if item.dxf.get("invisible", 0) or (not preserve_layer_state and not layer.visible):
                raise ValueError("含隐藏或冻结的轮廓。")
            color = _display_color(item.dxf.color)
            checked = None
            if scale is not None:
                geometry = _geometry(item, scale, tolerance, remaining.get(kind, 0), ellipse_arc=ellipse_arc,
                                     exact_r12=exact_r12)
                checked = _DxfChecked((_DxfEntity(geometry, layer_name, color),))
                if tolerance is not None:
                    remaining[kind] -= len(geometry.vertices)
        except (DXFError, TypeError, ValueError, OverflowError) as error:
            yield kind, layer_name, ("NOT_IMPORTABLE", str(error)), None
        else:
            yield kind, layer_name, None, checked


def _validate_block_options(flatten_translated_blocks: bool, allow_quarter_turn_blocks: bool,
                            allow_uniform_scale_blocks: bool) -> None:
    if any(type(flag) is not bool for flag in (
            flatten_translated_blocks, allow_quarter_turn_blocks, allow_uniform_scale_blocks)):
        raise WorkbenchError("INVALID_ARGUMENT", "图块展开、直角旋转和等比缩放选项必须为布尔值。")
    if (allow_quarter_turn_blocks or allow_uniform_scale_blocks) and not flatten_translated_blocks:
        raise WorkbenchError("INVALID_ARGUMENT", "启用图块直角旋转或等比缩放前需显式启用图块展开。")

def _r12_paperspace_count(source) -> int:
    # R12 ENTITIES contains modelspace and its single paper layout.
    return len(source.entities) - len(source.modelspace()) if source.dxfversion == "AC1009" else 0


def read_dxf(path: Path, source_unit: str | None = None, *, preserve_layer_state: bool = False,
             spline_tolerance_mm: float | None = None, ellipse_tolerance_mm: float | None = None,
             ellipse_arc_tolerance_mm: float | None = None,
             flatten_translated_blocks: bool = False,
             allow_quarter_turn_blocks: bool = False,
             allow_uniform_scale_blocks: bool = False,
             track_r12_source_ordinals: bool = False) -> Drawing:
    _validate_block_options(flatten_translated_blocks, allow_quarter_turn_blocks, allow_uniform_scale_blocks)
    tolerances = {"SPLINE": checked_tolerance(spline_tolerance_mm),
                  "ELLIPSE": checked_ellipse_tolerance(ellipse_tolerance_mm),
                  "ELLIPSE_ARC": checked_ellipse_tolerance(ellipse_arc_tolerance_mm, arc=True)}
    if type(track_r12_source_ordinals) is not bool:
        raise WorkbenchError("INVALID_ARGUMENT", "记录原 R12 序号需要布尔值。")
    snapshot = None
    if track_r12_source_ordinals:
        if (source_unit != "mm" or flatten_translated_blocks or any(t is not None for t in tolerances.values())):
            raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "原序核对须明确毫米，不接受图块展开或近似。")
        _input_file(path, ".dxf")
        try:
            with path.open("rb") as stream:
                snapshot = stream.read(r12_source_index.MAX_BYTES + 1)
        except OSError as error:
            raise WorkbenchError("INVALID_FILE", "无法读取原 R12 字节。") from error
        if len(snapshot) > r12_source_index.MAX_BYTES:
            raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "原序核对的文本 DXF 超过 32 MiB。")
    return _read_dxf_body(path, snapshot, source_unit, preserve_layer_state, tolerances,
                          flatten_translated_blocks, allow_quarter_turn_blocks, allow_uniform_scale_blocks)


def _read_native_r12_snapshot(snapshot: bytes) -> Drawing:
    """Reparse bounded immutable bytes using exactly the ordinal-tracking import path.

    No filename supplied by an API client is opened here. Display layers are
    preserved so release of a formerly protected design object is never inferred.
    """
    if type(snapshot) is not bytes or not 1 <= len(snapshot) <= r12_source_index.MAX_BYTES:
        raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "原序核对需要受限、非空的 R12 文本快照。")
    return _read_dxf_body(Path("source.dxf"), snapshot, "mm", True,
                          {"SPLINE": None, "ELLIPSE": None, "ELLIPSE_ARC": None}, False, False, False)


def _read_dxf_body(path, snapshot, source_unit, preserve_layer_state, tolerances, flatten_translated_blocks,
                   allow_quarter_turn_blocks, allow_uniform_scale_blocks):
    with _dxf_input(path, snapshot=snapshot) as source:
        inventory = None
        if snapshot is not None:
            if source.dxfversion != "AC1009" or source.header.get("$INSUNITS", 0):
                raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "仅为明确毫米、无单位声明的原生 R12 建立原序。")
            inventory = r12_source_index.native_inventory(snapshot)
            space = source.modelspace()
            if len(inventory) != len(space) or any(
                kind != item.dxftype() or (handle is not None and handle != (item.dxf.get("handle") or "").upper())
                for (kind, handle), item in zip(inventory, space)
            ):
                raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "原始模型实体和解析序列不一一对应。")
        scale = _scale(source, source_unit)
        layers = _dxf_layers(source)
        if count := _r12_paperspace_count(source):
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", f"R12 图纸空间有 {count} 个对象；不会只导入模型空间。")
        entities = []
        origins = []
        checks = _dxf_checks(source, layers, scale, preserve_layer_state, tolerances,
                             flatten_translated_blocks, allow_quarter_turn_blocks, allow_uniform_scale_blocks)
        for index, (kind, layer_name, issue, checked) in enumerate(checks, 1):
            if issue is not None:
                _, detail = issue
                raise WorkbenchError("UNSUPPORTED_GEOMETRY",
                                     f"模型空间 #{index} {kind[:80]} · {layer_name[:255]}：{detail[:256]}")
            if inventory is not None and (index > len(inventory) or kind != inventory[index - 1][0]
                                          or checked is None or len(checked.entities) != 1):
                raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "原始实体并非一对一导入。")
            for row in checked.entities:
                entity = Entity(uuid4().hex, row.geometry, row.layer, row.color)
                entities.append(entity)
                if inventory is not None:
                    origins.append(r12_source_index.Origin(index, entity.id, kind,
                                                          r12_source_index.geometry_sha(row.geometry)))
        header = source.header.get("$INSUNITS", 0)
        code = header or UNIT_CODES[source_unit.lower()]
        label = next((name for name, value in UNIT_CODES.items() if value == code), f"dxf-{code}")
        drawing = Drawing(tuple(layers.values()), tuple(entities)).with_import_source(
            "dxf", label, "header" if header else "explicit", (scale, 0.0, 0.0, 0.0, scale, 0.0))
        if inventory is not None:
            if len(origins) != len(inventory):
                raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "导入未保留全部原始实体。")
            provenance = r12_source_index.R12SourceIndex(drawing.sources[0].id, sha256(snapshot).hexdigest(), tuple(origins))
            drawing = replace(drawing, r12_source_index=provenance)
            validate_project_metadata(drawing)
        return drawing


_DXF_GROUP_LIMIT = 32
_DXF_ISSUE_LIMIT = 20


def _count_group(groups: Counter, key: str) -> int:
    """Count exactly for listed groups; return one for each entity in unlisted groups."""
    if key not in groups and len(groups) >= _DXF_GROUP_LIMIT:
        return 1
    groups[key] += 1
    return 0


def preflight_dxf(path: Path, source_unit: str | None = None, *, preserve_layer_state: bool = False,
                  spline_tolerance_mm: float | None = None, ellipse_tolerance_mm: float | None = None,
                  ellipse_arc_tolerance_mm: float | None = None,
                  flatten_translated_blocks: bool = False,
                  allow_quarter_turn_blocks: bool = False,
                  allow_uniform_scale_blocks: bool = False) -> dict:
    """Inspect a snapshot of ordinary DXF modelspace; do not construct or save a workbench drawing."""
    _validate_block_options(flatten_translated_blocks, allow_quarter_turn_blocks, allow_uniform_scale_blocks)
    tolerances = {"SPLINE": checked_tolerance(spline_tolerance_mm),
                  "ELLIPSE": checked_ellipse_tolerance(ellipse_tolerance_mm),
                  "ELLIPSE_ARC": checked_ellipse_tolerance(ellipse_arc_tolerance_mm, arc=True)}
    with _dxf_input(path) as source:
        header = source.header.get("$INSUNITS", 0)
        unit_error = None
        try:
            scale = _scale(source, source_unit)
        except WorkbenchError as error:
            unit_error = {"code": error.code, "message": str(error)}
            scale = None
        layers = _dxf_layers(source)
        kinds, occupied = Counter(), Counter()
        count = accepted = rejected = unchecked = unlisted_kinds = unlisted_layers = 0
        issues = []
        output_entity_count = 0
        blocks = {"count": 0, "entity_count": 0, "examples": [], "unlisted_count": 0}
        approximations = {
            kind: {"output_type": "POLYLINE", "tolerance_mm": tolerance,
                   "count": 0, "vertex_count": 0, "examples": [], "unlisted_count": 0}
            for kind, tolerance in tolerances.items() if tolerance is not None
        }
        for kind, layer, issue, checked in _dxf_checks(
                source, layers, scale, preserve_layer_state, tolerances,
                flatten_translated_blocks, allow_quarter_turn_blocks, allow_uniform_scale_blocks):
            count += 1
            unlisted_kinds += _count_group(kinds, kind)
            unlisted_layers += _count_group(occupied, layer.casefold())
            if issue is not None:
                rejected += 1
                if len(issues) < _DXF_ISSUE_LIMIT:
                    issues.append({"modelspace_index": count, "type": kind[:80], "layer": layer[:255],
                                   "reason": issue[0], "message": issue[1][:256]})
            elif checked is None:
                unchecked += 1
            else:
                accepted += 1
                output_entity_count += len(checked.entities)
                if kind == "INSERT":
                    blocks["count"] += 1
                    blocks["entity_count"] += len(checked.entities)
                    if len(blocks["examples"]) < _DXF_ISSUE_LIMIT:
                        example = {"modelspace_index": count, "layer": layer[:255],
                                   "entity_count": len(checked.entities), "block_name": checked.block_name[:255],
                                   "insert_mm": list(checked.insert_mm)}
                        if allow_quarter_turn_blocks:
                            example["rotation_deg"] = checked.rotation_deg
                        if allow_uniform_scale_blocks:
                            example["scale_factor"] = checked.scale_factor
                        blocks["examples"].append(example)
                    else:
                        blocks["unlisted_count"] += 1
                approx_kind = "ELLIPSE_ARC" if kind == "ELLIPSE" and not checked.entities[0].geometry.closed else kind
                if approx_kind in approximations:
                    summary = approximations[approx_kind]
                    vertex_count = len(checked.entities[0].geometry.vertices)
                    summary["count"] += 1
                    summary["vertex_count"] += vertex_count
                    if len(summary["examples"]) < _DXF_ISSUE_LIMIT:
                        summary["examples"].append({"modelspace_index": count, "layer": layer[:255],
                                                    "vertex_count": vertex_count})
                    else:
                        summary["unlisted_count"] += 1
        paperspace_count = _r12_paperspace_count(source)
        result = {
            "dxf_version": source.dxfversion,
            "exchange_units": {"explicit_choice": source_unit.lower()
                               if isinstance(source_unit, str) and source_unit.lower() in UNIT_CODES else None,
                               "target_unit": "mm",
                               "header_and_choice_agree": (unit_error is None)
                               if header and source_unit is not None else None,
                               "guessed": False},
            "ready_to_import": unit_error is None and rejected == 0 and not paperspace_count,
            "preserve_layer_state": preserve_layer_state,
            "units": {"header_code": header if type(header) is int else None,
                      "source": ("header" if header else "explicit") if unit_error is None else None,
                      "scale_to_mm": scale, "needs_source_unit": unit_error is not None and not header
                      and unit_error["code"] == "UNIT_REQUIRED", "error": unit_error},
            "modelspace_count": count, "accepted_count": accepted, "rejected_count": rejected,
            "unchecked_count": unchecked,
            "types": [{"type": key[:80], "count": n} for key, n in kinds.items()],
            "layers": [{"name": layers[key].name[:255], "count": n, "off": layers[key].off,
                        "frozen": layers[key].frozen, "locked": layers[key].locked}
                       if key in layers else {"name": key[:255], "count": n, "off": False,
                                              "frozen": False, "locked": False}
                       for key, n in occupied.items()],
            "unlisted_type_entities": unlisted_kinds, "unlisted_layer_entities": unlisted_layers,
            "issues": issues, "unlisted_issue_count": rejected - len(issues),
        }
        result["exchange_effects"] = {
            "scope": "2d_modelspace", "project_roundtrip": False,
            "accepted_approximations": {kind: info["count"] for kind, info in approximations.items()},
            "expanded_block_references": blocks["count"],
            "paperspace_checked": source.dxfversion == "AC1009",
            "whole_dxf_fidelity_verified": False,
        }
        result.update({f"{kind.lower()}_approximation": data for kind, data in approximations.items()})
        if source.dxfversion == "AC1009":
            result["paperspace_count"] = paperspace_count
        if flatten_translated_blocks:
            result.update(translated_blocks=blocks, output_entity_count=output_entity_count)
        return result


_METADATA_FIELDS = {"schema_version", "units", "layers", "entities", "cam_operations", "groups", "sources"}
_HEIGHT_FIELDS = _METADATA_FIELDS | {"height_grids"}
_ROLE_FIELDS = _HEIGHT_FIELDS | {"contour_roles"}
_RECIPE_PAIR_DRAFT_FIELDS = _ROLE_FIELDS | {"recipe_pair_draft"}
_MAX_PROJECT_FILE_BYTES = 128 * 1024 * 1024
_GROUP_FIELDS = {"id", "name", "parent_id", "entity_ids"}
_SOURCE_FIELDS = {"id", "kind", "source_unit", "unit_basis", "to_project_mm", "entity_ids"}


def _unique_project_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("工程 JSON 含重复字段。")
        result[key] = value
    return result


def _require_fields(row, fields) -> None:
    if not isinstance(row, dict) or row.keys() != fields:
        raise ValueError("工程记录字段缺失或含未知字段。")


def _metadata_rows(rows, fields):
    if type(rows) is not list or len(rows) > MAX_PROJECT_METADATA_ROWS:
        raise ValueError("工程分组或来源列表无效。")
    for row in rows:
        _require_fields(row, fields)
        if type(row["entity_ids"]) is not list:
            raise ValueError("实体成员须为列表。")
        yield row, tuple(row["entity_ids"])


def _project_metadata(data: dict) -> tuple[tuple[DrawingGroup, ...], tuple[DrawingSource, ...]]:
    groups = tuple(DrawingGroup(row["id"], row["name"], members, row["parent_id"])
                   for row, members in _metadata_rows(data["groups"], _GROUP_FIELDS))
    sources = []
    for row, members in _metadata_rows(data["sources"], _SOURCE_FIELDS):
        if type(row["to_project_mm"]) is not list or len(row["to_project_mm"]) != 6:
            raise ValueError("来源坐标变换需要六个有限数。")
        sources.append(DrawingSource(row["id"], row["kind"], row["source_unit"], row["unit_basis"],
                                     tuple(map(number, row["to_project_mm"])), members))
    return groups, tuple(sources)


def _text_bindings(entities, text_ids):
    """Never resolve by position or matching shape. Missing/changed non-text references
    keep their original snapshot; editable text can never be another text's baseline.
    """
    has_bound_text = False
    for item in entities:
        if isinstance(item.geometry, PathText):
            has_bound_text = True
            if item.geometry.baseline_id in text_ids:
                raise ValueError("沿线文字基线不能引用自身或其他文字对象。")
    return has_bound_text


def read_project(path: Path, *, max_bytes: int = _MAX_PROJECT_FILE_BYTES) -> Drawing:
    # A design-library import may impose a smaller limit. Check the opened
    # handle and bound the actual read, not just a separately stat'ed filename.
    if type(max_bytes) is not int or not 1 <= max_bytes <= _MAX_PROJECT_FILE_BYTES:
        raise WorkbenchError("PROJECT_FILE_LIMIT", "无效的工程读取上限。")
    _input_file(path, ".cad.json")
    try:
        with path.open("rb") as source:
            size = os.fstat(source.fileno()).st_size
            if not 0 <= size <= max_bytes:
                raise WorkbenchError("PROJECT_FILE_LIMIT", f"工作台工程文件超过 {max_bytes // (1024*1024)} MiB。")
            # BufferedReader allocates for the requested length. Probe one
            # byte beyond the observed file, not beyond the global ceiling.
            raw = source.read(size + 1)
            if len(raw) != size:
                raise WorkbenchError("INVALID_FILE", "读取期间工程长度已改变，请重新打开。")
        nonrepresentable = False

        def project_float(spelling):
            nonlocal nonrepresentable
            value = float(spelling)
            digits = spelling.lower().partition("e")[0]
            nonrepresentable |= not isfinite(value) or (value == 0 and any(ch in "123456789" for ch in digits))
            return value

        decoded = raw.decode("utf-8")
        del raw
        data = json.loads(decoded, object_pairs_hook=_unique_project_object,
                          parse_float=project_float, parse_constant=project_float)
        del decoded
        version = data["schema_version"]
        path_edits = None
        if type(version) is int and version == 45:
            from .path_edit import native
            path_edits = native(data.pop("path_edit_intentions"))
            version = data["schema_version"] = data.pop("path_edit_base_schema_version")
            if type(version) is not int or not 1 <= version <= 44 or nonrepresentable:
                raise ValueError("v45 路径编辑封装无效。")
        elif {"path_edit_intentions","path_edit_base_schema_version"}.intersection(data):
            raise ValueError("路径编辑需要 v45 封装。")
        groups_by_operation = {}
        if type(version) is int and version == 44:
            from .process_tree import read_groups
            groups_by_operation = read_groups(data.pop("operation_groups"))
            version = data["schema_version"] = data.pop("tree_base_schema_version")
            if type(version) is not int or not 3 <= version <= 43 or nonrepresentable:
                raise ValueError("v44 工艺树封装无效。")
        elif {"operation_groups", "tree_base_schema_version"}.intersection(data):
            raise ValueError("工序分组需要 v44 封装。")
        fixture_spec = None
        if type(version) is int and version == 43:
            fixture_spec = data.pop("fixture_setup")
            version = data["schema_version"] = data.pop("fixture_base_schema_version")
            if type(version) is not int or not 1 <= version <= 42 or type(fixture_spec) is not dict or nonrepresentable:
                raise ValueError("v43 装夹声明封装无效。")
        elif {"fixture_setup", "fixture_base_schema_version"}.intersection(data):
            raise ValueError("装夹声明需要 v43 封装。")
        catalog = ()
        if type(version) is int and version == 42:
            from .process_catalog import read_rows as read_catalog
            rows = data.pop("process_catalog")
            version = data["schema_version"] = data.pop("catalog_base_schema_version")
            if type(version) is not int or not 1 <= version <= 41 or nonrepresentable:
                raise ValueError("v42 工程刀具与材料库封装无效。")
            catalog = read_catalog(rows)
        elif {"process_catalog", "catalog_base_schema_version"}.intersection(data):
            raise ValueError("工程库需要明确的 v42 封装。")
        sculpt_layers=()
        if type(version) is int and version==41:
            from .sculpt_layers import read_rows as read_sculpt_layers
            rows=data.pop("sculpt_layers")
            version=data["schema_version"]=data.pop("sculpt_base_schema_version")
            if type(version) is not int or version not in range(32,41) or nonrepresentable:
                raise ValueError("v41 雕塑模型封装无效。")
            sculpt_layers=read_sculpt_layers(rows)
        elif {"sculpt_layers","sculpt_base_schema_version"}.intersection(data):
            raise ValueError("雕塑模型需要 v41 封装。")
        scan_history=()
        if type(version) is int and version==40:
            from .scan_mesh import read_history
            rows=data.pop("scan_mesh_history")
            version=data["schema_version"]=data.pop("scan_mesh_base_schema_version")
            if type(version) is not int or version not in range(32,40) or nonrepresentable:
                raise ValueError("v40 扫描网格封装无效。")
            scan_history=read_history(rows)
        elif {"scan_mesh_history","scan_mesh_base_schema_version"}.intersection(data):
            raise ValueError("扫描网格历史需要 v40 封装。")
        surface_recipes=()
        if type(version) is int and version in (37,38,39):
            supports_repair=version==39
            supports_free=version>=38
            from .surface_repair import REQUIRED as REPAIR_MODES
            from .basic_surface import read_surfaces
            from .free_surface import REQUIRED as FREE_SURFACE_MODES
            rows=data.pop("basic_surface_history")
            version=data["schema_version"]=data.pop("basic_surface_base_schema_version")
            if type(version) is not int or version not in (32,33,34,35,36) or nonrepresentable:
                raise ValueError("v37 基础曲面记录无效。")
            surface_recipes=read_surfaces(rows,advanced=supports_free,repairs=supports_repair)
            if supports_repair and not any(r.mode in REPAIR_MODES for r in surface_recipes):
                raise ValueError('v39 工程缺少曲面修补记录。')
            if supports_free and not supports_repair and not any(r.mode in FREE_SURFACE_MODES for r in surface_recipes):
                raise ValueError("v38 工程缺少自由曲面记录。")
        elif {"basic_surface_history","basic_surface_base_schema_version"}.intersection(data):
            raise ValueError("基础曲面来源需要 v37 封装。")
        spatial_curve_links = ()
        if type(version) is int and version == 36:
            from .spatial_curve import CurveLink
            rows=data.pop("spatial_curve_history")
            version=data["schema_version"]=data.pop("spatial_curve_base_schema_version")
            if (type(version) is not int or version not in (32,33,34,35) or nonrepresentable
                    or type(rows) is not list or not 1 <= len(rows) <= spatial_design.MAX_OBJECTS):
                raise ValueError("v36 空间曲线来源封装无效。")
            spatial_curve_links=tuple(CurveLink.read(row) for row in rows)
        elif {"spatial_curve_base_schema_version","spatial_curve_history"}.intersection(data):
            raise ValueError("空间曲线依赖需要 v36 封装。")
        art_recipes = {}
        if type(version) is int and version == 35:
            from .art_surface_recipe import ArtRecipe
            raw = data.pop("art_surface_history")
            version = data["schema_version"] = data.pop("art_surface_base_schema_version")
            if (type(version) is not int or version not in (32,33,34) or nonrepresentable
                    or type(raw) is not dict or not 1 <= len(raw) <= MAX_HEIGHT_GRIDS):
                raise ValueError("v35 艺术曲面历史封装无效。")
            art_recipes = {k:ArtRecipe.read(v) for k,v in raw.items()}
        elif {"art_surface_history","art_surface_base_schema_version"}.intersection(data):
            raise ValueError("艺术曲面历史须使用 v35 封装。")
        section_recipes = {}
        if type(version) is int and version == 34:
            from .section_relief_recipe import Recipe
            raw = data.pop("section_relief_history")
            version = data["schema_version"] = data.pop("section_relief_base_schema_version")
            if (type(version) is not int or version not in (32,33) or nonrepresentable
                    or type(raw) is not dict or not 1 <= len(raw) <= MAX_HEIGHT_GRIDS):
                raise ValueError("v34 截面浮雕历史封装无效。")
            section_recipes = {k:Recipe.read(v) for k,v in raw.items()}
        elif {"section_relief_history","section_relief_base_schema_version"}.intersection(data):
            raise ValueError("截面浮雕历史须使用 v34 封装。")
        image_sources = {}
        if type(version) is int and version == 33:
            from .image_height_source import PixelMapping
            raw_sources = data.pop("image_height_sources")
            version = data["schema_version"] = data.pop("image_height_base_schema_version")
            if (type(version) is not int or version != 32 or nonrepresentable
                    or type(raw_sources) is not dict or not 1 <= len(raw_sources) <= MAX_HEIGHT_GRIDS):
                raise ValueError("v33 图像高度来源封装无效。")
            image_sources = {k: PixelMapping.read(v) for k,v in raw_sources.items()}
        elif {"image_height_sources","image_height_base_schema_version"}.intersection(data):
            raise ValueError("图像高度来源须使用 v33 封装。")
        spatial_format = type(version) is int and version == 32
        spatial_objects = ()
        height_origins = {}
        if spatial_format:
            version = data["schema_version"] = data.pop("spatial_base_schema_version")
            if type(version) is not int or not 2 <= version <= 31 or nonrepresentable:
                raise ValueError("v32 空间工程基础版本或数值无效。")
            if data.pop("spatial_frame") != "design_xyz_mm":
                raise ValueError("空间设计数据必须使用工程毫米框架。")
            rows = data.pop("spatial_objects")
            provenance = data.pop("spatial_height_origins")
            if type(provenance) is not dict or len(provenance) > MAX_HEIGHT_GRIDS:
                raise ValueError("高度场来源记录无效或超限。")
            height_origins = {k: spatial_design.Origin.read(v) for k, v in provenance.items()}
            if rows != [] or not height_origins:
                spatial_objects = spatial_design.read_records(rows)
        elif {"spatial_base_schema_version", "spatial_objects", "spatial_frame", "spatial_height_origins"}.intersection(data):
            raise ValueError("空间设计记录需要 v32 封装。")
        dimension_format = type(version) is int and version == 31
        dimensions = ()
        if dimension_format:
            version = data["schema_version"] = data.pop("dimension_base_schema_version")
            rows = data.pop("dimensions")
            if (type(version) is not int or not 2 <= version <= 30 or nonrepresentable
                    or type(rows) is not list or not 1 <= len(rows) <= dimension_records.MAX_DIMENSIONS):
                raise ValueError("v31 标注工程的基础版本、数值或标注数量无效。")
            dimensions = tuple(dimension_records.Dimension.from_dict(row) for row in rows)
            dimension_records.validate_dimensions(dimensions)
        elif "dimension_base_schema_version" in data or "dimensions" in data:
            raise ValueError("工程标注需要 v31 封装。")
        paint_format = type(version) is int and version == 30
        paints = ()
        if paint_format:
            version = data["schema_version"] = data.pop("paint_base_schema_version")
            rows = data.pop("design_paints")
            if (type(version) is not int or not 2 <= version <= 29 or nonrepresentable
                    or type(rows) is not list or not 1 <= len(rows) <= design_paint.MAX_PAINTS):
                raise ValueError("v30 设计外观的基础版本、数值或记录数量无效。")
            paints = tuple(design_paint.DesignPaint.from_dict(row) for row in rows)
            design_paint.validate_styles(paints)
        elif "paint_base_schema_version" in data or "design_paints" in data:
            raise ValueError("设计外观记录需要工程格式 v30。")
        path_text_format = type(version) is int and version == 29
        if path_text_format:
            version = data["schema_version"] = data.pop("path_text_base_schema_version")
            if type(version) is not int or version != 28:
                raise ValueError("v29 沿线文字需要 v28 可编辑文字基础版本。")
        elif "path_text_base_schema_version" in data:
            raise ValueError("沿线文字基线声明需要工程格式 v29。")
        # An editable text payload is never smuggled into an old geometry version.
        text_format = type(version) is int and version == 28
        if text_format:
            version = data["schema_version"] = data.pop("text_base_schema_version")
            if type(version) is not int or not 2 <= version <= 27 or nonrepresentable:
                raise ValueError("v28 文字对象的基础版本或数值无效。")
        elif "text_base_schema_version" in data:
            raise ValueError("原生可编辑文字需要工程格式 v28。")
        # v27 wraps, rather than loosens, the versioned base document. Only
        # stable group identities are stored here, never stale geometry/area.
        collection_ids = ()
        if type(version) is int and version == 27:
            version = data["schema_version"] = data.pop("layout_base_schema_version")
            raw_ids = data.pop("design_collection_ids")
            if (type(version) is not int or not 4 <= version <= 26 or nonrepresentable
                    or type(raw_ids) is not list or not 1 <= len(raw_ids) <= MAX_PROJECT_METADATA_ROWS
                    or any(type(k) is not str or not k or len(k) > 128 for k in raw_ids)
                    or len(set(raw_ids)) != len(raw_ids)):
                raise ValueError("v27 设计集合的基础版本或身份清单无效。")
            collection_ids = frozenset(raw_ids)
        elif "layout_base_schema_version" in data or "design_collection_ids" in data:
            raise ValueError("设计集合身份需要工程格式 v27。")
        joined_format = type(version) is int and version == 26
        if joined_format:
            version = data["schema_version"] = data.pop("node_base_schema_version")
            if type(version) is not int or version != 25:
                raise ValueError("v26 节点约束需要 v25 原生曲线基础版本。")
        elif "node_base_schema_version" in data:
            raise ValueError("连接约束扩展需要工程格式 v26。")
        curve_format = type(version) is int and version == 25
        if curve_format:
            version = data["schema_version"] = data.pop("curve_base_schema_version")
            if type(version) is not int or not 2 <= version <= 24 or nonrepresentable:
                raise ValueError("v25 原生混合曲线的基础版本或数值无效。")
        elif "curve_base_schema_version" in data:
            raise ValueError("原生混合曲线扩展需要工程格式 v25。")
        # v24 adds design points/native ellipses; retain every older base-envelope restriction.
        point_format = type(version) is int and version == 24
        if point_format:
            version = data["schema_version"] = data.pop("base_schema_version")
            if type(version) is not int or not 2 <= version <= 23 or nonrepresentable:
                raise ValueError("v24 基础图元文件的基础版本或数值无效。")
        elif "base_schema_version" in data:
            raise ValueError("基础图元扩展需要工程格式 v24。")
        index = trace = None
        # Both envelopes retain the old strict design format; only v23 adds a declaration.
        if type(version) is int and version in (22, 23):
            envelope = version
            version = data["schema_version"] = data.pop("design_schema_version")
            if type(version) is not int or not 4 <= version <= 21 or nonrepresentable:
                raise ValueError(f"v{envelope} 原序索引的设计版本或数值无效。")
            index = r12_source_index.read_index(data.pop("r12_source_index"))
            if envelope == 23:
                record = data.pop("r12_trace_plan")
                try:
                    trace = r12_trace_plan.read(record)
                except WorkbenchError as error:
                    raise ValueError(str(error)) from error
                r12_trace_plan.check_recorded_index(record, index)
        elif "design_schema_version" in data or "r12_source_index" in data:
            raise ValueError("原 R12 来源索引须使用工程格式 v22 或 v23。")
        if "r12_trace_plan" in data:
            raise ValueError("具名原序沿线声明须使用工程格式 v23。")
        if type(version) is not int or not 1 <= version <= 21 or data["units"] != PROJECT_UNITS:
            raise ValueError("未知工程版本或单位。")
        if (point_format or curve_format or text_format or paint_format or dimension_format or spatial_format) and version in (2, 3):
            expected = {"schema_version", "units", "layers", "entities"}
            if version == 3:
                expected.add("cam_operations")
            _require_fields(data, expected)
            if type(data["layers"]) is not list or type(data["entities"]) is not list:
                raise ValueError("工程图层和实体必须是列表。")
        if version < 3 and "cam_operations" in data:
            raise ValueError("保存的加工工序需要工程格式 v3。")
        if version < 6 and "height_grids" in data:
            raise ValueError("原生高度网格需要工程格式 v6。")
        if version < 7 and "contour_roles" in data:
            raise ValueError("轮廓角色需要工程格式 v7。")
        if version >= 8 and nonrepresentable:
            raise ValueError(f"工程格式 v{version} 只接受有限且可表示的数值，非零数不能舍成零。")
        if version < 11 and "recipe_pair_draft" in data:
            raise ValueError("离线配方草稿需要工程格式 v11。")
        if version < 13 and "recipe_pair_plan" in data:
            raise ValueError("工程已核离线方案需要工程格式 v13。")
        if version < 14 and "capsule_contour_plan" in data:
            raise ValueError("工程四件长圆离线方案需要工程格式 v14。")
        if version < 18 and "convex_line_contour_plan" in data:
            raise ValueError("工程斜边凸闭环离线方案需要工程格式 v18。")
        if version < 19 and "split_convex_recipe_pair_plan" in data:
            raise ValueError("沿线与斜凸原 LINE 已核方案需要工程格式 v19。")
        if version < 21 and "rectangle_contour_plan" in data:
            raise ValueError("四线矩形声明需要工程格式 v21。")
        if version >= 4:
            has_draft = version == 11 or version >= 12 and "recipe_pair_draft" in data
            fields = (_RECIPE_PAIR_DRAFT_FIELDS if has_draft else _ROLE_FIELDS if version >= 7
                      else _HEIGHT_FIELDS if version == 6 else _METADATA_FIELDS)
            if version in (13, 15) or version in (14, 16, 17, 18, 19, 20, 21) and "recipe_pair_plan" in data:
                fields = fields | {"recipe_pair_plan"}
            if version == 14 or (version in (15, 16, 17, 18, 19, 20, 21) and "capsule_contour_plan" in data):
                fields = fields | {"capsule_contour_plan"}
            if version == 18 or (version >= 19 and "convex_line_contour_plan" in data):
                fields = fields | {"convex_line_contour_plan"}
            if version == 19 or (version >= 20 and "split_convex_recipe_pair_plan" in data):
                fields = fields | {"split_convex_recipe_pair_plan"}
            if version == 21:
                fields = fields | {"rectangle_contour_plan"}
            _require_fields(data, fields)
            if type(data["layers"]) is not list or type(data["entities"]) is not list:
                raise ValueError("工程图层和实体必须是列表。")
        elif "groups" in data or "sources" in data:
            raise ValueError("分组和来源需要工程格式 v4。")
        layers = []
        names = set()
        for row in data["layers"]:
            name = row["name"]
            if not isinstance(name, str) or not name or name.casefold() in names:
                raise ValueError("层名为空或重复。")
            names.add(name.casefold())
            flags = {} if version == 1 else {field: row[field] for field in ("off", "frozen", "locked")}
            if any(type(value) is not bool for value in flags.values()):
                raise ValueError("图层状态必须是布尔值。")
            layer = Layer(name, _display_color(row["color"], layer=True), **flags)
            if version >= 4 or point_format or curve_format or text_format or paint_format or dimension_format or spatial_format:
                _require_fields(row, layer.as_dict().keys())
            layers.append(layer)
        if "0" not in names:
            raise ValueError("工程缺少默认图层。")
        entities = []
        identifiers = set()
        for row in data["entities"]:
            entity_id, layer = row["id"], row["layer"]
            if not isinstance(entity_id, str) or not entity_id or entity_id in identifiers:
                raise ValueError("对象 ID 为空或重复。")
            if not isinstance(layer, str) or layer.casefold() not in names:
                raise ValueError("对象引用了缺失图层。")
            if row["type"] == "PATH_TEXT" and not path_text_format:
                raise ValueError("沿线文字对象需要工程格式 v29。")
            geometry = geometry_from_dict(row["type"], row)
            if isinstance(geometry, EditableText) and not text_format:
                raise ValueError("原生可编辑文字需要工程格式 v28。")
            if isinstance(geometry, (DesignPoint, Ellipse)) and not point_format:
                raise ValueError("设计点或解析椭圆需要工程格式 v24。")
            if isinstance(geometry, CurveChain) and geometry.joins and not joined_format:
                raise ValueError("节点约束需要工程格式 v26。")
            if isinstance(geometry, CurveChain) and not curve_format:
                raise ValueError("原生混合曲线需要工程格式 v25。")
            if isinstance(geometry, BezierPath) and version < 5:
                raise ValueError("原生 Bézier 路径需要工程格式 v5。")
            validate_extents(geometry)
            entity = Entity(entity_id, geometry, layer, _display_color(row["color"]))
            if version >= 4 or point_format or curve_format or text_format or paint_format or dimension_format or spatial_format:
                _require_fields(row, entity.as_dict().keys())
            entities.append(entity)
            identifiers.add(entity_id)
        text_ids = {item.id for item in entities if isinstance(item.geometry, EditableText)}
        if path_text_format and not _text_bindings(entities, text_ids):
            raise ValueError("v29 工程未包含声明的沿线文字对象。")
        if text_format and not text_ids:
            raise ValueError("v28 工程缺少声明的可编辑文字对象。")
        if curve_format and not any(isinstance(e.geometry, CurveChain) for e in entities):
            raise ValueError("v25 工程缺少其声明的原生混合曲线。")
        if joined_format and not any(isinstance(e.geometry, CurveChain) and e.geometry.joins for e in entities):
            raise ValueError("v26 工程缺少声明的连接约束。")
        if point_format and not any(isinstance(e.geometry, (DesignPoint, Ellipse)) for e in entities):
            raise ValueError("v24 工程缺少其声明的扩展图元。")
        operations = []
        if version >= 3:
            from .cam import geometry_fingerprint, parameters
            from . import relief_job
            by_id = {item.id: item for item in entities} if version >= 8 else {}
            rows = data["cam_operations"]
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError("工序列表不可读或数量超限。")
            operation_ids, requests = set(), set()
            for row in rows:
                if type(row) is not dict:
                    raise ValueError("工序记录必须是 JSON 对象。")
                oid, request = row["id"], row["request_id"]
                if (not isinstance(oid, str) or not 1 <= len(oid) <= 64 or oid in operation_ids
                        or not isinstance(request, str) or not 1 <= len(request) <= 128 or request in requests
                        or not _cam_hash(row["plan_hash"]) or not _cam_hash(row["source_hash"])):
                    raise ValueError("工序标识或摘要无效。")
                operation_ids.add(oid)
                requests.add(request)
                kind = row["kind"] if version >= 10 else relief_job.PLANAR
                common = {"id", "request_id", "plan_hash", "source_hash", "parameters"}
                if version >= 9:
                    common.update(("enabled", "dependency_hash"))
                if version >= 10:
                    common.add("kind")
                enabled = row["enabled"] if version >= 9 else True
                dependency = row["dependency_hash"] if version >= 9 else None
                _validate_cam_state(enabled, dependency)
                if kind in (relief_job.KIND, relief_job.L_KIND, relief_job.KEEP_OUT_KIND, relief_job.TWO_TOOL_KIND,
                            relief_job.ROUGH_BALL_KIND):
                    is_l = kind == relief_job.L_KIND
                    is_keepout = kind == relief_job.KEEP_OUT_KIND
                    is_two_tool = kind == relief_job.TWO_TOOL_KIND
                    is_rough_ball = kind == relief_job.ROUGH_BALL_KIND
                    if is_rough_ball and (version < 20 or not request.strip()):
                        raise ValueError("平底粗与球刀精离线复核需要工程格式 v20 和有效创建请求。")
                    if is_l and version < 12:
                        raise ValueError("L 形浮雕工序需要工程格式 v12。")
                    if is_keepout and (version < 16 or not request.strip()):
                        raise ValueError("矩形保留框工序需要工程格式 v16 和有效创建请求。")
                    if is_two_tool and (version < 17 or not request.strip()):
                        raise ValueError("双刀离线复核需要工程格式 v17 和有效创建请求。")
                    fields = common | {"grid_id", "request_hash"}
                    extra = {"corner_cutout_work_mm"} if is_l else {"keepout_work_mm"} if is_keepout else set()
                    _require_fields(row, fields | extra)
                    relief_job.require_grid_id(row["grid_id"])
                    if not _cam_hash(dependency) or not _cam_hash(row["request_hash"]):
                        raise ValueError("浮雕工序须含有效配置和创建请求摘要。")
                    try:
                        normalize_settings = (relief_job.rough_ball_settings_json if is_rough_ball else
                                              relief_job.two_tool_settings_json if is_two_tool else relief_job.settings_json)
                        settings_json = normalize_settings(row["parameters"])
                        if is_l:
                            corner = relief_job.normalize_l_corner(row["parameters"], row["corner_cutout_work_mm"])
                        if is_keepout:
                            if type(row["keepout_work_mm"]) is not list:
                                raise ValueError("矩形保留框必须是四个工件毫米数值。")
                            keepout = relief_job.normalize_keepout(row["parameters"], row["keepout_work_mm"])
                    except WorkbenchError as error:
                        raise ValueError(str(error)) from error
                    args = (oid, request, row["plan_hash"], row["source_hash"], row["grid_id"],
                            settings_json, dependency, row["request_hash"], enabled)
                    if is_l:
                        operations.append(LReliefOperation(*args, corner_cutout_work_mm=corner))
                    elif is_keepout:
                        operations.append(KeepoutReliefOperation(*args, keepout_work_mm=keepout))
                    elif is_rough_ball:
                        operations.append(RoughBallReliefOperation(*args))
                    elif is_two_tool:
                        operations.append(TwoToolReliefOperation(*args))
                    else:
                        operations.append(ReliefOperation(*args))
                    continue
                if kind != relief_job.PLANAR:
                    raise ValueError("未知加工工序类型。")
                if version >= 4:
                    fields = common | {"entity_ids"}
                    if version >= 8:
                        fields.add("machining_setup")
                    _require_fields(row, fields)
                elif {"machining_setup", "enabled", "dependency_hash", "grid_id", "request_hash", "kind"} & row.keys():
                    raise ValueError("此历史工程版本不支持工序设置或依赖状态。")
                refs = row["entity_ids"]
                if (not isinstance(refs, list) or not 1 <= len(refs) <= 1000
                        or any(not isinstance(item, str) or not item for item in refs)
                        or len(set(refs)) != len(refs)):
                    raise ValueError("工序对象引用无效。")
                if text_ids.intersection(refs):
                    raise ValueError("平面加工工序不能引用尚未转换的可编辑文字。")
                try:
                    settings = parameters(row["parameters"])
                    if settings["mode"] == "declared_region":
                        from .declared_region import declared_ids
                        if set(refs) != set(declared_ids(settings)) or row.get("machining_setup") is not None:
                            raise ValueError("区域工序来源与外框／岛／回开声明不符或混入了旧装夹。")
                    if settings["mode"] == "declared_contour" and (len(refs) != 1 or row.get("machining_setup") is not None):
                        raise ValueError("轮廓工序须绑定一个原件，只采用声明的工程装夹。")
                    if settings["mode"] == "declared_drill" and (
                            set(refs) != {r["entity_id"] for r in settings["targets"]} or
                            row.get("machining_setup") is not None):
                        raise ValueError("钻孔清单引用不完整或混入非本工序的设置。")
                except WorkbenchError as error:
                    raise ValueError(str(error)) from error
                setup_json = None
                if version >= 8 and row["machining_setup"] is not None:
                    setup = normalize_machining_setup(row["machining_setup"], settings)
                    # A stale operation retains its historical setup. Only the
                    # corresponding original geometry can validate that setup.
                    selected = [by_id[key] for key in refs if key in by_id]
                    if len(selected) == len(refs) and geometry_fingerprint(selected) == row["source_hash"]:
                        try:
                            check_setup_geometry(setup, selected)
                        except WorkbenchError as error:
                            raise ValueError(str(error)) from error
                    setup_json = json.dumps(setup, sort_keys=True, allow_nan=False)
                operations.append(CamOperation(oid, request, row["plan_hash"], row["source_hash"],
                                               tuple(refs), json.dumps(settings, sort_keys=True),
                                               setup_json, enabled, dependency))
        if version >= 8:
            check_shared_identities(json.loads(row.machining_setup_json) for row in operations
                                    if isinstance(row, CamOperation) and row.machining_setup_json is not None)
        groups, sources = _project_metadata(data) if version >= 4 else ((), ())
        if collection_ids:
            if not collection_ids.issubset(g.id for g in groups):
                raise ValueError("设计集合引用了不存在的分组。")
            groups = tuple(replace(g, kind="collection") if g.id in collection_ids else g for g in groups)
        grid_rows = data["height_grids"] if version >= 6 else []
        grids = () if version < 6 or (version >= 7 and grid_rows == []) else read_grid_rows(grid_rows)
        if not art_recipes.keys() <= height_origins.keys():
            raise ValueError("艺术曲面历史缺少来源身份。")
        if not section_recipes.keys() <= height_origins.keys():
            raise ValueError("截面浮雕历史找不到网格来源。")
        if not image_sources.keys() <= height_origins.keys():
            raise ValueError("图像来源没有对应的空间网格来源。")
        if height_origins:
            if not height_origins.keys() <= {g.id for g in grids}:
                raise ValueError("高度场来源指向不存在的网格。")
            grids = tuple(replace(g, design_origin=height_origins[g.id], image_mapping=image_sources.get(g.id),
                                  section_recipe=section_recipes.get(g.id), art_recipe=art_recipes.get(g.id)) if g.id in height_origins else g for g in grids)
        roles = []
        if version >= 7:
            rows = data["contour_roles"]
            if type(rows) is not list or len(rows) > MAX_PROJECT_METADATA_ROWS:
                raise ValueError("轮廓角色列表无效或超限。")
            for row in rows:
                _require_fields(row, {"entity_id", "role"})
                if row["entity_id"] in text_ids and row["role"] != "ignore":
                    raise ValueError("可编辑文字不能指定为加工轮廓。")
                roles.append((row["entity_id"], row["role"]))
        draft = None
        if version == 12 and not any(isinstance(row, LReliefOperation) for row in operations):
            raise ValueError("工程格式 v12 须有至少一道 L 形浮雕工序。")
        if version == 16 and not any(isinstance(row, KeepoutReliefOperation) for row in operations):
            raise ValueError("工程格式 v16 须有至少一道矩形保留框浮雕工序。")
        if version == 17 and not any(isinstance(row, TwoToolReliefOperation) for row in operations):
            raise ValueError("工程格式 v17 须有至少一项双刀离线复核。")
        if version == 20 and not any(isinstance(row, RoughBallReliefOperation) for row in operations):
            raise ValueError("工程格式 v20 须有至少一项平底粗与球刀精离线复核。")
        if "recipe_pair_draft" in data:
            try:
                draft = engraving_recipe_pair_preset.read_project_draft(data["recipe_pair_draft"])
            except WorkbenchError as error:
                raise ValueError(str(error)) from error
        plan = capsule = convex = split_pair = rectangle = None
        try:
            if version == 15 or (version in (16, 17, 18, 19, 20, 21) and type(data.get("recipe_pair_plan")) is dict
                                 and "variant" in data["recipe_pair_plan"]):
                plan = mixed_recipe_pair_plan.read(data["recipe_pair_plan"])
            elif "recipe_pair_plan" in data:
                plan = engraving_recipe_pair_preset.read_project_plan(data["recipe_pair_plan"])
            if version == 14 or (version in (15, 16, 17, 18, 19, 20, 21) and "capsule_contour_plan" in data):
                capsule = capsule_contour_plan.read(data["capsule_contour_plan"])
            if "convex_line_contour_plan" in data:
                convex = convex_line_contour_plan.read(data["convex_line_contour_plan"])
            if version == 19 or (version >= 20 and "split_convex_recipe_pair_plan" in data):
                split_pair = split_convex_recipe_pair_plan.read(data["split_convex_recipe_pair_plan"])
            if version == 21:
                rectangle = rectangle_contour_plan.read(data["rectangle_contour_plan"])
        except WorkbenchError as error:
            raise ValueError(str(error)) from error
        if groups_by_operation:
            if not groups_by_operation.keys() <= {op.id for op in operations}:
                raise ValueError("工序组引用了不存在的工序。")
            operations = [replace(op, process_group=groups_by_operation[op.id]) if op.id in groups_by_operation else op
                          for op in operations]
        drawing = Drawing(tuple(layers), tuple(entities), tuple(operations), groups, sources, grids, tuple(roles),
                          recipe_pair_draft=draft, recipe_pair_plan=plan, capsule_contour_plan=capsule,
                          convex_line_contour_plan=convex, split_convex_recipe_pair_plan=split_pair,
                          rectangle_contour_plan=rectangle, r12_source_index=index, r12_trace_plan=trace,
                          design_paints=paints, dimensions=dimensions, spatial_objects=spatial_objects,
                          spatial_curve_links=spatial_curve_links,surface_recipes=surface_recipes,scan_history=scan_history,
                          sculpt_layers=sculpt_layers, process_catalog=catalog,path_edits_json=path_edits)
        if fixture_spec is not None:
            from dataclasses import replace as with_fixture
            from .fixture_setup import encode
            drawing = with_fixture(drawing, fixture_setup_json=encode(fixture_spec, catalog))
        validate_project_metadata(drawing)
        return drawing
    except MemoryError as error:
        raise WorkbenchError("PROJECT_MEMORY_LIMIT", "可用内存不足，无法打开工程。请释放内存后重试。") from error
    except (OSError, ValueError, UnicodeError, KeyError, TypeError, OverflowError, RecursionError) as error:
        raise WorkbenchError("INVALID_FILE", f"无法打开工程 {path.name}。{error}") from error


def _install_new_file(source, destination, *, directory_fd=None) -> None:
    """Atomically publish without replacing any existing directory entry."""
    if os.name == "nt":
        os.rename(source, destination)  # Windows rename refuses an existing target.
    elif directory_fd is None:
        os.link(source, destination)
    else:
        os.link(source, destination, src_dir_fd=directory_fd, dst_dir_fd=directory_fd, follow_symlinks=False)


def _atomic_write(path: Path, write, *, encoding: str = "utf-8", newline: str = "",
                  overwrite: bool = False, verify=None) -> int:
    if not overwrite and path.exists():
        raise WorkbenchError("OUTPUT_EXISTS", f"目标已存在，请选择新文件名。{path.name}")
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, prefix=".engraving-",
                                suffix=path.suffix if verify is not None else ".tmp",
                                encoding=encoding, newline=newline, delete=False) as stream:
            temporary = Path(stream.name)
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        if verify is not None:
            verify(temporary)
        size = temporary.stat().st_size
        if overwrite:
            os.replace(temporary, path)
        else:
            _install_new_file(temporary, path)
        return size
    except FileExistsError as error:
        raise WorkbenchError("OUTPUT_EXISTS", f"目标已存在，请选择新文件名。{path.name}") from error
    except (DXFError, OSError, ValueError, UnicodeError) as error:
        raise WorkbenchError("IO_ERROR", f"无法写入 {path.name}。{error}") from error
    finally:
        if temporary is not None:
            # Cleanup is not the publication boundary. A failed unlink must
            # neither hide the original error nor report a successful atomic
            # installation as failed. Never try to remove the destination.
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


MAX_AUDIT_REPORT_BYTES = 8 * 1024 * 1024


def validate_cam_audit_filename(path: Path) -> None:
    if not path.name.lower().endswith(".cam-audit.json"):
        raise WorkbenchError("INVALID_FILE", "审核报告文件名应以 .cam-audit.json 结尾。")


def write_cam_audit_json(report: dict, path: Path) -> dict:
    validate_cam_audit_filename(path)
    try:
        payload = json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
        raw = payload.encode("utf-8")
    except (ValueError, UnicodeError) as error:
        raise WorkbenchError("AUDIT_GEOMETRY", "审核报告包含不可写入 JSON 的数值或文字。") from error
    if len(raw) > MAX_AUDIT_REPORT_BYTES:
        raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告文件超过 8 MiB，未保存部分结果。")

    def verify(temporary):
        if temporary.read_bytes() != raw:
            raise WorkbenchError("IO_ERROR", "审核报告落盘内容与预期不符。")

    size = _atomic_write(path, lambda stream: stream.write(payload), verify=verify)
    return {"filename": path.name, "bytes_written": size, "sha256": sha256(raw).hexdigest()}


PART_MEASUREMENT_REPORT_SUFFIX = ".part-measurements.json"
MAX_PART_MEASUREMENT_REPORT_BYTES = 256 * 1024
_WINDOWS_DEVICE_STEMS = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "123456789¹²³"
}


def validate_part_measurement_report_filename(path: Path) -> None:
    name = path.name
    stem = name[:-len(PART_MEASUREMENT_REPORT_SUFFIX)]
    if (not name.endswith(PART_MEASUREMENT_REPORT_SUFFIX) or not stem.strip(". ")
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)
            or name.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_DEVICE_STEMS):
        raise WorkbenchError("INVALID_FILE", "请用普通文件名，扩展名须为小写 .part-measurements.json。")


def write_part_measurement_report(report: dict, path: Path) -> dict:
    validate_part_measurement_report_filename(path)
    try:
        payload = json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True,
                             separators=(",", ":")) + "\n"
        raw = payload.encode("utf-8")
    except (ValueError, UnicodeError) as error:
        raise WorkbenchError("INVALID_MEASUREMENTS", "量测记录包含无法保存的文字或数字。") from error
    if len(raw) > MAX_PART_MEASUREMENT_REPORT_BYTES:
        raise WorkbenchError("MEASUREMENT_REPORT_LIMIT", "量测记录超过 256 KiB，未写入。")

    def verify(temporary):
        if temporary.read_bytes() != raw:
            raise WorkbenchError("IO_ERROR", "量测记录落盘内容与预期不符。")

    size = _atomic_write(path, lambda stream: stream.write(payload), verify=verify)
    return {"filename": path.name, "bytes_written": size, "sha256": sha256(raw).hexdigest()}


def write_capsule_review_svg(review: dict, target: Path, workspace: Path) -> Path:
    """Persist an internal static plaque review, without following a destination link."""
    name = target.name
    stem = name[:-4]
    if (target.suffix.lower() != ".svg" or not stem.strip(". ")
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)
            or name.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_DEVICE_STEMS):
        raise WorkbenchError("INVALID_FILE", "审图文件须用普通文件名，扩展名为 .svg。")
    try:
        root = workspace.resolve(strict=True)
        parent = (root / target).parent.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise WorkbenchError("IO_ERROR", "请选择工作区内一个已存在的目录。") from error
    if not parent.is_relative_to(root):
        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "只能另存到当前工作区内。")
    path = parent / name
    if path.is_symlink():
        raise WorkbenchError("OUTPUT_EXISTS", "目标已是链接，请使用新的审图文件名。")
    if review.get("scope") != "offline_capsule_layer_review_only" or review.get("svg_media_type") != "image/svg+xml":
        raise WorkbenchError("INVALID_FILE", "结果不是木牌双阶段离线审图。")
    payload = review["svg"]
    raw = payload.encode("utf-8")

    def verify(temporary):
        if temporary.read_bytes() != raw:
            raise WorkbenchError("IO_ERROR", "审图临时文件与预期不符。")
        if parent.resolve(strict=True) != parent:
            raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "目标目录已变化，请重新选择。")

    _atomic_write(path, lambda stream: stream.write(payload), verify=verify)
    return path


def _cam_hash(value) -> bool:
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _validate_cam_state(enabled, dependency) -> None:
    if type(enabled) is not bool:
        raise ValueError("工序启用状态必须是布尔值。")
    if dependency is not None and not _cam_hash(dependency):
        raise ValueError("工序依赖摘要必须是有效哈希或 null（未知）。")


def save_project(drawing: Drawing, path: Path, *, overwrite: bool = False, before_publish=None) -> int:
    if not path.name.lower().endswith(".cad.json"):
        raise WorkbenchError("INVALID_FILE", "工程文件名应以 .cad.json 结尾。")
    try:
        validate_project_metadata(drawing)
        text_ids = {e.id for e in drawing.entities if isinstance(e.geometry, EditableText)}
        has_bound_text = bool(text_ids) and _text_bindings(drawing.entities, text_ids)
        if text_ids and (any(key in text_ids and role != "ignore" for key, role in drawing.contour_roles)
                         or any(isinstance(op, CamOperation) and text_ids.intersection(op.entity_ids)
                                for op in drawing.cam_operations)):
            raise ValueError("尚未转换的可编辑文字不能作为加工轮廓或刀路来源。")
        for operation in drawing.cam_operations:
            _validate_cam_state(operation.enabled, operation.dependency_hash)
        draft = None if drawing.recipe_pair_draft is None else engraving_recipe_pair_preset.project_draft_row(
            drawing.recipe_pair_draft,
        )
        saved_plan = drawing.recipe_pair_plan
        mixed = type(saved_plan) is SavedMixedRecipePairPlan
        plan = (mixed_recipe_pair_plan.entry(saved_plan) if mixed else
                engraving_recipe_pair_preset.project_plan_row(saved_plan) if saved_plan is not None else None)
        capsule = None if drawing.capsule_contour_plan is None else capsule_contour_plan.entry(drawing.capsule_contour_plan)
        convex = (None if drawing.convex_line_contour_plan is None else
                  convex_line_contour_plan.entry(drawing.convex_line_contour_plan))
        split_pair = (None if drawing.split_convex_recipe_pair_plan is None else
                      split_convex_recipe_pair_plan.entry(drawing.split_convex_recipe_pair_plan))
        rectangle = (None if drawing.rectangle_contour_plan is None else
                     rectangle_contour_plan.entry(drawing.rectangle_contour_plan))
        trace = None if drawing.r12_trace_plan is None else r12_trace_plan.entry(drawing.r12_trace_plan)
        if trace is not None:
            r12_trace_plan.check_recorded_index(trace, drawing.r12_source_index)
    except (WorkbenchError, TypeError, ValueError, OverflowError, RecursionError) as error:
        raise WorkbenchError("INVALID_PROJECT_METADATA", str(error)) from error
    has_beziers = any(isinstance(item.geometry, BezierPath) for item in drawing.entities)
    has_grids = bool(drawing.height_grids)
    has_roles = bool(drawing.contour_roles)
    has_setup = any(isinstance(row, CamOperation) and row.machining_setup_json is not None for row in drawing.cam_operations)
    has_relief = any(isinstance(row, ReliefOperation) for row in drawing.cam_operations)
    has_l_relief = any(isinstance(row, LReliefOperation) for row in drawing.cam_operations)
    has_keepout_relief = any(isinstance(row, KeepoutReliefOperation) for row in drawing.cam_operations)
    has_two_tool_relief = any(isinstance(row, TwoToolReliefOperation) for row in drawing.cam_operations)
    has_rough_ball_relief = any(isinstance(row, RoughBallReliefOperation) for row in drawing.cam_operations)
    has_cam_state = any(not operation.enabled or operation.dependency_hash is not None for operation in drawing.cam_operations)
    metadata = (rectangle is not None or split_pair is not None or convex is not None or capsule is not None or plan is not None or draft is not None
                or has_relief or has_cam_state or has_setup or has_roles or has_grids
                or has_beziers or bool(drawing.groups or drawing.sources))
    version = (21 if rectangle is not None else 20 if has_rough_ball_relief else 19 if split_pair is not None else 18 if convex is not None
               else 17 if has_two_tool_relief else 16 if has_keepout_relief
               else 15 if mixed else 14 if capsule is not None else 13 if plan is not None
               else 12 if has_l_relief else 11 if draft is not None else 10 if has_relief
               else 9 if has_cam_state else 8 if has_setup
               else 7 if has_roles else 6 if has_grids else 5 if has_beziers
               else 4 if metadata else 3 if drawing.cam_operations else 2)
    data = {"schema_version": version,
            "units": PROJECT_UNITS, "layers": [layer.as_dict() for layer in drawing.layers],
            "entities": [item.as_dict() for item in drawing.entities]}

    if draft is not None:
        data["recipe_pair_draft"] = draft
    if plan is not None:
        data["recipe_pair_plan"] = plan
    if capsule is not None:
        data["capsule_contour_plan"] = capsule
    if convex is not None:
        data["convex_line_contour_plan"] = convex
    if split_pair is not None:
        data["split_convex_recipe_pair_plan"] = split_pair
    if rectangle is not None:
        data["rectangle_contour_plan"] = rectangle
    if metadata:
        data["groups"] = [group.as_dict() for group in drawing.groups]
        data["sources"] = [source.as_dict() for source in drawing.sources]
    if version >= 6:
        data["height_grids"] = [grid.as_project_row() for grid in drawing.height_grids]
    if version >= 7:
        data["contour_roles"] = [{"entity_id": entity_id, "role": role}
                                 for entity_id, role in drawing.contour_roles]

    if metadata or drawing.cam_operations:
        rows = []
        for operation in drawing.cam_operations:
            parameters = json.loads(operation.settings_json)
            row = {"id": operation.id, "request_id": operation.request_id, "plan_hash": operation.plan_hash,
                   "source_hash": operation.source_hash, "parameters": parameters}
            if version >= 9:
                row.update(enabled=operation.enabled, dependency_hash=operation.dependency_hash)
            if version >= 10:
                from . import relief_job
                row["kind"] = relief_job.kind_of(operation) if isinstance(operation, ReliefOperation) else relief_job.PLANAR
            if isinstance(operation, ReliefOperation):
                try:
                    relief_job.require_grid_id(operation.grid_id)
                    if isinstance(operation, (TwoToolReliefOperation, RoughBallReliefOperation)) and (
                            type(operation.request_id) is not str or not operation.request_id.strip()):
                        raise ValueError("双刀离线复核须含有效创建请求。")
                    if not all(_cam_hash(value) for value in (operation.dependency_hash, operation.request_hash,
                                                              operation.plan_hash, operation.source_hash)):
                        raise ValueError("浮雕工序摘要无效。")
                    normalize_settings = (relief_job.normalized_rough_ball_settings
                                          if isinstance(operation, RoughBallReliefOperation)
                                          else relief_job.normalized_two_tool_settings
                                          if isinstance(operation, TwoToolReliefOperation) else relief_job.normalized_settings)
                    row.update(grid_id=operation.grid_id, request_hash=operation.request_hash,
                               parameters=normalize_settings(parameters))
                    if isinstance(operation, LReliefOperation):
                        row["corner_cutout_work_mm"] = relief_job.normalize_l_corner(
                            row["parameters"], operation.corner_cutout_work_mm)
                    elif isinstance(operation, KeepoutReliefOperation):
                        row["keepout_work_mm"] = relief_job.normalize_keepout(
                            row["parameters"], operation.keepout_work_mm)
                except (WorkbenchError, ValueError, TypeError, OverflowError) as error:
                    raise WorkbenchError("INVALID_PROJECT_METADATA", str(error)) from error
                rows.append(row)
                continue
            row["entity_ids"] = list(operation.entity_ids)
            if version >= 8:
                row["machining_setup"] = None
                if operation.machining_setup_json is not None:
                    try:
                        row["machining_setup"] = normalize_machining_setup(
                            json.loads(operation.machining_setup_json), parameters)
                    except (KeyError, TypeError, ValueError, OverflowError) as error:
                        raise WorkbenchError("INVALID_PROJECT_METADATA", str(error)) from error
            rows.append(row)
        if has_setup:
            try:
                check_shared_identities(row["machining_setup"] for row in rows if row.get("machining_setup") is not None)
            except ValueError as error:
                raise WorkbenchError("INVALID_PROJECT_METADATA", str(error)) from error
        data["cam_operations"] = rows

    if drawing.r12_source_index is not None:
        data.update(schema_version=22, design_schema_version=version, r12_source_index=drawing.r12_source_index.wire())
        if trace is not None:
            data.update(schema_version=23, r12_trace_plan=trace)
    if any(isinstance(item.geometry, (DesignPoint, Ellipse)) for item in drawing.entities):
        data.update(schema_version=24, base_schema_version=data["schema_version"])
    if any(isinstance(item.geometry, CurveChain) for item in drawing.entities):
        data.update(schema_version=25, curve_base_schema_version=data["schema_version"])

    if any(isinstance(e.geometry, CurveChain) and e.geometry.joins for e in drawing.entities):
        data.update(schema_version=26, node_base_schema_version=data["schema_version"])
    collections = [g.id for g in drawing.groups if g.kind == "collection"]
    if collections:
        data.update(schema_version=27, layout_base_schema_version=data["schema_version"],
                    design_collection_ids=collections)
    if text_ids:
        data.update(schema_version=28, text_base_schema_version=data["schema_version"])
    if has_bound_text:
        data.update(schema_version=29, path_text_base_schema_version=28)
    if drawing.design_paints:
        data.update(schema_version=30, paint_base_schema_version=data["schema_version"],
                    design_paints=[paint.as_dict() for paint in drawing.design_paints])
    if drawing.dimensions:
        data.update(schema_version=31, dimension_base_schema_version=data["schema_version"],
                    dimensions=[dim.as_dict() for dim in drawing.dimensions])
    origins = {g.id: g.design_origin.wire() for g in drawing.height_grids if g.design_origin is not None}
    if drawing.spatial_objects or origins:
        data.update(schema_version=32, spatial_base_schema_version=data["schema_version"],
                    spatial_frame="design_xyz_mm", spatial_height_origins=origins,
                    spatial_objects=[o.wire() for o in drawing.spatial_objects])
    image_sources = {g.id:g.image_mapping.wire() for g in drawing.height_grids if g.image_mapping is not None}
    if image_sources:
        data.update(schema_version=33, image_height_base_schema_version=32, image_height_sources=image_sources)
    recipes = {g.id:g.section_recipe.wire() for g in drawing.height_grids if g.section_recipe is not None}
    if recipes:
        data.update(schema_version=34, section_relief_base_schema_version=data["schema_version"], section_relief_history=recipes)
    art = {g.id:g.art_recipe.wire() for g in drawing.height_grids if g.art_recipe is not None}
    if art:
        data.update(schema_version=35, art_surface_base_schema_version=data["schema_version"], art_surface_history=art)
    if drawing.spatial_curve_links:
        data.update(schema_version=36, spatial_curve_base_schema_version=data["schema_version"],
                    spatial_curve_history=[r.wire() for r in drawing.spatial_curve_links])
    if drawing.surface_recipes:
        from .free_surface import FreeSurface
        from .surface_repair import SurfaceRepair
        version=(39 if any(type(r) is SurfaceRepair for r in drawing.surface_recipes) else
                 38 if any(type(r) is FreeSurface for r in drawing.surface_recipes) else 37)
        data.update(schema_version=version,basic_surface_base_schema_version=data["schema_version"],
                    basic_surface_history=[r.wire() for r in drawing.surface_recipes])
    if drawing.scan_history:
        data.update(schema_version=40,scan_mesh_base_schema_version=data["schema_version"],
                    scan_mesh_history=[r.wire() for r in drawing.scan_history])
    if drawing.sculpt_layers:
        data.update(schema_version=41,sculpt_base_schema_version=data["schema_version"],
                    sculpt_layers=[r.wire() for r in drawing.sculpt_layers])
    if drawing.process_catalog:
        data.update(schema_version=42, catalog_base_schema_version=data["schema_version"],
                    process_catalog=[r.wire() for r in drawing.process_catalog])
    if drawing.fixture_setup_json is not None:
        data.update(schema_version=43, fixture_base_schema_version=data["schema_version"],
                    fixture_setup=json.loads(drawing.fixture_setup_json))
    op_groups = {op.id: op.process_group for op in drawing.cam_operations if op.process_group is not None}
    if op_groups:
        from .process_tree import read_groups
        data.update(schema_version=44, tree_base_schema_version=data["schema_version"],
                    operation_groups=read_groups(op_groups))
    if drawing.path_edits_json is not None:
        data.update(schema_version=45,path_edit_base_schema_version=data["schema_version"],
                    path_edit_intentions=json.loads(drawing.path_edits_json))

    def write(stream):
        json.dump(data, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")

    def bounded(temporary):
        if temporary.stat().st_size > _MAX_PROJECT_FILE_BYTES:
            raise WorkbenchError("PROJECT_FILE_LIMIT", "工作台工程文件超过 128 MiB，未覆盖目标。")
        if overwrite:
            # A writable directory alone must not let atomic replace erase a
            # deliberately read-only project. Other OS/ACL errors still propagate.
            try:
                info = path.stat()
            except FileNotFoundError:
                pass  # Preserve existing Save behavior when the former file is gone.
            else:
                if not info.st_mode & 0o222 or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY:
                    raise WorkbenchError("READ_ONLY_PROJECT", "当前工程文件为只读，请另存到新文件名。")
        if before_publish is not None:
            before_publish()

    return _atomic_write(path, write, verify=bounded, overwrite=overwrite)


def _r12_target(drawing: Drawing):
    if drawing.spatial_objects:
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "R12 不保存空间设计对象；请另存原生工程或明确选二维层。")
    if drawing.height_grids:
        raise WorkbenchError("UNSUPPORTED_GEOMETRY", "R12 不保存高度网格。请另存工作台工程，或明确只导出指定二维图层。")
    target = ezdxf.new("R12")
    target.encoding = "gbk"
    target.header["$DWGCODEPAGE"] = "ANSI_936"
    for layer in drawing.layers:
        record = target.layers.get(layer.name) if layer.name in target.layers else target.layers.new(layer.name)
        record.color = layer.color
        if layer.off:
            record.off()
        if layer.frozen:
            record.freeze()
        if layer.locked:
            record.lock()
    space = target.modelspace()
    for item in drawing.entities:
        issue = file_exchange.geometry_blocker(item.geometry)
        if issue:
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", issue[1])
        attrs = {"layer": item.layer, "color": item.color}
        match item.geometry:
            case DesignPoint(location):
                space.add_point(location, dxfattribs=attrs)
            case Line(start, end):
                space.add_line(start, end, dxfattribs=attrs)
            case Circle(center, radius):
                space.add_circle(center, radius, dxfattribs=attrs)
            case Arc(center, radius, start, end):
                space.add_arc(center, radius, start, end, dxfattribs=attrs)
            case Polyline(vertices, closed):
                space.add_polyline2d([(v.x, v.y, v.bulge) for v in vertices], format="xyb",
                                      close=closed, dxfattribs=attrs)
    return target


def _r12_bytes(drawing: Drawing) -> bytes:
    """Use the normal R12 writer without touching the filesystem."""
    try:
        target = _r12_target(drawing)
        stream = StringIO(newline="\r\n")
        target.write(stream)
        return stream.getvalue().encode(target.encoding)
    except (DXFError, UnicodeError, ValueError) as error:
        raise WorkbenchError("IO_ERROR", f"无法编码 R12 DXF。{error}") from error


def export_dxf(drawing: Drawing, path: Path, *, before_publish=None) -> int:
    if path.suffix.lower() != ".dxf":
        raise WorkbenchError("INVALID_FILE", "导出文件名应以 .dxf 结尾。")
    try:
        target = _r12_target(drawing)
        def verify(temporary):
            _verify_dxf(drawing, temporary)
            if before_publish is not None:
                before_publish()

        return _atomic_write(path, target.write, encoding=target.encoding, newline="\r\n", verify=verify)
    except (DXFError, UnicodeError, ValueError) as error:
        raise WorkbenchError("IO_ERROR", f"无法写出 R12 DXF。{error}") from error


def _verify_dxf(expected: Drawing, path: Path) -> None:
    try:
        actual = read_dxf(path, "mm", preserve_layer_state=True)
    except WorkbenchError as error:
        raise WorkbenchError("DXF_VERIFY_FAILED", f"导出文件回读失败。{error}") from error
    layers = {layer.name: layer for layer in actual.layers}
    if any(layers.get(layer.name) != layer for layer in expected.layers):
        raise WorkbenchError("DXF_VERIFY_FAILED", "回读的图层、色号或状态与工程不一致。")
    before = [(item.geometry, item.layer, item.color) for item in expected.entities]
    after = [(item.geometry, item.layer, item.color) for item in actual.entities]
    if before != after:
        raise WorkbenchError("DXF_VERIFY_FAILED", "回读的图形、图层或色号与工程不一致。")

