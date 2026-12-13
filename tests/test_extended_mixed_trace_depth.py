"""Independent calculations for an open four-segment geometric depth profile."""

import asyncio
from math import cos, dist, fsum, pi, radians, sin, sqrt, tan
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.extended_mixed_trace_depth import inspect_extended_mixed_trace
from engraving.geometry import Circle, Polyline, Vertex
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server

from test_ai_2d_roundtrip import guard
from test_line_depth_profile import anchors
from test_mixed_trace_depth_profile import B, BULGE, C, ORIGIN, P, Q, TOOL as LEGACY, trace


TOOL = "inspect_extended_mixed_trace_depth_profile"
ERROR = "INVALID_DEPTH_PROFILE_EXTENDED_MIXED_TRACE"
UNSUPPORTED = "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY"
T = (18, -20)
POINTS = (P, B, C, Q, T)
POSITIONS = [0, 10, fsum([10, 5*pi/2]), fsum([10, 5*pi/2, 8]), fsum([10, 5*pi/2, 8, sqrt(113)])]
LENGTH = POSITIONS[-1]
MID = (10+5*pi/4)/LENGTH
TAIL_MID = (POSITIONS[-2]+sqrt(113)/2)/LENGTH
DEPTHS = anchors((0,0), (MID,1.25), (1,2))
REVERSED_DEPTHS = anchors((0,2), (1-MID,1.25), (1,0))
SOURCE, PROJECT = "extended-mixed-traces.dxf", "extended-mixed-traces.cad.json"


def chain(*, tail=T, reverse=False, closed=False, prefix=(P,B,C,Q), bulge=BULGE):
    points, bulges = (*prefix,tail), (0,bulge,0,0,0)
    if reverse:
        points, bulges = points[::-1], (*(-b for b in bulges[-2::-1]),0)
    return Polyline(tuple(Vertex(*p,b) for p,b in zip(points,bulges,strict=True)), closed)


def write_traces(path):
    doc = ezdxf.new("R12")
    for layer, shape in (("FORWARD",chain()), ("REVERSE",chain(reverse=True)), ("OLD_THREE",trace()),
                         ("ARC_CROSS",chain(tail=(6,1))), ("ARC_CROSS_REV",chain(tail=(6,1),reverse=True)),
                         ("LINE_CROSS",chain(tail=(-5,4))), ("CLOSED",chain(closed=True))):
        doc.layers.new(layer)
        doc.modelspace().add_polyline2d([(v.x,v.y,v.bulge) for v in shape.vertices], format="xyb",
                                       close=shape.closed, dxfattribs={"layer":layer})
    doc.saveas(path)


async def exercise_extended_mixed_depth(test, request, root):
    async def ok(method, **args):
        response = await request(method, **args)
        test.assertTrue(response["ok"], response)
        return response["result"]

    async def reject(method, code, **args):
        response = await request(method, **args)
        test.assertFalse(response["ok"], response)
        test.assertEqual(response["error"]["code"], code, response)
        test.assertNotIn("result", response)

    async def state():
        doc = await ok("get_document")
        context = {"document_id":doc["document_id"]}
        return doc, await ok("get_selection", **context), await ok("cam_list", **context)

    write_traces(root / SOURCE)
    loaded = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = {}
    for layer in ("FORWARD","REVERSE","OLD_THREE","ARC_CROSS","ARC_CROSS_REV","LINE_CROSS","CLOSED"):
        row, = (await ok("list_entities", layer=layer, **guard(loaded)))["entities"]
        ids[layer] = row["id"]
    await ok("create_line", start_mm=[-30,0], end_mm=[-25,0], **guard(loaded))
    await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    before = await state()
    files = {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT,files)
    context = dict(**guard(before[0]), work_origin_mm=ORIGIN)
    args = dict(**context, entity_id=ids["FORWARD"], anchors=DEPTHS, sample_fractions=[MID,TAIL_MID])
    forward = await ok(TOOL, **args)
    test.assertEqual((forward["scope"],forward["units"],forward["direction"],forward["machine_acceptance"]),
                     ("offline_four_segment_mixed_trace_depth_geometry_only","mm","source_vertex_order","not_assessed"))
    test.assertEqual((forward["document_id"],forward["revision"],forward["entity_id"]),
                     (before[0]["document_id"],before[0]["revision"],ids["FORWARD"]))
    test.assertEqual(forward["source_vertices_mm"], [list(p) for p in POINTS])
    test.assertEqual(forward["source_arc_segment_index"],1)
    test.assertAlmostEqual(forward["source_arc_bulge"],BULGE,delta=1e-15)
    test.assertAlmostEqual(forward["total_length_mm"],LENGTH,delta=1e-12)
    work_points = [[3,16],[13,16],[18,11],[18,3],[26,-4]]
    vertices = forward["source_vertices"]
    for i,(row,length,xy) in enumerate(zip(vertices,POSITIONS,work_points,strict=True)):
        test.assertEqual((row["source_vertex_index"],row["work_xy_mm"]), (i,xy))
        test.assertAlmostEqual(row["distance_mm"],length,delta=1e-12)
        frac = length/LENGTH
        depth = 1.25*frac/MID if frac <= MID else 1.25 + .75*(frac-MID)/(1-MID)
        test.assertAlmostEqual(row["depth_mm"],depth,delta=1e-12)
    test.assertIsNone(vertices[3]["anchor_index"])
    segments = forward["segments"]
    test.assertEqual([(s["source_segment_index"],s["geometry_kind"]) for s in segments],
                     [(0,"line"),(1,"arc"),(1,"arc"),(2,"line"),(3,"line")])
    test.assertEqual((segments[3]["end"],segments[4]["start"]), (vertices[3],vertices[3]))

    half, tail = forward["samples"]
    test.assertEqual(half,forward["anchors"][1])
    test.assertAlmostEqual(half["depth_mm"],1.25,delta=1e-12)
    test.assertAlmostEqual(half["distance_mm"],10+5*pi/4,delta=1e-12)
    test.assertLess(dist(half["work_xy_mm"],(18-5/sqrt(2),16-5/sqrt(2))),1e-12)
    test.assertGreater(dist(half["work_xy_mm"],(15.5,13.5)),1)
    test.assertLess(dist(tail["work_xy_mm"],(22,-.5)),1e-12)
    test.assertAlmostEqual(tail["distance_mm"],POSITIONS[-2]+sqrt(113)/2,delta=1e-12)

    reverse = await ok(TOOL, **(args | {"entity_id":ids["REVERSE"], "anchors":REVERSED_DEPTHS,
                                      "sample_fractions":[1-TAIL_MID,1-MID]}))
    test.assertEqual(reverse["source_vertices_mm"], [list(p) for p in POINTS[::-1]])
    test.assertEqual(reverse["source_arc_segment_index"],2)
    test.assertAlmostEqual(reverse["source_arc_bulge"],-BULGE,delta=1e-15)
    test.assertAlmostEqual(reverse["total_length_mm"],LENGTH,delta=1e-12)
    test.assertEqual([(s["source_segment_index"],s["geometry_kind"]) for s in reverse["segments"]],
                     [(0,"line"),(1,"line"),(2,"arc"),(2,"arc"),(3,"line")])
    for old,rev in zip(forward["samples"], reversed(reverse["samples"]), strict=True):
        test.assertLess(dist(old["work_xy_mm"],rev["work_xy_mm"]),1e-12)
        test.assertAlmostEqual(old["depth_mm"],rev["depth_mm"],delta=1e-12)
        test.assertAlmostEqual(old["distance_mm"]+rev["distance_mm"],LENGTH,delta=1e-12)
    for new,sign in ((forward,1),(reverse,-1)):
        for row in [piece for piece in new["segments"] if piece["geometry_kind"]=="arc"]:
            arc = row["arc"]
            test.assertLess(dist(arc["center_mm"],(18,16)),1e-12)
            test.assertAlmostEqual(arc["radius_mm"],5,delta=1e-12)
            test.assertAlmostEqual(arc["sweep_deg"],45*sign,delta=1e-12)
            for key,angle in (("start",arc["start_deg"]),("end",arc["end_unwrapped_deg"])):
                test.assertLess(dist(row[key]["work_xy_mm"],(18+5*cos(radians(angle)),16+5*sin(radians(angle)))),1e-12)

    for code,bad in ((ERROR,{"entity_id":ids["ARC_CROSS"]}), (ERROR,{"entity_id":ids["ARC_CROSS_REV"]}),
                     (ERROR,{"entity_id":ids["LINE_CROSS"]}), (UNSUPPORTED,{"entity_id":ids["CLOSED"]}),
                     (UNSUPPORTED,{"entity_id":ids["OLD_THREE"]}), ("STALE_DOCUMENT",{"document_id":"old"}),
                     ("STALE_DOCUMENT",{"expected_revision":before[0]["revision"]-1}),
                     ("INVALID_DEPTH_PROFILE",{"anchors":anchors((0,0),(vertices[3]["fraction"]+1e-10,1),(1,2))})):
        with test.subTest(code=code,bad=bad):
            await reject(TOOL,code,**(args|bad))
    await reject(LEGACY,UNSUPPORTED,**args)
    old = await ok(LEGACY,**(args | {"entity_id":ids["OLD_THREE"]}))
    test.assertEqual(old["scope"],"offline_mixed_trace_engraving_depth_geometry_only")
    test.assertEqual(len(old["source_vertices"]),4)
    test.assertNotIn("source_arc_segment_index",old)
    test.assertEqual(await state(),before)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},files)


class ExtendedMixedTraceDepthTests(unittest.TestCase):
    def test_work_rounding_cannot_fold_back_extra_leg(self):
        x = 10 + 2**-35
        self.assertGreater(x, 10)
        self.assertEqual(900000 + x, 900010)
        for reverse in (False, True):
            trace = chain(tail=(x, -12.99), reverse=reverse)
            inspect_extended_mixed_trace(trace, work_origin_mm=[0, 0], anchors=DEPTHS)
            with self.subTest(reverse=reverse):
                with self.assertRaisesRegex(WorkbenchError, "工件坐标.*折回") as err:
                    inspect_extended_mixed_trace(trace, work_origin_mm=[-900000, -900000], anchors=DEPTHS)
                self.assertEqual(err.exception.code, ERROR)

    def test_four_segment_recheck_through_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd,server = Commands(),make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":cmd.call_local(name,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(name,**args):
                return (await server.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_extended_mixed_depth(self,request,root))

    def test_arc_major_and_negative_sweep_are_not_discarded(self):
        prefix = ((-5,2),B,C,(12,-13))
        for reverse in (False,True):
            result = inspect_extended_mixed_trace(chain(prefix=prefix,tail=(24,-26),bulge=tan(3*pi/8),reverse=reverse),
                                                  work_origin_mm=ORIGIN,anchors=anchors((0,0),(1,2)))
            arc, = [s["arc"] for s in result["segments"] if s["geometry_kind"]=="arc"]
            self.assertLess(dist(arc["center_mm"],(13,11)),1e-12)
            self.assertAlmostEqual(arc["radius_mm"],5,delta=1e-12)
            self.assertAlmostEqual(arc["sweep_deg"],-270 if reverse else 270,delta=1e-12)

    def test_rejects_indeterminate_and_intersecting_topology(self):
        two_arcs = Polyline(tuple(Vertex(*p,b) for p,b in zip(POINTS,(0,BULGE,.1,0,0),strict=True)))
        last_bulge = Polyline(tuple(Vertex(*p,b) for p,b in zip(POINTS,(0,BULGE,0,0,.1),strict=True)))
        for shape,code,why in (
            (Circle((0,0),5),UNSUPPORTED,"五个顶点"), (trace(),UNSUPPORTED,"五个顶点"),
            (chain(closed=True),UNSUPPORTED,"五个顶点"), (two_arcs,UNSUPPORTED,"非零凸度"),
            (last_bulge,UNSUPPORTED,"非零凸度"), (chain(bulge=0),UNSUPPORTED,"非零凸度"),
            (chain(bulge=1e-15),"INVALID_DEPTH_PROFILE_MIXED_TRACE","扫角"),
            (chain(prefix=((7,-4),B,C,Q)),"INVALID_DEPTH_PROFILE_MIXED_TRACE","额外相交"),
            (chain(tail=(6,1)),ERROR,"支持圆"), (chain(tail=(6,1),reverse=True),ERROR,"支持圆"),
            (chain(tail=(-5,4)),ERROR,"非相邻首直段"), (chain(tail=(10,-9)),ERROR,"折回"),
            (chain(tail=(10+1e-10,-19),reverse=True),ERROR,"近乎共线"),
            (chain(tail=(P[0]+1e-9,P[1])),ERROR,"过近"),
        ):
            with self.subTest(shape=shape,code=code),self.assertRaisesRegex(WorkbenchError,why) as ctx:
                inspect_extended_mixed_trace(shape,work_origin_mm=ORIGIN,anchors=DEPTHS)
            self.assertEqual(ctx.exception.code,code)

    def test_exact_support_circle_tangent_and_clearance_are_distinct(self):
        # Exact rational R5 semicircle centered at (10, 0); the added
        # horizontal leg spans x=10. Its closest circle distance is |y|-5.
        def inspect(y):
            source = chain(prefix=((-5,-1),(5,0),(15,0),(21,y)),tail=(8,y),bulge=1)
            return inspect_extended_mixed_trace(source,work_origin_mm=ORIGIN,anchors=DEPTHS)

        for y in (-5, -5-.5e-6):
            with self.subTest(y=y),self.assertRaisesRegex(WorkbenchError,"支持圆") as ctx:
                inspect(y)
            self.assertEqual(ctx.exception.code,ERROR)
        result = inspect(-5-2e-6)
        self.assertAlmostEqual(result["segments"][1]["arc"]["radius_mm"],5,delta=1e-12)

    def test_strict_schema_does_not_accept_shape_changes_or_devices(self):
        async def exercise():
            server = make_server(Path("."))
            spec = next(row for row in await server.list_tools() if row.name==TOOL)
            self.assertFalse(spec.input_schema["additionalProperties"])
            args = dict(document_id="d", expected_revision=1, entity_id="e", work_origin_mm=ORIGIN, anchors=DEPTHS)
            for bad in (dict(output_path="out.json"),dict(reverse=True),dict(expected_revision=True),
                        dict(work_origin_mm=[0,float("nan")]),dict(sample_fractions=[1.1]),
                        dict(anchors=anchors((0,False),(1,1))),dict(anchors=[DEPTHS[0]|{"feed":10},DEPTHS[-1]])):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args|bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
