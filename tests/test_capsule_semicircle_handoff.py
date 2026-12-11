"""Closed, read-only handoff of two existing offline audit artifacts."""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_semicircle_handoff import _check_audit_current
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_job_preview import arguments
from test_capsule_mounting_plate import BASE, SPEC


TOOL = "verify_capsule_semicircle_handoff"
PREVIEW = "preview_capsule_plate_semicircle_then_profile"
MISMATCH = "CAPSULE_HANDOFF_PREVIEW_MISMATCH"
PROJECT = "semicircle-handoff.cad.json"


async def exercise_capsule_semicircle_handoff(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args, *labels):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertNotIn("result", reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        for label in labels:
            test.assertIn(label, reply["error"]["message"])

    async def ctx():
        return guard(await ok("get_document"))

    async def state():
        doc = await ok("get_document")
        who = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **who), await ok("cam_list", **who)

    async def report(name, plan):
        preview = plan["preview"]
        result = await ok("cam_export_audit_json", output_path=name, entity_ids=preview["entity_ids"],
                          spec=preview["parameters"], plan_hash=preview["plan_hash"], **(await ctx()))
        digest = sha256((root/name).read_bytes()).hexdigest()
        verified = await ok("cam_verify_audit_json", path=name, expected_sha256=digest)
        test.assertTrue(verified["sha256_matches"])
        test.assertEqual(result["plan_hash"], preview["plan_hash"])
        return {"path":name, "sha256":digest}

    initial = {p.name for p in root.iterdir()}
    for name in ("BODY","MOUNTS","MARK"):
        await ok("create_layer", name=name, **(await ctx()))
    plate = await ok("create_capsule_mounting_plate", **BASE, **(await ctx()))
    outline, left, right = plate["entity_ids"]

    async def arc(start, through, end):
        return (await ok("create_arc", start_mm=start, through_mm=through, end_mm=end,
                         layer="MARK", **(await ctx())))["entity_id"]

    upper = await arc([44,3], [40,7], [36,3])
    lower = await arc([36,3], [40,-1], [44,3])
    fields = dict(**(await ctx()), entity_ids=[outline,left,right], spec=SPEC)
    prior = await ok("cam_preview", **fields)
    await ok("cam_commit", **fields, request_id="keep-existing-job", plan_hash=prior["plan_hash"])
    await ok("save_project_as", path=PROJECT, **(await ctx()))
    baseline = await state()
    test.assertEqual(len(baseline[2]["operations"]), 1)
    test.assertEqual([e["id"] for e in baseline[1]["entities"]], [lower])
    preview_args = arguments(baseline[0], outline, [left,right], upper)
    upper_plan, profile_plan = (await ok(PREVIEW, **preview_args))["stages"]
    lower_plan = (await ok(PREVIEW, **(preview_args | {"engraving_entity_id":lower,
                                                      "minimum_mark_clearance_mm":3})))["stages"][0]
    depth_spec = preview_args["profile"] | {"max_stepdown_mm":.9}
    alternate_profile = (await ok(PREVIEW, **(preview_args | {"profile":depth_spec})))["stages"][1]
    engraving = await report("engraving.cam-audit.json", upper_plan)
    profile = await report("profile.cam-audit.json", profile_plan)
    wrong_depth = await report("different-depth.cam-audit.json", alternate_profile)
    wrong_arc = await report("lower.cam-audit.json", lower_plan)
    names = {engraving["path"],profile["path"],wrong_depth["path"],wrong_arc["path"],PROJECT}

    args = preview_args | {"engraving_report":engraving,"profile_report":profile}
    confirmed = await ok(TOOL, **args)
    stages = confirmed["stages"]
    test.assertEqual(confirmed["scope"], "offline_capsule_semicircle_handoff_only")
    test.assertEqual(confirmed["machine_acceptance"], "not_assessed")
    test.assertEqual(confirmed["stage_order"], ["engraving_semicircle","holes_and_outer_profile"])
    test.assertEqual([s["sha256"] for s in stages], [engraving["sha256"],profile["sha256"]])
    test.assertTrue(all(s["content_matches_current_preview"] for s in stages))
    test.assertEqual([s["depths_mm"] for s in stages], [[-.5],[-1,-2,-2.5]])
    test.assertEqual([s["entity_order"] for s in stages], [[upper],[left,right,outline]])
    test.assertEqual(stages[0]["row_count"], 3)

    await reject("INVALID_AUDIT_REPORT", args | {"engraving_report":profile,"profile_report":engraving}, "刻纹")
    await reject("CAPSULE_HANDOFF_DUPLICATE_REPORT", args | {"profile_report":engraving}, "两份独立")
    await reject(MISMATCH, args | {"profile_report":wrong_depth}, "孔与外形", "第 1 层深度")
    await reject(MISMATCH, args | {"engraving_report":wrong_arc,"minimum_mark_clearance_mm":3}, "刻纹", "图元")
    # Show a valid opposite half-arc can still disagree even when the stored
    # ID and claimed preview hash agree. The test provides the true new digest.
    changed = json.loads((root/wrong_arc["path"]).read_bytes())
    changed["levels"][0]["paths"][0]["entity_id"] = upper
    changed["plan_hash"] = upper_plan["preview"]["plan_hash"]
    extra = root/"opposite-shape.cam-audit.json"
    payload = (json.dumps(changed) + "\n").encode("utf-8")
    extra.write_bytes(payload)
    names.add(extra.name)
    replacement = {"path":extra.name,"sha256":sha256(payload).hexdigest()}
    test.assertTrue((await ok("cam_verify_audit_json", path=extra.name,
                              expected_sha256=replacement["sha256"]))["sha256_matches"])
    await reject(MISMATCH, args | {"engraving_report":replacement,"minimum_mark_clearance_mm":3},
                 "刻纹", "动作的坐标、几何或走向")
    await reject("AUDIT_REPORT_SHA_MISMATCH", args | {"profile_report":profile | {"sha256":"0"*64}}, "孔与外形")
    await reject("PATH_OUTSIDE_WORKSPACE", args | {"profile_report":profile | {"path":"../outside.cam-audit.json"}}, "孔与外形")
    await reject("STALE_DOCUMENT", args | {"expected_revision":baseline[0]["revision"]-1})

    alias = root/"alias.cam-audit.json"
    try:
        os.link(root/engraving["path"], alias)
    except OSError:
        pass  # Some temporary volumes do not permit hard links.
    else:
        try:
            await reject("INVALID_FILE", args | {"engraving_report":engraving | {"path":alias.name}}, "独立普通文件")
        finally:
            alias.unlink()
    test.assertEqual(await state(), baseline)
    before = {name:(root/name).read_bytes() for name in names}
    test.assertEqual({p.name for p in root.iterdir()}, initial | names)

    reopened = await ok("open_project", path=PROJECT, **guard(baseline[0]))
    test.assertNotEqual(reopened["document_id"], baseline[0]["document_id"])
    await reject(MISMATCH, args | guard(reopened), "工程 ID")
    current = await ok(PREVIEW, **(preview_args | guard(reopened)))
    new_engraving = await report("reopened-engraving.cam-audit.json", current["stages"][0])
    new_profile = await report("reopened-profile.cam-audit.json", current["stages"][1])
    again = await ok(TOOL, **(preview_args | guard(reopened) |
                             {"engraving_report":new_engraving,"profile_report":new_profile}))
    test.assertEqual([s["entity_order"] for s in again["stages"]], [[upper],[left,right,outline]])
    test.assertEqual({name:(root/name).read_bytes() for name in names}, before)
    return preview_args | guard(reopened) | {"engraving_report":new_engraving,"profile_report":new_profile}


class CapsuleSemicircleHandoffTests(unittest.TestCase):
    def test_check_two_archives_and_reject_wrong_arc_order_and_depth(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            marker = root/".engraving.lock"
            marker.write_bytes(b"existing")
            cmd, server = Commands(), make_server(root)

            def local(workspace, tool, args):
                try:
                    return {"ok":True,"result":cmd.call_local(tool,args,workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method, **args):
                return (await server.call_tool(method,args)).structured_content

            async def exercise():
                args = await exercise_capsule_semicircle_handoff(self, request, root)

                def changed(workspace, snapshot, *, error_code):
                    if snapshot.original.name == args["engraving_report"]["path"]:
                        snapshot.original.write_bytes(snapshot.data + b" ")
                    return _check_audit_current(workspace, snapshot, error_code=error_code)

                with patch("engraving.capsule_semicircle_handoff._check_audit_current", side_effect=changed):
                    result = await request(TOOL, **args)
                self.assertFalse(result["ok"], result)
                self.assertEqual(result["error"]["code"], "CAPSULE_HANDOFF_REPORT_CHANGED")
                self.assertIn("刻纹", result["error"]["message"])
                self.assertNotIn("result", result)

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise())
            self.assertEqual(marker.read_bytes(), b"existing")

    def test_strict_schema_rejects_missing_report_digest_and_writes(self):
        args = arguments({"document_id":"doc","revision":0},"body",["a","b"],"semicircle") | {
            "engraving_report":{"path":"one.cam-audit.json","sha256":"0"*64},
            "profile_report":{"path":"two.cam-audit.json","sha256":"1"*64},
        }

        async def exercise():
            server = make_server(Path("."))
            schema = next(t.input_schema for t in await server.list_tools() if t.name == TOOL)
            self.assertEqual(set(schema["required"]), set(args))
            self.assertFalse(schema["additionalProperties"])
            for bad in ({k:v for k,v in args.items() if k!="profile_report"},
                        args | {"profile_report":{"path":"some.cam-audit.json"}},
                        args | {"profile_report":args["profile_report"] | {"sha256":"3"*63}},
                        args | {"profile_report":args["profile_report"] | {"overwrite":True}},
                        args | {"commit":True}, args | {"output_path":"no.json"}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
