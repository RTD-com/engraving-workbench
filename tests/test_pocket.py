from collections import defaultdict
import json
from math import hypot
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from engraving.commands import Commands
from engraving.document import WorkbenchError


SETTINGS = dict(mode="pocket_raster", tool_diameter_mm=4, stepover_mm=3, depth_mm=2.5,
                max_stepdown_mm=1, safety_z_mm=6, stock_bounds_mm=[-5, -5, 65, 45])


class PocketTests(unittest.TestCase):
    def setUp(self):
        self.commands = Commands()
        self.border = self.commands.create_polyline([(0, 0), (60, 0), (60, 40), (0, 40)],
                                                     True, **self.commands.guard())["entity_id"]
        self.island = self.commands.create_circle((30, 20), 6, **self.commands.guard())["entity_id"]

    def error(self, ids, settings, code):
        state = self.commands.get_document()
        with self.assertRaises(WorkbenchError) as raised:
            self.commands.cam_preview(ids, settings, **self.commands.guard())
        self.assertEqual(raised.exception.code, code)
        self.assertEqual(self.commands.get_document(), state)

    def test_rejects_unsupported_or_impossible_pockets_without_write(self):
        c = self.commands
        ids = [self.border, self.island]
        triangle = c.create_polyline([(0, 0), (60, 0), (30, 50)], True, **c.guard())["entity_id"]
        near_edge = c.create_circle((8, 20), 6, **c.guard())["entity_id"]
        outside = c.create_circle((59, 20), 6, **c.guard())["entity_id"]
        narrow = c.create_polyline([(0, 0), (60, 0), (60, 4), (0, 4)],
                                   True, **c.guard())["entity_id"]
        self.error([narrow], SETTINGS, "POCKET_CLEARANCE")
        self.error([self.island], SETTINGS, "POCKET_SELECTION")
        self.error([triangle], SETTINGS, "POCKET_RECTANGLE_REQUIRED")
        self.error([triangle, self.island], SETTINGS, "POCKET_RECTANGLE_REQUIRED")
        self.error([self.border, outside], SETTINGS, "POCKET_ISLAND_OUTSIDE")
        self.error([self.border, near_edge], SETTINGS, "POCKET_CLEARANCE")
        self.error(ids, {**SETTINGS, "stepover_mm": 5}, "INVALID_STEPOVER")
        self.error(ids, {**SETTINGS, "stepover_mm": 0.01}, "TOO_COMPLEX")
        self.error(ids, {**SETTINGS, "stock_bounds_mm": [0, 0, 25, 40]}, "OUT_OF_BOUNDS")

    def test_rejects_rounding_inside_island_keepout(self):
        settings = {**SETTINGS, "work_origin_mm": [1e12, 0], "stepover_mm": 1,
                    "stock_bounds_mm": [-1e12 - 5, -5, -1e12 + 65, 45]}
        self.error([self.border, self.island], settings, "DEGENERATE_GEOMETRY")

    def test_rejects_rounding_inside_rectangle_wall_clearance(self):
        c = self.commands
        border = c.create_polyline([(0.00005, 0), (60, 0), (60, 40), (0.00005, 40)],
                                   True, **c.guard())["entity_id"]
        settings = {**SETTINGS, "work_origin_mm": [1e12, 0],
                    "stock_bounds_mm": [-1e12 - 5, -5, -1e12 + 65, 45]}
        for selection in ([border], [border, self.island]):
            with self.subTest(island_count=len(selection) - 1):
                self.error(selection, settings, "DEGENERATE_GEOMETRY")

    def test_rejects_rounded_scan_spacing_above_stepover(self):
        settings = {**SETTINGS, "work_origin_mm": [0, 1e12], "stepover_mm": 3.6,
                    "stock_bounds_mm": [-5, -1e12 - 5, 65, -1e12 + 45]}
        for selection in ([self.border], [self.border, self.island]):
            with self.subTest(island_count=len(selection) - 1):
                self.error(selection, settings, "DEGENERATE_GEOMETRY")

    def test_rejects_plain_pocket_extent_lost_in_work_coordinates(self):
        settings = {**SETTINGS, "work_origin_mm": [1e18, 0],
                    "stock_bounds_mm": [-1e18 - 1024, -5, -1e18 + 1024, 45]}
        self.error([self.border], settings, "DEGENERATE_GEOMETRY")
        self.error([self.border, self.island], settings, "POCKET_CLEARANCE")

    def test_rejects_rounding_that_exceeds_a_small_stepover(self):
        c = self.commands
        w = 4.4e-6
        border = c.create_polyline([(0, 0), (w, 0), (w, w), (0, w)],
                                   True, **c.guard())["entity_id"]
        island = c.create_circle((w / 2, w / 2), 5e-8, **c.guard())["entity_id"]
        settings = {**SETTINGS, "tool_diameter_mm": 1e-7, "stepover_mm": 1.1e-8,
                    "work_origin_mm": [0, 5e7], "stock_bounds_mm": [-5, -5e7 - 1, 65, -5e7 + 1]}
        self.error([border, island], settings, "DEGENERATE_GEOMETRY")

    def test_rejects_keepout_violated_when_returning_to_drawing_coordinates(self):
        c = self.commands
        origin = 1e12
        border = c.create_polyline([(origin, origin), (origin + 60, origin),
                                    (origin + 60, origin + 40), (origin, origin + 40)],
                                   True, **c.guard())["entity_id"]
        island = c.create_circle((origin + 30, origin + 20), 6, **c.guard())["entity_id"]
        settings = {**SETTINGS, "work_origin_mm": [origin, origin], "stepover_mm": 1}
        self.error([border, island], settings, "DEGENERATE_GEOMETRY")

    def test_canvas_keeps_a_scan_line_at_large_drawing_coordinates(self):
        from engraving.canvas import drawing_path
        from engraving.geometry import Line

        path = drawing_path(Line((1e14, 1e14), (1e14 + 5, 1e14)))
        self.assertFalse(path.isEmpty())
        self.assertEqual(path.elementCount(), 2)
        self.assertEqual((path.elementAt(0).x, path.elementAt(1).x), (1e14, 1e14 + 5))

    def test_canvas_preserves_straight_path_endpoints_of_different_magnitudes(self):
        from engraving.canvas import drawing_path
        from engraving.geometry import Line

        path = drawing_path(Line((1e16, 0), (1.5, 0)))
        self.assertEqual((path.elementAt(0).x, path.elementAt(1).x), (1e16, 1.5))

    def test_independent_minimum_distance_and_noncutting_transfers(self):
        c = self.commands
        state = c.get_document()
        # Reverse selection order: geometry, not ordering, identifies the island.
        result = c.cam_preview([self.island, self.border], SETTINGS, **c.guard())
        self.assertEqual(c.get_document(), state)
        self.assertEqual([layer["z_mm"] for layer in result["levels"]], [-1, -2, -2.5])
        self.assertEqual(result["verification"], "analytic_2d_circle_island_clearance")
        for layer in result["levels"]:
            by_row = defaultdict(list)
            for path in layer["paths"]:
                self.assertEqual((path["entity_id"], path["island_entity_id"]), (self.border, self.island))
                row = path["centerline"]
                self.assertEqual(row["type"], "LINE")
                x1, y = row["start"]
                x2, ey = row["end"]
                self.assertEqual(y, ey)
                lo, hi = sorted((x1, x2))
                # Point-to-segment distance for the horizontal paths; independent of clipping.
                closest = min(max(30, lo), hi)
                self.assertGreaterEqual(hypot(closest - 30, y - 20), 8)
                self.assertGreaterEqual(lo, 2)
                self.assertLessEqual(hi, 58)
                self.assertTrue(2 <= y <= 38)
                moved = path["motions"]
                self.assertEqual([m["kind"] for m in moved[-3:]], ["approach", "cut", "retract"])
                for motion in moved[:-3]:
                    self.assertEqual(motion["kind"], "travel")
                    self.assertEqual(motion["from_mm"][2], 6)
                    self.assertEqual(motion["to_mm"][2], 6)
                by_row[path["scan_row"]].append((lo, hi, y))
            pairs = [segments for segments in by_row.values() if len(segments) == 2]
            self.assertGreaterEqual(len(pairs), 4)
            ys = sorted(seg[0][2] for seg in by_row.values())
            self.assertLessEqual(max(b-a for a,b in zip(ys,ys[1:])), 3)
            for segments in pairs:
                a, b = sorted(segments)
                self.assertLess(a[1], 30)
                self.assertGreater(b[0], 30)

    def test_plain_rectangle_preflight_reports_only_boundary(self):
        c = self.commands
        before = c.get_document()
        result = c.cam_inspect([self.border], mode="pocket_raster", **c.guard())
        self.assertEqual(result, {"units": "mm", "contours": [
            {"entity_id": self.border, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"},
        ]})
        self.assertEqual(c.get_document(), before)

    def test_plain_rectangle_cli_round_trip_and_clearance(self):
        c = Commands()
        border = c.create_polyline([(0, 0), (60, 0), (60, 40), (0, 40)],
                                   True, **c.guard())["entity_id"]
        settings = {**SETTINGS, "work_origin_mm": [10, 5], "stock_bounds_mm": [-15,-10,55,40]}
        ids = [border]
        preview = c.cam_preview(ids, settings, **c.guard())
        self.assertEqual(preview["verification"], "analytic_2d_rectangular_clearance")
        for layer in preview["levels"]:
            ys = []
            for index, path in enumerate(layer["paths"]):
                self.assertEqual(path["scan_row"], index)
                self.assertNotIn("island_entity_id", path)
                (x1, y1), (x2, y2) = (path["centerline"][key] for key in ("start", "end"))
                lo, hi = sorted((x1, x2))
                self.assertAlmostEqual(lo, -8, places=5)
                self.assertAlmostEqual(hi, 48, places=5)
                self.assertEqual(x1 < x2, index % 2 == 0)
                self.assertEqual(y1, y2)
                ys.append(y1)
            self.assertAlmostEqual(ys[0], -3, places=5)
            self.assertAlmostEqual(ys[-1], 33, places=5)
            self.assertLessEqual(max(b-a for a,b in zip(ys, ys[1:])), 3)

        guard = c.guard()
        operation = c.cam_commit(ids, settings, **guard, plan_hash=preview["plan_hash"],
                                 request_id="plain-rectangle")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            drawing = root / "rectangle.cad.json"
            c.save_project_as(drawing, **c.guard())
            before = drawing.read_bytes()
            spec_file = root / "pocket.json"
            spec_file.write_text(json.dumps(settings), encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "engraving.cam_cli", "--workspace", tmp,
                                     "--drawing", drawing.name, "--settings", spec_file.name,
                                     "--all-entities"], check=True, capture_output=True, text=True, timeout=30)
            self.assertEqual(json.loads(result.stdout)["levels"], preview["levels"])
            self.assertEqual(drawing.read_bytes(), before)
            reopened = Commands()
            reopened.open_project(drawing, **reopened.guard())
            saved = reopened.cam_get(reopened.document.id, operation["operation_id"])
            self.assertEqual(saved["preview"]["levels"], preview["levels"])

    def test_offset_origin_persists_and_move_marks_old_preview_stale(self):
        c = self.commands
        settings = {**SETTINGS, "work_origin_mm": [10, 5], "stock_bounds_mm": [-15,-10,55,40]}
        ids = [self.border, self.island]
        guard = c.guard()
        preview = c.cam_preview(ids, settings, **guard)
        self.assertAlmostEqual(preview["levels"][0]["paths"][0]["centerline"]["start"][0], -7.999999)
        saved = c.cam_commit(ids, settings, **guard, plan_hash=preview["plan_hash"], request_id="island-one")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "island.cad.json"
            c.save_project_as(p, **c.guard())
            reopened = Commands()
            reopened.open_project(p, **reopened.guard())
            current = reopened.cam_get(reopened.document.id, saved["operation_id"])
            self.assertEqual(current["preview"]["levels"], preview["levels"])
            reopened.move_entities([self.island], (1,0), **reopened.guard())
            self.assertTrue(reopened.cam_get(reopened.document.id, saved["operation_id"])["stale"])

    def test_inspection_reports_zero_one_and_multiple_islands(self):
        c = self.commands
        second = c.create_circle((47, 20), 4, **c.guard())["entity_id"]
        for islands in ([], [self.island], [self.island, second]):
            with self.subTest(count=len(islands)):
                snapshot = c.get_document()
                ids = sorted(islands)
                result = c.cam_inspect([*reversed(ids), self.border], mode="pocket_raster", **c.guard())
                self.assertEqual([(row["entity_id"], row["nesting_depth"], row["role"])
                                  for row in result["contours"]],
                                 [(self.border, 0, "pocket_boundary")]
                                 + [(island, 1, "pocket_island") for island in ids])
                self.assertEqual(c.get_document(), snapshot)
        with self.assertRaises(WorkbenchError) as error:
            c.cam_inspect([second], mode="pocket_raster", **c.guard())
        self.assertEqual(error.exception.code, "POCKET_SELECTION")

    def test_two_islands_split_the_same_scan_and_reload(self):
        c = self.commands
        second = c.create_circle((47, 20), 4, **c.guard())["entity_id"]
        ids = [self.island, self.border, second]
        guard = c.guard()
        result = c.cam_preview(ids, SETTINGS, **guard)
        self.assertEqual(result["verification"], "analytic_2d_multiple_circle_island_clearance")
        self.assertEqual(result["levels"], c.cam_preview(ids[::-1], SETTINGS, **guard)["levels"])
        for layer in result["levels"]:
            rows = defaultdict(list)
            for path in layer["paths"]:
                self.assertEqual(path["island_entity_ids"], sorted([self.island, second]))
                (x1, y), (x2, _) = (path["centerline"][key] for key in ("start", "end"))
                lo, hi = sorted((x1, x2))
                rows[path["scan_row"]].append((lo, hi))
                for x, radius in ((30, 6), (47, 4)):
                    self.assertGreaterEqual(hypot(min(max(x, lo), hi) - x, y - 20), radius + 2)
                for motion in path["motions"]:
                    if motion["kind"] == "travel":
                        self.assertEqual((motion["from_mm"][2], motion["to_mm"][2]), (6, 6))
            self.assertIn(3, map(len, rows.values()))

        saved = c.cam_commit(ids, SETTINGS, **guard, plan_hash=result["plan_hash"],
                             request_id="two-islands")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "two.cad.json"
            c.save_project_as(path, **c.guard())
            reloaded = Commands()
            reloaded.open_project(path, **reloaded.guard())
            operation = reloaded.cam_get(reloaded.document.id, saved["operation_id"])
            self.assertEqual(operation["preview"]["levels"], result["levels"])
            reloaded.move_entities([second], (1, 0), **reloaded.guard())
            self.assertTrue(reloaded.cam_get(reloaded.document.id, saved["operation_id"])["stale"])

    def test_denies_multi_island_tangency_and_narrow_clearance(self):
        c = self.commands
        for x, r in ((40, 4), (42, 4), (44, 4)):
            with self.subTest(center_x=x):
                island = c.create_circle((x, 20), r, **c.guard())["entity_id"]
                self.error([island, self.border, self.island], SETTINGS, "POCKET_ISLAND_CLEARANCE")
        island = c.create_circle((63, 20), 4, **c.guard())["entity_id"]
        self.error([island, self.border, self.island], SETTINGS, "POCKET_ISLAND_OUTSIDE")

    def test_rejects_narrow_island_gap_hidden_by_work_origin_rounding(self):
        c = self.commands
        border = c.create_polyline([(0, 0), (56, 0), (56, 24), (0, 24)],
                                   True, **c.guard())["entity_id"]
        # The island edges are 3.999999 mm apart, with the tightest gap between scan rows.
        first = c.create_circle((20.000002, 11.3661), 6.000005, **c.guard())["entity_id"]
        second = c.create_circle((34.000006, 11.3661), 4, **c.guard())["entity_id"]
        for origin_x in (0, -(2 ** 35)):
            with self.subTest(origin_x=origin_x):
                settings = {**SETTINGS, "work_origin_mm": [origin_x, 0], "stepover_mm": 4,
                            "stock_bounds_mm": [-origin_x - 5, -5, -origin_x + 61, 29]}
                self.error([first, border, second], settings, "POCKET_ISLAND_CLEARANCE")

    def test_mcp_schema_and_desktop_render_share_raster_geometry(self):
        import asyncio
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            window = WorkbenchWindow(workspace)
            try:
                window.show()
                c = window.commands
                ids = [
                    c.create_polyline([(0, 0), (60, 0), (60, 40), (0, 40)],
                                      True, **c.guard())["entity_id"],
                    c.create_circle((30, 20), 6, **c.guard())["entity_id"],
                    c.create_circle((47, 20), 4, **c.guard())["entity_id"],
                ]
                c.select_entities(ids)
                window.open_cam_preview()
                app.processEvents()
                dock = window._cam_dock
                mode, mode_index = next((b, i) for b in dock.findChildren(QComboBox)
                                        for i in range(b.count()) if b.itemText(i).startswith("口袋："))
                mode.setCurrentIndex(mode_index)
                stepover = next(f for f in dock.findChildren(QLineEdit) if f.accessibleName().startswith("步距"))
                self.assertTrue(stepover.isEnabled())
                button = next(b for b in dock.findChildren(QPushButton) if b.text() == "计算预览")
                with patch.object(c, "cam_preview", wraps=c.cam_preview) as spy:
                    button.click()
                args, kwargs = spy.call_args
                expected = c.cam_preview(*args, **kwargs)
                self.assertEqual(len(window.canvas._cam_paths), len(expected["levels"][0]["paths"]))

                async def wire():
                    with patch("engraving.mcp_bridge.request_tool",
                               side_effect=lambda ws, name, payload: {"ok": True, "result": c.call_local(name, payload, ws)}):
                        reply = await make_server(workspace).call_tool("cam_preview", {
                            "entity_ids": args[0], "spec": args[1], **kwargs,
                        })
                        self.assertEqual(reply.structured_content["result"]["levels"], expected["levels"])

                asyncio.run(wire())
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
