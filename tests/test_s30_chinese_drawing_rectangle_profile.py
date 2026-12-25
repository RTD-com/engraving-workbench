"""Real registered MCP: confirmed blank design to one offline S17 rectangle profile."""

import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, rectangle_contour_toolpath
from engraving.commands import Commands
from engraving.document import WorkbenchError
import test_s05_drawing_batch as batch
from test_s13_machining_setup import declare
import test_s17_split_rectangle_toolpath as support
import test_s30_chinese_drawing_task as chinese

_PREPARE = "prepare_chinese_drawing_rectangle_profile"
_PREVIEW = "preview_chinese_drawing_rectangle_profile"


class ChineseDrawingRectangleProfileTests(unittest.TestCase):
    Support = support.SplitRectangleToolpathTests
    setUp = Support.setUp
    tool = Support.tool
    state = Support.state

    def draw(self, origin=(0., 0.), mirror=False, gap=False):
        x, y = origin
        corners = tuple(((x-a if mirror else x+a), y+b) for a, b in ((2., 2.), (42., 2.), (42., 27.), (2., 27.)))
        clauses = []
        for i, (a, b) in enumerate(zip(corners, corners[1:]+corners[:1], strict=True)):
            if gap and i == 3:
                b = (b[0], b[1]+.125)
            if i % 2:
                a, b = b, a
            clauses.append(chinese.line(a, b))
        clauses += [chinese.circle(((x-10 if mirror else x+10), y+11), 1.25),
                    chinese.circle(((x-23 if mirror else x+23), y+15), 2.25)]
        p = self.tool("preview_chinese_drawing_task", {"task": "；".join(clauses), **self.c.guard()})
        receipt = self.tool("confirm_chinese_drawing_task", batch.confirm_input(p))
        self.assertEqual(len(receipt["entities"]), 6)
        self.assertEqual(list(self.workspace.iterdir()), [])
        return receipt, corners

    def request(self, receipt, origin=(0., 0.), mirror=False, radius=1.875, **kw):
        spec = dict(mode="closed_profile", compensation="outside",
                    direction="clockwise" if mirror else "counterclockwise",
                    tool_diameter_mm=2*radius, depth_mm=2.375, max_stepdown_mm=.875,
                    safety_z_mm=4.125, stock_bounds_mm=[-70., -48., 70., 72.], work_origin_mm=list(origin)) | kw
        edges = [{"entity_id": row["id"], "reverse": bool(i % 2)} for i, row in enumerate(receipt["entities"][:4])]
        return batch.read_input(receipt) | {"spec": spec, "setup": declare(cam.parameters(spec), "rectangle-drafted"),
                                            "edges": edges, "intent": "profile"}

    def reject(self, tool, args, code):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            getattr(self.c, tool)(**args)
        self.assertEqual(error.exception.code, code)
        response = self.tool(tool, args, error=True)
        self.assertEqual(response["code"], code, response)
        self.assertFalse({"steps", "model_hash", "cut_sources", "review_hash"} & response.keys())
        self.assertEqual(self.state(), before)

    def assert_preview_geometry(self, args, corners, sign):
        original = self.state()
        with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("review calculated toolpaths")):
            p = self.tool(_PREPARE, args)
        self.assertEqual(p, self.c.prepare_chinese_drawing_rectangle_profile(**args))
        self.assertFalse(p["toolpath_generated"])
        self.assertEqual(p["scope"], "chinese_drawing_rectangle_profile_review")
        self.assertEqual(p["source_edges"], args["edges"])
        self.assertEqual(p["parameters"]["direction"], args["spec"]["direction"])
        self.assertEqual(p["machining_setup"]["frame"]["origin_drawing_xy_mm"], args["spec"]["work_origin_mm"])
        self.assertEqual([row["type"] for row in p["excluded_entities"]], ["CIRCLE", "CIRCLE"])
        self.assertEqual([row["entity_id"] for row in p["profile_sources"]], [row["entity_id"] for row in args["edges"]])
        self.assertTrue(all(row["stored_role"] is None for row in p["profile_sources"]))
        compute = args | {"review_hash": p["review_hash"], "limit": 4}
        first = self.tool(_PREVIEW, compute)
        self.assertEqual(first, self.c.preview_chinese_drawing_rectangle_profile(**compute))
        self.assertEqual(first["scope"], "chinese_drawing_rectangle_profile_preview")
        self.assertEqual(first["verification"], "exact_axis_aligned_split_rectangle")
        self.assertTrue(first["toolpath_generated"])
        self.assertEqual(first["excluded_entities"], p["excluded_entities"])
        self.assertEqual(first["engine_scope"], "offline_rectangle_contour_toolpath")
        self.assertFalse(any(first[name] for name in ("machine_ready", "toolpath_exportable", "writes_files")))
        page, steps, sources = first, [], []
        while True:
            self.assertEqual(page["model_hash"], first["model_hash"])
            steps += page["steps"]
            sources += page["cut_sources"]
            if page["next_offset"] is None:
                break
            page = self.tool(_PREVIEW, compute | {"offset": page["next_offset"], "limit": 9,
                                                  "model_hash": first["model_hash"]})
        ids = {row["entity_id"] for row in args["edges"]}
        self.assertTrue(all(set(row["entity_ids"]) <= ids for row in sources))
        self.assertEqual([row["index"] for row in steps], list(range(30)))
        self.assertEqual([row["motion"] for row in steps], (["approach"] + ["cut"]*8 + ["retract"])*3)
        for layer, depth in enumerate((-.875, -1.75, -2.375)):
            start = layer*10
            chunk = steps[start:start+10]
            a, b = chunk[0], chunk[-1]
            self.assertEqual(a["start_mm"], b["end_mm"])
            self.assertEqual(a["start_mm"][2], 4.125)
            self.assertEqual([arc["sweep_deg"] for arc in chunk[2:-1:2]], [90.*sign]*4)
            ox, oy = args["spec"]["work_origin_mm"]
            expected_centers = [(x-ox, y-oy, depth) for x, y in corners[1:]+corners[:1]]
            self.assertEqual([tuple(arc["center_mm"]) for arc in chunk[2:-1:2]], expected_centers)
            self.assertTrue(all(row["path_ref"] == [layer, 0] and row["path_closed"] for row in chunk))
        direct = self.tool("preview_rectangle_contour_toolpath", {
            key: args[key] for key in ("edges", "spec", "setup", "intent", "document_id", "expected_revision")
        } | {"limit": 100})
        self.assertEqual(first["s17_model_hash"], direct["model_hash"])
        self.assertNotEqual(first["model_hash"], direct["model_hash"])
        self.assertEqual(direct["steps"], steps)
        self.assertEqual(direct["cut_sources"], sources)
        self.reject(_PREVIEW, compute | {"offset": 4, "model_hash": direct["model_hash"]}, "PREVIEW_MISMATCH")
        self.assertEqual(original, self.state())

    def test_near_and_mirrored_far_native_drawing_to_same_s17_geometry(self):
        for origin, mirror in (((0., 0.), False), ((-900123.125, 700071.25), True)):
            with self.subTest(origin=origin):
                self.c = Commands()
                receipt, corners = self.draw(origin, mirror=mirror)
                args = self.request(receipt, origin, mirror)
                self.assert_preview_geometry(args, corners, -1 if mirror else 1)

    def test_bad_source_configuration_or_chain_rejected_before_engine_calculates(self):
        receipt, _ = self.draw()
        args = self.request(receipt)
        edges = args["edges"]
        with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("invalid request calculated")):
            self.reject(_PREPARE, args | {"edges": [*edges[:3], edges[3] | {"entity_id": "f"*32}]},
                        "INVALID_DRAWING_RECTANGLE_SOURCE")
            self.reject(_PREPARE, args | {"edges": [*edges[:3], edges[3] | {"entity_id": receipt["entities"][4]["id"]}]},
                        "INVALID_DRAWING_RECTANGLE_SOURCE")
            self.reject(_PREPARE, args | {"edges": [*edges[:3], edges[3] | {"reverse": False}]},
                        "INVALID_RECTANGLE_PROFILE_CHAIN")
            wrong = args | self.request(receipt, direction="clockwise")
            self.reject(_PREPARE, wrong, "INVALID_DIRECTION")
            missing = args | {"spec": {k: v for k, v in args["spec"].items() if k != "direction"}}
            with self.assertRaises(WorkbenchError) as error:
                self.c.prepare_chinese_drawing_rectangle_profile(**missing)
            self.assertEqual(error.exception.code, "INVALID_DRAWING_RECTANGLE_SPEC")
            with self.assertRaises(ToolError):
                self.tool(_PREPARE, missing)
            self.reject(_PREPARE, args | {"result_hash": "0"*64}, "DRAWING_BATCH_RESULT_UNAVAILABLE")
        self.c = Commands()
        receipt, _ = self.draw(gap=True)
        self.reject(_PREPARE, self.request(receipt), "INVALID_RECTANGLE_PROFILE_CHAIN")

    def test_wrong_digest_settings_stale_and_bad_late_offset_never_return_prefix(self):
        receipt, _ = self.draw()
        args = self.request(receipt)
        p = self.tool(_PREPARE, args)
        with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("unauthorized calculation")):
            self.reject(_PREVIEW, args | {"review_hash": "0"*64}, "DRAWING_RECTANGLE_REVIEW_MISMATCH")
            changed = self.request(receipt, radius=1.5)
            self.reject(_PREVIEW, changed | {"review_hash": p["review_hash"]}, "DRAWING_RECTANGLE_REVIEW_MISMATCH")
        # Explicit setup can hold all original corners but not the outward compensated path.
        tight = self.request(receipt, stock_bounds_mm=[2., 2., 42., 27.])
        valid_review = self.tool(_PREPARE, tight)
        self.reject(_PREVIEW, tight | {"review_hash": valid_review["review_hash"], "limit": 1}, "OUT_OF_BOUNDS")
        self.c.move_entities([args["edges"][0]["entity_id"]], (1., 0.), **self.c.guard())
        self.c.undo(**self.c.guard())
        fresh = self.c.guard() | {"expected_selection_epoch": self.c.document.selection_epoch}
        self.reject(_PREVIEW, args | fresh | {"review_hash": p["review_hash"]}, "DRAWING_BATCH_RESULT_UNAVAILABLE")

    def test_unrepresentable_far_offset_fails_after_review_without_actions(self):
        origin = (-900124.125, 800071.25)
        receipt, _ = self.draw(origin)
        args = self.request(receipt, origin, radius=.1)
        review = self.tool(_PREPARE, args)
        self.assertFalse(review["toolpath_generated"])
        self.reject(_PREVIEW, args | {"review_hash": review["review_hash"], "limit": 1},
                    "RECTANGLE_PROFILE_PRECISION")

    def test_other_workflow_receipt_and_late_source_change_are_rejected(self):
        receipt, _ = self.draw()
        args = self.request(receipt)
        p = self.tool(_PREPARE, args)
        item = args["edges"][0]["entity_id"]
        task = f"把对象「{item}」平移 X0毫米，Y0毫米"
        resolved = self.tool("resolve_chinese_edit_task", {"task": task, **self.c.guard()})
        edit = self.tool("preview_chinese_edit_task", {"task": task, "resolution_hash": resolved["resolution_hash"],
            "expected_selection_epoch": resolved["selection_epoch"], "choices": [], **self.c.guard()})
        wrong = self.tool("confirm_chinese_edit_task", {"task_preview_id": edit["task_preview_id"],
            "task_hash": edit["task_hash"], "expected_selection_epoch": edit["selection_epoch"],
            "confirmed": True, **self.c.guard()})
        self.reject(_PREPARE, args | batch.read_input(wrong), "DRAWING_BATCH_RESULT_UNAVAILABLE")
        original = self.c._page_rectangle_contour_toolpath

        def changed(*a, **kw):
            page = original(*a, **kw)
            self.c.move_entities([item], (.125, 0), **self.c.guard())
            return page

        with patch.object(self.c, "_page_rectangle_contour_toolpath", side_effect=changed):
            error = self.tool(_PREVIEW, args | {"review_hash": p["review_hash"], "limit": 1}, error=True)
        self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertFalse({"steps", "cut_sources", "model_hash"} & error.keys())
