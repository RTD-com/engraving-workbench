"""Original R12 POLYLINE/CIRCLE roles over real registered standalone S18."""

from collections import defaultdict
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

import ezdxf

from engraving import cam, pocket_cutout_islands, pocket_multispan
from engraving.document import WorkbenchError
from test_engraving_intent import mark
import test_engraving_region_recipe as recipes
from test_s18_multispan_line_region import _FORK, _COMB, _edges, _intersections, _finite_distance
from test_s18_slanted_islands import SHAPE as _LEGACY, CIRCLES
import test_s17_split_convex_line_toolpath as support

_TOOL = "preview_engraving_region_toolpath"


class MultispanPolylineCircleTests(unittest.TestCase):
    Support = support.SplitConvexLineToolpathTests
    setUp, tool, state = Support.setUp, Support.tool, Support.state

    def _source(self, shape=_FORK, disk=(10., 38., 2.), origin=(0., 0.), *, mirror=False, second=False):
        ox, oy = origin
        sign = -1 if mirror else 1

        def map_point(x, y):
            return ox+sign*x, oy+y

        vertices = tuple(map_point(x,y) for x,y in shape)
        center = map_point(*disk[:2])
        d = ezdxf.new("R12")
        m = d.modelspace()
        m.add_polyline2d(vertices, close=True)
        m.add_circle(center, disk[2])
        m.add_circle(map_point(22., 14.), 1.)
        path = self.workspace / "明确原生外环与圆.dxf"
        d.saveas(path)
        self.assertEqual(self.tool("preflight_dxf", {"path": path.name})["units"]["error"]["code"], "UNIT_REQUIRED")
        self.assertEqual(self.tool("import_dxf", {"path": path.name, "source_unit": "mm", **self.c.guard()})
                         ["entity_count"], 3)
        rim, hold, other = self.c.document.drawing.entities
        self.c.select_entities([other.id])
        keep = [hold.id, other.id] if second else [hold.id]
        assignments = [mark(rim.id, "pocket"), *(mark(key, "island") for key in keep)]
        draft = self.tool("preview_engraving_intent", {"assignments": assignments, **self.c.guard()})
        args = {"assignments": assignments, "draft_hash": draft["draft_hash"], "pocket_id": rim.id,
                "island_ids": keep, **self.c.guard()}
        region = self.tool("inspect_engraving_region", args)
        self.assertEqual(region["status"], "verified")
        self.assertEqual(region["s18_candidate_mode"], "slanted_island_pocket")
        self.assertTrue(region["perimeter"]["source_closed"])
        self.assertEqual(region["perimeter"]["entity_type"], "POLYLINE")
        self.assertTrue(all(x["relation"] == "strict_inside" and x["entity_type"] == "CIRCLE"
                            for x in region["islands"]))
        recipe = recipes.EngravingRegionRecipeTests.recipe("slanted_island_pocket", ox, oy, diameter=4.)
        recipe["stock"]["bounds_work_mm"] = [-140., -10., 140., 80.]
        recipe["stepover_mm"] = 3.5
        args |= {"region_hash": region["region_hash"], "recipe": recipe}
        ready = self.tool("inspect_engraving_region_recipe", args)
        self.assertEqual(ready["missing_fields"], [])
        return args | {"recipe_hash": ready["recipe_hash"]}, vertices, (*center, disk[2]), other.id

    def _reject(self, args, code):
        before = self.state()
        result = self.tool(_TOOL, args, error=True)
        self.assertEqual(result["code"], code, result)
        self.assertTrue({"steps", "scan_spans", "scan_witness_hash", "model_hash"}.isdisjoint(result))
        self.assertEqual(self.state(), before)

    def _prove(self, request, verts, disk, unselected, min_count):
        before = self.state()
        first = self.tool(_TOOL, request | {"limit": 100})
        self.assertEqual(first, self.c.preview_engraving_region_toolpath(**request, limit=100))
        self.assertEqual(first["scope"], "offline_engraving_region_toolpath")
        self.assertEqual(first["raster_variant"], pocket_multispan.RIM_CIRCLE_SCOPE)
        self.assertEqual(first["verification"], pocket_multispan.RIM_CIRCLE_VERIFICATION)
        oid, cid = request["pocket_id"], request["island_ids"][0]
        self.assertEqual(first["source"]["entity_ids"], [oid, cid])
        self.assertNotIn(unselected, first["source"]["entity_ids"])
        self.assertEqual(first["outer_id"], oid)
        self.assertEqual(first["rim_edge_count"], len(verts))
        self.assertEqual(first["circle_source"], {"entity_id": cid, "center_drawing_mm": list(disk[:2]), "radius_mm": disk[2]})
        self.assertTrue(all(first[key] is False for key in ("coverage_verified", "machine_ready", "supports_save",
                                                             "supports_export", "toolpath_exportable", "writes_files")))
        self.assertTrue(first["residual_material_possible"])
        self.assertTrue(set(first["outer_multispan_scan_rows"]) & set(first["original_circle_split_scan_rows"]))
        self.assertGreaterEqual(max(r["span_count"] for r in first["scan_rows"]), min_count)
        page, steps = first, []
        while True:
            self.assertEqual(page["scan_spans"], first["scan_spans"])
            self.assertEqual(page["scan_witness_hash"], first["scan_witness_hash"])
            steps.extend(page["steps"])
            if page["next_offset"] is None:
                break
            page = self.tool(_TOOL, request | {"limit": 100, "offset": page["next_offset"], "model_hash": first["model_hash"]})

        ox, oy = request["recipe"]["frame"]["origin_drawing_xy_mm"]
        exact_outline = tuple((F(x)-F(ox), F(y)-F(oy)) for x,y in verts)
        sx, sy, ir = disk
        f0 = tuple(tuple(F(float(v)) for v in p) for p in exact_outline)
        f2 = tuple((F(x-ox),F(y-oy)) for x,y in verts)
        cx = F(sx)-F(ox)
        cy = F(sy)-F(oy)

        def frames(p):
            x,y=p
            return ((F(x), F(y)), (F(x+ox)-F(ox), F(y+oy)-F(oy)), (F((x+ox)-ox), F((y+oy)-oy)))

        original_frames = f0, exact_outline, f2
        circle_frames = ((F(float(cx)),F(float(cy))), (cx,cy), (F(sx-ox), F(sy-oy)))
        depth_count = len(first["depths_mm"])
        observed, per_row = set(), defaultdict(list)
        crosses_disk = crosses_notch = 0
        disk_sides = defaultdict(set)
        spans = first["scan_spans"]
        for i, step in enumerate(steps):
            layer, path = step["path_ref"]
            path_ref = spans[path]
            self.assertEqual(path_ref["path_index"], path)
            a,b = step["start_mm"],step["end_mm"]
            self.assertEqual(step["entity_id"], oid)
            self.assertFalse(step["path_closed"])
            self.assertEqual(step["type"], "line")
            if i:
                self.assertEqual(steps[i-1]["end_mm"],a)
            if step["motion"] == "connect":
                self.assertEqual(a[2],b[2])
                self.assertEqual(a[2],request["recipe"]["safety_z_mm"])
                self.assertEqual(steps[i-1]["motion"],"retract")
                self.assertEqual(steps[i+1]["motion"],"approach")
                if a[1] == b[1]:
                    left,right = sorted((F(a[0]),F(b[0])))
                    crosses_disk += (left < cx < right and abs(F(a[1])-cy) < F(ir)+2)
                    crosses_notch += any(left < x < right for x in _intersections(exact_outline,F(a[1])))
                continue
            if step["motion"] != "cut":
                self.assertIn(step["motion"],("approach","retract"))
                self.assertEqual(a[:2],b[:2])
                continue
            self.assertNotIn((layer,path),observed)
            observed.add((layer,path))
            self.assertEqual((a[:2],b[:2]),(path_ref["start_work_xy_mm"],path_ref["end_work_xy_mm"]))
            self.assertTrue(a[2] == b[2] == first["depths_mm"][layer])
            row = path_ref["scan_row"]
            self.assertEqual(a[0] < b[0], row % 2 == 0)
            if layer == 0:
                per_row[row].append((min(a[0],b[0]),max(a[0],b[0]),path_ref["span_in_travel_order"]))
            for (ax,y),(bx,ey),rim,(x0,y0) in zip(frames(a[:2]),frames(b[:2]),original_frames,circle_frames,strict=True):
                lo,hi=sorted((ax,bx))
                self.assertEqual(y,ey)
                xs=_intersections(rim,y)
                self.assertTrue(any(lo > lo0 and hi < hi0 for lo0,hi0 in zip(xs[::2],xs[1::2],strict=True)))
                self.assertTrue(all(_finite_distance(p,q,lo,hi,y) > 4 for p,q in _edges(rim)))
                self.assertGreater((x0-min(hi,max(lo,x0)))**2+(y-y0)**2,(F(ir)+2)**2)
            for key,p in (("start_sources",a),("end_sources",b)):
                for witness in path_ref[key]:
                    if witness["entity_id"] == cid:
                        self.assertIsNone(witness["edge_index"])
                        self.assertLess((F(p[0])-cx)**2+(F(p[1])-cy)**2,(F(ir)+F("2.000003"))**2)
                        disk_sides[row].add("left" if F(p[0]) < cx else "right")
                    else:
                        self.assertEqual(witness["entity_id"],oid)
                        self.assertIn(witness["edge_index"],range(len(verts)))
        self.assertEqual(len(observed),depth_count*len(spans))
        self.assertGreater(crosses_disk,0)
        self.assertGreater(crosses_notch,0)
        for row in first["original_circle_split_scan_rows"]:
            self.assertEqual(disk_sides[row],{"left","right"})
        for row,segs in per_row.items():
            self.assertEqual([r[2] for r in segs],list(range(len(segs))))
            by_x=sorted(segs)
            self.assertTrue(all(a[1] < b[0] for a,b in zip(by_x,by_x[1:])))
        self.assertEqual(self.state(),before)
        return first

    def test_measured_role_recipe_now_produces_three_or_four_actual_spans_from_r12_near_far(self):
        for source,disk,origin,mirror,count in (
                (_FORK,(10.,38.,2.),(0.,0.),False,3),
                (_COMB,(10.,52.,2.),(-850001.125,765071.25),True,4)):
            with self.subTest(origin=origin):
                self.setUp()
                args, shape, circle, other=self._source(source,disk,origin,mirror=mirror)
                gap=self.tool("inspect_engraving_round_island_clearance", {
                    key:args[key] for key in ("assignments","draft_hash","pocket_id","region_hash","document_id","expected_revision")
                } | {"island_id":args["island_ids"][0],"cutter_diameter_mm":4.})
                self.assertEqual(gap["gap_vs_cutter"],"greater")
                with patch.object(pocket_cutout_islands,"_forbidden_intervals",
                                  side_effect=AssertionError("float disk chords cannot be evidence")):
                    result=self._prove(args,shape,circle,other,count)
                with self.assertRaises(WorkbenchError) as old:
                    self.c._engraving_region_toolpath_snapshot(**args)
                self.assertEqual(old.exception.code,"SLANTED_POCKET_TOPOLOGY")
                self._reject(args | {"model_hash": "0"*64,"offset":1},"PREVIEW_MISMATCH")
                self.assertTrue(result["scan_witness_hash"])

    def test_existing_single_band_output_remains_identical_and_only_the_specific_wider_error_recovers(self):
        args,_,_,_=self._source(_LEGACY,CIRCLES[0])
        with patch.object(pocket_multispan,"preview_polyline_circle",side_effect=AssertionError("old success")):
            operation,legacy=self.c._engraving_region_toolpath_snapshot(**args)
            page=self.c._page_design_toolpath(operation,legacy,0,100,None)
            self.assertEqual(page,self.tool(_TOOL,args | {"limit":100}))
            self.assertNotIn("raster_variant",page)
        self.setUp()
        args,_,_,_=self._source()
        for code in ("SLANTED_POCKET_TOPOLOGY","TOOLPATH_LIMIT","DEGENERATE_GEOMETRY"):
            with (patch.object(cam,"preview",side_effect=WorkbenchError(code,"not the eligible subtype")),
                  patch.object(pocket_multispan,"preview_polyline_circle",side_effect=AssertionError("wrong error"))):
                self._reject(args | {"limit":1},code)
        self.setUp()
        multis,_,_,_=self._source(second=True)
        with patch.object(pocket_multispan,"preview_polyline_circle",side_effect=AssertionError("two islands not supported")):
            self._reject(multis | {"limit":1},"SLANTED_POCKET_TOPOLOGY")

    def test_circle_to_original_edge_exact_diameter_tangent_and_old_exact_roles_refuse(self):
        for x in (6.,nextafter(6.,inf)):
            with self.subTest(x=x):
                self.setUp()
                args,_,_,_=self._source(disk=(x,38.,2.))
                with patch.object(pocket_multispan,"preview_polyline_circle",side_effect=AssertionError("narrow old result")):
                    self._reject(args | {"limit":1},"POCKET_ISLAND_CLEARANCE")

    def test_late_scan_or_source_change_never_yields_partial_and_ambiguous_circle_rows_reject(self):
        args,_,_,_=self._source()
        base=pocket_multispan.preview_polyline_circle

        def wrong_tail(*a):
            trial,proof=base(*a)
            end=proof["scan_spans"][-1]["end_work_xy_mm"]
            end[0]=nextafter(end[0],inf)
            return trial,proof

        with patch.object(pocket_multispan,"preview_polyline_circle",side_effect=wrong_tail):
            self._reject(args | {"limit":1},"INVALID_TOOLPATH")
        def wrong_tail_source(*a):
            trial, proof = base(*a)
            last = proof["scan_spans"][-1]
            self.assertTrue(all(k["entity_id"] == args["pocket_id"] for k in last["end_sources"]))
            last["end_sources"] = [{"entity_id": args["island_ids"][0], "edge_index": None}]
            return trial, proof

        with patch.object(pocket_multispan, "preview_polyline_circle", side_effect=wrong_tail_source):
            self._reject(args | {"limit": 1}, "INVALID_TOOLPATH")
        self._reject(args | {"recipe_hash":"0"*64},"STALE_ENGRAVING_RECIPE")
        # Exact tangency at a sampled protected chord is not silently turned
        # into an unbroken cut. The original circle disjointness proof is not
        # a substitute for supporting this ambiguous scan event.
        protected=F(4)+F(pocket_multispan.pocket._CLEARANCE_MM)
        with self.assertRaises(WorkbenchError) as tangent:
            pocket_multispan._cut_circle((pocket_multispan.Interval(F(-8),F(8),(0,),(1,)),),
                                         (F(0),F(0),F(2),"test"),protected,
                                         F(2)+F(pocket_multispan.pocket._CLEARANCE_MM),8)
        self.assertEqual(tangent.exception.code,pocket_multispan.PRECISION)
        package=self.c._package_design_toolpath

        def changed(*a,**kw):
            result=package(*a,**kw)
            self.c.move_entities(args["island_ids"],(.125,0.),**self.c.guard())
            return result

        with patch.object(self.c,"_package_design_toolpath",side_effect=changed):
            error=self.tool(_TOOL,args | {"limit":1},error=True)
        self.assertEqual(error["code"],"STALE_DOCUMENT")
        self.assertNotIn("steps",error)


if __name__ == "__main__":
    unittest.main()
