"""Recorded, not authenticated, native R12 source identity. No role or geometry matching."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
import re

from ezdxf.lldxf.tagger import ascii_tags_loader

from .document import WorkbenchError
from .geometry import geometry_dict, geometry_type

MAX_BYTES = 32 * 1024 * 1024
MAX_ROWS = 16_384
MAX_QUERY = 32
MAX_ROLE_REVIEW_ROWS = 12
NATIVE = frozenset(("LINE", "ARC", "CIRCLE", "POLYLINE"))
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[0-9a-f]{32}\Z")


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _digest(value):
    wire = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(wire.encode("utf-8")).hexdigest()


def geometry_sha(geometry):
    # Compare geometry in project millimetres, not JSON int/float spellings, style or current list order.
    def normalize(value):
        if type(value) in (int, float):
            return float(value) if value else 0.0
        if isinstance(value, list):
            return [normalize(v) for v in value]
        return value
    return _digest({"type": geometry_type(geometry), **{k: normalize(v) for k, v in geometry_dict(geometry).items()}})


def _unsupported(detail):
    raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", detail)


def native_inventory(snapshot):
    """Independent linear census of raw ENTITIES roots, excluding linked VERTEX/SEQEND.

    An ezdxf entity silently dropped/repaired must not shift all following source ordinals.
    Original handles, when present, must agree too; generated handles are never used as identity.
    """
    rows = []
    handles = set()
    section = None
    need_name = need_version = polyline = seen_entities = eof = root = seen_ac1009 = False
    with TextIOWrapper(BytesIO(snapshot), encoding="latin1", newline=None) as stream:
        for code, value in ascii_tags_loader(stream):
            value = value.strip()
            if need_name:
                if code != 2 or not value:
                    _unsupported("无法确定原 DXF 段名。")
                section, need_name = value, False
                if section == "ENTITIES":
                    if seen_entities:
                        _unsupported("重复的 ENTITIES 段没有唯一原序。")
                    seen_entities = True
                continue
            if need_version:
                if code != 1 or value != "AC1009" or seen_ac1009:
                    _unsupported("原始文件必须明确且唯一声明 AC1009，不能用解析器升级后的版本代替。")
                seen_ac1009, need_version = True, False
                continue
            if section == "HEADER" and code == 9 and value == "$ACADVER":
                need_version = True
                continue
            if code == 0 and value == "SECTION":
                if section is not None:
                    _unsupported("段未结束，无法确定原序。")
                need_name, root = True, False
            elif code == 0 and value == "ENDSEC":
                if section is None or polyline:
                    _unsupported("段或二维多段线的原始记录不完整。")
                section, root = None, False
            elif code == 0 and value == "EOF":
                if section is not None or need_name or stream.read().strip():
                    _unsupported("DXF 结束位置不明确。")
                eof = True
            elif section == "ENTITIES":
                if code == 0:
                    root = False
                    if value == "VERTEX" and polyline:
                        continue
                    if value == "SEQEND" and polyline:
                        polyline = False
                        continue
                    if value not in NATIVE or polyline or len(rows) >= MAX_ROWS:
                        _unsupported("仅支持数量受限、原生且一对一的 R12 模型空间几何。")
                    rows.append([value, None])
                    polyline, root = value == "POLYLINE", True
                elif code == 5 and root:
                    handle = value.upper()
                    if rows[-1][1] is not None or not re.fullmatch(r"[0-9A-F]{1,16}", handle) or handle in handles:
                        _unsupported("原图句柄重复或不明确。")
                    rows[-1][1] = handle
                    handles.add(handle)
                elif code == 67 and value != "0":
                    _unsupported("原序核对不接受纸空间或不明确的空间。")
        if not seen_entities or not seen_ac1009 or not eof or not rows:
            _unsupported("需要明确声明 AC1009、非空且完整的文本 R12 模型空间。")
    return rows


@dataclass(frozen=True, slots=True)
class Origin:
    ordinal: int
    original_id: str
    original_type: str
    geometry_sha256: str

    def wire(self):
        return {"ordinal": self.ordinal, "original_id": self.original_id,
                "original_type": self.original_type, "geometry_sha256": self.geometry_sha256}


@dataclass(frozen=True, slots=True)
class R12SourceIndex:
    source_id: str
    source_sha256: str
    entries: tuple[Origin, ...]

    def wire(self):
        body = {"scope": "native_r12_modelspace_1based_v1", "source_id": self.source_id,
                "source_sha256": self.source_sha256, "entries": [row.wire() for row in self.entries]}
        return body | {"index_sha256": _digest(body)}


def _validate_origin(item, pos):
    if (type(item) is not Origin or type(item.ordinal) is not int or item.ordinal != pos
            or not _matches(_ID, item.original_id) or type(item.original_type) is not str
            or item.original_type not in NATIVE or not _matches(_HEX64, item.geometry_sha256)):
        raise ValueError("原 R12 序号、几何类型或摘要无效。")


def read_index(row):
    if (type(row) is not dict
            or row.keys() != {"scope", "source_id", "source_sha256", "entries", "index_sha256"}
            or row["scope"] != "native_r12_modelspace_1based_v1"
            or not _matches(_ID, row["source_id"]) or not _matches(_HEX64, row["source_sha256"])
            or type(row["entries"]) is not list
            or not 1 <= len(row["entries"]) <= MAX_ROWS):
        raise ValueError("原 R12 来源索引结构或范围无效。")
    entries = []
    for item in row["entries"]:
        if type(item) is not dict or item.keys() != {"ordinal", "original_id", "original_type", "geometry_sha256"}:
            raise ValueError("原 R12 序号条目无效。")
        entry = Origin(**item)
        _validate_origin(entry, len(entries) + 1)
        entries.append(entry)
    index = R12SourceIndex(row["source_id"], row["source_sha256"], tuple(entries))
    if not _matches(_HEX64, row["index_sha256"]) or index.wire()["index_sha256"] != row["index_sha256"]:
        raise ValueError("原 R12 来源索引摘要不符。")
    return index


def validate(drawing):
    from .document import DrawingSource, IDENTITY_XY

    index = drawing.r12_source_index
    if (type(index) is not R12SourceIndex or not _matches(_ID, index.source_id)
            or not _matches(_HEX64, index.source_sha256) or type(index.entries) is not tuple
            or not 1 <= len(index.entries) <= MAX_ROWS):
        raise ValueError("原 R12 来源索引缺少有效身份。")
    sources = [s for s in drawing.sources if isinstance(s, DrawingSource) and s.id == index.source_id]
    if (len(sources) != 1 or sources[0].kind != "dxf" or sources[0].source_unit != "mm"
            or sources[0].unit_basis != "explicit" or sources[0].to_project_mm != IDENTITY_XY):
        raise ValueError("原 R12 来源索引与导入实例不符。")
    ids = []
    for pos, item in enumerate(index.entries, 1):
        _validate_origin(item, pos)
        ids.append(item.original_id)
    live = {e.id for e in drawing.entities}
    if len(set(ids)) != len(ids) or tuple(i for i in ids if i in live) != sources[0].entity_ids:
        raise ValueError("原 R12 成员重复或与当前来源不符。")


def inspect(drawing, source_id, source_sha256, ordinals):
    request = not (source_id is None and source_sha256 is None and ordinals is None)
    if request and (not _matches(_ID, source_id) or not _matches(_HEX64, source_sha256)
                    or type(ordinals) is not list or not 1 <= len(ordinals) <= MAX_QUERY
                    or any(type(n) is not int or not 1 <= n <= MAX_ROWS for n in ordinals)
                    or len(set(ordinals)) != len(ordinals)):
        raise WorkbenchError("INVALID_ARGUMENT", "查询须给原文件 SHA-256、导入实例 ID 和 1–32 个不同的正整数原序号。")
    index = drawing.r12_source_index
    report = {"scope": "native_r12_source_index", "authenticated": False, "ordinal_basis": "original_modelspace_1based",
              "geometry_comparison": "project_mm_shape_only", "rows": []}
    if index is None:
        return report | {"status": "unknown", "reason": "no_recorded_source_index"}
    report.update(status="recorded", source_id=index.source_id, source_sha256=index.source_sha256,
                  original_count=len(index.entries))
    if not request:
        return report
    if source_id != index.source_id or source_sha256 != index.source_sha256:
        raise WorkbenchError("R12_SOURCE_MISMATCH", "原文件字节摘要或导入实例与当前工程记录不符。")
    if any(n > len(index.entries) for n in ordinals):
        raise WorkbenchError("INVALID_ARGUMENT", "原序号超出本次导入记录。")
    live = {e.id: e for e in drawing.entities}
    for n in ordinals:
        original = index.entries[n - 1]
        entity = live.get(original.original_id)
        current = geometry_sha(entity.geometry) if entity else None
        report["rows"].append(original.wire() | {
            "current_id": entity.id if entity else None, "current_geometry_sha256": current,
            "status": "missing" if entity is None else "unchanged" if current == original.geometry_sha256 else "modified"})
    return report
