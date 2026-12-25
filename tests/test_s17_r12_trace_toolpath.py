"""S10/S11/S29 -> S13/S17: select only explicit, intact open R12 trace originals."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server

TOOL = "preview_r12_trace_toolpath"
INTENDED = [3, 1, 8]
ROLES = [(3, "on_line"), (4, "region"), (2, "ignore"), (1, "on_line"), (5, "outline"),
         (7, "on_line"), (8, "on_line"), (9, "on_line"), (10, "on_line"), (11, "on_line"), (12, "on_line")]
FAR = [703421.375, -402018.625]


def write_panel(path, origin):
    """One invented design on one layer; visual matches cannot identify its parts."""
    def xy(x, y):
        return origin[0] + x, origin[1] + y

    d = ezdxf.new("R12")
    m = d.modelspace()
    m.add_line(xy(4, 6), xy(8, 6))  # #1: intended
    m.add_line(xy(4, 6), xy(8, 6))  # #2: same shape, deliberately excluded
    m.add_arc(xy(16, 12), 3, 0, 90)  # #3: another intended open stroke
    m.add_circle(xy(27, 18), 3)  # #4: region placeholder, not a stroke
    m.add_polyline2d([xy(2, 2), xy(36, 2), xy(36, 28), xy(2, 28)], close=True)  # #5: outline
    m.add_line(xy(4, 6.5), xy(8, 6.5))  # #6: adjacent unmarked line
    m.add_line(xy(21, 7), xy(22, 8))  # #7: on_line, but not in this operation
    m.add_polyline2d([(*xy(24, 6), -1), (*xy(28, 6), 0), (*xy(32, 7), 0)], format="xyb")  # #8: open, CW arc
    m.add_circle(xy(18, 21), 2)  # #9: even a marked circle is not open
    m.add_arc(xy(10, 19), 2, 45, 405)  # #10: native full arc, not open
    m.add_polyline2d([xy(7, 15), xy(8, 17), xy(10, 15), xy(7, 15)], close=False)  # #11: coincident ends
    m.add_line(xy(8, 6), xy(10, 6))  # #12: joinable original, not in this operation
    d.saveas(path)


class R12TraceToolpathTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.root / "decorative-panel.dxf"
        self.c = Commands()

    def load(self, origin=FAR, *, tracked=True, make_file=True):
        c = self.c
        if make_file:
            write_panel(self.path, origin)
        digest = sha256(self.path.read_bytes()).hexdigest()
        c.import_dxf(self.path, source_unit="mm", track_r12_source_ordinals=tracked, **c.guard())
        if tracked:
            header = c.inspect_r12_source_index(**c.guard())
            self.assertEqual(header["source_sha256"], digest)
            self.source = {"source_id": header["source_id"], "source_sha256": digest}
            check = c.inspect_r12_source_index(ordinals=list(range(1, 13)), **self.source, **c.guard())
            self.originals = {row["ordinal"]: row for row in check["rows"]}
            self.ids = {n: row["original_id"] for n, row in self.originals.items()}
        self.spec = {"mode": "on_line", "compensation": "none", "work_origin_mm": list(origin),
                     "stock_bounds_mm": [0, 0, 42, 32], "tool_diameter_mm": 1.5, "depth_mm": 1.25,
                     "max_stepdown_mm": .75, "safety_z_mm": 3}
        self.setup = {
            "units": "mm",
            "stock": {"stock_id": "test-stock", "bounds_work_mm": [0, 0, 42, 32], "thickness_mm": 6},
            "tool": {"tool_id": "test-flat", "kind": "flat_end", "diameter_mm": 1.5},
            "frame": {"frame_id": "test-frame", "origin_drawing_xy_mm": list(origin),
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
            "sources": dict.fromkeys(("stock", "tool", "frame", *self.spec), "operator_confirmed"),
        }

    def assign(self, proposals=ROLES):
        c = self.c
        args = {"proposals": [{"ordinal": n, "role": role} for n, role in proposals]} | self.source | c.guard()
        self.assertTrue(c.review_r12_contour_roles(**args)["all_reviewable"])
        staged = c.preview_r12_contour_role_edit(**args)
        preview = staged["preview"]
        self.assertTrue(preview["confirmation_required"])
        c.confirm_edit_transaction(preview["preview_id"], preview["plan_hash"], preview["document_id"],
                                   preview["revision"], preview["selection_epoch"], True)

    def request(self, **options):
        return self.source | self.c.guard() | dict(ordinals=INTENDED, spec=self.spec, setup=self.setup,
                                                 intent="trace") | options

    def read(self, **opts):
        return self.c.preview_r12_trace_toolpath(**self.request(**opts))

    def generic(self, ordinals=INTENDED, **options):
        params = self.c.guard() | dict(spec=self.spec, setup=self.setup, intent="trace")
        return self.c.preview_design_toolpath([self.ids[n] for n in ordinals], **(params | options))

    def state(self):
        c, d = self.c, self.c.document
        return (d, d.drawing, c.guard(), d.selection, d.selection_epoch, tuple(d._history), d._index,
                c._edit_transaction_ticket, c._edit_transaction_generation,
                {p.name: p.read_bytes() for p in self.root.iterdir()})

    def refuses(self, code, why, **opts):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            self.read(**opts)
        self.assertEqual(error.exception.code, code, str(error.exception))
        self.assertIn(why, str(error.exception))
        self.assertEqual(self.state(), before)

    @staticmethod
    def following(first):
        return {"offset": first["next_offset"], "model_hash": first["model_hash"]}

    def test_cross_stage_originals_compute_same_ordered_true_geometry_as_s17_in_two_frames(self):
        for origin in ([11.25, -9.5], FAR):
            with self.subTest(origin=origin):
                c = self.c = Commands()
                self.load(origin)
                self.assertEqual(self.originals[1]["geometry_sha256"], self.originals[2]["geometry_sha256"])
                self.assertNotEqual(self.ids[1], self.ids[2])
                self.assign()
                # Neither a different active selection nor a preexisting edit preview is consumed.
                c.select_entities([self.ids[2], self.ids[4], self.ids[7]])
                c.preview_edit_transaction([{"operation": "move_entities", "entity_ids": [self.ids[6]],
                                             "delta_mm": [.25, 0]}], **c.guard())
                before = self.state()
                first = self.read(limit=2)
                self.assertEqual(first["scope"], "offline_r12_trace_toolpath")
                self.assertEqual(first["frame"]["origin_drawing_xy_mm"], origin)
                self.assertEqual(first["source"]["entity_ids"], [self.ids[n] for n in INTENDED])
                self.assertEqual(first["source"]["parameter_sources"], self.setup["sources"])
                evidence = first["r12_source"]
                self.assertFalse(evidence["authenticated"])
                self.assertEqual(evidence["ordinal_basis"], "original_modelspace_1based")
                self.assertEqual({k: evidence[k] for k in self.source}, self.source)
                self.assertEqual(evidence["index_sha256"], c.document.drawing.r12_source_index.wire()["index_sha256"])
                self.assertEqual([(r["ordinal"], r["original_type"], r["entity_id"], r["geometry_sha256"])
                                  for r in evidence["members"]],
                                 [(n, self.originals[n]["original_type"], self.ids[n],
                                   self.originals[n]["geometry_sha256"]) for n in INTENDED])
                page, steps = first, first["steps"][:]
                while page["next_offset"] is not None:
                    page = self.read(limit=2, **self.following(page))
                    self.assertEqual(page["r12_source"], evidence)
                    self.assertEqual(page["model_hash"], first["model_hash"])
                    steps.extend(page["steps"])
                self.assertEqual([r["index"] for r in steps], list(range(first["step_count"])))
                generic = self.generic(limit=100)
                self.assertEqual(generic["steps"], steps)
                self.assertNotEqual(generic["model_hash"], first["model_hash"])
                cuts = [r for r in steps if r["motion"] == "cut"]
                self.assertFalse(any(r["path_closed"] for r in cuts))
                self.assertEqual([r["entity_id"] for r in cuts], [self.ids[n] for n in [3, 1, 8, 8]] * 2)
                for ar, ln, cw, tail in (cuts[:4], cuts[4:]):
                    z = ar["end_mm"][2]
                    self.assertEqual((ar["sweep_deg"], ar["radius_mm"], ar["center_mm"]), (90, 3, [16, 12, z]))
                    self.assertEqual((ar["start_mm"], ar["end_mm"]), ([19, 12, z], [16, 15, z]))
                    self.assertEqual((ln["start_mm"], ln["end_mm"]), ([4, 6, z], [8, 6, z]))
                    self.assertEqual((cw["sweep_deg"], cw["radius_mm"], cw["center_mm"]), (-180, 2, [26, 6, z]))
                    self.assertEqual((cw["start_mm"], cw["end_mm"], tail["end_mm"]),
                                     ([24, 6, z], [28, 6, z], [32, 7, z]))
                self.assertEqual([r["end_mm"][2] for r in cuts], [-.75] * 4 + [-1.25] * 4)
                self.assertEqual(self.read(offset=len(steps), model_hash=first["model_hash"])["steps"], [])
                self.assertEqual(before, self.state())

    def test_first_and_next_pages_refuse_every_non_trace_role_before_cam(self):
        self.load()
        with patch.object(cam, "preview", side_effect=AssertionError("an unassigned proposal is not enough")):
            self.refuses("R12_TRACE_SOURCE_BLOCKED", "#3 ROLE_NOT_ON_LINE (unassigned)")
        self.assign()
        paging = self.following(self.read(limit=1))
        for n, role in [(2, "ignore"), (4, "region"), (5, "outline"), (6, "unassigned")]:
            for opts in ({}, paging):
                with (self.subTest(n=n, offset=opts.get("offset", 0)),
                      patch.object(cam, "preview", side_effect=AssertionError("no partial model"))):
                    self.refuses("R12_TRACE_SOURCE_BLOCKED", f"#{n} ROLE_NOT_ON_LINE ({role})",
                                 ordinals=[3, n, 1], **opts)
        # The generic tool keeps accepting explicitly picked non-ignored geometry.
        for n in (4, 5, 6, 7):
            self.assertEqual(self.generic([3, n])["source"]["entity_ids"], [self.ids[3], self.ids[n]])

    def test_closed_or_coincident_originals_never_enter_open_trace_even_if_marked(self):
        self.load()
        self.assign()
        self.c.set_contour_roles([{"entity_id": self.ids[5], "role": "on_line"}], **self.c.guard())
        paging = self.following(self.read(limit=1))
        for n in (5, 9, 10, 11):  # Closed polyline, circle, full arc, open flag with exact same endpoints
            for opts in ({}, paging):
                with (self.subTest(n=n, offset=opts.get("offset", 0)),
                      patch.object(cam, "preview", side_effect=AssertionError("not an open part"))):
                    self.refuses("UNSUPPORTED_R12_TRACE_GEOMETRY", f"#{n}", ordinals=[3, n], **opts)

    def test_joined_missing_modified_hidden_locked_and_undo_do_not_rebind_old_pages(self):
        self.load()
        self.assign()
        c = self.c
        first = self.read(ordinals=[1, 12], limit=1)
        page = self.following(first)
        old = c.guard()
        c.join_contours([self.ids[1], self.ids[12]], allow_close=False, **c.guard())
        self.refuses("STALE_DOCUMENT", "", ordinals=[1, 12], **page, **old)
        with patch.object(cam, "preview", side_effect=AssertionError("must not use a replacement or coincident ID")):
            msg = "#1 ORIGINAL_GEOMETRY_MODIFIED"
            self.refuses("R12_TRACE_SOURCE_BLOCKED", msg, ordinals=[1, 12], **page)
            self.refuses("R12_TRACE_SOURCE_BLOCKED", "#12 ORIGINAL_OBJECT_MISSING", ordinals=[1, 12])
        c.undo(**c.guard())
        self.refuses("PREVIEW_MISMATCH", "", ordinals=[1, 12], **page)
        self.assertNotEqual(self.read(ordinals=[1, 12], limit=1)["model_hash"], first["model_hash"])
        for flag, reason in [("frozen", "LAYER_HIDDEN"), ("locked", "LAYER_LOCKED")]:
            with self.subTest(flag=flag):
                c.create_layer(flag, **c.guard())
                c.set_entity_style([self.ids[3]], layer=flag, **c.guard())
                fresh = self.read(limit=1)
                c.update_layer(flag, **{flag: True}, **c.guard())
                self.refuses("R12_TRACE_SOURCE_BLOCKED", f"#3 {reason}")
                self.refuses("R12_TRACE_SOURCE_BLOCKED", f"#3 {reason}", **self.following(fresh))
                c.undo(**c.guard())

    def test_explicit_setup_and_scope_both_required_no_defaults(self):
        self.load()
        self.assign()
        with patch.object(cam, "preview", side_effect=AssertionError("invalid declarations never enter geometry")):
            for removed in self.spec:
                self.refuses("INVALID_ARGUMENT", "明确填写",
                             spec={k: v for k, v in self.spec.items() if k != removed})
            for field, value in (("start_near_mm", [0, 0]), ("direction", "preserve"), ("stepover_mm", .5)):
                self.refuses("INVALID_ARGUMENT", "明确填写", spec=self.spec | {field: value})
            for k, v in [("mode", "closed_profile"), ("compensation", "outside")]:
                self.refuses("INVALID_CONTOUR_INTENT", "", spec=self.spec | {k: v})
            self.refuses("INVALID_CONTOUR_INTENT", "", intent="through_cut")
            bad = deepcopy(self.setup)
            del bad["sources"]["frame"]
            self.refuses("INVALID_MACHINING_SETUP", "", setup=bad)
            bad = deepcopy(self.setup)
            bad["frame"]["origin_drawing_xy_mm"] = [0, 0]
            self.refuses("INVALID_MACHINING_SETUP", "", setup=bad)
            bad = deepcopy(self.setup)
            bad["sources"]["tool"] = "offline_trial_value"
            self.refuses("INVALID_MACHINING_SETUP", "", setup=bad)
            self.refuses("UNSUPPORTED_TOOLPATH_TOOL", "", setup=self.setup | {"tool": self.setup["tool"] | {"kind": "ball_end"}})
            self.refuses("INVALID_CONTOUR_DEPTH", "", spec=self.spec | {"depth_mm": 6})

    def test_pagination_separates_ordinary_s17_setup_order_and_editions_but_not_selection(self):
        self.load()
        self.assign()
        first = self.read(limit=1)
        page = self.following(first)
        c = self.c
        c.select_entities([self.ids[7], self.ids[4]])
        self.assertEqual(self.read(**page)["model_hash"], first["model_hash"])
        self.refuses("PREVIEW_MISMATCH", "", offset=1)
        self.refuses("PREVIEW_MISMATCH", "", **page, ordinals=[1, 3, 8])
        self.refuses("PREVIEW_MISMATCH", "", **page, ordinals=[3, 1, 8, 7])
        self.refuses("PREVIEW_MISMATCH", "", **page, setup=self.setup | {
            "sources": self.setup["sources"] | {"frame": "drawing_reviewed"}})
        self.refuses("PREVIEW_MISMATCH", "", model_hash=self.generic()["model_hash"])
        with self.assertRaises(WorkbenchError) as cross:
            self.generic(**page)
        self.assertEqual(cross.exception.code, "PREVIEW_MISMATCH")
        old = c.guard()
        c.move_entities([self.ids[6]], [.25, 0], **old)  # Even an unrelated edit invalidates the old hash.
        self.refuses("STALE_DOCUMENT", "", **page, **old)
        self.refuses("PREVIEW_MISMATCH", "", **page)
        self.assertEqual(self.read()["steps"], self.generic()["steps"])
        self.assertNotEqual(self.read()["model_hash"], first["model_hash"])

    def test_reopen_identical_source_identity_but_reimport_not_the_same_instance(self):
        self.load()
        self.assign()
        c = self.c
        path = self.root / "project.cad.json"
        old_source = self.source.copy()
        old_guard = c.guard()
        old_bytes = self.path.read_bytes()
        first = self.read(limit=1)
        page = self.following(first)
        c.save_project_as(path, **c.guard())
        raw = json.loads(path.read_text())
        self.assertEqual(raw["schema_version"], 22)
        self.assertEqual(raw["r12_source_index"]["index_sha256"], first["r12_source"]["index_sha256"])
        self.path.unlink()
        with patch.object(storage, "read_dxf", side_effect=AssertionError("use archived indices, not raw file")):
            c.open_project(path, **c.guard())
            self.refuses("STALE_DOCUMENT", "", **page, **old_guard)
            self.refuses("PREVIEW_MISMATCH", "", **page)
            self.assertEqual(self.read()["steps"], self.generic()["steps"])
            self.assertEqual(self.read()["r12_source"], first["r12_source"])
        self.path.write_bytes(old_bytes)
        self.load(make_file=False)
        self.assertEqual(self.source["source_sha256"], old_source["source_sha256"])
        self.assertNotEqual(self.source["source_id"], old_source["source_id"])
        self.refuses("R12_SOURCE_MISMATCH", "", **old_source)
        self.refuses("R12_TRACE_SOURCE_BLOCKED", "ROLE_NOT_ON_LINE")
        self.assign()
        self.refuses("PREVIEW_MISMATCH", "", **page)
        c.undo(**c.guard())  # Restore the clean import before replacing it using the ordinary entrance.
        self.load(make_file=False, tracked=False)
        self.refuses("R12_SOURCE_INDEX_UNAVAILABLE", "", **old_source)

    def test_bad_ordinals_and_wrong_source_are_not_geometry_matches(self):
        self.load()
        self.assign()
        with patch.object(cam, "preview", side_effect=AssertionError("do not try to fix the request")):
            for nums in ([], [1, 1], [0], [True], ["3"], [1, 13], list(range(1, 14)), (3, 1)):
                with self.subTest(nums=nums):
                    self.refuses("INVALID_ARGUMENT", "", ordinals=nums)
            self.refuses("R12_SOURCE_MISMATCH", "", source_sha256="0" * 64)
            self.refuses("R12_SOURCE_MISMATCH", "", source_id="0" * 32)
            self.refuses("INVALID_ARGUMENT", "", source_sha256=self.source["source_sha256"].upper())
            self.refuses("INVALID_ARGUMENT", "", model_hash="bad")

    def test_document_change_during_lookup_or_calculation_never_returns_an_old_page(self):
        self.load()
        self.assign()
        c = self.c
        actual = c.review_r12_contour_roles

        def review_then_edit(*args, **kw):
            r = actual(*args, **kw)
            c.move_entities([self.ids[6]], [0, .25], **c.guard())
            return r

        with (patch.object(c, "review_r12_contour_roles", side_effect=review_then_edit),
              patch.object(cam, "preview", side_effect=AssertionError("previous source review already stale")),
              self.assertRaises(WorkbenchError) as stale):
            self.read()
        self.assertEqual(stale.exception.code, "STALE_DOCUMENT")
        preview = cam.preview

        def compute_then_edit(*args, **kw):
            r = preview(*args, **kw)
            c.move_entities([self.ids[6]], [0, .25], **c.guard())
            return r

        with patch.object(cam, "preview", side_effect=compute_then_edit), self.assertRaises(WorkbenchError) as stale:
            self.read()
        self.assertEqual(stale.exception.code, "STALE_DOCUMENT")

    def test_actual_mcp_schema_and_local_dispatch_parity_for_trace_and_failure(self):
        self.load()
        self.assign()
        c = self.c
        before = self.state()

        def dispatch(workspace, name, args):
            data = json.dumps({"tool": name, "arguments": args}, allow_nan=False).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=workspace), data)

        async def exercise():
            server = make_server(self.root)
            registered = {tool.name: tool for tool in await server.list_tools()}
            schema = registered[TOOL].input_schema
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(set(schema["required"]),
                             {"source_id", "source_sha256", "ordinals", "spec", "setup", "intent",
                              "document_id", "expected_revision"})
            spec_schema = schema["$defs"]["R12TraceSpec"]
            self.assertEqual(set(spec_schema["required"]), self.spec.keys())
            self.assertFalse(spec_schema["additionalProperties"])
            first_args = self.request(limit=1)
            first = (await server.call_tool(TOOL, first_args)).structured_content
            self.assertEqual(first["result"], self.read(limit=1))
            following = self.following(first["result"])
            next_args = self.request(limit=2, **following)
            next_page = (await server.call_tool(TOOL, next_args)).structured_content
            self.assertEqual(next_page["result"], self.read(limit=2, **following))
            bad_args = next_args | {"ordinals": [3, 2, 1]}
            bad = (await server.call_tool(TOOL, bad_args)).structured_content
            self.assertEqual((bad["ok"], bad["error"]["code"]), (False, "R12_TRACE_SOURCE_BLOCKED"))
            self.assertNotIn("result", bad)
            wrong = (await server.call_tool(TOOL, first_args | {"source_sha256": "0" * 64})).structured_content
            self.assertEqual((wrong["ok"], wrong["error"]["code"]), (False, "R12_SOURCE_MISMATCH"))
            self.assertNotIn("result", wrong)
            with self.assertRaises(ToolError):
                await server.call_tool(TOOL, first_args | {"spec": {k: v for k, v in self.spec.items()
                                                                   if k != "work_origin_mm"}})
            with self.assertRaises(ToolError):
                await server.call_tool(TOOL, first_args | {"ordinals": [True]})
            with self.assertRaises(ToolError):
                await server.call_tool(TOOL, first_args | {"entity_ids": [self.ids[7]]})

        with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
            asyncio.run(exercise())
        self.assertEqual(before, self.state())


if __name__ == "__main__":
    unittest.main()
