"""Synthetic S20 previews and independent continuous swept-footprint/depth checks."""

import asyncio
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction as F
from math import inf, nextafter
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
from test_s19_relief_finishing import installed

GRID_ID = "synthetic-process"
_WH = (6, 5)
_ORIGIN = (-2, 4)
_PITCH = (2.5, 1.5)
_PEAK_INDEX = 1 * _WH[0] + 3
_HEIGHTS = tuple(8.5 if i == _PEAK_INDEX else 2.75 + .25 * (i % _WH[0]) + .125 * (i // _WH[0])
                 for i in range(_WH[0] * _WH[1]))


def grid_at(shift=(0., 0.), heights=_HEIGHTS, known=True):
    return HeightGrid(GRID_ID, "Synthetic diagonal relief with an interior peak",
                      *_WH, tuple(x + d for x, d in zip(_ORIGIN, shift, strict=True)), _PITCH,
                      pack(f"<{len(heights)}f", *heights),
                      z_basis=DESIGN_Z if known else SOURCE_Z, z_datum_mm=-123 if known else None)


def specification(shift=(0., 0.)):
    return {"setup": {"units": "mm", "bounds_work_mm": [-2.5, -1.75, 9.5, 3.75],
                      "frame": {"frame_id": "panel-origin", "origin_drawing_xy_mm": [.75 + shift[0], 6 + shift[1]],
                                "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top",
                                "design_height_at_stock_top_mm": 10},
                      "tool": {"tool_id": "fixed-flat", "kind": "flat_end", "diameter_mm": 1.25},
                      "stock_thickness_mm": 9, "stepover_mm": .875, "max_span_mm": 1.75, "safety_z_mm": 2.75},
            "connection": "virtual_safe_plane",
            "stages": [{"stage_id": "upper-roughing", "kind": "rough", "enabled": True,
                        "max_stepdown_mm": .875, "allowance_mm": .4375},
                       {"stage_id": "final-surface", "kind": "finish", "enabled": True, "max_stepdown_mm": .5}]}


def report(c, spec, first_limit=100):
    kwargs = dict(grid_id=GRID_ID, spec=spec, **c.guard(), limit=first_limit)
    first = c.preview_relief_process(**kwargs)
    result = list(first["steps"])
    page = first
    while page["next_offset"] is not None:
        page = c.preview_relief_process(**(kwargs | {"limit": 100}), offset=page["next_offset"],
                                        plan_hash=first["plan_hash"])
        result.extend(page["steps"])
    return first | {"steps": result}


def reference_extrema(row, params, grid, values):
    """Independent bilinear interpolation and clipping in exact drawing coordinates."""
    a, b = row["start_mm"], row["end_mm"]
    ox, oy = params["frame"]["origin_drawing_xy_mm"]
    datum = F(params["frame"]["design_height_at_stock_top_mm"])
    radius = F(params["tool"]["diameter_mm"]) / 2
    # Four stored/roundtrip coordinates per axis (returned Qt drawing plus
    # exact mathematical work→drawing transform); no S19 generator utilities.
    xs = [F(k) + F(ox) for k in (a[0], b[0])] + [F(k + ox) for k in (a[0], b[0])]
    ys = [F(k) + F(oy) for k in (a[1], b[1])] + [F(k + oy) for k in (a[1], b[1])]
    xmin, xmax, ymin, ymax = min(xs) - radius, max(xs) + radius, min(ys) - radius, max(ys) + radius
    left, bottom, right, top = map(F, params["bounds_work_mm"])
    assert left <= xmin - F(ox) < xmax - F(ox) <= right
    assert bottom <= ymin - F(oy) < ymax - F(oy) <= top
    sx, sy = map(F, grid.origin_xy_mm)
    dx, dy = map(F, grid.pitch_xy_mm)
    points = []
    for i in range(grid.nx - 1):
        x0 = sx + i * dx
        ax, bx = max(xmin, x0), min(xmax, x0 + dx)
        if ax > bx:
            continue
        for j in range(grid.ny - 1):
            y0 = sy + j * dy
            ay, by = max(ymin, y0), min(ymax, y0 + dy)
            if ay > by:
                continue
            iz = grid.nx * j + i
            for wx in ((ax - x0) / dx, (bx - x0) / dx):
                for wy in ((ay - y0) / dy, (by - y0) / dy):
                    bottom_z = F(values[iz]) + wx * (F(values[iz + 1]) - F(values[iz]))
                    top_z = F(values[iz + grid.nx]) + wx * (F(values[iz + grid.nx + 1]) - F(values[iz + grid.nx]))
                    points.append(bottom_z + wy * (top_z - bottom_z) - datum)
    return min(points), max(points)


class S20ReliefProcessTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def reject(self, commands, spec, code, **paging):
        before = deepcopy((commands.get_document(), commands.document.drawing, commands.document.selection))
        with self.assertRaises(WorkbenchError) as error:
            commands.preview_relief_process(GRID_ID, spec, **(commands.guard() | paging))
        self.assertEqual(error.exception.code, code)
        self.assertEqual(before, (commands.get_document(), commands.document.drawing, commands.document.selection))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_continuous_envelopes_entry_stepdowns_and_safe_transfers_in_two_frames(self):
        fields = []
        for shift in ((0., 0.), (671200.125, -582010.75)):
            with self.subTest(shift=shift):
                grid, spec = grid_at(shift), specification(shift)
                c = installed(grid)
                before = deepcopy((c.get_document(), c.document.drawing, c.document.selection))
                result = report(c, spec)
                self.assertEqual(result["scope"], "offline_relief_rough_finish_preview")
                self.assertEqual(result["connection"], "virtual_safe_plane")
                self.assertEqual(result["stepdown_basis"], "prior_identical_nominal_sweep_or_stock_top")
                self.assertFalse(result["physical_verified"])
                self.assertEqual(result["grid_id"], grid.id)
                self.assertTrue(result["boundary_id"].startswith("rect:"))
                steps = result["steps"]
                self.assertEqual(len(steps), result["step_count"])
                self.assertEqual([s["index"] for s in steps], list(range(len(steps))))
                self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(steps, steps[1:])))
                self.assertEqual([s["stage_id"] for s in result["stages"]],
                                 [s["stage_id"] for s in spec["stages"]])
                self.assertGreater(result["stages"][0]["layer_count"], 3)
                self.assertEqual(result["stages"][1]["layer_count"], 1)
                safe = spec["setup"]["safety_z_mm"]
                memory = {}
                proof_peaks = set()
                interstage = False
                coordinates_by_layer = []
                cursor = 0
                for stage in result["stages"]:
                    max_drop = F(stage["max_stepdown_mm"])
                    margin = F(stage.get("allowance_mm", 0))
                    for index, layer in enumerate(stage["layers"]):
                        self.assertEqual(layer["layer_index"], index)
                        self.assertEqual(layer["first_step_index"], cursor)
                        local = steps[cursor:cursor + layer["step_count"]]
                        if stage["kind"] == "finish":
                            self.assertEqual(local[0]["motion"], "connect")
                            interstage = local[0]["start_mm"][2] == local[0]["end_mm"][2] == safe
                        reached = {}
                        layer_xy = []
                        for s in local:
                            self.assertEqual((s["stage_id"], s["layer_index"]), (stage["stage_id"], index))
                            self.assertEqual(s["boundary_id"], result["boundary_id"])
                            a, b = s["start_mm"], s["end_mm"]
                            axy, bxy = tuple(a[:2]), tuple(b[:2])
                            if s["motion"] in ("connect", "retract"):
                                self.assertIsNone(s["previous_nominal_z_mm"])
                                self.assertIsNone(s["nominal_engaged_drop_upper_mm"])
                                self.assertEqual(b[2], safe)
                                if s["motion"] == "connect":
                                    self.assertEqual(a[2], safe)
                                    self.assertNotEqual(axy, bxy)
                                else:
                                    self.assertEqual(axy, bxy)
                                continue
                            if s["motion"] == "approach":
                                self.assertEqual(axy, bxy)
                                self.assertEqual(a[2], safe)
                                # The air travel from virtual safe Z is not the claimed cutting depth.
                                self.assertGreater(F(a[2]) - F(b[2]), max_drop)
                                old_z = (memory.get(bxy, 0),) * 2
                                drops = (F(old_z[0]) - F(b[2]),) * 2
                            else:
                                self.assertEqual(s["motion"], "cut")
                                self.assertEqual(a[1], b[1])
                                layer_xy.append((axy, bxy, s["row_index"], s["span_index"]))
                                low, high = reference_extrema(s, spec["setup"], grid, _HEIGHTS)
                                self.assertLessEqual(F(s["surface_z_bounds_mm"][0]), low)
                                self.assertGreaterEqual(F(s["surface_z_bounds_mm"][1]), high)
                                for endpoint in (a, b):
                                    z = F(endpoint[2])
                                    self.assertGreaterEqual(z, high + margin)
                                    self.assertLessEqual(z, 0)
                                if high == F(-1.5):
                                    proof_peaks.add(stage["kind"])
                                self.assertGreaterEqual(F(s["residual_upper_mm"]), max(F(a[2]), F(b[2])) - low)
                                old_z = memory.get(axy, 0), memory.get(bxy, 0)
                                drops = F(old_z[0]) - F(a[2]), F(old_z[1]) - F(b[2])
                                for xy, z in ((axy, a[2]), (bxy, b[2])):
                                    if xy in reached:
                                        self.assertEqual(reached[xy], z)
                                    reached[xy] = z
                            self.assertEqual(s["previous_nominal_z_mm"], list(old_z))
                            self.assertGreaterEqual(min(drops), 0)
                            self.assertLessEqual(max(drops), F(s["nominal_engaged_drop_upper_mm"]))
                            self.assertLessEqual(F(s["nominal_engaged_drop_upper_mm"]), max_drop)
                        cursor += layer["step_count"]
                        memory = reached
                        coordinates_by_layer.append(layer_xy)
                self.assertEqual(cursor, len(steps))
                self.assertTrue(interstage)
                self.assertEqual(proof_peaks, {"rough", "finish"})
                self.assertTrue(all(x == coordinates_by_layer[0] for x in coordinates_by_layer[1:]))
                self.assertEqual(before, (c.get_document(), c.document.drawing, c.document.selection))
                fields.append((len(steps), coordinates_by_layer[0]))
        self.assertEqual(fields[0], fields[1])

    def test_explicit_enable_and_finish_only_gets_no_credit_for_disabled_rough(self):
        c, spec = installed(grid_at()), specification()
        rough, finish = spec["stages"]
        rough_only = report(c, spec | {"stages": [rough, finish | {"enabled": False}]})
        self.assertTrue(all(row["stage_kind"] == "rough" for row in rough_only["steps"]))
        self.assertEqual(rough_only["stages"][1]["layers"], [])
        solo = report(c, spec | {"stages": [rough]})
        self.assertEqual(solo["steps"], rough_only["steps"])
        self.assertNotEqual(solo["plan_hash"], rough_only["plan_hash"])
        self.reject(c, spec | {"stages": [rough | {"enabled": False}, finish]}, "RELIEF_PROCESS_STEPDOWN", limit=1)
        self.reject(c, spec | {"stages": [finish]}, "RELIEF_PROCESS_STEPDOWN")
        shallow = spec | {"stages": [finish | {"max_stepdown_mm": 9}]}
        freed = report(c, shallow)
        finish_source = c._relief_finishing_snapshot(GRID_ID, shallow["setup"], **c.guard())
        self.assertEqual([s["motion"] for s in freed["steps"]], [s.motion for s in finish_source.steps])
        for actual, source in zip(freed["steps"], finish_source.steps, strict=True):
            self.assertEqual(actual["start_mm"], list(source.start_mm))
            self.assertEqual(actual["end_mm"], list(source.end_mm))
            if actual["motion"] in ("cut", "approach"):
                self.assertEqual(actual["previous_nominal_z_mm"], [0., 0.])
        late = spec | {"stages": [rough, finish | {"max_stepdown_mm": .4}]}
        self.reject(c, late, "RELIEF_PROCESS_STEPDOWN", limit=1)

    def test_allowance_critical_and_actual_binary64_layer_limit(self):
        c, spec = installed(grid_at()), specification()
        rough, finish = spec["stages"]
        exact = report(c, spec | {"stages": [rough | {"allowance_mm": 1.5, "max_stepdown_mm": .93}]})
        self.assertTrue(any(s["motion"] == "cut" and s["surface_z_bounds_mm"][1] == -1.5
                            and max(s["start_mm"][2], s["end_mm"][2]) == 0 for s in exact["steps"]))
        over = spec | {"stages": [rough | {"allowance_mm": nextafter(1.5, inf)}]}
        self.reject(c, over, "RELIEF_PROCESS_ALLOWANCE", limit=1)
        limits = [F(row["floor_z_mm"]) for row in exact["stages"][0]["layers"]]
        self.assertTrue(all(0 < a - b <= F(.93) for a, b in zip([F(0), *limits], limits)))
        constant = installed(grid_at(heights=(6.25,) * len(_HEIGHTS)))
        instant = pack("<f", 6.25)
        self.assertEqual(constant.document.drawing.height_grids[0].elevations, instant * len(_HEIGHTS))
        binary = spec | {"stages": [rough | {"allowance_mm": .5}, finish | {"max_stepdown_mm": .5}]}
        result = report(constant, binary)
        final = next(s for s in result["steps"] if s["stage_kind"] == "finish" and s["motion"] == "approach")
        self.assertEqual(final["previous_nominal_z_mm"], [-3.25, -3.25])
        self.assertEqual(final["nominal_engaged_drop_upper_mm"], .5)
        broken = binary | {"stages": [binary["stages"][0], finish | {"max_stepdown_mm": nextafter(.5, 0)}]}
        self.reject(constant, broken, "RELIEF_PROCESS_STEPDOWN", limit=1)
        self.reject(constant, binary | {"stages": [rough | {"allowance_mm": 3.75}]}, "RELIEF_PROCESS_EMPTY_STAGE")

    def test_fail_closed_schema_bounds_and_total_budget(self):
        c, spec = installed(grid_at()), specification()
        rough, finish = spec["stages"]
        invalid = [
            {"connection": "through_stock"}, {"stages": []}, {"stages": [finish, rough]}, {"stages": [rough, rough]},
            {"stages": [rough, finish | {"stage_id": rough["stage_id"]}]},
            {"stages": [rough | {"enabled": 1}]}, {"stages": [rough | {"enabled": False}]},
            {"stages": [rough | {"allowance_mm": 0}]}, {"stages": [rough | {"max_stepdown_mm": inf}]},
            {"stages": [finish | {"enabled": False, "max_stepdown_mm": 0}, rough]},
            {"stages": [rough | {"tool": {"diameter_mm": .5}}]}
        ]
        for delta in invalid:
            with self.subTest(delta=delta):
                self.reject(c, spec | delta, "INVALID_RELIEF_PROCESS_SETUP")
        setup = spec["setup"]
        self.reject(c, spec | {"setup": setup | {"bounds_work_mm": [-3, -2, 10, 4]}}, "RELIEF_FINISHING_BOUNDS")
        self.reject(c, spec | {"setup": setup | {"safety_z_mm": 0}}, "INVALID_RELIEF_FINISHING_SETUP")
        self.reject(c, spec | {"setup": setup | {"tool": setup["tool"] | {"diameter_mm": 20}}}, "RELIEF_TOOL_CLEARANCE")
        self.reject(installed(grid_at(known=False)), spec, "RELIEF_DESIGN_DATUM_REQUIRED")
        for cap, value in (("MAX_LAYERS", 2), ("MAX_STEPS", 70)):
            with patch(f"engraving.relief_process.{cap}", value):
                self.reject(c, spec, "RELIEF_PROCESS_LIMIT", limit=1)

    def test_mcp_pages_provenance_stale_and_no_mutation(self):
        c, spec = installed(grid_at()), specification()
        before = deepcopy((c.get_document(), c.document.drawing, c.document.selection))
        guard = c.guard()
        snapshot = c._relief_process_snapshot(GRID_ID, spec, **guard)
        with self.assertRaises(FrozenInstanceError):
            snapshot.plan_hash = "changed"
        first = snapshot.page(0, 40)
        first["stages"][0]["layers"].clear()
        self.assertGreater(len(snapshot.page(0, 40)["stages"][0]["layers"]), 0)
        self.reject(c, spec, "PREVIEW_MISMATCH", offset=1)
        self.reject(c, spec, "INVALID_ARGUMENT", offset=True)
        self.reject(c, spec, "INVALID_ARGUMENT", offset=len(snapshot.steps) + 1, plan_hash=snapshot.plan_hash)
        terminal = c.preview_relief_process(GRID_ID, spec, **guard, offset=len(snapshot.steps),
                                            plan_hash=snapshot.plan_hash)
        self.assertEqual((terminal["steps"], terminal["next_offset"]), ([], None))
        for changed in (
            spec | {"setup": spec["setup"] | {"safety_z_mm": 3}},
            spec | {"setup": spec["setup"] | {"bounds_work_mm": [-2.25, -1.75, 9.5, 3.75]}},
            spec | {"stages": [spec["stages"][0] | {"stage_id": "alternate-rough"}, spec["stages"][1]]},
            spec | {"stages": [spec["stages"][0], spec["stages"][1] | {"enabled": False}]},
        ):
            self.reject(c, changed, "PREVIEW_MISMATCH", offset=1, plan_hash=snapshot.plan_hash)

        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        def request(ws, tool, args):
            msg = json.dumps({"tool": tool, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws), msg)

        async def registered():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                app = make_server(self.root)
                args = dict(grid_id=GRID_ID, spec=spec, **guard, limit=33)
                first = await app.call_tool("preview_relief_process", args)
                result = first.structured_content["result"]
                self.assertEqual(result, snapshot.page(0, 33))
                second = await app.call_tool("preview_relief_process",
                                             args | {"offset": result["next_offset"], "plan_hash": result["plan_hash"]})
                self.assertEqual(second.structured_content["result"], snapshot.page(33, 33))
        asyncio.run(registered())
        self.assertEqual(before, (c.get_document(), c.document.drawing, c.document.selection))
        c.document.edit(replace(c.document.drawing, height_grids=(grid_at(heights=(*_HEIGHTS[:-1], 3.5)),)))
        self.reject(c, spec, "STALE_DOCUMENT", **guard, offset=1, plan_hash=snapshot.plan_hash)
        self.reject(c, spec, "PREVIEW_MISMATCH", offset=1, plan_hash=snapshot.plan_hash)
