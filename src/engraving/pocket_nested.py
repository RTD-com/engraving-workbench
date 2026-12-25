"""Bounded offline nested pockets: cutout, protected disk, explicit circular window."""

from fractions import Fraction

from . import pocket, pocket_cutout_islands as cutout
from .document import Entity, WorkbenchError
from .geometry import Circle, Point
from .segments import EPSILON

MODE = "nested_cutout_pocket"
VERIFICATION = "analytic_2d_nested_cutout_windows_clearance"
_EPS = Fraction(EPSILON)


def window_ids(value) -> list[str]:
    if (type(value) is not list or not 1 <= len(value) <= pocket.MAX_ISLANDS
            or any(type(key) is not str or not key or len(key) > 128 for key in value)
            or len(set(value)) != len(value)):
        raise WorkbenchError("POCKET_WINDOW_SELECTION", "请明确给出不重复的回开圆 ID 列表（1 至 8 个）。")
    return sorted(value)


def _fits(parent: Entity, child: Entity, margin: Fraction) -> bool:
    x, y, radius = cutout._circle(parent)
    cx, cy, cr = cutout._circle(child)
    limit = radius - cr - margin
    return limit > 0 and (cx - x) ** 2 + (cy - y) ** 2 < limit ** 2


def identify(entities: list[Entity], explicitly_open: list[str]):
    open_ids = window_ids(explicitly_open)
    by_id = {e.id: e for e in entities}
    if len(by_id) != len(entities) or any(key not in by_id for key in open_ids):
        raise WorkbenchError("POCKET_WINDOW_SELECTION", "每个回开圆须在当前显式选区中，不能引用未选中的对象。")
    windows = [by_id[key] for key in open_ids]
    if any(not isinstance(e.geometry, Circle) or e.geometry.radius <= EPSILON for e in windows):
        raise WorkbenchError("POCKET_WINDOW_SELECTION", "回开对象必须是非退化圆。")
    open_set = set(open_ids)
    retained = [entity for entity in entities if entity.id not in open_set]
    border, islands, _, _ = cutout.identify(retained)
    by_parent = {}
    for window in windows:
        owners = [island for island in islands if _fits(island, window, _EPS)]
        if len(owners) != 1:
            raise WorkbenchError("POCKET_WINDOW_PARENT", f"回开圆 {window.id} 必须严格位于唯一一个选中的一级保留岛内。")
        owner = owners[0]
        if owner.id in by_parent:
            raise WorkbenchError("POCKET_WINDOW_NESTING", f"保留岛 {owner.id} 仅支持一个明确指定的回开圆，不支持第三层。")
        by_parent[owner.id] = (owner, window)
    return border, islands, [pair for _, pair in sorted(by_parent.items())]


def _verified_window(boundary: Entity, tool_radius: float, stepover: float, origin: Point):
    x, y, radius = cutout._circle(boundary)
    cutter = Fraction(tool_radius)
    limit = radius - cutter
    if limit <= Fraction(pocket._CLEARANCE_MM) + _EPS:
        raise WorkbenchError("POCKET_WINDOW_CLEARANCE", f"回开圆 {boundary.id} 太小，刀具无法进入。")
    _, runs = pocket.round_raster_lines(boundary, tool_radius, stepover, origin)
    ox, oy = map(Fraction, origin)
    spacing = Fraction(stepover)
    previous_y = (None, None)

    for _, line in runs:
        ax, ay = line.start
        bx, _ = line.end
        # Test the exact encoded work frame relative to original source, and the
        # actual floating-point addition the drawing overlay will perform.
        frames = ((Fraction(ax) + ox, Fraction(bx) + ox, Fraction(ay) + oy),
                  (Fraction(ax + origin[0]), Fraction(bx + origin[0]), Fraction(ay + origin[1])))
        for (a, b, row_y), last_y in zip(frames, previous_y, strict=True):
            # A horizontal interval's farthest point in a disk is an endpoint.
            dx = max(abs(a - x), abs(b - x))
            if (abs(a - b) <= EPSILON or dx * dx + (row_y - y) ** 2 > limit ** 2
                    or (last_y is not None and not 0 < row_y - last_y <= spacing)):
                raise WorkbenchError("DEGENERATE_GEOMETRY", f"回开圆 {boundary.id} 的扫描段不能保持刀具余量或步距。")
        previous_y = tuple(frame[2] for frame in frames)
    if not runs:
        raise WorkbenchError("POCKET_WINDOW_CLEARANCE", f"回开圆 {boundary.id} 没有可用扫描段。")
    return runs


def raster_lines(entities: list[Entity], explicitly_open: list[str], tool_radius: float, stepover: float,
                 origin: Point, stock: list[float]):
    border, islands, windows = identify(entities, explicitly_open)
    # Keep the retained annulus wider than a tool diameter plus the existing
    # paired raster insets, independent of work-origin subtraction.
    collar = 2 * (Fraction(tool_radius) + Fraction(pocket._CLEARANCE_MM)) + _EPS
    for parent, window in windows:
        if not _fits(parent, window, collar):
            raise WorkbenchError("POCKET_WINDOW_CLEARANCE", f"保留岛 {parent.id} 与回开圆 {window.id} 之间的保留环余量不足。")
    _, _, outside = cutout.raster_lines([border, *islands], tool_radius, stepover, origin, stock)
    inside = [(parent, window, _verified_window(window, tool_radius, stepover, origin))
              for parent, window in windows]
    return border, islands, outside, inside
