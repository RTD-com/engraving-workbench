"""Native heightfield, true split scans, and independent exact finite-sweep and Z oracles."""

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

from engraving import relief_finishing, relief_keepout, relief_process
from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s19_relief_finishing import installed


_S19 = "preview_relief_finishing_rectangular_keepout"
_S20 = "preview_relief_process_rectangular_keepout"
_GRID = "internal-protected-zone"
_NX, _NY = 16, 12
_START, _PITCH = (-2.5, -3.), (1.25, 1.5)
_OUTER = [-1.75, -2.5, 15.5, 12.75]
_INNER = [3.625, 2.25, 9.875, 7.75]
_TOP = 12.5
_R = F(13, 16)
_SAFETY = 4.625


def fixture(anchor=(0., 0.), *, mirrored=False, inside_high=True, late_bad=False, known=True):
    values = [(10.75 if (i, j) == (2, 4) else
               20. if ((i, j) == (7, 5) and inside_high) or ((i, j) == (13, 10) and late_bad) else
               4 + i/4 + j/8 + i*j/512) for j in range(_NY) for i in range(_NX)]
    if mirrored:
        values = [value for j in range(_NY) for value in reversed(values[j*_NX:(j+1)*_NX])]

    def transformed(box):
        cross = 2*_START[0]+(_NX-1)*_PITCH[0]
        a, b, c, d = box
        return [cross-c, b, cross-a, d] if mirrored else list(box)

    grid = HeightGrid(_GRID, "Public asymmetric protected-window height grid", _NX, _NY,
                      tuple(a + b for a, b in zip(_START, anchor, strict=True)), _PITCH,
                      pack(f"<{len(values)}f", *values), z_basis=DESIGN_Z if known else SOURCE_Z,
                      z_datum_mm=-172.375 if known else None)
    spec = {"units": "mm", "bounds_work_mm": transformed(_OUTER),
            "tool": {"tool_id": "declared-flat", "kind": "flat_end", "diameter_mm": float(2*_R)},
            "frame": {"frame_id": "explicit-height-frame", "origin_drawing_xy_mm": list(anchor),
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top",
                      "design_height_at_stock_top_mm": _TOP},
            "stock_thickness_mm": 10.5, "stepover_mm": .96875, "max_span_mm": 2.375, "safety_z_mm": _SAFETY}
    return grid, spec, transformed(_INNER), values


def process(setup):
    return {"setup": setup, "connection": "virtual_safe_plane", "stages": [
        dict(stage_id="r", kind="rough", enabled=True, max_stepdown_mm=1.875, allowance_mm=.4375),
        dict(stage_id="f", kind="finish", enabled=True, max_stepdown_mm=.625)]}


def sf(x, y, values):
    sx, sy = map(F, _START)
    dx, dy = map(F, _PITCH)
    col, row = (x-sx)/dx, (y-sy)/dy
    i, j = min(floor(col), _NX-2), min(floor(row), _NY-2)
    tx, ty = col-i, row-j
    a, b, c, d = [F(values[y*_NX+x]) for x, y in ((i,j),(i+1,j),(i,j+1),(i+1,j+1))]
    # Different algebraic expression from the solver's nested interpolation.
    return a + tx*(b-a) + ty*(c-a) + tx*ty*(a-b-c+d) - F(_TOP)


def envelope(x0, y0, x1, y1, values):
    split_x = [F(_START[0]) + i*F(_PITCH[0]) for i in range(_NX)]
    split_y = [F(_START[1]) + j*F(_PITCH[1]) for j in range(_NY)]
    vals = [sf(x, y, values) for x in (x0, x1, *(v for v in split_x if x0 < v < x1))
            for y in (y0, y1, *(v for v in split_y if y0 < v < y1))]
    return min(vals), max(vals)


def xy(row):
    return row["motion"], row["start_mm"][:2], row["end_mm"][:2], row["row_index"], row["span_index"]


class RectangularKeepoutTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "不改变.txt").write_bytes(b"public offline state")
        self.server = make_server(self.workspace)

    def state(self, c):
        d = c.document
        return (c.get_document(), d.selection, d.selection_epoch, d.drawing, tuple(d._history),
                {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def tool(self, c, name, args, *, error=False):
        def dispatch(workspace, tool, payload):
            raw = json.dumps({"tool": tool, "arguments": payload}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=c), raw)

        async def go():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as expected:
                result = await self.server.call_tool(name, args)
                expected.assert_called_once()
                return result.structured_content["error" if error else "result"]

        return asyncio.run(go())

    def args(self, c, spec, keepout):
        return dict(grid_id=_GRID, spec=spec, keepout_work_mm=keepout, **c.guard())

    def refuse(self, c, name, args, code, *, also_mcp=False):
        before = self.state(c)
        with self.assertRaises(WorkbenchError) as caught:
            getattr(c, name)(**args)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        if also_mcp:
            self.assertEqual(self.tool(c, name, args, error=True)["code"], code)
        self.assertEqual(self.state(c), before)

    def pages(self, c, name, args, *, via_mcp=True):
        limit = 73 if name == _S19 else 99
        page = first = getattr(c, name)(**args, limit=limit)
        if via_mcp:
            self.assertEqual(self.tool(c, name, args | {"limit": limit}), page)
        seen = list(page["steps"])
        while page["next_offset"] is not None:
            query = args | dict(offset=page["next_offset"], plan_hash=first["plan_hash"], limit=limit)
            page = getattr(c, name)(**query)
            self.assertEqual(page["boundary_id"], first["boundary_id"])
            self.assertEqual(page["plan_hash"], first["plan_hash"])
            if via_mcp:
                self.assertEqual(self.tool(c, name, query), page)
            seen.extend(page["steps"])
        self.assertEqual([row["index"] for row in seen], list(range(first["step_count"])))
        return first, seen

    def independent_sweeps(self, first, rows, spec, keepout, values):
        ox, oy = map(F, spec["frame"]["origin_drawing_xy_mm"])
        outer = tuple(map(F, spec["bounds_work_mm"]))
        inner = tuple(map(F, keepout))
        work = lambda value, origin: value
        exact_draw = lambda value, origin: value+origin
        draw = lambda value, origin: F(float(value+origin))
        roundtrip = lambda value, origin: F(float(float(value+origin)-float(origin)))
        modes = (work, exact_draw, draw, roundtrip)
        domains = [[tuple(convert(v, o) for v, o in zip(box, (ox, oy, ox, oy), strict=True))
                    for box in (outer, inner)] for convert in modes]
        crossed_at_safe_z = peak = nonflat = False
        y_by_row = {}
        for a, b in pairwise(rows):
            self.assertEqual(a["end_mm"], b["start_mm"])
        for row in rows:
            a, b = (tuple(map(F, row[key])) for key in ("start_mm", "end_mm"))
            if row["motion"] != "cut":
                self.assertIsNone(row["surface_z_bounds_mm"])
                self.assertIsNone(row["residual_upper_mm"])
                if row["motion"] == "connect":
                    self.assertEqual(a[2], F(_SAFETY))
                    self.assertEqual(b[2], F(_SAFETY))
                    crossed_at_safe_z |= inner[1] < a[1] == b[1] < inner[3] and (
                        min(a[0], b[0]) < inner[0] < inner[2] < max(a[0], b[0]))
                else:
                    self.assertEqual(a[:2], b[:2])
                    self.assertEqual(a[2] if row["motion"] == "approach" else b[2], F(_SAFETY))
                continue
            self.assertEqual(a[1], b[1])
            y_by_row[row["row_index"]] = a[1]
            self.assertLessEqual(abs(a[0]-b[0]), F(spec["max_span_mm"]))
            nonflat |= a[2] != b[2]
            for mode, (rim, protected) in zip(modes, domains, strict=True):
                py = mode(a[1], oy)
                left, right = sorted(mode(v, ox) for v in (a[0], b[0]))
                self.assertLessEqual(right-left, F(spec["max_span_mm"]))
                # Independent Euclidean distance from a finite horizontal
                # segment to a filled rectangle, not endpoint membership.
                dx = max(F(0), protected[0]-right, left-protected[2])
                dy = max(F(0), protected[1]-py, py-protected[3])
                self.assertGreater(dx*dx+dy*dy, _R**2)
                self.assertGreater(min(left-rim[0], rim[2]-right, py-rim[1], rim[3]-py), _R)
                sx, sy = (ox, oy) if mode in (exact_draw, draw) else (F(0), F(0))
                lo, hi = envelope(left-sx-_R, py-sy-_R, right-sx+_R, py-sy+_R, values)
                peak |= hi == F(-7, 4)
                self.assertLessEqual(F(row["surface_z_bounds_mm"][0]), lo)
                self.assertGreaterEqual(F(row["surface_z_bounds_mm"][1]), hi)
                self.assertGreaterEqual(min(a[2],b[2]), hi)
                self.assertGreaterEqual(F(row["residual_upper_mm"]), max(a[2],b[2])-lo)
                self.assertGreaterEqual(min(a[2],b[2]), -F(spec["stock_thickness_mm"]))
        ys = sorted(set(y_by_row.values()))
        self.assertTrue(all(0 < next_y-y <= F(spec["stepover_mm"]) for y, next_y in pairwise(ys)))
        self.assertTrue(crossed_at_safe_z and nonflat and peak)
        witnesses = first["keepout_witness_action_indices"]
        self.assertEqual(set(witnesses), {"left", "right", "below", "above"})
        a, b, c, d = [rows[witnesses[side]] for side in ("left", "right", "below", "above")]
        self.assertTrue(all(step["motion"] == "cut" for step in (a,b,c,d)))
        self.assertNotEqual(a["row_index"], b["row_index"])
        self.assertEqual(a["start_mm"][1], b["start_mm"][1])
        self.assertLess(max(a["start_mm"][0], a["end_mm"][0]), inner[0])
        self.assertGreater(min(b["start_mm"][0], b["end_mm"][0]), inner[2])
        self.assertLess(c["start_mm"][1], inner[1])
        self.assertGreater(d["start_mm"][1], inner[3])

    def test_registered_near_far_mirrored_exact_finite_sweeps_and_real_hidden_peak(self):
        for anchor, mirrored in (((0.,0.),False), ((619_752.375,-742_645.125),True)):
            with self.subTest(anchor=anchor):
                grid, spec, keepout, values = fixture(anchor, mirrored=mirrored)
                c = installed(grid)
                before = self.state(c)
                first, rows = self.pages(c, _S19, self.args(c, spec, keepout))
                self.assertEqual(first["scope"], relief_finishing.KEEP_OUT_SCOPE)
                self.assertTrue(first["boundary_id"].startswith("rect-keepout:"))
                self.assertEqual(first["parameters"]["keepout_work_mm"], keepout)
                self.assertFalse(first["residual"]["coverage_verified"] or first["physical_verified"]
                                 or first["machine_ready"] or first["writes_files"])
                self.independent_sweeps(first, rows, spec, keepout, values)
                # A high grid sample fully inside the protected region cannot
                # influence this outside sweep. It still exists in the data and digest.
                quiet, _, _, _ = fixture(anchor, mirrored=mirrored, inside_high=False)
                other = installed(quiet)
                quiet_first, quiet_rows = self.pages(other, _S19, self.args(other, spec, keepout), via_mcp=False)
                self.assertEqual(first["boundary_id"], quiet_first["boundary_id"])
                self.assertNotEqual(first["plan_hash"], quiet_first["plan_hash"])
                current = c._relief_finishing_keepout_snapshot(_GRID, spec, keepout, **c.guard())
                other_content = relief_finishing.plan_identity(
                    current.document_id, current.revision, quiet, current.scope, current.boundary_id,
                    current.parameters, current.steps, keepout_witnesses=current.keepout_witnesses)
                self.assertNotEqual(current.plan_hash, other_content)
                self.assertEqual(rows, quiet_rows)
                self.assertEqual(self.state(c), before)

    def test_real_both_stages_use_same_source_order_3d_sweeps_and_declared_depth(self):
        for anchor, mirrored in (((0.,0.),False), ((-607_652.125,712_625.375),True)):
            with self.subTest(anchor=anchor):
                grid, setup, keepout, _ = fixture(anchor, mirrored=mirrored)
                c = installed(grid)
                before = self.state(c)
                start, source = self.pages(c, _S19, self.args(c, setup, keepout), via_mcp=False)
                report, actions = self.pages(c, _S20, self.args(c, process(setup), keepout), via_mcp=mirrored)
                self.assertEqual(report["scope"], relief_process.KEEP_OUT_SCOPE)
                self.assertEqual(report["source_scope"], start["scope"])
                self.assertEqual(report["source_plan_hash"], start["plan_hash"])
                self.assertEqual(report["boundary_id"], start["boundary_id"])
                self.assertEqual(report["source_keepout_witness_action_indices"], start["keepout_witness_action_indices"])
                self.assertFalse(report["coverage_verified"] or report["physical_verified"]
                                 or report["machine_ready"] or report["writes_files"])
                prev = {}
                self.assertEqual([stage["kind"] for stage in report["stages"]], ["rough", "finish"])
                self.assertGreater(report["stages"][0]["layer_count"], 1)
                for stage in report["stages"]:
                    for layer in stage["layers"]:
                        offset, count = layer["first_step_index"], layer["step_count"]
                        actual = actions[offset:offset+count]
                        if count > len(source):
                            transfer, *actual = actual
                            self.assertEqual(transfer["motion"], "connect")
                            self.assertEqual(transfer["start_mm"][2], _SAFETY)
                            self.assertEqual(transfer["end_mm"][2], _SAFETY)
                        self.assertEqual(list(map(xy, actual)), list(map(xy, source)))
                        now = {}
                        for step, geometry in zip(actual, source, strict=True):
                            a, b = (tuple(step[key]) for key in ("start_mm", "end_mm"))
                            motion = step["motion"]
                            if motion in ("cut", "approach"):
                                u, v = (b, b) if motion == "approach" else (a,b)
                                before_z = [prev.get(point[:2], 0.) for point in (u,v)]
                                self.assertEqual(step["previous_nominal_z_mm"], before_z)
                                drop = max(F(old)-F(point[2]) for old, point in zip(before_z, (u,v), strict=True))
                                self.assertLessEqual(drop, F(step["nominal_engaged_drop_upper_mm"]))
                                self.assertLessEqual(step["nominal_engaged_drop_upper_mm"], stage["max_stepdown_mm"])
                                if motion == "cut":
                                    now.update((point[:2], point[2]) for point in (u,v))
                                    self.assertEqual(step["surface_z_bounds_mm"], geometry["surface_z_bounds_mm"])
                                    for key in ("start_mm", "end_mm"):
                                        if stage["kind"] == "finish":
                                            self.assertEqual(step[key], geometry[key])
                                        else:
                                            self.assertGreaterEqual(F(step[key][2]), F(geometry[key][2])+F(.4375))
                            else:
                                self.assertIsNone(step["previous_nominal_z_mm"])
                                self.assertIsNone(step["nominal_engaged_drop_upper_mm"])
                        prev = now
                self.assertEqual(self.state(c), before)

    def test_strict_topology_precision_explicit_arguments_stale_scopes_and_storage_block(self):
        grid, spec, keepout, _ = fixture(inside_high=False)
        c = installed(grid)
        normal = self.args(c, spec, keepout)
        old_setup = {k: v for k,v in normal.items() if k != "keepout_work_mm"}
        rectangle = c.preview_relief_finishing(**old_setup)
        corner = [9.875,7.75,*_OUTER[2:]]
        l_trial = c.preview_relief_finishing_l_boundary(**old_setup, corner_cutout_work_mm=corner)
        first = self.tool(c, _S19, normal | {"limit": 2})
        for initial in (rectangle,l_trial):
            self.refuse(c, _S19, normal | {"offset": 2, "plan_hash": initial["plan_hash"]}, "PREVIEW_MISMATCH")
        self.refuse(c, _S19, normal | {"offset": 2}, "PREVIEW_MISMATCH")
        self.refuse(c, _S19, normal | {"offset": 2, "keepout_work_mm": [4.,2.25,9.875,7.75],
                                     "plan_hash": first["plan_hash"]}, "PREVIEW_MISMATCH", also_mcp=True)
        self.refuse(c, _S19, normal | {"keepout_work_mm": [-1.75,2.25,9.875,7.75]},
                    "INVALID_RELIEF_RECTANGULAR_KEEPOUT", also_mcp=True)
        self.refuse(c, _S19, normal | {"keepout_work_mm": [3.625,2.25,3.625,7.75]},
                    "INVALID_RELIEF_RECTANGULAR_KEEPOUT")
        self.refuse(c, _S19, normal | {"keepout_work_mm": [-.125,2.25,9.875,7.75]},
                    "RELIEF_TOOL_CLEARANCE")
        self.refuse(c, _S19, normal | {"keepout_work_mm": [nextafter(-.125,inf),2.25,9.875,7.75]},
                    "RELIEF_TOOL_CLEARANCE")
        self.refuse(c, _S19, normal | {"spec": spec | {"max_span_mm": .00001}}, "TOOLPATH_LIMIT")
        with self.assertRaises(ToolError):
            self.tool(c, _S19, normal | {"keepout_work_mm": [False,3.,4.,7.]})
        with self.assertRaises(ToolError):
            self.tool(c, _S20, self.args(c, process(spec), keepout) | {"output_path": "unavailable.eng"})
        far, far_spec, _, _ = fixture((665_652.625,-537_401.375))
        distant = installed(far)
        self.refuse(distant, _S19, self.args(distant, far_spec, [1.,2.,nextafter(1.,inf),5.]),
                    "RELIEF_FINISHING_PRECISION")
        proc = process(spec)
        current = self.tool(c, _S20, self.args(c, proc, keepout))
        self.refuse(c, "cam_commit_relief_process", old_setup | {"spec": proc, "plan_hash": current["plan_hash"],
                    "request_id": "cannot-store-new-scope"}, "PREVIEW_MISMATCH")
        self.assertEqual(c.preview_relief_finishing(**old_setup), rectangle)
        self.assertEqual(c.preview_relief_finishing_l_boundary(**old_setup, corner_cutout_work_mm=corner), l_trial)
        c.create_line([0.,0.],[1.,2.],**c.guard())
        self.refuse(c, _S19, normal | {"offset": 2, "plan_hash": first["plan_hash"]}, "STALE_DOCUMENT")

    def test_unsafe_last_area_late_stage_and_wrong_or_resigned_source_stop_first_page(self):
        material, spec, inner, _ = fixture(late_bad=True)
        bad = installed(material)
        self.refuse(bad, _S19, self.args(bad, spec, inner) | {"limit": 1}, "RELIEF_FINISHING_Z_RANGE", also_mcp=True)
        self.refuse(bad, _S20, self.args(bad, process(spec), inner) | {"limit": 1}, "RELIEF_FINISHING_Z_RANGE")
        unknown, no_frame, inner, _ = fixture(known=False)
        unsolved = installed(unknown)
        self.refuse(unsolved, _S19, self.args(unsolved, no_frame, inner), "RELIEF_DESIGN_DATUM_REQUIRED")
        material, spec, inner, _ = fixture()
        c = installed(material)
        proc = process(spec)
        too_small = deepcopy(proc)
        too_small["stages"][1]["max_stepdown_mm"] = .125
        self.refuse(c, _S20, self.args(c, too_small, inner) | {"limit": 1}, "RELIEF_PROCESS_STEPDOWN", also_mcp=True)
        no_rough = deepcopy(proc)
        no_rough["stages"][0]["enabled"] = False
        self.refuse(c, _S20, self.args(c, no_rough, inner) | {"limit": 1}, "RELIEF_PROCESS_STEPDOWN")
        no_rough["stages"][1]["max_stepdown_mm"] = 10.
        only_finish = self.tool(c, _S20, self.args(c, no_rough, inner))
        self.assertEqual([stage["layer_count"] for stage in only_finish["stages"]], [0, 1])
        self.assertEqual({row["stage_kind"] for row in only_finish["steps"]}, {"finish"})
        actual = c._relief_finishing_keepout_snapshot(_GRID, spec, inner, **c.guard())
        with patch.object(c, "_relief_finishing_keepout_snapshot", return_value=replace(actual, scope=relief_finishing.L_SCOPE)):
            self.refuse(c, _S20, self.args(c, proc, inner) | {"limit": 1}, "PREVIEW_MISMATCH")
        # A plausible new digest cannot make a later virtual transfer into a cut across the keep-out.
        mask_crossings = [i for i,s in enumerate(actual.steps) if s.motion == "connect"
                          and inner[1] < s.start_mm[1] == s.end_mm[1] < inner[3]
                          and min(s.start_mm[0],s.end_mm[0]) < inner[0] < inner[2] < max(s.start_mm[0],s.end_mm[0])]
        i = mask_crossings[-1]
        forged = replace(actual, steps=actual.steps[:i]+(replace(actual.steps[i],motion="cut"),)+actual.steps[i+1:])
        forged = replace(forged, plan_hash=relief_finishing.plan_identity(
            c.document.id, c.document.revision, material, forged.scope, forged.boundary_id, forged.parameters, forged.steps,
            keepout_witnesses=forged.keepout_witnesses))
        with patch.object(c, "_relief_finishing_keepout_snapshot", return_value=forged):
            self.refuse(c, _S20, self.args(c, proc, inner) | {"limit": 1}, "PREVIEW_MISMATCH")
        with patch.object(relief_keepout, "generate", return_value=(forged.steps, forged.keepout_witnesses)):
            self.refuse(c, _S19, self.args(c, spec, inner) | {"limit": 1}, "PREVIEW_MISMATCH")

        # Even a completely well-formed previous path with valid-looking new
        # identity must be swept against the new closed box and not recycled.
        wider = [inner[0]-.75, inner[1], inner[2]+.375, inner[3]]
        changed = actual.parameters | {"keepout_work_mm": wider}
        boundary = relief_finishing.boundary_identity(changed)
        digest = relief_finishing.plan_identity(c.document.id, c.document.revision, material, actual.scope,
                                                boundary, changed, actual.steps,
                                                keepout_witnesses=actual.keepout_witnesses)
        rebound = replace(actual, parameters_json=json.dumps(changed), boundary_id=boundary, plan_hash=digest)
        with patch.object(c, "_relief_finishing_keepout_snapshot", return_value=rebound):
            self.refuse(c, _S20, self.args(c, proc, wider) | {"limit": 1}, "RELIEF_FINISHING_BOUNDS")


if __name__ == "__main__":
    unittest.main()
