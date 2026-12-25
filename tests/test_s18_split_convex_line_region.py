"""Genuine imported split LINEs, complete independent half-plane oracle and registered MCP."""

from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, pocket_split_convex
from engraving.commands import Commands
from test_engraving_intent import mark
from test_s13_machining_setup import declare
import test_s17_split_convex_line_toolpath as split

_TOOL = "preview_convex_line_region_toolpath"
_TRIANGLE = ((1.5, 2.), (34., 5.), (12., 31.))
_PENTAGON = ((0., 0.), (35., 2.), (44., 19.), (28., 33.), (-6., 17.))


class SplitConvexLineRegionTests(unittest.TestCase):
    support = split.SplitConvexLineToolpathTests
    setUp = support.setUp
    tool = support.tool
    state = support.state
    native = support.native
    fixture = support.fixture

    def request(self, edges, origin=(0.,0.), **options):
        spec = dict(mode="convex_pocket", tool_diameter_mm=3.75, stepover_mm=2.25, depth_mm=2.375,
                    max_stepdown_mm=.875,safety_z_mm=4.25,stock_bounds_mm=[-64.,-42.,60.,55.],work_origin_mm=list(origin)) | options
        return {"edges":edges, "spec":spec, "setup":declare(cam.parameters(spec), "split-rim"), **self.c.guard()}

    def reject(self, args, code):
        before = self.state()
        result = self.tool(_TOOL, args, error=True)
        self.assertEqual(result["code"], code, result)
        self.assertFalse({"steps", "model_hash", "scan_rows"} & result.keys())
        self.assertEqual(self.state(), before)

    def bundle(self, args, max_page=27):
        first = self.tool(_TOOL, args | {"limit": max_page})
        self.assertEqual(first, self.c.preview_convex_line_region_toolpath(**args,limit=max_page))
        page, steps = first, []
        while True:
            self.assertEqual(page["model_hash"],first["model_hash"])
            self.assertEqual(page["scan_rows"],first["scan_rows"])
            steps += page["steps"]
            if page["next_offset"] is None:
                return first, steps
            page = self.tool(_TOOL,args | {"offset":page["next_offset"],"limit":max_page,"model_hash":first["model_hash"]})

    def prove(self, report, steps, vertices, sign, args):
        spec = args["spec"]
        self.assertEqual(report["scope"],pocket_split_convex.SCOPE)
        self.assertEqual(report["verification"],pocket_split_convex.VERIFICATION)
        self.assertEqual(report["source_edges"], args["edges"])
        ids = [edge["entity_id"] for edge in args["edges"]]
        self.assertEqual(report["entity_ids"], ids)
        self.assertEqual(report["source"]["entity_ids"], ids)
        self.assertEqual(report["boundary_path_anchor_id"], ids[0])
        self.assertEqual(report["island_ids"], [])
        self.assertEqual(report["outer_winding"], "clockwise" if sign < 0 else "counterclockwise")
        self.assertTrue(report["residual_material_possible"])
        self.assertFalse(any(report[key] for key in ("coverage_verified","machine_ready","writes_files","toolpath_exportable")))
        self.assertEqual(report["unresolved_process_parameters"],["feed","spindle"])
        rows = report["row_count"]
        self.assertGreater(rows, 5)
        self.assertEqual([r["scan_row"] for r in report["scan_rows"]], list(range(rows)))
        self.assertEqual(len(steps), 4*rows*3 - 1)
        self.assertEqual([row["index"] for row in steps], list(range(len(steps))))
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a,b in zip(steps,steps[1:])))
        ox, oy = spec["work_origin_mm"]
        radius = F(spec["tool_diameter_mm"])/2
        offset_len = radius + F.from_float(report["inward_margin_mm"])
        stock = list(map(F,spec["stock_bounds_mm"]))
        max_spacing = F(spec["stepover_mm"])
        drawn = [(F(x), F(y)) for x,y in vertices]
        work = [(F(x-ox),F(y-oy)) for x,y in vertices]
        for row in steps:
            self.assertEqual(row["entity_id"],ids[0])
            self.assertEqual(row["type"],"line")
            self.assertFalse(row["path_closed"])
            if row["motion"] == "connect":
                self.assertEqual(row["start_mm"][2],spec["safety_z_mm"])
                self.assertEqual(row["end_mm"][2],spec["safety_z_mm"])
            elif row["motion"] in ("approach","retract"):
                self.assertEqual(row["start_mm"][:2],row["end_mm"][:2])
                self.assertEqual(max(row["start_mm"][2],row["end_mm"][2]),spec["safety_z_mm"])
        for level,z in enumerate((-.875,-1.75,-2.375)):
            ys = [[], [], []]
            widths = []
            cuts = [row for row in steps if row["path_ref"][0] == level and row["motion"] == "cut"]
            self.assertEqual(len(cuts),rows)
            for i, cut in enumerate(cuts):
                self.assertEqual(cut["path_ref"],[level,i])
                a,b = cut["start_mm"],cut["end_mm"]
                self.assertEqual((a[1],a[2],b[2]),(b[1],z,z))
                self.assertEqual(a[0]<b[0], i%2==0)
                widths.append(abs(a[0]-b[0]))
                binding = report["scan_rows"][i]
                for endpoint,key in ((a,"start_edge_indices"),(b,"end_edge_indices")):
                    ex, ey = F(endpoint[0])+F(ox),F(endpoint[1])+F(oy)
                    for j in binding[key]:
                        (x,y),(u,v) = drawn[j], drawn[(j+1)%len(drawn)]
                        dx,dy = u-x,v-y
                        dot = sign*(dx*(ey-y)-dy*(ex-x))
                        d2 = dot**2/(dx**2+dy**2)
                        tol = F("0.000000003")
                        self.assertLessEqual((offset_len-tol)**2,d2)
                        self.assertLessEqual(d2,(offset_len+tol)**2)
                for frame_index, (points, perimeter) in enumerate((
                    ([(F(v[0])+F(ox), F(v[1])+F(oy)) for v in (a,b)], drawn),
                    ([(F(v[0]+ox), F(v[1]+oy)) for v in (a,b)], drawn),
                    ([(F(v[0]), F(v[1])) for v in (a,b)], work),
                )):
                    self.assertEqual(points[0][1],points[1][1])
                    ys[frame_index].append(points[0][1])
                    for t in (F(0),F(1,3),F(1)):
                        x,y = [(1-t)*a+t*b for a,b in zip(*points,strict=True)]
                        if frame_index == 2:
                            self.assertTrue(stock[0] <= x <= stock[2] and stock[1] <= y <= stock[3])
                        for (ax,ay),(bx,by) in zip(perimeter,perimeter[1:]+perimeter[:1],strict=True):
                            dx,dy=bx-ax,by-ay
                            signed=sign*(dx*(y-ay)-dy*(x-ax))
                            self.assertGreater(signed,0)
                            self.assertGreater(signed**2,radius**2*(dx**2+dy**2))
            for lane in ys:
                self.assertTrue(all(0 < b-a <= max_spacing for a,b in zip(lane,lane[1:])))
            self.assertGreater(max(widths)-min(widths), 4.0, "Do not accept a constant bounding-box scan.")

    def test_real_r12_nonspecial_slopes_near_and_far_mirrored_registered_tools(self):
        for shape, anchor, mirror in ((_TRIANGLE, (12.125,-22.5), False),
                                      (_PENTAGON, (547_381.375,-479_438.875), True)):
            with self.subTest(shape=shape):
                self.c = Commands()
                c = self.c
                edges, vertices = self.fixture(shape, anchor, mirror=mirror)
                # The preview selection/closed order cannot come from import order or selection.
                if mirror:
                    edges, vertices = edges[2:]+edges[:2], vertices[2:]+vertices[:2]
                unrelated = c.create_circle(anchor, .375, **c.guard())["entity_id"]
                c.select_entities([unrelated, edges[-1]["entity_id"]])
                c.set_contour_roles([mark(edges[0]["entity_id"],"outline"),
                                     mark(edges[-1]["entity_id"],"region")], **c.guard())
                args = self.request(edges, (anchor[0]-.375,anchor[1]+.625))
                before = self.state()
                result, steps = self.bundle(args)
                self.prove(result, steps, vertices, -1 if mirror else 1,args)
                self.assertEqual(self.state(),before)
                self.assertEqual(c.document.drawing.cam_operations,())
                self.assertNotIn(unrelated,result["source"]["entity_ids"])
                rotated_args = args | {"edges": edges[1:]+edges[:1]}
                rotated = self.tool(_TOOL, rotated_args | {"limit":1})
                self.assertEqual(rotated["scope"],result["scope"])
                self.assertNotEqual(rotated["model_hash"],result["model_hash"])
                self.reject(rotated_args | {"offset":1,"model_hash":result["model_hash"]},"PREVIEW_MISMATCH")
                wrong = self.tool("cam_preview", c.guard() | {"entity_ids":result["entity_ids"],"spec":args["spec"]},
                                  error=True)
                self.assertEqual(wrong["code"],"CONVEX_POCKET_SELECTION")

    def test_bad_last_edge_role_gap_collapse_exact_stock_and_maximum_budget_fail_closed(self):
        c = self.c
        correct, _ = self.fixture(_PENTAGON)
        # The import replaced the old drawing; build another native shape without altering the linked rim.
        mistaken = self.native(_TRIANGLE)
        args = self.request(correct)
        last = correct[-1]
        late_gap = correct[:-1]+[last | {"reverse": not last["reverse"]}]
        self.reject(args | {"edges":late_gap,"limit":1},"INVALID_CONVEX_LINE_CHAIN")
        self.reject(args | {"edges":correct[:-1]+[mistaken[1]],"limit":1},"INVALID_CONVEX_LINE_CHAIN")
        self.reject(args | {"edges":correct[:-1]+[correct[0]],"limit":1},"INVALID_ARGUMENT")
        cut = c.create_circle((12.5,8.),1.5,**c.guard())["entity_id"]
        args |= c.guard()
        self.reject(args | {"edges":correct[:-1]+[dict(entity_id=cut,reverse=False)],"limit":1},"UNSUPPORTED_CONVEX_LINE_PROFILE")
        old = c.get_entity(c.document.id,last["entity_id"])["layer"]
        c.update_layer(old,locked=True,**c.guard())
        self.reject(args | c.guard() | {"limit":1},"INVALID_SPLIT_CONVEX_POCKET_SOURCE")
        c.undo(**c.guard())
        c.set_contour_roles([mark(last["entity_id"],"on_line")],**c.guard())
        self.reject(args | c.guard() | {"limit":1},"INVALID_SPLIT_CONVEX_POCKET_SOURCE")
        c.undo(**c.guard())
        self.reject(args | {"limit":1},"STALE_DOCUMENT")
        args |= c.guard()
        self.reject(args | {"offset":1},"PREVIEW_MISMATCH")
        self.reject(args | {"offset":999,"model_hash":self.tool(_TOOL,args | {"limit":1})["model_hash"]},"INVALID_ARGUMENT")
        chamfer = self.native(((0.,0.),(22.,0.),(24.,2.),(24.,16.),(0.,16.)))
        self.assertTrue(self.tool(_TOOL,self.request(chamfer,tool_diameter_mm=6.) | {"limit":1})["steps"])
        self.reject(self.request(chamfer,tool_diameter_mm=8.) | {"limit":1},"OFFSET_COLLAPSE")
        full_stock = self.request(correct,stock_bounds_mm=[-64.,-42.,44.,55.])
        self.assertTrue(self.tool(_TOOL,full_stock | {"limit":1})["steps"])
        small = self.request(correct,stock_bounds_mm=[-64.,-42.,nextafter(44.,-inf),55.])
        self.reject(small | {"limit":1},"SETUP_OUT_OF_STOCK")
        self.reject(self.request(correct,stepover_mm=.001) | {"limit":1},"TOO_COMPLEX")
        shifted = (1_125_000.,6.25)
        far = self.native(tuple((shifted[0]+x,shifted[1]+y) for x,y in _TRIANGLE))
        self.reject(self.request(far,shifted) | {"limit":1},"CONVEX_LINE_PROFILE_PRECISION")
        # The original LINEs close exactly, but an actual subtraction and addition
        # at this allowed work origin lose the low bit of the first input vertex.
        lossy = self.native(((nextafter(_TRIANGLE[0][0], inf),_TRIANGLE[0][1]),*_TRIANGLE[1:]))
        distant_frame = self.request(lossy,(703_122.5,0.),stock_bounds_mm=[-703_160.,-40.,-703_060.,55.])
        self.reject(distant_frame | {"limit":1},"CONVEX_LINE_PROFILE_PRECISION")
        gap = [(a,b) for a,b in zip(_TRIANGLE,_TRIANGLE[1:]+_TRIANGLE[:1],strict=True)]
        gap[-1] = gap[-1][0], (nextafter(gap[-1][1][0], inf), gap[-1][1][1])
        gapped = [dict(entity_id=c.create_line(a,b,**c.guard())["entity_id"],reverse=False) for a,b in gap]
        self.reject(self.request(gapped) | {"limit":1},"INVALID_CONVEX_LINE_CHAIN")

    def test_completed_calculation_still_refuses_a_late_document_revision(self):
        c = self.c
        edges = self.native(_PENTAGON)
        args = self.request(edges)
        old_files = self.state()[-1]
        build = pocket_split_convex.preview

        def after_math(*parts):
            result = build(*parts)
            c.create_line([52.,24.],[54.,29.],**c.guard())
            return result

        with patch.object(pocket_split_convex, "preview", side_effect=after_math):
            error = self.tool(_TOOL, args | {"limit":1}, error=True)
        self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertFalse({"steps","scan_rows","model_hash"} & error.keys())
        self.assertEqual(c.document.drawing.cam_operations, ())
        self.assertEqual(old_files,self.state()[-1])

    def test_explicit_setup_schema_unknown_fields_and_virtual_clear_depth(self):
        edges=self.native(_TRIANGLE)
        args=self.request(edges)
        before=self.state()
        for req in (args | {"island_ids":[]}, args | {"spec":args["spec"] | {"spindle_rpm":1200.}},
                    args | {"spec":{k:v for k,v in args["spec"].items() if k!="work_origin_mm"}}):
            with self.assertRaises(ToolError):
                self.tool(_TOOL,req)
            self.assertEqual(self.state(),before)
        spec=args["spec"]
        setup=args["setup"]
        self.reject(args | {"setup":setup | {"stock": setup["stock"] | {"thickness_mm":spec["depth_mm"]}}},
                    "INVALID_CONTOUR_DEPTH")
        wrong=setup | {"frame":setup["frame"] | {"origin_drawing_xy_mm":[.125,0.]}}
        self.reject(args | {"setup":wrong},"INVALID_MACHINING_SETUP")
        thin=self.request(edges,depth_mm=.6,max_stepdown_mm=.2)
        cuts=self.bundle(thin, max_page=52)[1]
        levels={row["path_ref"][0]:F(row["end_mm"][2]) for row in cuts if row["motion"]=="cut"}
        self.assertEqual(list(levels.values())[-1],-F(.6))
        self.assertTrue(all(0<a-b<=F(.2) for a,b in zip([F(0),*levels.values()],levels.values())))
        self.assertEqual(self.state(),before)
