"""Offline scan validation against independent straight-edge distances."""
import asyncio
import json
from math import hypot
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError

TRIANGLE = [(10, 10), (50, 10), (20, 40)]
ROTATED_BOX = [(10, 10), (34, 28), (22, 44), (-2, 26)]
SPEC = dict(mode="convex_pocket", tool_diameter_mm=4, stepover_mm=3, depth_mm=2.5,
            max_stepdown_mm=1, safety_z_mm=6, stock_bounds_mm=[-20, -20, 80, 80],
            work_origin_mm=[10, 5])


class ConvexPocketTests(unittest.TestCase):
    def test_triangle_and_rotated_rectangle_keep_all_edges_clear(self):
        for vertices in (TRIANGLE, ROTATED_BOX, ROTATED_BOX[::-1]):
            with self.subTest(vertices=vertices):
                c = Commands()
                border = c.create_polyline(vertices, True, **c.guard())["entity_id"]
                result = c.cam_preview([border], SPEC, **c.guard())
                self.assertEqual(result["verification"], "analytic_2d_convex_pocket_clearance")
                self.assertEqual([l["z_mm"] for l in result["levels"]], [-1, -2, -2.5])
                area2 = sum(x * ny - y * nx for (x, y), (nx, ny) in
                            zip(vertices, vertices[1:] + vertices[:1]))
                sign = 1 if area2 > 0 else -1
                for level in result["levels"]:
                    ys = []
                    for index, path in enumerate(level["paths"]):
                        segment = path["centerline"]
                        x1, y1 = segment["start"]
                        x2, y2 = segment["end"]
                        self.assertEqual(y1, y2)
                        self.assertEqual(x1 < x2, index % 2 == 0)
                        for x, y in ((x1 + 10, y1 + 5), (x2 + 10, y2 + 5)):
                            for (ax, ay), (bx, by) in zip(vertices, vertices[1:] + vertices[:1]):
                                dx, dy = bx - ax, by - ay
                                distance = sign * (dx * (y - ay) - dy * (x - ax)) / hypot(dx, dy)
                                self.assertGreater(distance, 2)
                        for move in path["motions"][:-3]:
                            self.assertEqual((move["kind"], move["from_mm"][2], move["to_mm"][2]),
                                             ("travel", 6, 6))
                        ys.append(y1)
                    self.assertGreater(len(ys), 2)
                    self.assertLessEqual(max(b - a for a, b in zip(ys, ys[1:])), 3)

    def test_precision_loss_on_return_to_drawing_is_read_only(self):
        for x, y, height, step in [(2 ** 35, 0, 10, 3), (0, 2 ** 45, 4.125, .001)]:
            with self.subTest(x=x, y=y):
                c = Commands()
                vertices = [(x, y), (x+10, y), (x+10, y+height), (x, y+height)]
                eid = c.create_polyline(vertices, True, **c.guard())["entity_id"]
                before = c.get_document()
                spec = {**SPEC, "stepover_mm": step, "work_origin_mm": [x, y]}
                with self.assertRaises(WorkbenchError) as exc:
                    c.cam_preview([eid], spec, **c.guard())
                self.assertEqual(exc.exception.code, "POCKET_CLEARANCE")
                self.assertEqual(c.get_document(), before)

    def test_invalid_profiles_are_read_only(self):
        c = Commands()
        convex = c.create_polyline(TRIANGLE, True, **c.guard())["entity_id"]
        curved = c.create_polyline([(10, 10, .2), (50, 10), (20, 40)], True, **c.guard())["entity_id"]
        concave = c.create_polyline([(0, 0), (30, 0), (12, 12), (30, 30), (0, 30)],
                                    True, **c.guard())["entity_id"]
        crossed = c.create_polyline([(0, 0), (30, 30), (0, 30), (30, 0)], True, **c.guard())["entity_id"]
        before = c.get_document()
        for ids, spec, code in (
            ([curved], SPEC, "CONVEX_POCKET_SELECTION"),
            ([convex, concave], SPEC, "CONVEX_POCKET_SELECTION"),
            ([concave], SPEC, "CONVEX_POCKET_REQUIRED"),
            ([crossed], SPEC, "CONVEX_POCKET_REQUIRED"),
            ([convex], {**SPEC, "tool_diameter_mm": 50}, "POCKET_CLEARANCE"),
            ([convex], {**SPEC, "stock_bounds_mm": [0, 5, 35, 35]}, "OUT_OF_BOUNDS"),
        ):
            with self.subTest(code=code):
                with self.assertRaises(WorkbenchError) as exc:
                    c.cam_preview(ids, spec, **c.guard())
                self.assertEqual(exc.exception.code, code)
                self.assertEqual(c.get_document(), before)

    def test_desktop_mcp_cli_and_saved_project(self):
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
                c.select_entities([c.create_polyline(TRIANGLE, True, **c.guard())["entity_id"]])
                window.open_cam_preview()
                app.processEvents()
                dock = window._cam_dock
                chooser, i = next((w, i) for w in dock.findChildren(QComboBox) for i in range(w.count())
                                  if w.itemText(i).startswith("凸多边形口袋"))
                chooser.setCurrentIndex(i)
                step = next(w for w in dock.findChildren(QLineEdit) if "步距" in w.accessibleName())
                self.assertTrue(step.isEnabled())
                step.setText("3")
                button = next(w for w in dock.findChildren(QPushButton) if w.text() == "计算预览")
                with patch.object(c, "cam_preview", wraps=c.cam_preview) as spy:
                    button.click()
                args, kwargs = spy.call_args
                expected = c.cam_preview(*args, **kwargs)
                self.assertEqual(len(window.canvas._cam_paths), len(expected["levels"][0]["paths"]))

                async def run():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, payload:
                               {"ok": True, "result": c.call_local(name, payload, ws)}):
                        reply = await make_server(root).call_tool("cam_preview", {
                            "entity_ids": args[0], "spec": args[1], **kwargs})
                        self.assertEqual(reply.structured_content["result"]["levels"], expected["levels"])
                asyncio.run(run())
                op = c.cam_commit(*args, **kwargs, plan_hash=expected["plan_hash"], request_id="convex")
                drawing, settings = root / "convex.cad.json", root / "spec.json"
                c.save_project_as(drawing, **c.guard())
                settings.write_text(json.dumps(args[1]), encoding="utf-8")
                output = subprocess.check_output([sys.executable, "-m", "engraving.cam_cli", "--workspace", tmp,
                                                  "--drawing", drawing.name, "--settings", settings.name,
                                                  "--all-entities"], timeout=30)
                self.assertEqual(json.loads(output)["levels"], expected["levels"])
                reopened = Commands()
                reopened.open_project(drawing, **reopened.guard())
                saved = reopened.cam_get(reopened.document.id, op["operation_id"])
                self.assertEqual(saved["preview"]["levels"], expected["levels"])
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
