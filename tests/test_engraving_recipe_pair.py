"""Registered read-only review of an independent line/arc trace and rectangular keepout."""

import asyncio
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import toolpath_model
from engraving.commands import Commands
from engraving.document import Document, WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark


MODE = "rectangular_island_pocket"
TWO_MODE = "two_rectangular_islands_pocket"


def rect(left, bottom, right, top):
    return [(left, bottom), (right, bottom), (right, top), (left, top)]


class EngravingRecipePairTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "unrelated.txt").write_bytes(b"ordinary file")

    def state(self):
        doc = self.c.document
        return (doc.drawing, doc.revision, doc.selection, doc.selection_epoch, doc._index, tuple(doc._history),
                tuple((p.name, p.read_bytes()) for p in self.workspace.iterdir()))

    def fixture(self, base=(0, 0), reverse=False, *, two=False, narrow=False):
        c = self.c
        u, v = base
        mode = TWO_MODE if two else MODE
        width = 65.625 if two else 48.5
        perimeter = (u, v, u+width, v+39.25)
        keepout = (u+13.25, v+10.625, u+32.875, v+27.5)
        outer = c.create_polyline(rect(*perimeter), closed=True, **c.guard())["entity_id"]
        island = c.create_polyline(rect(*keepout)[::-1], closed=True, **c.guard())["entity_id"]
        ids = [island]
        keepouts = [keepout]
        if two:
            second = (u+(36 if narrow else 44.5), v+16.75, u+54.5, v+31.625)
            keepouts.append(second)
            ids.insert(0, c.create_polyline(rect(*second), closed=True, **c.guard())["entity_id"])
        line = c.create_polyline([(u+7.5, v-5.25, -1), (u+11.5, v-5.25), (u+16, v-7)],
                                 **c.guard())["entity_id"]
        hold = c.create_circle((u+8, v+45), 1, **c.guard())["entity_id"]
        c.select_entities([hold])
        assignments = [mark(hold, "hold"), *(mark(key, "island") for key in ids),
                       mark(line, "on_line"), mark(outer, "pocket")]
        draft = c.preview_engraving_intent(assignments, **c.guard())
        common = dict(assignments=assignments, draft_hash=draft["draft_hash"], **c.guard())
        review = c.inspect_engraving_region(pocket_id=outer, island_ids=ids, **common)
        self.assertEqual(review["s18_candidate_mode"], mode)

        def declarations(kind, dx, dy, tool, diameter):
            sources = ("mode", "depth_mm", "max_stepdown_mm", "safety_z_mm", "stock", "tool", "frame",
                       "compensation" if kind == "on_line" else "stepover_mm")
            return dict(mode=kind, units="mm", depth_mm=1.375 if kind == "on_line" else 1.625,
                        max_stepdown_mm=.75, safety_z_mm=4.25 if kind == TWO_MODE else 3.125,
                        stock=dict(stock_id="trial-stock", thickness_mm=7,
                                   bounds_work_mm=[-4-dx, -9-dy, max(55, width+2)-dx, 49-dy]),
                        tool=dict(tool_id=tool, kind="flat_end", diameter_mm=diameter),
                        frame=dict(frame_id=kind+"-datum", xy_axes="drawing_xy_aligned", z_zero="stock_top",
                                   origin_drawing_xy_mm=[u+dx, v+dy]),
                        sources=dict.fromkeys(sources, "offline_trial_value"))

        on_line = dict(kind="on_line", recipe=declarations("on_line", 2.125, -1.25, "trial-stroke", 1.125)
                       | dict(entity_ids=[line], compensation="none"))
        on_line["recipe_hash"] = c.inspect_engraving_recipe(recipe=on_line["recipe"], **common)["recipe_hash"]
        pocket = dict(kind=mode, pocket_id=outer, region_hash=review["region_hash"],
                      recipe=declarations(mode, -4.25, 3.375, "trial-pocket", 3.25) | dict(stepover_mm=2.375))
        pocket |= {"island_ids": ids} if two else {"island_id": island}
        ctx = dict(pocket_id=outer, island_ids=ids, region_hash=pocket["region_hash"])
        pocket["recipe_hash"] = c.inspect_engraving_region_recipe(recipe=pocket["recipe"], **ctx, **common)["recipe_hash"]
        ordered = [pocket, on_line] if reverse else [on_line, pocket]
        return common | {"operations": ordered}, perimeter, tuple(keepouts) if two else keepout

    def refuse(self, code, request, **kwargs):
        with self.assertRaises(WorkbenchError) as ctx:
            self.c.preview_engraving_recipe_pair(**request, **kwargs)
        self.assertEqual(ctx.exception.code, code, str(ctx.exception))
        return str(ctx.exception)

    def registered(self, request, *, _error=False, **kwargs):
        def invoke(workspace, name, args):
            payload = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), payload)

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=invoke) as mcp:
                result = await make_server(self.workspace).call_tool("preview_engraving_recipe_pair", request | kwargs)
                mcp.assert_called_once()
                return result.structured_content["error" if _error else "result"]
        return asyncio.run(call())

    def individual(self, request, index, **kwargs):
        op = request["operations"][index]
        args = {k: v for k, v in request.items() if k != "operations"}
        args |= {k: op[k] for k in ("recipe", "recipe_hash")}
        if op["kind"] == "on_line":
            return self.c.preview_engraving_recipe_toolpath(**args, **kwargs)
        islands = op["island_ids"] if op["kind"] == TWO_MODE else [op["island_id"]]
        return self.c.preview_engraving_region_toolpath(**args, **kwargs, pocket_id=op["pocket_id"],
            island_ids=islands, region_hash=op["region_hash"])

    def test_near_and_far_two_operations_match_actual_sources_motion_and_order(self):
        for base, reverse in (((0, 0), False), ((-659_123.25, 567_876.5), True)):
            with self.subTest(base=base, reverse=reverse):
                request, perimeter, keepout = self.fixture(base, reverse)
                before = self.state()
                pair = self.c.preview_engraving_recipe_pair(**request, limit=2)
                self.assertEqual(pair, self.registered(request, limit=2))
                self.assertEqual(pair["scope"], "offline_engraving_recipe_pair")
                self.assertEqual(pair["draft_hash"], request["draft_hash"])
                self.assertEqual(pair["revision"], request["expected_revision"])
                self.assertEqual([r["kind"] for r in pair["operations"]], [r["kind"] for r in request["operations"]])
                self.assertEqual(pair["step_count"], sum(r["step_count"] for r in pair["operations"]))
                self.assertEqual(pair["same_declared_context"], dict(stock=False, tool=False, frame=False))
                self.assertTrue(all(pair[k] is False for k in ("supports_save", "supports_export", "machine_ready",
                                                               "inter_operation_motions_generated")))
                self.assertNotIn("steps", pair)
                self.assertNotIn("model_hash", pair)
                for index, summary in enumerate(pair["operations"]):
                    with self.subTest(operation_index=index):
                        original = self.individual(request, index, limit=100)
                        self.assertEqual({k: v for k, v in original.items()
                                          if k not in ("offset", "next_offset", "steps")},
                                         {k: v for k, v in summary.items() if k not in ("operation_index", "kind")})
                        self.assertEqual(summary["source"]["kind"], "offline_recipe_preview")
                        self.assertEqual(summary["machine_parameters"], dict(feed_mm_min=None, spindle_rpm=None))
                        rows, offset = [], 0
                        while offset is not None:
                            page = self.c.preview_engraving_recipe_pair(**request, batch_hash=pair["batch_hash"],
                                        operation_index=index, offset=offset, limit=43)["page"]
                            self.assertEqual(page["model_hash"], summary["model_hash"])
                            self.assertEqual(page["operation_index"], index)
                            self.assertEqual(page["offset"], offset)
                            rows.extend(page["steps"])
                            offset = page["next_offset"]
                        self.assertEqual(rows[:100], original["steps"])
                        self.assertEqual([r["index"] for r in rows], list(range(summary["step_count"])))
                        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(rows, rows[1:])))
                        self.assertTrue(all("feed_mm_min" not in r and "spindle_rpm" not in r for r in rows))
                        self.assertEqual(rows[0]["motion"], "approach")
                        self.assertEqual(rows[-1]["motion"], "retract")
                        cuts = [r for r in rows if r["motion"] == "cut"]
                        ox, oy = map(Fraction, summary["frame"]["origin_drawing_xy_mm"])
                        if summary["kind"] == "on_line":
                            arcs = [r for r in cuts if r["type"] == "arc"]
                            u, v = base
                            self.assertEqual([r["sweep_deg"] for r in arcs], [-180, -180])
                            self.assertEqual(set(r["start_mm"][2] for r in cuts), {-.75, -1.375})
                            self.assertEqual((Fraction(arcs[0]["center_mm"][0])+ox,
                                              Fraction(arcs[0]["center_mm"][1])+oy), (u+9.5, v-5.25))
                        else:
                            left, bottom, right, top = map(Fraction, perimeter)
                            il, ib, ir, it = map(Fraction, keepout)
                            radius = Fraction(13, 8)
                            self.assertEqual(set(r["start_mm"][2] for r in cuts), {-.75, -1.5, -1.625})
                            for cut in cuts:
                                x0, y0, z0 = cut["start_mm"]
                                x1, y1, z1 = cut["end_mm"]
                                self.assertEqual((y0, z0), (y1, z1))
                                low, high = sorted((Fraction(x0)+ox, Fraction(x1)+ox))
                                y = Fraction(y0)+oy
                                self.assertGreaterEqual(min(low-left, right-high, y-bottom, top-y), radius)
                                dx = max(il-high, low-ir, 0)
                                dy = max(ib-y, y-it, 0)
                                self.assertGreaterEqual(dx*dx+dy*dy, radius**2)
                    self.assertEqual(before, self.state())

    def test_two_rectangles_and_trace_preserve_complete_individual_paths_and_distinct_frames(self):
        for base, reverse in (((0, 0), False), ((625125.25, -472677.625), True)):
            with self.subTest(base=base, reverse=reverse):
                args, perimeter, keepouts = self.fixture(base, reverse, two=True)
                before = self.state()
                first = self.registered(args, limit=23)
                self.assertEqual(first, self.c.preview_engraving_recipe_pair(**args, limit=23))
                self.assertEqual(first["same_declared_context"], dict(stock=False, tool=False, frame=False))
                self.assertTrue(all(not first[key] for key in ("machine_ready", "supports_save", "supports_export",
                                                               "inter_operation_motions_generated")))
                self.assertNotIn("steps", first)
                for i, operation in enumerate(first["operations"]):
                    spec = args["operations"][i]
                    individual = self.individual(args, i, limit=23)
                    self.assertEqual(operation["model_hash"], individual["model_hash"])
                    page = dict(operation_index=i, batch_hash=first["batch_hash"], offset=0, limit=23)
                    self.assertEqual(self.registered(args, **page)["page"]["steps"], individual["steps"])
                    motions = []
                    while page["offset"] is not None:
                        pair_page = self.c.preview_engraving_recipe_pair(**args, **page)["page"]
                        single_page = self.individual(args, i, offset=page["offset"], limit=23,
                                                      model_hash=operation["model_hash"])
                        self.assertEqual(pair_page["steps"], single_page["steps"])
                        motions.extend(pair_page["steps"])
                        page["offset"] = pair_page["next_offset"]
                    self.assertEqual(len(motions), operation["step_count"])
                    self.assertEqual((motions[0]["motion"], motions[-1]["motion"]), ("approach", "retract"))
                    self.assertEqual([m["index"] for m in motions], list(range(operation["step_count"])))
                    cuts = [m for m in motions if m["motion"] == "cut"]
                    ox, oy = operation["frame"]["origin_drawing_xy_mm"]
                    self.assertEqual((ox, oy), tuple(spec["recipe"]["frame"]["origin_drawing_xy_mm"]))
                    if spec["kind"] == "on_line":
                        self.assertEqual([m["sweep_deg"] for m in cuts if m["type"] == "arc"], [-180, -180])
                        continue

                    self.assertEqual(operation["island_ids"], spec["island_ids"])
                    self.assertEqual(operation["source"]["entity_ids"], [spec["pocket_id"], *spec["island_ids"]])
                    self.assertEqual(operation["verification"],
                                     "analytic_2d_two_rectangular_islands_conservative_square_keepouts")
                    self.assertTrue(all(m["start_mm"][2] == m["end_mm"][2] == 4.25
                                        for m in motions if m["motion"] == "connect"))
                    self.assertEqual({m["start_mm"][2] for m in cuts}, {-.75, -1.5, -1.625})
                    overlap = defaultdict(int)
                    radius = Fraction(13, 8)
                    left, bottom, right, top = map(Fraction, perimeter)
                    for cut in cuts:
                        a, b = cut["start_mm"], cut["end_mm"]
                        self.assertEqual((a[1], a[2]), (b[1], b[2]))
                        lo, hi = sorted((Fraction(a[0]+ox), Fraction(b[0]+ox)))
                        y = Fraction(a[1]+oy)
                        self.assertGreater(min(lo-left, right-hi, y-bottom, top-y), radius)
                        for il, ib, ir, it in keepouts:
                            dx = max(il-hi, lo-ir, 0)
                            dy = max(ib-y, y-it, 0)
                            self.assertGreater(dx*dx + dy*dy, radius**2)
                        if all(ib <= y <= it for _, ib, _, it in keepouts):
                            overlap[(a[2], y)] += 1
                    self.assertEqual({z for z, _ in overlap}, {-.75, -1.5, -1.625})
                    self.assertEqual(set(overlap.values()), {3})
                self.assertEqual(self.state(), before)

    def test_double_rectangle_scope_stale_order_and_late_refusal_never_return_a_partial_page(self):
        args, *_ = self.fixture(two=True)
        line, original = args["operations"]
        kept = self.state()
        first = self.c.preview_engraving_recipe_pair(**args, limit=1)
        ids = original["island_ids"]
        for malformed in ([ids[0]], [*ids, ids[0]], [ids[0], ids[0]], [ids[0], original["pocket_id"]],
                          [ids[0], False], tuple(ids), None):
            with self.subTest(malformed=malformed):
                supplied = original | {"island_ids": malformed}
                self.refuse("INVALID_ARGUMENT", args | {"operations": [line, supplied]}, limit=1)
        for mismatch in (original | {"island_id": ids[0]}, original | {"kind": MODE}):
            malformed = args | {"operations": [line, mismatch]}
            self.refuse("INVALID_ARGUMENT", malformed, limit=1)
            with self.assertRaises(ToolError):
                self.registered(malformed, limit=1)
        single = {k: v for k, v in original.items() if k != "island_ids"} | {
            "kind": MODE, "island_id": ids[0], "recipe": original["recipe"] | {"mode": MODE},
        }
        self.refuse("INVALID_ARGUMENT", args | {"operations": [single, original]}, limit=1)

        common = {k: v for k, v in args.items() if k != "operations"}
        changed = original | {"island_ids": ids[::-1]}
        stale = args | {"operations": [line, changed]}
        self.refuse("STALE_ENGRAVING_REGION", stale, limit=1)
        scope = dict(pocket_id=changed["pocket_id"], island_ids=changed["island_ids"])
        changed["region_hash"] = self.c.inspect_engraving_region(**common, **scope)["region_hash"]
        changed["recipe_hash"] = self.c.inspect_engraving_region_recipe(
            **common, **scope, recipe=original["recipe"], region_hash=changed["region_hash"])["recipe_hash"]
        fresh = self.registered(stale, limit=1)
        self.assertEqual(fresh["page"], first["page"])
        self.assertNotEqual(fresh["batch_hash"], first["batch_hash"])
        self.refuse("PREVIEW_MISMATCH", stale, operation_index=1, batch_hash=first["batch_hash"])
        self.assertEqual(self.state(), kept)

        blocked, *_ = self.fixture(two=True, narrow=True)
        before = self.state()
        self.assertTrue(self.individual(blocked, 0, limit=1)["steps"])
        denied = self.registered(blocked, _error=True, limit=1)
        self.assertEqual(denied["code"], "POCKET_ISLAND_CLEARANCE")
        self.assertIn("第 2 道", denied["message"])
        self.assertNotIn("steps", denied)
        self.assertEqual(self.state(), before)
        self.refuse("STALE_DOCUMENT", stale, operation_index=1, batch_hash=fresh["batch_hash"])

    def test_whole_request_rejects_bad_late_geometry_missing_and_wrong_scope(self):
        request, *_ = self.fixture()
        before = self.state()
        invalid = deepcopy(request)
        late = invalid["operations"][1]
        ctx = {k: v for k, v in invalid.items() if k != "operations"} | dict(
            pocket_id=late["pocket_id"], island_ids=[late["island_id"]], region_hash=late["region_hash"])
        late["recipe"]["tool"]["diameter_mm"] = 13.
        late["recipe_hash"] = self.c.inspect_engraving_region_recipe(recipe=late["recipe"], **ctx)["recipe_hash"]
        self.assertIn("第 2 道", self.refuse("POCKET_ISLAND_CLEARANCE", invalid, limit=1))
        error = self.registered(invalid, limit=1, _error=True)
        self.assertEqual(error["code"], "POCKET_ISLAND_CLEARANCE")
        self.assertIn("第 2 道", error["message"])
        self.assertNotIn("steps", error)
        late["recipe"]["frame"]["origin_drawing_xy_mm"] = None
        late["recipe_hash"] = self.c.inspect_engraving_region_recipe(recipe=late["recipe"], **ctx)["recipe_hash"]
        self.assertIn("frame.origin_drawing_xy_mm", self.refuse("ENGRAVING_RECIPE_INCOMPLETE", invalid, limit=1))
        for patch_values, code in (
            ({"region_hash": "0"*64}, "STALE_ENGRAVING_REGION"),
            ({"recipe_hash": "0"*64}, "STALE_ENGRAVING_RECIPE"),
            ({"recipe": request["operations"][1]["recipe"] | {"mode": "annular_pocket"}}, "INVALID_ENGRAVING_RECIPE"),
            ({"output_path": "unasked.obj"}, "INVALID_ARGUMENT"),
        ):
            changed = deepcopy(request)
            changed["operations"][1].update(patch_values)
            self.refuse(code, changed, limit=1)
        for rows in (request["operations"][:1], request["operations"]*2, request["operations"][:1]*2):
            self.refuse("INVALID_ARGUMENT", request | {"operations": rows})
        self.assertEqual(before, self.state())

    def test_joint_hash_rejects_reordered_edited_other_operation_and_old_document(self):
        request, *_ = self.fixture()
        first = self.c.preview_engraving_recipe_pair(**request, limit=1)
        model, digest = first["operations"][0]["model_hash"], first["batch_hash"]
        self.refuse("PREVIEW_MISMATCH", request, operation_index=1)
        self.refuse("PREVIEW_MISMATCH", request, offset=1)
        self.refuse("INVALID_ARGUMENT", request, operation_index=True)
        self.refuse("INVALID_ARGUMENT", request, offset=first["operations"][0]["step_count"]+1, batch_hash=digest)
        self.refuse("PREVIEW_MISMATCH", request, offset=1, batch_hash=model)
        reverse = request | {"operations": request["operations"][::-1]}
        self.refuse("PREVIEW_MISMATCH", reverse, operation_index=1, batch_hash=digest)

        # An observational change on the undisplayed operation still retires every old page.
        changed = deepcopy(request)
        pocket = changed["operations"][1]
        pocket["recipe"]["feed_mm_min"] = 421.375
        args = {k: v for k, v in changed.items() if k != "operations"}
        pocket["recipe_hash"] = self.c.inspect_engraving_region_recipe(
            recipe=pocket["recipe"], pocket_id=pocket["pocket_id"], island_ids=[pocket["island_id"]],
            region_hash=pocket["region_hash"], **args)["recipe_hash"]
        next_preview = self.c.preview_engraving_recipe_pair(**changed, limit=1)
        self.assertEqual(first["page"], next_preview["page"])
        self.assertEqual(next_preview["operations"][1]["machine_parameters"],
                         dict(feed_mm_min=421.375, spindle_rpm=None))
        self.assertNotEqual(digest, next_preview["batch_hash"])
        self.refuse("PREVIEW_MISMATCH", changed, offset=1, batch_hash=digest)
        cutoff = max(r["step_count"] for r in first["operations"])
        with patch.object(toolpath_model, "MAX_STEPS", cutoff):
            self.refuse("TOOLPATH_LIMIT", request, limit=1)

        # Unrelated selection is not an implicit parameter; actual geometry revisions are.
        self.c.select_entities([request["operations"][1]["island_id"]])
        self.assertEqual(first, self.c.preview_engraving_recipe_pair(**request, limit=1))
        self.c.move_entities(request["operations"][0]["recipe"]["entity_ids"], (1, 0), **self.c.guard())
        self.refuse("STALE_DOCUMENT", request, batch_hash=digest, operation_index=1)
        self.refuse("STALE_ENGRAVING_INTENT", request | self.c.guard(), batch_hash=digest, operation_index=1)

    def test_even_a_context_replaced_during_the_second_calculation_never_returns_an_early_page(self):
        request, *_ = self.fixture()
        old = self.c.document
        replacement = Document(old.drawing)
        replacement.id, replacement.revision = old.id, old.revision
        calculate = self.c._engraving_region_toolpath_snapshot

        def swap_during_second(*args):
            snapshot = calculate(*args)
            self.c.document = replacement
            return snapshot

        before = self.state()
        with patch.object(self.c, "_engraving_region_toolpath_snapshot", side_effect=swap_during_second):
            self.refuse("STALE_DOCUMENT", request, limit=1)
        self.assertIs(self.c.document, replacement)
        self.c.document = old
        self.assertEqual(self.state(), before)

    def test_registered_page_and_schema_and_not_saved_or_exportable(self):
        request, *_ = self.fixture()
        first = self.registered(request)
        page = dict(operation_index=1, batch_hash=first["batch_hash"], offset=3, limit=2)
        self.assertEqual(self.registered(request, **page), self.c.preview_engraving_recipe_pair(**request, **page))
        with self.assertRaises(ToolError):
            self.registered(request, output_path="unasked.eng")
        with self.assertRaises(ToolError):
            self.registered(request | {"operations": [request["operations"][0], request["operations"][1] |
                                                       {"save": True}]})
        before = self.state()
        ids = [row["operation_id"] for row in first["operations"]]
        with self.assertRaises(WorkbenchError) as ctx:
            self.c.inspect_eng_write_preflight(ids, **self.c.guard())
        self.assertEqual(ctx.exception.code, "UNKNOWN_OPERATION")
        self.assertEqual(before, self.state())
