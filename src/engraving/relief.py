"""Read-only height field from a bounded 8-bit grayscale PNG."""

from pathlib import Path
from zlib import crc32

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImage, QImageReader

from .document import WorkbenchError
from .geometry import number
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
