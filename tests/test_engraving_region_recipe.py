"""Explicit pocket-only recipe integration through actual Commands and MCP."""

import asyncio
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_recipe, eng_write_preflight, machining_setup, toolpath_model, toolpath_preview
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark


SOURCES = ("mode", "stock", "tool", "frame", "depth_mm", "max_stepdown_mm", "safety_z_mm", "stepover_mm")


class EngravingRegionRecipeTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.folder / "保留来源.txt").write_bytes(b"unchanged public synthetic document")

    def circle(self, x, y, radius):
        return self.c.create_circle([x, y], radius, **self.c.guard())["entity_id"]

    def polygon(self, pts, *, closed=True):
        return self.c.create_polyline(pts, closed, **self.c.guard())["entity_id"]

    def guard(self, outline, islands, annotations=None):
        assignments = ([mark(outline, "pocket"), *(mark(row, "island") for row in islands)]
                       if annotations is None else annotations)
        draft_hash = self.c.preview_engraving_intent(assignments, **self.c.guard())["draft_hash"]
        args = dict(assignments=assignments, draft_hash=draft_hash, pocket_id=outline, island_ids=islands, **self.c.guard())
        region = self.c.inspect_engraving_region(**args)
        return args | {"region_hash": region["region_hash"]}, region

    @staticmethod
    def recipe(mode, x=0, y=0, *, diameter=1.5):
        return {"mode": mode, "units": "mm", "stepover_mm": 1.0, "depth_mm": 1.375, "max_stepdown_mm": 0.75,
                "safety_z_mm": 3.125, "stock": {"stock_id": "trial-sheet", "bounds_work_mm": [-2, -2, 53, 52],
                                                "thickness_mm": 5.5},
                "tool": {"tool_id": "trial-cutter", "kind": "flat_end", "diameter_mm": diameter},
                "frame": {"frame_id": "trial-origin", "origin_drawing_xy_mm": [x, y],
                          "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
                "sources": dict.fromkeys(SOURCES, "offline_trial_value")}

    def read(self, recipe, context, recipe_hash=None, **kwargs):
        if recipe_hash is None:
            recipe_hash = self.c.inspect_engraving_region_recipe(recipe=recipe, **context)["recipe_hash"]
        return self.c.preview_engraving_region_toolpath(recipe=recipe, recipe_hash=recipe_hash, **context, **kwargs)

    def steps(self, recipe, context):
        first = self.read(recipe, context, limit=100)
        rows, page = list(first["steps"]), first
        while page["next_offset"] is not None:
            page = self.read(recipe, context, first["recipe_hash"], limit=100,
                             offset=page["next_offset"], model_hash=first["model_hash"])
            rows.extend(page["steps"])
        return first, rows

    def state(self):
        doc = self.c.document
        return (doc.drawing, doc.selection, doc.selection_epoch, doc.revision, doc._index, tuple(doc._history),
                tuple((p.name, p.read_bytes()) for p in self.folder.iterdir()))

    def refuse(self, code, fn, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as error:
            fn(*args, **kwargs)
        self.assertEqual(error.exception.code, code, str(error.exception))

    def test_rectangle_actual_cam_sequence_and_continuous_circle_and_wall_clearance_near_far(self):
        for ox, oy in ((0, 0), (-601_231.75, 762_103.375)):
            with self.subTest(origin=(ox, oy)):
                p = self.polygon([(ox, oy), (ox+45, oy), (ox+45, oy+36), (ox, oy+36)])
                disks = ((13.25, 11, 2.5), (29.5, 19.75, 4.125))
                circles = [self.circle(ox+x, oy+y, radius) for x, y, radius in disks]
                self.c.select_entities([circles[1]])
                args, valid = self.guard(p, circles)
                self.assertEqual(valid["s18_candidate_mode"], "pocket_raster")
                recipe = self.recipe("pocket_raster", ox, oy)
                before = self.state()
                first, rows = self.steps(recipe, args)
                self.assertEqual(first["scope"], "offline_engraving_region_toolpath")
                self.assertEqual(first["source"]["entity_ids"], [p, *circles])
                self.assertEqual(first["source"]["kind"], "offline_recipe_preview")
                self.assertEqual(first["verification"], "analytic_2d_multiple_circle_island_clearance")
                self.assertEqual(first["region_hash"], valid["region_hash"])
                self.assertFalse(first["machine_ready"])
                direct_args = {k: args[k] for k in ("assignments", "draft_hash", "pocket_id", "island_ids", "region_hash")}
                _, spec, setup = engraving_recipe.review_region(self.c.document, **direct_args, recipe=recipe)
                parameters = cam.parameters(spec)
                entities = self.c._cam_entities(self.c.document, [p, *circles])
                existing = cam.preview(entities, spec)
                setup = machining_setup.normalize(setup, parameters, allow_offline_trial=True)
                typed, = toolpath_preview.from_previews((("typed-comparison", [p, *circles], setup, existing),),
                                                        source_kind=toolpath_model.OFFLINE_RECIPE_SOURCE).operations
                self.assertEqual(rows, [{"index": i, **step.as_dict()} for i, step in enumerate(typed.steps)])
                cuts = [row for row in rows if row["motion"] == "cut"]
                self.assertGreater(len(cuts), 70)
                self.assertEqual({row["start_mm"][2] for row in cuts}, {-0.75, -1.375})
                r = Fraction(3, 4)
                for row in cuts:
                    ax, y, _ = map(Fraction, row["start_mm"])
                    bx, yy, _ = map(Fraction, row["end_mm"])
                    left, right = sorted((ax, bx))
                    self.assertEqual((row["entity_id"], row["type"], y), (p, "line", yy))
                    self.assertGreaterEqual(min(left, 45-right, y, 36-y), r)
                    for cx, cy, radius in disks:
                        dx = max(Fraction(cx)-right, left-Fraction(cx), Fraction(0))
                        self.assertGreaterEqual(dx**2 + (y-Fraction(cy))**2, (Fraction(radius)+r)**2)
                self.assertTrue(all(row["start_mm"][2] == row["end_mm"][2] == 3.125
                                    for row in rows if row["motion"] == "connect"))
                self.assertTrue(all(row["start_mm"] == prior["end_mm"] for prior, row in zip(rows, rows[1:])))
                self.assertEqual(self.state(), before)

    def test_other_existing_annular_eccentric_notched_and_slanted_modes(self):
        ring = self.circle(22, 20, 14)
        ring_island = self.circle(22, 20, 4)
        offset = self.circle(21.5, 24, 3.25)
        notch = self.polygon([(0, 0), (46, 0), (46, 34), (29, 34), (29, 20), (15, 20), (15, 34), (0, 34)])
        slant = self.polygon([(0, 0), (42, 0), (44, 16), (35, 19), (42, 38), (6, 41), (8, 26), (1, 17)])
        central = self.circle(18, 12, 1.5)
        before = self.state()
        for mode, outer, inner in (("annular_pocket", ring, ring_island), ("eccentric_pocket", ring, offset),
                                   ("cutout_island_pocket", notch, central), ("slanted_island_pocket", slant, central)):
            with self.subTest(mode=mode):
                params, verified = self.guard(outer, [inner])
                self.assertEqual(verified["s18_candidate_mode"], mode)
                first = self.read(self.recipe(mode), params, limit=5)
                self.assertEqual(first["parameters"]["mode"], mode)
                self.assertEqual(first["pocket_id"], outer)
                self.assertEqual(first["island_ids"], [inner])
                self.assertEqual(first["source"]["parameter_sources"]["stepover_mm"], "offline_trial_value")
                self.assertEqual({row["entity_id"] for row in first["steps"]}, {outer})
                self.assertFalse(first["machine_ready"])
        self.assertEqual(self.state(), before)

    def test_incomplete_ineligible_tamper_or_mismatch_never_calls_cutter(self):
        outer = self.polygon([(0, 0), (36, 0), (36, 29), (0, 29)])
        island = self.circle(10, 13, 2)
        params, _ = self.guard(outer, [island])
        recipe = self.recipe("pocket_raster")
        del recipe["stepover_mm"]
        del recipe["sources"]["stepover_mm"]
        del recipe["frame"]["origin_drawing_xy_mm"]
        with patch.object(cam, "preview", side_effect=AssertionError("No computation")) as generate:
            first = self.c.inspect_engraving_region_recipe(recipe=recipe, **params)
            self.assertEqual(first["missing_fields"], ["stepover_mm", "frame.origin_drawing_xy_mm", "sources.stepover_mm"])
            self.assertEqual(first["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
            self.assertFalse(first["configuration_complete"])
            self.assertFalse(first["toolpath_generated"])
            self.refuse("ENGRAVING_RECIPE_INCOMPLETE", self.read, recipe, params)
            self.refuse("ENGRAVING_REGION_MODE_MISMATCH", self.read, recipe | {"mode": "eccentric_pocket"}, params)
            self.refuse("INVALID_ENGRAVING_RECIPE", self.read, recipe | {"entity_ids": [island]}, params)
            self.refuse("STALE_ENGRAVING_REGION", self.read, recipe, params | {"region_hash": "a"*64})
            for bad, closed, annotation in (
                ([(0, 0), (36, 0), (36, 29), (0, 29), (0, .0625)], False,
                 dict(endpoint_intent="preview_close", max_gap_mm=.125)),
                ([(0, 0, .375), (36, 0), (36, 29), (0, 29)], True, {}),
                ([(0, 0), (36, 0), (18, 32)], True, {}),
            ):
                perimeter = self.polygon(bad, closed=closed)
                candidate, _ = self.guard(perimeter, [island], [mark(perimeter, "pocket", **annotation),
                                                                mark(island, "island")])
                self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, recipe, candidate)
            generate.assert_not_called()

    def test_greater_tool_occupancy_stock_and_mixed_page_guards(self):
        a = self.circle(20, 19, 12)
        b = self.circle(20, 19, 8)
        args, verified = self.guard(a, [b])
        self.assertTrue(verified["topology_valid"])
        recipe = self.recipe("annular_pocket")
        state = self.state()
        start = self.read(recipe, args, limit=1)
        large = self.recipe("annular_pocket", diameter=4.125)
        self.assertTrue(self.c.inspect_engraving_region_recipe(recipe=large, **args)["configuration_complete"])
        self.refuse("POCKET_CLEARANCE", self.read, large, args, limit=1)
        self.refuse("INVALID_STEPOVER", self.read, recipe | {"stepover_mm": 1.51}, args)
        self.refuse("INVALID_CONTOUR_DEPTH", self.read, recipe | {"depth_mm": 5.5}, args)
        tiny_stock = recipe | {"stock": recipe["stock"] | {"bounds_work_mm": [14, 13, 26, 25]}}
        self.refuse("SETUP_OUT_OF_STOCK", self.read, tiny_stock, args)
        revised = recipe | {"feed_mm_min": 51, "spindle_rpm": 500}
        current = self.read(revised, args, limit=1)
        self.assertEqual(current["s14_model_hash"], start["s14_model_hash"])
        self.assertEqual(current["steps"], start["steps"])
        self.refuse("STALE_ENGRAVING_RECIPE", self.read, revised, args, start["recipe_hash"], limit=1)
        self.refuse("PREVIEW_MISMATCH", self.read, revised, args, limit=1, offset=1, model_hash=start["model_hash"])
        self.assertEqual(self.state(), state)
        self.c.move_entities([b], [.25, .125], **self.c.guard())
        self.refuse("STALE_DOCUMENT", self.read, recipe, args)

    def test_actual_registered_mcp_and_offline_nonpromotable_source(self):
        outer = self.circle(21, 22, 13.5)
        island = self.circle(23, 16, 2.75)
        guard, _ = self.guard(outer, [island])
        args = guard | {"recipe": self.recipe("eccentric_pocket")}
        initial = self.c.inspect_engraving_region_recipe(**args)
        req = args | {"recipe_hash": initial["recipe_hash"], "limit": 100}
        full, steps = self.steps(args["recipe"], guard)
        before = self.state()

        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def invoke():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.folder)
                inspection = (await api.call_tool("inspect_engraving_region_recipe", args)).structured_content["result"]
                self.assertEqual(inspection, initial)
                route = "preview_engraving_region_toolpath"
                head = (await api.call_tool(route, req)).structured_content["result"]
                self.assertEqual(head, full)
                with self.assertRaises(ToolError):
                    await api.call_tool(route, req | {"output_path": "never.eng"})
        asyncio.run(invoke())
        self.assertEqual(self.state(), before)

        typed = {key: full[key] for key in ("operation_id", "tool", "frame", "source")} | {
            "steps": [{key: value for key, value in row.items() if key != "index"} for row in steps],
        }
        model = toolpath_model.parse_toolpath({"schema_version": 1, "scope": full["model_scope"],
                                             "units": "mm", "operations": [typed]})
        self.refuse("INVALID_ENG_PREFLIGHT_SOURCE", eng_write_preflight.planar, 0, full["operation_id"],
                    model.operations[0], {"scope": full["model_scope"]}, {}, {})
        self.assertFalse(self.c.document.drawing.cam_operations)
