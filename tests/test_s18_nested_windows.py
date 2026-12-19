"""Synthetic checks of explicitly selected nested regions; no reference or machine inputs."""

import asyncio
from collections import defaultdict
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
from test_s18_cutout_islands import L_SHAPE, NOTCHED, SETTINGS, geometry


MODE = "nested_cutout_pocket"
PARENTS = ((32, 24, 10), (72, 24, 8))
WINDOWS = ((33, 24, 4), (72, 24, 3))


class S18NestedWindowsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.commands = Commands()

    def setup_geometry(self, *, shape=L_SHAPE, windows=WINDOWS):
        c = self.commands
        ids = geometry(c, shape, (*PARENTS, *windows))
        return ids, SETTINGS | {"mode": MODE, "window_ids": ids[3:]}

    def refused(self, code, callback):
        c = self.commands
        previous = deepcopy((c.get_document(), c.document.drawing, c.document.selection))
        with self.assertRaises(WorkbenchError) as failure:
            callback()
        self.assertEqual(failure.exception.code, code)
        self.assertEqual(previous, (c.get_document(), c.document.drawing, c.document.selection))

    def test_two_selected_inner_windows_have_exact_region_sources_and_safe_connections(self):
        for shape, notch in ((L_SHAPE, (58, 41, 89, 69)), (NOTCHED, (48, 39, 62, 69))):
            c = Commands()
            ids = geometry(c, tuple(reversed(shape)), (*PARENTS, *WINDOWS))
            border, first, second, a, b = ids
            for ox, oy in ((9, -8), (-876_000, 940_000)):
                with self.subTest(shape=len(shape), origin=(ox, oy)):
                    spec = SETTINGS | {"mode": MODE, "window_ids": [b, a], "work_origin_mm": [ox, oy],
                                       "stock_bounds_mm": [-10 - ox, -10 - oy, 105 - ox, 85 - oy]}
                    previous = deepcopy(c.get_document())
                    check = c.cam_inspect(ids, mode=MODE, window_ids=[b, a], **c.guard())["contours"]
                    regions = {item["entity_id"]: item for item in check}
                    self.assertEqual([regions[k]["nesting_depth"] for k in ids], [0, 1, 1, 2, 2])
                    self.assertEqual([regions[k]["parent_island_id"] for k in (a, b)], [first, second])
                    p = c.cam_preview(ids, spec, **c.guard())
                    self.assertEqual(p["verification"], "analytic_2d_nested_cutout_windows_clearance")
                    self.assertEqual([level["z_mm"] for level in p["levels"]], [-1.5, -2.5])
                    other_order = c.cam_preview(list(reversed(ids)), spec | {"window_ids": [a, b]}, **c.guard())
                    self.assertEqual(other_order["levels"], p["levels"])
                    self.assertEqual(p["parameters"]["window_ids"], sorted([a, b]))
                    self.assertEqual(p["scope"], "offline_preview_only")

                    prev = None
                    for level in p["levels"]:
                        visited, scans = [], defaultdict(list)
                        for path in level["paths"]:
                            region = path["region_id"]
                            first_in_region = not visited or region != visited[-1]
                            if first_in_region:
                                self.assertNotIn(region, visited)
                                visited.append(region)
                            x1, y = path["centerline"]["start"]
                            x2, end_y = path["centerline"]["end"]
                            self.assertEqual(y, end_y)
                            self.assertFalse(path["closed"])
                            self.assertEqual(path["entity_id"], region)
                            scans[region].append((path["scan_row"], y))
                            dl, dr = sorted((x1 + ox, x2 + ox))
                            if region == border:
                                self.assertEqual(path["nesting_depth"], 0)
                                self.assertEqual(path["island_entity_ids"], sorted((first, second)))
                                for offset_x, offset_y in ((0, 0), (ox, oy)):
                                    lo, hi = sorted((x1 + offset_x, x2 + offset_x))
                                    ref_y = y + offset_y
                                    shift_x, shift_y = ox - offset_x, oy - offset_y
                                    self.assertGreaterEqual(min(lo - 13 + shift_x, 89 - shift_x - hi,
                                                                ref_y - 7 + shift_y, 69 - shift_y - ref_y), 2)
                                    left, bottom, right, top = notch
                                    self.assertGreaterEqual(hypot(max(left - shift_x - hi, lo - right + shift_x, 0),
                                                                  max(bottom - shift_y - ref_y,
                                                                      ref_y - top + shift_y, 0)), 2)
                                    for cx, cy, radius in PARENTS:
                                        dx = max(lo - cx + shift_x, cx - shift_x - hi, 0)
                                        self.assertGreaterEqual(hypot(dx, ref_y - cy + shift_y), radius + 2)
                            else:
                                self.assertEqual(path["nesting_depth"], 2)
                                index = (a, b).index(region)
                                self.assertEqual(path["parent_island_id"], (first, second)[index])
                                cx, cy, radius = WINDOWS[index]
                                self.assertLessEqual(hypot(max(abs(dl - cx), abs(dr - cx)), y + oy - cy), radius - 2)
                                lo, hi = sorted((x1, x2))
                                self.assertLessEqual(hypot(max(abs(lo - (cx - ox)), abs(hi - (cx - ox))),
                                                           y - (cy - oy)), radius - 2)
                            kinds = [m["kind"] for m in path["motions"]]
                            transitions = prev is not None and prev != [x1, y]
                            self.assertEqual(kinds, (["travel"] if transitions else []) + ["approach", "cut", "retract"])
                            if transitions:
                                self.assertEqual(path["motions"][0]["from_mm"], [*prev, 5])
                                self.assertEqual(path["motions"][0]["to_mm"], [x1, y, 5])
                            self.assertEqual(path["motions"][-2]["z_mm"], level["z_mm"])
                            prev = [x2, y]
                        self.assertEqual(visited, [border, *[value for _, value in sorted(((first, a), (second, b)))]])
                        for lines in scans.values():
                            self.assertEqual(sorted({n for n, _ in lines}), list(range(lines[-1][0] + 1)))
                    self.assertEqual(previous, c.get_document())

    def test_missing_names_and_unselected_window_never_trigger_automatic_cut(self):
        c = self.commands
        ids, settings = self.setup_geometry()
        border, first, second, a, b = ids
        self.refused("POCKET_WINDOW_SELECTION", lambda: c.cam_preview(ids, SETTINGS | {"mode": MODE}, **c.guard()))
        self.refused("POCKET_WINDOW_SELECTION", lambda: c.cam_preview(ids, settings | {"window_ids": []}, **c.guard()))
        self.refused("POCKET_WINDOW_SELECTION", lambda: c.cam_inspect(ids, mode=MODE, window_ids=[a, a], **c.guard()))
        self.refused("POCKET_WINDOW_SELECTION", lambda: c.cam_preview([border, first, second], settings, **c.guard()))
        self.refused("POCKET_WINDOW_PARENT", lambda: c.cam_preview([border, second, a], settings | {"window_ids": [a]}, **c.guard()))
        self.refused("POCKET_WINDOW_SELECTION", lambda: c.cam_preview([border, second], settings | {"window_ids": [a]}, **c.guard()))
        self.refused("POCKET_ISLAND_CLEARANCE", lambda: c.cam_preview(ids, settings | {"window_ids": [a]}, **c.guard()))
        self.refused("POCKET_WINDOW_SELECTION", lambda: c.cam_preview(ids, settings | {"window_ids": [border]}, **c.guard()))
        # A nested circle left entirely out of the explicit selection never adds cutting.
        preview = c.cam_preview([border, first, second, a], settings | {"window_ids": [a]}, **c.guard())
        self.assertEqual({p["region_id"] for p in preview["levels"][0]["paths"]}, {border, a})
        self.refused("POCKET_WINDOW_SELECTION", lambda: c.cam_inspect(ids, mode="on_line", window_ids=[a], **c.guard()))
        self.refused("POCKET_WINDOW_SELECTION", lambda: c.cam_preview(ids, settings | {"mode": "cutout_island_pocket"}, **c.guard()))
        self.refused("POCKET_ISLAND_CLEARANCE", lambda: c.cam_preview(ids, SETTINGS, **c.guard()))

    def test_near_tangent_thin_annulus_or_unreachable_window_rejects_whole_result(self):
        for changed, code in (
            ((37, 24, 5), "POCKET_WINDOW_PARENT"),              # internal tangent
            ((33, 24, 5), "POCKET_WINDOW_CLEARANCE"),            # annulus equals tool width
            ((32.999999, 24, 5), "POCKET_WINDOW_CLEARANCE"),    # gap lost inside reserve band
            ((32, 24, 2.0000005), "POCKET_WINDOW_CLEARANCE"),   # cutter cannot reach
        ):
            for origin in (0, -850_000):
                with self.subTest(changed=changed, origin=origin):
                    ids, spec = self.setup_geometry(windows=(changed, WINDOWS[1]))
                    spec |= {"work_origin_mm": [origin, 0], "stock_bounds_mm": [-10-origin, -10, 105-origin, 85]}
                    c = self.commands
                    self.refused(code, lambda: c.cam_preview(ids, spec, **c.guard()))
        c = self.commands
        ids, spec = self.setup_geometry(windows=((32.99999, 24, 5), WINDOWS[1]))
        self.assertTrue(c.cam_preview(ids, spec, **c.guard())["levels"])
        extra = c.create_circle((33, 24), 1, **c.guard())["entity_id"]
        self.refused("POCKET_WINDOW_NESTING", lambda: c.cam_preview(
            [*ids, extra], spec | {"window_ids": [*spec["window_ids"], extra]}, **c.guard()))
        ids = [*ids, extra]
        self.refused("POCKET_ISLAND_CLEARANCE", lambda: c.cam_preview(ids, spec, **c.guard()))

    def test_role_conflict_invalidates_saved_preview_and_blocks_recomputation(self):
        c = self.commands
        ids, spec = self.setup_geometry()
        guard = c.guard()
        preview = c.cam_preview(ids, spec, **guard)
        saved = c.cam_commit(ids, spec, plan_hash=preview["plan_hash"], request_id="nested-synthetic", **guard)
        op_id = saved["operation_id"]
        project = self.root / "synthetic.cad.json"
        c.save_project_as(project, **c.guard())
        reread = Commands()
        reread.open_project(project, **reread.guard())
        self.assertEqual(reread.cam_get(reread.document.id, op_id)["preview"]["levels"], preview["levels"])
        for role in ("ignore", "on_line", "outline"):
            with self.subTest(role=role):
                stale = c.guard()
                c.set_contour_roles([{"entity_id": ids[3], "role": role}], **c.guard())
                self.refused("STALE_DOCUMENT", lambda: c.cam_preview(ids, spec, **stale))
                self.refused("POCKET_ROLE_CONFLICT", lambda: c.cam_inspect(
                    ids, mode=MODE, window_ids=spec["window_ids"], **c.guard()))
                self.refused("POCKET_ROLE_CONFLICT", lambda: c.cam_preview(ids, spec, **c.guard()))
                view = c.cam_get(c.document.id, op_id)
                self.assertTrue(view["stale"])
                self.assertIsNone(view["preview"])
                self.refused("POCKET_ROLE_CONFLICT", lambda: c.cam_refresh_preview(op_id, **c.guard()))
        c.set_contour_roles([{"entity_id": ids[3], "role": "region"}, {"entity_id": ids[0], "role": "outline"}],
                            **c.guard())
        changed = c.cam_get(c.document.id, op_id)
        self.assertIsNone(changed["preview"])
        self.assertEqual(changed["stale_reasons"], ["OPERATION_DEPENDENCIES_CHANGED"])
        refresh = c.cam_refresh_preview(op_id, **c.guard())
        self.assertEqual(refresh["preview"]["levels"], preview["levels"])
        c.cam_refresh_commit(op_id, **c.guard(), refresh_hash=refresh["refresh_hash"])
        self.assertEqual(c.cam_get(c.document.id, op_id)["preview"]["levels"], preview["levels"])
        self.assertEqual(list(self.root.iterdir()), [project])

    def test_bad_generated_window_chord_refuses_even_if_other_regions_were_valid(self):
        from engraving.geometry import Line

        ids, spec = self.setup_geometry(windows=(WINDOWS[0],))
        c = self.commands
        # This finite and horizontally ordered chord exits the allowed disk in
        # work coordinates. Independent S18 checks must prevent partial output.
        frame = spec | {"work_origin_mm": [-800_000, 900_000],
                        "stock_bounds_mm": [799_990, -900_010, 800_105, -899_915]}
        bad = Line((800_031, -899_976), (800_035.000001, -899_976))
        with patch("engraving.pocket_nested.pocket.round_raster_lines", return_value=(None, [(0, bad)])):
            self.refused("DEGENERATE_GEOMETRY", lambda: c.cam_preview(ids, frame, **c.guard()))

    def test_live_mcp_dispatch_and_headless_existing_entry_are_identical_and_read_only(self):
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        c = self.commands
        ids, spec = self.setup_geometry()
        before = deepcopy(c.get_document())
        expected = c.cam_preview(ids, spec, **c.guard())

        def dispatch(ws, name, args):
            raw = json.dumps({"tool": name, "arguments": args}).encode("utf-8")
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws), raw)

        async def calls():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                server = make_server(self.root)
                req = {"entity_ids": ids, **c.guard()}
                preflight = await server.call_tool("cam_inspect", {**req, "mode": MODE, "window_ids": spec["window_ids"]})
                self.assertEqual(preflight.structured_content["result"],
                                 c.cam_inspect(ids, mode=MODE, window_ids=spec["window_ids"], **c.guard()))
                result = await server.call_tool("cam_preview", {**req, "spec": spec})
                self.assertEqual(result.structured_content["result"], expected)
        asyncio.run(calls())
        self.refused("AUDIT_UNSUPPORTED", lambda: c.cam_audit(
            ids, spec, plan_hash=expected["plan_hash"], level_index=0, path_index=0, **c.guard()))
        self.assertEqual(c.get_document(), before)
        self.assertEqual(list(self.root.iterdir()), [])

        drawing, request = self.root / "synthetic.cad.json", self.root / "spec.json"
        c.save_project_as(drawing, **c.guard())
        request.write_text(json.dumps(spec), encoding="utf-8")
        inputs = [sys.executable, "-B", "-m", "engraving.cam_cli", "--workspace", str(self.root),
                  "--drawing", drawing.name, "--settings", request.name]
        for identifier in ids:
            inputs.extend(("--entity", identifier))
        sent = {p.name: p.read_bytes() for p in self.root.iterdir()}
        cli = subprocess.run(inputs, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(cli.stdout)["levels"], expected["levels"])
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, sent)


if __name__ == "__main__":
    unittest.main()
