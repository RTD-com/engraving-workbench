"""Synthetic S19 geometry, independent bilinear checks and read-only entry tests."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from math import floor, inf
from pathlib import Path
from struct import pack, unpack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid

_GRID_ID = "synthetic-relief"
_SIZE = 5, 4
_PITCH = 3, 2
_ORIGIN = -4, 7
_HEIGHTS = (4, 4.25, 5, 5.5, 6,
            4.25, 4.5, 10.75, 5.75, 6.5,
            4.5, 5, 5.5, 6.25, 6.75,
            4.75, 5.5, 6.25, 6.5, 7)


def sample_grid(*, shift=(0, 0), heights=_HEIGHTS, datum=-37, known=True, size=_SIZE):
    return HeightGrid(_GRID_ID, "Synthetic non-square relief", *size,
                      tuple(v + d for v, d in zip(_ORIGIN, shift)), _PITCH,
                      pack(f"<{len(heights)}f", *heights),
                      z_basis=DESIGN_Z if known else SOURCE_Z, z_datum_mm=datum if known else None)


def settings(*, shift=(0, 0)):
    return {"units": "mm", "bounds_work_mm": [-4.5, -.75, 6.5, 4.75],
            "tool": {"tool_id": "flat-synthetic", "kind": "flat_end", "diameter_mm": 1},
            "frame": {"frame_id": "relief-frame", "origin_drawing_xy_mm": [1 + shift[0], 8 + shift[1]],
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top", "design_height_at_stock_top_mm": 12},
            "stock_thickness_mm": 10, "stepover_mm": .85, "max_span_mm": 2, "safety_z_mm": 4}


def installed(grid):
    c = Commands()
    c.document.edit(replace(c.document.drawing, height_grids=(grid,)))
    return c


def _surface_value(zs, x, y):
    """Independent interpolation by two linear lerps in X, then one in Y."""
    col, row = (x + 5) / 3, (y + 1) / 2  # Synthetic grid relative to declared work origin.
    i, j = min(3, floor(col)), min(2, floor(row))
    f, g = col - i, row - j
    ll, lr, ul, ur = zs[j * 5 + i], zs[j * 5 + i + 1], zs[j * 5 + i + 5], zs[j * 5 + i + 6]
    lower, upper = ll + f * (lr - ll), ul + f * (ur - ul)
    return lower + (upper - lower) * g - 12


def _reference_envelope(zs, a, b):
    x_min, x_max = min(a[0], b[0]) - .5, max(a[0], b[0]) + .5
    y_min, y_max = a[1] - .5, a[1] + .5
    xs = [x_min, x_max] + [x for x in (-5, -2, 1, 4, 7) if x_min < x < x_max]
    ys = [y_min, y_max] + [y for y in (-1, 1, 3, 5) if y_min < y < y_max]
    wall = [_surface_value(zs, x, y) for x in xs for y in ys]
    return min(wall), max(wall)


class S19ReliefFinishingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def reject(self, c, code, spec, **paging):
        before = deepcopy(c.get_document())
        with self.assertRaises(WorkbenchError) as error:
            c.preview_relief_finishing(_GRID_ID, spec, **c.guard(), **paging)
        self.assertEqual(error.exception.code, code)
        self.assertEqual(c.get_document(), before)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_whole_continuous_square_bounds_hidden_peak_and_varying_3d_steps(self):
        for shift in ((0, 0), (630_000, -720_000)):
            grid = sample_grid(shift=shift)
            c = installed(grid)
            before = deepcopy(c.get_document())
            result = c.preview_relief_finishing(grid.id, settings(shift=shift), limit=100, **c.guard())
            self.assertEqual(result["scope"], "offline_relief_parallel_finishing_preview")
            self.assertEqual(result["grid_id"], _GRID_ID)
            self.assertTrue(result["boundary_id"].startswith("rect:"))
            self.assertFalse(result["residual"]["coverage_verified"])
            self.assertTrue(any(r["start_mm"][2] != r["end_mm"][2] for r in result["steps"] if r["motion"] == "cut"))
            self.assertEqual([s["index"] for s in result["steps"]], list(range(result["step_count"])))
            self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(result["steps"], result["steps"][1:])))
            self.assertEqual(unpack("<20f", grid.elevations), _HEIGHTS)
            hidden_peak = False
            ys = {}
            for step in result["steps"]:
                self.assertEqual(step["grid_id"], result["grid_id"])
                self.assertEqual(step["boundary_id"], result["boundary_id"])
                self.assertEqual(step["type"], "line")
                a, b = step["start_mm"], step["end_mm"]
                if step["motion"] == "connect":
                    self.assertEqual((a[2], b[2]), (4, 4))
                elif step["motion"] in ("approach", "retract"):
                    self.assertEqual(a[:2], b[:2])
                    self.assertEqual(a[2] if step["motion"] == "approach" else b[2], 4)
                else:
                    self.assertEqual(step["motion"], "cut")
                    self.assertEqual(a[1], b[1])
                    self.assertLessEqual(abs(a[0] - b[0]), 2)
                    self.assertLessEqual(max(a[2], b[2]), 0)
                    self.assertGreaterEqual(min(a[2], b[2]), -10)
                    ys[step["row_index"]] = a[1]
                    (self.assertGreater if step["row_index"] % 2 else self.assertLess)(a[0], b[0])
                    low, high = _reference_envelope(_HEIGHTS, a, b)
                    lower, upper = step["surface_z_bounds_mm"]
                    self.assertLessEqual(lower, low + 2e-8)
                    self.assertGreaterEqual(upper, high - 2e-8)
                    self.assertGreaterEqual(min(a[2], b[2]), high - 2e-8)
                    self.assertGreaterEqual(step["residual_upper_mm"], max(a[2], b[2]) - low - 2e-8)
                    if (min(a[0], b[0]) < 1 < max(a[0], b[0]) and 0 < abs(a[1] - 1) < .5):
                        direct = max(_surface_value(_HEIGHTS, a[0], a[1]), _surface_value(_HEIGHTS, b[0], a[1]))
                        self.assertLess(direct, high - 2)
                        self.assertGreaterEqual(min(a[2], b[2]), -1.25)
                        hidden_peak = True
            self.assertTrue(hidden_peak)
            self.assertTrue(all(0 < b - a <= .85 for a, b in zip(ys.values(), tuple(ys.values())[1:])))
            self.assertEqual(result["residual"]["max_upper_mm"],
                             max(r["residual_upper_mm"] for r in result["steps"] if r["motion"] == "cut"))
            self.assertEqual(before, c.get_document())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_declared_mapping_not_z_datum_and_rejects_unknown_invalid_or_out_of_stock(self):
        spec = settings()
        a, b = (installed(sample_grid(datum=datum)) for datum in (-100, 250))
        first = a.preview_relief_finishing(_GRID_ID, spec, limit=100, **a.guard())
        second = b.preview_relief_finishing(_GRID_ID, spec, limit=100, **b.guard())
        self.assertEqual(first["steps"], second["steps"])
        changed_z = spec | {"frame": spec["frame"] | {"design_height_at_stock_top_mm": 13}}
        shifted = b.preview_relief_finishing(_GRID_ID, changed_z, limit=100, **b.guard())
        for old, new in zip(second["steps"], shifted["steps"], strict=True):
            if old["motion"] == "cut":
                self.assertAlmostEqual(old["start_mm"][2] - new["start_mm"][2], 1)
                self.assertAlmostEqual(old["end_mm"][2] - new["end_mm"][2], 1)
        self.reject(installed(sample_grid(known=False)), "RELIEF_DESIGN_DATUM_REQUIRED", spec)
        self.reject(installed(sample_grid(size=(1, 4), heights=[4] * 4)), "INVALID_RELIEF_GRID", spec)
        self.reject(a, "INVALID_RELIEF_FINISHING_SETUP", spec | {"frame": spec["frame"] | {"xy_axes": "rotated"}})
        self.reject(a, "INVALID_RELIEF_FINISHING_SETUP", spec | {"frame": spec["frame"] | {"z_zero": "machine"}})
        no_vertical_reference = {k: v for k, v in spec["frame"].items() if k != "design_height_at_stock_top_mm"}
        self.reject(a, "INVALID_RELIEF_FINISHING_SETUP", spec | {"frame": no_vertical_reference})
        self.reject(a, "INVALID_RELIEF_FINISHING_SETUP", spec | {"safety_z_mm": inf})
        self.reject(a, "INVALID_RELIEF_FINISHING_SETUP", spec | {"tool": spec["tool"] | {"kind": "ball_end"}})
        self.reject(a, "RELIEF_FINISHING_Z_RANGE", spec | {"stock_thickness_mm": 1})
        self.reject(a, "RELIEF_FINISHING_Z_RANGE", spec | {"frame": spec["frame"] | {"design_height_at_stock_top_mm": 10}})
        with self.assertRaises(WorkbenchError) as error:
            a.preview_relief_finishing("not-a-grid", spec, **a.guard())
        self.assertEqual(error.exception.code, "OBJECT_NOT_FOUND")

    def test_fail_closed_bounds_spacing_quantization_and_atomic_missing_last_span(self):
        spec = settings()
        c = installed(sample_grid())
        self.reject(c, "RELIEF_FINISHING_BOUNDS", spec | {"bounds_work_mm": [-5.000001, -.75, 6.5, 4.75]})
        self.reject(c, "RELIEF_TOOL_CLEARANCE", spec | {"bounds_work_mm": [0, 0, .9, .9]})
        self.reject(c, "INVALID_RELIEF_FINISHING_SETUP", spec | {"stepover_mm": 1.01})
        self.reject(c, "TOOLPATH_LIMIT", spec | {"max_span_mm": .00001})
        self.reject(c, "TOOLPATH_LIMIT", spec | {"stepover_mm": .00001})
        with patch("engraving.relief_finishing._MAX_EVALUATIONS", 8):
            self.reject(c, "TOOLPATH_LIMIT", spec, limit=1)
        # Accurate small work coordinates alone are insufficient: at this
        # distant drawing origin their binary64 overlay spacing exceeds the
        # declared tolerance. No artificial validation error is injected.
        base = 999999.25
        micro = HeightGrid(_GRID_ID, "Synthetic small pitch", 5, 4, (base, base), (6e-8, 6e-8),
                           pack("<20f", *([-1] * 20)), z_basis=DESIGN_Z, z_datum_mm=0)
        diagram = spec | {"bounds_work_mm": [1e-8, 5.304e-8, 1.3e-7, 1.7595e-7],
                          "tool": spec["tool"] | {"diameter_mm": 2e-8},
                          "frame": spec["frame"] | {"origin_drawing_xy_mm": [base, base],
                                                   "design_height_at_stock_top_mm": 0},
                          "stock_thickness_mm": 2, "stepover_mm": 1.047e-8, "max_span_mm": 5e-8}
        self.reject(installed(micro), "RELIEF_FINISHING_PRECISION", diagram)
        # The excessive peak lies on the far upper-right, not in the first scan.
        z = (*_HEIGHTS[:-1], 18)
        self.reject(installed(sample_grid(heights=z)), "RELIEF_FINISHING_Z_RANGE", spec, limit=1)

    def test_pagination_binds_grid_rectangle_settings_and_revision(self):
        spec = settings()
        c = installed(sample_grid())
        original = c.guard()
        p = c.preview_relief_finishing(_GRID_ID, spec, limit=3, **original)
        self.assertEqual(p["next_offset"], 3)
        self.reject(c, "PREVIEW_MISMATCH", spec, offset=3)
        more = c.preview_relief_finishing(_GRID_ID, spec, offset=3, limit=3,
                                           plan_hash=p["plan_hash"], **original)
        self.assertEqual(more["steps"][0]["index"], 3)
        for different in (spec | {"bounds_work_mm": [-4.625, -.75, 6.5, 4.75]},
                          spec | {"max_span_mm": 2.5}, spec | {"safety_z_mm": 5},
                          spec | {"tool": spec["tool"] | {"tool_id": "alt-flat"}}):
            self.reject(c, "PREVIEW_MISMATCH", different, offset=3, plan_hash=p["plan_hash"])
        self.reject(c, "INVALID_ARGUMENT", spec, offset=p["step_count"] + 1, plan_hash=p["plan_hash"])
        end = c.preview_relief_finishing(_GRID_ID, spec, offset=p["step_count"],
                                          plan_hash=p["plan_hash"], **original)
        self.assertEqual(end["steps"], [])
        self.assertIsNone(end["next_offset"])
        old_drawing = c.document.drawing
        changed = sample_grid(heights=(*_HEIGHTS[:-1], 7.5))
        c.document.edit(replace(old_drawing, height_grids=(changed,)))
        with self.assertRaises(WorkbenchError) as error:
            c.preview_relief_finishing(_GRID_ID, spec, offset=3, plan_hash=p["plan_hash"], **original)
        self.assertEqual(error.exception.code, "STALE_DOCUMENT")
        self.reject(c, "PREVIEW_MISMATCH", spec, offset=3, plan_hash=p["plan_hash"])

    def test_registered_mcp_dispatch_uses_same_native_grid_without_writes(self):
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        c = installed(sample_grid())
        before = deepcopy((c.get_document(), c.document.drawing, c.document.selection))
        opts = dict(grid_id=_GRID_ID, spec=settings(), **c.guard(), limit=2)
        expected = c.preview_relief_finishing(**opts)

        def request(ws, tool, args):
            msg = json.dumps({"tool": tool, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws), msg)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                first = await api.call_tool("preview_relief_finishing", opts)
                self.assertEqual(first.structured_content["result"], expected)
                args = opts | {"offset": expected["next_offset"], "plan_hash": expected["plan_hash"]}
                second = await api.call_tool("preview_relief_finishing", args)
                self.assertEqual(second.structured_content["result"], c.preview_relief_finishing(**args))

        asyncio.run(run())
        self.assertEqual(before, (c.get_document(), c.document.drawing, c.document.selection))
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
