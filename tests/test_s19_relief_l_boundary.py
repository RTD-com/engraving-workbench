"""Exact independent finite-edge and continuous-square oracle for the bounded S19 L domain."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
from itertools import pairwise
import json
from math import floor, inf, nextafter
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import relief_finishing, relief_process
from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s19_relief_finishing import installed
from test_s18_orthogonal_l_island_recipe import distance_sq

_TOOL = "preview_relief_finishing_l_boundary"
_NX, _NY = 12, 9
_ORIGIN, _PITCH = (-3., -2.), (1.5, 1.25)
_RIM = (-2.5, -1.5, 13., 7.5)
_X, _Y = 5.25, 3.25
_VALUES = tuple(10.5 if (i, j) == (4, 2) else 4 + .125*i + .0625*j + i*j/512
                for j in range(_NY) for i in range(_NX))


def heights(*, anchor=(0., 0.), values=_VALUES, known=True):
    return HeightGrid("l-domain", "L public synthetic relief", _NX, _NY,
                      tuple(x+o for x, o in zip(_ORIGIN, anchor, strict=True)), _PITCH,
                      pack(f"<{len(values)}f", *values), z_basis=DESIGN_Z if known else SOURCE_Z,
                      z_datum_mm=-333 if known else None)


def setup(*, anchor=(0., 0.)):
    return {"units": "mm", "bounds_work_mm": list(_RIM),
            "tool": {"tool_id": "l-flat", "kind": "flat_end", "diameter_mm": 1.25},
            "frame": {"frame_id": "l-frame", "origin_drawing_xy_mm": list(anchor),
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top", "design_height_at_stock_top_mm": 12},
            "stock_thickness_mm": 10, "stepover_mm": 1.125, "max_span_mm": 2.625, "safety_z_mm": 4.25}


def box_for(left, bottom):
    x0, y0, x1, y1 = _RIM
    return [x0 if left else _X, y0 if bottom else _Y, _X if left else x1, _Y if bottom else y1]


def oriented_edges(outer, removed):
    """Build original L polygon by reflecting a right/top corner to each requested orientation."""
    l, b, r, t = outer
    a, c, d, e = removed
    reflect_x, reflect_y = a == l, c == b
    notch_x = l + r - d if reflect_x else a
    notch_y = b + t - e if reflect_y else c
    ring = tuple((l+r-x if reflect_x else x, b+t-y if reflect_y else y)
                 for x, y in ((l, b), (r, b), (r, notch_y), (notch_x, notch_y), (notch_x, t), (l, t)))
    return list(pairwise((*ring, ring[0])))


def bounds(xs, y, radius):
    return min(xs)-radius, y-radius, max(xs)+radius, y+radius


def envelope(box, values):
    xs = [F(_ORIGIN[0]) + F(_PITCH[0])*i for i in range(_NX)]
    ys = [F(_ORIGIN[1]) + F(_PITCH[1])*j for j in range(_NY)]
    left, bottom, right, top = box

    def height(x, y):
        col, row = (x-xs[0])/F(_PITCH[0]), (y-ys[0])/F(_PITCH[1])
        i, j = min(_NX-2, floor(col)), min(_NY-2, floor(row))
        s, t = col-i, row-j
        a, b, c, d = [F(values[k]) for k in (j*_NX+i, j*_NX+i+1, (j+1)*_NX+i, (j+1)*_NX+i+1)]
        bottom, top = a + s*(b-a), c+s*(d-c)
        return bottom + (top-bottom)*t - 12

    values = [height(x, y) for x in (left, right, *(x for x in xs if left<x<right))
              for y in (bottom, top, *(y for y in ys if bottom<y<top))]
    return min(values), max(values)


class S19ReliefLBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "scope.txt").write_bytes(b"do not alter")

    def state(self, c):
        return (deepcopy(c.get_document()), c.document.drawing, c.document.selection, c.document.selection_epoch,
                c.document._index, tuple(c.document._history), {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def args(self, c, corner, spec=None, **extra):
        return {"grid_id": "l-domain", "spec": setup() if spec is None else spec, "corner_cutout_work_mm": corner,
                **c.guard(), **extra}

    def via_mcp(self, c, args, *, error=False):
        def dispatch(workspace, tool, payload):
            wire = json.dumps({"tool": tool, "arguments": payload}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=c), wire)

        async def go():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as called:
                response = await make_server(self.workspace).call_tool(_TOOL, args)
                called.assert_called_once()
                return response.structured_content["error" if error else "result"]
        return asyncio.run(go())

    def check(self, c, code, corner, spec=None, *, mcp=False, extra=None):
        before = self.state(c)
        args = self.args(c, corner, spec, **(extra or {}))
        with self.assertRaises(WorkbenchError) as blocked:
            c.preview_relief_finishing_l_boundary(**args)
        self.assertEqual(blocked.exception.code, code, str(blocked.exception))
        if mcp:
            self.assertEqual(self.via_mcp(c, args, error=True)["code"], code)
        self.assertEqual(self.state(c), before)

    def pages(self, c, args, *, mcp=False):
        result = c.preview_relief_finishing_l_boundary(**args, limit=100)
        if mcp:
            self.assertEqual(self.via_mcp(c, args | {"limit": 100}), result)
        seen = list(result["steps"])
        page = result
        while page["next_offset"] is not None:
            request = args | {"offset": page["next_offset"], "plan_hash": result["plan_hash"], "limit": 100}
            page = c.preview_relief_finishing_l_boundary(**request)
            if mcp:
                self.assertEqual(self.via_mcp(c, request), page)
            seen.extend(page["steps"])
        self.assertEqual([step["index"] for step in seen], list(range(result["step_count"])))
        return result, seen

    def independent(self, steps, corner, origin):
        a, b, p, q = map(F, corner)
        l, low, r, t = map(F, _RIM)
        radius = F(5,8)
        seen_v = seen_h = changed_depth = hidden_peak = False
        ox, oy = map(F, origin)
        nominal = [oriented_edges(tuple(map(F, _RIM)), tuple(map(F, corner)))]
        for convert in (lambda x, o: x+o, lambda x, o: F(float(x+o)),
                        lambda x, o: F(float(x+o)-float(o))):
            origin4 = (ox, oy, ox, oy)
            nominal.append(oriented_edges(tuple(convert(F(x), o) for x,o in zip(_RIM, origin4, strict=True)),
                                          tuple(convert(F(x), o) for x,o in zip(corner, origin4, strict=True))))
        safe = F(17, 4)
        rows = {}
        for first, second in pairwise(steps):
            self.assertEqual(first["end_mm"], second["start_mm"])
        for step in steps:
            start, end = map(lambda vals: tuple(map(F, vals)), (step["start_mm"], step["end_mm"]))
            if step["motion"] == "connect":
                self.assertEqual((start[2], end[2]), (safe, safe))
            elif step["motion"] != "cut":
                self.assertEqual(start[:2], end[:2])
                self.assertEqual(start[2] if step["motion"] == "approach" else end[2], safe)
            else:
                x, y, z = start
                u, v, w = end
                self.assertEqual(y, v)
                self.assertLessEqual(abs(x-u), F(21,8))
                self.assertGreaterEqual(min(z,w), -10)
                self.assertLessEqual(max(z,w), 0)
                rows[step["row_index"]] = y
                self.assertEqual(x > u, step["row_index"] % 2 == 1)
                seen_v |= b < y < q and (max(x,u) > p if a == l else min(x,u) < a)
                seen_h |= ((y > q) if b == low else (y < b)) and max(a, min(x,u)) < min(p, max(x,u))
                changed_depth |= z != w
                round_x = [F(float(float(val+ox)-ox)) for val in (x, u)]
                round_y = F(float(float(y+oy)-oy))
                for edges, base, row in ((nominal[0], (x,u), y), (nominal[0], round_x, round_y),
                                         (nominal[1], (x+ox,u+ox), y+oy),
                                         (nominal[2], [F(float(val+ox)) for val in (x,u)], F(float(y+oy))),
                                         (nominal[3], round_x, round_y)):
                    self.assertTrue(all(distance_sq(min(base), max(base), row, e, f) > radius**2 for e,f in edges))
                for xx, yy in (((x, u), y), (round_x, round_y),
                               ([F(float(val+ox))-ox for val in (x,u)], F(float(y+oy))-oy)):
                    x0, y0, x1, y1 = bounds(xx, yy, radius)
                    self.assertTrue(l < x0 < x1 < r and low < y0 < y1 < t)
                    self.assertTrue(x1 < a or x0 > p or y1 < b or y0 > q, "no cutter sweep in missing corner")
                    minimum, maximum = envelope((x0, y0, x1, y1), _VALUES)
                    self.assertLessEqual(F(step["surface_z_bounds_mm"][0]), minimum)
                    self.assertGreaterEqual(F(step["surface_z_bounds_mm"][1]), maximum)
                    self.assertGreaterEqual(min(z,w), maximum)
                    self.assertGreaterEqual(F(step["residual_upper_mm"]), max(z,w)-minimum)
                    hidden_peak |= maximum == F(-3,2)
        self.assertTrue(seen_v and seen_h and changed_depth)
        self.assertTrue(all(0 < b-a <= F(9,8) for a,b in pairwise(rows.values())))
        return hidden_peak

    def test_four_orientations_full_edges_surface_and_actual_cuts_in_both_original_arms(self):
        for left, bottom, anchor in ((False, False, (0., 0.)), (False, True, (621_401.125, -575_973.375)),
                                      (True, False, (-680_223.375, 515_739.125)), (True, True, (0., 0.))):
            with self.subTest(left=left, bottom=bottom, anchor=anchor):
                c = installed(heights(anchor=anchor))
                spec, corner = setup(anchor=anchor), box_for(left, bottom)
                before = self.state(c)
                result, steps = self.pages(c, self.args(c, corner, spec), mcp=(not left and not bottom))
                self.assertEqual(result["scope"], "offline_relief_l_boundary_finishing_preview")
                self.assertTrue(result["boundary_id"].startswith("l-corner:"))
                self.assertEqual(result["parameters"]["corner_cutout_work_mm"], corner)
                self.assertTrue(all(step["boundary_id"] == result["boundary_id"] for step in steps))
                self.assertFalse(result["residual"]["coverage_verified"] or result["machine_ready"])
                self.assertTrue(result["both_outer_arms_scanned"])
                self.assertEqual(result["boundary_verification"], "orthogonal_l_conservative_sweep_square")
                saw_peak = self.independent(steps, corner, anchor)
                if not left and not bottom:
                    self.assertTrue(saw_peak)
                self.assertEqual(result["residual"]["max_upper_mm"], max(s["residual_upper_mm"] for s in steps if s["motion"] == "cut"))
                self.assertEqual(self.state(c), before)

    def test_missing_corner_height_not_read_as_cut_and_real_last_arm_fail_is_atomic(self):
        high_missing = list(_VALUES)
        high_missing[7*_NX+10] = 16.
        c = installed(heights(values=high_missing))
        corner = box_for(False, False)
        before = self.state(c)
        with patch("engraving.relief_finishing._Surface.envelope", autospec=True,
                   side_effect=relief_finishing._Surface.envelope) as enveloped:
            preview = c.preview_relief_finishing_l_boundary(**self.args(c, corner, limit=1))
            self.assertGreater(enveloped.call_count, 1)
        self.assertGreater(preview["cut_span_count"], 30)
        self.assertEqual(self.state(c), before)
        # Matrix peak is close to the very last upper arm. First row is valid, but no first page may leak.
        high_missing[7*_NX+1] = 18.
        self.check(installed(heights(values=high_missing)), "RELIEF_FINISHING_Z_RANGE", corner, mcp=True, extra={"limit": 1})
        with patch("engraving.relief_finishing._MAX_EVALUATIONS", 32):
            self.check(c, "TOOLPATH_LIMIT", corner, extra={"limit": 1})

    def test_topology_tangency_precision_limits_and_unverified_datum_fail_closed(self):
        corner = box_for(False, False)
        c = installed(heights())
        for invalid in ((-.25, 0, 1, 1), (2, 3.25, 5, 7.5), (5.25, -1.5, 13, 7.5),
                        (5.25, 3.25, 13.125, 7.5), (nextafter(13., -inf), 3, nextafter(13., -inf), 7.5),
                        (5.25, 3.25, 13, nextafter(7.5, -inf)), None, (True, 3.25, 13, 7.5)):
            with self.subTest(invalid=invalid):
                self.check(c, "INVALID_RELIEF_L_BOUNDARY", invalid)
        self.check(c, "RELIEF_TOOL_CLEARANCE", [-1.25, 3.25, 13, 7.5])  # exactly Ø1.25 mm wide original arm
        self.check(c, "RELIEF_TOOL_CLEARANCE", [nextafter(-1.25, inf), 3.25, 13, 7.5])
        self.check(c, "RELIEF_FINISHING_BOUNDS", corner, setup() | {"bounds_work_mm": [-3.25, -1.5, 13, 7.5]})
        self.check(c, "TOOLPATH_LIMIT", corner, setup() | {"max_span_mm": .00001})
        self.check(c, "TOOLPATH_LIMIT", corner, setup() | {"stepover_mm": .00001})
        self.check(installed(heights(known=False)), "RELIEF_DESIGN_DATUM_REQUIRED", corner)
        base = 999_999.25
        tiny = {"units": "mm", "bounds_work_mm": [1e-8, 1e-8, 4.6e-7, 4.6e-7],
                "tool": {"tool_id": "tiny-flat", "kind": "flat_end", "diameter_mm": 2e-8},
                "frame": {"frame_id": "tiny-frame", "origin_drawing_xy_mm": [base, base], "xy_axes": "drawing_xy_aligned",
                          "z_zero": "stock_top", "design_height_at_stock_top_mm": 0},
                "stock_thickness_mm": 2, "stepover_mm": 1.047e-8, "max_span_mm": 5e-8, "safety_z_mm": 1}
        # One real arm witness row lies between two distinguishable near-origin values
        # but merges with a regular row when displayed at this large drawing origin.
        rim = [2.17e-7, 1.9473694210526316e-7, 4.6e-7, 4.6e-7]
        grid = HeightGrid("l-domain", "small synthetic grid", 9, 9, (base, base), (6e-8, 6e-8),
                          pack("<81f", *([-1]*81)), z_basis=DESIGN_Z, z_datum_mm=0)
        self.check(installed(grid), "RELIEF_FINISHING_PRECISION", rim, tiny)
        local = installed(replace(grid, origin_xy_mm=(0., 0.)))
        near = tiny | {"frame": tiny["frame"] | {"origin_drawing_xy_mm": [0., 0.]}}
        self.assertTrue(local.preview_relief_finishing_l_boundary(**self.args(local, rim, near, limit=1))
                        ["both_outer_arms_scanned"])

    def test_digest_pages_current_scope_and_legacy_rectangle_are_independent(self):
        corner = box_for(False, False)
        c = installed(heights())
        args = self.args(c, corner, limit=2)
        first = c.preview_relief_finishing_l_boundary(**args)
        digest = first["plan_hash"]
        self.check(c, "PREVIEW_MISMATCH", corner, extra={"offset": 2})
        self.check(c, "PREVIEW_MISMATCH", [5.125, _Y, 13, 7.5], extra={"offset": 2, "plan_hash": digest})
        self.check(c, "INVALID_ARGUMENT", corner, extra={"offset": first["step_count"]+1, "plan_hash": digest})
        rect = c.preview_relief_finishing("l-domain", setup(), **c.guard(), limit=2)
        self.assertTrue(rect["boundary_id"].startswith("rect:"))
        self.assertNotIn("corner_cutout_work_mm", rect["parameters"])
        self.check(c, "PREVIEW_MISMATCH", corner, extra={"plan_hash": rect["plan_hash"]})
        with self.assertRaises(WorkbenchError) as error:
            c.preview_relief_finishing("l-domain", setup() | {"corner_cutout_work_mm": corner}, **c.guard())
        self.assertEqual(error.exception.code, "INVALID_RELIEF_FINISHING_SETUP")
        existing_process = {"setup": setup(), "connection": relief_process.CONNECTION, "stages": [
            {"stage_id": "finish", "kind": "finish", "enabled": True, "max_stepdown_mm": 3},
        ]}
        relief_process.parameters(existing_process)
        foreign_process = existing_process | {"setup": setup() | {"corner_cutout_work_mm": corner}}
        with self.assertRaises(WorkbenchError) as error:
            c.preview_relief_process("l-domain", foreign_process, **c.guard())
        self.assertEqual(error.exception.code, "INVALID_RELIEF_FINISHING_SETUP")
        with self.assertRaises(ToolError):
            self.via_mcp(c, args | {"output": "not-an-output.eng"})
        plan = relief_finishing.generate_l_boundary

        def late(grid, spec, notch):
            steps = plan(grid, spec, notch)
            c.document.edit(replace(c.document.drawing, height_grids=(heights(values=(*_VALUES[:-1], 7)),)))
            return steps

        with patch("engraving.relief_finishing.generate_l_boundary", side_effect=late), self.assertRaises(WorkbenchError) as error:
            c.preview_relief_finishing_l_boundary(**args)
        self.assertEqual(error.exception.code, "STALE_DOCUMENT")
        self.check(c, "PREVIEW_MISMATCH", corner, extra={"offset": 2, "plan_hash": digest})


if __name__ == "__main__":
    unittest.main()
