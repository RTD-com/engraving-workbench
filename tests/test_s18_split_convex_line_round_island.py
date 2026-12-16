"""Test imported original rails and CIRCLE with independent finite-segment oracles."""

from collections import defaultdict
from dataclasses import replace
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, pocket_split_convex, pocket_split_convex_round_island as algorithm
from engraving.commands import Commands
from test_engraving_intent import mark
from test_s13_machining_setup import declare
import test_s17_split_convex_line_toolpath as inputs

_TOOL = "preview_convex_line_round_island_toolpath"
_OLD = "preview_convex_line_region_toolpath"
_NEAR = ((0.,0.), (60.,0.), (71.,21.), (52.,46.), (9.,47.), (-6.,20.))
_FAR = ((2.,1.), (62.,4.), (69.,31.), (53.,53.), (14.,48.), (-8.,23.))


def dot(a, b):
    return sum(x*y for x,y in zip(a,b,strict=True))


def sub(a, b):
    return tuple(x-y for x,y in zip(a,b,strict=True))


def cross(a, b):
    return a[0]*b[1]-a[1]*b[0]


def distance_sq(point, a, b):
    vector, displacement = sub(b,a), sub(point,a)
    t = min(F(1), max(F(0), dot(vector,displacement)/dot(vector,vector)))
    return sum((x-t*v)**2 for x,v in zip(displacement,vector,strict=True))


def nonintersecting_segment_distance_sq(a, b, u, v):
    # For disjoint finite segments the nearest witnesses include an endpoint.
    # The separate convex-side assertion excludes edge-crossing before use.
    return min(distance_sq(a,u,v),distance_sq(b,u,v),distance_sq(u,a,b),distance_sq(v,a,b))


class SplitConvexLineRoundIslandTests(unittest.TestCase):
    setUp = inputs.SplitConvexLineToolpathTests.setUp
    tool = inputs.SplitConvexLineToolpathTests.tool
    state = inputs.SplitConvexLineToolpathTests.state
    native = inputs.SplitConvexLineToolpathTests.native

    def import_original(self, *, far):
        base, path = ((575_654.3125,-461_071.1875),_FAR) if far else ((17.125,-21.375),_NEAR)
        sign = -1 if far else 1

        def at(a, b):
            return base[0]+sign*a, base[1]+b

        vertices = [at(*p) for p in path]
        data = ezdxf.new("R12")
        msp = data.modelspace()
        for name in ("原环次序由调用指定", "选择的原圆", "旁路圆"):
            data.layers.new(name)
        for i,(a,b) in enumerate(zip(vertices,vertices[1:]+vertices[:1],strict=True)):
            stored = (b,a) if i%2==0 else (a,b)
            msp.add_line(*stored,dxfattribs={"layer":"原环次序由调用指定"})
        center = at(24.125,22.625)
        msp.add_circle(center,6.875,dxfattribs={"layer":"选择的原圆"})
        msp.add_circle(at(43.,21.),5.,dxfattribs={"layer":"旁路圆"})
        imported = self.workspace / "原线围护和两个独立圆 R12.dxf"
        data.saveas(imported)
        self.assertEqual(self.tool("preflight_dxf",{"path":imported.name})["units"]["error"]["code"],"UNIT_REQUIRED")
        self.tool("import_dxf",{"path":imported.name,"source_unit":"mm",**self.c.guard()})
        rows = self.c.document.drawing.entities
        edges = [dict(entity_id=e.id,reverse=k%2==0) for k,e in enumerate(rows[:-2])]
        if far:
            edges,vertices = edges[2:]+edges[:2],vertices[2:]+vertices[:2]
        island, unrelated = rows[-2].id,rows[-1].id
        self.c.select_entities([unrelated,edges[-1]["entity_id"]])
        self.c.set_contour_roles([mark(edges[0]["entity_id"],"outline"),mark(island,"region"),mark(unrelated,"ignore")],
                                 **self.c.guard())
        return edges,vertices,island,unrelated,center,at(.375,-.625),sign

    def request(self, edges, island_id, origin=(0.,0.), **settings):
        spec = dict(mode=algorithm.MODE, tool_diameter_mm=4.25, stepover_mm=2.625, depth_mm=2.125,
                    max_stepdown_mm=.875, safety_z_mm=4.75, stock_bounds_mm=[-85.,-35.,95.,75.],
                    work_origin_mm=list(origin)) | settings
        return {"edges":edges,"island_id":island_id,"spec":spec,
                "setup":declare(cam.parameters(spec | {"mode":"convex_pocket"}),"original-rim-round-keepout"),
                **self.c.guard()}

    def reject(self, request, code):
        before = self.state()
        refusal = self.tool(_TOOL, request | {"limit":1}, error=True)
        self.assertEqual(refusal["code"],code,refusal)
        self.assertFalse({"steps","model_hash","scan_spans"}.intersection(refusal))
        self.assertEqual(self.state(),before)

    def all_steps(self, request):
        first = page = self.tool(_TOOL,request | {"limit":97})
        self.assertEqual(first,self.c.preview_convex_line_round_island_toolpath(**request,limit=97))
        steps = []
        while True:
            self.assertEqual(page["model_hash"],first["model_hash"])
            self.assertEqual(page["scan_witness_hash"],first["scan_witness_hash"])
            self.assertEqual(page["scan_spans"],first["scan_spans"])
            steps.extend(page["steps"])
            if page["next_offset"] is None:
                return first, steps
            page = self.tool(_TOOL,request | {"offset":page["next_offset"],"limit":97,"model_hash":first["model_hash"]})

    def prove(self, args, report, steps, vertices, center, sign):
        self.assertEqual((report["scope"],report["verification"]),(algorithm.SCOPE,algorithm.VERIFICATION))
        self.assertEqual(report["island_ids"],[args["island_id"]])
        self.assertEqual(report["island"]["type"],"CIRCLE")
        self.assertEqual(report["source_edges"],args["edges"])
        source_ids = [row["entity_id"] for row in args["edges"]] + [args["island_id"]]
        self.assertEqual(report["source"]["entity_ids"],source_ids)
        self.assertEqual(report["outer_winding"],"counterclockwise" if sign==1 else "clockwise")
        self.assertEqual(report["unresolved_process_parameters"],["feed","spindle"])
        for flag in ("writes_files","machine_ready","coverage_verified","supports_export","supports_save","toolpath_exportable"):
            self.assertIs(report[flag],False)
        self.assertTrue(report["residual_material_possible"])
        rows, spans = report["row_count"], report["scan_spans"]
        self.assertEqual(report["span_count_per_layer"],len(spans))
        self.assertTrue(5 < rows < len(spans))
        self.assertEqual(report["depths_mm"],[-.875,-1.75,-2.125])
        self.assertTrue(report["both_sides_of_original_island_scan_rows"])
        self.assertEqual([step["index"] for step in steps],list(range(len(steps))))
        self.assertTrue(all(a["end_mm"]==b["start_mm"] for a,b in zip(steps,steps[1:])))
        self.assertEqual(report["island"]["drawing_center_mm"],list(center))
        self.assertEqual(report["island"]["radius_mm"],6.875)
        ox, oy = args["spec"]["work_origin_mm"]
        radius = F(args["spec"]["tool_diameter_mm"])/2
        combined = radius + F("6.875")
        center_draw = tuple(map(F,center))
        center_work = F(center[0]-ox),F(center[1]-oy)
        drawn = [tuple(map(F,p)) for p in vertices]
        work = [(F(x-ox),F(y-oy)) for x,y in vertices]
        allowed_spacing = F(args["spec"]["stepover_mm"])
        margin = F(report["inward_margin_mm"])
        position_tol = F("0.000000003")
        grouped = defaultdict(list)
        for action in steps:
            self.assertEqual((action["type"],action["entity_id"],action["path_closed"]),("line",source_ids[0],False))
            level,index = action["path_ref"]
            a,b = action["start_mm"],action["end_mm"]
            if action["motion"]=="connect":
                self.assertEqual(a[2],b[2])
                self.assertEqual(a[2],args["spec"]["safety_z_mm"])
                continue
            if action["motion"] in ("approach","retract"):
                self.assertEqual(a[:2],b[:2])
                self.assertEqual(max(a[2],b[2]),args["spec"]["safety_z_mm"])
                continue
            self.assertEqual(action["motion"],"cut")
            self.assertEqual(a[2],b[2])
            self.assertEqual(a[2],report["depths_mm"][level])
            span = spans[index]
            self.assertEqual(span["path_index"],index)
            self.assertEqual((span["start_work_xy_mm"],span["end_work_xy_mm"]),(a[:2],b[:2]))
            yrow = span["scan_row"]
            self.assertEqual(a[0]<b[0],yrow%2==0)
            grouped[level,yrow].append((action,span))
            self.assertEqual(a[1],b[1])
            exact_xy = [(F(p[0])+F(ox),F(p[1])+F(oy)) for p in (a,b)]
            rounded_xy = [(F(p[0]+ox),F(p[1]+oy)) for p in (a,b)]
            represented_xy = [tuple(map(F,p[:2])) for p in (a,b)]
            roundtrip_xy = [(F((p[0]+ox)-ox),F((p[1]+oy)-oy)) for p in (a,b)]
            for (u,v), outline, c in ((exact_xy,drawn,center_draw),(rounded_xy,drawn,center_draw),
                                      (represented_xy,work,center_work),(roundtrip_xy,work,center_work)):
                self.assertGreater(distance_sq(c,u,v),combined**2)
                for edge_a,edge_b in zip(outline,outline[1:]+outline[:1],strict=True):
                    tangent = sub(edge_b,edge_a)
                    self.assertTrue(all(sign*cross(tangent,sub(point,edge_a))>0 for point in (u,v)))
                    self.assertGreater(nonintersecting_segment_distance_sq(u,v,edge_a,edge_b),radius**2)

            for point, limits in zip(exact_xy,(span["start_limits"],span["end_limits"]),strict=True):
                self.assertTrue(limits)
                for limit in limits:
                    if limit["kind"]=="island":
                        self.assertEqual(limit,{"kind":"island","entity_id":args["island_id"]})
                        squared = dot(sub(point,center_draw), sub(point,center_draw))
                        ideal = combined+margin
                    else:
                        i = limit["edge_index"]
                        self.assertEqual(limit,{"kind":"outer_edge","edge_index":i,**args["edges"][i]})
                        tangent = sub(drawn[(i+1)%len(drawn)],drawn[i])
                        d = cross(tangent,sub(point,drawn[i]))
                        squared = d**2/dot(tangent,tangent)
                        ideal = radius+margin
                    self.assertLessEqual((ideal-position_tol)**2,squared)
                    self.assertLessEqual(squared,(ideal+position_tol)**2)

        self.assertEqual(len(grouped),rows*3)
        for level in range(3):
            consecutive_y = [F(grouped[level,i][0][0]["start_mm"][1]) for i in range(rows)]
            self.assertTrue(all(0 < b-a <= allowed_spacing for a,b in zip(consecutive_y,consecutive_y[1:])))
            for row in report["both_sides_of_original_island_scan_rows"]:
                strokes = grouped[level,row]
                self.assertEqual(len(strokes),2)
                expected = ["left_of_island","right_of_island"]
                if row%2:
                    expected.reverse()
                self.assertEqual([s["fragment"] for _,s in strokes],expected)
                for (step, item) in strokes:
                    xs = (step["start_mm"][0],step["end_mm"][0])
                    self.assertTrue(max(xs) < center_work[0] if item["fragment"]=="left_of_island"
                                    else min(xs) > center_work[0])
        gaps = [sum(abs(action["start_mm"][0]-action["end_mm"][0]) for action,_ in grouped[0,row])
                for row in report["both_sides_of_original_island_scan_rows"]]
        self.assertGreater(max(gaps)-min(gaps),0.5,"The nontrivial scan rows should have different observed widths.")

    def test_real_r12_near_ccw_and_mirror_far_cw_at_each_depth(self):
        for far in (False,True):
            with self.subTest(far=far):
                self.c = Commands()
                edges,vertices,island,unrelated,center,origin,sign = self.import_original(far=far)
                args = self.request(edges,island,origin)
                before = self.state()
                report,steps = self.all_steps(args)
                self.prove(args,report,steps,vertices,center,sign)
                self.assertNotIn(unrelated,report["entity_ids"])
                self.assertEqual(self.state(),before)

                another = args | {"edges":edges[1:]+edges[:1]}
                self.assertNotEqual(self.tool(_TOOL,another | {"limit":1})["model_hash"],report["model_hash"])
                self.reject(another | {"offset":1,"model_hash":report["model_hash"]},"PREVIEW_MISMATCH")
                self.reject(args | {"offset":1},"PREVIEW_MISMATCH")
                self.reject(args | {"offset":len(steps)+1,"model_hash":report["model_hash"]},"INVALID_ARGUMENT")
                old = {key:value for key,value in args.items() if key!="island_id"}
                old["spec"] = old["spec"] | {"mode":pocket_split_convex.MODE}
                legacy = self.tool(_OLD,old | {"limit":1})
                self.assertEqual(legacy["island_ids"],[])
                self.assertNotIn("scan_spans",legacy)
                self.assertEqual(legacy["scope"],pocket_split_convex.SCOPE)

    def test_whole_disk_contacts_true_slanted_edge_and_one_ulp_conservative_corridor(self):
        c = self.c
        edges = self.native(((0.,0.),(50.,0.),(63.,25.),(37.,42.),(-5.,34.)))
        # Exact rational threshold at the horizontal source edge.
        required = F(5.) + F(4.25) + 2*F(0.000001)
        rounded = float(required)
        low = rounded if F(rounded)<=required else nextafter(rounded,-inf)
        high = nextafter(low,inf)
        self.assertTrue(F(low)<=required<F(high))
        for y, expected in ((5.,"POCKET_ISLAND_OUTSIDE"),(nextafter(5.,inf),"POCKET_CLEARANCE"),(low,"POCKET_CLEARANCE")):
            island = c.create_circle((25.,y),5.,**c.guard())["entity_id"]
            self.reject(self.request(edges,island),expected)
        valid = c.create_circle((25.,high),5.,**c.guard())["entity_id"]
        current = self.tool(_TOOL,self.request(edges,valid) | {"limit":1})
        self.assertTrue(current["steps"])
        self.assertTrue(current["both_sides_of_original_island_scan_rows"])
        diagonal_rim = self.native(((0.,0.),(40.,0.),(10.,30.)))
        outside_diagonal_only = c.create_circle((29.,12.),.875,**c.guard())["entity_id"]
        self.reject(self.request(diagonal_rim,outside_diagonal_only),"POCKET_ISLAND_OUTSIDE")

    def test_circle_between_rows_never_claims_true_two_sided_witness(self):
        c = self.c
        edges = self.native(((0.,0.),(58.,0.),(65.,30.),(40.,51.),(-5.,42.)))
        spare = c.create_circle((27.,22.),.5,**c.guard())["entity_id"]
        old = {key:value for key,value in self.request(edges,spare).items() if key!="island_id"}
        old["spec"]["mode"] = pocket_split_convex.MODE
        page = self.tool(_OLD,old | {"limit":100})
        cuts = [s for s in page["steps"] if s["motion"]=="cut" and s["path_ref"][0]==0]
        self.assertGreater(len(cuts),10)
        # Real baseline grid misses the entire original circle band.
        # Buffer-only split rows are not original two-sided witnesses.
        midpoint = (cuts[4]["start_mm"][1]+cuts[5]["start_mm"][1])/2
        target = c.create_circle((24.,midpoint),.03125,**c.guard())["entity_id"]
        self.reject(self.request(edges,target),"POCKET_CLEARANCE")

    def test_refuse_bad_late_cut_wrong_shape_role_and_unrepresentable_geometry(self):
        c = self.c
        edges,_,island,unrelated,_,origin,_ = self.import_original(far=False)
        args = self.request(edges,island,origin)
        self.reject(args | {"island_id":edges[-1]["entity_id"]},"INVALID_ARGUMENT")
        self.reject(args | {"island_id":unrelated},"INVALID_SPLIT_CONVEX_ROUND_ISLAND_SOURCE")
        tail = edges[-1] | {"reverse":not edges[-1]["reverse"]}
        self.reject(args | {"edges":edges[:-1]+[tail]},"INVALID_CONVEX_LINE_CHAIN")
        fake = c.create_line((41.,-7.),(43.,-5.),**c.guard())["entity_id"]
        self.reject(args | c.guard() | {"island_id":fake},"POCKET_ISLAND_TYPE")
        args |= c.guard()
        self.reject(self.request(edges,island,origin,stepover_mm=.001),"TOO_COMPLEX")
        self.reject(args | {"setup":args["setup"] | {"stock":args["setup"]["stock"] | {"thickness_mm":2.125}}},
                    "INVALID_CONTOUR_DEPTH")
        for request in (args | {"island_ids":[island]}, args | {"spec":args["spec"] | {"feed_mm_min":72.}},
                        args | {"spec":{k:v for k,v in args["spec"].items() if k!="work_origin_mm"}}):
            with self.assertRaises(ToolError):
                self.tool(_TOOL,request)
        legacy = self.tool("cam_preview",c.guard() | {"entity_ids":[*[e["entity_id"] for e in edges],island],
                                                        "spec":args["spec"] | {"mode":"convex_pocket"}},error=True)
        self.assertEqual(legacy["code"],"CONVEX_POCKET_SELECTION")
        package = c._package_design_toolpath

        def corrupt_end(*a,**kw):
            path,report = package(*a,**kw)
            tail = path.steps[-1]
            tail = replace(tail,end=(*tail.end[:2],tail.end[2]+.125))
            return replace(path,steps=path.steps[:-1]+(tail,)),report

        with patch.object(c,"_package_design_toolpath",side_effect=corrupt_end):
            self.reject(args,"INVALID_TOOLPATH")
        circle_layer = c.get_entity(c.document.id,island)["layer"]
        c.update_layer(circle_layer,locked=True,**c.guard())
        self.reject(args,"STALE_DOCUMENT")
        self.reject(args | c.guard(),"INVALID_SPLIT_CONVEX_ROUND_ISLAND_SOURCE")
        c.undo(**c.guard())
        lossy = self.native(((nextafter(.5,inf),0.),(57.,1.),(55.,34.),(2.,30.)))
        target = c.create_circle((27.,16.),2.,**c.guard())["entity_id"]
        self.reject(self.request(lossy,target,(700_000.,0.),stock_bounds_mm=[-700_010.,-10.,-699_915.,45.]),
                    "CONVEX_LINE_PROFILE_PRECISION")

    def test_late_document_change_rejects_and_no_choice_from_other_circles(self):
        c = self.c
        edges,_,island,_,_,origin,_ = self.import_original(far=True)
        args = self.request(edges,island,origin)
        before_files = self.state()[-1]
        verified = algorithm.verify_packaged

        def change(*a,**kw):
            verified(*a,**kw)
            c.create_circle((origin[0],origin[1]),.875,**c.guard())

        with patch.object(algorithm,"verify_packaged",side_effect=change):
            error = self.tool(_TOOL,args | {"limit":1},error=True)
        self.assertEqual(error["code"],"STALE_DOCUMENT")
        self.assertNotIn("steps",error)
        self.assertEqual(before_files,self.state()[-1])
        self.assertFalse(c.document.drawing.cam_operations)


if __name__ == "__main__":
    unittest.main()
