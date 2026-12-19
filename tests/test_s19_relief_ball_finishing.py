"""Registered S19 ball-tip paths against independent analytic swept-surface fixtures."""

from copy import deepcopy
from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from math import inf, nextafter
from struct import pack
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import relief_ball_finishing as ball
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
import test_s22_l_relief_playback as registered

_ENTRY = "preview_relief_finishing_ball_end"
_OLD = "preview_relief_finishing"
_NX, _NY = 6, 5
_PITCH = (1.5, 1.25)
_FAR = (602_522.375, -590_626.1875)


def fixture(shift=(0., 0.), *, mirrored=False, flat=None, crest=False):
    anchor = (-12.25 + shift[0], 18.5 + shift[1])
    values = [
        flat if flat is not None else 11.25 if crest and (i, j) == (3, 1)
        else 5 + .625*(_NX-1-i if mirrored else i) + .25*j
        for j in range(_NY) for i in range(_NX)
    ]
    grid = HeightGrid("beech-ball-synthetic", "非正方连续表面", _NX, _NY, anchor, _PITCH,
                      pack(f"<{len(values)}f", *values), z_basis=DESIGN_Z, z_datum_mm=-9.125)
    spec = {"units": "mm", "bounds_work_mm": [.25, .375, 7.25, 4.625],
            "frame": {"frame_id": "board-frame", "origin_drawing_xy_mm": list(anchor),
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top", "design_height_at_stock_top_mm": 12.5},
            "tool": {"tool_id": "shallow-ball", "kind": "ball_end", "diameter_mm": 1.25},
            "stock_thickness_mm": 12., "stepover_mm": .75, "max_span_mm": 1.25, "safety_z_mm": 2.}
    return grid, spec


class S19BallFinishingTests(unittest.TestCase):
    base = registered.S22LReliefPlaybackTests
    setUp, state, call, install = base.setUp, base.state, base.call, base.install

    def args(self, grid, spec):
        return self.c.guard() | {"grid_id": grid.id, "spec": spec}

    def reject(self, endpoint, args, code):
        before = self.state()
        error = self.call(endpoint, args, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertTrue({"steps", "plan_hash", "residual", "ball_tip_floor_mm"}.isdisjoint(error))
        self.assertEqual(self.state(), before)

    def all(self, endpoint, args, limit=100):
        original = self.call(endpoint, args | {"limit": limit})
        rows, next_offset = list(original["steps"]), original["next_offset"]
        while next_offset is not None:
            page = self.call(endpoint, args | {"limit": limit, "offset": next_offset, "plan_hash": original["plan_hash"]})
            self.assertEqual(page["plan_hash"], original["plan_hash"])
            rows.extend(page["steps"])
            next_offset = page["next_offset"]
        self.assertEqual([row["index"] for row in rows], list(range(original["step_count"])))
        return original, rows

    def check_affine(self, grid, spec, path, mirrored):
        # For H(x,y)=A+g dot xy, the exact disk optimum of H-h is
        # H(center)+R(sqrt(1+|g|²)-1); a linear tip line above both
        # endpoint optima is therefore above the continuous optimum.
        with localcontext() as ctx:
            ctx.prec = 70
            gx = (D(5)/12) * (-1 if mirrored else 1)
            gy = D(1)/5
            constant = D(5 + (.625*(_NX-1) if mirrored else 0))-D(12.5)
            r = D(".625")
            gradient = (gx*gx+gy*gy).sqrt()
            lift_needed = r*((1+gradient*gradient).sqrt()-1)
            max_gap = r*(1+gradient)
            ox, oy = grid.origin_xy_mm
            left, low, right, top = map(D.from_float, spec["bounds_work_mm"])
            previous = None
            for row in path:
                a, b = row["start_mm"], row["end_mm"]
                if previous is not None:
                    self.assertEqual(a, previous)
                previous = b
                mode = row["motion"]
                if mode != "cut":
                    self.assertIsNone(row["nominal_ball_gap_upper_mm"])
                    self.assertIsNone(row["ball_tip_floor_mm"])
                if mode == "connect":
                    self.assertEqual(a[2], b[2])
                    self.assertEqual(a[2], spec["safety_z_mm"])
                    continue
                if mode in ("approach", "retract"):
                    self.assertEqual(a[:2], b[:2])
                    self.assertEqual(max(a[2], b[2]), spec["safety_z_mm"])
                for x, y, z in (a, b):
                    x0, y0 = D.from_float(x), D.from_float(y)
                    point_variants = ((x0, y0), (D.from_float(x+ox)-D.from_float(ox),
                                                 D.from_float(y+oy)-D.from_float(oy)),
                                      (D.from_float((x+ox)-ox), D.from_float((y+oy)-oy)))
                    for u, v in point_variants:
                        self.assertTrue(left < u-r <= u+r < right and low < v-r <= v+r < top)
                        ideal = constant+gx*u+gy*v
                        tip = D.from_float(z)
                        self.assertGreaterEqual(tip, ideal+lift_needed)
                        if mode == "cut":
                            gap = D.from_float(row["nominal_ball_gap_upper_mm"])
                            self.assertGreaterEqual(gap, tip-ideal+max_gap)
                            self.assertGreaterEqual(tip, D.from_float(row["ball_tip_floor_mm"]))

    def test_nonflat_original_y_pitch_and_affine_entire_sweep_near_and_far_distinguish_from_flat(self):
        for shift, mirror in (((0., 0.), False), (_FAR, True)):
            with self.subTest(shift=shift):
                grid, spec = fixture(shift, mirrored=mirror)
                self.install(grid)
                before = self.state()
                args = self.args(grid, spec)
                summary, actual = self.all(_ENTRY, args, limit=59)
                self.assertEqual(summary, self.c.preview_relief_finishing_ball_end(**args, limit=59))
                self.assertEqual((summary["scope"], summary["residual"]["basis"]), (ball.SCOPE, ball.BASIS))
                self.assertEqual(summary["parameters"]["tool"], spec["tool"])
                self.assertEqual(summary["parameters"]["frame"], spec["frame"])
                self.assertFalse(any(summary[k] for k in ("coverage_verified", "physical_verified", "machine_ready",
                                                          "supports_save", "supports_export", "can_write_eng", "writes_files")))
                self.assertEqual(max(row["nominal_ball_gap_upper_mm"] for row in actual if row["motion"] == "cut"),
                                 summary["residual"]["max_upper_mm"])
                self.check_affine(grid, spec, actual, mirror)
                flat = spec | {"tool": spec["tool"] | {"kind": "flat_end"}}
                original, unchanged = self.all(_OLD, self.args(grid, flat))
                pairs = [(a, b) for a, b in zip(actual, unchanged, strict=True) if a["motion"] == "cut"]
                self.assertNotEqual(summary["plan_hash"], original["plan_hash"])
                self.assertTrue(any(a["start_mm"][2] < b["start_mm"][2]-.01 for a, b in pairs),
                                "The independently bounded ball path is not the old flat envelope.")
                self.assertTrue(any(a["start_mm"][2] != a["end_mm"][2] for a, _ in pairs))
                self.assertTrue(all(a["start_mm"][:2] == b["start_mm"][:2] and a["end_mm"][:2] == b["end_mm"][:2]
                                    for a, b in pairs))
                self.assertEqual(before, self.state())

    def test_off_axis_original_summit_bounds_continuous_occupancy_near_and_far(self):
        for shift, mirror in (((0., 0.), False), (_FAR, True)):
            with self.subTest(shift=shift):
                grid, spec = fixture(shift, mirrored=mirror, crest=True)
                self.install(grid)
                _, rows = self.all(_ENTRY, self.args(grid, spec))
                # The hand-built asymmetric summit lies between raster rows
                # and is not a path knot. No interpolation samples are shared.
                peak_h, px, py, r = D("-1.25"), D("4.5"), D("1.25"), D(".625")
                hit = 0
                for row in rows:
                    if row["motion"] != "cut":
                        continue
                    a, b = row["start_mm"], row["end_mm"]
                    y = D.from_float(a[1])
                    left, right = sorted((D.from_float(a[0]), D.from_float(b[0])))
                    best_x = max(left, min(px, right))
                    dy = y-py
                    d2 = (best_x-px)**2+dy**2
                    if d2 >= r*r:
                        continue
                    hit += 1
                    if left < px < right:
                        self.assertNotEqual((px, py), (D.from_float(a[0]), y))
                    # Because the production bound is constant per segment,
                    # both endpoints must protect even an interior closest
                    # approach time to the original high point.
                    with localcontext() as ctx:
                        ctx.prec = 70
                        exact_tip = peak_h-r+(r*r-d2).sqrt()
                    actual_floor = D.from_float(min(a[2], b[2]))
                    self.assertGreaterEqual(actual_floor, exact_tip)
                self.assertGreaterEqual(hit, 2)

    def test_plateau_tip_equality_and_no_flat_gap_claim_strict_stock_and_precision(self):
        for height, tip in ((12.5, 0.), (.5, -12.)):
            grid, spec = fixture(flat=height)
            self.install(grid)
            result, rows = self.all(_ENTRY, self.args(grid, spec))
            self.assertTrue(all(row["start_mm"][2] == row["end_mm"][2] == tip
                                for row in rows if row["motion"] == "cut"))
            self.assertEqual(result["residual"]["max_upper_mm"], .625)
            invalid = deepcopy(spec)
            if tip:
                invalid["stock_thickness_mm"] = nextafter(12., 0.)
            else:
                invalid["frame"]["design_height_at_stock_top_mm"] = nextafter(12.5, -inf)
            self.reject(_ENTRY, self.args(grid, invalid) | {"limit": 1}, "RELIEF_FINISHING_Z_RANGE")
        grid, spec = fixture(_FAR)
        self.install(grid)
        self.reject(_ENTRY, self.args(grid, spec | {"bounds_work_mm": [.25, .375, 1.500000020001, 4.625]}),
                    "RELIEF_FINISHING_PRECISION")
        self.reject(_ENTRY, self.args(grid, spec | {"bounds_work_mm": [-.125, .375, 7.25, 4.625]}),
                    "RELIEF_FINISHING_BOUNDS")

    def test_scope_budget_late_bad_tail_document_and_old_tools_reject_without_pages(self):
        grid, spec = fixture(_FAR)
        self.install(grid)
        args = self.args(grid, spec)
        approved = self.call(_ENTRY, args | {"limit": 1})
        self.assertGreater(approved["subtile_count"], 600)
        with (patch.object(ball, "_MAX_SUBTILES", 600),
              patch.object(ball._BallSurface, "roof", autospec=True, side_effect=ball._BallSurface.roof) as solve):
            self.reject(_ENTRY, args | {"limit": 1}, "TOOLPATH_LIMIT")
            self.assertGreater(solve.call_count, 1)
        validate = ball._validate_steps

        def invalid_tail(steps, floors, bottom, safe):
            last = steps[-1]
            steps[-1] = replace(last, end_mm=(last.end_mm[0]+.25, *last.end_mm[1:]))
            validate(steps, floors, bottom, safe)

        with patch.object(ball, "_validate_steps", side_effect=invalid_tail):
            self.reject(_ENTRY, args | {"limit": 1}, "INVALID_TOOLPATH")
        self.reject(_ENTRY, args | {"limit": 1, "offset": 1}, "PREVIEW_MISMATCH")
        old_spec = spec | {"tool": spec["tool"] | {"kind": "flat_end"}}
        self.reject(_ENTRY, args | {"spec": old_spec}, "INVALID_RELIEF_FINISHING_SETUP")
        self.reject(_OLD, args, "INVALID_RELIEF_FINISHING_SETUP")
        job = {"setup": spec, "connection": "virtual_safe_plane",
               "stages": [{"stage_id": "old-finishing", "kind": "finish", "enabled": True, "max_stepdown_mm": 12.}]}
        self.reject("preview_relief_process", args | {"spec": job}, "INVALID_RELIEF_FINISHING_SETUP")
        old = self.call(_OLD, args | {"spec": old_spec, "limit": 1})
        self.reject(_ENTRY, args | {"plan_hash": old["plan_hash"], "limit": 1, "offset": 1}, "PREVIEW_MISMATCH")
        with self.assertRaises(ToolError):
            self.call(_ENTRY, args | {"filename": "not-a-program.nc"})
        self.c.create_line([1., 1.], [2., 3.], **self.c.guard())
        self.c.undo(**self.c.guard())
        self.reject(_ENTRY, args | {"plan_hash": approved["plan_hash"]}, "STALE_DOCUMENT")
        self.reject(_ENTRY, args | self.c.guard() | {"plan_hash": approved["plan_hash"]}, "PREVIEW_MISMATCH")

    def test_unknown_design_datum_and_document_changed_at_return_never_issue_a_page(self):
        grid, spec = fixture()
        self.install(replace(grid, z_basis=SOURCE_Z, z_datum_mm=None))
        self.reject(_ENTRY, self.args(grid, spec), "RELIEF_DESIGN_DATUM_REQUIRED")
        self.install(grid)
        args = self.args(grid, spec)
        original = self.state()
        make_page = ball.BallPreview.page

        def change_then_restore(page, offset, limit):
            result = make_page(page, offset, limit)
            self.c.create_line([1., 1.], [2., 3.], **self.c.guard())
            self.c.undo(**self.c.guard())
            return result

        with patch.object(ball.BallPreview, "page", change_then_restore):
            error = self.call(_ENTRY, args | {"limit": 1}, error=True)
        self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertTrue({"steps", "plan_hash", "residual"}.isdisjoint(error))
        self.assertEqual(self.state()[1:3], original[1:3])
        self.assertGreater(self.state()[3], original[3])
        self.assertEqual(self.state()[-1], original[-1])

    def test_directed_exact_integer_root_never_understates(self):
        for value in (F(0), F(1, 4), F(2), F(1, 2**150), F(999999989, 17), F(1, 4)-F(1, 2**90)):
            with self.subTest(value=value):
                upper = ball._sqrt_upper(value)
                self.assertGreaterEqual(upper**2, value)
                if upper**2 != value:
                    self.assertLess((upper-F(1, 2**50))**2, value)


if __name__ == "__main__":
    unittest.main()
