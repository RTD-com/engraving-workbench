"""Real R12 + registered single-operation region; rectangle inside empty L corner is not nested solid."""

from fractions import Fraction as F
from itertools import pairwise
from math import inf, nextafter
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import pocket_mixed_islands
from engraving.commands import Commands
from test_engraving_intent import mark
import test_engraving_region_recipe as recipes
from test_s18_orthogonal_l_island_recipe import bounds, distance_sq
from test_s18_rectangular_island_recipe import corners
import test_s18_r12_l_recipe_pair as registered

_RIM = (-5., -3., 87., 79.)
_L_ISLAND = ((12., 15.), (71., 15.), (71., 29.), (35., 29.), (35., 65.), (12., 65.))
_EMPTY_CORNER = (35., 29., 71., 65.)
_RECT = (47., 40., 61., 54.)
_MODE = "mixed_rectangular_l_islands_pocket"
_PREVIEW = "preview_engraving_region_toolpath"


class S18MixedLinearIslandsRecipeTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool

    def state(self):
        doc = self.c.document
        return (doc.drawing, doc.selection, doc.selection_epoch, doc.revision, doc._index, tuple(doc._history),
                {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def assign(self, rim, islands, *, assignments=None):
        guard = self.c.guard()
        if assignments is None:
            assignments = [mark(rim, "pocket"), *(mark(key, "island") for key in islands)]
        intent = self.tool("preview_engraving_intent", {"assignments": assignments, **guard})
        request = {"assignments": assignments, "draft_hash": intent["draft_hash"],
                   "pocket_id": rim, "island_ids": list(islands), **guard}
        region = self.tool("inspect_engraving_region", request)
        return request | {"region_hash": region["region_hash"]}, region

    def fixture(self, transform, anchor, *, order_swapped=False, rectangle=_RECT, native_closed=True, bulge=False):
        def translate(p):
            return tuple(x+a for x, a in zip(transform(*p), anchor, strict=True))

        source = ezdxf.new("R12")
        for name in ("Border", "Shape six", "Shape four", "Unused"):
            source.layers.new(name)
        model = source.modelspace()
        rim = tuple(map(translate, corners(_RIM)))
        rect = tuple(map(translate, corners(rectangle)))
        l_shape = tuple(map(translate, _L_ISLAND))
        empty = tuple(map(translate, corners(_EMPTY_CORNER)))
        # File order deliberately disagrees with both operator-assigned order
        # and, in the mirrored test, the ring vertex direction.
        encoded = [(*p, .125 if i == 1 and bulge else 0.) for i, p in enumerate(l_shape)]
        model.add_polyline2d(encoded[::-1] if order_swapped else encoded, format="xyb",
                             close=native_closed, dxfattribs={"layer": "Shape six"})
        model.add_circle(translate((82, 7)), 1.25, dxfattribs={"layer": "Unused"})
        model.add_polyline2d(rim, close=True, dxfattribs={"layer": "Border"})
        model.add_polyline2d(rect[::-1], close=True, dxfattribs={"layer": "Shape four"})
        source.saveas(self.path)
        scan = self.tool("preflight_dxf", {"path": self.path.name})
        self.assertEqual(scan["units"]["error"]["code"], "UNIT_REQUIRED")
        self.tool("import_dxf", {"path": self.path.name, "source_unit": "mm", **self.c.guard()})
        rows = self.c.list_entities(**self.c.guard())["entities"]
        by_layer = {row["layer"]: row["id"] for row in rows}
        l_id, rect_id = (by_layer[layer] for layer in ("Shape six", "Shape four"))
        order = [l_id, rect_id] if order_swapped else [rect_id, l_id]
        ctx, review = self.assign(by_layer["Border"], order)
        return ctx, review, (l_id, rect_id), (rim, rect, l_shape, empty)

    @staticmethod
    def recipe(rim, origin, diameter=4.25):
        work = [tuple(F(x)-F(o) for x, o in zip(p, origin, strict=True)) for p in rim]
        l, b, r, t = map(float, bounds(work))
        return recipes.EngravingRegionRecipeTests.recipe(_MODE, *origin, diameter=diameter) | {
            "stock": {"stock_id": "synthetic-plate", "thickness_mm": 5.25, "bounds_work_mm": [l-1,b-2,r+3,t+2]},
            "stepover_mm": 3.125, "depth_mm": 1.875, "max_stepdown_mm": .75, "safety_z_mm": 4.125,
        }

    def configure(self, ctx, recipe):
        args = ctx | {"recipe": recipe}
        checked = self.tool("inspect_engraving_region_recipe", args)
        self.assertFalse(checked["toolpath_generated"] or checked["machine_ready"])
        self.assertEqual(checked["missing_fields"], [])
        self.assertEqual(checked["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
        return args | {"recipe_hash": checked["recipe_hash"]}

    def deny(self, name, args, code):
        before = self.state()
        error = self.tool(name, args, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertNotIn("steps", error)
        self.assertEqual(self.state(), before)

    @staticmethod
    def exact_ring(vertices, shift=(0,0), represented=False):
        def place(v, o):
            x = F(v)-F(o)
            return F(float(x)) if represented else x
        return tuple(tuple(place(v, o) for v, o in zip(p, shift, strict=True)) for p in vertices)

    def verify_cut(self, a, b, rings, radius):
        left, right = sorted((a[0], b[0]))
        y = a[1]
        self.assertEqual(y, b[1])
        self.assertLess(left, right)
        for ring in rings[:3]:
            for start, end in zip(ring, ring[1:]+ring[:1], strict=True):
                self.assertGreater(distance_sq(left, right, y, start, end), radius**2)
        rim, rectangle, l_shape, empty = map(bounds, rings)
        rl, rb, rr, rt = rectangle
        if rb < y < rt:
            self.assertTrue(right < rl or rr < left, "the entire finite segment must miss the rectangle interior")
        self.assertLess(rim[0], left)
        self.assertLess(right, rim[2])
        self.assertLess(rim[1], y)
        self.assertLess(y, rim[3])
        if l_shape[1] < y < l_shape[3] and max(l_shape[0],left) < min(l_shape[2],right):
            self.assertLess(empty[1], y)
            self.assertLess(y, empty[3])
            self.assertLessEqual(empty[0], max(l_shape[0],left))
            self.assertLessEqual(min(l_shape[2],right), empty[2])
            return True
        return False

    def test_exact_true_l_recess_and_two_distinct_keepouts_r12_near_and_far_mirrored(self):
        cases = ((lambda x,y: (x,y), (0.,0.), (1.875,-3.25), False, False),
                 (lambda x,y: (-x,y), (692147.125,-570398.375), (692149.,-570401.625), True, False),
                 (lambda x,y: (y,-x), (.17,-1.12), (466341.25,-482621.125), True, True))
        for map_xy, anchor, shift, reverse, rounded in cases:
            with self.subTest(anchor=anchor, work_origin=shift):
                self.c = Commands()
                ctx, region, (l_id, rect_id), vertices = self.fixture(map_xy, anchor, order_swapped=reverse)
                self.assertEqual((region["status"], region["s18_candidate_mode"]), ("verified", _MODE))
                self.assertEqual(region["pairs"], [{"island_ids": ctx["island_ids"], "relation": "separate"}])
                self.assertTrue(all(row["relation"] == "strict_inside" for row in region["islands"]))
                rim, rectangle, l_island, _ = vertices
                l, b, r, t = bounds(rectangle)
                a, d, f, h = bounds(l_island)
                self.assertTrue(a < l < r < f and d < b < t < h, "rectangle deliberately falls inside L bounding box")
                recipe = self.recipe(rim, shift)
                args = self.configure(ctx, recipe)
                initial = self.state()
                first = self.tool(_PREVIEW, args | {"limit": 3})
                self.assertEqual(first["verification"], pocket_mixed_islands.VERIFICATION)
                self.assertEqual(first["keepout_buffer"], pocket_mixed_islands.BUFFER)
                self.assertEqual((first["rectangular_island_id"], first["orthogonal_l_island_id"]), (rect_id,l_id))
                self.assertEqual(first["two_sided_island_scan_verified_ids"], ctx["island_ids"])
                self.assertEqual(first["source"]["entity_ids"], [ctx["pocket_id"], *ctx["island_ids"]])
                self.assertTrue(first["concavity_scan_verified"] and first["residual_material_possible"])
                self.assertFalse(first["coverage_verified"] or first["machine_ready"])
                self.assertEqual(first["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
                operation, generated = self.c._engraving_region_toolpath_snapshot(**args)
                motions = [{"index": i, **step.as_dict()} for i, step in enumerate(operation.steps)]
                self.assertEqual(generated["model_hash"], first["model_hash"])
                self.assertEqual(first["steps"], motions[:3])
                last = self.tool(_PREVIEW, args | {"offset": len(motions)-4, "limit": 4, "model_hash": first["model_hash"]})
                self.assertEqual(last["steps"], motions[-4:])
                self.assertIsNone(last["next_offset"])
                self.assertTrue(all(a["end_mm"] == b["start_mm"] for a,b in pairwise(motions)))
                frames = tuple(tuple(self.exact_ring(ring, start, represented=floating) for ring in vertices)
                               for start, floating in ((shift,False),(shift,True),((0,0),False)))
                if rounded:
                    self.assertNotEqual(frames[0], frames[1], "represented work vertices must differ in this case")
                rows, witnessed = {}, set()
                for item in motions:
                    start, end = item["start_mm"], item["end_mm"]
                    if item["motion"] == "connect":
                        self.assertEqual((start[2], end[2]), (recipe["safety_z_mm"],)*2)
                    elif item["motion"] != "cut":
                        self.assertEqual(start[:2], end[:2])
                        self.assertIn(recipe["safety_z_mm"], (start[2],end[2]))
                    else:
                        work_a, work_b = (tuple(map(F, p[:2])) for p in (start,end))
                        draw_a, draw_b = (tuple(F(x+o) for x,o in zip(p[:2], shift, strict=True)) for p in (start,end))
                        self.assertEqual(item["type"], "line")
                        self.assertEqual(start[2], end[2])
                        result = [self.verify_cut(a,b,ring,F(2.125)) for (a,b), ring in
                                  zip(((work_a,work_b),(work_a,work_b),(draw_a,draw_b)),frames, strict=True)]
                        if all(result):
                            witnessed.add(start[2])
                        rows.setdefault(start[2], {}).setdefault((work_a[1],draw_a[1]), []).append((work_a[0],work_b[0]))
                self.assertEqual(list(rows), [-.75, -1.5, -1.875])
                self.assertEqual(set(rows), witnessed)
                for layer in rows.values():
                    rb, rt = bounds(frames[0][1])[1::2]
                    self.assertTrue(any(rb < j[0] < rt and len(spans) == 3 for j, spans in layer.items()))
                    self.assertTrue(all(0 < b-a <= F(recipe["stepover_mm"])
                                        for left,right in pairwise(layer) for a,b in zip(left,right, strict=True)))
                    for i, spans in enumerate(layer.values()):
                        self.assertTrue(all((a < b) == (i % 2 == 0) for a,b in spans))
                self.assertEqual(self.state(), initial)
                self.deny(_PREVIEW, args | {"island_ids": ctx["island_ids"][::-1]}, "STALE_ENGRAVING_REGION")
                order2, region2 = self.assign(ctx["pocket_id"], ctx["island_ids"][::-1], assignments=ctx["assignments"])
                self.assertNotEqual(region2["region_hash"], region["region_hash"])
                reply = self.tool(_PREVIEW, self.configure(order2, recipe) | {"limit": 3})
                self.assertNotEqual(reply["model_hash"], first["model_hash"])
                self.assertEqual(reply["steps"], first["steps"])
                self.assertEqual(reply["two_sided_island_scan_verified_ids"], ctx["island_ids"][::-1])

    def test_contact_overlap_mode_gates_insufficient_tool_space_and_actual_late_row_fail_closed(self):
        transform = lambda x,y: (x,y)
        for label, rect in (
                ("touching", (35.,40.,47.,54.)), ("overlap_or_nested", (34.,40.,47.,54.)),
                ("overlap_or_nested", (16.,40.,25.,54.))):
            with self.subTest(label=label, rect=rect):
                self.c = Commands()
                ctx, report, _, (rim,*_) = self.fixture(transform,(0,0),rectangle=rect)
                self.assertEqual(report["status"], "invalid")
                self.assertEqual(report["pairs"][0]["relation"], label)
                self.deny("inspect_engraving_region_recipe", ctx | {"recipe": self.recipe(rim,(0,0))},
                          "ENGRAVING_REGION_NOT_ELIGIBLE")

        for x in (nextafter(39.25, -inf), 39.25, nextafter(39.25, inf), 39.251):
            with self.subTest(x=x):
                self.c = Commands()
                ctx, region, _, (rim,*_) = self.fixture(transform,(0,0),rectangle=(x,40.,47.,54.))
                self.assertEqual(region["s18_candidate_mode"], _MODE)
                args = self.configure(ctx, self.recipe(rim,(0,0)))
                if x < 39.251:
                    self.deny(_PREVIEW, args | {"limit": 1}, "POCKET_ISLAND_CLEARANCE")
                else:
                    self.assertTrue(self.tool(_PREVIEW, args | {"limit": 1})["concavity_scan_verified"])

        self.c = Commands()
        ctx, _, _, (rim,*_) = self.fixture(transform,(0,0))
        recipe = self.recipe(rim,(0,0))
        args = self.configure(ctx, recipe)
        self.deny("inspect_engraving_region_recipe", ctx | {"recipe": recipe | {"mode": "two_rectangular_islands_pocket"}},
                  "ENGRAVING_REGION_MODE_MISMATCH")
        self.deny("inspect_engraving_region_preview_points", args | {"model_hash": "0"*64,
                                                                            "points_work_xy_mm": [[10,10]]},
                  "UNSUPPORTED_PLANAR_PROBE_RECIPE")
        with self.assertRaises(ToolError):
            self.tool(_PREVIEW, args | {"destination":"never.txt"})
        real = pocket_mixed_islands.raster.scan_rows
        seen_rows = []

        def bad_roundtrip(*args):
            rows = list(real(*args))
            for row in rows[:-1]:
                seen_rows.append(row[0])
                yield row
            row, yy, y, _ = rows[-1]
            yield row, yy, y, F(_RIM[1])  # Bad last represented drawing row, exactly on the rim.

        with patch.object(pocket_mixed_islands.raster, "scan_rows", side_effect=bad_roundtrip):
            self.deny(_PREVIEW, args | {"limit": 1}, "DEGENERATE_GEOMETRY")
        self.assertGreater(len(seen_rows), 12)
        self.c.update_layer("Shape six", locked=True, **self.c.guard())
        self.deny(_PREVIEW, args, "STALE_DOCUMENT")

    def test_non_native_open_or_bulged_islands_never_become_supported(self):
        for config in ({"native_closed": False}, {"bulge": True}):
            with self.subTest(config=config):
                self.c = Commands()
                ctx, region, _, (rim,*_) = self.fixture(lambda x,y: (x,y),(0,0),**config)
                self.assertIsNone(region["s18_candidate_mode"])
                self.deny("inspect_engraving_region_recipe", ctx | {"recipe": self.recipe(rim,(0,0))},
                          "ENGRAVING_REGION_NOT_ELIGIBLE")


if __name__ == "__main__":
    unittest.main()
