"""Read-only height field from a bounded 8-bit grayscale PNG."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from fractions import Fraction
from math import fsum, hypot, ulp
import os
from pathlib import Path
from struct import pack
from tempfile import NamedTemporaryFile
from zlib import compress, crc32

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImage, QImageReader

from .document import WorkbenchError
from .geometry import number, point
from .raster import _pack_rows

MAX_SIDE = 128
MAX_BYTES = 1024 * 1024
MAX_MM = 1_000_000
_PNG_IHDR = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
_PNG_END = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"


def _gray_rows(path: Path) -> tuple[int, int, bytes]:
    try:
        if not path.is_file():
            raise FileNotFoundError(path)
        with path.open("rb") as file:
            data = file.read(MAX_BYTES + 1)
    except OSError as exc:
        raise WorkbenchError("RELIEF_IO", "无法读取灰度高度图。") from exc
    if len(data) > MAX_BYTES:
        raise WorkbenchError("RELIEF_LIMIT", "灰度高度图文件超过 1 MiB。")
    if not data.startswith(_PNG_IHDR) or len(data) < 45 or not data.endswith(_PNG_END):
        raise WorkbenchError("RELIEF_FORMAT", "需要完整的 8 位灰度 PNG。")
    columns = int.from_bytes(data[16:20], "big")
    rows = int.from_bytes(data[20:24], "big")
    if not (2 <= columns <= MAX_SIDE and 2 <= rows <= MAX_SIDE):
        raise WorkbenchError("RELIEF_LIMIT", "每边须为 2 至 128 个像素。")
    if data[24:26] != b"\x08\x00":
        raise WorkbenchError("RELIEF_FORMAT", "仅接受不含透明通道的 8 位灰度 PNG。")

    # Reject grayscale tRNS, even where its transparent value is not used by a pixel.
    cursor = 8
    while cursor + 12 <= len(data):
        size = int.from_bytes(data[cursor:cursor + 4], "big")
        kind = data[cursor + 4:cursor + 8]
        payload_start = cursor + 4
        cursor += size + 12
        if cursor > len(data) or (kind == b"IEND" and cursor != len(data)):
            raise WorkbenchError("RELIEF_FORMAT", "PNG 块长度有误。")
        # Qt can ignore a damaged ancillary chunk and still decode the image.
        if crc32(data[payload_start:cursor - 4]) != int.from_bytes(data[cursor - 4:cursor], "big"):
            raise WorkbenchError("RELIEF_FORMAT", "PNG 数据块校验失败。")
        if kind == b"tRNS":
            raise WorkbenchError("RELIEF_FORMAT", "浮雕预览不接受透明灰度。")
    if cursor != len(data):
        raise WorkbenchError("RELIEF_FORMAT", "PNG 块不完整。")
    device = QBuffer()
    device.setData(QByteArray(data))
    device.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(device, b"png")
    reader.setAutoDetectImageFormat(False)
    reader.setAutoTransform(False)
    image = reader.read()
    if image.isNull() or image.width() != columns or image.height() != rows or image.hasAlphaChannel():
        raise WorkbenchError("RELIEF_FORMAT", "无法解码不透明灰度 PNG。")
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    if gray.isNull():
        raise WorkbenchError("RELIEF_FORMAT", "无法读取灰度像素。")
    return columns, rows, _pack_rows(gray, columns)


def heightfield(path: Path, width_mm, height_mm, z_min_mm, z_max_mm) -> dict:
    # Bound magnitude as well as finite arithmetic; reject ambiguous collapsed scales.
    try:
        width, height, z_min, z_max = map(number, (width_mm, height_mm, z_min_mm, z_max_mm))
    except (TypeError, ValueError, OverflowError) as exc:
        raise WorkbenchError("INVALID_RELIEF_SCALE", "工件尺寸和 Z 范围须为有限的毫米数。") from exc
    if not (1e-6 <= width <= MAX_MM and 1e-6 <= height <= MAX_MM
            and -MAX_MM <= z_min < z_max <= MAX_MM and z_max - z_min >= 1e-6):
        raise WorkbenchError("INVALID_RELIEF_SCALE", "设置正宽高和递增 Z 范围，尺寸及高差不得小于 0.000001 mm。")

    columns, rows, gray = _gray_rows(Path(path))
    lookup = [z_min, *(z_min + (z_max - z_min) * (i / 255) for i in range(1, 255)), z_max]
    return {
        "units": "mm", "columns": columns, "rows": rows,
        "width_mm": width, "height_mm": height, "z_min_mm": z_min, "z_max_mm": z_max,
        "x_first_mm": 0.0, "y_first_mm": height,
        "x_step_mm": width / (columns - 1), "y_step_mm": -height / (rows - 1),
        "row_order": "top_to_bottom", "sample_placement": "boundary_nodes",
        "z_mm": [[lookup[v] for v in gray[i:i + columns]] for i in range(0, len(gray), columns)],
    }


MAX_SECTION_SAMPLES = 512


def line_section(field: dict, start_mm, end_mm, sample_count: int) -> dict:
    """Bilinear section, from the supplied start to end, including both endpoints."""
    if type(sample_count) is not int or not 2 <= sample_count <= MAX_SECTION_SAMPLES:
        raise WorkbenchError("INVALID_RELIEF_SECTION", f"剖面需要 2 至 {MAX_SECTION_SAMPLES} 个采样点。")
    try:
        start, end = point(start_mm), point(end_mm)
    except (ValueError, OverflowError) as exc:
        raise WorkbenchError("INVALID_RELIEF_SECTION", "剖面端点需要有限的 XY 毫米坐标。") from exc
    width, height = field["width_mm"], field["height_mm"]
    if any(not (0 <= x <= width and 0 <= y <= height) for x, y in (start, end)):
        raise WorkbenchError("RELIEF_SECTION_OUTSIDE", "剖面两端都必须位于工件边界内。")
    length = hypot(end[0] - start[0], end[1] - start[1])
    if length == 0:
        raise WorkbenchError("INVALID_RELIEF_SECTION", "剖面两端不能重合。")

    nx, ny = field["columns"] - 1, field["rows"] - 1
    grid = field["z_mm"]

    def lerp(a, b, t):
        # Keep a flat section exact so the auto-scaled plot cannot amplify roundoff.
        if a == b:
            return a
        return a * (1 - t) + b * t

    def z_at(x, y):
        # Clamp only for floating-point roundoff, after validating the endpoints.
        col = min(nx, max(0.0, (x / width) * nx))
        row = min(ny, max(0.0, ((height - y) / height) * ny))
        i, j = int(col), int(row)
        right, below = min(i + 1, nx), min(j + 1, ny)
        return lerp(lerp(grid[j][i], grid[j][right], col - i),
                    lerp(grid[below][i], grid[below][right], col - i), row - j)

    samples = []
    for index in range(sample_count):
        fraction = index / (sample_count - 1)
        x, y = lerp(start[0], end[0], fraction), lerp(start[1], end[1], fraction)
        samples.append({"distance_mm": fraction * length, "xy_mm": [x, y], "z_mm": z_at(x, y)})
    return {"units": "mm", "interpolation": "bilinear", "length_mm": length, "samples": samples,
            "z_min_mm": min(p["z_mm"] for p in samples), "z_max_mm": max(p["z_mm"] for p in samples)}


def _top_perimeter(columns: int, rows: int) -> list[int]:
    """OBJ indices of the top boundary, CCW from the top-left vertex."""
    return [
        *(r * columns + 1 for r in range(rows - 1)),
        *((rows - 1) * columns + c + 1 for c in range(columns - 1)),
        *((r + 1) * columns for r in range(rows - 1, 0, -1)),
        *(c + 1 for c in range(columns - 1, 0, -1)),
    ]


def _base_height(field: dict, base_z_mm) -> float | None:
    if base_z_mm is None:
        return None
    message = "底面 Z 须在 ±1000000 mm 内，且比实际最低采样点至少低 0.000001 mm。"
    try:
        base = number(base_z_mm)
    except (TypeError, ValueError, OverflowError) as exc:
        raise WorkbenchError("INVALID_RELIEF_BASE", message) from exc
    if abs(base) > MAX_MM:
        raise WorkbenchError("INVALID_RELIEF_BASE", message)
    top = min(map(min, field["z_mm"]))
    minimum = 1e-6
    clearance = top - base
    if abs(clearance - minimum) <= ulp(top) + ulp(base) + ulp(minimum):
        # Float conversion of either design coordinate can move the comparison
        # across the decimal limit. Resolve only that ambiguity, without slack.
        enough = Fraction(str(top)) - Fraction(str(base)) >= Fraction(1, 1_000_000)
    else:
        enough = clearance >= minimum
    if not enough:
        raise WorkbenchError("INVALID_RELIEF_BASE", message)
    return base


def _node_xy(field: dict, col: int, row: int) -> tuple[float, float]:
    return (field["width_mm"] * (col / (field["columns"] - 1)),
            field["height_mm"] * ((field["rows"] - 1 - row) / (field["rows"] - 1)))


def _top_triangles(columns: int, rows: int):
    """Shared one-based indices, CCW from +Z and split top-left to bottom-right."""
    for row in range(rows - 1):
        for col in range(columns - 1):
            top_left = row * columns + col + 1
            bottom_left = top_left + columns
            yield top_left, bottom_left, bottom_left + 1
            yield top_left, bottom_left + 1, top_left + 1


def measure_surface(field: dict, *, base_z_mm=None) -> dict:
    """Measure the exact piecewise-linear model exported by the OBJ writer."""
    base = _base_height(field, base_z_mm)
    grid = field["z_mm"]
    vertices = [(*_node_xy(field, col, row), z)
                for row, heights in enumerate(grid) for col, z in enumerate(heights)]
    areas, volumes = [], []
    for ia, ib, ic in _top_triangles(field["columns"], field["rows"]):
        a, b, c = (vertices[i - 1] for i in (ia, ib, ic))
        ux, uy, uz = (b[i] - a[i] for i in range(3))
        vx, vy, vz = (c[i] - a[i] for i in range(3))
        twice_projected = ux * vy - uy * vx
        areas.append(hypot(uy * vz - uz * vy, uz * vx - ux * vz, twice_projected) / 2)
        if base is not None:
            mean_thickness = fsum(p[2] - base for p in (a, b, c)) / 3
            volumes.append(twice_projected * mean_thickness / 2)
    low, high = min(map(min, grid)), max(map(max, grid))
    return {"units": "mm", "surface": "open" if base is None else "closed",
            "bounds_mm": {"min": [0.0, 0.0, low if base is None else base],
                          "max": [field["width_mm"], field["height_mm"], high]},
            "top_z_range_mm": [low, high], "base_z_mm": base,
            "top_area_mm2": fsum(areas), "volume_mm3": None if base is None else fsum(volumes)}


MAX_LEVEL_SEGMENTS = 4096
MAX_BATCH_LEVELS = 12
MAX_BATCH_SEGMENTS = 4096


def level_segments(field: dict, level_z_mm) -> dict:
    """Intersect the OBJ top surface with one horizontal plane without stitching."""
    invalid = "等高面 Z 必须为 ±1000000 mm 内的有限值。"
    try:
        level = number(level_z_mm)
    except (TypeError, ValueError, OverflowError) as exc:
        raise WorkbenchError("INVALID_RELIEF_LEVEL", invalid) from exc
    if abs(level) > MAX_MM:
        raise WorkbenchError("INVALID_RELIEF_LEVEL", invalid)

    width, height = field["width_mm"], field["height_mm"]
    vertices = [(*_node_xy(field, col, row), z)
                for row, heights in enumerate(field["z_mm"]) for col, z in enumerate(heights)]
    # Shared edges use identical endpoint arithmetic regardless of the face winding.
    signs = [(z > level) - (z < level) for _, _, z in vertices]
    flat_faces = 0
    exact_edges = Counter()
    result = []

    def append(a, b):
        if a == b:
            raise WorkbenchError("RELIEF_LEVEL_PRECISION", "等高线段短于坐标可区分的精度。")
        if len(result) >= MAX_LEVEL_SEGMENTS:
            raise WorkbenchError("RELIEF_LEVEL_LIMIT", f"单层超过 {MAX_LEVEL_SEGMENTS} 段，请先裁剪区域。")
        result.append(sorted((a, b)))

    for triangle in _top_triangles(field["columns"], field["rows"]):
        indices = tuple(i - 1 for i in triangle)
        on = [i for i in indices if not signs[i]]
        if len(on) == 3:
            flat_faces += 1
            for a, b in zip(on, (on[1], on[2], on[0]), strict=True):
                exact_edges[tuple(sorted((a, b)))] += 1
            continue
        if len(on) == 2:
            edge = tuple(sorted(on))
            # A nonflat face knows about this edge but does not add any flat adjacency.
            exact_edges.setdefault(edge, 0)
            continue
        points = [vertices[i][:2] for i in on]
        for a, b in zip(indices, (indices[1], indices[2], indices[0]), strict=True):
            if signs[a] * signs[b] != -1:
                continue
            u, v = sorted((a, b))
            x0, y0, z0 = vertices[u]
            x1, y1, z1 = vertices[v]
            t = (level - z0) / (z1 - z0)
            points.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
        if len(points) == 2:  # isolated vertex contacts are not line segments
            append(*points)
    for (a, b), flat_neighbors in sorted(exact_edges.items()):
        if flat_neighbors < 2:
            append(vertices[a][:2], vertices[b][:2])

    return {"units": "mm", "level_z_mm": level, "width_mm": width, "height_mm": height,
            "coplanar_triangle_count": flat_faces, "segment_count": len(result),
            "segments_mm": [[list(a), list(b)] for a, b in sorted(result)]}


def stitch_level_segments(result: dict) -> dict:
    """Partition each undirected edge once, traversing only degree-two nodes."""
    adjacent = defaultdict(list)
    for index, (p, q) in enumerate(result["segments_mm"]):
        a, b = tuple(p), tuple(q)
        adjacent[a].append((b, index))
        adjacent[b].append((a, index))
    for links in adjacent.values():
        links.sort()
    visited = set()
    paths = []

    def walk(start, link):
        points = [start]
        point, edge = link
        while True:
            visited.add(edge)
            points.append(point)
            if len(adjacent[point]) != 2:
                break
            remaining = [link for link in adjacent[point] if link[1] not in visited]
            if not remaining:
                break
            point, edge = remaining[0]
        paths.append({"closed": points[0] == points[-1], "points_mm": [list(p) for p in points]})

    # Start at endpoints and junctions, without choosing a continuation across a junction.
    vertices = sorted(adjacent)
    for start in vertices:
        if len(adjacent[start]) != 2:
            for link in adjacent[start]:
                if link[1] not in visited:
                    walk(start, link)
    # Remaining components are closed cycles of degree-two nodes.
    for start in vertices:
        for link in adjacent[start]:
            if link[1] not in visited:
                walk(start, link)

    summary = {k: v for k, v in result.items() if k != "segments_mm"}
    return {**summary, "path_count": len(paths), "paths": paths,
            "junctions": [{"xy_mm": list(p), "degree": len(adjacent[p])}
                          for p in vertices if len(adjacent[p]) > 2]}


def level_batch(field: dict, levels_z_mm) -> dict:
    """Build a bounded ordered result; no level is removed or returned partially."""
    invalid = f"请输入 1 至 {MAX_BATCH_LEVELS} 个有限且互不重复的高度（±1000000 mm）。"
    if not isinstance(levels_z_mm, (list, tuple)) or not 1 <= len(levels_z_mm) <= MAX_BATCH_LEVELS:
        raise WorkbenchError("INVALID_RELIEF_LEVELS", invalid)
    try:
        levels = [number(z) for z in levels_z_mm]
    except (TypeError, ValueError, OverflowError) as exc:
        raise WorkbenchError("INVALID_RELIEF_LEVELS", invalid) from exc
    if len(set(levels)) != len(levels) or any(abs(z) > MAX_MM for z in levels):
        raise WorkbenchError("INVALID_RELIEF_LEVELS", invalid)

    rows = []
    segments = 0
    for z in levels:
        raw = level_segments(field, z)
        segments += raw["segment_count"]
        if segments > MAX_BATCH_SEGMENTS:
            raise WorkbenchError("RELIEF_BATCH_LIMIT", f"多高度总计超过 {MAX_BATCH_SEGMENTS} 段，请减少层数或裁剪区域。")
        rows.append(stitch_level_segments(raw))
    return {"units": "mm", "level_count": len(rows), "segment_count": segments, "levels": rows}


@contextmanager
def _new_relief_file(output: Path, label: str, *, binary=False):
    """Write to a same-directory temp file, then publish without replacing any name."""
    temporary = None
    mode, options = ("wb", {}) if binary else ("w", {"encoding": "ascii", "newline": "\n"})
    try:
        with NamedTemporaryFile(mode=mode, prefix=".relief-", suffix=".tmp",
                                dir=output.parent, delete=False, **options) as stream:
            temporary = Path(stream.name)
            yield stream
        # No replacement, including symlinks; unsupported filesystems fail closed.
        os.link(temporary, output)
    except FileExistsError as exc:
        raise WorkbenchError(f"RELIEF_{label}_EXISTS", "目标文件已存在，不会覆盖。") from exc
    except OSError as exc:
        raise WorkbenchError(f"RELIEF_{label}_IO", f"无法导出 {label}；请选择支持硬链接的现有文件夹。") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def crop_gray_png(path: Path, output: Path, *, left_px, top_px, width_px, height_px) -> dict:
    """Preserve exact source grayscale samples in the bounded rectangular crop."""
    box = (left_px, top_px, width_px, height_px)
    if (any(type(value) is not int for value in box) or not (0 <= left_px < MAX_SIDE and 0 <= top_px < MAX_SIDE)
            or not (2 <= width_px <= MAX_SIDE and 2 <= height_px <= MAX_SIDE)):
        raise WorkbenchError("INVALID_RELIEF_CROP", "裁剪坐标和尺寸须为整数，左上坐标从 0 起，每边至少 2 像素。")
    if output.suffix.lower() != ".png":
        raise WorkbenchError("INVALID_RELIEF_PNG_PATH", "请选择新的 .png 文件名。")
    columns, rows, gray = _gray_rows(path)
    if left_px + width_px > columns or top_px + height_px > rows:
        raise WorkbenchError("INVALID_RELIEF_CROP", "裁剪区域超出原图。")

    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

    # PNG filter type 0 for each packed row; no color profile, alpha, or resampling.
    stride = ((top_px + row) * columns + left_px for row in range(height_px))
    samples = b"".join(b"\x00" + gray[offset:offset + width_px] for offset in stride)
    header = pack(">IIBBBBB", width_px, height_px, 8, 0, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", compress(samples)) + _PNG_END
    output = output.parent.resolve() / output.name
    with _new_relief_file(output, "PNG", binary=True) as stream:
        stream.write(data)
    return {"path": str(output), "format": "png", "bytes_written": len(data),
            "source_pixels": {"width": columns, "height": rows},
            "crop_pixels": dict(zip(("left", "top", "width", "height"), box, strict=True)),
            "pixel_origin": "top_left_zero_based"}


def export_surface_obj(field: dict, output: Path, *, base_z_mm=None) -> dict:
    """Publish an open or sealed triangular surface without replacing an existing name."""
    base = _base_height(field, base_z_mm)
    if output.suffix.lower() != ".obj":
        raise WorkbenchError("INVALID_RELIEF_OBJ_PATH", "请选择新的 .obj 文件名。")
    output = output.parent.resolve() / output.name
    cols, rows = field["columns"], field["rows"]
    width, height = field["width_mm"], field["height_mm"]
    top_count = cols * rows
    ring = _top_perimeter(cols, rows) if base is not None else []
    vertex_count = top_count + (len(ring) + 1 if ring else 0)
    triangle_count = 2 * (cols - 1) * (rows - 1) + 3 * len(ring)
    with _new_relief_file(output, "OBJ") as stream:
        surface = "Closed" if ring else "Open"
        stream.write(f"# {surface} grayscale relief surface; coordinates in millimeters\no relief\n")

        def vertex(col, row, z):
            x, y = _node_xy(field, col, row)
            stream.write(f"v {x:.17g} {y:.17g} {z:.17g}\n")

        for row, heights in enumerate(field["z_mm"]):
            for col, z in enumerate(heights):
                vertex(col, row, z)
        if ring:
            for index in ring:
                row, col = divmod(index - 1, cols)
                vertex(col, row, base)
            stream.write(f"v {width / 2:.17g} {height / 2:.17g} {base:.17g}\n")
        for a, b, c in _top_triangles(cols, rows):
            stream.write(f"f {a} {b} {c}\n")
        for i, a in enumerate(ring):
            j = (i + 1) % len(ring)
            b = ring[j]
            below_a, below_b = top_count + i + 1, top_count + j + 1
            # Walls reverse the top edge; the bottom reverses the wall edge.
            stream.write(f"f {b} {a} {below_a}\nf {b} {below_a} {below_b}\n"
                         f"f {below_b} {below_a} {vertex_count}\n")
        size = stream.tell()
    return {"path": str(output), "format": "obj", "surface": "closed" if ring else "open", "units": "mm",
            "vertex_count": vertex_count, "triangle_count": triangle_count, "bytes_written": size}
