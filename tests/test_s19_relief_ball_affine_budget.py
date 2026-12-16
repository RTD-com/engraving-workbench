"""Independent S19 standalone affine recovery and frozen legacy identities."""

from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from math import inf, nextafter
from struct import pack
import unittest
from unittest.mock import patch

from engraving import cam, relief_ball_finishing as ball
from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, HeightGrid
import test_s19_relief_ball_finishing as old
import test_s20_relief_rough_ball as two_phase

_ENTRY = "preview_relief_finishing_ball_end"
_PATCH = "continuous_grid_subtiles_ball_tip_roof_v1"
_PLANE = "continuous_native_affine_ball_tip_roof_v1"


def affine_fixture(origin=(0., 0.), *, mirror=False, perturbed=False, constant=None):
    size = 65
    values = [constant if constant is not None else
              6+(size-1-i if mirror else i)/32+j/64 + (.125 if (i, j) == perturbed else 0.)
              for j in range(size) for i in range(size)]
    grid = HeightGrid("fine-public-plane", "Synthetic dense affine patch", size, size, origin, (.25, .25),
                      pack(f"<{len(values)}f", *values), z_basis=DESIGN_Z, z_datum_mm=0.)
    spec = {"units": "mm", "bounds_work_mm": [.25, .25, 15.75, 15.75],
            "frame": {"frame_id": "visible-datum", "origin_drawing_xy_mm": list(origin),
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top", "design_height_at_stock_top_mm": 12.5},
            "tool": {"tool_id": "ball", "kind": "ball_end", "diameter_mm": 1.25},
            "stock_thickness_mm": 12., "stepover_mm": .75, "max_span_mm": 2., "safety_z_mm": 2.}
    return grid, spec


def _exact(row):
    return F(int(row["numerator"]), int(row["denominator"]))


class BallAffineBudgetTests(unittest.TestCase):
    Support = old.S19BallFinishingTests
    setUp, call, state, install = Support.setUp, Support.call, Support.state, Support.install
    args, reject, all = Support.args, Support.reject, Support.all

    def test_dense_affine_near_far_mathematical_ball_sweep_and_shared_cut_endpoints(self):
        for origin, mirror in (((0., 0.), False), ((601293.125, -805821.375), True)):
            with self.subTest(origin=origin):
                grid, spec = affine_fixture(origin, mirror=mirror)
                self.install(grid)
                request = self.args(grid, spec)
                prior = self.state()
                with self.assertRaises(WorkbenchError) as legacy:
                    ball.build(grid, spec, self.c.document.id, self.c.document.revision)
                self.assertEqual(legacy.exception.code, "TOOLPATH_LIMIT")
                first, steps = self.all(_ENTRY, request)
                self.assertEqual(first, self.c.preview_relief_finishing_ball_end(**request, limit=100))
                self.assertEqual(first["certificate"], _PLANE)
                self.assertEqual(first["subtile_count"], 0)
                self.assertGreater(len(steps), 100)
                evidence = first["affine_evidence"]
                self.assertEqual(evidence["trigger"], "ordinary_legacy_subtile_work_limit")
                self.assertEqual(evidence["native_node_bounds_inclusive"], [1, 1, 63, 63])
                self.assertEqual(evidence["node_count"], 63*63)
                gradient = tuple(map(_exact, evidence["work_z_gradients_by_drawing_x_y_exact"]))
                self.assertEqual(gradient, (-F(1, 8) if mirror else F(1, 8), F(1, 16)))
                self.assertEqual(tuple(map(_exact, evidence["plane_anchor_drawing_x_y_and_work_z_exact"]))[:2],
                                 tuple(F(x)+F(1,4) for x in origin))
                self.assertTrue(all(first[key] is False for key in ("coverage_verified", "physical_verified",
                                 "machine_ready", "supports_export", "supports_save", "can_write_eng", "writes_files")))
                cut_count = 0
                with localcontext() as decimal:
                    decimal.prec = 75
                    r, a, b = D(".625"), D("-.125" if mirror else ".125"), D(".0625")
                    plane_constant = D("-4.5" if mirror else "-6.5")
                    analytic = r*((1+a*a+b*b).sqrt()-1)
                    ox, oy = origin
                    previous = None
                    for step in steps:
                        u, v = step["start_mm"], step["end_mm"]
                        if previous is not None:
                            self.assertEqual(previous, u)
                        previous = v
                        if step["motion"] != "cut":
                            self.assertIsNone(step["ball_tip_floor_mm"])
                            self.assertIsNone(step["nominal_ball_gap_upper_mm"])
                            continue
                        cut_count += 1
                        points = []
                        for x, y in (u[:2], v[:2]):
                            points += [(D.from_float(x), D.from_float(y)),
                                       (D.from_float(x+ox)-D.from_float(ox), D.from_float(y+oy)-D.from_float(oy)),
                                       (D.from_float((x+ox)-ox), D.from_float((y+oy)-oy))]
                        for x, y in points:
                            self.assertTrue(D(".25") < x-r < x+r < D("15.75"))
                            self.assertTrue(D(".25") < y-r < y+r < D("15.75"))
                        xs, ys = zip(*points, strict=True)
                        roof = max(plane_constant+a*x+b*y for x in (min(xs), max(xs)) for y in (min(ys), max(ys)))+analytic
                        actual_floor = D.from_float(step["ball_tip_floor_mm"])
                        self.assertGreaterEqual(actual_floor, roof)
                        self.assertLess(actual_floor-roof, D("1e-12"))
                        self.assertGreaterEqual(D.from_float(min(u[2], v[2])), actual_floor)
                        minimum = min(plane_constant+a*x+b*y
                                      for x in (min(xs)-r, max(xs)+r) for y in (min(ys)-r, max(ys)+r))
                        self.assertGreaterEqual(D.from_float(step["nominal_ball_gap_upper_mm"]),
                                                D.from_float(max(u[2], v[2]))+r-minimum)
                self.assertEqual(cut_count, first["cut_span_count"])
                self.assertTrue(any(row["motion"] == "cut" and row["start_mm"][2] != row["end_mm"][2] for row in steps))
                self.reject(_ENTRY, request | {"offset": 4, "plan_hash": "0"*64}, "PREVIEW_MISMATCH")
                self.assertEqual(self.state(), prior)

    def test_a_single_non_affine_native_node_and_proof_budget_do_not_step_over_legacy_refusal(self):
        # The off-plane node is outside the declared rectangle itself but
        # belongs to a bilinear cell the outer cutter footprint intersects.
        # A check of only native nodes strictly inside the box would miss it.
        grid, spec = affine_fixture(perturbed=(63, 61))
        self.install(grid)
        request = self.args(grid, spec | {"bounds_work_mm": [.375, .375, 15.625, 15.625]})
        self.reject(_ENTRY, request | {"limit": 1}, "TOOLPATH_LIMIT")
        planar, _ = affine_fixture()
        self.install(planar)
        request = self.args(planar, spec)
        with patch.object(ball, "_MAX_AFFINE_SAMPLES", 3968):
            self.reject(_ENTRY, request | {"limit": 1}, "TOOLPATH_LIMIT")

    def test_nonbudget_errors_do_not_fallback_and_last_fallback_action_is_still_validated(self):
        grid, spec = affine_fixture()
        self.install(grid)
        args = self.args(grid, spec)
        with patch.object(ball, "_certify_native_affine", side_effect=AssertionError("not a subtile limit")):
            self.reject(_ENTRY, args | {"spec": spec | {"bounds_work_mm": [-.125, .25, 15.75, 15.75]}},
                        "RELIEF_FINISHING_BOUNDS")
            self.reject(_ENTRY, args | {"spec": spec | {"max_span_mm": .00001}}, "TOOLPATH_LIMIT")
            self.reject(_ENTRY, args | {"spec": spec | {"stepover_mm": .00001}}, "TOOLPATH_LIMIT")
            self.reject(_ENTRY, args | {"spec": spec | {"bounds_work_mm": [.25, .25, 1.50000002, 15.75]}},
                        "RELIEF_FINISHING_PRECISION")
            bad_frame = spec["frame"] | {"design_height_at_stock_top_mm": 5.}
            self.reject(_ENTRY, args | {"spec": spec | {"frame": bad_frame}}, "RELIEF_FINISHING_Z_RANGE")

        validate = ball._validate_steps

        def bad_last(steps, floors, bottom, safe):
            tail = steps[-1]
            steps[-1] = replace(tail, end_mm=(tail.end_mm[0], tail.end_mm[1], nextafter(safe, inf)))
            return validate(steps, floors, bottom, safe)

        with patch.object(ball, "_validate_steps", side_effect=bad_last):
            self.reject(_ENTRY, args | {"limit": 1}, "INVALID_TOOLPATH")

    def test_affine_fallback_checks_material_envelope_even_after_legacy_reaches_its_limit(self):
        grid, spec = affine_fixture()
        values = [6+j/16 for j in range(grid.ny) for _ in range(grid.nx)]
        grid = replace(grid, elevations=pack(f"<{len(values)}f", *values))
        self.install(grid)
        # Old early rows are below the stock top and hit the work budget
        # before reaching the excess height near the far end of the raster.
        spec |= {"frame": spec["frame"] | {"design_height_at_stock_top_mm": 9.}}
        with self.assertRaises(WorkbenchError) as legacy:
            ball.build(grid, spec, self.c.document.id, self.c.document.revision)
        self.assertEqual(legacy.exception.code, "TOOLPATH_LIMIT")
        self.reject(_ENTRY, self.args(grid, spec) | {"limit": 1}, "RELIEF_FINISHING_Z_RANGE")

    def test_ordinary_affine_non_affine_and_shared_s20_keep_published_identity_and_gate(self):
        signatures = (
            ("4a3a86008c5d263bae6935c3037686c1bbedcc097a49e15094eb8ec4ac5f3331",
             "e6f857c59b94251d5d77051452d0d7147fcc91f51dc68ce1905ea61bfe0c6e4f"),
            ("2d306133d6730bae493fc0fbaf6c3fb2ea985b598daa66ff277b90f36f482250",
             "bc0aba55fb7c9d270743cfa91a846138b767bb172462b271501c9f56ea61f925"),
        )
        for crest, (digest, exact_page) in enumerate(signatures):
            grid, spec = old.fixture(crest=bool(crest))
            with patch.object(ball, "_certify_native_affine", side_effect=AssertionError("legacy can finish")):
                result = ball.build_standalone(grid, spec, "legacy-s19-reference", 6)
            page = result.page(0, len(result.steps))
            self.assertEqual(result.plan_hash, digest)
            self.assertEqual(cam.canonical_digest(page), exact_page)
            self.assertEqual(page["certificate"], _PATCH)
            self.assertNotIn("affine_evidence", page)
        grid, spec = affine_fixture()
        self.install(grid)
        args = self.args(grid, spec)
        preview = ball.build_standalone(grid, spec, self.c.document.id, self.c.document.revision)
        with self.assertRaises(WorkbenchError) as no_migration:
            ball.require_current(preview, grid, spec, self.c.document.id, self.c.document.revision)
        self.assertEqual(no_migration.exception.code, "PREVIEW_MISMATCH")
        mixed = self.args(grid, two_phase.spec_pair(spec)) | {"phase": "finish", "limit": 1}
        with patch.object(ball, "_certify_native_affine", side_effect=AssertionError("S20 cannot recover legacy")):
            self.reject(two_phase._ENTRY, mixed, "TOOLPATH_LIMIT")
            with self.assertRaises(WorkbenchError) as legacy:
                self.c._relief_finishing_ball_snapshot(grid.id, spec, **self.c.guard())
            self.assertEqual(legacy.exception.code, "TOOLPATH_LIMIT")


if __name__ == "__main__":
    unittest.main()
