"""Bounded design-only operations on the native height grid."""

from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import json
from math import cos, inf, nextafter, radians, sin, ulp
from pathlib import Path
from uuid import uuid4

import numpy as np

from .document import WorkbenchError
from .geometry import Circle, Polyline, number, point
from .height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
from .relief import MAX_MM, _gray_rows, heightfield, line_section

MAX_EDIT_CELLS = 262_144
MAX_VIEW_SIDE = 64
DEFAULT_VIEW_SIDE = 32


def _array(grid: HeightGrid):
    return np.frombuffer(grid.elevations, dtype="<f4").reshape(grid.ny, grid.nx)


def from_gray(path, origin_xy_mm, width_mm, height_mm, z_min_mm, z_max_mm, *, name, z_datum_mm=None):
    source = heightfield(Path(path), width_mm, height_mm, z_min_mm, z_max_mm)
    unreduced = np.asarray(source["z_mm"], dtype=np.float64)
    values = unreduced.astype("<f4")[::-1]
    if np.unique(unreduced).size != np.unique(values).size:
        raise ValueError("灰度级映射后因精度重合，不能生成可靠浮雕网格。")
    return HeightGrid(uuid4().hex, name, source["columns"], source["rows"], point(origin_xy_mm),
                      (source["x_step_mm"], -source["y_step_mm"]), values.tobytes(),
                      z_basis=SOURCE_Z if z_datum_mm is None else DESIGN_Z, z_datum_mm=z_datum_mm)


def _region(grid, region):
    if not isinstance(region, (list, tuple)) or len(region) != 4 or any(type(v) is not int for v in region):
        raise ValueError("选区需要四个整数：[起始列, 起始行, 结束列（不含）, 结束行（不含）]。")
    x0, y0, x1, y1 = region
    if not (0 <= x0 < x1 <= grid.nx and 0 <= y0 < y1 <= grid.ny):
        raise ValueError("选区须完全位于高度网格内，且不能为空。")
    if (x1 - x0) * (y1 - y0) > MAX_EDIT_CELLS:
        raise ValueError(f"单次浮雕编辑最多覆盖 {MAX_EDIT_CELLS:,} 个网格采样。")
    return x0, y0, x1, y1


def _mask(path, width, height):
    if path is None:
        return 1.0, None
    nx, ny, raw = _gray_rows(Path(path))
    if (nx, ny) != (width, height):
        raise WorkbenchError("GRID_MASK_SIZE", "灰度掩膜的行列必须与此次选区相同，不会自动缩放。")
    return np.frombuffer(raw, dtype=np.uint8).reshape(ny, nx)[::-1] / 255.0, sha256(raw).hexdigest()


def _mean_neighbors(source, x0, y0, x1, y1):
    """Average only real neighbors from the unchanged, pre-edit grid."""
    height, width = source.shape
    total = np.zeros((y1 - y0, x1 - x0), dtype=np.float64)
    count = np.zeros(total.shape, dtype=np.uint8)
    for dy in (-1, 0, 1):
        a, b = max(y0, -dy), min(y1, height - dy)
        if a >= b:
            continue
        for dx in (-1, 0, 1):
            c, d = max(x0, -dx), min(x1, width - dx)
            if c >= d:
                continue
            selection = np.s_[a-y0:b-y0, c-x0:d-x0]
            total[selection] += source[a+dy:b+dy, c+dx:d+dx]
            count[selection] += 1
    return total / count


def _vector_mask(grid, region, geometry):
    """Sample in drawing coordinates, including boundaries. Polygon fill uses even-odd parity."""
    x0, y0, x1, y1 = region
    ox, oy = grid.origin_xy_mm
    dx, dy = grid.pitch_xy_mm
    x = ox + np.arange(x0, x1, dtype=float)[None, :] * dx
    y = oy + np.arange(y0, y1, dtype=float)[:, None] * dy
    if isinstance(geometry, Circle):
        cx, cy = geometry.center
        return np.hypot(x - cx, y - cy) <= geometry.radius
    if (not isinstance(geometry, Polyline) or not geometry.closed or len(geometry.vertices) < 3
            or any(v.bulge for v in geometry.vertices)):
        raise ValueError("矢量掩膜需要一个圆或至少三点的闭合直边多段线。")
    if x.size * y.size * len(geometry.vertices) > 32_000_000:
        raise ValueError("矢量掩膜计算量过大，请缩小选区或简化轮廓。")
    inside = np.zeros((y.size, x.size), dtype=bool)
    edge = np.zeros_like(inside)
    for a, b in geometry.segments():
        cross = (x - a.x) * (b.y - a.y) - (y - a.y) * (b.x - a.x)
        edge |= ((cross == 0) & (x >= min(a.x, b.x)) & (x <= max(a.x, b.x))
                 & (y >= min(a.y, b.y)) & (y <= max(a.y, b.y)))
        inside ^= ((a.y > y) != (b.y > y)) & ((cross < 0) if b.y > a.y else (cross > 0))
    return inside | edge


def edit_candidate(grid, region, operation, amount_mm=None, strength=None, mask_path=None, mask_entity=None):
    x0, y0, x1, y1 = _region(grid, region)
    source = _array(grid)
    original = source[y0:y1, x0:x1]
    values = original.astype(np.float64)
    if mask_entity is None:
        weights, digest = _mask(mask_path, x1 - x0, y1 - y0)
    else:
        if mask_path is not None:
            raise ValueError("灰度和矢量掩膜只能选择一种。")
        weights = _vector_mask(grid, region, mask_entity.geometry)
        digest = ["entity", mask_entity.id]
    if operation == "add" and strength is None:
        amount = number(amount_mm)
        if not 0 < abs(amount) <= MAX_MM:
            raise ValueError("增减量需要非零且绝对值不大于 100 万毫米。")
        weight = amount
        candidate = values + weights * amount
    elif operation == "smooth" and amount_mm is None:
        weight = number(strength)
        if not 0 < weight <= 1:
            raise ValueError("平滑强度应大于 0 且不超过 1。")
        candidate = values + weight * weights * (_mean_neighbors(source, x0, y0, x1, y1) - values)
    else:
        raise ValueError("局部增减只接受毫米量，平滑只接受强度。")
    if not np.isfinite(candidate).all() or (np.abs(candidate) > np.finfo(np.float32).max).any():
        raise ValueError("新高度超出网格可存范围。")
    converted = candidate.astype("<f4")
    changed = (weights > 0) & (converted != original)
    count = int(np.count_nonzero(changed))
    edited = grid
    if count:
        output = source.copy()
        output[y0:y1, x0:x1][changed] = converted[changed]
        edited = replace(grid, elevations=output.tobytes())
    out = {"grid_id": grid.id, "operation": operation, "region": [x0, y0, x1, y1],
           "changed_cells": count, "z_before_mm": list(grid.z_range_mm), "z_after_mm": list(edited.z_range_mm)}
    signature = [operation, weight, out["region"], digest, sha256(edited.elevations).hexdigest()]
    return edited, out, signature


def plan_digest(document_id, revision, grid_id, signature):
    payload = json.dumps([document_id, revision, grid_id, signature], separators=(",", ":"), allow_nan=False)
    return sha256(payload.encode("utf-8")).hexdigest()


class _FloatRow:
    def __init__(self, row):
        self.row = row

    def __getitem__(self, i):
        return float(self.row[i])


class _FloatRows:
    def __init__(self, rows):
        self.rows = rows

    def __getitem__(self, i):
        return _FloatRow(self.rows[i])


def _section_axis_offset(value, origin, last, pitch, intervals):
    # Check world coordinates first: subtracting the origin can round a true
    # overrun onto the local boundary. The supplied lower boundary needs no repair.
    if origin <= value <= last:
        return value - origin
    # Only the immediate neighbor can represent the same decimal edge. Bound
    # the correction in local units so a far origin cannot enlarge a small grid.
    if value > last and value == nextafter(last, inf):
        span = intervals * pitch
        if value - last <= 2 * ulp(span):
            decimal_offset = Fraction(str(value)) - Fraction(str(origin))
            # Multiplication can lose a digit too (3 * 0.3). Keep the assembled
            # span as evidence when the pitch is a rounded quotient (0.7 / 3).
            if decimal_offset in (Fraction(str(span)), intervals * Fraction(str(pitch))):
                return last - origin
    raise WorkbenchError("RELIEF_SECTION_OUTSIDE", "剖面两端都必须位于工件边界内。")


def grid_section(grid, start_mm, end_mm, sample_count):
    if min(grid.nx, grid.ny) < 2:
        raise ValueError("此剖面视图需要至少两行两列采样。")
    start, end = point(start_mm), point(end_mm)
    ox, oy = grid.origin_xy_mm
    last_x, last_y = grid.last_xy_mm
    dx, dy = grid.pitch_xy_mm

    def offset(xy):
        return (_section_axis_offset(xy[0], ox, last_x, dx, grid.nx - 1),
                _section_axis_offset(xy[1], oy, last_y, dy, grid.ny - 1))

    source = {"width_mm": last_x - ox, "height_mm": last_y - oy, "columns": grid.nx, "rows": grid.ny,
              "z_mm": _FloatRows(_array(grid)[::-1])}
    result = line_section(source, offset(start), offset(end), sample_count)
    for sample in result["samples"]:
        x, y = sample["xy_mm"]
        sample["xy_mm"] = [x + ox, y + oy]
        sample["z_mm"] = float(sample["z_mm"])
    result["samples"][0]["xy_mm"] = list(start)
    result["samples"][-1]["xy_mm"] = list(end)
    return {**result, "z_min_mm": float(result["z_min_mm"]), "z_max_mm": float(result["z_max_mm"]),
            "scope": "design_height_section", "z_basis": grid.z_basis, "z_datum_mm": grid.z_datum_mm}


def wireframe(grid, yaw_deg, pitch_deg, max_side):
    yaw, pitch = number(yaw_deg), number(pitch_deg)
    if not (-180 <= yaw <= 180 and -90 <= pitch <= 90):
        raise ValueError("观察角超出范围。")
    if type(max_side) is not int or not 2 <= max_side <= MAX_VIEW_SIDE:
        raise ValueError("线框每边需要 2 至 64 个采样上限。")

    def indices(n):
        steps = min(max_side, n)
        return [0] if steps == 1 else [i * (n - 1) // (steps - 1) for i in range(steps)]

    xi, yi = indices(grid.nx), indices(grid.ny)
    dx, dy = grid.pitch_xy_mm
    width, height = (grid.nx - 1) * dx, (grid.ny - 1) * dy
    lo, hi = grid.z_range_mm
    scale = max(width, height, hi - lo, 1e-12)
    yc, ys, pc, ps = cos(radians(yaw)), sin(radians(yaw)), cos(radians(pitch)), sin(radians(pitch))
    source = _array(grid)
    rows = []
    for y in yi:
        row = []
        for x in xi:
            a, b = (x * dx - width / 2) / scale, (y * dy - height / 2) / scale
            z = (float(source[y, x]) - (lo + (hi - lo) / 2)) / scale
            row.append([a * yc - b * ys, (a * ys + b * yc) * ps + z * pc])
        rows.append(row)
    return {"scope": "design_height_wireframe", "projection": "orthographic_normalized",
            "yaw_deg": yaw, "pitch_deg": pitch, "column_indices": xi, "row_indices": yi, "projected_rows": rows}
