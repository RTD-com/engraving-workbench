"""Synthetic role-to-recipe read-only integration on the original S17 motion engine."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, eng_write_preflight, engraving_recipe, machining_setup, toolpath_model
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark


FIELDS = ("mode", "compensation", "stock", "tool", "frame", "depth_mm", "max_stepdown_mm", "safety_z_mm")
TRIAL = "offline_trial_value"


class EngravingRecipeTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "与配方无关.txt").write_bytes(b"public synthetic sentinel")

    def state(self):
        doc = self.c.document
        return (doc.drawing, doc.selection, doc.selection_epoch, doc.revision, doc._index, tuple(doc._history),
                tuple((p.name, p.read_bytes()) for p in self.workspace.iterdir()))

    def refuse(self, expected, call, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as fault:
            call(*args, **kwargs)
        self.assertEqual(fault.exception.code, expected, str(fault.exception))

    def fixture(self, ox=0, oy=0):
        c = self.c
        # Strongly dissimilar source entities; one closed stroke is still a stroke.
        small = c.create_polyline([(ox+5, oy+4, -1), (ox+11, oy+4), (ox+13, oy+6)], **c.guard())["entity_id"]
        closed = c.create_polyline([(ox+22, oy+10, +1), (ox+28, oy+10), (ox+25, oy+15)],
                                   closed=True, **c.guard())["entity_id"]
        island = c.create_circle((ox+22, oy+21), 2, **c.guard())["entity_id"]
        c.select_entities([island])
        assignments = [mark(small, "on_line"), mark(island, "island"), mark(closed, "on_line")]
        spec = {"entity_ids": [closed, small], "mode": "on_line", "compensation": "none", "units": "mm",
                "depth_mm": 1.375, "max_stepdown_mm": 0.75, "safety_z_mm": 3.125,
                "stock": {"stock_id": "trial-stock", "bounds_work_mm": [0, 0, 40, 29], "thickness_mm": 4.5},
                "tool": {"tool_id": "trial-flat", "kind": "flat_end", "diameter_mm": 1.125},
                "frame": {"frame_id": "trial-origin", "origin_drawing_xy_mm": [ox, oy],
                          "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
                "sources": dict.fromkeys(FIELDS, TRIAL)}
        h = c.preview_engraving_intent(assignments, **c.guard())["draft_hash"]
        return spec, dict(assignments=assignments, draft_hash=h, **c.guard()), small, closed, island

    def inspect(self, recipe, guard):
        return self.c.inspect_engraving_recipe(recipe=recipe, **guard)

    def read(self, recipe, guard, recipe_hash=None, **kwargs):
        ticket = self.inspect(recipe, guard)["recipe_hash"] if recipe_hash is None else recipe_hash
        return self.c.preview_engraving_recipe_toolpath(recipe=recipe, **guard, recipe_hash=ticket, **kwargs)

    def test_missing_geometry_never_reaches_existing_s17_but_zero_origin_is_explicit(self):
        recipe, at, *_ = self.fixture()
        before = self.state()
        del recipe["frame"]["origin_drawing_xy_mm"]
        del recipe["depth_mm"]
        del recipe["sources"]["stock"]
        with patch.object(self.c, "_design_toolpath_model", wraps=self.c._design_toolpath_model) as generate:
            missing = self.inspect(recipe, at)
            self.assertEqual(missing["missing_fields"], ["depth_mm", "frame.origin_drawing_xy_mm", "sources.stock"])
            self.assertEqual(missing["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
            self.assertFalse(missing["configuration_complete"])
            self.refuse("ENGRAVING_RECIPE_INCOMPLETE", self.read, recipe, at)
            generate.assert_not_called()
            recipe["frame"]["origin_drawing_xy_mm"] = [0, 0]
            recipe["depth_mm"] = 1.375
            recipe["sources"]["stock"] = TRIAL
            complete = self.inspect(recipe, at)
            self.assertTrue(complete["configuration_complete"])
            self.assertFalse(complete["toolpath_generated"])
            self.assertNotEqual(missing["recipe_hash"], complete["recipe_hash"])
            self.refuse("STALE_ENGRAVING_RECIPE", self.read, recipe, at, missing["recipe_hash"])
            generate.assert_not_called()
            model = self.read(recipe, at)
            generate.assert_called_once()
            self.assertEqual(model["frame"]["origin_drawing_xy_mm"], [0, 0])
            self.assertEqual(model["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
            self.assertFalse(model["machine_ready"])
        self.assertEqual(before, self.state())

    def test_exact_original_true_arcs_closed_stroke_order_and_page_provenance(self):
        for origin in ((0, 0), (-713_125.75, 592_118.325)):
            with self.subTest(origin=origin):
                recipe, at, arc_id, closed, island = self.fixture(*origin)
                before = self.state()
                first = self.read(recipe, at, limit=2)
                self.assertEqual(first["entity_ids"], [closed, arc_id])
                self.assertEqual(first["source"]["kind"], toolpath_model.OFFLINE_RECIPE_SOURCE)
                self.assertTrue(all(value == TRIAL for value in first["source"]["parameter_sources"].values()))
                self.assertNotEqual(first["model_hash"], first["s14_model_hash"])
                all_rows = []
                page = first
                while page:
                    all_rows.extend(page["steps"])
                    self.assertEqual(page["model_hash"], first["model_hash"])
                    next_off = page["next_offset"]
                    page = None if next_off is None else self.read(
                        recipe, at, limit=3, offset=next_off, model_hash=first["model_hash"])
                cuts = [row for row in all_rows if row["motion"] == "cut"]
                self.assertEqual({row["entity_id"] for row in all_rows}, {closed, arc_id})
                self.assertEqual([row["sweep_deg"] for row in cuts if row["type"] == "arc"], [180, -180]*2)
                self.assertEqual([row["entity_id"] for row in cuts[:5]], [closed]*3+[arc_id]*2)
                self.assertEqual(set(row["start_mm"][2] for row in cuts), {-0.75, -1.375})
                self.assertEqual([row["path_closed"] for row in cuts[:5]], [True]*3+[False]*2)
                opening_arc = cuts[0]
                self.assertEqual(opening_arc["start_mm"], [22, 10, -0.75])
                self.assertEqual(opening_arc["end_mm"], [28, 10, -0.75])
                self.assertEqual(opening_arc["center_mm"], [25, 10, -0.75])
                self.assertNotIn(island, first["source"]["entity_ids"])
                feed_set = recipe | {"feed_mm_min": 275.25, "spindle_rpm": 12500}
                new = self.read(feed_set, at, limit=2)
                self.assertEqual(new["steps"], first["steps"])
                self.assertEqual(new["s14_model_hash"], first["s14_model_hash"])
                self.assertNotEqual(new["model_hash"], first["model_hash"])
                self.refuse("PREVIEW_MISMATCH", self.read, feed_set, at, offset=2, model_hash=first["model_hash"])
                self.assertEqual(self.state(), before)

    def test_block_all_of_invalid_late_role_hidden_locked_stored_conflict_and_recipe_violations(self):
        recipe, at, arc_id, closed, island = self.fixture()
        c = self.c
        for name in ("hidden", "locked"):
            c.create_layer(name, **c.guard())
        hidden = c.create_line((3, 9), (6, 9), layer="hidden", **c.guard())["entity_id"]
        locked = c.create_line((3, 7), (6, 7), layer="locked", **c.guard())["entity_id"]
        c.update_layer("hidden", off=True, **c.guard())
        c.update_layer("locked", locked=True, **c.guard())
        stored = c.create_line((3, 8), (6, 8), **c.guard())["entity_id"]
        c.set_contour_roles([mark(stored, "ignore")], **c.guard())
        unassigned = c.create_line((3, 10), (6, 10), **c.guard())["entity_id"]
        assignments = at["assignments"] + [mark(key, "on_line") for key in (hidden, locked, stored)]
        at = dict(assignments=assignments, draft_hash=c.preview_engraving_intent(assignments, **c.guard())["draft_hash"],
                  **c.guard())
        before = self.state()
        with patch.object(c, "_design_toolpath_model", wraps=c._design_toolpath_model) as generator:
            for invalid in (island, hidden, locked, stored, unassigned, "missing"):
                blocked = recipe | {"entity_ids": [closed, invalid]}
                self.refuse("ENGRAVING_RECIPE_TARGET", self.inspect, blocked, at)
                self.refuse("ENGRAVING_RECIPE_TARGET", self.read, blocked, at, "not-a-ticket")
            for altered in ({"mode": "closed_profile"}, {"compensation": "inside"}, {"units": "in"},
                            {"max_stepdown_mm": 0}, {"feed_mm_min": -1}, {"spindle_rpm": True},
                            {"origin_drawing_xy_mm": [99, 2]}, {"entity_ids": [arc_id, arc_id]}):
                self.refuse("INVALID_ENGRAVING_RECIPE", self.inspect, recipe | altered, at)
            generator.assert_not_called()
        late = c.create_line((8, 8), (43, 11), **c.guard())["entity_id"]
        assignments += [mark(late, "on_line")]
        at = dict(assignments=assignments, draft_hash=c.preview_engraving_intent(assignments, **c.guard())["draft_hash"],
                  **c.guard())
        late_invalid = recipe | {"entity_ids": [arc_id, late]}
        before_late = self.state()
        self.refuse("OUT_OF_BOUNDS", self.read, late_invalid, at, limit=1)
        self.assertEqual(before_late, self.state())
        self.assertEqual(before[-1], before_late[-1])

    def test_trial_provenance_is_not_accepted_for_old_s13_s17_saved_or_eng_consumers(self):
        recipe, at, *_ = self.fixture()
        c = self.c
        model = self.read(recipe, at, limit=100)
        _, spec, setup = engraving_recipe.review(c.document, at["assignments"], at["draft_hash"], recipe)
        self.refuse("INVALID_MACHINING_SETUP", c.preview_design_toolpath,
                    recipe["entity_ids"], spec, setup, "trace", **c.guard())
        with self.assertRaises(ValueError):
            machining_setup.normalize(setup, cam.parameters(spec))
        with self.assertRaises(WorkbenchError):
            c.inspect_eng_write_preflight([model["operation_id"]], **c.guard())
        op = {key: model[key] for key in ("operation_id", "frame", "tool", "source")}
        op["steps"] = [{key: value for key, value in row.items() if key != "index"} for row in model["steps"]]
        syntax = {"schema_version": 1, "scope": model["model_scope"], "units": "mm", "operations": [op]}
        parsed, = toolpath_model.parse_toolpath(syntax).operations
        self.refuse("INVALID_ENG_PREFLIGHT_SOURCE", eng_write_preflight.planar, 0, op["operation_id"], parsed,
                    {"scope": model["model_scope"], "model_hash": model["s14_model_hash"]}, setup, cam.parameters(spec))
        counterfeit = deepcopy(syntax)
        counterfeit["operations"][0]["source"]["kind"] = "computed_offline_preview"
        self.refuse("INVALID_TOOLPATH", toolpath_model.parse_toolpath, counterfeit)
        with_event = deepcopy(syntax)
        first = with_event["operations"][0]["steps"][0]
        with_event["operations"][0]["steps"].insert(0, {"type": "event", "event": "tool_change",
            "at_mm": first["start_mm"], "tool_id": setup["tool"]["tool_id"]})
        self.refuse("INVALID_TOOLPATH", toolpath_model.parse_toolpath, with_event)
        self.assertEqual(c.document.drawing.cam_operations, ())

    def test_real_registered_mcp_inspection_and_page_are_same_one_way_read(self):
        recipe, at, *_ = self.fixture()
        c = self.c
        before = self.state()
        args = dict(recipe=recipe, **at)
        request = lambda ws, tool, values: LocalCommandServer._execute(
            SimpleNamespace(commands=c, workspace=ws), json.dumps({"tool": tool, "arguments": values}).encode())

        async def invoke():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                server = make_server(self.workspace)
                read = "inspect_engraving_recipe"
                generate = "preview_engraving_recipe_toolpath"
                reviewed = (await server.call_tool(read, args)).structured_content["result"]
                self.assertEqual(reviewed, c.inspect_engraving_recipe(**args))
                issued = args | {"recipe_hash": reviewed["recipe_hash"], "limit": 1}
                first = (await server.call_tool(generate, issued)).structured_content["result"]
                self.assertEqual(first, c.preview_engraving_recipe_toolpath(**issued))
                next_page = issued | {"offset": first["next_offset"], "model_hash": first["model_hash"]}
                self.assertEqual((await server.call_tool(generate, next_page)).structured_content["result"],
                                 c.preview_engraving_recipe_toolpath(**next_page))
                with self.assertRaises(ToolError):
                    await server.call_tool(generate, issued | {"output_path": "never.eng"})
        asyncio.run(invoke())
        self.assertEqual(self.state(), before)
