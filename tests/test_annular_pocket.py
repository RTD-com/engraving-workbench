"""Independent checks for concentric annular offline scans."""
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

SPEC = dict(mode="annular_pocket", tool_diameter_mm=4, stepover_mm=3, depth_mm=2,
            max_stepdown_mm=1, safety_z_mm=6, stock_bounds_mm=[-10, -10, 50, 40],
            work_origin_mm=[10, 5])


def circles(c):
    return [c.create_circle((30, 20), r, **c.guard())["entity_id"] for r in (4, 12)]


class AnnularPocketTests(unittest.TestCase):
    def test_clearance_preserves_island_cli_and_save_reopen(self):
        c = Commands()
        island, outer = circles(c)
        ids = [island, outer]
        guard = c.guard()
        self.assertEqual([r["entity_id"] for r in c.cam_inspect(ids, mode="annular_pocket", **guard)["contours"]],
                         [outer, island])
        result = c.cam_preview(ids, SPEC, **guard)
        self.assertEqual(result["verification"], "analytic_2d_annular_pocket_clearance")
        self.assertEqual(result["levels"], c.cam_preview(ids[::-1], SPEC, **guard)["levels"])
        self.assertEqual([level["z_mm"] for level in result["levels"]], [-1, -2])
        for level in result["levels"]:
            scans = Counter()
            for path in level["paths"]:
                self.assertEqual((path["entity_id"], path["island_entity_id"]), (outer, island))
                (x1, y), (x2, _) = (path["centerline"][key] for key in ("start", "end"))
                low, high = sorted((x1, x2))
                closest = min(max(20, low), high)
                self.assertGreater(hypot(closest - 20, y - 15), 6)
                self.assertLess(max(hypot(x - 20, y - 15) for x in (x1, x2)), 10)
                for move in path["motions"][:-3]:
                    self.assertEqual((move["kind"], move["from_mm"][2], move["to_mm"][2]), ("travel", 6, 6))
                scans[path["scan_row"]] += 1
            self.assertEqual([scans[i] for i in range(7)], [1, 2, 2, 2, 2, 2, 1])
            self.assertEqual(scans[3], 2)
            self.assertEqual(scans[0], 1)
        op = c.cam_commit(ids, SPEC, **guard, plan_hash=result["plan_hash"], request_id="annular")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "annular.cad.json"
            c.save_project_as(p, **c.guard())
            f = Path(tmp) / "spec.json"
            f.write_text(json.dumps(SPEC), encoding="utf-8")
            cli = subprocess.check_output([sys.executable, "-m", "engraving.cam_cli", "--workspace", tmp,
                                           "--drawing", p.name, "--settings", f.name, "--all-entities"], timeout=30)
            self.assertEqual(json.loads(cli)["levels"], result["levels"])
            reopened = Commands()
            reopened.open_project(p, **reopened.guard())
            saved = reopened.cam_get(reopened.document.id, op["operation_id"])
            self.assertEqual(saved["preview"]["levels"], result["levels"])
            reopened.move_entities([island], (1, 0), **reopened.guard())
            self.assertTrue(reopened.cam_get(reopened.document.id, op["operation_id"])["stale"])

    def test_nonconcentric_narrow_duplicate_and_outside_are_read_only(self):
        c = Commands()
        island, outer = circles(c)
        offset = c.create_circle((30.1, 20), 4, **c.guard())["entity_id"]
        narrow = c.create_circle((30, 20), 8, **c.guard())["entity_id"]
        duplicate = c.create_circle((30, 20), 12, **c.guard())["entity_id"]
        state = c.get_document()
        cases = (
            ([outer], SPEC, "ANNULAR_POCKET_SELECTION"),
            ([outer, offset], SPEC, "ANNULAR_POCKET_NONCONCENTRIC"),
            ([outer, narrow], SPEC, "POCKET_CLEARANCE"),
            ([outer, duplicate], SPEC, "ANNULAR_POCKET_SELECTION"),
            ([outer, island], {**SPEC, "stock_bounds_mm": [9, 0, 35, 28]}, "OUT_OF_BOUNDS"),
        )
        for ids, spec, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(WorkbenchError) as raised:
                    c.cam_preview(ids, spec, **c.guard())
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(c.get_document(), state)

    def test_drawing_rounding_must_not_touch_island(self):
        c = Commands()
        x = 2.0 ** 35
        ids = [c.create_circle((x, 20), r, **c.guard())["entity_id"] for r in (4, 12.02)]
        spec = {**SPEC, "work_origin_mm": [x - 20, 5]}
        before = c.get_document()
        # In work coordinates the split clears R6. Adding the origin loses that gap.
        self.assertEqual((20 + 6.000001) + (x - 20) - x, 6)
        with self.assertRaises(WorkbenchError) as error:
            c.cam_preview(ids, spec, **c.guard())
        self.assertEqual(error.exception.code, "DEGENERATE_GEOMETRY")
        self.assertEqual(c.get_document(), before)

    def test_desktop_mode_and_mcp_wire(self):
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
                c.select_entities(circles(c))
                window.open_cam_preview()
                app.processEvents()
                dock = window._cam_dock
                mode, index = next((w, i) for w in dock.findChildren(QComboBox) for i in range(w.count())
                                   if w.itemText(i).startswith("圆环口袋"))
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
                        reply = await make_server(root).call_tool("cam_preview", {
                            "entity_ids": args[0], "spec": args[1], **kwargs})
                        self.assertEqual(reply.structured_content["result"]["levels"], expected["levels"])
                asyncio.run(run())
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
