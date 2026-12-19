"""Public synthetic slanted regions with selected circles and independent distance checks."""

import asyncio
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
import json
from math import hypot
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving import pocket_slanted_islands
from test_s18_cutout_islands import geometry
from test_s18_slanted_pocket import SETTINGS, SHAPE, _verify_line


MODE = "slanted_island_pocket"
CIRCLES = ((16, 21, 4), (34, 23, 4))
WALL_3_4_5 = ((12, 3), (78, 7), (65, 22), (76, 38), (70, 70), (1, 68), (0, 19))


def _settings(ox=0, oy=0):
    return SETTINGS | {"mode": MODE, "work_origin_mm": [ox, oy],
                       "stock_bounds_mm": [-20 - ox, -10 - oy, 120 - ox, 100 - oy]}


class S18SlantedIslandsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def rejects(self, c, ids, expected, spec=None):
        before = deepcopy(c.get_document())
        with self.assertRaises(WorkbenchError) as failure:
            c.cam_preview(ids, _settings() if spec is None else spec, **c.guard())
        self.assertEqual(failure.exception.code, expected)
        self.assertEqual(c.get_document(), before)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_two_islands_split_rows_and_keep_full_rim_and_island_clearance_in_both_frames(self):
        for reflected, origin in ((False, (6, -7)), (True, (-870_000, 905_000))):
            with self.subTest(reflected=reflected, origin=origin):
                c = Commands()
                if reflected:
                    shape = tuple((82 - x, y + 11) for x, y in reversed(SHAPE))
                    circles = tuple((82 - x, y + 11, r) for x, y, r in CIRCLES)
                else:
                    shape, circles = SHAPE, CIRCLES
                ids = geometry(c, shape, circles)
                before = deepcopy(c.get_document())
                ox, oy = origin
                work = tuple((x - ox, y - oy) for x, y in shape)
                preflight = c.cam_inspect(ids[::-1], mode=MODE, **c.guard())["contours"]
                self.assertEqual([p["entity_id"] for p in preflight], [ids[0], *sorted(ids[1:])])
                self.assertEqual([p["nesting_depth"] for p in preflight], [0, 1, 1])
                result = c.cam_preview(ids, _settings(*origin), **c.guard())
                self.assertEqual(result["verification"], "analytic_2d_slanted_circle_islands_clearance")
                self.assertEqual(result["scope"], "offline_preview_only")
                self.assertEqual([p["z_mm"] for p in result["levels"]], [-1.5, -2.5])
                self.assertEqual(c.cam_preview(ids[::-1], _settings(*origin), **c.guard())["levels"], result["levels"])
                previous = None
                for level in result["levels"]:
                    rows = defaultdict(list)
                    for path in level["paths"]:
                        self.assertEqual(path["entity_id"], ids[0])
                        self.assertEqual(path["island_entity_ids"], sorted(ids[1:]))
                        self.assertEqual(path["side"], "keep_island")
                        self.assertFalse(path["closed"])
                        first = path["centerline"]["start"]
                        last = path["centerline"]["end"]
                        row = path["scan_row"]
                        rows[row].append((first, last))
                        compare = self.assertGreater if row % 2 else self.assertLess
                        compare(first[0], last[0])
                        self.assertEqual(first[1], last[1])
                        lo, hi = sorted((first[0], last[0]))
                        y = first[1]
                        _verify_line(self, lo, hi, y, work)
                        _verify_line(self, lo + ox, hi + ox, y + oy, shape)
                        for a, b, scan_y, dx, dy in ((lo, hi, y, ox, oy), (lo + ox, hi + ox, y + oy, 0, 0)):
                            for cx, cy, radius in circles:
                                horizontal = max(a - (cx - dx), (cx - dx) - b, 0)
                                self.assertGreaterEqual(hypot(horizontal, scan_y - (cy - dy)), radius + 2)
                        if previous is not None and previous != first:
                            travel = path["motions"][0]
                            self.assertEqual(travel, {"kind": "travel", "from_mm": [*previous, 5],
                                                      "to_mm": [*first, 5]})
                        self.assertEqual(path["motions"][-2], {"kind": "cut", "z_mm": level["z_mm"]})
                        previous = last
                    self.assertTrue(any(len(spans) == 3 for spans in rows.values()))
                    for row, spans in rows.items():
                        compare = self.assertGreater if row % 2 else self.assertLess
                        for (_, end), (start, _) in zip(spans, spans[1:]):
                            compare(end[0], start[0])
                    y_values = [row[0][0][1] for row in rows.values()]
                    self.assertTrue(all(0 < b - a <= 3.5 for a, b in zip(y_values, y_values[1:])))
                self.assertEqual(before, c.get_document())

    def test_true_slanted_wall_and_pair_gaps_straddle_the_buffer_threshold(self):
        # Point (6,11) lies on the edge between (12,3) and (0,19);
        # (4/5,3/5) is its inward unit normal, not an XY bounding check.
        for excess in (0.000001, 0.000010):
            distance = 8 + excess
            wall_circle = (6 + .8 * distance, 11 + .6 * distance, 4)
            for shape, circles in ((WALL_3_4_5, (wall_circle,)),
                                   (SHAPE, ((16, 26, 4), (28 + excess, 26, 4)))):
                for origin in ((0, 0), (-870_000, 905_000)):
                    with self.subTest(excess=excess, shape=len(shape), origin=origin):
                        c = Commands()
                        ids = geometry(c, shape, circles)
                        if excess < 0.000002:
                            self.rejects(c, ids, "POCKET_ISLAND_CLEARANCE", _settings(*origin))
                        else:
                            report = c.cam_preview(ids, _settings(*origin), **c.guard())
                            self.assertTrue(report["levels"][0]["paths"])

    def test_explicit_selection_nested_or_unreachable_and_old_mode_are_unchanged(self):
        c = Commands()
        border, first, second = geometry(c, SHAPE, CIRCLES)
        outside = c.create_circle((53, 16), 2, **c.guard())["entity_id"]  # inside bounds, outside concavity
        nested = c.create_circle((16, 21), 1, **c.guard())["entity_id"]
        report = c.cam_preview([border, first], _settings(), **c.guard())
        self.assertTrue(all(p["island_entity_ids"] == [first] for p in report["levels"][0]["paths"]))
        self.assertNotIn(second, report["entity_ids"])
        self.rejects(c, [border], "POCKET_SELECTION")
        self.rejects(c, [first, second], "POCKET_SELECTION")
        self.rejects(c, [border, first, outside], "POCKET_ISLAND_OUTSIDE")
        self.rejects(c, [border, first, nested], "POCKET_ISLAND_CLEARANCE")
        self.rejects(c, [border, first], "SLANTED_POCKET_SELECTION", SETTINGS)
        self.assertEqual(c.cam_preview([border], SETTINGS, **c.guard())["verification"],
                         "analytic_2d_slanted_pocket_clearance")
        self.rejects(c, [border, first], "TOO_COMPLEX", _settings(-(2 ** 35), 0))

    def test_bad_clipping_or_imprecise_work_representation_rejects_whole_preview(self):
        c = Commands()
        ids = geometry(c, SHAPE, CIRCLES)
        # An uncut line can miss each island at both endpoints but cut its middle.
        with patch("engraving.pocket_slanted_islands.cutout._allowed_intervals",
                   side_effect=lambda lo, hi, _: [(lo, hi)]):
            self.rejects(c, ids, "DEGENERATE_GEOMETRY")
        with patch("engraving.pocket_slanted_islands.cutout._allowed_intervals", return_value=()):
            self.rejects(c, ids, "POCKET_ISLAND_CLEARANCE")
        with patch("engraving.pocket_slanted_islands.cutout._allowed_intervals",
                   side_effect=lambda lo, hi, _: [(lo - 1, hi)]):
            self.rejects(c, ids, "DEGENERATE_GEOMETRY")
        border = c.document.drawing.entities[0]
        with patch("engraving.pocket_slanted_islands.slanted.raster_lines", return_value=(border, [])):
            self.rejects(c, ids, "POCKET_ISLAND_CLEARANCE")

        work_geometry = pocket_slanted_islands._work_geometry

        def shifted(points, circles, origin):
            rim, keepouts = work_geometry(points, circles, origin)
            return rim, tuple((x - Fraction(1), y, r, key) for x, y, r, key in keepouts)

        with patch("engraving.pocket_slanted_islands._work_geometry", side_effect=shifted):
            self.rejects(c, ids, "DEGENERATE_GEOMETRY", _settings(-870_000, 905_000))

    def test_offscreen_desktop_registered_mcp_and_cli_share_preview_without_implicit_writes(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        c = window.commands
        ids = geometry(c, SHAPE, CIRCLES)
        c.select_entities(ids)
        before = deepcopy(c.get_document())
        window.open_cam_preview()
        app.processEvents()
        dock = window._cam_dock
        menu = next(box for box in dock.findChildren(QComboBox) if box.accessibleName() == "刀路方式")
        self.assertEqual(menu.currentData(), ("closed_profile", "auto"))
        menu.setCurrentIndex(next(i for i in range(menu.count()) if menu.itemData(i) == (MODE, "none")))
        step = next(f for f in dock.findChildren(QLineEdit) if f.accessibleName().startswith("步距"))
        self.assertTrue(step.isEnabled())
        go = next(b for b in dock.findChildren(QPushButton) if b.text() == "计算预览")
        with patch.object(c, "cam_preview", wraps=c.cam_preview) as preview:
            go.click()
        (actual_ids, spec), guard = preview.call_args
        actual = c.cam_preview(actual_ids, spec, **guard)
        self.assertEqual(len(window.canvas._cam_paths), len(actual["levels"][0]["paths"]))
        self.assertEqual(before, c.get_document())

        def request(ws, name, inputs):
            raw = json.dumps({"tool": name, "arguments": inputs}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws), raw)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                server = make_server(self.root)
                env = {"entity_ids": ids, **guard}
                result = await server.call_tool("cam_inspect", {**env, "mode": MODE})
                self.assertEqual(result.structured_content["result"], c.cam_inspect(ids, mode=MODE, **guard))
                result = await server.call_tool("cam_preview", {**env, "spec": spec})
                self.assertEqual(result.structured_content["result"], actual)
        asyncio.run(run())
        self.assertEqual(c.get_document(), before)
        with self.assertRaises(WorkbenchError) as failure:
            c.cam_audit(ids, spec, plan_hash=actual["plan_hash"], level_index=0, path_index=0, **guard)
        self.assertEqual(failure.exception.code, "AUDIT_UNSUPPORTED")
        self.assertEqual(list(self.root.iterdir()), [])

        op_id = c.cam_commit(ids, spec, plan_hash=actual["plan_hash"], request_id="slanted-islands-test",
                             **guard)["operation_id"]
        project, settings = self.root / "synthetic.cad.json", self.root / "params.json"
        c.save_project_as(project, **c.guard())
        settings.write_text(json.dumps(spec), encoding="utf-8")
        seen = {p.name: p.read_bytes() for p in self.root.iterdir()}
        cmd = [sys.executable, "-B", "-m", "engraving.cam_cli", "--workspace", str(self.root),
               "--drawing", project.name, "--settings", settings.name]
        for key in ids:
            cmd.extend(("--entity", key))
        self.assertEqual(json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)["levels"],
                         actual["levels"])
        reopened = Commands()
        reopened.open_project(project, **reopened.guard())
        self.assertEqual(reopened.cam_get(reopened.document.id, op_id)["preview"]["levels"], actual["levels"])
        reopened.move_entities([ids[1]], (1, 0), **reopened.guard())
        self.assertTrue(reopened.cam_get(reopened.document.id, op_id)["stale"])
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, seen)


if __name__ == "__main__":
    unittest.main()
