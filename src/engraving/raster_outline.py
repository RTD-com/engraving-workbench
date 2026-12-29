"""Trace measured pixel-cell boundaries, not stroke skeletons or machining roles.

Integer coordinates are source pixel centres. The directed boundary of the
thresholded foreground follows its cells at half-pixel offsets. An ROI is a
view into the input frame; it never silently closes a contour across a missing
part of the picture. No resampling, tolerance or connectivity guessing.
"""
import numpy as np

from .document import WorkbenchError
from .image_trace import TraceIssue, TracePath, TraceResult, _check, _limit, _threshold


# A mostly-solid photo can have a very short perimeter; bound the area and the
# measured boundary independently, before creating Python objects for pixels.
MAX_AREA = 8_000_000
MAX_EDGES = 180_000
MAX_RINGS = 4_096
MAX_SIDE = 12_000
MAX_SOURCE_PIXELS = 40_000_000


def _read(source, settings):
    try:
        w, h = source.width, source.height
        if type(w) is not int or type(h) is not int or min(w, h) <= 0:
            raise ValueError
        if max(w, h) > MAX_SIDE or w * h > MAX_SOURCE_PIXELS:
            _limit("原图尺寸超出轮廓提取上限。")
        x0, y0, x1, y1 = (0, 0, w, h) if settings.roi is None else settings.roi
        if (any(type(n) is not int for n in (x0, y0, x1, y1))
                or not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h)):
            raise ValueError
        if (x1-x0)*(y1-y0) > MAX_AREA:
            _limit("轮廓提取选区超过像素预算，请缩小选区。")
        mode, invert, threshold = settings.mode, settings.invert, settings.threshold
        if (mode not in ("outer", "inner", "both") or type(invert) is not bool
                or (threshold is not None and
                    (type(threshold) is not int or not 0 <= threshold <= 255))):
            raise ValueError
        gray = np.frombuffer(source.gray, np.uint8).reshape(h, w)[y0:y1, x0:x1]
    except (ValueError, TypeError, AttributeError, BufferError, OverflowError) as exc:
        raise WorkbenchError("INVALID_TRACE", "原图缓冲、选区、阈值、极性或轮廓模式无效。") from exc
    threshold = _threshold(gray) if threshold is None else threshold
    return (gray > threshold if invert else gray <= threshold), threshold, x0, y0, mode


def _edges(mask, cancelled):
    """At grid intersection x+y*stride store bitmask of outgoing E,S,W,N edges."""
    h, w = mask.shape
    stride = w + 1
    empty = np.zeros(w, dtype=bool)
    adjacent = np.zeros(w + 2, dtype=bool)
    outgoing = {}
    count = 0

    def put(vertex, direction):
        outgoing[vertex] = outgoing.get(vertex, 0) | (1 << direction)

    for y in range(h + 1):
        _check(cancelled)
        above = mask[y-1] if y else empty
        below = mask[y] if y < h else empty
        horizontal = np.flatnonzero(above != below).tolist()
        adjacent[1:-1] = below
        vertical = np.flatnonzero(adjacent[:-1] != adjacent[1:]).tolist()
        count += len(horizontal) + len(vertical)
        if count > MAX_EDGES:
            _limit("轮廓边数超出预算，请缩小选区或调整阈值。")
        base = y * stride
        for x in horizontal:
            if below[x]:   # foreground on right of directed edge (screen Y down)
                put(base + x, 0)
            else:
                put(base + x + 1, 2)
        for x in vertical:
            if adjacent[x]:  # foreground left of grid line
                put(base + x, 1)
            else:
                put(base + x + stride, 3)
    return outgoing, (1, stride, -1, -stride)


def trace_outlines(source, settings, cancelled=None):
    """Return closed, editable simple rings. 'inner' means holes in the mask.

    Exterior sign is positive in raster XY (Y down); a normal world XY
    calibration reverses it. Diagonal-only foreground contact never becomes a
    bridge. A non-simple ring is reported and omitted, as is any ring touching
    the image/ROI boundary: its closure has not been observed on both sides.
    """
    _check(cancelled)
    mask, threshold, x0, y0, mode = _read(source, settings)
    outgoing, step = _edges(mask, cancelled)
    h, w = mask.shape
    stride = w + 1
    remaining = outgoing.copy()
    paths, issues = [], []
    rings = 0

    def pos(vertex):
        y, x = divmod(vertex, stride)
        return x0 + x - 0.5, y0 + y - 0.5

    # Stable row scan and direction order, including disconnected components.
    for start in outgoing:
        while remaining[start]:
            _check(cancelled)
            rings += 1
            if rings > MAX_RINGS:
                _limit("候选轮廓过多，请缩小选区或调整阈值。")
            initial = (remaining[start] & -remaining[start]).bit_length() - 1
            v, d = start, initial
            seen = set()
            # Record corners only. Coalescing collinear edges is lossless.
            corners = []
            prev_d = None
            signed_twice = 0
            clipped = contact = self_touch = None
            while True:
                if not remaining[v] & (1 << d):
                    raise WorkbenchError("INVALID_TRACE", "轮廓连接不唯一，已停止。")
                remaining[v] ^= 1 << d
                if v in seen:
                    self_touch = v
                seen.add(v)
                if prev_d != d:
                    corners.append(v)
                y, x = divmod(v, stride)
                if x in (0, w) or y in (0, h):
                    clipped = v
                if outgoing[v].bit_count() > 1:
                    contact = v
                # Shoelace increment for a unit grid edge.
                signed_twice += (-y, x, y, -x)[d]
                v += step[d]
                prev_d = d
                dirs = outgoing[v]
                # Right turn at a degree-four lattice corner keeps diagonally
                # touching foreground squares separate (4-connected ink).
                for cand in ((d + 1) % 4, d, (d - 1) % 4):
                    if dirs & (1 << cand):
                        d = cand
                        break
                else:
                    raise WorkbenchError("INVALID_TRACE", "轮廓边界不连续，已停止。")
                if v == start and d == initial:
                    break
                # Independent of the number of unique vertices at a contact.
                if len(seen) % 1024 == 0:
                    _check(cancelled)
            if prev_d == initial:
                # Started mid-side: it is not a corner on the cyclic path.
                del corners[0]
            if clipped is not None:
                issues.append(TraceIssue("clipped", "前景轮廓触到图像或选区边缘，未生成该环；请扩大范围。", (), pos(clipped)))
                continue
            if self_touch is not None or not signed_twice or len(corners) < 4:
                issues.append(TraceIssue("non_simple", "轮廓自接触或退化，未生成该环；请调整阈值或手工描线。", (),
                                         pos(self_touch if self_touch is not None else start)))
                continue
            kind = "outer" if signed_twice > 0 else "inner"
            if mode not in ("both", kind):
                continue
            key = f"{kind}:{rings}"
            if contact is not None:
                issues.append(TraceIssue("diagonal_contact", "前景只在角点相接，按四邻域分开；请复核。", (key,), pos(contact)))
            paths.append(TracePath(key, tuple(map(pos, corners)), True))
    _check(cancelled)
    return TraceResult(tuple(paths), tuple(issues), threshold)
