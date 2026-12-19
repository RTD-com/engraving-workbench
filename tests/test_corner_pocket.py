"""Verify the conservative six-point corner cutout in all public preview paths."""
import asyncio
import json
from math import hypot, sqrt
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server

L = [(0, 0), (60, 0), (60, 20), (25, 20), (25, 40), (0, 40)]
SPEC = dict(mode="corner_pocket", tool_diameter_mm=4, stepover_mm=3, depth_mm=2.5,
            max_stepdown_mm=1, safety_z_mm=6, work_origin_mm=[7, 9],
            stock_bounds_mm=[-7, -9, 53, 31])


def cut_to_edge(left, right, y, a, b):
    return hypot(max(min(a[0], b[0]) - right, left - max(a[0], b[0]), 0),
                 max(min(a[1], b[1]) - y, y - max(a[1], b[1]), 0))


class CornerPocketTests(unittest.TestCase):
    @staticmethod
    def add(c, points=L, closed=True):
        return c.create_polyline(points, closed, **c.guard())["entity_id"]

    def test_continuous_clearance_for_four_corners_and_windings(self):
        for i, (fx, fy) in enumerate(((False, False), (True, False), (False, True), (True, True))):
            with self.subTest(mirror_x=fx, mirror_y=fy):
                # The reflection is its own inverse for checking the expected region.
                def reflect(x, y):
                    return (60 - x if fx else x, 40 - y if fy else y)

                original = list(reversed(L)) if i % 2 else L
                original = original[i:] + original[:i]
                outline = [reflect(x, y) for x, y in original]
                c = Commands()
                eid = self.add(c, outline)
                result = c.cam_preview([eid], SPEC, **c.guard())
                self.assertEqual(result["verification"], "analytic_2d_corner_pocket_clearance")
                self.assertEqual(result["scope"], "offline_preview_only")
                self.assertEqual([lev["z_mm"] for lev in result["levels"]], [-1, -2, -2.5])
                end_before = None
                for level in result["levels"]:
                    rows = []
                    for path in level["paths"]:
                        line, moves = path["centerline"], path["motions"]
                        self.assertEqual((line["type"], path["entity_id"], path["role"]),
                                         ("LINE", eid, "pocket_scan"))
                        a, b = line["start"], line["end"]
                        self.assertEqual(a[1], b[1])
                        self.assertEqual(a[0] < b[0], path["scan_row"] % 2 == 0)
                        left, right = sorted((a[0]+7, b[0]+7))
                        y = a[1]+9
                        rows.append(y)
                        for p, q in zip(outline, outline[1:]+outline[:1]):
                            self.assertGreaterEqual(cut_to_edge(left, right, y, p, q), 2)
                        mid_x, baseline_y = reflect((left+right)/2, y)
                        self.assertTrue(0 < mid_x < 60 and 0 < baseline_y < 40)
                        self.assertTrue(mid_x < 25 or baseline_y < 20)
                        x1, x2 = sorted((reflect(left, y)[0], reflect(right, y)[0]))
                        self.assertAlmostEqual(x1, 2, places=5)
                        if baseline_y > 20:
                            self.assertAlmostEqual(x2, 23, places=5)
                        elif baseline_y < 18:
                            self.assertAlmostEqual(x2, 58, places=5)
                        else:
                            self.assertAlmostEqual(x2, 25-sqrt(4-(20-baseline_y)**2), places=5)
                        depth = level["z_mm"]
                        travel = [] if end_before is None else [
                            {"kind": "travel", "from_mm": [*end_before, 6], "to_mm": [*a, 6]}
                        ]
                        self.assertEqual(moves, travel + [
                            {"kind": "approach", "from_mm": [*a, 6], "to_mm": [*a, depth]},
                            {"kind": "cut", "z_mm": depth},
                            {"kind": "retract", "from_mm": [*b, depth], "to_mm": [*b, 6]},
                        ])
                        end_before = b
                    self.assertTrue(any(18 < reflect(30, y)[1] < 20 for y in rows))
                    self.assertGreater(len(rows), 8)
                    self.assertEqual(len(set(rows)), len(rows))
                    self.assertLessEqual(max(b-a for a, b in zip(rows, rows[1:])), 3)

    def test_fail_closed_for_non_corner_short_web_and_limits(self):
        c = Commands()
        good = self.add(c)
        island = c.create_circle((8, 8), 1, **c.guard())["entity_id"]
        rejects = [
            ([self.add(c, closed=False)], SPEC, "CORNER_POCKET_REQUIRED"),
            ([self.add(c, L[:3] + [(25, 20, 0.1)] + L[4:])], SPEC, "CORNER_POCKET_REQUIRED"),
            ([self.add(c, L[:2] + [L[3], L[2]] + L[4:])], SPEC, "CORNER_POCKET_REQUIRED"),
            ([self.add(c, L[:4] + [(25, 20)] + L[5:])], SPEC, "CORNER_POCKET_REQUIRED"),
            ([self.add(c, L[:3] + [(25, 21)] + L[4:])], SPEC, "CORNER_POCKET_REQUIRED"),
            ([self.add(c, [(4 if x == 25 else x, y) for x, y in L])], SPEC, "POCKET_CLEARANCE"),
            ([self.add(c, [(x, 4 if y == 20 else y) for x, y in L])], SPEC, "POCKET_CLEARANCE"),
            ([self.add(c, [(x+1_000_001, y) for x, y in L])], SPEC, "TOO_COMPLEX"),
            ([good, island], SPEC, "CORNER_POCKET_SELECTION"),
            ([good], {**SPEC, "stock_bounds_mm": [-6, -9, 53, 31]}, "OUT_OF_BOUNDS"),
            ([good], {**SPEC, "stepover_mm": 0.05}, "TOO_COMPLEX"),
            ([good], {**SPEC, "work_origin_mm": [-2_000_000, 0]}, "TOO_COMPLEX"),
            ([good], {**SPEC, "mode": "notched_pocket"}, "NOTCHED_POCKET_REQUIRED"),
            ([good], {**SPEC, "mode": "convex_pocket"}, "CONVEX_POCKET_REQUIRED"),
        ]
        payload = c.get_document()
        for ids, spec, code in rejects:
            with self.subTest(code=code, ids=ids):
                with self.assertRaises(WorkbenchError) as ex:
                    c.cam_preview(ids, spec, **c.guard())
                self.assertEqual(ex.exception.code, code)
                self.assertEqual(c.get_document(), payload)
                self.assertEqual(c.cam_list(c.document.id)["operations"], [])

    def test_desktop_mcp_and_cli_all_use_the_same_preview(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            window = WorkbenchWindow(root)
            try:
                window.show()
                c = window.commands
                eid = self.add(c)
                c.select_entities([eid])
                expected = c.cam_preview([eid], SPEC, **c.guard())
                window.open_cam_preview()
                app.processEvents()
                dock = window._cam_dock
                mode = next(w for w in dock.findChildren(QComboBox) if w.accessibleName() == "刀路方式")
                self.assertEqual(mode.currentData(), ("closed_profile", "auto"))
                idx = next(i for i in range(mode.count()) if mode.itemData(i) == ("corner_pocket", "none"))
                mode.setCurrentIndex(idx)
                fields = [(w.accessibleName(), w) for w in dock.findChildren(QLineEdit)]
                for prefix, value in (("步距", "3"), ("工件原点", "7,9"),
                                      ("毛坯", "-7,-9,53,31"), ("安全 Z", "6")):
                    field = next(w for name, w in fields if name.startswith(prefix))
                    self.assertTrue(field.isEnabled())
                    field.setText(value)
                calculate = next(b for b in dock.findChildren(QPushButton) if b.text() == "计算预览")
                with patch.object(c, "cam_preview", wraps=c.cam_preview) as spy:
                    calculate.click()
                args, kwargs = spy.call_args
                self.assertEqual(c.cam_preview(*args, **kwargs), expected)
                self.assertEqual(len(window.canvas._cam_paths), len(expected["levels"][0]["paths"]))

                async def run():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, fields:
                               {"ok": True, "result": c.call_local(name, fields, ws)}):
                        server = make_server(root)
                        result = await server.call_tool("cam_inspect", {
                            "entity_ids": [eid], "mode": "corner_pocket", **c.guard()})
                        self.assertEqual(result.structured_content["result"]["contours"],
                                         [{"entity_id": eid, "closed": True, "nesting_depth": 0,
                                           "role": "pocket_boundary"}])
                        fields = {"entity_ids": [eid], "spec": SPEC, **c.guard()}
                        result = await server.call_tool("cam_preview", fields)
                        self.assertEqual(result.structured_content["result"], expected)
                        result = await server.call_tool("cam_commit", {
                            **fields, "plan_hash": expected["plan_hash"], "request_id": "corner"})
                        return result.structured_content["result"]["operation_id"]

                operation = asyncio.run(run())
                drawing, settings = root / "corner.cad.json", root / "settings.json"
                c.save_project_as(drawing, **c.guard())
                settings.write_text(json.dumps(SPEC), encoding="utf-8")
                output = subprocess.check_output([sys.executable, "-m", "engraving.cam_cli", "--workspace", tmp,
                                                  "--drawing", drawing.name, "--settings", settings.name,
                                                  "--all-entities"], timeout=30)
                self.assertEqual(json.loads(output)["levels"], expected["levels"])
                opened = Commands()
                opened.open_project(drawing, **opened.guard())
                persisted = opened.cam_get(opened.document.id, operation)
                self.assertFalse(persisted["stale"])
                self.assertEqual(persisted["preview"]["levels"], expected["levels"])
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
