"""S23 write-readiness is fail-closed; independently stored public paths only."""

import asyncio
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import eng_write_preflight, toolpath_model
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Arc, Circle
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import attach_existing
from test_s20_relief_process import grid_at, specification
from test_s22_planar_playback import BASE, arc_entity, configured
from test_s22_relief_playback import save as save_relief


class S23EngPreflightTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.c = Commands()

    def state(self):
        return (self.c.get_document(), self.c.document.drawing, self.c.document.selection,
                {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()})

    def reject(self, code, fn, *args, **kwargs):
        before = self.state()
        with self.assertRaises(WorkbenchError) as failure:
            fn(*args, **kwargs)
        self.assertEqual(failure.exception.code, code)
        self.assertEqual(self.state(), before)
        return failure.exception

    def setup_mixed(self):
        c = self.c
        straight = c.create_line((3., 4.), (8., 9.375), **c.guard())["entity_id"]
        plain = configured(c, [straight], BASE | {"depth_mm": .75}, "flat")
        # An unselected even though disabled row leaves a gap in original order.
        skipped = configured(c, [straight], BASE, "unselected")
        c.cam_set_enabled(skipped, False, **c.guard())
        origin = (604_110.375, -533_970.875)
        setup = specification(origin)
        # Same visible labels as the first operation, actually different
        # declarations, so these cannot share a tool or work-frame mapping.
        self.assertNotEqual(setup["setup"]["tool"]["diameter_mm"], BASE["tool_diameter_mm"])
        setup["setup"]["tool"]["tool_id"] = "tool-flat"
        setup["setup"]["frame"]["frame_id"] = "frame-flat"
        sculpt = save_relief(c, grid_at(origin), setup)
        ox, oy = -367_123.125, 532_880.75
        a = arc_entity(c, "ccw-long", Arc((ox+12., oy+10.), 5.25, 338.25, 552.5))
        b = c.create_polyline([(ox+26., oy+13., -1.), (ox+18., oy+13.)], **c.guard())["entity_id"]
        canted = configured(c, [a, b], BASE | {"work_origin_mm": [ox, oy]}, "other-frame")
        return straight, plain, sculpt, canted, skipped

    def check_page_sequence(self, ids, op, report):
        c = self.c
        rows = []
        offset = 0
        while offset is not None:
            page = c.read_eng_write_preflight_steps(ids, op["operation_id"], report["preflight_hash"], **c.guard(),
                                                    offset=offset, limit=100)
            self.assertEqual(page["operation_index"], op["operation_index"])
            self.assertEqual(page["source_hash"], op["source_hash"])
            self.assertEqual(page["step_count"], op["step_count"])
            self.assertEqual(page["scope"], report["scope"])
            self.assertEqual(page["status"], "blocked")
            self.assertFalse(page["writes_files"])
            self.assertFalse(page["can_write_eng"])
            rows.extend(page["steps"])
            offset = page["next_offset"]
        self.assertEqual([step["index"] for step in rows], list(range(op["step_count"])))
        return rows

    def test_true_mixed_source_pages_order_and_conditional_requirements_no_writes(self):
        c = self.c
        _, plain, sculpt, canted, _ = self.setup_mixed()
        guard = c.guard()
        before = self.state()
        ids = [canted, plain, sculpt]
        with (patch.object(c, "_offline_toolpath_model", wraps=c._offline_toolpath_model) as planar,
              patch.object(c, "_read_saved_relief_snapshot", wraps=c._read_saved_relief_snapshot) as relief,
              patch.object(c, "inspect_eng_reference", side_effect=AssertionError("may not read stored reference")),
              patch.object(c, "inspect_eng_block_motion", side_effect=AssertionError("may not read stored reference"))):
            report = c.inspect_eng_write_preflight(ids, **guard)
            self.assertEqual(planar.call_count, 2)
            relief.assert_called_once_with(sculpt, guard["document_id"], guard["expected_revision"])
        self.assertEqual(report["scope"], "offline_eng_write_preflight")
        self.assertEqual(report["operation_relation"], "ordered_independent_work_frames_no_implicit_motion")
        self.assertEqual(report["status"], "blocked")
        for label in ("can_write_eng", "writes_files", "physical_verified"):
            self.assertFalse(report[label])
        self.assertEqual([row["operation_id"] for row in report["operations"]], [plain, sculpt, canted])
        self.assertEqual([row["operation_index"] for row in report["operations"]], [0, 2, 3])
        self.assertEqual(c.inspect_eng_write_preflight(list(reversed(ids)), **guard), report)
        self.assertEqual(report["operation_count"], 3)
        self.assertEqual(sum(row["step_count"] for row in report["operations"]), report["action_count"])
        requirements = {row["code"]: row for row in report["requirements"]}
        self.assertTrue({"ENG_ENVELOPE_UNVERIFIED", "ENG_TOOL_TABLE_UNVERIFIED", "ENG_BLOCK_LAYOUT_UNVERIFIED",
                         "ENG_COORDINATE_ENCODING_UNVERIFIED", "ENG_MOTION_SEMANTICS_UNVERIFIED",
                         "ENG_FEED_AND_SPEED_UNVERIFIED", "ENG_TARGET_COMPATIBILITY_UNVERIFIED",
                         "ENG_SIGNED_XY_ARCS_UNVERIFIED", "ENG_VARIABLE_Z_CUT_UNVERIFIED",
                         "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED", "ENG_MULTI_TOOL_MAPPING_UNVERIFIED",
                         "ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED", "ENG_JOB_TRANSITIONS_UNVERIFIED"} <= requirements.keys())
        self.assertNotIn("ENG_EXPLICIT_EVENTS_UNVERIFIED", requirements)
        self.assertNotIn("ENG_DRILL_SEMANTICS_UNVERIFIED", requirements)
        self.assertNotIn("ENG_STOCK_BOTTOM_REVIEW_REQUIRED", requirements)
        self.assertEqual(requirements["ENG_MULTI_TOOL_MAPPING_UNVERIFIED"]["affected_count"], 3)
        self.assertEqual(requirements["ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED"]["affected_count"], 3)
        self.assertEqual(report["operations"][0]["tool"]["tool_id"], report["operations"][1]["tool"]["tool_id"])
        self.assertNotEqual(report["operations"][0]["tool"], report["operations"][1]["tool"])
        self.assertEqual(report["operations"][0]["frame"]["frame_id"], report["operations"][1]["frame"]["frame_id"])
        self.assertNotEqual(report["operations"][0]["frame"]["origin_drawing_xy_mm"],
                            report["operations"][1]["frame"]["origin_drawing_xy_mm"])

        for op in report["operations"]:
            key = op["operation_id"]
            rows = self.check_page_sequence(ids, op, report)
            self.assertEqual(dict(Counter(row["motion"] for row in rows)), op["action_counts"])
            self.assertEqual(sum(row["type"] == "arc" for row in rows), op["arc_count"])
            if op["kind"] == "relief_process":
                saved = c._read_saved_relief_snapshot(key, **guard)
                self.assertEqual(saved.plan_hash, op["source_hash"])
                self.assertEqual(saved.preview.source.parameters["frame"], op["frame"])
                self.assertNotIn("stock_id", op["stock"])
                raw = [step.report(i, saved.preview.source.grid_id, saved.preview.source.boundary_id)
                       for i, step in enumerate(saved.steps)]
                self.assertEqual(rows, raw)
                variable = [row for row in raw if row["motion"] == "cut" and row["start_mm"][2] != row["end_mm"][2]]
                self.assertGreater(len(variable), 8)
                diagnostic = requirements["ENG_VARIABLE_Z_CUT_UNVERIFIED"]
                self.assertEqual(diagnostic["affected_count"], len(variable))
                self.assertEqual([row["index"] for row in variable[:8]],
                                 [item["action_index"] for item in diagnostic["locations"]])
                for location, row in zip(diagnostic["locations"], variable):
                    self.assertEqual(location["stage_id"], row["stage_id"])
                    self.assertEqual(location["layer_index"], row["layer_index"])
                    self.assertIsNone(location["path_ref"])
                    self.assertEqual(location["start_mm"], row["start_mm"])
                    self.assertEqual(location["end_mm"], row["end_mm"])
            else:
                model = c.inspect_toolpath_model([key], **guard)
                self.assertEqual(model["model_hash"], op["source_hash"])
                actual = c.read_toolpath_model_steps([key], key, model["model_hash"], **guard, limit=100)
                self.assertEqual(rows, actual["steps"])
                self.assertIn("stock_id", op["stock"])
                signs = [item["sweep_deg"] for item in rows if item["type"] == "arc"]
                if key == canted:
                    self.assertLess(min(signs), 0)
                    self.assertGreater(max(signs), 180)
                    for spot in requirements["ENG_SIGNED_XY_ARCS_UNVERIFIED"]["locations"]:
                        self.assertEqual(spot["path_ref"], rows[spot["action_index"]]["path_ref"])
                else:
                    self.assertEqual(signs, [])
        self.assertEqual(self.state(), before)

    def test_type_requirements_never_infer_target_events_different_scope_or_stock_policy(self):
        c = self.c
        line = c.create_line((4., 8.), (12., 6.), **c.guard())["entity_id"]
        simple = configured(c, [line], BASE | {"depth_mm": .75}, "simple")
        before = c.inspect_eng_write_preflight([simple], **c.guard())
        self.assertEqual(len(before["requirements"]), 7)
        cut_through = configured(c, [line], BASE | {"depth_mm": 3.125}, "unverified-below-stock")
        stock = c.inspect_eng_write_preflight([cut_through], **c.guard())
        flagged = next(row for row in stock["requirements"] if row["code"] == "ENG_STOCK_BOTTOM_REVIEW_REQUIRED")
        self.assertEqual(flagged["affected_count"], 2)
        self.assertTrue(all(item["action_index"] is not None and item["end_mm"][-1] == -3.125
                            for item in flagged["locations"]))
        disk = arc_entity(c, "planar-hole", Circle((9., 8.), 1.))
        drill = configured(c, [disk], BASE | {"mode": "drill_points", "depth_mm": .625}, "drill")
        d = c.inspect_eng_write_preflight([drill], **c.guard())
        self.assertIn("ENG_DRILL_SEMANTICS_UNVERIFIED", [x["code"] for x in d["requirements"]])
        self.assertNotIn("ENG_SIGNED_XY_ARCS_UNVERIFIED", [x["code"] for x in d["requirements"]])
        self.assertEqual(d["operations"][0]["action_counts"], {"drill": 1, "retract": 1})
        source, context = c._offline_toolpath_model([simple], **c.guard())
        op, = source.operations
        first = op.steps[0]
        event = toolpath_model.AuxiliaryEvent("pause", first.start)
        only_this = toolpath_model.Toolpath((replace(op, steps=(event, *op.steps)),))
        # An explicit already-typed event is reported, but never generated
        # from tool IDs, names, path boundaries or virtual connections.
        with patch.object(c, "_offline_toolpath_model", return_value=(only_this, context)):
            event_report = c.inspect_eng_write_preflight([simple], **c.guard())
            self.assertEqual(event_report["operations"][0]["action_counts"]["pause"], 1)
            loc = next(row for row in event_report["requirements"] if row["code"] == "ENG_EXPLICIT_EVENTS_UNVERIFIED")
            self.assertEqual((loc["affected_count"], loc["locations"][0]["action_index"]), (1, 0))
            page = c.read_eng_write_preflight_steps([simple], simple, event_report["preflight_hash"], **c.guard())
            self.assertEqual(page["steps"][0], {"index": 0, **event.as_dict()})
            self.assertFalse(page["can_write_eng"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_source_budget_and_any_blocked_row_prevent_all_pages(self):
        c = self.c
        straight, plain, sculpt, canted, off = self.setup_mixed()
        ids = [plain, sculpt, canted]
        guard = c.guard()
        report = c.inspect_eng_write_preflight(ids, **guard)
        h = report["preflight_hash"]
        last_model, last_context = c._offline_toolpath_model([canted], **guard)
        op, = last_model.operations
        broken_end = replace(op.steps[-1], end=(*op.steps[-1].end[:2], -2.))
        broken_model = toolpath_model.Toolpath((replace(op, steps=(*op.steps[:-1], broken_end)),))
        reader = c._offline_toolpath_model
        def returns_bad(ops, *args, **kw):
            return (broken_model, last_context) if ops == [canted] else reader(ops, *args, **kw)
        with patch.object(c, "_offline_toolpath_model", side_effect=returns_bad):
            issue = self.reject("INVALID_ENG_PREFLIGHT_SOURCE", c.read_eng_write_preflight_steps, ids, plain, h,
                                **guard, offset=0, limit=1)
            self.assertEqual(issue.location.operation_id, canted)
            self.assertEqual(issue.location.action_index, len(op.steps)-1)
            self.assertEqual(issue.location.end_mm, broken_end.end)
            self.assertIn("工件 XYZ", str(issue))
        relief = c._read_saved_relief_snapshot(sculpt, **guard)
        step = relief.steps[-1]
        defect = replace(step, line=replace(step.line, end_mm=(*step.line.end_mm[:2], -1.)))
        broken = replace(relief, preview=replace(relief.preview, steps=(*relief.steps[:-1], defect)))
        with patch.object(c, "_read_saved_relief_snapshot", return_value=broken):
            issue = self.reject("INVALID_ENG_PREFLIGHT_SOURCE", c.inspect_eng_write_preflight, ids, **guard)
            self.assertEqual(issue.location.action_index, len(relief.steps)-1)
            self.assertEqual(issue.location.stage_id, step.stage.stage_id)
            self.assertEqual(issue.location.layer_index, step.layer_index)
        with (patch("engraving.eng_write_preflight.MAX_ACTIONS", 4),
              patch.object(c, "_offline_toolpath_model", wraps=reader) as observed):
            self.reject("ENG_PREFLIGHT_LIMIT", c.inspect_eng_write_preflight, ids, **guard)
            observed.assert_called_once_with([plain], guard["document_id"], guard["expected_revision"])
        with patch("engraving.eng_write_preflight.MAX_SOURCE_BYTES", 5):
            self.reject("ENG_PREFLIGHT_LIMIT", c.inspect_eng_write_preflight, ids, **guard)
        with patch("engraving.eng_write_preflight.MAX_REPORT_BYTES", 5):
            self.reject("ENG_PREFLIGHT_LIMIT", c.inspect_eng_write_preflight, ids, **guard)
        self.reject("DISABLED_OPERATION", c.inspect_eng_write_preflight, [plain, off], **guard)
        unknown = self.reject("UNKNOWN_OPERATION", c.inspect_eng_write_preflight, [plain, "never-saved"], **guard)
        self.assertEqual(unknown.location.operation_id, "never-saved")
        for invalid in ([], [plain, plain], [False], [plain]*101, [""], ["/outside/guess.eng"], [None]):
            self.reject("INVALID_ARGUMENT", c.inspect_eng_write_preflight, invalid, **guard)
        self.reject("PREVIEW_MISMATCH", c.read_eng_write_preflight_steps, [plain, canted], plain, h, **guard)
        self.reject("UNKNOWN_OPERATION", c.read_eng_write_preflight_steps, ids, off, h, **guard)
        self.reject("INVALID_ARGUMENT", c.read_eng_write_preflight_steps, ids, plain, h, **guard, offset=4)
        self.reject("INVALID_ARGUMENT", c.read_eng_write_preflight_steps, ids, plain, h, **guard, limit=True)
        self.reject("INVALID_ARGUMENT", c.read_eng_write_preflight_steps, ids, plain, "a"*63, **guard)
        uncaught = attach_existing(c, [straight], BASE, request_id="unspecified-setup")
        self.reject("TOOLPATH_SETUP_REQUIRED", c.inspect_eng_write_preflight, [plain, uncaught], **c.guard())
        self.reject("STALE_DOCUMENT", c.read_eng_write_preflight_steps, ids, plain, h, **guard)
        c.cam_set_enabled(sculpt, False, **c.guard())
        self.reject("DISABLED_OPERATION", c.inspect_eng_write_preflight, ids, **c.guard())
        c.cam_set_enabled(sculpt, True, **c.guard())
        c.document.edit(replace(c.document.drawing, height_grids=()))
        self.reject("MISSING_OPERATION_GRID", c.inspect_eng_write_preflight, ids, **c.guard())
        c.document.edit(replace(c.document.drawing, cam_operations=tuple(
            replace(row, dependency_hash=None) if row.id == canted else row for row in c.document.drawing.cam_operations)))
        self.reject("UNKNOWN_OPERATION_DEPENDENCIES", c.inspect_eng_write_preflight, [plain, canted], **c.guard())
        c.document.edit(replace(c.document.drawing, entities=tuple(
            row for row in c.document.drawing.entities if row.id != straight)))
        self.reject("STALE_OPERATION", c.inspect_eng_write_preflight, [plain, canted], **c.guard())

    def test_actual_mcp_registered_read_only_and_arguments_cannot_grant_write(self):
        c = self.c
        line = c.create_line((-2., 9.), (5., 10.5), **c.guard())["entity_id"]
        oid = configured(c, [line], BASE | {"work_origin_mm": [-10, 0]}, "mcp-preflight")
        guard = c.guard()
        tool = "inspect_eng_write_preflight"
        args = dict(operation_ids=[oid], **guard)
        page_tool = "read_eng_write_preflight_steps"
        insertions = {"path": "some.enc", "output_path": "fake.eng", "verified": True, "target_contract": {}}

        def request(ws, name, arguments):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": arguments}).encode())

        async def wire():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                listing = {record.name: record for record in await api.list_tools()}
                for name in (tool, page_tool):
                    self.assertFalse(listing[name].input_schema["additionalProperties"])
                    self.assertNotIn("path", listing[name].input_schema["properties"])
                summary = await api.call_tool(tool, args)
                result = summary.structured_content["result"]
                self.assertEqual(result, c.inspect_eng_write_preflight(**args))
                page_args = args | {"operation_id": oid, "preflight_hash": result["preflight_hash"], "offset": 1, "limit": 2}
                page = await api.call_tool(page_tool, page_args)
                self.assertEqual(page.structured_content["result"], c.read_eng_write_preflight_steps(**page_args))
                self.assertEqual(page.structured_content["result"]["next_offset"], 3)
                for key, value in insertions.items():
                    for name, kwargs in ((tool, args), (page_tool, page_args)):
                        with self.assertRaises(ToolError):
                            await api.call_tool(name, kwargs | {key: value})
                        result = request(self.root, name, kwargs | {key: value})
                        self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
                closed = await api.call_tool(tool, args | {"operation_ids": ["missing", oid]})
                response = closed.structured_content
                self.assertEqual(response["error"]["code"], "UNKNOWN_OPERATION")
                self.assertIn("missing", response["error"]["message"])
                self.assertNotIn("result", response)

        before = self.state()
        asyncio.run(wire())
        self.assertEqual(self.state(), before)
        self.assertEqual(list(self.root.iterdir()), [])
