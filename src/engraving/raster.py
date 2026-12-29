"""Decode source pixels and map them to the workbench's millimetre coordinates."""

from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, radians, sin
from pathlib import Path

from PySide6.QtCore import QFile, QIODevice, QRect, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter

from .document import WorkbenchError
from .geometry import Point, number, point


@dataclass(frozen=True, slots=True)
class RasterSource:
    """Top-down, tightly packed RGBA and grayscale buffers composited on white."""

    width: int
    height: int
    rgba: bytes
    gray: bytes


@dataclass(frozen=True, slots=True)
class RasterLimits:
    # A4 at 600 dpi is about 35 million pixels. The two retained buffers use 5 bytes per pixel.
    max_pixels: int = 40_000_000
    max_dimension: int = 12_000
    # Check the opened device before handing potentially huge streams (e.g.
    # excessive metadata attached to a tiny image) to a native decoder.
    max_encoded_bytes: int = 160 * 1024 * 1024


def _check_dimensions(width: int, height: int, limits: RasterLimits) -> None:
    if width <= 0 or height <= 0:
        raise WorkbenchError("INVALID_RASTER", "无法读取有效的图片尺寸。")
    if max(width, height) > limits.max_dimension or width * height > limits.max_pixels:
        raise WorkbenchError("RASTER_LIMIT", f"图片尺寸 {width} × {height} 像素超过读取上限。")


def _image_format(device: QFile) -> bytes:
    header = bytes(device.peek(14))
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        # Read the mandatory empty IEND chunk, including its fixed CRC.
        if (not device.seek(device.size() - 12)
                or bytes(device.read(12)) != b"\0\0\0\0IEND\xaeB\x60\x82"):
            raise WorkbenchError("INVALID_RASTER", "PNG 图片缺少完整的结束块。")
        device.seek(0)
        return b"png"
    if header.startswith(b"\xff\xd8"):
        return b"jpeg"
    if header.startswith(b"BM"):
        # The Qt decoder may return an image with missing final BMP rows.
        if len(header) < 14 or int.from_bytes(header[2:6], "little") > device.size():
            raise WorkbenchError("INVALID_RASTER", "BMP 图片文件不完整。")
        return b"bmp"
    raise WorkbenchError("UNSUPPORTED_RASTER", "只支持 PNG、JPEG 和 BMP 图片。")


def _decode_raster(path: Path, limits: RasterLimits) -> QImage:
    device = QFile(str(path))
    if not path.is_file() or not device.open(QIODevice.OpenModeFlag.ReadOnly):
        raise WorkbenchError("RASTER_IO", f"无法打开图片文件：{path}")
    try:
        if device.size() > limits.max_encoded_bytes:
            raise WorkbenchError("RASTER_LIMIT", "图像文件超过允许的编码大小。")
        reader = QImageReader(device, _image_format(device))
        reader.setAutoDetectImageFormat(False)
        reader.setAutoTransform(True)
        size = reader.size()
        _check_dimensions(size.width(), size.height(), limits)
        image = reader.read()
        if image.isNull():
            raise WorkbenchError("INVALID_RASTER", f"无法解码图片：{reader.errorString()}")
        _check_dimensions(image.width(), image.height(), limits)
        return image
    finally:
        device.close()


def _opaque_rgba(image: QImage) -> QImage:
    image_format = QImage.Format.Format_RGBA8888
    if not image.hasAlphaChannel():
        return image.convertToFormat(image_format)

    composite = QImage(image.size(), image_format)
    if not composite.isNull():
        composite.fill(Qt.GlobalColor.white)
        bounds = QRect(0, 0, image.width(), image.height())
        painter = QPainter(composite)
        try:
            painter.drawImage(bounds, image, bounds)
        finally:
            painter.end()
    return composite


def _pack_rows(image: QImage, row_size: int) -> bytes:
    data = image.constBits()
    stride = image.bytesPerLine()
    if stride == row_size:
        return bytes(data)
    return b"".join(data[offset:offset + row_size]
                    for offset in range(0, stride * image.height(), stride))


def load_raster(path: Path, limits: RasterLimits = RasterLimits()) -> RasterSource:
    """Read a local image in its displayed orientation, with no rescaling."""
    image = _opaque_rgba(_decode_raster(path, limits))
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    if image.isNull() or gray.isNull():
        raise WorkbenchError("INVALID_RASTER", "无法为图片生成像素缓冲。")
    width, height = image.width(), image.height()
    return RasterSource(width, height, _pack_rows(image, width * 4), _pack_rows(gray, width))


def _calibration_point(values: object) -> Point:
    try:
        return point(values)
    except (ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_CALIBRATION", str(error)) from error


@dataclass(frozen=True, slots=True)
class Calibration:
    mm_per_px: float
    _anchor_px: Point
    _origin_mm: Point
    _cos: float
    _sin: float

    def to_world(self, pixel: Point) -> Point:
        u, v = _calibration_point(pixel)
        x = (u - self._anchor_px[0]) * self.mm_per_px
        y = (self._anchor_px[1] - v) * self.mm_per_px
        return _calibration_point((
            self._origin_mm[0] + (self._cos * x - self._sin * y),
            self._origin_mm[1] + (self._sin * x + self._cos * y),
        ))

    def to_pixel(self, world: Point) -> Point:
        x, y = _calibration_point(world)
        x = (x - self._origin_mm[0]) / self.mm_per_px
        y = (y - self._origin_mm[1]) / self.mm_per_px
        return _calibration_point((
            self._anchor_px[0] + (self._cos * x + self._sin * y),
            self._anchor_px[1] + (self._sin * x - self._cos * y),
        ))


def build_calibration(
    p0_px: Point,
    p1_px: Point,
    length_mm: float,
    *,
    origin_mm: Point = (0.0, 0.0),
    target_angle_deg: float | None = None,
    image_size: tuple[int, int] | None = None,
) -> Calibration:
    """Anchor the first source point and optionally align the baseline in world XY."""
    start = _calibration_point(p0_px)
    end = _calibration_point(p1_px)
    origin = _calibration_point(origin_mm)
    try:
        length = number(length_mm)
        target_angle = None if target_angle_deg is None else number(target_angle_deg)
    except (ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_CALIBRATION", str(error)) from error

    if image_size is not None:
        width, height = _calibration_point(image_size)
        if width <= 0 or height <= 0 or not all(
            -0.5 <= u <= width - 0.5 and -0.5 <= v <= height - 0.5
            for u, v in (start, end)
        ):
            raise WorkbenchError("INVALID_CALIBRATION", "标定点必须位于原图范围内。")

    dx, dy = end[0] - start[0], start[1] - end[1]
    distance = hypot(dx, dy)
    if length <= 0 or distance <= 0 or not isfinite(distance):
        raise WorkbenchError("INVALID_CALIBRATION", "标定需要两个不同的原图点和一个大于零的长度。")
    scale = length / distance
    if scale <= 0 or not isfinite(scale):
        raise WorkbenchError("INVALID_CALIBRATION", "标定所得的像素比例超出数值范围。")

    angle = 0.0 if target_angle is None else radians(target_angle % 360.0) - atan2(dy, dx)
    calibration = Calibration(scale, start, origin, cos(angle), sin(angle))
    if calibration.to_world(end) == origin:
        raise WorkbenchError("INVALID_CALIBRATION", "标定长度小于该基点可表示的坐标间距。")
    return calibration
