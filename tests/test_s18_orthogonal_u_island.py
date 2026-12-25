"""Independent finite-edge oracle for one real native U-shaped offline keepout."""
import asyncio
from fractions import Fraction as F
from itertools import pairwise
import json
from math import inf, nextafter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark
import test_engraving_region_recipe as base
from test_s18_orthogonal_l_island_recipe import distance_sq

MODE = "orthogonal_u_island_pocket"
VERIFY = "analytic_2d_orthogonal_u_island_square_buffer_union"
PREVIEW = "preview_engraving_region_toolpath"
REVIEW = "inspect_engraving_region_recipe"
RIM = (0., 0., 76., 62.)
BOX = (12.125, 10.25, 55.125, 45.75)
NOTCH = (25.375, 28.125, 42.125, 45.75)


def bounds(points):
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def corners(box):
    a, b, c, d = box
    return (a, b), (c, b), (c, d), (a, d)


def ring(box, notch):
    x, y, u, v = box
    a, b, c, _ = notch
    return (x, y), (u, y), (u, v), (c, v), (c, b), (a, b), (a, v), (x, v)


def pose(anchor, axes, *, box=BOX, notch=NOTCH, reverse=False):
    def transform(pair):
        x, y = pair
        if axes == "south":
            y = -y
        elif axes == "east":
            x, y = y, x
        elif axes == "west":
            x, y = -y, x
        return anchor[0]+x, anchor[1]+y

    points = tuple(map(transform, ring(box, notch)))
    ordered = points[3:]+points[:3]  # not a presumed first corner
    if reverse:
        ordered = ordered[::-1]
    return tuple(map(transform, corners(RIM))), ordered, tuple(map(transform, corners(notch)))


class S18OrthogonalUIslandTests(unittest.TestCase):
    setUp = base.EngravingRegionRecipeTests.setUp
    polygon = base.EngravingRegionRecipeTests.polygon
    guard = base.EngravingRegionRecipeTests.guard
    state = base.EngravingRegionRecipeTests.state

    def mcp(self, tool, payload):
        def dispatch(workspace, name, args):
            wire = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), wire)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as call:
                answer = await make_server(self.folder).call_tool(tool, payload)
                if not answer.is_error:
                    call.assert_called_once()
                return answer.structured_content

        return asyncio.run(run())

    def result(self, tool, payload):
        reply = self.mcp(tool, payload)
        self.assertTrue(reply["ok"], str(reply))
        return reply["result"]

    def reject(self, code, command, payload):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            getattr(self.c, command)(**payload)
        self.assertEqual(error.exception.code, code, str(error.exception))
        wire = self.mcp(command, payload)
        self.assertEqual(wire["error"]["code"], code, str(wire))
        self.assertNotIn("result", wire)
        self.assertEqual(self.state(), before)

    @staticmethod
    def recipe(rim, origin=(.125, -.25), diameter=4.):
        args = base.EngravingRegionRecipeTests.recipe(MODE, *origin, diameter=diameter)
        a, b, c, d = bounds(rim)
        ox, oy = origin
        args["stock"]["bounds_work_mm"] = [a-ox-2, b-oy-2, c-ox+2, d-oy+2]
        return args | {"stepover_mm": 3.125, "depth_mm": 1.875, "max_stepdown_mm": .75}

    def guarded(self, rims, selected, recipe):
        payload, region = self.guard(rims, [selected])
        self.assertTrue(region["topology_valid"])
        self.assertEqual(region["islands"][0]["relation"], "strict_inside")
        self.assertEqual(region["s18_candidate_mode"], MODE)
        recipe_review = self.c.inspect_engraving_region_recipe(recipe=recipe, **payload)
        self.assertEqual(recipe_review["missing_fields"], [])
        self.assertFalse(recipe_review["toolpath_generated"])
        return payload | {"recipe": recipe, "recipe_hash": recipe_review["recipe_hash"]}

    def pages(self, req, *, mcp):
        start = self.c.preview_engraving_region_toolpath(**req, limit=100)
        seen = list(start["steps"])
        offset = start["next_offset"]
        if mcp:
            self.assertEqual(self.result(PREVIEW, req | {"limit": 100}), start)
        while offset is not None:
            payload = req | {"offset": offset, "limit": 100, "model_hash": start["model_hash"]}
            page = self.c.preview_engraving_region_toolpath(**payload)
            if mcp:
                self.assertEqual(self.result(PREVIEW, payload), page)
            seen.extend(page["steps"])
            offset = page["next_offset"]
        self.assertEqual(len(seen), start["step_count"])
        return start, seen

    def independent(self, steps, geo, recipe, axes):
        origin = recipe["frame"]["origin_drawing_xy_mm"]
        rad = F(recipe["tool"]["diameter_mm"])/2
        frames = []
        for mode in ("draw", "work-exact", "work-actual"):
            def coordinates(points):
                exact = tuple(tuple(map(F, p)) for p in points)
                if mode != "draw":
                    exact = tuple(tuple(a-F(b) for a, b in zip(p, origin, strict=True)) for p in exact)
                if mode == "work-actual":
                    exact = tuple(tuple(F(float(n)) for n in p) for p in exact)
                return exact
            rim, island, notch = map(coordinates, geo)
            frames.append((rim, island, notch))

        def verify_segment(endpoints, frame):
            rim, island, notch = frame
            (ax, ay), (bx, by) = endpoints
            self.assertEqual(ay, by)
            xl, xr = sorted((ax, bx))
            l, b, r, t = bounds(rim)
            self.assertGreater(min(xl-l, r-xr, ay-b, t-ay), rad)
            self.assertGreater(xr, xl)
            for poly in (rim, island):
                for u, v in zip(poly, poly[1:] + poly[:1], strict=True):
                    self.assertGreater(distance_sq(xl, xr, ay, u, v), rad**2)
            u, v, s, t = bounds(island)
            l, b, r, h = bounds(notch)
            if v < ay < t and max(xl, u) < min(xr, s):
                self.assertTrue(b < ay < h, "must enter the true channel, not solid within the bounding box")
                self.assertTrue(l <= max(xl, u) < min(xr, s) <= r)
                return True
            return False

        self.assertEqual([m["index"] for m in steps], list(range(len(steps))))
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(steps)))
        rows, witnesses = {}, set()
        safe = recipe["safety_z_mm"]
        for m in steps:
            self.assertEqual(m["type"], "line")
            a, b = m["start_mm"], m["end_mm"]
            if m["motion"] == "connect":
                self.assertEqual(a[2], b[2])
                self.assertEqual(a[2], safe)
            elif m["motion"] != "cut":
                self.assertEqual(a[:2], b[:2])
                self.assertTrue(safe in (a[2], b[2]))
            else:
                self.assertEqual(a[2], b[2])
                wa, wb = (tuple(map(F, point[:2])) for point in (a, b))
                da, db = (tuple(F(c+o) for c, o in zip(point[:2], origin, strict=True)) for point in (a, b))
                y = wa[1], da[1]
                rows.setdefault(a[2], {}).setdefault(y, []).append((wa[0], wb[0]))
                results = [verify_segment(ends, frame) for ends, frame in zip(
                    ((da, db), (wa, wb), (wa, wb)), frames, strict=True,
                )]
                if all(results):
                    witnesses.add((a[2], y))
        self.assertEqual(set(rows), {-.75, -1.5, -1.875})
        for z, sheet in rows.items():
            self.assertTrue(any(z == depth and len(sheet[rev]) == (3 if axes in ("north", "south") else 2)
                                for depth, rev in witnesses))
            self.assertTrue(all(0 < d-c <= F(recipe["stepover_mm"]) for a, b in pairwise(sheet)
                                for c, d in zip(a, b, strict=True)))
            for row_index, spans in enumerate(sheet.values()):
                self.assertTrue(all((a < b) == (row_index % 2 == 0) for a, b in spans))

    def test_real_r12_explicit_units_native_roles_and_independent_finite_cut_through_registered_mcp(self):
        self.assertEqual(self.c.document.drawing.entities, ())
        path = self.folder / "公开测试-u.dxf"
        anchor, axes = (591_411.25, -532_276.375), "south"
        geo = pose(anchor, axes, reverse=True)
        dxf = ezdxf.new("R12")
        for i, name in enumerate(("Board", "Keep", "Unassigned"), 2):
            dxf.layers.new(name, dxfattribs={"color": i})
        dxf.layers.get("Unassigned").lock()
        model = dxf.modelspace()
        model.add_polyline2d(geo[1], close=True, dxfattribs={"layer": "Keep"})
        model.add_polyline2d(geo[0], close=True, dxfattribs={"layer": "Board"})
        model.add_circle((anchor[0]+60, anchor[1]-12), 2, dxfattribs={"layer": "Unassigned"})
        dxf.saveas(path)
        data = path.read_bytes()

        imp = {"path": path.name, "preserve_layer_state": True}
        self.assertEqual(self.result("preflight_dxf", imp)["units"]["error"]["code"], "UNIT_REQUIRED")
        imp["source_unit"] = "mm"
        self.assertTrue(self.result("preflight_dxf", imp)["ready_to_import"])
        self.assertEqual(self.result("import_dxf", imp | self.c.guard())["entity_count"], 3)
        source, = self.c.document.drawing.sources
        self.assertEqual((source.kind, source.source_unit, source.unit_basis), ("dxf", "mm", "explicit"))
        self.assertEqual(self.c.document.drawing.contour_roles, ())
        by_layer = {row["layer"]: row["id"] for row in self.result("list_entities", self.c.guard())["entities"]}
        self.c.select_entities([by_layer["Unassigned"]])
        assignments = [mark(by_layer["Board"], "pocket"), mark(by_layer["Keep"], "island")]
        doc = self.c.guard()
        intent = self.result("preview_engraving_intent", doc | {"assignments": assignments})
        scope = doc | {"assignments": assignments, "draft_hash": intent["draft_hash"], "pocket_id": by_layer["Board"],
                       "island_ids": [by_layer["Keep"]]}
        region = self.result("inspect_engraving_region", scope)
        self.assertEqual(region["s18_candidate_mode"], MODE)
        requested = self.recipe(geo[0], origin=(anchor[0] + .3, anchor[1] - .2))
        scope |= {"region_hash": region["region_hash"], "recipe": requested}
        checked = self.result(REVIEW, scope)
        self.assertFalse(checked["toolpath_generated"])
        self.assertEqual(checked["missing_fields"], [])
        before = self.state()
        with patch("engraving.storage.read_dxf", side_effect=AssertionError("do not reread the R12 source")):
            summary, steps = self.pages(scope | {"recipe_hash": checked["recipe_hash"]}, mcp=True)
        self.assertEqual(summary["verification"], VERIFY)
        self.assertEqual(summary["keepout_buffer"], "orthogonal_u_three_rectangle_union_square_buffer")
        self.assertTrue(summary["channel_scan_verified"] and summary["residual_material_possible"])
        self.assertFalse(summary["coverage_verified"] or summary["machine_ready"])
        self.assertEqual(summary["source"]["kind"], "offline_recipe_preview")
        self.assertEqual(summary["source"]["entity_ids"], [by_layer["Board"], by_layer["Keep"]])
        self.assertEqual(summary["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
        self.independent(steps, geo, requested, axes)
        self.assertEqual(self.state(), before)
        self.assertEqual(path.read_bytes(), data)

    def test_other_three_opening_directions_with_near_and_far_coordinate_frames(self):
        cases = (("north", (0., 0.), (.125, -.25), False),
                 ("east", (0., 0.), (531_123.25, -671_842.375), True),
                 ("west", (-657_156.625, 523_271.375), (-657_157.1, 523_273.3), False))
        for axes, anchor, origin, reverse in cases:
            with self.subTest(axes=axes, anchor=anchor):
                geo = pose(anchor, axes, reverse=reverse)
                rim, keep = (self.polygon(p) for p in geo[:2])
                recipe = self.recipe(geo[0], origin)
                req = self.guarded(rim, keep, recipe)
                before = self.state()
                report, steps = self.pages(req, mcp=False)
                self.assertTrue(report["channel_scan_verified"])
                self.assertEqual(report["verification"], VERIFY)
                self.independent(steps, geo, recipe, axes)
                self.assertEqual(self.state(), before)

    def test_unsupported_topology_narrow_channel_or_rim_and_explicit_scope_fail_closed(self):
        rim = self.polygon(corners(RIM))
        nominal = ring(BOX, NOTCH)
        recipe = self.recipe(corners(RIM), (0., 0.))
        cases = ((nominal, False), (nominal[:4]+(nominal[5], nominal[4])+nominal[6:], True),
                 ((*nominal[:5], (25.125, 28.125), *nominal[5:]), True),
                 (nominal[:2]+((*nominal[2], .25),)+nominal[3:], True),
                 (ring((0., *BOX[1:]), NOTCH), True),
                 (ring(BOX, (BOX[0], *NOTCH[1:])), True))
        for points, closed in cases:
            with self.subTest(points=points, closed=closed):
                fake = self.polygon(points, closed=closed)
                ctx, report = self.guard(rim, [fake])
                self.assertNotEqual(report["s18_candidate_mode"], MODE)
                if report["s18_candidate_mode"] is None:
                    self.reject("ENGRAVING_REGION_NOT_ELIGIBLE", REVIEW, ctx | {"recipe": recipe})
                else:
                    self.reject("ENGRAVING_REGION_MODE_MISMATCH", REVIEW, ctx | {"recipe": recipe})

        for x, floor, solid, should_pass in (
            (29.375, 28.125, BOX, False),
            (nextafter(29.375, inf), 28.125, BOX, False),
            (29.38, 28.125, BOX, True),
            (42.125, 44.625, BOX, False),
            (42.125, 28.125, (3.875, *BOX[1:]), False),
        ):
            with self.subTest(x=x, floor=floor, solid=solid):
                child = self.polygon(ring(solid, (25.375, floor, x, solid[3])))
                configured = self.guarded(rim, child, recipe)
                if should_pass:
                    self.assertTrue(self.result(PREVIEW, configured | {"limit": 1})["channel_scan_verified"])
                else:
                    self.reject("POCKET_ISLAND_CLEARANCE", PREVIEW, configured | {"limit": 1})

        # Positive even after the conservative geometry allowance in exact
        # coordinates, but the real far binary64 frame loses this open margin.
        margin = 2*(F(2) + F(0.000001)) + F(1e-8)
        left = 25.37500000004
        right = nextafter(float(F(left)+margin), inf)
        work_origin = (-641_521.125, 0.)
        before_rounding = F(left)-F(work_origin[0]), F(right)-F(work_origin[0])
        a, b = before_rounding
        self.assertGreater(b-a, margin)
        self.assertLessEqual(min(b, F(float(b)))-max(a, F(float(a))), margin)
        precision_child = self.polygon(ring(BOX, (left, 28.125, right, BOX[3])))
        precision_args = self.guarded(rim, precision_child, self.recipe(corners(RIM), work_origin))
        self.reject("POCKET_ISLAND_CLEARANCE", PREVIEW, precision_args | {"limit": 1})

        child = self.polygon(nominal)
        payload = self.guarded(rim, child, recipe)
        self.reject("STALE_ENGRAVING_REGION", PREVIEW, payload | {"region_hash": "a"*64})
        self.reject("STALE_ENGRAVING_RECIPE", PREVIEW, payload | {"recipe_hash": "a"*64})
        self.reject("ENGRAVING_REGION_MODE_MISMATCH", REVIEW,
                    {k: v for k, v in payload.items() if k != "recipe_hash"} |
                    {"recipe": recipe | {"mode": "orthogonal_l_island_pocket"}})
        stepped = recipe | {"stepover_mm": 1e-6}
        tiny_ctx, _ = self.guard(rim, [child])
        tiny = self.c.inspect_engraving_region_recipe(**tiny_ctx, recipe=stepped)
        self.reject("TOO_COMPLEX", PREVIEW, tiny_ctx | {"recipe": stepped, "recipe_hash": tiny["recipe_hash"], "limit": 1})
        with self.assertRaises(ToolError):
            self.mcp(PREVIEW, payload | {"destination": "not_requested.dxf"})
        with self.assertRaises(WorkbenchError) as ordinary:
            self.c.cam_preview([rim, child], {"mode": MODE, "tool_diameter_mm": 4., "depth_mm": 1.,
                                             "max_stepdown_mm": .75, "safety_z_mm": 3., "stepover_mm": 3.,
                                             "stock_bounds_mm": [-2., -2., 78., 64.]}, **self.c.guard())
        self.assertEqual(ordinary.exception.code, "INVALID_ARGUMENT")
        self.c.update_layer("0", locked=True, **self.c.guard())
        intent = self.c.preview_engraving_intent(payload["assignments"], **self.c.guard())
        locked = {"assignments": payload["assignments"], "pocket_id": rim, "island_ids": [child],
                  "draft_hash": intent["draft_hash"], **self.c.guard()}
        self.reject("ENGRAVING_REGION_TARGET", "inspect_engraving_region", locked)
        self.reject("STALE_DOCUMENT", PREVIEW, payload)
