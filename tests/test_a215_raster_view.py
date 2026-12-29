"""Offline synthetic cases for A-215's non-destructive raster preparation."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.document import WorkbenchError
from engraving.image_trace import TraceSettings
from engraving.raster import RasterLimits, RasterSource, load_raster
from engraving.raster_view import prepare_raster


def swatch(w, h, gray):
    # Red varies independently from grayscale, making accidental use of a
    # single color channel and silent loss of the color preview detectable.
    rgba = bytes(v for p in gray for v in (255 - p, p, 0, 255))
    return RasterSource(w, h, rgba, bytes(gray))


class RasterViewTests(unittest.TestCase):
    def test_default_keeps_original_and_opaque_color_buffers(self):
        s = swatch(2, 2, [0, 10, 200, 255])
        a, d = prepare_raster(s, TraceSettings())
        self.assertIs(a, s)
        self.assertIs(d, s)

    def test_each_flip_and_crop_stay_in_original_coordinate_frame(self):
        s = swatch(4, 3, range(1, 13))
        original_rgba = s.rgba
        # Cropped rows begin with [6,7,8], [10,11,12] at (1,1).
        for horizontal, vertical, expected in [
            (False, False, [6, 7, 8, 10, 11, 12]),
            (True, False, [8, 7, 6, 12, 11, 10]),
            (False, True, [10, 11, 12, 6, 7, 8]),
            (True, True, [12, 11, 10, 8, 7, 6]),
        ]:
            with self.subTest(horizontal=horizontal, vertical=vertical):
                a, d = prepare_raster(s, TraceSettings(
                    roi=(1, 1, 4, 3), flip_x=horizontal, flip_y=vertical))
                pixels = [255] * 4 + [255, *expected[:3], 255, *expected[3:]]
                self.assertEqual((d.width, d.height), (4, 3))
                self.assertEqual(a.gray, bytes(pixels))
                self.assertIs(a, d)
                self.assertEqual(d.rgba[20:24], bytes((255 - expected[0], expected[0], 0, 255)))
                self.assertEqual(d.rgba[:16], b'\xff' * 16)
                self.assertIs(s.rgba, original_rgba)
                self.assertEqual(s.gray, bytes(range(1, 13)))

    def test_grayscale_replicates_continuous_intensity_without_changing_analysis(self):
        s = swatch(3, 1, [1, 71, 235])
        a, d = prepare_raster(s, TraceSettings(image_view="grayscale", threshold=10))
        self.assertIs(a, s)
        self.assertIs(d.gray, s.gray)
        self.assertEqual(d.rgba, bytes((1, 1, 1, 255, 71, 71, 71, 255, 235, 235, 235, 255)))

    def test_binary_black_means_selected_foreground_and_equality_is_dark(self):
        s = swatch(3, 1, [63, 64, 65])
        for light, levels in [(False, [0, 0, 255]), (True, [255, 255, 0])]:
            with self.subTest(light=light):
                a, d = prepare_raster(s, TraceSettings(image_view="binary", invert=light, threshold=64))
                self.assertIs(a, s)
                self.assertEqual(d.gray, bytes(levels))
                self.assertEqual(d.rgba, bytes(c for v in levels for c in (v, v, v, 255)))
                self.assertEqual(a.gray, bytes((63, 64, 65)))

    def test_automatic_threshold_uses_roi_histogram_not_surrounding_color(self):
        # The crop is uniform at 150; the estimator's uniform fallback is
        # 127. Estimating on the full frame would select these 150s as ink.
        s = swatch(5, 1, [255, 150, 150, 150, 255])
        a, d = prepare_raster(s, TraceSettings(
            roi=(1, 0, 4, 1), image_view="binary", flip_x=True))
        self.assertEqual(d.gray, bytes([255] * 5))
        self.assertEqual(a.gray, bytes([255, 150, 150, 150, 255]))

    def test_pixels_outside_crop_stay_blank_even_when_tracing_bright_side(self):
        s = swatch(3, 2, [0, 255, 0, 255, 255, 255])
        a, d = prepare_raster(s, TraceSettings(
            roi=(1, 0, 2, 1), invert=True, threshold=0, image_view="binary"))
        self.assertEqual(d.gray, bytes([255, 0, 255, 255, 255, 255]))
        self.assertEqual(a.gray[1], 255)

    def test_cancellation_during_processing_does_not_modify_source(self):
        s = swatch(3, 80, bytes(range(240)))
        checks = []

        def cancel():
            checks.append(1)
            return len(checks) >= 3

        with self.assertRaises(WorkbenchError) as err:
            prepare_raster(s, TraceSettings(flip_y=True, image_view="binary"), cancelled=cancel)
        self.assertEqual(err.exception.code, "TRACE_CANCELLED")
        self.assertEqual(s.gray, bytes(range(240)))

    def test_invalid_frame_options_cannot_be_coerced_or_clamped(self):
        s = swatch(3, 2, [5] * 6)
        for args in ({"roi": (False, 0, 2, 1)}, {"roi": [-1, 0, 2, 1]},
                     {"roi": (0, 0, 4, 1)}, {"roi": (0, 1, 1, 1)},
                     {"threshold": True}, {"threshold": 256}, {"threshold": -1},
                     {"invert": 1}, {"flip_x": "false"}, {"flip_y": 0},
                     {"image_view": "rgb"}, {"image_view": []}):
            with self.subTest(args=args), self.assertRaises(WorkbenchError) as err:
                prepare_raster(s, TraceSettings(**args))
            self.assertEqual(err.exception.code, "INVALID_TRACE")

    def test_invalid_packed_input_fails_even_when_no_transformation_needed(self):
        s = swatch(2, 1, [0, 5])
        for changes in ({"width": True}, {"height": 0}, {"gray": b"x"},
                        {"rgba": b"1234"}, {"gray": bytearray(s.gray)}):
            with self.subTest(changes=changes), self.assertRaises(WorkbenchError) as err:
                prepare_raster(replace(s, **changes), TraceSettings())
            self.assertEqual(err.exception.code, "INVALID_RASTER")

    def test_large_relative_frame_still_accepts_small_roi_with_blank_padding(self):
        s = swatch(4, 3, range(12))
        with patch("engraving.raster_view.MAX_ROI_PIXELS", 4):
            with self.assertRaises(WorkbenchError) as err:
                prepare_raster(s, TraceSettings())
            self.assertEqual(err.exception.code, "TRACE_LIMIT")
            # Full frame is too big to trace but user can still limit work by
            # cropping without losing global coordinates or the original.
            a, d = prepare_raster(s, TraceSettings(roi=(2, 0, 3, 1), image_view="grayscale"))
            self.assertEqual(a.gray, bytes([255, 255, 2, 255] + [255] * 8))
            self.assertEqual(d.rgba[8:12], bytes((2, 2, 2, 255)))
            self.assertEqual(len(d.rgba), 4 * s.width * s.height)

    def test_encoded_byte_limit_is_checked_on_open_device_before_decoder(self):
        with TemporaryDirectory() as folder:
            p = Path(folder) / "too-large.png"
            p.write_bytes(b"not image data")
            with self.assertRaises(WorkbenchError) as err:
                load_raster(p, RasterLimits(max_encoded_bytes=5))
        self.assertEqual(err.exception.code, "RASTER_LIMIT")
