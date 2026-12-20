"""Check an existing v1 offline report using independent four-segment geometry."""

import asyncio
from hashlib import sha256
import json
from math import dist, hypot, sqrt
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import extended_trace_audit
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_extended_mixed_trace_depth import LENGTH, ORIGIN, chain, write_traces


TOOL = "verify_extended_trace_offline_audit"
MISMATCH = "EXTENDED_TRACE_AUDIT_SOURCE_MISMATCH"
SOURCE, PROJECT = "four-source.dxf", "four-source.cad.json"
SUFFIX = ".cam-audit.json"
ARCHIVE, REV_ARCHIVE = "four-forward"+SUFFIX, "four-reverse"+SUFFIX
DEPTHS = [-1,-2,-2.5]
XY = [(3,16),(13,16),(18,11),(18,3),(26,-4)]
CENTER = (18,16)
SPEC = dict(mode="on_line", compensation="none", tool_diameter_mm=2, work_origin_mm=ORIGIN,
            depth_mm=2.5, max_stepdown_mm=1, safety_z_mm=5, stock_bounds_mm=[-3,-10,31,23])


def report_bytes(data):
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",",":"))+"\n").encode("utf-8")


def audit_args(doc, entity_id, path, digest):
    return dict(**guard(doc), entity_id=entity_id, audit_path=path, expected_audit_sha256=digest,
                expected_work_origin_mm=ORIGIN)


async def exercise_extended_trace_audit(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args, text=None):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        test.assertNotIn("result", reply)
        if text:
            test.assertIn(text,reply["error"]["message"])

    async def state():
        doc = await ok("get_document")
        ctx = dict(document_id=doc["document_id"])
        return doc, await ok("get_selection", **ctx), await ok("cam_list", **ctx)

    def files():
        return {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}

    write_traces(root / SOURCE)
    imported = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = {}
    for layer in ("FORWARD","REVERSE","OLD_THREE"):
        row, = (await ok("list_entities", layer=layer, **guard(imported)))["entities"]
        ids[layer] = row["id"]
    extra = (await ok("create_line",start_mm=[-30,0],end_mm=[-25,0],**guard(imported)))["entity_id"]
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    before = await state()
    base_files = files()
    originals = {}
    for reverse, name in ((False,ARCHIVE),(True,REV_ARCHIVE)):
        eid = ids["REVERSE" if reverse else "FORWARD"]
        fields = dict(**guard(before[0]), entity_ids=[eid], spec=SPEC)
        preview = await ok("cam_preview",**fields)
        test.assertEqual([level["z_mm"] for level in preview["levels"]],DEPTHS)
        exported = await ok("cam_export_audit_json",output_path=name,plan_hash=preview["plan_hash"],**fields)
        raw = (root / name).read_bytes()
        digest = sha256(raw).hexdigest()
        test.assertEqual((exported["sha256"],exported["row_count"]),(digest,20))
        data = json.loads(raw)
        originals[name] = (raw,digest,data)
        for n,(depth,level) in enumerate(zip(DEPTHS,data["levels"],strict=True)):
            path, = level["paths"]
            rows = path["rows"]
            test.assertEqual((level["z_mm"],path["side"],path["closed"]),(depth,"none",False))
            test.assertEqual([row["motion"] for row in rows],
                             (["travel"] if n else []) + ["approach","cut","cut","cut","cut","retract"])
            ordered = XY[::-1] if reverse else XY
            cuts = [row for row in rows if row["motion"]=="cut"]
            kinds = ["line","line","arc","line"] if reverse else ["line","arc","line","line"]
            test.assertEqual([row["geometry"] for row in cuts],kinds)
            for row,a,b in zip(cuts,ordered[:-1],ordered[1:],strict=True):
                test.assertLess(dist(row["start_mm"],(*a,depth)),1e-12)
                test.assertLess(dist(row["end_mm"],(*b,depth)),1e-12)
            arc = cuts[kinds.index("arc")]
            test.assertLess(dist(arc["center_mm"],(*CENTER,depth)),1e-12)
            test.assertAlmostEqual(arc["radius_mm"],5,delta=1e-12)
            test.assertAlmostEqual(arc["sweep_deg"],-90 if reverse else 90,delta=1e-12)
            test.assertAlmostEqual(path["cut_length_mm"],LENGTH,delta=1e-12)

    prepared = files()
    test.assertEqual(prepared, base_files | {name:t[0] for name,t in originals.items()})
    raw, digest, data = originals[ARCHIVE]
    args = audit_args(before[0],ids["FORWARD"],ARCHIVE,digest)
    clean = await ok(TOOL, **args)
    test.assertEqual((clean["scope"],clean["units"],clean["source_identity"],clean["machine_acceptance"]),
                     ("offline_four_segment_source_audit_only","mm","not_verified","not_assessed"))
    test.assertEqual((clean["level_count"],clean["cutting_segments"],clean["row_count"],clean["depths_mm"]),
                     (3,12,20,DEPTHS))
    test.assertEqual((clean["document_id"],clean["revision"],clean["entity_id"],clean["report_sha256"]),
                     (before[0]["document_id"],before[0]["revision"],ids["FORWARD"],digest))
    test.assertTrue(clean["report_structure_valid"] and clean["sha256_matches"] and clean["geometry_matches"])
    test.assertEqual(clean["work_origin_mm"],ORIGIN)
    test.assertAlmostEqual(clean["source_length_mm"],LENGTH,delta=1e-12)
    for metric in ("max_xy_deviation_bound_mm","max_segment_length_delta_mm","max_arc_center_delta_mm",
                   "max_arc_radius_delta_mm","max_arc_sweep_delta_deg"):
        test.assertLess(clean[metric],1e-12)

    reverse = audit_args(before[0],ids["REVERSE"],REV_ARCHIVE,originals[REV_ARCHIVE][1].upper())
    test.assertAlmostEqual((await ok(TOOL,**reverse))["source_length_mm"],LENGTH,delta=1e-12)
    await reject(MISMATCH, reverse | {"audit_path":ARCHIVE,"expected_audit_sha256":digest},"图元 ID")
    await reject(MISMATCH,args | {"expected_work_origin_mm":[-8,-15.75]},"工件原点")
    await reject("AUDIT_REPORT_SHA_MISMATCH",args | {"expected_audit_sha256":"0"*64})
    await reject("FILE_NOT_FOUND",args | {"audit_path":"absent"+SUFFIX})
    await reject("PATH_OUTSIDE_WORKSPACE",args | {"audit_path":"../"+ARCHIVE})
    await reject("INVALID_FILE",args | {"audit_path":"wrong.json"})
    await reject("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY",args | {"entity_id":ids["OLD_THREE"]})
    await reject("STALE_DOCUMENT",args | {"expected_revision":before[0]["revision"]-1})
    test.assertEqual(await state(),before)
    test.assertEqual(files(),prepared)

    older = "other-version"+SUFFIX
    old_raw = report_bytes(data | {"schema_version":2})
    (root / older).write_bytes(old_raw)
    await reject("INVALID_AUDIT_REPORT",args | {"audit_path":older,"expected_audit_sha256":sha256(old_raw).hexdigest()})

    # The existing generic validator accepts this internally coherent last
    # straight leg; only source-linked verification sees the third layer drift.
    tampered = json.loads(raw)
    last = tampered["levels"][-1]["paths"][0]
    last["rows"][-2]["end_mm"][0] += .25
    last["rows"][-1]["start_mm"][0] += .25
    last["rows"][-1]["end_mm"][0] += .25
    last["cut_length_mm"] += hypot(8.25,7) - sqrt(113)
    variant = "third-layer-tail"+SUFFIX
    altered_raw = report_bytes(tampered)
    (root / variant).write_bytes(altered_raw)
    known = sha256(altered_raw).hexdigest()
    independent = await ok("cam_verify_audit_json",path=variant,expected_sha256=known)
    test.assertIs(independent["sha256_matches"],True)
    await reject(MISMATCH,args | {"audit_path":variant,"expected_audit_sha256":known},"第 3 层第 4 段")
    test.assertEqual((root / variant).read_bytes(),altered_raw)

    reopened = await ok("open_project",path=PROJECT,**guard(before[0]))
    test.assertNotEqual(before[0]["document_id"],reopened["document_id"])
    reread = await ok(TOOL,**(args | guard(reopened)))
    test.assertEqual(reread,clean | {"document_id":reopened["document_id"],"revision":reopened["revision"]})
    await reject("STALE_DOCUMENT",args)

    # Two projects retain the exact object ID and bounding box, but a
    # different true radius/sweep does not match the trusted archive.
    source_project = json.loads(base_files[PROJECT])
    src_entity = next(row for row in source_project["entities"] if row["id"]==ids["FORWARD"])
    src_entity["vertices"][1][2] = .2
    altered_project = "same-bounds-arc.cad.json"
    (root / altered_project).write_bytes(report_bytes(source_project))
    bounds = await ok("measure_bounds",document_id=reopened["document_id"],entity_ids=[ids["FORWARD"]])
    other = await ok("open_project",path=altered_project,**guard(reopened))
    test.assertEqual((await ok("measure_bounds",document_id=other["document_id"],
                               entity_ids=[ids["FORWARD"]]))["bounds"],bounds["bounds"])
    await reject(MISMATCH,args | guard(other),"第 1 层第 2 段")
    reopened = await ok("open_project",path=PROJECT,**guard(other))
    await ok("move_entities",entity_ids=[extra],delta_mm=[.25,0],**guard(reopened))
    unrelated = await state()
    test.assertTrue((await ok(TOOL,**(args | guard(unrelated[0]))))["geometry_matches"])
    test.assertEqual(await state(),unrelated)
    await ok("move_entities",entity_ids=[ids["FORWARD"]],delta_mm=[.25,0],**guard(unrelated[0]))
    moved = await state()
    await reject(MISMATCH,args | guard(moved[0]),"第 1 层第 1 段")
    test.assertEqual(await state(),moved)
    for name, old in prepared.items():
        test.assertEqual((root / name).read_bytes(),old)


def check_rounded_fold(test, tool, **depths):
    with TemporaryDirectory() as folder:
        root, commands = Path(folder).resolve(), Commands()

        def call(method, **args):
            return commands.call_local(method, args, root)

        offset = 900000
        origin = [-offset, -offset]
        trace = chain(tail=(10+2**-35, -12.99))
        vertices = [[v.x, v.y, v.bulge] for v in trace.vertices]
        eid = call("create_polyline", vertices_mm=vertices, closed=False,
                   **guard(call("get_document")))["entity_id"]
        doc = call("get_document")
        spec = SPEC | dict(work_origin_mm=origin,
                           stock_bounds_mm=[offset-30, offset-30, offset+30, offset+30])
        fields = dict(entity_ids=[eid], spec=spec, **guard(doc))
        preview = call("cam_preview", **fields)
        name = "translated"+SUFFIX
        call("cam_export_audit_json", output_path=name, plan_hash=preview["plan_hash"], **fields)
        before = (root/name).read_bytes()
        request = audit_args(doc, eid, name, sha256(before).hexdigest())
        request["expected_work_origin_mm"] = origin
        with test.assertRaisesRegex(WorkbenchError, "工件坐标") as err:
            call(tool, **request, **depths)
        test.assertEqual(err.exception.code, "INVALID_DEPTH_PROFILE_EXTENDED_MIXED_TRACE")
        test.assertEqual(call("get_document"), doc)
        test.assertEqual((root/name).read_bytes(), before)


class ExtendedTraceAuditTests(unittest.TestCase):
    def test_audit_rejects_rounded_work_fold(self):
        check_rounded_fold(self, TOOL)

    def test_source_bound_audit_through_strict_mcp(self):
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
                asyncio.run(exercise_extended_trace_audit(self,request,root))

    def test_error_if_file_changes_during_verification_and_refuses_links(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd = Commands()
            write_traces(root / SOURCE)
            doc = cmd.import_dxf(root / SOURCE, source_unit="mm", **cmd.guard())
            eid = cmd.list_entities(layer="FORWARD",**cmd.guard())["entities"][0]["id"]
            fields = dict(**cmd.guard(), entity_ids=[eid], spec=SPEC)
            preview = cmd.cam_preview(**fields)
            archive = root / ARCHIVE
            receipt = cmd.cam_export_audit_json(archive,plan_hash=preview["plan_hash"],**fields)
            args = audit_args(doc,eid,ARCHIVE,receipt["sha256"])
            hard = root / ("hard"+SUFFIX)
            hard.hardlink_to(archive)
            with self.assertRaises(WorkbenchError) as err:
                cmd.call_local(TOOL,args | {"audit_path":hard.name},root)
            self.assertEqual(err.exception.code,"INVALID_FILE")
            hard.unlink()
            if os.name != "nt":
                sub = root / "original_dir"
                sub.mkdir()
                other = sub / ARCHIVE
                other.write_bytes(archive.read_bytes())
                link = root / "symlink"
                link.symlink_to(sub,target_is_directory=True)
                with self.assertRaises(WorkbenchError) as err:
                    cmd.call_local(TOOL,args | {"audit_path":"symlink/"+ARCHIVE},root)
                self.assertEqual(err.exception.code,"INVALID_FILE")

            real = extended_trace_audit.validate_report

            def change(data):
                checked = real(data)
                archive.write_bytes(archive.read_bytes()+b" ")
                return checked

            with patch.object(extended_trace_audit,"validate_report",side_effect=change):
                with self.assertRaises(WorkbenchError) as err:
                    cmd.call_local(TOOL,args,root)
            self.assertEqual(err.exception.code,"EXTENDED_TRACE_AUDIT_FILE_CHANGED")
            self.assertEqual(cmd.get_document(),doc)

    def test_strict_schema_requires_independent_origin_and_hash(self):
        async def exercise():
            mcp = make_server(Path("."))
            spec = next(tool for tool in await mcp.list_tools() if tool.name==TOOL)
            self.assertFalse(spec.input_schema["additionalProperties"])
            for field in ("expected_audit_sha256","expected_work_origin_mm"):
                self.assertIn(field,spec.input_schema["required"])
            args = dict(document_id="D",expected_revision=1,entity_id="E",audit_path=ARCHIVE,
                        expected_audit_sha256="a"*64,expected_work_origin_mm=ORIGIN)
            for invalid in ({"expected_audit_sha256":"abc"},{"expected_work_origin_mm":[0,False]},
                            {"expected_revision":False},{"output_path":"x"}, {"reverse":True}, {"depth_mm":.5}):
                with self.subTest(invalid=invalid),self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | invalid)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
