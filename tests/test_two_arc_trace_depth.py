"""Independent analytic checks for a pair of preserved true arcs."""

import asyncio
from math import cos, dist, pi, radians, sin, sqrt, tan
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Circle, Polyline, Vertex
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.two_arc_trace_depth import inspect_two_arc_trace

from test_ai_2d_roundtrip import guard
from test_line_depth_profile import anchors


TOOL = "inspect_two_arc_trace_depth_profile"
OLD = "inspect_mixed_trace_engraving_depth_profile"
ERROR = "INVALID_DEPTH_PROFILE_TWO_ARC_TRACE"
UNSUPPORTED = "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY"
ORIGIN = [-8,-16]
POINTS = ((-5,0),(5,0),(15,0),(25,0))
LENGTH = 10 + 10*pi
D1,D2 = 5*pi/2,10+15*pi/2
FIRST,LAST = D1/LENGTH,D2/LENGTH
SOURCE, PROJECT = "two-arc.dxf", "two-arc.cad.json"
DEPTHS = anchors((0,0),(FIRST,.8),(LAST,1.4),(1,2))
REV_DEPTHS = anchors((0,2),(1-LAST,1.4),(1-FIRST,.8),(1,0))


def shape(points=POINTS, bulges=(1,0,1,0), *, reverse=False, closed=False):
    if reverse:
        points,bulges = points[::-1],(*(-b for b in bulges[-2::-1]),0)
    return Polyline(tuple(Vertex(*p,b) for p,b in zip(points,bulges,strict=True)),closed)


def write_traces(path):
    doc = ezdxf.new("R12")
    for layer,trace in (("FORWARD",shape()),("REVERSE",shape(reverse=True)),("MIXED",shape(bulges=(1,0,-1,0))),
                        ("TOUCH",shape(points=((-5,0),(5,0),(10,-5),(10,5)))),
                        ("INWARD",shape(points=((-5,0),(5,0),(0,10),(0,20)))),
                        ("CLOSED",shape(closed=True)), ("LEGACY",shape(bulges=(0,1,0,0)))):
        doc.layers.new(layer)
        doc.modelspace().add_polyline2d([(v.x,v.y,v.bulge) for v in trace.vertices],format="xyb",
                                       close=trace.closed,dxfattribs={"layer":layer})
    doc.saveas(path)


async def exercise_two_arc_trace_depth(test,request,root):
    async def ok(method,**args):
        r = await request(method,**args)
        test.assertTrue(r["ok"],r)
        return r["result"]

    async def reject(code,args,text=None,*,method=TOOL):
        r = await request(method,**args)
        test.assertFalse(r["ok"],r)
        test.assertEqual(r["error"]["code"],code,r)
        test.assertNotIn("result",r)
        if text:
            test.assertIn(text,r["error"]["message"])

    async def state():
        doc = await ok("get_document")
        ctx = dict(document_id=doc["document_id"])
        return doc,await ok("get_selection",**ctx),await ok("cam_list",**ctx)

    write_traces(root / SOURCE)
    imported = await ok("import_dxf",path=SOURCE,source_unit="mm",**guard(await ok("get_document")))
    ids = {}
    for layer in ("FORWARD","REVERSE","MIXED","TOUCH","INWARD","CLOSED","LEGACY"):
        row, = (await ok("list_entities",layer=layer,**guard(imported)))["entities"]
        ids[layer]=row["id"]
    await ok("create_line",start_mm=[-30,0],end_mm=[-25,0],**guard(imported))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    before = await state()
    originals = {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}
    args = dict(**guard(before[0]),entity_id=ids["FORWARD"],work_origin_mm=ORIGIN,
                anchors=DEPTHS,sample_fractions=[FIRST,.5,LAST])
    report = await ok(TOOL,**args)
    test.assertEqual((report["scope"],report["units"],report["direction"],report["machine_acceptance"]),
                     ("offline_two_arc_trace_depth_geometry_only","mm","source_vertex_order","not_assessed"))
    test.assertEqual(report["topology_verification"],"axis_separated_support_disks_outward_bridge")
    test.assertEqual(report["source_vertices_mm"],[list(p) for p in POINTS])
    test.assertEqual((report["entity_id"],report["document_id"],report["revision"]),
                     (ids["FORWARD"],before[0]["document_id"],before[0]["revision"]))
    test.assertNotIn("source_arc_bulge",report)
    test.assertEqual(report["source_arc_bulges"],[dict(source_segment_index=i,bulge=1) for i in (0,2)])
    test.assertAlmostEqual(report["total_length_mm"],LENGTH,delta=1e-12)
    for i,(row,xy,station) in enumerate(zip(report["source_vertices"],([3,16],[13,16],[23,16],[33,16]),
                                          (0,5*pi,10+5*pi,LENGTH),strict=True)):
        test.assertEqual((row["source_vertex_index"],row["work_xy_mm"]),(i,xy))
        test.assertAlmostEqual(row["distance_mm"],station,delta=1e-12)
        if i in (1,2):
            test.assertIsNone(row["anchor_index"])
    test.assertEqual([(s["source_segment_index"],s["geometry_kind"]) for s in report["segments"]],
                     [(0,"arc"),(0,"arc"),(1,"line"),(2,"arc"),(2,"arc")])
    bridge = report["segments"][2]
    test.assertEqual((bridge["start"],bridge["end"]),tuple(report["source_vertices"][1:3]))
    test.assertNotIn("arc",bridge)
    for row,xy,station,depth in zip(report["samples"],((8,11),(18,16),(28,11)),(D1,LENGTH/2,D2),(.8,1.1,1.4),
                                   strict=True):
        test.assertLess(dist(row["work_xy_mm"],xy),1e-12)
        test.assertAlmostEqual(row["distance_mm"],station,delta=1e-12)
        test.assertAlmostEqual(row["depth_mm"],depth,delta=1e-12)

    reversed_result = await ok(TOOL,**(args | {"entity_id":ids["REVERSE"],"anchors":REV_DEPTHS,
                                                "sample_fractions":[1-LAST,.5,1-FIRST]}))
    test.assertEqual(reversed_result["source_vertices_mm"],[list(p) for p in POINTS[::-1]])
    test.assertEqual(reversed_result["source_arc_bulges"],[dict(source_segment_index=i,bulge=-1) for i in (0,2)])
    test.assertAlmostEqual(reversed_result["total_length_mm"],LENGTH,delta=1e-12)
    for left,right in zip(report["samples"],reversed(reversed_result["samples"]),strict=True):
        test.assertLess(dist(left["work_xy_mm"],right["work_xy_mm"]),1e-12)
        test.assertAlmostEqual(left["depth_mm"],right["depth_mm"],delta=1e-12)
        test.assertAlmostEqual(left["distance_mm"]+right["distance_mm"],LENGTH,delta=1e-12)
    for profile,centers,sign in ((report,{0:(8,16),2:(28,16)},1),(reversed_result,{0:(28,16),2:(8,16)},-1)):
        for section in [s for s in profile["segments"] if s["geometry_kind"]=="arc"]:
            arc = section["arc"]
            cx,cy = centers[section["source_segment_index"]]
            test.assertLess(dist(arc["center_mm"],(cx,cy)),1e-12)
            test.assertAlmostEqual(arc["radius_mm"],5,delta=1e-12)
            test.assertAlmostEqual(arc["sweep_deg"],90*sign,delta=1e-12)
            for key,angle in (("start",arc["start_deg"]),("end",arc["end_unwrapped_deg"])):
                test.assertLess(dist(section[key]["work_xy_mm"],(cx+5*cos(radians(angle)),cy+5*sin(radians(angle)))),
                                1e-12)

    mixed = await ok(TOOL,**(args | {"entity_id":ids["MIXED"]}))
    test.assertLess(dist(mixed["samples"][-1]["work_xy_mm"],(28,21)),1e-12)
    test.assertEqual([b["bulge"] for b in mixed["source_arc_bulges"]],[1,-1])
    test.assertAlmostEqual(mixed["segments"][-1]["arc"]["sweep_deg"],-90,delta=1e-12)

    await reject(ERROR,args | {"entity_id":ids["TOUCH"]},"支持圆盘")
    await reject(ERROR,args | {"entity_id":ids["INWARD"]},"第 1 个接头")
    await reject(UNSUPPORTED,args | {"entity_id":ids["CLOSED"]})
    await reject(UNSUPPORTED,args | {"entity_id":ids["LEGACY"]})
    await reject(UNSUPPORTED,args,method=OLD)
    await reject("STALE_DOCUMENT",args | {"expected_revision":before[0]["revision"]-1})
    await reject("INVALID_DEPTH_PROFILE",args | {"anchors":anchors(
        (0,0),(report["source_vertices"][1]["fraction"]+1e-10,1),(1,2))})
    test.assertEqual(await state(),before)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},originals)


class TwoArcTraceDepthTests(unittest.TestCase):
    def test_work_rounding_cannot_shrink_bridge_below_gap(self):
        gap = 1.0000001e-6
        points = ((-5, 0), (5, 0), (5+gap, 0), (15+gap, 0))
        self.assertGreater((5+gap) - 5, 1e-6)
        self.assertLess((100000 + (5+gap)) - 100005, 1e-6)
        for reverse in (False, True):
            trace = shape(points=points, reverse=reverse)
            inspect_two_arc_trace(trace, work_origin_mm=[0, 0], anchors=DEPTHS)
            with self.subTest(reverse=reverse):
                with self.assertRaisesRegex(WorkbenchError, "工件坐标") as err:
                    inspect_two_arc_trace(trace, work_origin_mm=[-100000, -100000], anchors=DEPTHS)
                self.assertEqual(err.exception.code, ERROR)

    def test_both_true_arcs_and_source_joins_through_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd,mcp = Commands(),make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":cmd.call_local(name,args,ws)}
                except WorkbenchError as e:
                    return error_reply(e.code,str(e))

            async def request(name,**args):
                return (await mcp.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_two_arc_trace_depth(self,request,root))

    def test_support_separation_is_conservative_and_outward_at_both_joins(self):
        for trace,code,note in (
            (Circle((0,0),5),UNSUPPORTED,"四个顶点"),(shape(closed=True),UNSUPPORTED,"四个顶点"),
            (shape(bulges=(1,.1,1,0)),UNSUPPORTED,"凸度"),(shape(bulges=(1,0,1,.1)),UNSUPPORTED,"凸度"),
            (shape(bulges=(1,0,0,0)),UNSUPPORTED,"凸度"),
            (shape(points=((-5,0),(5,0),(5,0),(15,0))),ERROR,"重复"),
            (shape(bulges=(1e-15,0,1,0)),ERROR,"扫角"),
            (shape(points=((-5,0),(5,0),(10,-5),(10,5))),ERROR,"支持圆盘"),
            (shape(points=((-5,0),(5,0),(9,-5),(9,5))),ERROR,"支持圆盘"),
            (shape(points=((-5,0),(5,0),(3,8),(13,8))),ERROR,"支持圆盘"),
            (shape(points=((-5,0),(5,0),(0,10),(0,20))),ERROR,"第 1 个接头"),
            (shape(points=((-5,0),(5,0),(5,10),(5,20))),ERROR,"相切"),
            (shape(points=((-5,0),(5,0),(0,10),(0,20)),reverse=True),ERROR,"第 2 个接头"),
        ):
            with self.subTest(code=code,note=note), self.assertRaisesRegex(WorkbenchError,note) as err:
                inspect_two_arc_trace(trace,work_origin_mm=ORIGIN,anchors=DEPTHS)
            self.assertEqual(err.exception.code,code)

    def test_y_separation_and_major_arc_are_supported(self):
        rotated = shape(tuple((-y,x) for x,y in POINTS))
        args = dict(work_origin_mm=ORIGIN,anchors=anchors((0,0),(1,2)))
        view = inspect_two_arc_trace(rotated,**args)
        self.assertAlmostEqual(view["total_length_mm"],LENGTH,delta=1e-12)
        self.assertEqual(view["segments"][2]["arc"]["center_mm"],[8,36])
        long = inspect_two_arc_trace(shape(bulges=(tan(3*pi/8),0,-1,0)),**args)
        arcs = [s["arc"] for s in long["segments"] if s["geometry_kind"]=="arc"]
        self.assertAlmostEqual(arcs[0]["radius_mm"],sqrt(50),delta=1e-12)
        self.assertAlmostEqual(arcs[0]["sweep_deg"],270,delta=1e-12)
        self.assertAlmostEqual(arcs[1]["sweep_deg"],-180,delta=1e-12)

    def test_schema_rejects_other_shapes_parameters_and_nonfinite_depth(self):
        async def exercise():
            mcp = make_server(Path("."))
            spec = next(row.input_schema for row in await mcp.list_tools() if row.name==TOOL)
            self.assertFalse(spec["additionalProperties"])
            args = dict(document_id="d",expected_revision=0,entity_id="e",work_origin_mm=ORIGIN,anchors=DEPTHS)
            for bad in ({"expected_revision":True},{"entity_id":"X"*130},{"samples":[.5]},
                        {"work_origin_mm":[0,float("nan")]},{"sample_fractions":[-1]},
                        {"anchors":anchors((0,0),(1,float("inf")))},{"output_path":"carve.json"}):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
