"""Single circular exterior pocket, offline-only."""
import asyncio
from dataclasses import replace
import json
from math import hypot
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Circle

SPEC = dict(mode="round_pocket", tool_diameter_mm=4, stepover_mm=3, depth_mm=2.5,
            max_stepdown_mm=1, safety_z_mm=6, stock_bounds_mm=[-10, -10, 50, 40],
            work_origin_mm=[10, 5])


class RoundPocketTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.ids = [self.c.create_circle((30, 20), 10, **self.c.guard())["entity_id"]]

    def test_chord_clearance_cli_and_reopen(self):
        c, ids = self.c, self.ids
        guard = c.guard()
        result = c.cam_preview(ids, SPEC, **guard)
        self.assertEqual(c.cam_inspect(ids, mode="round_pocket", **guard)["contours"],
                         [{"entity_id": ids[0], "closed": True, "nesting_depth": 0, "role": "pocket_boundary"}])
        self.assertEqual(result["verification"], "analytic_2d_round_pocket_clearance")
        self.assertEqual([l["z_mm"] for l in result["levels"]], [-1, -2, -2.5])
        for level in result["levels"]:
            y_values = []
            for index, path in enumerate(level["paths"]):
                (x1, y1), (x2, y2) = (path["centerline"][key] for key in ("start", "end"))
                self.assertEqual(y1, y2)
                self.assertEqual(x1 < x2, index % 2 == 0)
                self.assertAlmostEqual(x1 + x2, 40)
                self.assertLess(hypot(x1 - 20, y1 - 15), 8)
                self.assertLess(hypot(x2 - 20, y2 - 15), 8)
                self.assertGreater(abs(x1 - x2), 0)
                y_values.append(y1)
                for motion in path["motions"][:-3]:
                    self.assertEqual(motion["kind"], "travel")
                    self.assertEqual((motion["from_mm"][2], motion["to_mm"][2]), (6, 6))
            self.assertEqual(len(y_values), 6)
            self.assertTrue(all(0 < b - a <= 3 for a, b in zip(y_values, y_values[1:])))
        stored = c.cam_commit(ids, SPEC, **guard, plan_hash=result["plan_hash"], request_id="round")
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "round.cad.json"
            c.save_project_as(project, **c.guard())
            spec = Path(tmp) / "spec.json"
            spec.write_text(json.dumps(SPEC), encoding="utf-8")
            output = subprocess.check_output([sys.executable, "-m", "engraving.cam_cli",
                                              "--workspace", tmp, "--drawing", project.name,
                                              "--settings", spec.name, "--all-entities"], timeout=30)
            self.assertEqual(json.loads(output)["levels"], result["levels"])
            reopened = Commands()
            reopened.open_project(project, **reopened.guard())
            self.assertEqual(reopened.cam_get(reopened.document.id, stored["operation_id"])["preview"]["levels"],
                             result["levels"])

    def test_invalid_selections_and_footprints_do_not_write(self):
        c = self.c
        tiny = c.create_circle((30, 20), 2, **c.guard())["entity_id"]
        line = c.create_line((0, 0), (10, 10), **c.guard())["entity_id"]
        before = c.get_document()
        for ids, settings, code in (
            ([*self.ids, tiny], SPEC, "ROUND_POCKET_SELECTION"),
            ([line], SPEC, "ROUND_POCKET_SELECTION"),
            ([tiny], SPEC, "POCKET_CLEARANCE"),
            (self.ids, {**SPEC, "stock_bounds_mm": [11, 5, 30, 25]}, "OUT_OF_BOUNDS"),
            (self.ids, {**SPEC, "stepover_mm": 4.01}, "INVALID_STEPOVER"),
            (self.ids, {**SPEC, "stepover_mm": .001}, "TOO_COMPLEX"),
        ):
            with self.subTest(code=code):
                with self.assertRaises(WorkbenchError) as error:
                    c.cam_preview(ids, settings, **c.guard())
                self.assertEqual(error.exception.code, code)
                self.assertEqual(c.get_document(), before)

    def test_small_stepover_cannot_round_up_or_collapse_rows(self):
        c = self.c
        ids = [c.create_circle((30, 20), 2.000004, **c.guard())["entity_id"]]
        spec = {**SPEC, "stepover_mm": 1.01e-6}
        before = c.get_document()
        normal = c.cam_preview(ids, spec, **c.guard())
        self.assertEqual(len(normal["levels"][0]["paths"]), 6)
        for shift in (1e9, 1e12):
            with self.subTest(shift=shift):
                far = {**spec, "work_origin_mm": [0, -shift], "stock_bounds_mm": [0, shift, 50, shift + 40]}
                with self.assertRaises(WorkbenchError) as error:
                    c.cam_preview(ids, far, **c.guard())
                self.assertEqual(error.exception.code, "DEGENERATE_GEOMETRY")
                self.assertEqual(c.get_document(), before)

    def test_chords_must_remain_inside_in_work_and_drawing_coordinates(self):
        c = self.c
        for center, radius, origin, stock in (
            ((1e16, 20), 10, [1e16, 0], [-10, 0, 10, 40]),  # return rounds a chord beyond R8
            ((30.000002, 20), 3.0000001, [-2**35, 0], [2**35, 0, 2**35 + 50, 40]),
            ((30, 20), 3, [-2**35, 0], [2**35, 0, 2**35 + 50, 40]),  # exact tangency
            ((1e308, 20), 10, [-1e308, 0], [-10, 0, 10, 40]),
        ):
            with self.subTest(center=center, radius=radius):
                if center[0] + radius == center[0] or center[0] - radius == center[0]:
                    with self.assertRaises(WorkbenchError) as rejected:
                        c.create_circle(center, radius, **c.guard())
                    self.assertEqual(rejected.exception.code, "INVALID_ARGUMENT")
                    legacy_id = f"legacy_collapsed_{len(c.document.drawing.entities)}"
                    c.document.edit(replace(
                        c.document.drawing,
                        entities=(*c.document.drawing.entities, Entity(legacy_id, Circle(center, radius))),
                    ))
                    ids = [legacy_id]
                else:
                    ids = [c.create_circle(center, radius, **c.guard())["entity_id"]]
                before = c.get_document()
                with self.assertRaises(WorkbenchError) as error:
                    c.cam_preview(ids, {**SPEC, "work_origin_mm": origin, "stock_bounds_mm": stock}, **c.guard())
                self.assertEqual(error.exception.code, "DEGENERATE_GEOMETRY")
                self.assertEqual(c.get_document(), before)

    def test_stock_limits_use_radius_even_when_bounds_round_to_the_wall(self):
        c = self.c
        shift = 2**35
        ids = [c.create_circle((30, 20), 3.0000001, **c.guard())["entity_id"]]
        before = c.get_document()
        spec = {**SPEC, "work_origin_mm": [-shift, 0], "stock_bounds_mm": [shift+27, 0, shift+40, 40]}
        with self.assertRaises(WorkbenchError) as error:
            c.cam_preview(ids, spec, **c.guard())
        self.assertEqual(error.exception.code, "OUT_OF_BOUNDS")
        valid = c.cam_preview(ids, {**spec, "stock_bounds_mm": [shift+26, 0, shift+40, 40]}, **c.guard())
        self.assertEqual(len(valid["levels"][0]["paths"]), 1)
        self.assertEqual(c.get_document(), before)

    def test_desktop_and_mcp_share_round_mode(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window = WorkbenchWindow(root)
            try:
                window.show()
                c = window.commands
                c.select_entities([c.create_circle((30, 20), 10, **c.guard())["entity_id"]])
                window.open_cam_preview()
                app.processEvents()
                dock = window._cam_dock
                mode, index = next((w, i) for w in dock.findChildren(QComboBox) for i in range(w.count())
                                   if w.itemText(i).startswith("圆形口袋"))
                mode.setCurrentIndex(index)
                stepover = next(w for w in dock.findChildren(QLineEdit) if "步距" in w.accessibleName())
                self.assertTrue(stepover.isEnabled())
                stepover.setText("3")
                button = next(w for w in dock.findChildren(QPushButton) if w.text() == "计算预览")
                with patch.object(c, "cam_preview", wraps=c.cam_preview) as spy:
                    button.click()
                args, kwargs = spy.call_args
                expected = c.cam_preview(*args, **kwargs)
                self.assertEqual(len(window.canvas._cam_paths), 6)

                async def run():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, payload:
                               {"ok": True, "result": c.call_local(name, payload, ws)}):
                        result = await make_server(root).call_tool("cam_preview", {
                            "entity_ids": args[0], "spec": args[1], **kwargs})
                        self.assertEqual(result.structured_content["result"]["levels"], expected["levels"])
                asyncio.run(run())
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
