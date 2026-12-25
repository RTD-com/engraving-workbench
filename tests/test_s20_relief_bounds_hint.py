"""Public synthetic S08→S20 boundary evidence, not machine or native Windows tests."""

import json
from fractions import Fraction as F
from math import inf, nextafter
from struct import pack
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton

from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, HeightGrid
import test_s20_relief_rough_ball_desktop as desktop
import test_s22_l_relief_playback as registered

_ENTRY = "preview_relief_process_rough_ball_finish"
_HINT = "可核对的网格内侧输入（当前工件 XY 毫米，左、下、右、上）："


def settings(box, origin):
    common = {"units": "mm", "bounds_work_mm": box, "stock_thickness_mm": 4., "safety_z_mm": 1.5,
              "frame": {"frame_id": "explicit-frame", "origin_drawing_xy_mm": list(origin),
                        "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top",
                        "design_height_at_stock_top_mm": 2.5}}
    return {"stock_id": "synthetic-stock", "material_id": "synthetic-material", "phases": [
        {"setup": common | {"tool": {"tool_id": "one-flat", "kind": "flat_end", "diameter_mm": 2.0},
                            "stepover_mm": 1.5, "max_span_mm": 2.0},
         "stage": {"stage_id": "rough-stage", "kind": "rough", "enabled": True,
                   "max_stepdown_mm": 1.0, "allowance_mm": 0.5}},
        {"setup": common | {"tool": {"tool_id": "one-ball", "kind": "ball_end", "diameter_mm": 1.5},
                            "stepover_mm": 1.0, "max_span_mm": 2.0},
         "stage": {"stage_id": "finish-stage", "kind": "finish", "enabled": True, "max_stepdown_mm": 2.25}},
    ]}


def synthetic_grid(origin=(0., 0.), pitch=8/3):
    return HeightGrid("synthetic-roundoff", "合成边界", 4, 4, origin, (pitch, pitch),
                      pack("<16f", *([0.5] * 16)), z_basis=DESIGN_Z, z_datum_mm=1.125)


def hint_from(message):
    return json.loads(message.split(_HINT, 1)[1].split("。", 1)[0])


class ReliefBoundsTests(unittest.TestCase):
    fixture = registered.S22LReliefPlaybackTests
    setUp, install, state, call = fixture.setUp, fixture.install, fixture.state, fixture.call

    def refuses(self, grid_id, spec, *, via_mcp=True, phase="rough"):
        before = self.state()
        args = self.c.guard() | {"grid_id": grid_id, "spec": spec, "phase": phase, "limit": 1}
        with self.assertRaises(WorkbenchError) as caught:
            self.c.preview_relief_process_rough_ball_finish(**args)
        self.assertEqual(caught.exception.code, "RELIEF_FINISHING_BOUNDS")
        error = str(caught.exception)
        if via_mcp:
            reply = self.call(_ENTRY, args, error=True)
            self.assertEqual(reply, {"code": "RELIEF_FINISHING_BOUNDS", "message": error})
        self.assertEqual(self.state(), before)
        return error

    def test_generated_gray_grid_rounded_end_manual_retry_then_real_commit_and_project_reopen(self):
        filename = self.root / "synthetic-gray.png"
        image = QImage(4, 4, QImage.Format.Format_Grayscale8)
        image.fill(0)
        self.assertTrue(image.save(str(filename), "PNG"))
        c = self.c
        grid = c.import_gray_height_grid(filename, 8., 8., 0.5, 0.75, [0., 0.], **c.guard())["height_grid"]
        self.assertEqual((grid["pitch_xy_mm"], grid["last_xy_mm"]), ([8/3, 8/3], [8., 8.]))
        self.assertEqual(F(grid["pitch_xy_mm"][0])*3, 8-F(1, 2**51))
        key = grid["id"]
        datum = c.preview_height_grid_design_datum(key, 1.125, "drawing_reviewed", **c.guard())
        c.confirm_height_grid_design_datum(key, datum["preview_id"], datum["plan_hash"], True, **c.guard())
        bounds = [0., 0., *grid["last_xy_mm"]]
        spec = settings(bounds, (0., 0.))
        message = self.refuses(key, spec)
        self.assertIn("不验证刀具、路径或设备安全", message)
        manual = hint_from(message)
        self.assertEqual(manual, [0., 0., nextafter(8., -inf), nextafter(8., -inf)])
        self.assertEqual(spec["phases"][0]["setup"]["bounds_work_mm"], bounds)
        self.assertEqual(c.document.drawing.cam_operations, ())
        args = c.guard() | {"grid_id": key, "spec": settings(manual, (0., 0.))}
        rough = c.preview_relief_process_rough_ball_finish(**args, phase="rough", limit=100)
        finish = c.preview_relief_process_rough_ball_finish(**args, phase="finish", limit=100)
        self.assertEqual((rough["step_count"], finish["step_count"]), (59, 55))
        op = c.cam_commit_relief_process_rough_ball_finish(**args, plan_hash=rough["plan_hash"],
                                                           request_id="manual-explicit")["operation_id"]
        path = self.root / "synthetic-rounded-grid.cad.json"
        c.save_project_as(path, **c.guard())
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 20)
        filename.unlink()
        c.open_project(path, **c.guard())
        for label, old in (("rough", rough), ("finish", finish)):
            read = c.cam_read_relief_process_rough_ball_finish(op, label, **c.guard(), limit=100)
            self.assertEqual(read["steps"], old["steps"])
            self.assertEqual(read["phases"][0]["setup"]["bounds_work_mm"], manual)
            self.assertFalse(read["machine_ready"])
        self.assertEqual(c.document.drawing.height_grids[0].z_datum_mm, 1.125)
        after = c.cam_read_relief_process_rough_ball_finish(op, "rough", **c.guard(), limit=1)
        self.assertNotEqual(after["preview_plan_hash"], rough["plan_hash"])
        point = c.inspect_relief_playback_rough_ball_finish(
            op, {"points_work_mm": [[3., 3.]]}, after["plan_hash"], **c.guard())
        self.assertEqual(point["operation_id"], op)
        self.assertFalse(point["machine_ready"])

    def test_shifted_frame_shallow_one_ulp_ignored_if_ball_projection_requires_more(self):
        origin = (640000., -710000.)
        frame = (640000.25, -710000.125)
        grid = synthetic_grid(origin)
        self.install(grid)
        nominal = [-0.25, 0.125, 7.75, 8.125]
        tiny = [*nominal[:2], *(nextafter(x, -inf) for x in nominal[2:])]
        first = self.refuses(grid.id, settings(nominal, frame), phase="finish")
        self.assertIn("平底粗相", first)
        second = self.refuses(grid.id, settings(tiny, frame))
        self.assertIn("球刀精相", second)
        repaired = hint_from(second)
        self.assertEqual(hint_from(first), repaired)
        self.assertEqual(repaired[:2], nominal[:2])
        self.assertTrue(all(x < y for x, y in zip(repaired[2:], tiny[2:], strict=True)))
        exact_end = tuple(F(o) + 3*F(d) for o, d in zip(origin, grid.pitch_xy_mm, strict=True))
        for edge, shift, hi in zip(repaired[2:], frame, exact_end, strict=True):
            shifted = F(edge) + F(shift)
            shown = float(shifted)
            self.assertLessEqual(max(shifted, F(shown), F(shown - shift) + F(shift)), hi)
        preview = self.c.preview_relief_process_rough_ball_finish(
            grid.id, settings(repaired, frame), "finish", **self.c.guard(), limit=1)
        self.assertFalse(preview["coverage_verified"])

    def test_no_candidate_for_actual_oversize_or_for_unverified_roundtrip(self):
        grid = synthetic_grid()
        self.install(grid)
        for right in (nextafter(8., inf), 10.):
            error = self.refuses(grid.id, settings([0., 0., right, 8.], (0., 0.)))
            self.assertNotIn(_HINT, error)

        grid = synthetic_grid(pitch=5.5)
        self.install(grid)
        frame = (0.95, 0.95)
        original = [-0.95, -0.95, 15.55, 15.55]
        self.assertNotIn(_HINT, self.refuses(grid.id, settings(original, frame)))
        one_inside = [-0.95, -0.95, nextafter(15.55, -inf), nextafter(15.55, -inf)]
        self.assertLess(F(one_inside[2]) + F(frame[0]), F(16.5))
        self.assertGreater(F(float(16.5-frame[0])) + F(frame[0]), F(16.5))
        message = self.refuses(grid.id, settings(one_inside, frame))
        self.assertIn("球刀精相", message)
        self.assertNotIn(_HINT, message)


class ReliefBoundsDesktopTests(unittest.TestCase):
    fixture = desktop.RoughBallDesktopTests

    @classmethod
    def setUpClass(cls):
        cls.fixture.setUpClass()
        cls.application = cls.fixture.application

    setUp, close_window, action = fixture.setUp, fixture.close_window, fixture.action
    install, state, tool = fixture.install, fixture.state, fixture.tool
    input, label, tabs, phase = fixture.input, fixture.label, fixture.tabs, fixture.phase
    prepare, fill, open = fixture.prepare, fixture.fill, fixture.open
    control, review = staticmethod(fixture.control), staticmethod(fixture.review)
    assert_cleared, empty = fixture.assert_cleared, fixture.empty

    def test_real_menu_only_shows_copyable_guidance_and_requires_manual_retry(self):
        grid = synthetic_grid()
        self.install(grid)
        before = self.state()
        dialog = self.open()
        self.fill(dialog, grid, settings([0., 0., 8., 8.], (0., 0.)))
        fields = dialog.findChildren(QLineEdit)
        values = [field.text() for field in fields]
        prepare = self.prepare(dialog)
        save = self.control(dialog, QPushButton, "Save")
        prepare.click()
        label = dialog.findChild(QLabel, "error")
        self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
        self.assertIn("RELIEF_FINISHING_BOUNDS", label.text())
        repaired = hint_from(label.text())
        self.empty(dialog)
        self.assertFalse(save.isEnabled())
        self.assertEqual(values, [field.text() for field in fields])
        self.assertEqual(before, self.state())

        self.fill(dialog, grid, settings(repaired, (0., 0.)))
        self.assertEqual(label.text(), "")
        prepare.click()
        self.assertEqual(self.tabs(dialog).currentIndex(), 1)
        self.assertTrue(save.isEnabled())
        self.assertEqual(before, self.state())  # even a successful retry is only a trial
