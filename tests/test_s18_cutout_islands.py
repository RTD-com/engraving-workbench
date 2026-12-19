"""Independent concave boundaries and circular islands for the S18 offline preview."""

import asyncio
from collections import defaultdict
from copy import deepcopy
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError


MODE = "cutout_island_pocket"
L_SHAPE = ((13, 7), (89, 7), (89, 41), (58, 41), (58, 69), (13, 69))
NOTCHED = ((13, 7), (89, 7), (89, 69), (62, 69), (62, 39), (48, 39), (48, 69), (13, 69))
CIRCLES = ((30, 25, 4), (68, 22, 5))
SETTINGS = dict(mode=MODE, tool_diameter_mm=4, depth_mm=2.5, max_stepdown_mm=1.5,
                safety_z_mm=5, stock_bounds_mm=[-10, -10, 105, 85], stepover_mm=3.5)


def geometry(c, shape=L_SHAPE, circles=CIRCLES):
    ids = [c.create_polyline(shape, True, **c.guard())["entity_id"]]
    ids.extend(c.create_circle((x, y), radius, **c.guard())["entity_id"] for x, y, radius in circles)
    return ids


def assert_clear(test, level, circles, notch, origin):
    """Independent continuous-distance oracle, not a reconstruction of the raster."""
    rows = defaultdict(list)
    ox, oy = origin
    previous_end = None
    for path in level["paths"]:
        row = path["scan_row"]
        cut = path["centerline"]
        first, last = cut["start"], cut["end"]
        lo, hi = sorted((first[0] + ox, last[0] + ox))
        y = first[1] + oy
        test.assertEqual(first[1], last[1])
        test.assertGreaterEqual(min(lo - 13, 89 - hi, y - 7, 69 - y), 2.0)
        left, bottom, right, top = notch
        test.assertGreaterEqual(hypot(max(left - hi, lo - right, 0), max(bottom - y, y - top, 0)), 2.0)
        for cx, cy, radius in circles:
            test.assertGreaterEqual(hypot(max(lo - cx, cx - hi, 0), y - cy), radius + 2.0)
        test.assertEqual(path["side"], "keep_island")
        test.assertFalse(path["closed"])
        rows[row].append((first, last))
        travel = [motion for motion in path["motions"] if motion["kind"] == "travel"]
        if previous_end is not None and previous_end != first:
            move, = travel
            test.assertEqual(move["from_mm"], [*previous_end, 5])
            test.assertEqual(move["to_mm"], [*first, 5])
        previous_end = last
        test.assertEqual(path["motions"][-2], {"kind": "cut", "z_mm": level["z_mm"]})
    for row, spans in rows.items():
        assert_direction = test.assertGreater if row % 2 else test.assertLess
        for start, end in spans:
            assert_direction(start[0], end[0])
        for (_, end), (start, _) in zip(spans, spans[1:]):
            (test.assertGreater if row % 2 else test.assertLess)(end[0], start[0])
    test.assertTrue(any(len(row) == 3 for row in rows.values()))
    scan_y = [row[0][0][1] + oy for row in rows.values()]
    test.assertTrue(all(0 < b - a <= 3.5 for a, b in zip(scan_y, scan_y[1:])))


class S18CutoutIslandsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.commands = Commands()

    def test_two_islands_clip_same_row_with_continuous_clearance_for_l_and_notch(self):
        for shape, cutout in ((L_SHAPE, (58, 41, 89, 69)), (NOTCHED, (48, 39, 62, 69))):
            for mirrored, origin in ((False, (9, -8)), (True, (-900_000, 920_000))):
                with self.subTest(shape=len(shape), mirrored=mirrored, origin=origin):
                    corners, circles, notch = shape, CIRCLES, cutout
                    if mirrored:
                        corners = tuple((102 - x, y) for x, y in reversed(shape))
                        circles = tuple((102 - x, y, radius) for x, y, radius in CIRCLES)
                        notch = (102 - cutout[2], cutout[1], 102 - cutout[0], cutout[3])
                    c = Commands()
                    ids = geometry(c, corners, circles)
                    ox, oy = origin
                    spec = SETTINGS | {"work_origin_mm": [ox, oy],
                                       "stock_bounds_mm": [-10 - ox, -10 - oy, 105 - ox, 85 - oy]}
                    before = deepcopy(c.get_document())
                    preflight = c.cam_inspect(list(reversed(ids)), mode=MODE, **c.guard())["contours"]
                    self.assertEqual([r["entity_id"] for r in preflight], [ids[0], *sorted(ids[1:])])
                    self.assertEqual([r["nesting_depth"] for r in preflight], [0, 1, 1])
                    result = c.cam_preview(ids, spec, **c.guard())
                    self.assertEqual(result["verification"], "analytic_2d_cutout_circle_islands_clearance")
                    self.assertEqual(result["scope"], "offline_preview_only")
                    self.assertEqual([level["z_mm"] for level in result["levels"]], [-1.5, -2.5])
                    for level in result["levels"]:
                        assert_clear(self, level, circles, notch, origin)
                        self.assertTrue(all(p["island_entity_ids"] == sorted(ids[1:]) for p in level["paths"]))
                    flipped = c.cam_preview(list(reversed(ids)), spec, **c.guard())
                    self.assertEqual(flipped["levels"], result["levels"])
                    self.assertEqual(before, c.get_document())

    def test_requires_explicit_islands_and_does_not_adopt_unselected_shapes(self):
        c = self.commands
        border, first, second = geometry(c)
        c.create_line((55, 26), (57, 29), **c.guard())
        extra = c.create_circle((78, 63), 1, **c.guard())["entity_id"]  # in removed notch
        selected = [border, first]
        p = c.cam_preview(selected, SETTINGS, **c.guard())
        self.assertEqual({tuple(path["island_entity_ids"]) for path in p["levels"][0]["paths"]}, {(first,)})
        self.assertNotIn(second, p["entity_ids"])
        before = deepcopy(c.get_document())
        for ids, code in (([border], "POCKET_SELECTION"), ([first, second], "POCKET_SELECTION"),
                          ([border, first, extra], "POCKET_ISLAND_OUTSIDE")):
            with self.subTest(ids=ids), self.assertRaises(WorkbenchError) as failure:
                c.cam_inspect(ids, mode=MODE, **c.guard())
            self.assertEqual(failure.exception.code, code)
        # Legacy no-island mode still refuses island selection; its audit cannot mislabel the new mode.
        for mode in ("corner_pocket", "notched_pocket"):
            with self.assertRaises(WorkbenchError):
                c.cam_preview(selected, SETTINGS | {"mode": mode}, **c.guard())
        with self.assertRaises(WorkbenchError) as failure:
            c.cam_audit(selected, SETTINGS, plan_hash=p["plan_hash"], level_index=0, path_index=0, **c.guard())
        self.assertEqual(failure.exception.code, "AUDIT_UNSUPPORTED")
        self.assertEqual(c.get_document(), before)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_narrow_gap_notch_diagonal_and_unreachable_or_nested_islands_fail_closed(self):
        for circles, code in (
            (((20.000001, 20, 3),), "POCKET_ISLAND_CLEARANCE"),  # outer wall−island
            (((53, 36.11, 3),), "POCKET_ISLAND_CLEARANCE"),    # Euclidean corner−island
            (((27, 30, 3), (37.000001, 30, 3)), "POCKET_ISLAND_CLEARANCE"),
            (((27, 26, 6), (27, 26, 1)), "POCKET_ISLAND_CLEARANCE"),
            (((27, 26, 4), (35, 26, 4)), "POCKET_ISLAND_CLEARANCE"),  # raw tangency
            (((80, 62, 2),), "POCKET_ISLAND_OUTSIDE"),
        ):
            for ox in (0, -980_000):
                with self.subTest(circles=circles, ox=ox):
                    c = Commands()
                    ids = geometry(c, circles=circles)
                    spec = SETTINGS | {"work_origin_mm": [ox, 0], "stock_bounds_mm": [-10 - ox, -10, 100 - ox, 80]}
                    before = deepcopy(c.get_document())
                    with self.assertRaises(WorkbenchError) as failure:
                        c.cam_preview(ids, spec, **c.guard())
                    self.assertEqual(failure.exception.code, code)
                    self.assertEqual(c.get_document(), before)
        # Tight but sufficiently above the margin; near the notch corner use true diagonal distance.
        for circles in (((20.00001, 20, 3),), ((53, 36, 3),),
                        ((27, 30, 3), (37.00001, 30, 3))):
            c = Commands()
            ids = geometry(c, circles=circles)
            self.assertTrue(c.cam_preview(ids, SETTINGS, **c.guard())["levels"][0]["paths"])

    def test_narrow_arm_cannot_be_silently_dropped(self):
        c = self.commands
        shape = ((13, 7), (89, 7), (89, 41), (16.9, 41), (16.9, 69), (13, 69))
        ids = geometry(c, shape, ((68, 22, 5),))
        before = deepcopy(c.get_document())
        with self.assertRaises(WorkbenchError) as failure:
            c.cam_preview(ids, SETTINGS, **c.guard())
        self.assertEqual(failure.exception.code, "POCKET_CLEARANCE")
        self.assertEqual(c.get_document(), before)

    def test_complexity_and_origin_limits_do_not_return_partial_previews(self):
        c = self.commands
        ids = geometry(c)
        for spec in (SETTINGS | {"stepover_mm": 0.01}, SETTINGS | {"work_origin_mm": [-(2 ** 35), 0]}):
            before = deepcopy(c.get_document())
            with self.assertRaises(WorkbenchError) as failure:
                c.cam_preview(ids, spec, **c.guard())
            self.assertEqual(failure.exception.code, "TOO_COMPLEX")
            self.assertEqual(c.get_document(), before)
        with self.assertRaises(WorkbenchError) as failure:
            c.cam_inspect(geometry(c, circles=tuple((24 + i, 22, 1) for i in range(9))),
                          mode=MODE, **c.guard())
        self.assertEqual(failure.exception.code, "TOO_COMPLEX")

    def test_saved_project_revalidates_mode_and_editing_an_island_makes_it_stale(self):
        c = self.commands
        ids = geometry(c)
        guard = c.guard()
        before = deepcopy(c.get_document())
        for modifier, code in (({"compensation": "inside"}, "INVALID_ARGUMENT"),
                               ({"direction": "clockwise"}, "INVALID_DIRECTION"),
                               ({"start_near_mm": [3, 4]}, "INVALID_START_HINT")):
            with self.assertRaises(WorkbenchError) as failure:
                c.cam_preview(ids, SETTINGS | modifier, **guard)
            self.assertEqual(failure.exception.code, code)
        self.assertEqual(before, c.get_document())

        computed = c.cam_preview(ids, SETTINGS, **guard)
        self.assertEqual(computed["parameters"]["compensation"], "none")
        saved = c.cam_commit(ids, SETTINGS, plan_hash=computed["plan_hash"], request_id="s18-synthetic", **guard)
        node = self.root / "synthetic.cad.json"
        c.save_project_as(node, **c.guard())
        reopened = Commands()
        reopened.open_project(node, **reopened.guard())
        operation = reopened.cam_get(reopened.document.id, saved["operation_id"])
        self.assertEqual(operation["parameters"]["mode"], MODE)
        self.assertEqual(operation["preview"]["levels"], computed["levels"])
        reopened.move_entities([ids[2]], (0, 1), **reopened.guard())
        self.assertTrue(reopened.cam_get(reopened.document.id, saved["operation_id"])["stale"])
        self.assertEqual(list(self.root.iterdir()), [node])

    def test_actual_desktop_and_registered_mcp_use_same_geometry(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        c = window.commands
        ids = geometry(c)
        c.select_entities(ids)
        before = deepcopy(c.get_document())
        window.open_cam_preview()
        app.processEvents()
        dock = window._cam_dock
        mode = next(box for box in dock.findChildren(QComboBox) if box.accessibleName() == "刀路方式")
        self.assertEqual(mode.currentData(), ("closed_profile", "auto"))
        mode.setCurrentIndex(next(i for i in range(mode.count()) if mode.itemData(i) == (MODE, "none")))
        step = next(f for f in dock.findChildren(QLineEdit) if f.accessibleName().startswith("步距"))
        self.assertTrue(step.isEnabled())
        button = next(b for b in dock.findChildren(QPushButton) if b.text() == "计算预览")
        with patch.object(c, "cam_preview", wraps=c.cam_preview) as tapped:
            button.click()
        args, guard = tapped.call_args
        expected = c.cam_preview(*args, **guard)
        self.assertEqual(len(window.canvas._cam_paths), len(expected["levels"][0]["paths"]))

        async def run():
            with patch("engraving.mcp_bridge.request_tool",
                       side_effect=lambda ws, name, inputs: {"ok": True, "result": c.call_local(name, inputs, ws)}):
                res = await make_server(self.root).call_tool("cam_preview", {"entity_ids": args[0],
                                                                            "spec": args[1], **guard})
                self.assertEqual(res.structured_content["result"], expected)
        asyncio.run(run())
        self.assertEqual(c.get_document(), before)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
