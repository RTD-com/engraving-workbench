"""Actual R12 import, registered MCP, and independent scan clearance checks."""

from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, pocket_split_slanted
from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_s13_machining_setup import declare
import test_s17_split_convex_line_toolpath as split
from test_s18_slanted_pocket import SHAPE, SECOND, _verify_line

_TOOL = "preview_slanted_line_region_toolpath"


class SplitSlantedLineRegionTests(unittest.TestCase):
    Support = split.SplitConvexLineToolpathTests
    setUp = Support.setUp
    tool = Support.tool
    state = Support.state
    native = Support.native
    fixture = Support.fixture

    def request(self, edges, origin=(0., 0.), **options):
        spec = dict(mode="slanted_pocket", tool_diameter_mm=4., stepover_mm=3.5, depth_mm=2.375,
                    max_stepdown_mm=.875, safety_z_mm=4.25, stock_bounds_mm=[-90., -24., 100., 85.],
                    work_origin_mm=list(origin)) | options
        return dict(edges=edges, spec=spec, setup=declare(cam.parameters(spec), "split-slanted"), **self.c.guard())

    def reject(self, args, code):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            self.c.preview_slanted_line_region_toolpath(**args)
        self.assertEqual(error.exception.code, code)
        result = self.tool(_TOOL, args, error=True)
        self.assertEqual(result["code"], code, result)
        self.assertFalse({"steps", "model_hash", "scan_rows"} & result.keys())
        self.assertEqual(self.state(), before)

    def prove(self, request, vertices, winding):
        before = self.state()
        first = self.tool(_TOOL, request | {"limit": 29})
        self.assertEqual(first, self.c.preview_slanted_line_region_toolpath(**request, limit=29))
        self.assertEqual(first["scope"], pocket_split_slanted.SCOPE)
        self.assertEqual(first["outer_winding"], winding)
        self.assertEqual(first["source_edges"], request["edges"])
        self.assertEqual(first["source"]["entity_ids"], [row["entity_id"] for row in request["edges"]])
        self.assertEqual(first["island_ids"], [])
        self.assertFalse(any(first[key] for key in ("machine_ready", "coverage_verified", "writes_files",
                                                    "toolpath_exportable", "supports_save", "supports_export")))
        self.assertTrue(first["residual_material_possible"])
        self.assertEqual(first["depths_mm"], [-.875, -1.75, -2.375])
        self.assertGreater(first["row_count"], 7)
        page, all_steps = first, []
        while True:
            self.assertEqual(page["scan_witness_hash"], first["scan_witness_hash"])
            self.assertEqual(page["scan_rows"], first["scan_rows"])
            all_steps.extend(page["steps"])
            if page["next_offset"] is None:
                break
            page = self.tool(_TOOL, request | {"limit": 100, "offset": page["next_offset"],
                                              "model_hash": first["model_hash"]})
        self.assertEqual(len(all_steps), 4*first["row_count"]*3 - 1)
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(all_steps, all_steps[1:])))
        ox, oy = request["spec"]["work_origin_mm"]
        work_outline = tuple((x - ox, y - oy) for x, y in vertices)
        seen = set()
        for action in all_steps:
            start, end = action["start_mm"], action["end_mm"]
            layer, row = action["path_ref"]
            witness = first["scan_rows"][row]
            self.assertEqual(witness["scan_row"], row)
            self.assertEqual(action["entity_id"], request["edges"][0]["entity_id"])
            if action["motion"] == "connect":
                self.assertEqual(start[2], 4.25)
                self.assertEqual(end[2], 4.25)
                continue
            if action["motion"] != "cut":
                self.assertEqual(start[:2], end[:2])
                continue
            self.assertNotIn((layer, row), seen)
            seen.add((layer, row))
            self.assertEqual(start[:2], witness["start_work_xy_mm"])
            self.assertEqual(end[:2], witness["end_work_xy_mm"])
            self.assertEqual(start[2], end[2])
            self.assertEqual(start[2], first["depths_mm"][layer])
            self.assertEqual(start[1], end[1])
            self.assertEqual(start[0] < end[0], row % 2 == 0)
            lo, hi = sorted((start[0], end[0]))
            _verify_line(self, lo, hi, start[1], work_outline)
            _verify_line(self, lo + ox, hi + ox, start[1] + oy, vertices)
        self.assertEqual(len(seen), first["row_count"]*3)
        self.assertEqual(self.state(), before)
        return first

    def test_nonspecial_oblique_notches_from_r12_under_ordered_reversals_and_two_frames(self):
        edges, shape = self.fixture(SHAPE)
        # An unrelated selection may not substitute for explicit original edges.
        extra = self.c.create_circle((15., 15.), 3., **self.c.guard())["entity_id"]
        self.c.select_entities([extra])
        first = self.prove(self.request(edges), shape, "counterclockwise")
        reversed_edges = [row | {"reverse": not row["reverse"]} for row in reversed(edges)]
        second = self.prove(self.request(reversed_edges), shape, "clockwise")
        self.assertNotEqual(first["model_hash"], second["model_hash"])
        self.reject(self.request(reversed_edges) | {"offset": 29, "model_hash": first["model_hash"]}, "PREVIEW_MISMATCH")
        self.c = Commands()
        edges, shape = self.fixture(SECOND, (-700_000., 850_000.), mirror=True)
        self.prove(self.request(edges, (-700_000., 850_000.)), shape, "clockwise")

    def test_invalid_last_edge_gap_order_role_and_convex_source_fail_closed(self):
        edges, _ = self.fixture(SHAPE)
        self.reject(self.request([*edges[:-1], edges[-1] | {"reverse": not edges[-1]["reverse"]}]),
                    "INVALID_SPLIT_SLANTED_LINE_CHAIN")
        self.reject(self.request([*edges[:-2], edges[-1], edges[-2]]), "INVALID_SPLIT_SLANTED_LINE_CHAIN")
        self.c.set_contour_roles([{"entity_id": edges[-1]["entity_id"], "role": "ignore"}], **self.c.guard())
        self.reject(self.request(edges), "INVALID_SPLIT_SLANTED_POCKET_SOURCE")
        self.c = Commands()
        edges, _ = self.fixture(SHAPE, gap=True)
        self.reject(self.request(edges), "INVALID_SPLIT_SLANTED_LINE_CHAIN")
        edges = self.native(((1., 1.), (48., 3.), (45., 47.), (5., 51.)))
        self.reject(self.request(edges), "SLANTED_POCKET_REQUIRED")

    def test_narrow_neck_is_not_silently_skipped(self):
        outline = ((0., 0.), (48., 2.), (48., 20.), (4., 19.), (3.5, 22.), (50., 26.), (46., 48.), (0., 46.))
        self.reject(self.request(self.native(outline)), "POCKET_CLEARANCE")

    def test_explicit_config_and_old_default_remain_guarded(self):
        args = self.request(self.native(SHAPE))
        no_origin = args | {"spec": {key: value for key, value in args["spec"].items() if key != "work_origin_mm"}}
        with self.assertRaises(WorkbenchError) as error:
            self.c.preview_slanted_line_region_toolpath(**no_origin)
        self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, no_origin)
        original = [row["entity_id"] for row in args["edges"]]
        with self.assertRaises(WorkbenchError) as error:
            self.c.cam_preview(original, args["spec"], **self.c.guard())
        self.assertEqual(error.exception.code, "SLANTED_POCKET_SELECTION")

    def test_late_mutation_and_late_broken_witness_never_return_first_page(self):
        args = self.request(self.native(SHAPE))
        original = Commands._package_design_toolpath
        def disrupt(*pack_args, **kw):
            result = original(*pack_args, **kw)
            self.c.move_entities([args["edges"][-1]["entity_id"]], (1., 0.), **self.c.guard())
            return result

        with patch.object(Commands, "_package_design_toolpath", side_effect=disrupt):
            with self.assertRaises(WorkbenchError) as error:
                self.c.preview_slanted_line_region_toolpath(**args, limit=1)
        self.assertEqual(error.exception.code, "STALE_DOCUMENT")
        current = self.request(self.native(SECOND))
        preview = pocket_split_slanted.preview
        def corrupt(entities, ordered, parameters):
            result, proof = preview(entities, ordered, parameters)
            end = proof["scan_rows"][-1]["end_work_xy_mm"]
            end[0] = nextafter(end[0], inf)
            return result, proof
        with patch.object(pocket_split_slanted, "preview", side_effect=corrupt):
            self.reject(current | {"limit": 1}, "INVALID_TOOLPATH")
