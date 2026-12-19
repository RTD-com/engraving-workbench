"""Independent public planar geometry checks for the bounded S18 slanted mode."""

import asyncio
from copy import deepcopy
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
from engraving.geometry import Polyline, Vertex


MODE = "slanted_pocket"
SHAPE = ((3, 2), (57, 5), (45, 16), (55, 29), (50, 48), (1, 46))
SECOND = ((9, 4), (72, 12), (65, 27), (77, 39), (72, 59), (15, 54), (20, 39))
FLAT_EDGES = ((3, 2), (57, 2), (45, 16), (55, 29), (50, 48), (1, 48), (0, 25))
SETTINGS = dict(mode=MODE, tool_diameter_mm=4, depth_mm=2.5, max_stepdown_mm=1.5,
                safety_z_mm=5, stock_bounds_mm=[-20, -10, 120, 100], stepover_mm=3.5)


def _distance_point_segment(p, a, b):
    wx, wy = b[0] - a[0], b[1] - a[1]
    vx, vy = p[0] - a[0], p[1] - a[1]
    t = min(1.0, max(0.0, (vx * wx + vy * wy) / (wx * wx + wy * wy)))
    return hypot(vx - t * wx, vy - t * wy)


def _verify_line(test, lo, hi, y, outline, radius=2):
    """Oracle based on analytic horizontal ray intersections and closest points."""
    cuts = []
    closest = float("inf")
    for a, b in zip(outline, outline[1:] + outline[:1], strict=True):
        if min(a[1], b[1]) <= y < max(a[1], b[1]):
            x = a[0] + (b[0] - a[0]) * ((y - a[1]) / (b[1] - a[1]))
            cuts.append(x)
            test.assertFalse(lo <= x <= hi)  # no crossing/cut through a recess
        elif a[1] == b[1] == y:
            test.assertTrue(hi < min(a[0], b[0]) or lo > max(a[0], b[0]))
        nearest = lambda p: hypot(p[0] - min(hi, max(lo, p[0])), p[1] - y)
        closest = min(closest, _distance_point_segment((lo, y), a, b), _distance_point_segment((hi, y), a, b),
                      nearest(a), nearest(b))
    test.assertEqual(sum(x < (lo + hi) / 2 for x in cuts) % 2, 1)
    test.assertGreaterEqual(closest, radius)


class S18SlantedTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def _make(self, shape=SHAPE, *, closed=True):
        c = Commands()
        entity = c.create_polyline(shape, closed, **c.guard())["entity_id"]
        return c, entity

    def _reject(self, c, ids, expected, spec=SETTINGS):
        before = deepcopy(c.get_document())
        with self.assertRaises(WorkbenchError) as fail:
            c.cam_preview(ids, spec, **c.guard())
        self.assertEqual(fail.exception.code, expected)
        self.assertEqual(before, c.get_document())

    def test_all_emitted_segments_have_independent_clearance_in_two_coordinate_frames(self):
        polygons = (SHAPE, SECOND, tuple((80 - x + 2 * y / 7, y + 16) for x, y in reversed(SHAPE)))
        for shape in polygons:
            c, entity = self._make(shape)
            before = deepcopy(c.get_document())
            for ox, oy in ((8, -6), (-876_000, 940_000)):
                with self.subTest(shape=len(shape), origin=(ox, oy)):
                    work_shape = tuple((x - ox, y - oy) for x, y in shape)
                    spec = SETTINGS | {"work_origin_mm": [ox, oy],
                                       "stock_bounds_mm": [-20-ox, -10-oy, 120-ox, 100-oy]}
                    preflight = c.cam_inspect([entity], mode=MODE, **c.guard())
                    self.assertEqual(preflight["contours"][0]["entity_id"], entity)
                    result = c.cam_preview([entity], spec, **c.guard())
                    self.assertEqual(result["verification"], "analytic_2d_slanted_pocket_clearance")
                    self.assertEqual(result["scope"], "offline_preview_only")
                    self.assertEqual([level["z_mm"] for level in result["levels"]], [-1.5, -2.5])
                    last = None
                    for level in result["levels"]:
                        ys = []
                        self.assertGreater(len(level["paths"]), 5)
                        for index, path in enumerate(level["paths"]):
                            self.assertEqual(path["scan_row"], index)
                            self.assertEqual(path["entity_id"], entity)
                            self.assertEqual(path["side"], "inside")
                            self.assertFalse(path["closed"])
                            x1, y = path["centerline"]["start"]
                            x2, y2 = path["centerline"]["end"]
                            self.assertEqual(y, y2)
                            (self.assertGreater if index % 2 else self.assertLess)(x1, x2)
                            lo, hi = sorted((x1, x2))
                            _verify_line(self, lo, hi, y, work_shape)
                            _verify_line(self, lo + ox, hi + ox, y + oy, shape)
                            ys.append(y)
                            motions = path["motions"]
                            travel = last is not None and last != [x1, y]
                            if travel:
                                self.assertEqual(motions[0], {"kind": "travel", "from_mm": [*last, 5],
                                                              "to_mm": [x1, y, 5]})
                            self.assertEqual([m["kind"] for m in motions],
                                             (["travel"] if travel else []) + ["approach", "cut", "retract"])
                            last = [x2, y]
                        self.assertTrue(all(0 < b - a <= 3.5 for a, b in zip(ys, ys[1:])))
            self.assertEqual(before, c.get_document())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_nearby_events_from_different_ends_of_a_flat_edge_are_not_merged(self):
        for shape in (FLAT_EDGES, tuple((82 - x, y + 11) for x, y in reversed(FLAT_EDGES))):
            c, eid = self._make(shape)
            spec = SETTINGS | {"tool_diameter_mm": 4.2, "work_origin_mm": [-870_000, 930_000],
                               "stock_bounds_mm": [869_980, -930_010, 870_120, -929_900]}
            rows = c.cam_preview([eid], spec, **c.guard())["levels"][0]["paths"]
            self.assertGreater(len(rows), 5)
            for row in rows:
                a, b = (row["centerline"][key] for key in ("start", "end"))
                lo, hi = sorted((a[0] - 870_000, b[0] - 870_000))
                _verify_line(self, lo, hi, a[1] + 930_000, shape, radius=2.1)

    def test_original_narrow_neck_and_split_scan_band_are_not_silently_dropped(self):
        for width, expected in ((4.000001, "POCKET_CLEARANCE"), (8, "SLANTED_POCKET_TOPOLOGY")):
            neck = ((0, 0), (20, 0), (20, 9), (40, 9), (40, 0), (60, 0), (60, 25), (40, 25),
                    (40, 9 + width), (20, 9 + width), (20, 25), (0, 25))
            shear = tuple((x + y / 6, y) for x, y in neck)
            for ox in (0, -890_000):
                with self.subTest(width=width, origin=ox):
                    c, eid = self._make(shear)
                    spec = SETTINGS | {"work_origin_mm": [ox, 0], "stock_bounds_mm": [-20-ox, -10, 120-ox, 100]}
                    self._reject(c, [eid], expected, spec)

    def test_excludes_additional_selection_arcs_degenerate_and_unsupported_shapes(self):
        c, eid = self._make()
        c.create_circle((15, 18), 3, **c.guard())  # omitted; never an island
        preview = c.cam_preview([eid], SETTINGS, **c.guard())
        self.assertTrue(all("island_entity_ids" not in x for x in preview["levels"][0]["paths"]))
        all_ids = [e.id for e in c.document.drawing.entities]
        self._reject(c, all_ids, "SLANTED_POCKET_SELECTION")
        for shape, closed in ((SHAPE, False), (SHAPE[:3], True),
                              (((0, 0), (20, 0), (17, 20), (0, 20)), True),
                              (((0, 0), (30, 2), (0, 30), (28, 30), (13, 14)), True),
                              (((3, 2, 0.125), *SHAPE[1:]), True)):
            with self.subTest(shape=shape, closed=closed):
                case, key = self._make(shape, closed=closed)
                self._reject(case, [key], "SLANTED_POCKET_REQUIRED")
        self._reject(c, [eid], "OUT_OF_BOUNDS", SETTINGS | {"stock_bounds_mm": [0, 0, 56, 48]})
        self._reject(c, [eid], "TOO_COMPLEX", SETTINGS | {"work_origin_mm": [-(2 ** 35), 0]})
        self._reject(c, [eid], "TOO_COMPLEX", SETTINGS | {"stepover_mm": 0.01})

    def test_faulty_compensation_cannot_cut_a_notch_even_with_endpoints_inside(self):
        # Both ends of the wrong horizontal chord are inside the original flanks,
        # but the original recess interrupts the segment at about x=20.
        notch = ((0, 0), (80, 0), (90, 65), (35, 65), (34, 28), (16, 27), (15, 65), (-2, 65))
        c, eid = self._make(notch)
        wrong = Polyline(tuple(Vertex(*xy) for xy in ((6, 30), (71, 30), (75, 55), (6, 55))), True)
        with patch("engraving.pocket_slanted.regions.offset_contour", return_value=(wrong,)):
            self._reject(c, [eid], "DEGENERATE_GEOMETRY")
        with patch("engraving.pocket_slanted.regions.offset_contour", return_value=(wrong, wrong)):
            self._reject(c, [eid], "SLANTED_POCKET_TOPOLOGY")

    def test_existing_cli_and_registered_mcp_match_shared_preview_and_stale_saved_geometry(self):
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server
        c, eid = self._make()
        before = deepcopy(c.get_document())
        ids, kwargs = [eid], c.guard()
        expected = c.cam_preview(ids, SETTINGS, **kwargs)

        def request(ws, name, arguments):
            raw = json.dumps({"tool": name, "arguments": arguments}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws), raw)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                server = make_server(self.root)
                preflight = await server.call_tool("cam_inspect", {"entity_ids": ids, "mode": MODE, **kwargs})
                self.assertEqual(preflight.structured_content["result"], c.cam_inspect(ids, mode=MODE, **kwargs))
                result = await server.call_tool("cam_preview", {"entity_ids": ids, "spec": SETTINGS, **kwargs})
                self.assertEqual(result.structured_content["result"], expected)
        asyncio.run(run())
        self.assertEqual(before, c.get_document())
        with self.assertRaises(WorkbenchError) as fail:
            c.cam_audit(ids, SETTINGS, plan_hash=expected["plan_hash"], level_index=0, path_index=0, **kwargs)
        self.assertEqual(fail.exception.code, "AUDIT_UNSUPPORTED")

        committed = c.cam_commit(ids, SETTINGS, plan_hash=expected["plan_hash"], request_id="slanted-test", **kwargs)
        project, settings = self.root / "synthetic.cad.json", self.root / "spec.json"
        c.save_project_as(project, **c.guard())
        settings.write_text(json.dumps(SETTINGS), encoding="utf-8")
        originals = {p.name: p.read_bytes() for p in self.root.iterdir()}
        cli = subprocess.run([sys.executable, "-B", "-m", "engraving.cam_cli", "--workspace", str(self.root),
                              "--drawing", project.name, "--settings", settings.name, "--entity", eid],
                             capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(cli.stdout)["levels"], expected["levels"])
        reopened = Commands()
        reopened.open_project(project, **reopened.guard())
        operation = committed["operation_id"]
        self.assertEqual(reopened.cam_get(reopened.document.id, operation)["preview"]["levels"], expected["levels"])
        reopened.move_entities(ids, (1, 0), **reopened.guard())
        self.assertTrue(reopened.cam_get(reopened.document.id, operation)["stale"])
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, originals)

    def test_desktop_uses_shared_millimetre_preview_and_keeps_previous_default(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        c = window.commands
        eid = c.create_polyline(SHAPE, True, **c.guard())["entity_id"]
        c.select_entities([eid])
        before = deepcopy(c.get_document())
        window.open_cam_preview()
        app.processEvents()
        dock = window._cam_dock
        mode = next(box for box in dock.findChildren(QComboBox) if box.accessibleName() == "刀路方式")
        self.assertEqual(mode.currentData(), ("closed_profile", "auto"))
        mode.setCurrentIndex(next(i for i in range(mode.count()) if mode.itemData(i) == (MODE, "none")))
        step = next(f for f in dock.findChildren(QLineEdit) if f.accessibleName().startswith("步距"))
        self.assertTrue(step.isEnabled())
        go = next(b for b in dock.findChildren(QPushButton) if b.text() == "计算预览")
        with patch.object(c, "cam_preview", wraps=c.cam_preview) as observed:
            go.click()
        args, guard = observed.call_args
        result = c.cam_preview(*args, **guard)
        self.assertEqual(len(window.canvas._cam_paths), len(result["levels"][0]["paths"]))
        self.assertEqual(c.get_document(), before)


if __name__ == "__main__":
    unittest.main()
