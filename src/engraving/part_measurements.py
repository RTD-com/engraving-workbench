"""Read-only comparison of planar design sizes with supplied measurements."""

from decimal import Context, Decimal, localcontext
from re import fullmatch
from typing import Literal

from .document import Entity, WorkbenchError
from .geometry import Circle, Polyline

type MeasurementKind = Literal["rectangle_width", "rectangle_height", "circle_diameter", "circle_center_distance"]
MAX_MEASUREMENT_CHECKS = 100
MIN_LENGTH_MM = 1e-9
MAX_LENGTH_MM = 1e9
MAX_TOLERANCE_MM = 1000
MAX_ENTITY_ID_LENGTH = 128
RECTANGLE_KINDS = {"rectangle_width", "rectangle_height"}
CENTER_DISTANCE = "circle_center_distance"
KINDS = RECTANGLE_KINDS | {"circle_diameter", CENTER_DISTANCE}
REQUIRED_FIELDS = {"check_id", "kind", "entity_ids", "tolerance_mm"}
FIELDS = REQUIRED_FIELDS | {"observed_mm"}


def _size(value, field: str, maximum: float) -> Decimal:
    # No implicit unit conversion, strings, or booleans at any entry point.
    if type(value) not in (int, float) or not MIN_LENGTH_MM <= value <= maximum:
        raise WorkbenchError("INVALID_ARGUMENT", f"{field} 必须是 {MIN_LENGTH_MM:g} 至 {maximum:g} mm 的有限数字。")
    return Decimal(str(value))


def _rectangle_size(shape, kind: str) -> Decimal:
    if (not isinstance(shape, Polyline) or not shape.closed or len(shape.vertices) != 4
            or any(v.bulge != 0 for v in shape.vertices)):
        raise WorkbenchError("UNSUPPORTED_MEASUREMENT_ENTITY", "外框须为轴对齐的闭合四顶点直边矩形。")
    xs, ys = {v.x for v in shape.vertices}, {v.y for v in shape.vertices}
    # Four distinct vertices + axis-aligned consecutive nonzero edges define a rectangle.
    if (len(xs) != 2 or len(ys) != 2 or len({v.xy for v in shape.vertices}) != 4
            or any((a.x == b.x) == (a.y == b.y) for a, b in shape.segments())):
        raise WorkbenchError("UNSUPPORTED_MEASUREMENT_ENTITY", "外框须为轴对齐的闭合四顶点直边矩形。")
    axis = xs if kind == "rectangle_width" else ys
    return Decimal(str(max(axis))) - Decimal(str(min(axis)))


def _nominal(kind: str, entities: list[Entity]) -> Decimal:
    first = entities[0].geometry
    if kind in RECTANGLE_KINDS:
        result = _rectangle_size(first, kind)
    else:
        if not all(isinstance(e.geometry, Circle) for e in entities):
            raise WorkbenchError("UNSUPPORTED_MEASUREMENT_ENTITY", "孔径和孔距只接受明确指定的圆，不接受弧或拟合轮廓。")
        if kind == CENTER_DISTANCE:
            delta_x, delta_y = (Decimal(str(a)) - Decimal(str(b))
                                for a, b in zip(first.center, entities[1].geometry.center))
            result = (delta_x * delta_x + delta_y * delta_y).sqrt()
        else:
            result = 2 * Decimal(str(first.radius))
    if not result.is_finite() or not Decimal(str(MIN_LENGTH_MM)) <= result <= Decimal(str(MAX_LENGTH_MM)):
        raise WorkbenchError("INVALID_NOMINAL_LENGTH", "图纸标称尺寸为零、退化或超过支持范围。")
    # Compare against the same shortest round-trip decimal as the reported JSON number.
    return Decimal(str(float(result)))


def _identity(row, seen: set[str]) -> tuple[str, str, list[str]]:
    if not isinstance(row, dict) or not REQUIRED_FIELDS <= row.keys() <= FIELDS:
        raise WorkbenchError("INVALID_ARGUMENT", "检查项须提供 check_id、kind、entity_ids 和 tolerance_mm；observed_mm 可留空。")
    key, kind, ids = row["check_id"], row["kind"], row["entity_ids"]
    if (not isinstance(key, str) or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", key)
            or key in seen):
        raise WorkbenchError("INVALID_ARGUMENT", "每项 check_id 必须唯一，使用 1 至 64 个允许的 ASCII 字符。")
    if not isinstance(kind, str) or kind not in KINDS:
        raise WorkbenchError("INVALID_ARGUMENT", "不支持该尺寸检查类型。")
    count = 2 if kind == CENTER_DISTANCE else 1
    if (not isinstance(ids, list) or len(ids) != count
            or any(not isinstance(i, str) or not i.strip() or len(i) > MAX_ENTITY_ID_LENGTH for i in ids)
            or len(set(ids)) != count):
        raise WorkbenchError("INVALID_ARGUMENT", "必须明确提供对应数量的不同对象 ID。")
    seen.add(key)
    return key, kind, ids


def compare(entities: tuple[Entity, ...], units: str, checks: list[dict]) -> dict:
    if units != "mm":
        raise WorkbenchError("INVALID_ARGUMENT", "尺寸与公差必须明确以 mm 提供；不转换其他单位。")
    if not isinstance(checks, list):
        raise WorkbenchError("INVALID_ARGUMENT", "检查项必须是按顺序排列的列表。")
    if len(checks) > MAX_MEASUREMENT_CHECKS:
        raise WorkbenchError("TOO_COMPLEX", f"最多复核 {MAX_MEASUREMENT_CHECKS} 个尺寸。")
    lookup = {e.id: e for e in entities} if checks else {}
    seen = set()
    rows = []
    counts = dict.fromkeys(("pass", "out_of_tolerance", "unmeasured"), 0)
    with localcontext(Context(prec=64)):
        for row in checks:
            key, kind, ids = _identity(row, seen)
            tolerance = _size(row["tolerance_mm"], "tolerance_mm", MAX_TOLERANCE_MM)
            raw = row.get("observed_mm")
            observed = None if raw is None else _size(raw, "observed_mm", MAX_LENGTH_MM)
            try:
                geometry = [lookup[i] for i in ids]
            except KeyError as error:
                raise WorkbenchError("UNKNOWN_ENTITY", "有对象已不在当前图纸中。") from error
            nominal = _nominal(kind, geometry)
            if tolerance >= nominal:
                raise WorkbenchError("INVALID_ARGUMENT", "公差必须小于本项标称尺寸。")
            deviation = None if observed is None else observed - nominal
            if deviation is None:
                status = "unmeasured"
            else:
                status = "pass" if abs(deviation) <= tolerance else "out_of_tolerance"
            counts[status] += 1
            rows.append({"check_id": key, "kind": kind, "entity_ids": list(ids),
                         "nominal_mm": float(nominal), "observed_mm": None if observed is None else float(observed),
                         "deviation_mm": None if deviation is None else float(deviation),
                         "deviation_exact_mm": None if deviation is None else format(deviation.normalize(), "f"),
                         "tolerance_mm": float(tolerance), "status": status})
    return {"scope": "offline_xy_measurement_comparison_only", "units": "mm", "checks": rows,
            "counts": counts, "check_count": len(rows), "all_passed": bool(rows) and counts["pass"] == len(rows)}
