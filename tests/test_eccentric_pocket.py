"""Analytic and entry-point tests for a round pocket with a displaced island."""
import asyncio
from collections import Counter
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


SPEC = dict(mode="eccentric_pocket", tool_diameter_mm=4, stepover_mm=3, depth_mm=2.5,
            max_stepdown_mm=1, safety_z_mm=6, stock_bounds_mm=[0, 0, 60, 50], work_origin_mm=[10, -5])


def recipe(c):
    return [c.create_circle(center, radius, **c.guard())["entity_id"]
            for center, radius in (((34, 23), 3), ((30, 20), 14))]


class EccentricPocketTests(unittest.TestCase):
    def test_work_origin_cannot_shift_only_the_island(self):
        c = Commands()
        ids = [c.create_circle(center, r, **c.guard())["entity_id"]
               for center, r in [((34.1, 23), 3), ((30, 20), 14)]]
        x = 2 ** 40
        spec = {**SPEC, "work_origin_mm": [-x, -5], "stock_bounds_mm": [x, 0, x + 60, 50]}
        before = c.get_document()
        with self.assertRaises(WorkbenchError) as failure:
            c.cam_preview(ids, spec, **c.guard())
        self.assertEqual(failure.exception.code, "DEGENERATE_GEOMETRY")
        self.assertEqual(c.get_document(), before)

    def test_displaced_chords_stay_inside_and_do_not_cross_island(self):
        c = Commands()
        island, outer = ids = recipe(c)
        guard = c.guard()
        contours = c.cam_inspect(ids, mode=SPEC["mode"], **guard)["contours"]
        self.assertEqual([(r["entity_id"], r["role"]) for r in contours],
                         [(outer, "pocket_boundary"), (island, "pocket_island")])
        result = c.cam_preview(ids, SPEC, **guard)
        self.assertEqual(result["verification"], "analytic_2d_eccentric_pocket_clearance")
        self.assertEqual(result["levels"], c.cam_preview(ids[::-1], SPEC, **guard)["levels"])
        self.assertEqual([row["z_mm"] for row in result["levels"]], [-1, -2, -2.5])
        self.assertEqual(c.guard(), guard)
        self.assertFalse(c.document.drawing.cam_operations)
        for level in result["levels"]:
            counts = Counter()
            for path in level["paths"]:
                (x1, y), (x2, y2) = (path["centerline"][key] for key in ("start", "end"))
                self.assertEqual(y, y2)
                self.assertEqual((path["entity_id"], path["island_entity_id"]), (outer, island))
                row = path["scan_row"]
                self.assertEqual(x2 > x1, row % 2 == 0)
                low, high = sorted((x1, x2))
                closest = min(max(24, low), high)
                self.assertGreater(hypot(closest - 24, y - 28), 5)
                self.assertLess(max(hypot(x - 20, y - 25) for x in (x1, x2)), 12)
                if counts[row]:
                    transit = path["motions"][0]
                    self.assertEqual((transit["kind"], transit["from_mm"][2], transit["to_mm"][2]),
                                     ("travel", 6, 6))
                counts[row] += 1
            self.assertEqual([counts[i] for i in range(8)], [1, 1, 1, 2, 2, 2, 2, 1])
        op = c.cam_commit(ids, SPEC, **guard, plan_hash=result["plan_hash"], request_id="eccentric")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "eccentric.cad.json"
            c.save_project_as(p, **c.guard())
            f = Path(tmp) / "spec.json"
            f.write_text(json.dumps(SPEC), encoding="utf-8")
            cli = subprocess.check_output([sys.executable, "-m", "engraving.cam_cli", "--workspace", tmp,
                                           "--drawing", p.name, "--settings", f.name, "--all-entities"], timeout=30)
            self.assertEqual(json.loads(cli)["levels"], result["levels"])
            reopened = Commands()
            reopened.open_project(p, **reopened.guard())
            self.assertEqual(reopened.cam_get(reopened.document.id, op["operation_id"])["preview"]["levels"],
                             result["levels"])
            reopened.move_entities([island], (1, 0), **reopened.guard())
            self.assertTrue(reopened.cam_get(reopened.document.id, op["operation_id"])["stale"])

    def test_invalid_topology_clearance_stock_and_steps_are_read_only(self):
        c = Commands()
        island, outer = recipe(c)
        tangent_or_crossing = [c.create_circle((x, 20), 3, **c.guard())["entity_id"] for x in (41, 42)]
        narrow = c.create_circle((38, 20), 3, **c.guard())["entity_id"]
        same_center = c.create_circle((30, 20), 3, **c.guard())["entity_id"]
        line = c.create_line((15, 20), (18, 20), **c.guard())["entity_id"]
        state = c.get_document()
        for selection, spec, code in (
            ([outer], SPEC, "ECCENTRIC_POCKET_SELECTION"),
            ([outer, line], SPEC, "ECCENTRIC_POCKET_SELECTION"),
            ([outer, same_center], SPEC, "ECCENTRIC_POCKET_SELECTION"),
            ([outer, tangent_or_crossing[0]], SPEC, "POCKET_ISLAND_OUTSIDE"),
            ([outer, tangent_or_crossing[1]], SPEC, "POCKET_ISLAND_OUTSIDE"),
            ([outer, narrow], SPEC, "POCKET_CLEARANCE"),
            ([outer, island], {**SPEC, "stock_bounds_mm": [7, 0, 50, 50]}, "OUT_OF_BOUNDS"),
            ([outer, island], {**SPEC, "stepover_mm": .01}, "TOO_COMPLEX"),
        ):
            with self.subTest(code=code, selection=selection):
                with self.assertRaises(WorkbenchError) as raised:
                    c.cam_preview(selection, spec, **c.guard())
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(c.get_document(), state)
                self.assertFalse(c.document.drawing.cam_operations)

    def test_desktop_renders_and_mcp_matches(self):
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
                c.select_entities(recipe(c))
                window.open_cam_preview()
                dock = window._cam_dock
                mode, index = next((w, i) for w in dock.findChildren(QComboBox) for i in range(w.count())
                                   if w.itemText(i) == "圆形口袋：偏心圆岛")
                mode.setCurrentIndex(index)
                field = next(w for w in dock.findChildren(QLineEdit) if "步距" in w.accessibleName())
                self.assertTrue(field.isEnabled())
                field.setText("3")
                button = next(w for w in dock.findChildren(QPushButton) if w.text() == "计算预览")
                with patch.object(c, "cam_preview", wraps=c.cam_preview) as spy:
                    button.click()
                args, kwargs = spy.call_args
                expected = c.cam_preview(*args, **kwargs)
                self.assertEqual(len(window.canvas._cam_paths), 12)

                async def run():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, payload:
                               {"ok": True, "result": c.call_local(name, payload, ws)}):
                        server = make_server(root)
                        reply = await server.call_tool("cam_preview", {"entity_ids": args[0], "spec": args[1], **kwargs})
                        self.assertEqual(reply.structured_content["result"], expected)
                        checked = await server.call_tool("cam_inspect", {
                            "entity_ids": args[0], "mode": "eccentric_pocket", **kwargs})
                        self.assertEqual([x["role"] for x in checked.structured_content["result"]["contours"]],
                                         ["pocket_boundary", "pocket_island"])

                asyncio.run(run())
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
