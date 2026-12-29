"""Non-destructive, frame-preserving views of decoded tracing pixels.

The ROI coordinates and calibration stay in the displayed, EXIF-oriented source
frame. A flip reflects *within* the ROI. Nothing is resized or written to disk.
Both centerlines and outlines must use the continuous grayscale analysis buffer,
not the black/white review overlay.
"""

from collections.abc import Callable

import numpy as np

from .document import WorkbenchError
from .image_trace import TraceSettings, _threshold
from .raster import RasterLimits, RasterSource


MAX_ROI_PIXELS = 8_000_000
_ROWS = 32


def _check(cancelled):
    if cancelled is not None and cancelled():
        raise WorkbenchError("TRACE_CANCELLED", "已取消图片处理，原图未修改。")


def _invalid():
    raise WorkbenchError("INVALID_TRACE", "描线视图的像素范围、阈值或翻转选项无效。")


def _pack_frame(width, height, roi, channels, pixel_row, cancelled):
    """Assemble an immutable frame without allocating a second full-frame array.

    The repeated opaque-white row/margins are shared until bytes.join. Payload
    in the temporary list is bounded by the actual ROI, not the full image.
    """
    x0, y0, x1, y1 = roi
    white = b"\xff" * (width * channels)
    left, right = white[:x0 * channels], white[:(width - x1) * channels]
    pieces = [white] * y0
    for i in range(y1 - y0):
        if i % _ROWS == 0:
            _check(cancelled)
        pieces.extend((left, pixel_row(i).tobytes(), right))
    pieces.extend([white] * (height - y1))
    _check(cancelled)
    return b"".join(pieces)


def _prepare(source, settings, cancelled):
    w, h = source.width, source.height
    limits = RasterLimits()
    if type(w) is not int or type(h) is not int or min(w, h) < 1:
        raise WorkbenchError("INVALID_RASTER", "原图尺寸必须为正整数。")
    if max(w, h) > limits.max_dimension or w * h > limits.max_pixels:
        raise WorkbenchError("RASTER_LIMIT", "图像超出可读尺寸限制。")
    if (type(source.rgba) is not bytes or len(source.rgba) != w * h * 4
            or type(source.gray) is not bytes or len(source.gray) != w * h):
        raise WorkbenchError("INVALID_RASTER", "原图必须含尺寸一致的只读 RGBA 与灰度缓冲。")

    roi = (0, 0, w, h) if settings.roi is None else settings.roi
    if (type(roi) not in (tuple, list) or len(roi) != 4
            or any(type(p) is not int for p in roi)):
        _invalid()
    x0, y0, x1, y1 = roi
    if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
        _invalid()
    flip_x, flip_y, view = settings.flip_x, settings.flip_y, settings.image_view
    t, invert = settings.threshold, settings.invert
    if (any(type(v) is not bool for v in (flip_x, flip_y, invert))
            or type(view) is not str or view not in ("original", "grayscale", "binary")
            or (t is not None and (type(t) is not int or not 0 <= t <= 255))):
        _invalid()
    if (x1 - x0) * (y1 - y0) > MAX_ROI_PIXELS:
        raise WorkbenchError("TRACE_LIMIT", "描线选区超过 800 万像素，请缩小选区。")
    full = (x0, y0, x1, y1) == (0, 0, w, h)
    transform = not full or flip_x or flip_y
    if not transform and view == "original":
        return source, source
    gray = np.frombuffer(source.gray, dtype=np.uint8).reshape(h, w)
    rgba = np.frombuffer(source.rgba, dtype=np.uint8).reshape(h, w, 4)
    # Use strided views rather than creating full flipped copies.
    sx, sy = (-1 if flip_x else 1), (-1 if flip_y else 1)
    cropped_gray = gray[y0:y1, x0:x1][::sy, ::sx]
    cropped_rgba = rgba[y0:y1, x0:x1][::sy, ::sx]
    def packed(channels, row):
        return _pack_frame(w, h, roi, channels, row, cancelled)

    if transform:
        analysis = RasterSource(w, h, packed(4, cropped_rgba.__getitem__),
                                packed(1, cropped_gray.__getitem__))
    else:
        analysis = source
    _check(cancelled)
    if view == "original":
        return analysis, analysis

    if view == "binary" and t is None:
        # Same histogram as the flipped view; the surroundings are never read.
        t = _threshold(gray[y0:y1, x0:x1])
        _check(cancelled)

    def foreground_row(i):
        values = cropped_gray[i]
        # Equality always belongs to the dark side. The selected side, dark
        # *or* light, is shown as black ink, not reused for analysis.
        selected = values > t if invert else values <= t
        return np.where(selected, np.uint8(0), np.uint8(255))

    if view == "binary":
        pixels = packed(1, foreground_row)
        # The grayscale and color overlay use exactly the same mask, including
        # the opaque white padding.
        levels = np.frombuffer(pixels, np.uint8).reshape(h, w)[y0:y1, x0:x1]
    else:
        pixels, levels = analysis.gray, cropped_gray

    def opaque_row(i):
        row = np.empty((x1 - x0, 4), dtype=np.uint8)
        row[:, :3] = levels[i, :, None]
        row[:, 3] = 255
        return row

    display = RasterSource(w, h, packed(4, opaque_row), pixels)
    _check(cancelled)
    return analysis, display


def prepare_raster(source: RasterSource, settings: TraceSettings,
                   cancelled: Callable[[], bool] | None = None) -> tuple[RasterSource, RasterSource]:
    """Return analysis and display buffers; invalid or cancelled work has no result."""
    _check(cancelled)
    if not isinstance(source, RasterSource) or not isinstance(settings, TraceSettings):
        _invalid()
    try:
        return _prepare(source, settings, cancelled)
    except MemoryError as exc:
        raise WorkbenchError("TRACE_LIMIT", "可用内存不足，未生成描线预览。") from exc
