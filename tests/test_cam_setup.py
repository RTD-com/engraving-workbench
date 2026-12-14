"""Read-only saved setup comparison, exercised through the local MCP interface."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam
from engraving.commands import Commands, MAX_SAVED_CAM_OPERATIONS
from engraving.document import CamOperation, Document, Drawing, WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_mixed_wood_sample_roundtrip import LAYER_BY_MODE, OPERATIONS, ORIGIN, STOCK, guard, write_wood_sample


DRIFT = ["WORK_ORIGIN_MISMATCH", "STOCK_BOUNDS_MISMATCH", "VIRTUAL_SAFETY_Z_MISMATCH"]
TOOL_WARNING = ["TOOL_DIAMETER_DIFFERS"]


async def exercise_setup(test, request, workspace):
    async def ok(tool, **fields):
        reply = await request(tool, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def inspect(doc):
        report = await ok("cam_check_setup", **guard(doc))
        test.assertEqual((report["scope"], report["document_id"], report["revision"]),
                         ("offline_setup_check_only", doc["document_id"], doc["revision"]))
        test.assertEqual(await ok("get_document"), doc)
        test.assertEqual(report["operation_count"], len(report["operations"]))
        return report

    existing = {p.name for p in workspace.iterdir()}
    initial = await ok("get_document")
    empty = await inspect(initial)
    test.assertIs(empty["ready_for_offline_review"], False)
    test.assertEqual(empty["blocker_codes"], ["NO_SAVED_OPERATIONS"])
    test.assertEqual(empty["operations"], [])
    test.assertIsNone(empty["reference_operation_id"])

    source = workspace / "setup-sample.dxf"
    write_wood_sample(source)
    original = source.read_bytes()
    doc = await ok("import_dxf", path=source.name, source_unit="mm", **guard(initial))
    test.assertEqual((await inspect(doc))["blocker_codes"], ["NO_SAVED_OPERATIONS"])
    ids, order = {}, []
    for mode, layer in LAYER_BY_MODE.items():
        hit, = (await ok("list_entities", layer=layer, limit=1, **guard(doc)))["entities"]
        ids[mode] = hit["id"]

    async def commit(mode, spec, request_id):
        current = await ok("get_document")
        args = {"entity_ids": [ids[mode]], "spec": spec, **guard(current)}
        preview = await ok("cam_preview", **args)
        op = await ok("cam_commit", **args, plan_hash=preview["plan_hash"], request_id=request_id)
        order.append(op["operation_id"])
        return await ok("get_document")

    for mode, spec, *_ in OPERATIONS:
        doc = await commit(mode, spec, f"setup-{mode}")

    coherent = await inspect(doc)
    test.assertIs(coherent["ready_for_offline_review"], True)
    test.assertEqual((coherent["blocker_codes"], coherent["warning_codes"]), ([], []))
    test.assertEqual(coherent["reference_operation_id"], order[0])
    test.assertEqual([op["operation_id"] for op in coherent["operations"]], order)
    test.assertEqual([op["mode"] for op in coherent["operations"]], list(LAYER_BY_MODE))
    for entry in coherent["operations"]:
        test.assertEqual(entry["setup"], {"work_origin_mm": ORIGIN, "stock_bounds_mm": STOCK,
                                          "safety_z_mm": 6, "tool_diameter_mm": 4})
        test.assertEqual((entry["stale"], entry["mismatch_codes"], entry["warning_codes"]), (False, [], []))

    moved = await ok("move_entities", entity_ids=[ids["drill_points"]], delta_mm=[2, -1], **guard(doc))
    stale = await inspect(moved)
    test.assertIs(stale["ready_for_offline_review"], False)
    test.assertEqual(stale["blocker_codes"], ["STALE_OPERATION"])
    test.assertEqual([op["stale"] for op in stale["operations"]], [False, True, False])
    for wrong in (guard(doc), guard(moved) | {"document_id": initial["document_id"]}):
        refused = await request("cam_check_setup", **wrong)
        test.assertFalse(refused["ok"], refused)
        test.assertEqual(refused["error"]["code"], "STALE_DOCUMENT")

    restored = await ok("undo", **guard(moved))
    test.assertIs(restored["can_redo"], True)
    test.assertIs((await inspect(restored))["ready_for_offline_review"], True)

    mode, spec, *_ = OPERATIONS[0]
    mixed = await commit(mode, spec | {"tool_diameter_mm": 2, "stepover_mm": 1.5}, "setup-smaller-cutter")
    accepted = await inspect(mixed)
    test.assertIs(accepted["ready_for_offline_review"], True)
    test.assertEqual((accepted["blocker_codes"], accepted["warning_codes"]), ([], TOOL_WARNING))
    test.assertEqual([op["warning_codes"] for op in accepted["operations"]], [[], [], [], TOOL_WARNING])
    test.assertEqual(accepted["operations"][-1]["setup"]["tool_diameter_mm"], 2)

    different = {"work_origin_mm": [111, -25], "stock_bounds_mm": [-6, -5, 115, 75], "safety_z_mm": 7}
    doc = await commit(mode, spec | different, "setup-inconsistent")
    before_save = await inspect(doc)
    test.assertIs(before_save["ready_for_offline_review"], False)
    test.assertEqual(before_save["blocker_codes"], DRIFT)
    test.assertEqual(before_save["warning_codes"], TOOL_WARNING)
    test.assertEqual([op["mismatch_codes"] for op in before_save["operations"]], [[], [], [], [], DRIFT])
    test.assertEqual(before_save["operations"][-1]["setup"], different | {"tool_diameter_mm": 4})

    project = workspace / "setup-sample.cad.json"
    saved = await ok("save_project_as", path=project.name, **guard(doc))
    on_disk = project.read_bytes()
    reopened = await ok("open_project", path=project.name, **guard(saved))
    result = await inspect(reopened)
    test.assertNotEqual(reopened["document_id"], saved["document_id"])
    test.assertEqual(result, before_save | {"document_id": reopened["document_id"], "revision": reopened["revision"]})
    test.assertEqual((await request("cam_check_setup", **guard(saved)))["error"]["code"], "STALE_DOCUMENT")

    reversed_order = list(reversed(order))
    await ok("cam_reorder", operation_ids=reversed_order, **guard(reopened))
    reordered = await inspect(await ok("get_document"))
    test.assertEqual(reordered["reference_operation_id"], order[-1])
    test.assertEqual([op["operation_id"] for op in reordered["operations"]], reversed_order)
    test.assertEqual([op["mismatch_codes"] for op in reordered["operations"]], [[], DRIFT, DRIFT, DRIFT, DRIFT])
    test.assertEqual({p.name for p in workspace.iterdir()}, existing | {source.name, project.name})
    test.assertEqual(source.read_bytes(), original)
    test.assertEqual(project.read_bytes(), on_disk)

    # A stale first op is still the comparison reference; inconsistency is not hidden.
    await ok("move_entities", entity_ids=[ids["round_pocket"]], delta_mm=[2, -1],
             **guard(await ok("get_document")))
    final = await inspect(await ok("get_document"))
    test.assertEqual(final["reference_operation_id"], order[-1])
    test.assertEqual(final["blocker_codes"], ["STALE_OPERATION", *DRIFT])
    test.assertEqual([op["stale"] for op in final["operations"]], [True, True, False, False, True])
    test.assertEqual(project.read_bytes(), on_disk)


class CamSetupTests(unittest.TestCase):
    def test_setup_preflight_on_the_three_operation_wood_fixture(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            server, commands = make_server(workspace), Commands()

            def dispatch(ws, tool, fields):
                try:
                    if tool == "cam_check_setup":
                        before = tuple(ws.iterdir())
                        with (patch("engraving.cam.preview", side_effect=AssertionError("must not preview")),
                              patch.object(commands, "_changed", side_effect=AssertionError("must not mutate"))):
                            result = commands.call_local(tool, fields, ws)
                        self.assertEqual(set(ws.iterdir()), set(before))
                    else:
                        result = commands.call_local(tool, fields, ws)
                    return {"ok": True, "result": result}
                except WorkbenchError as exc:
                    return error_reply(exc.code, str(exc))

            async def request(tool, **fields):
                return (await server.call_tool(tool, fields)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_setup(self, request, workspace))

    def test_setup_mcp_requires_only_exact_current_identity_and_integer_revision(self):
        async def check():
            server = make_server(Path.cwd())
            tool = next(row for row in await server.list_tools() if row.name == "cam_check_setup")
            self.assertFalse(tool.input_schema["additionalProperties"])
            self.assertEqual(set(tool.input_schema["required"]), {"document_id", "expected_revision"})
            for args in ({"document_id": "doc"}, {"document_id": "doc", "expected_revision": True},
                         {"document_id": "doc", "expected_revision": "0"},
                         {"document_id": "doc", "expected_revision": 0, "pretend": True},
                         {"document_id": "doc", "expected_revision": -1}):
                with self.subTest(args=args), self.assertRaises(ToolError):
                    await server.call_tool("cam_check_setup", args)

        asyncio.run(check())

    def test_setup_fails_instead_of_silently_truncating_out_of_range_operation_count(self):
        commands = Commands()
        raw = json.dumps(cam.parameters(OPERATIONS[0][1]))
        seed = CamOperation("setup-op", "request", "0" * 64, "0" * 64, ("unknown-geometry",), raw)
        ops = tuple(replace(seed, id=f"setup-{i}", request_id=f"request-{i}")
                    for i in range(MAX_SAVED_CAM_OPERATIONS + 1))
        commands.document = Document(Drawing(cam_operations=ops[:-1]))
        result = commands.cam_check_setup(**commands.guard())
        self.assertEqual(result["operation_count"], MAX_SAVED_CAM_OPERATIONS)
        self.assertEqual([op["operation_id"] for op in result["operations"]], [op.id for op in ops[:-1]])
        self.assertEqual(result["blocker_codes"], ["STALE_OPERATION", "UNKNOWN_OPERATION_DEPENDENCIES"])
        commands.document = Document(Drawing(cam_operations=ops))
        with self.assertRaises(WorkbenchError) as caught:
            commands.cam_check_setup(**commands.guard())
        self.assertEqual(caught.exception.code, "TOO_COMPLEX")
