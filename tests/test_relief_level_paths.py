"""Exact stitching of the horizontal level-plane graph."""

import asyncio
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.relief import stitch_level_segments
from test_relief import png
from test_relief_obj import SCALE


def edge(a, b):
    return tuple(sorted((tuple(a), tuple(b))))


class ReliefLevelPathTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "height.png"
        self.path.write_bytes(png(((0, 100), (0, 100))))
        self.c = Commands()

    def assert_partition(self, z, result):
        original = self.c.relief_level_preview(self.path, **SCALE, level_z_mm=z)
        self.assertEqual(original["segment_count"], result["segment_count"])
        self.assertEqual(Counter(edge(*e) for e in original["segments_mm"]),
                         Counter(edge(p, q) for item in result["paths"]
                                 for p, q in zip(item["points_mm"], item["points_mm"][1:])))

    def test_ramp_cycle_and_no_intersection(self):
        r = self.c.relief_level_paths(self.path, **SCALE, level_z_mm=50)
        self.assertEqual(r["paths"], [{"closed": False, "points_mm": [[20, 0], [20, 10], [20, 20]]}])
        self.assertEqual(r["junctions"], [])
        self.assert_partition(50, r)
        self.path.write_bytes(png(((25, 25), (25, 25))))
        r = self.c.relief_level_paths(self.path, **SCALE, level_z_mm=25)
        self.assertEqual(r["paths"], [{"closed": True, "points_mm": [[0, 0], [0, 20], [40, 20], [40, 0], [0, 0]]}])
        self.assert_partition(25, r)
        r = self.c.relief_level_paths(self.path, **SCALE, level_z_mm=26)
        self.assertEqual((r["paths"], r["junctions"], r["path_count"]), ([], [], 0))

    def test_actual_saddle_splits_paths_and_reports_exact_degree(self):
        self.path.write_bytes(png(((0, 100, 0), (0, 50, 0), (0, 100, 0))))
        r = self.c.relief_level_paths(self.path, **SCALE, level_z_mm=50)
        self.assertEqual(r["junctions"], [{"xy_mm": [20, 10], "degree": 4}])
        self.assertEqual(r["path_count"], 4)
        self.assertTrue(all(not item["closed"] and [20, 10] in (item["points_mm"][0], item["points_mm"][-1])
                            for item in r["paths"]))
        self.assert_partition(50, r)

    def test_two_closed_cycles_touching_a_single_junction_never_join_across_it(self):
        # Two interior peaks touch only at the center sample exactly on the plane.
        # Every other surrounding sample lies below it, closing the two contours.
        data = png(((0, 0, 0, 0, 0), (0, 0, 100, 0, 0), (0, 0, 50, 0, 0),
                    (0, 0, 100, 0, 0), (0, 0, 0, 0, 0)))
        self.path.write_bytes(data)
        c = self.c
        before = c.guard(), c.document.drawing
        result = c.call_local("relief_level_paths", dict(path=self.path.name, **SCALE, level_z_mm=50), self.root)
        pivot = [20, 10]
        self.assertEqual(result["junctions"], [{"xy_mm": pivot, "degree": 4}])
        self.assertEqual((result["path_count"], result["segment_count"]), (2, 12))
        lower = (pivot, (15, 7.5), (15, 5), (20, 2.5), (25, 2.5), (25, 5), pivot)
        upper = (pivot, (15, 15), (15, 17.5), (20, 17.5), (25, 15), (25, 12.5), pivot)
        self.assertEqual({frozenset(edge(a, b) for a, b in zip(row["points_mm"], row["points_mm"][1:]))
                          for row in result["paths"]},
                         {frozenset(edge(a, b) for a, b in zip(loop, loop[1:])) for loop in (lower, upper)})
        for item in result["paths"]:
            self.assertTrue(item["closed"])
            self.assertEqual(item["points_mm"][0], pivot)
            self.assertEqual(item["points_mm"][-1], pivot)
            self.assertNotIn(pivot, item["points_mm"][1:-1])
        self.assert_partition(50, result)
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_near_but_distinct_points_never_snap_and_order_is_deterministic(self):
        segments = [[[0, 0], [1, 0]], [[1 + 1e-10, 0], [2, 0]], [[2, 0], [3, 0]]]
        r = stitch_level_segments({"segments_mm": segments, "segment_count": 3})
        self.assertEqual(r["path_count"], 2)
        rev = [s[::-1] for s in segments[::-1]]
        self.assertEqual(r, stitch_level_segments({"segments_mm": rev, "segment_count": 3}))
        with self.assertRaises(WorkbenchError) as exc:
            self.c.call_local("relief_level_paths", {"path": "../outside.png", "level_z_mm": 25, **SCALE}, self.root)
        self.assertEqual(exc.exception.code, "PATH_OUTSIDE_WORKSPACE")
        self.path.write_bytes(png(tuple(tuple((i + j) % 2 * 255 for j in range(64)) for i in range(64))))
        with self.assertRaises(WorkbenchError) as exc:
            self.c.call_local("relief_level_paths", {"path": self.path.name, "level_z_mm": 25, **SCALE}, self.root)
        self.assertEqual(exc.exception.code, "RELIEF_LEVEL_LIMIT")

    def test_same_desktop_and_mcp_paths_without_project_or_file_changes(self):
        from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QLabel, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server
        from engraving.relief_panel import _level_plot

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        original = self.path.read_bytes()
        try:
            c = window.commands
            before = (c.guard(), c.document.drawing)

            async def request():
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                           {"ok": True, "result": c.call_local(tool, args, ws)}):
                    response = await make_server(self.root).call_tool("relief_level_paths", {
                        "path": self.path.name, **SCALE, "level_z_mm": 50.0})
                    return response.structured_content["result"]

            expected = asyncio.run(request())
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "PNG")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕等高线")).trigger()
            dialog = window._operation_form
            for name, value in (SCALE | {"level_z_mm": 50}).items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            joined = dialog.findChild(QCheckBox, "levelJoined")
            self.assertFalse(joined.isChecked())
            joined.setChecked(True)
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "计算等高线")
            with patch("engraving.relief_panel._level_plot", wraps=_level_plot) as draw:
                button.click()
                self.assertEqual(draw.call_args.args[0], expected)
            self.assertIn("1 条路径", dialog.findChild(QLabel, "reliefHeightSummary").text())
            self.assertEqual((c.guard(), c.document.drawing), before)
            self.assertEqual(list(self.root.iterdir()), [self.path])
            self.assertEqual(self.path.read_bytes(), original)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
