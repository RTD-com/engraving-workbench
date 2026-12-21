"""Verify a pair of complete offline reports against an imported layered plaque."""

import asyncio
from hashlib import sha256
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
from test_capsule_layer_workflow import DXF, LAYERS, PROJECT, TOOL as PREVIEW, layer_arguments, write_synthetic_dxf


TOOL = "verify_capsule_plate_layer_handoff"
MISMATCH = "CAPSULE_HANDOFF_PREVIEW_MISMATCH"


async def exercise_capsule_layer_handoff(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args, *hints):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertNotIn("result", reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        for hint in hints:
            test.assertIn(hint, reply["error"]["message"])

    async def state():
        doc = await ok("get_document")
        id_arg = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **id_arg), await ok("cam_list", **id_arg)

    async def archive(name, preview, current):
        receipt = await ok("cam_export_audit_json", output_path=name, entity_ids=preview["entity_ids"],
                           spec=preview["parameters"], plan_hash=preview["plan_hash"], **guard(current))
        digest = sha256((root / name).read_bytes()).hexdigest()
        independent = await ok("cam_verify_audit_json", path=name, expected_sha256=digest)
        test.assertTrue(independent["sha256_matches"])
        test.assertEqual(independent["schema_version"], 1)
        test.assertEqual(receipt["plan_hash"], preview["plan_hash"])
        return {"path": name, "sha256": digest}, independent

    original = {p.name for p in root.iterdir()}
    write_synthetic_dxf(root / DXF)
    await ok("import_dxf", path=DXF, source_unit="mm", preserve_layer_state=True,
             **guard((await state())[0]))
    await ok("save_project_as", path=PROJECT, **guard((await state())[0]))
    baseline = await state()
    doc = baseline[0]
    test.assertEqual(baseline[1]["count"], 0)
    test.assertEqual(baseline[2]["operations"], [])
    preview_args = layer_arguments(doc)
    preview = await ok(PREVIEW, **preview_args)
    mark, profile = [stage["preview"] for stage in preview["stages"]]
    roles = preview["roles"]
    line = roles["line"]["entities"][0]["entity_id"]
    arc = roles["arc"]["entities"][0]["entity_id"]
    left, right = [row["entity_id"] for row in roles["holes"]["entities"]]
    outer = roles["outline"]["entities"][0]["entity_id"]

    good_engraving, e_summary = await archive("stroke-and-arc.cam-audit.json", mark, doc)
    good_profile, p_summary = await archive("hole-and-outline.cam-audit.json", profile, doc)
    good = preview_args | {"engraving_report": good_engraving, "profile_report": good_profile}

    variant = preview_args | {"profile": preview_args["profile"] | {"max_stepdown_mm": .9}}
    other_depth_plan = (await ok(PREVIEW, **variant))["stages"][1]["preview"]
    test.assertEqual([row["z_mm"] for row in other_depth_plan["levels"]], [-.9, -1.8, -2.5])
    other_depths, _ = await archive("different-depth.cam-audit.json", other_depth_plan, doc)
    other_arc = (await ok("list_entities", layer="Notes", **guard(doc)))["entities"][0]["id"]
    other_mark_plan = await ok("cam_preview", entity_ids=[line, other_arc], spec=mark["parameters"], **guard(doc))
    other_marks, _ = await archive("different-mark.cam-audit.json", other_mark_plan, doc)

    names = {DXF, PROJECT, good_engraving["path"], good_profile["path"], other_depths["path"], other_marks["path"]}
    before = {name: (root / name).read_bytes() for name in names}
    verification = await ok(TOOL, **good)
    stages = verification["stages"]
    test.assertEqual(verification["scope"], "offline_capsule_plate_layer_handoff_only")
    test.assertEqual(verification["machine_acceptance"], "not_assessed")
    test.assertEqual(verification["revision_binding"], "exact_current_document_and_revision")
    test.assertEqual(verification["role_layers"], LAYERS)
    test.assertEqual((verification["document_id"], verification["revision"]), (doc["document_id"], doc["revision"]))
    test.assertEqual(verification["stage_order"], ["engraving_line_and_semicircle", "holes_and_outer_profile"])
    test.assertEqual([s["sha256"] for s in stages], [good_engraving["sha256"], good_profile["sha256"]])
    test.assertTrue(all(s["sha256_matches"] and s["content_matches_current_preview"] for s in stages))
    test.assertEqual([s["depths_mm"] for s in stages], [[-.5], [-1, -2, -2.5]])
    test.assertEqual([s["entity_order"] for s in stages], [[line, arc], [left, right, outer]])
    test.assertEqual([s["row_count"] for s in stages], [e_summary["row_count"], p_summary["row_count"]])
    test.assertEqual(stages[0]["row_count"], 7)
    test.assertEqual([s["plan_hash"] for s in stages], [mark["plan_hash"], profile["plan_hash"]])

    await reject(MISMATCH, good | {"profile_report": other_depths}, "孔与外形", "第 1 层深度")
    await reject(MISMATCH, good | {"engraving_report": other_marks}, "直线与半圆", "第 2 条路径", "图元")
    await reject("INVALID_AUDIT_REPORT", good | {"engraving_report": good_profile, "profile_report": good_engraving},
                 "直线与半圆")
    await reject("CAPSULE_HANDOFF_DUPLICATE_REPORT", good | {"profile_report": good_engraving}, "两份独立")
    await reject("AUDIT_REPORT_SHA_MISMATCH", good | {"profile_report": good_profile | {"sha256": "0" * 64}},
                 "孔与外形")
    await reject("PATH_OUTSIDE_WORKSPACE", good | {"profile_report": good_profile | {"path": "../wrong.cam-audit.json"}},
                 "孔与外形")
    await reject("CAPSULE_ROLE_ENTITY_COUNT", good | {"role_layers": good["role_layers"] | {"arc": "Empty"}},
                 "半圆", "实际有 0")

    test.assertEqual(await state(), baseline)
    test.assertEqual({p.name for p in root.iterdir()}, original | names)
    test.assertEqual({name: (root / name).read_bytes() for name in names}, before)

    reopened = await ok("open_project", path=PROJECT, **guard(doc))
    test.assertNotEqual(reopened["document_id"], doc["document_id"])
    await reject("STALE_DOCUMENT", good)
    await reject(MISMATCH, good | guard(reopened), "工程 ID")
    test.assertEqual({p.name for p in root.iterdir()}, original | names)
    test.assertEqual({name: (root / name).read_bytes() for name in names}, before)
    return good


class CapsuleLayerHandoffTests(unittest.TestCase):
    def test_role_layers_binding_of_two_full_reports(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, server = Commands(), make_server(root)

            def dispatch(workspace, tool, params):
                try:
                    return {"ok": True, "result": commands.call_local(tool, params, workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(method, **args):
                return (await server.call_tool(method, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_capsule_layer_handoff(self, request, root))

    def test_stable_read_check_does_not_return_half_a_job(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            write_synthetic_dxf(root / DXF)
            c = Commands()
            c.import_dxf(root / DXF, source_unit="mm", preserve_layer_state=True, **c.guard())
            kwargs = layer_arguments(c.get_document())
            stages = c.preview_capsule_plate_by_role_layers(**kwargs)["stages"]
            reports = []
            for idx, stage in enumerate(stages):
                path, preview = root / f"{idx}.cam-audit.json", stage["preview"]
                c.cam_export_audit_json(path, entity_ids=preview["entity_ids"], spec=preview["parameters"],
                                        plan_hash=preview["plan_hash"], **c.guard())
                reports.append({"path": path.name, "sha256": sha256(path.read_bytes()).hexdigest()})

            def change_second(workspace, snapshot, *, error_code):
                if snapshot.original.name == reports[1]["path"]:
                    snapshot.original.write_bytes(snapshot.data + b" ")
                return _check_audit_current(workspace, snapshot, error_code=error_code)

            with patch("engraving.capsule_semicircle_handoff._check_audit_current", side_effect=change_second):
                with self.assertRaises(WorkbenchError) as raised:
                    c.verify_capsule_plate_layer_handoff(workspace=root, **kwargs,
                                                         engraving_report=reports[0], profile_report=reports[1])
            self.assertEqual(raised.exception.code, "CAPSULE_HANDOFF_REPORT_CHANGED")
            self.assertIn("孔与外形", str(raised.exception))
            self.assertEqual(sha256((root / reports[0]["path"]).read_bytes()).hexdigest(), reports[0]["sha256"])

    def test_bridge_requires_two_refs_without_write_options(self):
        args = layer_arguments({"document_id": "doc", "revision": 0}) | {
            "engraving_report": {"path": "stroke.cam-audit.json", "sha256": "0" * 64},
            "profile_report": {"path": "outer.cam-audit.json", "sha256": "1" * 64},
        }

        async def exercise():
            bridge = make_server(Path("."))
            spec = next(row.input_schema for row in await bridge.list_tools() if row.name == TOOL)
            self.assertEqual(set(spec["required"]), set(args))
            self.assertFalse(spec["additionalProperties"])
            for extra in ({"profile_report": {"path": "outer.cam-audit.json"}},
                          {"engraving_report": {"path": "stroke.cam-audit.json", "sha256": "0" * 63}},
                          {"profile_report": args["profile_report"] | {"overwrite": True}},
                          {"output_path": "no.json"}, {"commit": True}):
                with self.subTest(extra=extra), self.assertRaises(ToolError):
                    await bridge.call_tool(TOOL, args | extra)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
