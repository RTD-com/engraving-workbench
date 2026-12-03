from math import hypot
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtGui import QColor, QImage

from engraving.document import WorkbenchError
from engraving.raster import RasterLimits, build_calibration, load_raster


class RasterTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_raster_composites_alpha_and_excludes_row_padding(self):
        path = self.directory / "三像素.png"
        image = QImage(3, 2, QImage.Format.Format_RGBA8888)
        image.fill(QColor(0, 0, 0))
        image.setPixelColor(0, 0, QColor(255, 0, 0, 0))
        image.setPixelColor(1, 0, QColor(0, 0, 0, 128))
        image.setPixelColor(2, 1, QColor(255, 255, 255))
        self.assertTrue(image.save(str(path)))

        raster = load_raster(path)
        path.unlink()
        self.assertEqual((raster.width, raster.height), (3, 2))
        self.assertEqual(raster.rgba, bytes([
            255, 255, 255, 255, 127, 127, 127, 255, 0, 0, 0, 255,
            0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255, 255,
        ]))
        self.assertEqual(raster.gray, bytes([255, 127, 0, 0, 0, 255]))

    def test_raster_applies_embedded_orientation_to_asymmetric_jpeg(self):
        path = self.directory / "oriented.jpg"
        image = QImage(16, 8, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        for y in range(4):
            for x in range(5):
                image.setPixelColor(x, y, QColor("black"))
        self.assertTrue(image.save(str(path), "jpeg", 100))
        jpeg = path.read_bytes()
        tiff = (
            b"II" + pack("<HIH", 42, 8, 1)
            + pack("<HHIHHI", 0x0112, 3, 1, 6, 0, 0)
        )
        exif = b"Exif\0\0" + tiff
        path.write_bytes(jpeg[:2] + b"\xff\xe1" + pack(">H", len(exif) + 2) + exif + jpeg[2:])

        raster = load_raster(path)
        self.assertEqual((raster.width, raster.height), (8, 16))
        self.assertLess(raster.gray[6 + 8 * 2], 10)
        self.assertGreater(raster.gray[1 + 8 * 2], 245)
        self.assertGreater(raster.gray[6 + 8 * 13], 245)

    def test_raster_reads_bmp_from_content_with_unrelated_extension(self):
        path = self.directory / "source.dat"
        image = QImage(2, 1, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        image.setPixelColor(1, 0, QColor("black"))
        self.assertTrue(image.save(str(path), "bmp"))
        self.assertEqual(load_raster(path).gray, bytes([255, 0]))

    def test_bad_images_fail_with_specific_reason(self):
        path = self.directory / "test.png"
        image = QImage(5, 3, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        self.assertTrue(image.save(str(path)))
        original = path.read_bytes()
        cases = (
            (b"GIF89a\x01\x00\x01\x00\x00\x00\x00", RasterLimits(), "UNSUPPORTED_RASTER"),
            (original[:33], RasterLimits(), "INVALID_RASTER"),
            (original, RasterLimits(max_pixels=14), "RASTER_LIMIT"),
            (original, RasterLimits(max_dimension=4), "RASTER_LIMIT"),
        )
        for contents, limits, code in cases:
            with self.subTest(code=code, limits=limits):
                path.write_bytes(contents)
                with self.assertRaises(WorkbenchError) as error:
                    load_raster(path, limits)
                self.assertEqual(error.exception.code, code)

    def test_raster_reports_missing_input(self):
        with self.assertRaises(WorkbenchError) as error:
            load_raster(self.directory / "missing.png")
        self.assertEqual(error.exception.code, "RASTER_IO")

    def test_raster_rejects_truncated_png_and_bmp(self):
        image = QImage(17, 9, QImage.Format.Format_RGB32)
        image.fill(QColor("black"))
        for image_format in ("png", "bmp"):
            with self.subTest(image_format=image_format):
                path = self.directory / f"truncated.{image_format}"
                self.assertTrue(image.save(str(path)))
                path.write_bytes(path.read_bytes()[:-4])
                with self.assertRaises(WorkbenchError) as error:
                    load_raster(path)
                self.assertEqual(error.exception.code, "INVALID_RASTER")


class CalibrationTests(unittest.TestCase):
    def test_calibration_uses_source_pixels_and_flips_y_once(self):
        calibration = build_calibration(
            (50, 80), (1050, 80), 100, origin_mm=(21, -8), image_size=(1400, 900)
        )
        self.assertAlmostEqual(calibration.mm_per_px, 0.1)
        self.assertEqual(calibration.to_world((50, 80)), (21, -8))
        self.assertEqual(calibration.to_world((1050, 80)), (121, -8))
        self.assertEqual(calibration.to_world((70, 120)), (23, -12))
        self.assertEqual(calibration.to_pixel((23, -12)), (70, 120))
        check_start = calibration.to_world((300, 160))
        check_end = calibration.to_world((300, 370))
        self.assertAlmostEqual(hypot(
            check_end[0] - check_start[0], check_end[1] - check_start[1]
        ), 21)

    def test_calibration_rotates_source_direction_to_world_angle(self):
        calibration = build_calibration(
            (4, 5), (4, 15), 20, origin_mm=(8, 11), target_angle_deg=0
        )
        x, y = calibration.to_world((4, 15))
        self.assertAlmostEqual(x, 28)
        self.assertAlmostEqual(y, 11)
        x, y = calibration.to_world((6, 5))
        self.assertAlmostEqual(x, 8)
        self.assertAlmostEqual(y, 15)
        x, y = calibration.to_pixel((8, 15))
        self.assertAlmostEqual(x, 6)
        self.assertAlmostEqual(y, 5)

    def test_calibration_accepts_source_image_edges(self):
        calibration = build_calibration(
            (-0.5, -0.5), (2.5, -0.5), 3, image_size=(3, 2)
        )
        self.assertEqual(calibration.to_world((2.5, 1.5)), (3, -2))

    def test_calibration_rejects_invalid_measurements(self):
        for start, end, length in (
            ((1, 2), (4, 6), 0),
            ((1, 2), (1, 2), 5),
            ((1, 2), (10, 2), 5),
            ((float("nan"), 2), (4, 6), 5),
            ((1, 2), (4, 6), float("inf")),
        ):
            with self.subTest(start=start, end=end, length=length):
                with self.assertRaises(WorkbenchError) as error:
                    build_calibration(start, end, length, image_size=(10, 10))
                self.assertEqual(error.exception.code, "INVALID_CALIBRATION")

    def test_calibration_rejects_nonfinite_transformation(self):
        with self.assertRaises(WorkbenchError):
            build_calibration((0, 0), (2, 0), 1e308, origin_mm=(1.6e308, 0))
        calibration = build_calibration((0, 0), (1, 0), 2)
        with self.assertRaises(WorkbenchError):
            calibration.to_world((1e308, 0))
        with self.assertRaises(WorkbenchError):
            calibration.to_pixel((float("inf"), 0))
