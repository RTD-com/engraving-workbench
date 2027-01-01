"""Bounded JDP 5.21 design import and separate, read-only recorded data."""

from dataclasses import dataclass, field
from hashlib import sha256
from math import isfinite
from pathlib import Path
from struct import Struct
from uuid import uuid4

from .document import Drawing, DrawingGroup, Entity, Layer, WorkbenchError
from .height_grid import DESIGN_Z, MAX_HEIGHT_SAMPLES, SOURCE_Z, HeightGrid
from .jdp import (
    _COMPOSITE_KIND, _HEADER_SIZE, _LAYER, _LOCKED, _OBJECT, _PAIR, _ROUND_KIND, _UINT16,
    _UINT32, _VERSION, _VISIBLE, _aci, _composite_header, _drawable_object_header, _invalid, _load,
    _object, _object_header, _read,
)

_GROUP = 17
_PATH = 19
_RELIEF = 256
_JOB = 104
_MAX_FILE_BYTES = 128 * 1024 * 1024
_MAX_LAYERS = 512
_MAX_OBJECTS = 50_000
_MAX_PLANAR_SEGMENTS = 300_000
_MAX_GROUPS = 4_096
_MAX_GROUP_DEPTH = 32
_MAX_EXTRA_ROWS = 1_024
_MAX_RELIEF_POINTS = MAX_HEIGHT_SAMPLES
_MAX_PATH_RECORDS = 100_000
_MAX_PATH_POINTS = 2_000_000
_RELIEF_DESC = Struct("<2f2I2fI")
_Z = Struct("<f")
_XYZ = Struct("<3f")
_ARC_RAW = Struct("<8f")
_CONTROL_RAW = Struct("<if")
_PATH_RAW_FIELDS = Struct("<4f")
JDP_PAGE_DEFAULT = 128
JDP_PAGE_LIMIT = 512
JDP_PAGE_INDEX = 0xFFFFFFFF


def _unknown(offset, message):
    error = WorkbenchError("UNSUPPORTED_JDP_RECORD", f"JDP 偏移 0x{offset:X}。{message}")
    error.offset = offset
    return error


def _text(data, offset, end):
    try:
        return data[offset:end].split(b"\0", 1)[0].decode("gbk")
    except UnicodeError as error:
        raise _invalid(offset, "文本编码无效。") from error


@dataclass(frozen=True, slots=True)
class _Record:
    kind: int
    start: int
    end: int
    children: tuple["_Record", ...] = ()


@dataclass(slots=True)
class _Sections:
    layers: list[tuple[str, int, Layer, tuple[_Record, ...]]] = field(default_factory=list)
    paths: list[_Record] = field(default_factory=list)
    relief: list[_Record] = field(default_factory=list)
    extras: list[tuple[int, int]] = field(default_factory=list)
    groups: int = 0
    planar: int = 0
    objects: int = 0
    planar_segments: int = 0
    auxiliary_job: bool = False

    def summary(self):
        return {"format": "JDP", "jdp_version": "0x5021", "units": "mm",
                "scope": "bounded_section_inventory_only", "planar_count": self.planar,
                "group_count": self.groups, "reference_path_count": len(self.paths),
                "relief_count": len(self.relief), "auxiliary_job_present": self.auxiliary_job,
                "declared_extra_objects": [{"object_type": kind, "declared_count": count}
                                           for kind, count in self.extras],
                "layers": [{"name": name, "top_level_objects": len(records)}
                           for name, _, _, records in self.layers]}


def _relief_header(data, record):
    start = record.start + _OBJECT.size + 20
    dx, dy, nx, ny, x0, y0, count = _read(_RELIEF_DESC, data, start, record.end)
    if not all(map(isfinite, (dx, dy, x0, y0))) or min(dx, dy) <= 0:
        raise _invalid(start, "浮雕原点或采样间距无效。")
    if not nx or not ny or not 1 <= count == nx * ny <= _MAX_RELIEF_POINTS:
        raise _invalid(start + 8, "浮雕网格尺寸或点数无效。")
    z_start = start + _RELIEF_DESC.size
    color_marker = z_start + _Z.size * count
    color_start = color_marker + _UINT32.size
    if color_start + 3 * count != record.end:
        raise _invalid(start + 24, "浮雕高度或颜色长度与父边界不一致。")
    marker, = _read(_UINT32, data, color_marker, record.end)
    return {"nx": nx, "ny": ny, "sample_count": count, "origin_xy_mm": [x0, y0],
            "pitch_xy_mm": [dx, dy], "color_marker_raw": marker}, z_start, color_start


def _path_header(data, record):
    # Relative lengths of the covered 19 / 18 / 5 layout, not file positions.
    header = record.start
    subgroup, chain = header + 91, header + 151
    limit = record.end
    link_count, = _read(_UINT32, data, subgroup - 4, limit)
    family, inner_end = _read(_PAIR, data, subgroup, limit)
    chain_count, = _read(_UINT32, data, chain - 4, limit)
    kind, chain_end = _read(_PAIR, data, chain, limit)
    if (family, kind, link_count, chain_count) != (18, 5, 1, 1):
        raise _unknown(header, "未覆盖的已有路径分组布局。")
    if inner_end != limit or chain_end != limit:
        raise _invalid(subgroup, "已有路径的父子结束地址不一致。")
    tail_count, = _read(_UINT32, data, chain + 52, limit)
    first = chain + 56
    if not 1 <= tail_count <= min(_MAX_PATH_RECORDS, (limit - first) // _UINT16.size):
        raise _invalid(chain + 52, "已有路径记录数超出边界。")
    return chain, tail_count, first


def _located(error, layer, path, start):
    if hasattr(error, "index_path"):
        return error
    where = "/".join(map(str, path)) or "层首"
    wrapped = WorkbenchError(error.code, f"图层 {layer} [{where}]，记录起点 0x{start:X}。{error}")
    wrapped.source_layer, wrapped.index_path = layer, tuple(path)
    wrapped.object_offset, wrapped.offset = start, getattr(error, "offset", None)
    return wrapped


def _records(data, cursor, limit, count, index, layer, parents=(), *, exact=True):
    depth = len(parents)
    if depth > _MAX_GROUP_DEPTH:
        raise _unknown(cursor, "JDP 分组嵌套超出读取上限。")
    if count > min(_MAX_OBJECTS - index.objects, (limit - cursor) // _OBJECT.size):
        raise _invalid(cursor, "JDP 对象数量超出所在范围或读取上限。")
    rows = []
    for ordinal in range(count):
        path = (*parents, ordinal)
        try:
            fields = _object_header(data, cursor, limit)
            kind, end = fields[:2]
            index.objects += 1
            if index.objects > _MAX_OBJECTS:
                raise _invalid(cursor, "JDP 对象数量超出读取上限。")
            children = ()
            if kind == _GROUP:
                _drawable_object_header(data, cursor, end)
                index.groups += 1
                if index.groups > _MAX_GROUPS or not fields[-1]:
                    raise _invalid(cursor + 32, "JDP 分组为空或超过分组上限。")
                children, _ = _records(data, cursor + _OBJECT.size, end, fields[-1], index, layer, path)
            elif kind in (_COMPOSITE_KIND, _ROUND_KIND):
                index.planar += 1
                n = _composite_header(data, cursor + _OBJECT.size, end)[1] if kind == _COMPOSITE_KIND else 1
                index.planar_segments += n
                if index.planar_segments > _MAX_PLANAR_SEGMENTS:
                    raise _invalid(cursor, "JDP 二维子段数超过读取上限。")
            elif kind not in (_RELIEF, _PATH) or depth:
                raise _unknown(cursor, f"未覆盖的对象类型 {kind} 或所在层次。")
            record = _Record(kind, cursor, end, children)
            if kind == _RELIEF:
                _relief_header(data, record)
                index.relief.append(record)
            elif kind == _PATH:
                _path_header(data, record)
                index.paths.append(record)
            rows.append(record)
            cursor = end
        except WorkbenchError as error:
            if hasattr(error, "index_path"):
                raise
            raise _located(error, layer, path, cursor) from error
    if exact and cursor != limit:
        raise _invalid(cursor, "JDP 分组子对象没有精确读到父边界。")
    return tuple(rows), cursor


def _sections(data):
    size = len(data)
    if size > _MAX_FILE_BYTES:
        raise WorkbenchError("JDP_FILE_LIMIT", "JDP 文件超出本入口读取上限。")
    if size < _HEADER_SIZE or data[:8] != b"JDPAINT\0":
        raise _invalid(0, "文件签名或头部长度无效。")
    version, = _read(_UINT32, data, 0x14, size)
    if version != _VERSION:
        raise WorkbenchError("UNSUPPORTED_JDP_VERSION", "当前只支持 JDP 5.21（0x5021）。")
    tally, layer_table = _read(_PAIR, data, 0xE4, size)
    layer_start, layer_end = _read(_PAIR, data, 0x24, size)
    if not _HEADER_SIZE <= layer_start == layer_table - 8 < layer_table < layer_end <= tally < size:
        raise _invalid(0x24, "设计层、加工记录或尾表边界无效。")
    section_kind, linked_table = _read(_PAIR, data, layer_start, layer_end)
    if section_kind != 0 or linked_table != layer_table:
        raise _unknown(layer_start, "未覆盖的 JDP 图层区段头。")
    count, _ = _read(_PAIR, data, tally, size)
    if count > _MAX_EXTRA_ROWS or tally + (count + 1) * _PAIR.size != size:
        raise _invalid(tally, "JDP 尾部声明表长度无效。")
    index = _Sections()
    for offset in range(tally + 8, size, 8):
        declared, kind = _read(_PAIR, data, offset, size)
        if declared:
            index.extras.append((kind, declared))
    if layer_end < tally:
        job, = _read(_UINT32, data, 0x30, size)
        if not layer_end <= job <= tally - 8:
            raise _invalid(0x30, "无法定位独立的已知加工附属区段。")
        kind, job_end = _read(_PAIR, data, job, tally)
        if kind != _JOB:
            raise _unknown(job, "未覆盖的加工附属区段类型。")
        if not job + 8 <= job_end <= tally:
            raise _invalid(job, "加工附属区段边界无效。")
        # Auxiliary bytes outside the layer area are not decoded or used as geometry.
        index.auxiliary_job = True
    count, = _read(_UINT32, data, layer_table, layer_end)
    cursor = layer_table + 4
    if count > min(_MAX_LAYERS, (layer_end - cursor) // _LAYER.size):
        raise _invalid(layer_table, "JDP 图层数量超出边界。")
    names = set()
    for _ in range(count):
        layer_offset = cursor
        _, _, flags, _, first, second, color, ordinal, _, _, n = _read(_LAYER, data, cursor, layer_end)
        if (first, second) != (1, 1):
            raise _unknown(cursor, "未覆盖的图层属性。")
        name = _text(data, cursor + 32, cursor + 64)
        cursor += _LAYER.size
        if not name and not n:
            continue
        name = name or f"图层{ordinal}"
        key = name.casefold()
        if key in names:
            raise _unknown(layer_offset, "JDP 图层名称重复。")
        names.add(key)
        layer = Layer(name, _aci(color, layer_offset + 22), off=not flags & _VISIBLE,
                      locked=bool(flags & _LOCKED))
        try:
            records, cursor = _records(data, cursor, layer_end, n, index, name, exact=False)
        except WorkbenchError as error:
            if hasattr(error, "index_path"):
                raise
            raise _located(error, name, (), layer_offset) from error
        index.layers.append((name, color, layer, records))
    if cursor != layer_end:
        raise _invalid(cursor, "JDP 图层没有精确读到声明的结束地址。")
    return index


def inspect_jdp_sections(path: Path, *, offset=0, limit=JDP_PAGE_DEFAULT, review_layers=False,
                         layer=None, index_path=None, source_sha256=None) -> dict:
    """Classify known frames without loading private payloads into a project."""
    _page(0, offset, limit)
    if type(review_layers) is not bool:
        raise WorkbenchError("INVALID_ARGUMENT", "review_layers 必须是布尔值。")
    if review_layers:
        from .jdp_design_layers import review
        return review(path, layer, index_path, source_sha256, offset, limit)
    if any(v is not None for v in (layer, index_path, source_sha256)):
        raise WorkbenchError("INVALID_ARGUMENT", "只有明确选择分层核对时才接受来源或组路径。")

    def inspect(data):
        index = _sections(data)
        issues = []
        count = 0

        def visit(records, name, color, parents=()):
            nonlocal count
            for ordinal, record in enumerate(records):
                indices = (*parents, ordinal)
                if record.kind == _GROUP:
                    visit(record.children, name, color, indices)
                elif record.kind in (_COMPOSITE_KIND, _ROUND_KIND):
                    try:
                        _object(data, record.start, record.end, name, color)
                    except WorkbenchError as error:
                        # The section pass validated the next object boundary.
                        # Never continue through an unframed or truncated parent.
                        count += 1
                        if count > offset and len(issues) < limit:
                            issues.append({"layer": name, "index_path": list(indices),
                                           "object_offset": record.start, "end_exclusive": record.end,
                                           "issue_offset": getattr(error, "offset", None), "code": error.code,
                                           "segment_type": getattr(error, "segment_type", None),
                                           "message": str(error)})

        for name, color, _, records in index.layers:
            visit(records, name, color)
        return {**index.summary(), "design_blocker_count": count, "design_blockers": issues,
                "offset": offset, "next_offset": offset + limit if offset + limit < count else None}

    return _load(path, None, inspect)


def _snapshot(data):
    if len(data) > _MAX_FILE_BYTES:
        raise WorkbenchError("JDP_FILE_LIMIT", "JDP 文件超过分层核对上限。")
    # Bind indexing, hashing and decoding to the same immutable bytes.
    return bytes(data)


def _source_digest(data, expected=None):
    digest = sha256(data).hexdigest()
    if expected is not None and digest != expected:
        raise WorkbenchError("JDP_SOURCE_CHANGED", "来源内容已变化。请重新核对图层和组内位置。")
    return digest


def _validate_layer_selection(name, digest):
    if type(name) is not str or not 1 <= len(name) <= 32 or "\0" in name:
        raise WorkbenchError("INVALID_ARGUMENT", "请选择目录中完整、区分大小写的图层名称。")
    if type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise WorkbenchError("INVALID_ARGUMENT", "按层读取须带上目录返回的完整来源摘要。")


def read_jdp_design_only(path: Path, *, layer_name=None, source_sha256=None) -> tuple[Drawing, dict]:
    selected = layer_name is not None or source_sha256 is not None
    if selected:
        _validate_layer_selection(layer_name, source_sha256)

    def read(data):
        if selected:
            data = _snapshot(data)
            _source_digest(data, source_sha256)
        index = _sections(data)
        return _design_from_frames(data,index,layer_name,source_sha256)

    return _load(path, None, read)


def _design_from_frames(data,index,layer_name=None,source_sha256=None,*,combined=False,section_review=None):
    # The combined reader can keep empty layers and a relief-only design; the legacy
    # strict all-planar and selected-layer entry points retain their previous scope.
    selected = layer_name is not None
    entities: list[Entity] = []
    groups: list[tuple[str, str | None, list[str]]] = []
    layers = {}

    def add(records, name, color, parent=None, members=None, parents=()):
        for ordinal, record in enumerate(records):
            address = (*parents, ordinal)
            if record.kind in (_RELIEF, _PATH):
                continue
            if record.kind == _GROUP:
                key, direct = uuid4().hex, []
                groups.append((key, parent, direct))
                add(record.children, name, color, key, direct, address)
            else:
                try:
                    entity, _, _ = _object(data, record.start, record.end, name, color,
                                           section_review=section_review)
                except WorkbenchError as error:
                    raise _located(error, name, address, record.start) from error
                entities.append(entity)
                if members is not None:
                    members.append(entity.id)

    frames = index.layers
    if selected:
        frames = [row for row in frames if row[0] == layer_name]
        if not frames:
            raise WorkbenchError("LAYER_NOT_FOUND", "未找到指定的目录图层。")
    for name, color, layer, records in frames:
        start = len(entities)
        add(records, name, color)
        if combined or len(entities) != start:
            layers[name.casefold()] = layer
    if not entities and not (combined and index.relief):
        raise WorkbenchError("NO_JDP_DESIGN", "没有可导入的二维设计，当前工程未改变。")
    layers.setdefault("0", Layer("0"))
    drawing = Drawing(tuple(layers.values()), tuple(entities), groups=tuple(
        DrawingGroup(key, f"组 {i}", tuple(members), parent)
        for i, (key, parent, members) in enumerate(groups, 1)
    )).with_import_source("jdp", "mm", "known_format")
    summary = index.summary()
    summary.update(scope="design_only", omitted_relief_count=len(index.relief),
                   omitted_recorded_path_count=len(index.paths), imported_planar_count=len(entities))
    if selected:
        summary.update(scope="one_design_layer_only", selected_layer=layer_name, source_sha256=source_sha256,
                       omitted_other_planar_count=index.planar - len(entities),
                       other_layers_geometry_verified=False)
    return drawing, summary


def _page(index, offset, limit):
    if any(type(value) is not int or not 0 <= value <= JDP_PAGE_INDEX for value in (index, offset)):
        raise WorkbenchError("INVALID_ARGUMENT", "对象序号和分页起点须为非负整数。")
    if type(limit) is not int or not 1 <= limit <= JDP_PAGE_LIMIT:
        raise WorkbenchError("INVALID_ARGUMENT", "每页须为 1 至 512 个数据点。")


def _at(records, index, name):
    if index >= len(records):
        raise WorkbenchError("OBJECT_NOT_FOUND", f"找不到这个{name}序号。")
    return records[index]


def inspect_jdp_relief_grid(path: Path, index: int, *, offset=0, limit=JDP_PAGE_DEFAULT) -> dict:
    _page(index, offset, limit)

    def read(data):
        row = _at(_sections(data).relief, index, "浮雕")
        header, z_start, color_start = _relief_header(data, row)
        count = header["sample_count"]
        samples = []
        stop = min(offset + limit, count)
        # Validate all heights in this record, even outside the returned page.
        for i in range(count):
            z, = _Z.unpack_from(data, z_start + i * 4)
            if not isfinite(z):
                raise _invalid(z_start + i * 4, "浮雕高度非有限。")
            if offset <= i < stop:
                c = color_start + i * 3
                samples.append({"row": i // header["nx"], "column": i % header["nx"],
                                "z_mm": z, "color_bytes": list(data[c:c + 3])})
        return {"scope": "read_only_relief_grid", "index": index, "record_start": row.start,
                **header, "samples": samples, "next_offset": stop if stop < count else None}

    return _load(path, None, read)


def read_jdp_height_grid(path: Path, index: int, *, name: str, z_datum_mm: float | None,
                          remaining_samples: int) -> HeightGrid:
    """Copy just the selected verified height record, preserving every source byte."""
    _page(index, 0, 1)

    def read(data):
        row = _at(_sections(data).relief, index, "浮雕")
        return _grid_from_frame(data, row, name=name, z_datum_mm=z_datum_mm, remaining_samples=remaining_samples)

    return _load(path, None, read)


def _grid_from_frame(data,row,*,name,z_datum_mm,remaining_samples,origin=None):
    header, z_start, color_start = _relief_header(data, row)
    count = header["sample_count"]
    if count > remaining_samples:
        raise WorkbenchError("HEIGHT_GRID_LIMIT", "所选浮雕超过工程剩余采样容量，未导入。")
    try:
        return HeightGrid(
            uuid4().hex, name, header["nx"], header["ny"], header["origin_xy_mm"],
            header["pitch_xy_mm"], data[z_start:z_start + count * _Z.size],
            data[color_start:row.end], header["color_marker_raw"],
            SOURCE_Z if z_datum_mm is None else DESIGN_Z, z_datum_mm, design_origin=origin,
        )
    except (TypeError, ValueError, OverflowError) as error:
        raise _invalid(row.start, str(error)) from error


def inspect_jdp_reference_path(path: Path, index: int, *, record_index=None,
                               offset=0, limit=JDP_PAGE_DEFAULT) -> dict:
    _page(index, offset, limit)
    if record_index is not None:
        _page(record_index, offset, limit)
    elif offset:
        raise WorkbenchError("INVALID_ARGUMENT", "按点分页需要明确的已有路径子记录序号。")

    def read(data):
        row = _at(_sections(data).paths, index, "已有路径")
        chain, count, cursor = _path_header(data, row)
        if record_index is not None and record_index >= count:
            raise WorkbenchError("OBJECT_NOT_FOUND", "找不到这个已有路径子记录。")
        name = _text(data, row.start + 56, row.start + 87)
        fields = _read(_PATH_RAW_FIELDS, data, chain + 36, row.end)
        if not all(map(isfinite, fields)):
            raise _invalid(chain + 36, "已有路径附加字段非有限。")
        counts = {}
        total_points = 0
        chosen = None
        for i in range(count):
            start = cursor
            kind, = _read(_UINT16, data, cursor, row.end)
            cursor += 2
            counts[kind] = counts.get(kind, 0) + 1
            picked = i == record_index
            if kind == 2:
                n, = _read(_UINT16, data, cursor, row.end)
                cursor += 2
                total_points += n
                if n < 2 or total_points > _MAX_PATH_POINTS or cursor + n * _XYZ.size > row.end:
                    raise _invalid(start, "已有路径坐标块点数或长度无效。")
                points, stop = [], min(offset + limit, n)
                for j in range(n):
                    xyz = _XYZ.unpack_from(data, cursor)
                    if not all(map(isfinite, xyz)):
                        raise _invalid(cursor, "已有路径坐标非有限。")
                    if picked and offset <= j < stop:
                        points.append(list(xyz))
                    cursor += _XYZ.size
                if picked:
                    chosen = {"points_mm_in_file_order": points, "point_count": n,
                              "next_offset": stop if stop < n else None}
            elif kind in (11, 12):
                layout = _ARC_RAW if kind == 11 else _CONTROL_RAW
                raw = _read(layout, data, cursor, row.end)
                if not all(map(isfinite, raw)):
                    raise _invalid(cursor, "已有路径附加字段非有限。")
                if picked:
                    if offset:
                        raise WorkbenchError("INVALID_ARGUMENT", "只有坐标记录可以按点分页。")
                    chosen = {"fields_raw": list(raw), "next_offset": None}
                cursor += layout.size
            else:
                raise _unknown(start, f"未覆盖的已有路径子记录 {kind}。")
            if picked:
                chosen.update(index=i, record_type=kind, start_offset=start, end_offset_exclusive=cursor)
        if cursor != row.end:
            raise _invalid(cursor, "已有路径没有精确读到父边界。")
        return {"scope": "read_only_recorded_path", "index": index, "name": name, "record_start": row.start,
                "record_count": count, "point_count_in_file": total_points, "header_fields_raw": list(fields),
                "counts_by_type": {str(key): value for key, value in counts.items()}, "record": chosen}

    return _load(path, None, read)
