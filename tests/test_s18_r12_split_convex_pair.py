"""Synthetic authored R12 to one real trace and one independent original-rail S18 lane."""

from copy import deepcopy
from fractions import Fraction as F
import json
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_recipe, pocket_split_convex
from engraving.commands import Commands
import test_s18_r12_l_recipe_pair as registered
import test_s18_split_convex_line_region as core

_KIND = "split_convex_line_pocket"
_PREPARE = "prepare_engraving_recipe_pair"
_PREVIEW = "preview_engraving_recipe_pair"


class R12SplitConvexPairTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = core.SplitConvexLineRegionTests.state

    def fixture(self, *, mirror=False):
        origin = (565_475.375, -471_682.125) if mirror else (18.125, -14.75)
        outline = ((0., 0.), (28., 3.), (38., 24.), (16., 35.), (-5., 19.)) if mirror else (
                   (1., 0.), (31., 5.), (13., 29.))

        def at(x,y):
            return origin[0]+(-x if mirror else x), origin[1]+y

        points = tuple(at(*vertex) for vertex in outline)
        model = ezdxf.new("R12")
        shape = model.modelspace()
        for name in ("closed trace would be wrong", "Arc negative", "Native Arc", *(f"old rail {i}" for i in range(len(points)))):
            model.layers.new(name)
        shape.add_arc(at(-51.,9.), 2.625, 341., 62., dxfattribs={"layer":"Native Arc"})
        shape.add_polyline2d([(*at(-62.,16.),-.625),(*at(-52.,20.),0.)], format="xyb",
                             dxfattribs={"layer":"Arc negative"})
        shape.add_circle(at(13.,8.),.5,dxfattribs={"layer":"closed trace would be wrong"})
        for i in reversed(range(len(points))):
            a,b = points[i],points[(i+1)%len(points)]
            if not i%2:
                a,b = b,a
            shape.add_line(a,b,dxfattribs={"layer":f"old rail {i}"})
        path = self.workspace / "独立双道 R12.dxf"
        model.saveas(path)
        self.assertEqual(self.tool("preflight_dxf",{"path":path.name})["units"]["error"]["code"],"UNIT_REQUIRED")
        self.tool("import_dxf", {"path":path.name,"source_unit":"mm",**self.c.guard()})
        by_layer = {row["layer"]:row["id"] for row in self.c.list_entities(**self.c.guard())["entities"]}
        edges = [{"entity_id":by_layer[f"old rail {i}"],"reverse":not bool(i%2)} for i in range(len(points))]
        if mirror:
            edges, points = edges[2:]+edges[:2], points[2:]+points[:2]
        trace = [by_layer["Native Arc"], by_layer["Arc negative"]]

        def recipe(kind, label, origin, bounds, diameter, *, region=False):
            sources = dict.fromkeys(("mode","depth_mm","max_stepdown_mm","safety_z_mm","stock","tool","frame",
                                     "stepover_mm" if region else "compensation"), "operator_confirmed")
            return {"mode":kind,"units":"mm","depth_mm":2.625 if region else 1.125,
                    "max_stepdown_mm":1.125 if region else .625,"safety_z_mm":4.125 if region else 3.5,
                    "stock":{"stock_id":f"blank-{label}","bounds_work_mm":bounds,"thickness_mm":7.25},
                    "tool":{"tool_id":f"flat-{label}","diameter_mm":diameter,"kind":"flat_end"},
                    "frame":{"frame_id":f"xy-{label}","origin_drawing_xy_mm":list(origin),
                             "xy_axes":"drawing_xy_aligned","z_zero":"stock_top"},
                    "sources":sources}
        trace_config = recipe("on_line","trace",at(-48.,12.),[-30.,-31.,32.,29.],1.25) | {
            "entity_ids":trace, "compensation":"none"}
        rim_config = recipe(_KIND,"rim",at(.125,-1.375),[-59.,-38.,56.,54.],3.75,region=True) | {
            "stepover_mm":2.125, "feed_mm_min":103.5}
        operations = [{"kind":"on_line","recipe":trace_config},{"kind":_KIND,"edges":edges,"recipe":rim_config}]
        if mirror:
            operations.reverse()
        assignments = [{"entity_id":k,"role":"on_line","endpoint_intent":"keep"} for k in trace] + [
            {"entity_id":row["entity_id"],"role":"pocket","endpoint_intent":"keep"} for row in reversed(edges)]
        hold = by_layer["closed trace would be wrong"]
        return dict(assignments=assignments,operations=operations,**self.c.guard()),points,hold

    def deny(self, request, code):
        before = self.state()
        failure = self.tool(_PREVIEW,request,error=True)
        self.assertEqual(failure["code"],code,failure)
        self.assertNotIn("page",failure)
        self.assertNotIn("batch_hash",failure)
        self.assertEqual(before,self.state())
        return failure

    def prepare(self, declaration):
        with (patch.object(self.c,"_convex_line_region_toolpath_snapshot",side_effect=AssertionError("准备不计算")),
              patch.object(self.c,"_engraving_recipe_toolpath_snapshot",side_effect=AssertionError("准备不计算"))):
            ready = self.tool(_PREPARE,declaration)
        self.assertEqual(ready["status"],"ready_for_preview",ready)
        self.assertFalse(ready["toolpath_generated"])
        self.assertEqual(ready["handoff"],json.loads(ready["handoff_json"]))
        self.assertEqual(set(ready["handoff"]),{"assignments","draft_hash","operations","document_id","expected_revision"})
        return ready["handoff"]

    def read_lane(self, handoff, whole, index):
        request = handoff | {"operation_index":index,"batch_hash":whole["batch_hash"],"limit":46}
        first = self.tool(_PREVIEW,request)
        self.assertEqual(first,self.c.preview_engraving_recipe_pair(**request))
        cursor,total = first,[]
        while True:
            page = cursor["page"]
            self.assertEqual(cursor["batch_hash"],whole["batch_hash"])
            self.assertEqual(cursor["operations"][index]["model_hash"],page["model_hash"])
            total += page["steps"]
            if page["next_offset"] is None:
                return total
            cursor = self.tool(_PREVIEW,request | {"offset":page["next_offset"]})

    def positive(self, mirror):
        c = self.c
        declaration,points,hold = self.fixture(mirror=mirror)
        rim_at, trace_at = (0,1) if mirror else (1,0)
        rim = declaration["operations"][rim_at]
        edges = rim["edges"]
        ids = [row["entity_id"] for row in edges]
        c.select_entities([hold,ids[-1]])
        before = self.state()
        handoff = self.prepare(declaration)
        self.assertEqual(handoff["operations"][rim_at]["edges"],edges)
        self.assertNotIn("pocket_id",handoff["operations"][rim_at])
        first = self.tool(_PREVIEW,handoff | {"limit":1})
        self.assertFalse(first["machine_ready"] or first["supports_save"] or first["supports_export"]
                         or first["inter_operation_motions_generated"])
        self.assertEqual(first["same_declared_context"],{"stock":False,"tool":False,"frame":False})
        reports = first["operations"]
        self.assertEqual([r["kind"] for r in reports],[op["kind"] for op in declaration["operations"]])
        region = reports[rim_at]
        self.assertEqual(region["scope"],pocket_split_convex.SCOPE)
        self.assertEqual(region["source_edges"],edges)
        self.assertEqual(region["source"]["entity_ids"],ids)
        self.assertEqual(region["entity_ids"],ids)
        self.assertEqual(region["boundary_path_anchor_id"],ids[0])
        self.assertNotIn("pocket_id",region)
        self.assertEqual(region["machine_parameters"],{"feed_mm_min":103.5,"spindle_rpm":None})
        self.assertEqual(region["unresolved_process_parameters"],["feed","spindle"])
        self.assertFalse(region["coverage_verified"] or region["toolpath_exportable"])
        self.assertEqual(region["split_convex_pair_witness_hash"],engraving_recipe.split_convex_witness_hash(region))
        trace = reports[trace_at]
        self.assertEqual(trace["source"]["entity_ids"],declaration["operations"][trace_at]["recipe"]["entity_ids"])
        for i,report in enumerate(reports):
            recipe = declaration["operations"][i]["recipe"]
            for key in ("tool","stock","frame"):
                self.assertEqual(report[key],recipe[key])
        rim_steps = self.read_lane(handoff,first,rim_at)
        trace_steps = self.read_lane(handoff,first,trace_at)
        self.assertEqual(first["step_count"],len(trace_steps)+len(rim_steps))
        arcs = [motion for motion in trace_steps if motion["motion"]=="cut" and motion["type"]=="arc"]
        self.assertGreater(len(arcs),2)
        self.assertEqual({arc["sweep_deg"]<0 for arc in arcs},{True,False})
        for arc in arcs:
            self.assertGreater(arc["radius_mm"],0)
            self.assertIsNotNone(arc["center_mm"])
            self.assertNotIn(arc["entity_id"],ids)
        ox,oy = map(F,region["frame"]["origin_drawing_xy_mm"])
        r2 = (F(region["tool"]["diameter_mm"])/2)**2
        rows = set()
        wind = -1 if mirror else 1
        for motion in rim_steps:
            self.assertEqual((motion["type"],motion["entity_id"]),("line",ids[0]))
            if motion["motion"] == "connect":
                self.assertEqual(motion["start_mm"][2],rim["recipe"]["safety_z_mm"])
                self.assertEqual(motion["end_mm"][2],rim["recipe"]["safety_z_mm"])
            if motion["motion"] != "cut":
                continue
            z, row = motion["path_ref"]
            rows.add((z,row))
            self.assertEqual(region["scan_rows"][row]["scan_row"],row)
            for x,y,_ in (motion["start_mm"], motion["end_mm"]):
                X,Y = F(x)+ox,F(y)+oy
                for (ax,ay),(bx,by) in zip(points,points[1:]+points[:1],strict=True):
                    dx,dy=F(bx)-F(ax),F(by)-F(ay)
                    cross = wind*(dx*(Y-F(ay))-dy*(X-F(ax)))
                    self.assertGreater(cross,0)
                    self.assertGreater(cross**2,r2*(dx**2+dy**2))
        self.assertEqual(rows,{(layer,row) for layer in range(3) for row in range(region["row_count"])})
        self.assertEqual(before,self.state())

    def test_true_near_r12_both_arc_signs_and_independent_rim(self):
        self.positive(False)

    def test_true_mirrored_far_r12_reverse_lane_order_and_sources(self):
        self.positive(True)

    def test_no_default_roles_wrong_order_stale_and_bad_late_lane_never_return_trace(self):
        declaration,_,hold = self.fixture(mirror=False)
        c=self.c
        handoff=self.prepare(declaration)
        old=self.tool(_PREVIEW,handoff | {"limit":1})
        good=declaration["operations"][1]
        linked=good["edges"][-1]["entity_id"]
        for i, edit in enumerate((
            lambda args: args["assignments"].__setitem__(-1,args["assignments"][-1] | {"role":"hold"}),
            lambda args: args["assignments"].append({"entity_id":hold,"role":"island","endpoint_intent":"keep"}),
            lambda args: args["assignments"].append({"entity_id":hold,"role":"pocket","endpoint_intent":"keep"}),
            lambda args: args["assignments"].__setitem__(-1,args["assignments"][-1] | {
                "endpoint_intent":"preview_close","max_gap_mm":.25}),
            lambda args: args["operations"][0]["recipe"]["entity_ids"].append(linked),
            lambda args: args["operations"][1]["edges"].reverse(),
            lambda args: args["operations"][1]["edges"][-1].update(reverse=not good["edges"][-1]["reverse"]),
        )):
            with self.subTest(case=i):
                bad=deepcopy(declaration)
                edit(bad)
                stopped=self.tool(_PREPARE,bad)
                self.assertEqual(stopped["status"],"blocked",stopped)
                self.assertIsNone(stopped["handoff"])
                self.assertFalse(stopped["toolpath_generated"])
        rotated=deepcopy(handoff)
        rotated["operations"][1]["edges"]=good["edges"][1:]+good["edges"][:1]
        self.deny(rotated | {"limit":1},"STALE_ENGRAVING_REGION")
        wrong_hash=deepcopy(handoff)
        wrong_hash["operations"][1]["recipe_hash"]="f"*64
        self.deny(wrong_hash | {"limit":1},"STALE_ENGRAVING_RECIPE")
        swapped=handoff | {"operations":list(reversed(handoff["operations"]))}
        self.deny(swapped | {"limit":1,"batch_hash":old["batch_hash"]},"PREVIEW_MISMATCH")

        a=deepcopy(declaration)
        a["operations"][1]["recipe"]["tool"]["diameter_mm"]=96.
        too_big=self.prepare(a)
        with patch.object(c,"_engraving_recipe_toolpath_snapshot",wraps=c._engraving_recipe_toolpath_snapshot) as trace:
            blocked=self.deny(too_big | {"limit":1},"OFFSET_COLLAPSE")
            self.assertIn("第 2 道",blocked["message"])
            trace.assert_called_once()
        args=deepcopy(declaration)
        del args["operations"][1]["recipe"]["stepover_mm"]
        missing=self.tool(_PREPARE,args)
        self.assertEqual(missing["status"],"incomplete")
        self.assertEqual(missing["operations"][1]["missing_fields"],["stepover_mm"])
        self.assertIsNone(missing["handoff"])
        raw=c._convex_line_region_toolpath_snapshot
        def bad_scan(*parts):
            operation, report=raw(*parts)
            report["scan_rows"][-1]["end_edge_indices"]=[len(good["edges"])]
            return operation,report
        with patch.object(c,"_convex_line_region_toolpath_snapshot",side_effect=bad_scan):
            self.deny(handoff | {"limit":1},"PREVIEW_MISMATCH")

        layer=c.get_entity(c.document.id,linked)["layer"]
        c.update_layer(layer,locked=True,**c.guard())
        self.deny(handoff | {"limit":1},"STALE_DOCUMENT")
        denied=self.tool(_PREPARE,declaration | c.guard())
        self.assertEqual(denied["operations"][1]["issues"][0]["code"],"ENGRAVING_RECIPE_TARGET")
        self.assertIsNone(denied["handoff"])
        c.undo(**c.guard())
        renewed=self.prepare(declaration | c.guard())
        self.deny(renewed | {"limit":1,"batch_hash":old["batch_hash"]},"PREVIEW_MISMATCH")

    def test_restrict_old_consumers_and_no_aliased_frozen_sources(self):
        declaration,_,_=self.fixture()
        c=self.c
        handoff=self.prepare(declaration)
        old=self.tool(_PREVIEW,handoff | {"limit":1})
        before=self.state()
        bogus=deepcopy(declaration)
        bogus["operations"][1]["pocket_id"]=bogus["operations"][1]["edges"][0]["entity_id"]
        with self.assertRaises(ToolError):
            self.tool(_PREPARE,bogus)
        for name,args in (
            ("capture_engraving_recipe_pair_preset",{"handoff":handoff,**c.guard()}),
            ("inspect_engraving_recipe_pair_eng_requirements",handoff | {"batch_hash":old["batch_hash"]}),
            ("confirm_project_recipe_pair_plan",dict(name="不归档",handoff=handoff,batch_hash=old["batch_hash"],
                                                    confirmed=True,**c.guard())),
        ):
            with self.assertRaises(ToolError):
                self.tool(name,args)
        self.assertEqual(self.tool("inspect_project_recipe_pair_plan",c.guard())["status"],"empty")
        f=c._engraving_recipe_pair_snapshot(**handoff)
        page=c._page_engraving_recipe_pair(f,0,0,1,None)
        page["operations"][1]["scan_rows"][-1]["end_edge_indices"]=[-1]
        again=c._page_engraving_recipe_pair(f,0,0,1,None)
        self.assertEqual(again,old)
        real=c._engraving_recipe_pair_snapshot
        def bad_late_flags(*parts):
            paths, summary=real(*parts)
            summary["operations"][1]["coverage_verified"]=True
            return paths,summary
        with patch.object(c,"_engraving_recipe_pair_snapshot",side_effect=bad_late_flags):
            self.deny(handoff | {"limit":1}, "PREVIEW_MISMATCH")
        self.assertEqual(before,self.state())


if __name__ == "__main__":
    unittest.main()
