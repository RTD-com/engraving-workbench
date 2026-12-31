"""A303 image -> design samples. No tracing, interpolation, CAM or controller output."""
from dataclasses import dataclass, replace
from pathlib import Path
from struct import unpack_from
from time import monotonic
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QImageReader

from .document import WorkbenchError
from .height_grid import DESIGN_Z, SOURCE_Z, MAX_HEIGHT_GRIDS, MAX_HEIGHT_SAMPLES, HeightGrid
from .image_height_source import PixelMapping
from .raster import _pack_rows
from .relief import _gray_rows, MAX_BYTES
from .spatial_design import Origin


def _pixels(path):
    path = Path(path)
    if path.suffix.lower() == ".png":
        return _png(path)
    if path.suffix.lower() != ".bmp" or not path.is_file():
        raise ValueError("请选择灰度 PNG 或 24 位不透明 BMP。")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except OSError:
        raise ValueError("无法读取图像文件。") from None
    if not 54 <= len(raw) <= MAX_BYTES or raw[:2] != b"BM":
        raise ValueError("BMP 数据不完整或超限。")
    size, = unpack_from("<I", raw, 2)
    offset, dib, w, signed_h, planes, bits, compression, bitmap_size = unpack_from("<IIiiHHII", raw, 10)
    h = abs(signed_h)
    stride = (3*w + 3) // 4 * 4
    if (dib != 40 or offset != 54 or not (2 <= w <= 128 and 2 <= h <= 128)
            or (planes, bits, compression) != (1, 24, 0) or size != len(raw)
            or offset + stride*h != size or bitmap_size not in (0, stride*h)):
        raise ValueError("只支持尺寸 2–128、无压缩、无调色板的标准 24 位 BMP。")
    device = QBuffer()
    device.setData(QByteArray(raw))
    device.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(device, b"bmp")
    reader.setAutoDetectImageFormat(False)
    reader.setAutoTransform(False)
    image = reader.read().convertToFormat(QImage.Format.Format_RGB888)
    if image.isNull() or (image.width(), image.height()) != (w,h):
        raise ValueError("无法解码 BMP 的完整像素。")
    return w,h,"rgb24",_pack_rows(image, w*3)


def _png(path):
    w,h,gray = _gray_rows(path)
    return w,h,"gray8",gray


def from_image(path, anchor, anchor_xy_mm, pitch_xy_mm, black_z_mm, white_z_mm, *, name, z_datum_mm=None):
    m = PixelMapping(*_pixels(path), anchor, anchor_xy_mm, pitch_xy_mm, black_z_mm, white_z_mm)
    gray = np.frombuffer(m.gray(), dtype=np.uint8).reshape(m.rows, m.columns)
    lut = [m.black_z_mm, *(m.black_z_mm + (m.white_z_mm-m.black_z_mm)*(i/255) for i in range(1,255)),
           m.white_z_mm]
    samples = np.asarray(lut, dtype="<f4")[gray]
    if np.unique(samples).size != np.unique(gray).size:
        raise ValueError("输入的不同灰度在存储精度下合并，请调整黑白设计高度。")
    return HeightGrid(uuid4().hex, name, m.columns, m.rows, m.origin, m.pitch_xy_mm,
                      samples[::-1].tobytes(order="C"), z_basis=SOURCE_Z if z_datum_mm is None else DESIGN_Z,
                      z_datum_mm=z_datum_mm, design_origin=Origin("imported", import_id=m.pixel_id),
                      image_mapping=m)


@dataclass(frozen=True)
class Ticket:
    identity: str
    document: object
    drawing: object
    revision: int
    expires: float
    grid: HeightGrid

    def current(self, doc):
        return (doc is self.document and self.drawing is doc.drawing and self.revision == doc.revision
                and monotonic() < self.expires)

    def report(self):
        grid = self.grid
        n, m = grid.nx, grid.ny
        corners = []
        for row,col in ((0,0),(0,n-1),(m-1,0),(m-1,n-1)):
            i = row*n+col
            corners.append(dict(row=row, column=col, image_row=m-1-row, image_column=col,
                                xy_mm=[grid.origin_xy_mm[0]+col*grid.pitch_xy_mm[0],
                                       grid.origin_xy_mm[1]+row*grid.pitch_xy_mm[1]],
                                design_height_mm=unpack_from("<f", grid.elevations, 4*i)[0]))
        return dict(image_height_preview_id=self.identity, document_id=self.document.id,
                    revision=self.revision, height_grid=grid.summary(), corners=corners, design_only=True,
                    desktop_confirmation_required=True)


class ImageHeightCommands:
    def _drop_image_height(self, identity=None):
        t = self._image_height_ticket
        if identity is None or (t is not None and t.identity == identity):
            self._image_height_ticket = None

    def preview_image_height(self, path, anchor, anchor_xy_mm, pitch_xy_mm, black_z_mm, white_z_mm,
                             *, name, document_id, expected_revision, z_datum_mm=None):
        doc = self._write_guard(document_id, expected_revision)
        self._drop_image_height()
        before = doc.drawing
        if len(before.height_grids) >= MAX_HEIGHT_GRIDS:
            raise WorkbenchError("HEIGHT_GRID_LIMIT", "工程高度网格数量已满。")
        grid = self._calculate(lambda: from_image(path, anchor, anchor_xy_mm, pitch_xy_mm, black_z_mm,
                                                  white_z_mm, name=name, z_datum_mm=z_datum_mm))
        if grid.count + sum(g.count for g in before.height_grids) > MAX_HEIGHT_SAMPLES:
            raise WorkbenchError("HEIGHT_GRID_LIMIT", "超过工程高度网格总样点上限。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not before:
            raise WorkbenchError("STALE_PREVIEW", "原工程已更改，请重新预览。")
        ticket = Ticket(uuid4().hex,doc,before,doc.revision,monotonic()+300,grid)
        self._image_height_ticket = ticket
        return ticket.report()

    def _review_image_height(self, identity=None):
        t = self._image_height_ticket
        if t is None or not t.current(self.document) or (identity is not None and identity != t.identity):
            raise WorkbenchError("STALE_PREVIEW", "没有此图像的有效预览，请重新生成。")
        return t.report()

    def _commit_image_height(self, identity):
        if type(identity) is not str or not identity:
            raise WorkbenchError("STALE_PREVIEW", "请先明确复核此图像候选。")
        self._review_image_height(identity)
        ticket = self._image_height_ticket
        doc = self.document
        doc.edit(replace(doc.drawing, height_grids=(*doc.drawing.height_grids, ticket.grid)))
        self._drop_image_height(identity)
        self._changed()
        return {"height_grid": ticket.grid.summary()}
