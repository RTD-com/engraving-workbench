"""Engineering-mm spatial design records. No renderer, toolpaths or device coordinates."""
from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from math import fsum, hypot, isclose
import re
from typing import TYPE_CHECKING
from uuid import uuid4

from .geometry import DesignPoint, Line, number, point

if TYPE_CHECKING:
    from .document import Drawing

type XYZ = tuple[float, float, float]
type Triangle = tuple[int, int, int]
MAX_OBJECTS = 4096
MAX_VERTICES = 32768
MAX_FACES = 65536


def _id(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value):
        raise ValueError("空间对象身份缺失或格式无效。")
    return value


def _xyz(value) -> XYZ:
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ValueError("需要工程毫米 XYZ 三元组。")
    result = tuple(number(n) for n in value)
    if any(type(n) is int and n != f for n, f in zip(value, result)):
        raise ValueError("空间坐标超出可精确表示范围。")
    return result


def _normal(a, b, c):
    # Use the exact binary coordinates, including at large origins. A fixed
    # millimetre epsilon is not an area test and would erase small valid faces.
    u = tuple(Fraction(y) - Fraction(x) for x, y in zip(a, b))
    v = tuple(Fraction(y) - Fraction(x) for x, y in zip(a, c))
    return (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])


def _fields(row, names):
    if type(row) is not dict or set(row) != set(names):
        raise ValueError("空间工程记录缺少字段或含未知字段。")


@dataclass(frozen=True, slots=True)
class DesignPlane:
    origin_mm: XYZ
    u: XYZ
    v: XYZ

    def __post_init__(self):
        for name in ("origin_mm", "u", "v"):
            object.__setattr__(self, name, _xyz(getattr(self, name)))
        if not all(isclose(hypot(*d), 1., abs_tol=1e-12, rel_tol=0.) for d in (self.u, self.v)):
            raise ValueError("平面方向轴必须是单位向量。")
        if abs(fsum(a*b for a, b in zip(self.u, self.v))) > 1e-12:
            raise ValueError("平面方向轴必须正交。")

    def place(self, xy) -> XYZ:
        x, y = point(xy)
        return _xyz(tuple(fsum((o, a*x, b*y)) for o, a, b in zip(self.origin_mm, self.u, self.v)))

    def wire(self):
        return dict(origin_mm=self.origin_mm, u=self.u, v=self.v)

    @classmethod
    def read(cls, row):
        _fields(row, ("origin_mm", "u", "v"))
        return cls(**row)


@dataclass(frozen=True, slots=True)
class Origin:
    """Historical snapshot identities, never a file to open or a live association."""
    kind: str
    entity_id: str | None = None
    import_id: str | None = None
    plane: DesignPlane | None = None

    def __post_init__(self):
        if self.kind == "lifted_xy":
            _id(self.entity_id)
            if self.import_id is not None:
                _id(self.import_id)
            if type(self.plane) is not DesignPlane:
                raise ValueError("升维须记录采用的明确设计平面。")
        elif self.kind == "imported":
            _id(self.import_id)
            if self.entity_id is not None or self.plane is not None:
                raise ValueError("导入来源须独立声明，不与二维升维混用。")
        elif self.kind not in ("authored", "unrecorded") or any(
            v is not None for v in (self.entity_id, self.import_id, self.plane)
        ):
            raise ValueError("空间设计来源类型与记录不匹配。")

    def wire(self):
        return dict(kind=self.kind, entity_id=self.entity_id, import_id=self.import_id,
                    plane=self.plane.wire() if self.plane else None)

    @classmethod
    def read(cls, row):
        _fields(row, ("kind", "entity_id", "import_id", "plane"))
        return cls(row["kind"], row["entity_id"], row["import_id"],
                   DesignPlane.read(row["plane"]) if row["plane"] is not None else None)


@dataclass(frozen=True, slots=True)
class SpatialObject:
    """Vertices are final project XYZ, not plane-local coordinates. Ordered
    patch corners are p00, p10, p11, p01; mesh faces retain declared winding."""
    id: str
    kind: str
    origin: Origin
    vertices: tuple[XYZ, ...]
    faces: tuple[Triangle, ...] = ()

    def __post_init__(self):
        _id(self.id)
        if type(self.origin) is not Origin or self.kind not in ("point", "line", "bilinear_patch", "triangle_mesh"):
            raise ValueError("空间对象或来源类型未知。")
        if self.origin.kind == "lifted_xy" and self.kind not in ("point", "line"):
            raise ValueError("本版升维来源仅用于点与直线。")
        if not isinstance(self.vertices, (list, tuple)) or not 1 <= len(self.vertices) <= MAX_VERTICES:
            raise ValueError("空间顶点数超出边界。")
        v = tuple(_xyz(row) for row in self.vertices)
        object.__setattr__(self, "vertices", v)
        if not isinstance(self.faces, (list, tuple)) or len(self.faces) > MAX_FACES:
            raise ValueError("三角面表无效或超限。")
        if self.kind != "triangle_mesh":
            if len(v) != {"point": 1, "line": 2, "bilinear_patch": 4}[self.kind] or self.faces or len(set(v)) != len(v):
                raise ValueError("控制点数量不符、重合或含额外面。")
            if self.kind == "bilinear_patch":
                # Refuse collapsed/folded corners. All corner Jacobians must
                # have a positive component along a common reference normal.
                normals = [_normal(v[i], v[(i+1)%4], v[(i-1)%4]) for i in range(4)]
                axis = tuple(sum(c) for c in zip(*normals))
                if any(sum(a*b for a, b in zip(n, axis)) <= 0 for n in normals):
                    raise ValueError("仅支持不折返的规则四角曲面片。")
            object.__setattr__(self, "faces", ())
            return
        if not self.faces:
            raise ValueError("三角网格至少需要一个面。")
        faces = []
        seen = set()
        for face in self.faces:
            if not isinstance(face, (list, tuple)) or len(face) != 3 or any(
                type(i) is not int or not 0 <= i < len(v) for i in face
            ):
                raise ValueError("三角面顶点索引越界或无效。")
            ids = tuple(face)
            key = tuple(sorted(ids))
            if key in seen or not any(_normal(*(v[i] for i in ids))):
                raise ValueError("三角面重复或退化。")
            seen.add(key)
            faces.append(ids)
        object.__setattr__(self, "faces", tuple(faces))

    def wire(self):
        return dict(id=self.id, kind=self.kind, origin=self.origin.wire(), xyz_mm=self.vertices, faces=self.faces)

    @classmethod
    def read(cls, row):
        _fields(row, ("id", "kind", "origin", "xyz_mm", "faces"))
        return cls(row["id"], row["kind"], Origin.read(row["origin"]), row["xyz_mm"], row["faces"])


def validate_records(objects, occupied):
    if type(objects) is not tuple or len(objects) > MAX_OBJECTS:
        raise ValueError("空间对象数超限。")
    used = set(occupied)
    nv = nf = 0
    for obj in objects:
        if type(obj) is not SpatialObject or obj.id in used:
            raise ValueError("空间对象身份重复或无效。")
        used.add(obj.id)
        nv += len(obj.vertices)
        nf += len(obj.faces)
    if nv > MAX_VERTICES or nf > MAX_FACES:
        raise ValueError("空间工程累计顶点或面数超限。")


def read_records(rows):
    if type(rows) is not list or not 1 <= len(rows) <= MAX_OBJECTS:
        raise ValueError("v32 空间对象数无效。")
    nv = nf = 0
    for row in rows:
        if type(row) is not dict or type(row.get("xyz_mm")) is not list or type(row.get("faces")) is not list:
            raise ValueError("空间顶点或面记录必须为数组。")
        nv += len(row["xyz_mm"])
        nf += len(row["faces"])
    if nv > MAX_VERTICES or nf > MAX_FACES:
        raise ValueError("空间工程累计顶点或面数超限。")
    return tuple(SpatialObject.read(r) for r in rows)


def add_objects(drawing: Drawing, objects: tuple[SpatialObject, ...]) -> Drawing:
    from .document import validate_project_metadata
    result = replace(drawing, spatial_objects=drawing.spatial_objects + objects)
    validate_project_metadata(result)
    return result


def lift_xy(drawing: Drawing, entity_ids, plane: DesignPlane) -> Drawing:
    """Build a non-destructive snapshot for one Document.edit after confirmation."""
    if type(plane) is not DesignPlane or not isinstance(entity_ids, (list, tuple)) or not 1 <= len(entity_ids) <= MAX_OBJECTS:
        raise ValueError("须显式选择有限的点或直线，并指定设计平面。")
    keys = tuple(_id(k) for k in entity_ids)
    entities = {e.id: e for e in drawing.entities}
    if len(set(keys)) != len(keys) or len(entities) != len(drawing.entities) or not set(keys) <= entities.keys():
        raise ValueError("二维来源不存在或重复。")
    sources = {k: s.id for s in drawing.sources for k in s.entity_ids}
    visible = {layer.name.casefold() for layer in drawing.layers if layer.visible and not layer.locked}
    items = []
    for key in keys:
        entity = entities[key]
        if entity.layer.casefold() not in visible:
            raise ValueError("不可升维隐藏或锁定层的对象。")
        match entity.geometry:
            case DesignPoint(location):
                kind, vertices = "point", (plane.place(location),)
            case Line(start, end):
                kind, vertices = "line", (plane.place(start), plane.place(end))
            case _:
                raise ValueError("仅支持二维原生点和有向直线；不近似其他曲线。")
        items.append(SpatialObject(uuid4().hex, kind, Origin("lifted_xy", key, sources.get(key), plane), vertices))
    return add_objects(drawing, tuple(items))


def inventory(drawing: Drawing):
    """Bounded, geometry-free catalogue for downstream model views. Do not
    materialize grid vertices, invent their origin or equate height and mesh."""
    return tuple(dict(id=o.id, kind=o.kind, units="mm", frame="design_xyz",
                      source=o.origin.wire(), vertices=len(o.vertices), faces=len(o.faces))
                 for o in drawing.spatial_objects) + tuple(
        dict(id=g.id, kind="height_field", units="mm", frame="design_xy_sample_z",
             source=(g.design_origin or Origin("unrecorded")).wire(), nx=g.nx, ny=g.ny,
             z_basis=g.z_basis, z_datum_mm=g.z_datum_mm) for g in drawing.height_grids)
