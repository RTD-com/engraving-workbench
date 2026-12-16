"""Registered S30 actual edit receipt to read-only S18 independent trial."""

from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, chinese_edit_engraving_pair as link
from engraving.commands import Commands
from engraving.document import WorkbenchError
import test_s18_r12_split_convex_pair as s18
import test_s30_chinese_edit_task as chinese

_PREPARE = "prepare_chinese_edit_engraving_pair"
_PREVIEW = "preview_chinese_edit_engraving_pair"
_SPLIT = s18._KIND


class ChineseEngravingPairTests(unittest.TestCase):
    r12 = s18.R12SplitConvexPairTests
    setUp, tool, state, fixture = r12.setUp, r12.tool, r12.state, r12.fixture

    def receipt(self, text, *, confirm=True):
        resolved = self.tool("resolve_chinese_edit_task", self.c.guard() | {"task": text})
        prepared = self.tool("preview_chinese_edit_task", self.c.guard() | dict(
            task=text, resolution_hash=resolved["resolution_hash"], expected_selection_epoch=resolved["selection_epoch"],
            choices=[]))
        return self.tool("confirm_chinese_edit_task", chinese.confirmed(prepared)) if confirm else prepared

    def inputs(self, *, mirror=False, wrong_role=None):
        declaration, _, extra = self.fixture(mirror=mirror)
        trace = next(row for row in declaration["operations"] if row["kind"] == "on_line")
        outline = next(row for row in declaration["operations"] if row["kind"] == _SPLIT)
        arc, bulged = trace["recipe"]["entity_ids"]
        line_ids = [row["entity_id"] for row in outline["edges"]]
        self.c.select_entities([extra, line_ids[-1]])
        before = self.c.get_entity(self.c.document.id, arc)
        steps = [chinese.moving(arc, "+.25", "-.5"),
                 chinese.role(arc, "沿线" if wrong_role is None else wrong_role),
                 *(chinese.moving(rail, "-.5", "+.75") for rail in line_ids),
                 chinese.role(line_ids[-1], "外框")]
        result = self.receipt("；".join(steps))
        self.assertTrue(result["changed"])
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["readback_status"], "current")
        self.assertEqual(self.c.document.selection, (extra, line_ids[-1]))
        self.assertEqual(self.c.get_entity(self.c.document.id, arc)["center"],
                         [before["center"][0]+.25, before["center"][1]-.5])
        by_id = {row["entity_id"]: i for i, row in enumerate(result["entities"])}
        operations = []
        for row in declaration["operations"]:
            if row["kind"] == _SPLIT:
                operations.append(row | {"edges": [{"result_entity_index": by_id[edge["entity_id"]],
                                                     "reverse": edge["reverse"]} for edge in row["edges"]]})
            else:
                recipe = {k: v for k, v in row["recipe"].items() if k != "entity_ids"}
                operations.append(dict(kind="on_line", recipe=recipe,
                                       sources=[{"result_entity_index": by_id[arc]}, {"entity_id": bulged}]))
        current_s18 = declaration | self.c.guard()
        by_source = {row["entity_id"]: row for row in current_s18["assignments"]}
        current_s18["assignments"] = [by_source[key] for row in current_s18["operations"]
                                     for key in (row["recipe"]["entity_ids"] if row["kind"] == "on_line"
                                                 else [edge["entity_id"] for edge in row["edges"]])]
        return chinese.receipt(result) | {"spec": {"operations": operations}}, current_s18, arc, bulged, extra

    def reject(self, tool, args, code):
        before = self.state()
        result = self.tool(tool, args, error=True)
        self.assertEqual(result["code"], code, result)
        self.assertFalse({"page", "review_hash", "handoff_hash", "operations"}.intersection(result))
        self.assertEqual(self.state(), before)
        return result

    def test_actual_r12_post_edit_constituents_true_arcs_and_real_s18_parity_near_and_far(self):
        for reflected in (False, True):
            with self.subTest(reflected=reflected):
                self.c = Commands()
                args, current_s18, arc, bulged, extra = self.inputs(mirror=reflected)
                before = self.state()
                with (patch.object(self.c, "_convex_line_region_toolpath_snapshot",
                                   side_effect=AssertionError("review before calculation")),
                      patch.object(self.c, "_engraving_recipe_toolpath_snapshot",
                                   side_effect=AssertionError("review before calculation"))):
                    prep = self.tool(_PREPARE, args)
                    self.assertEqual(prep, self.c.prepare_chinese_edit_engraving_pair(**args))
                self.assertEqual(prep["scope"], link.HANDOFF_SCOPE)
                self.assertEqual(prep["status"], "ready_for_preview")
                self.assertFalse(prep["toolpath_generated"])
                self.assertNotIn("handoff", prep)
                self.assertNotIn("handoff_json", prep)
                self.assertEqual(prep["revision"], args["expected_revision"])
                self.assertEqual(prep["selection_epoch"], args["expected_selection_epoch"])
                trace_index = 1 if reflected else 0
                trace = prep["operations"][trace_index]
                self.assertEqual([row["entity_id"] for row in trace["sources"]], [arc, bulged])
                self.assertTrue(trace["sources"][0]["changed_in_result"])
                self.assertEqual(trace["sources"][0]["stored_contour_role"], "on_line")
                self.assertFalse(trace["sources"][1]["changed_in_result"])
                self.assertIsNone(trace["sources"][1]["result_entity_index"])
                self.assertEqual(trace["sources"][0]["source_geometry_hash"],
                                 cam.geometry_fingerprint(self.c._cam_entities(self.c.document, [arc])))
                region = prep["operations"][1-trace_index]
                self.assertTrue(all(row["changed_in_result"] for row in region["sources"]))
                self.assertEqual([{"entity_id": row["entity_id"], "reverse": row["reverse"]} for row in region["sources"]],
                                 current_s18["operations"][1-trace_index]["edges"])
                self.assertNotIn(extra, [row["entity_id"] for lane in prep["operations"] for row in lane["sources"]])
                direct = self.tool(s18._PREPARE, current_s18)["handoff"]
                ordinary = self.tool(s18._PREVIEW, direct | dict(limit=100))
                query = args | dict(handoff_hash=prep["handoff_hash"], limit=100)
                head = self.tool(_PREVIEW, query)
                self.assertEqual(head["scope"], link.PREVIEW_SCOPE)
                self.assertEqual(head["source_pair_hash"], ordinary["batch_hash"])
                self.assertNotEqual(head["review_hash"], ordinary["batch_hash"])
                self.assertTrue(head["toolpath_generated"])
                self.assertFalse(any(head[key] for key in ("machine_ready", "writes_files", "supports_save",
                                                           "supports_export", "inter_operation_motions_generated")))
                self.assertEqual(head["same_declared_context"], dict(stock=False, tool=False, frame=False))
                arcs, cuts = [], []
                for lane in (0, 1):
                    anchor = query | dict(operation_index=lane, review_hash=head["review_hash"])
                    offset = 0
                    lane_actions = []
                    while offset is not None:
                        current = self.tool(_PREVIEW, anchor | {"offset": offset})
                        ordinary_page = self.tool(s18._PREVIEW, direct | dict(operation_index=lane, offset=offset,
                                                                             limit=100, batch_hash=ordinary["batch_hash"]))
                        self.assertEqual(current["page"], ordinary_page["page"])
                        self.assertEqual(current["operations"], ordinary_page["operations"])
                        self.assertEqual(current["handoff_hash"], prep["handoff_hash"])
                        lane_actions.extend(current["page"]["steps"])
                        offset = current["page"]["next_offset"]
                    if lane == trace_index:
                        arcs = [step for step in lane_actions if step["type"] == "arc" and step["motion"] == "cut"]
                    else:
                        cuts = [step for step in lane_actions if step["motion"] == "cut"]
                self.assertEqual({step["sweep_deg"] < 0 for step in arcs}, {False, True})
                self.assertTrue(all(step["entity_id"] in (arc, bulged) for step in arcs))
                self.assertTrue(cuts and all(step["type"] == "line" and step["start_mm"][0] != step["end_mm"][0] for step in cuts))
                self.reject(_PREVIEW, query | {"operation_index": 1}, "PREVIEW_MISMATCH")
                self.reject(_PREVIEW, query | {"review_hash": ordinary["batch_hash"]}, "PREVIEW_MISMATCH")
                self.assertEqual(self.state(), before)

    def test_invalid_declared_role_id_or_old_different_preview_has_no_paths(self):
        args, _, arc, bulged, extra = self.inputs(wrong_role="忽略")
        blocked = self.tool(_PREPARE, args)
        self.assertEqual((blocked["status"], blocked["handoff_hash"]), ("blocked", None))
        self.assertIn("ENGRAVING_RECIPE_TARGET", [issue["code"] for lane in blocked["operations"] for issue in lane["issues"]])
        self.reject(_PREVIEW, args | {"handoff_hash": "b"*64}, "CHINESE_ENGRAVING_HANDOFF_BLOCKED")

        # Editing an unrelated marker does not authorize either lane.
        result = self.receipt(chinese.moving(extra))
        no_sources = deepcopy(args)
        no_sources["spec"]["operations"][0]["sources"][0] = {"entity_id": arc}
        saved_result = chinese.receipt(result)
        bad_result = no_sources | saved_result
        for edge, source in zip(bad_result["spec"]["operations"][1]["edges"],
                                blocked["operations"][1]["sources"], strict=True):
            edge.pop("result_entity_index")
            edge["entity_id"] = source["entity_id"]
        self.reject(_PREPARE, bad_result, "CHINESE_ENGRAVING_EDIT_REQUIRED")

        waiting = self.receipt(chinese.role(arc, "沿线"), confirm=False)
        self.reject(_PREPARE, (args | self.c.guard()) | {
            "expected_selection_epoch": waiting["selection_epoch"],
            "result_id": waiting["task_preview_id"], "result_hash": waiting["task_hash"]}, "TASK_RESULT_UNAVAILABLE")

        self.c = Commands()
        args, _, arc, _, _ = self.inputs()
        spec = args["spec"]
        for selectors in ([{"result_entity_index": True}],
                          [{"result_entity_index": 99}],
                          [{"entity_id": "7"*32}],
                          [{"entity_id": arc}],
                          [spec["operations"][0]["sources"][0]]*2):
            wrong = deepcopy(args)
            wrong["spec"]["operations"][0]["sources"] = selectors
            wrong_code = "UNKNOWN_ENTITY" if selectors == [{"entity_id": "7"*32}] else "INVALID_CHINESE_ENGRAVING_PAIR"
            self.reject(_PREPARE, wrong, wrong_code)
        extra_field = deepcopy(args)
        extra_field["spec"]["operations"][0]["recipe"]["entity_ids"] = [arc]
        self.reject(_PREPARE, extra_field, "INVALID_CHINESE_ENGRAVING_PAIR")
        missing = deepcopy(args)
        del missing["spec"]["operations"][0]["recipe"]["tool"]["diameter_mm"]
        unfinished = self.tool(_PREPARE, missing)
        self.assertEqual(unfinished["status"], "incomplete")
        self.assertIn("tool.diameter_mm", unfinished["operations"][0]["missing_fields"])
        self.assertIsNone(unfinished["handoff_hash"])
        self.reject(_PREVIEW, missing | {"handoff_hash": "b"*64}, "CHINESE_ENGRAVING_HANDOFF_BLOCKED")

    def test_late_second_lane_selection_aba_source_scope_and_edited_receipt_cannot_replay(self):
        args, _, arc, _, extra = self.inputs()
        checked = self.tool(_PREPARE, args)
        query = args | {"handoff_hash": checked["handoff_hash"], "limit": 1}
        first = self.tool(_PREVIEW, query)
        with self.assertRaises(ToolError):
            self.tool(_PREVIEW, query | {"output": "not-a-writer.dxf"})
        crossed = deepcopy(query)
        crossed["spec"]["operations"].reverse()
        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=AssertionError("crossed hash before paths")):
            self.reject(_PREVIEW, crossed, "PREVIEW_MISMATCH")

        with patch.object(self.c, "_convex_line_region_toolpath_snapshot",
                          side_effect=WorkbenchError("LATE_LANE", "末道当前无法计算")) as last:
            self.reject(_PREVIEW, query, "LATE_LANE")
            last.assert_called_once()
        actual_pair = self.c._engraving_recipe_pair_snapshot

        def wrong_tail(*a, **kw):
            models, summary = actual_pair(*a, **kw)
            rough, later = models
            event = later.steps[-1]
            damaged = replace(event, end=(event.end[0]+.125, *event.end[1:]))
            return (rough, replace(later, steps=(*later.steps[:-1], damaged))), summary

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=wrong_tail):
            self.reject(_PREVIEW, query, "PREVIEW_MISMATCH")

        initial = self.c.document.selection
        actual = self.c._page_engraving_recipe_pair

        def late_selection(*a, **kw):
            value = actual(*a, **kw)
            self.c.select_entities([arc])
            self.c.select_entities(list(initial))
            return value

        with patch.object(self.c, "_page_engraving_recipe_pair", side_effect=late_selection):
            error = self.tool(_PREVIEW, query | dict(review_hash=first["review_hash"], operation_index=1), error=True)
        self.assertEqual(error["code"], "STALE_SELECTION")
        self.assertNotIn("page", error)
        self.assertEqual(self.c.document.selection, initial)
        self.reject(_PREPARE, args, "STALE_SELECTION")
        self.reject(_PREPARE, args | {"expected_selection_epoch": self.c.document.selection_epoch}, "TASK_RESULT_UNAVAILABLE")

        self.c = Commands()
        args, _, arc, _, _ = self.inputs(mirror=True)
        fresh = self.tool(_PREPARE, args)
        before = self.state()
        actual_pair = self.c._engraving_recipe_pair_snapshot

        def replace_receipt(*a, **kw):
            complete = actual_pair(*a, **kw)
            new = self.receipt(chinese.role(arc, "沿线"))
            self.assertEqual(new["status"], "no_change")
            self.assertEqual(new["revision"], args["expected_revision"])
            self.assertEqual(new["selection_epoch"], args["expected_selection_epoch"])
            return complete

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=replace_receipt):
            self.reject(_PREVIEW, args | {"handoff_hash": fresh["handoff_hash"]}, "TASK_RESULT_UNAVAILABLE")
        self.assertEqual(self.state(), before)
        self.c.undo(**self.c.guard())
        self.c.redo(**self.c.guard())
        self.reject(_PREVIEW, args | {"handoff_hash": fresh["handoff_hash"]}, "STALE_DOCUMENT")
