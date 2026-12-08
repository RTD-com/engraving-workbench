"""Independent geometry checks for four margins of an ideal circular tool."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_cam_direction import SPEC, shape


def tool_args(c, ids, spec, *, path=0):
    args = dict(entity_ids=ids, spec=spec, **c.guard())
    preview = c.cam_preview(**args)
    return preview, args | dict(plan_hash=preview["plan_hash"], level_index=0, path_index=path)


class CamStockSweepTests(unittest.TestCase):
    def test_cutter_overhang_can_exist_when_centerline_is_inside(self):
        c = Commands()
        ids = shape(c)
        spec = SPEC | {"stock_bounds_mm": [-3, -4, 86, 45], "direction": "clockwise", "start_near_mm": [0, 8]}
        p, query = tool_args(c, ids, spec, path=1)
        original = c.get_document()
        edge = p["levels"][0]["paths"][1]["bounds_mm"]
        for field, wanted in zip(("min_x", "min_y", "max_x", "max_y"), (-2, -2, 82, 42)):
            self.assertAlmostEqual(edge[field], wanted)
        audit = c.cam_audit(**query, limit=1)
        sweep = audit["stock_sweep"]
        self.assertEqual(sweep["basis"], "ideal_circular_xy_cut_only")
        self.assertEqual(sweep["status"], "overhang")
        self.assertEqual(sweep["stock_bounds_mm"], [-3, -4, 86, 45])
        self.assertEqual(sweep["cutter_radius_mm"], 2)
        for bound, want in zip(sweep["swept_bounds_mm"], [-4, -4, 84, 44]):
            self.assertAlmostEqual(bound, want)
        for edge, want in dict(left=-1, bottom=0, right=2, top=1).items():
            self.assertAlmostEqual(sweep["edge_margins_mm"][edge], want)
        self.assertEqual(audit["rows"][0]["motion"], "travel")
        self.assertEqual(c.cam_audit(**query, offset=audit["next_offset"])["stock_sweep"], sweep)
        # Return from the exterior to the hole at another depth; its box must ignore that transfer.
        hole = c.cam_audit(**(query | {"level_index": 1, "path_index": 0}), limit=1)
        self.assertEqual(hole["rows"][0]["motion"], "travel")
        self.assertEqual(hole["stock_sweep"]["status"], "inside")
        self.assertEqual(hole["stock_sweep"]["swept_bounds_mm"], [15, 15, 25, 25])
        self.assertEqual(c.get_document(), original)
        args = {key: query[key] for key in ("entity_ids", "spec", "document_id", "expected_revision")}
        self.assertEqual(c.cam_preview(**args), p)

    def test_arc_extreme_between_endpoints_is_included(self):
        c = Commands()
        key = c.create_arc([34, 12], [35, 15], [34, 18], **c.guard())["entity_id"]
        _, query = tool_args(c, [key], SPEC | {"mode": "on_line", "stock_bounds_mm": [0, 0, 26.5, 50]})
        view = c.cam_audit(**query)
        arc = next(r for r in view["rows"] if r["geometry"] == "arc")
        self.assertLess(max(arc["start_mm"][0], arc["end_mm"][0]) + 2, 26.5)
        self.assertEqual(view["stock_sweep"]["status"], "overhang")
        self.assertAlmostEqual(view["stock_sweep"]["swept_bounds_mm"][2], 27)
        self.assertAlmostEqual(view["stock_sweep"]["edge_margins_mm"]["right"], -0.5)

    def test_contact_tolerance_and_finite_json(self):
        c = Commands()
        key = c.create_line([12, 5], [15, 5], **c.guard())["entity_id"]
        for shift, expected in ((-2e-8, "inside"), (0, "at_boundary"),
                                (5e-9, "at_boundary"), (2e-8, "overhang")):
            with self.subTest(shift=shift):
                _, query = tool_args(c, [key], SPEC | {
                    "mode": "on_line", "stock_bounds_mm": [shift, 0, 40, 40]})
                s = c.cam_audit(**query)["stock_sweep"]
                self.assertAlmostEqual(s["edge_margins_mm"]["left"], -shift, delta=1e-14)
                self.assertEqual(s["status"], expected)
        high = Commands()
        origin = [1e308, 0.0]
        a = high.create_line(origin, [1e308, 10], **high.guard())["entity_id"]
        _, query = tool_args(high, [a], SPEC | {
            "mode": "on_line", "work_origin_mm": [0, 0],
            "stock_bounds_mm": [-1e308, -10, 1.1e308, 20]})
        s = high.cam_audit(**query)["stock_sweep"]
        self.assertIsNone(s["edge_margins_mm"]["left"])
        self.assertEqual(s["status"], "inside")

    def test_mcp_query_and_original_guards(self):
        with TemporaryDirectory() as tmp:
            c = Commands()
            ids = shape(c)
            p, args = tool_args(c, ids, SPEC, path=1)
            before = c.get_document()
            ws = Path(tmp)

            async def read():
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda work, name, fields:
                           {"ok": True, "result": c.call_local(name, fields, work)}):
                    answer = await make_server(ws).call_tool("cam_audit", args)
                    return answer.structured_content["result"]

            self.assertEqual(asyncio.run(read())["stock_sweep"]["status"], "inside")
            for wrong, code in (({"plan_hash": "0" * 64}, "PREVIEW_MISMATCH"),
                                ({"expected_revision": 0}, "STALE_DOCUMENT")):
                with self.assertRaises(WorkbenchError) as exc:
                    c.cam_audit(**(args | wrong))
                self.assertEqual(exc.exception.code, code)
            self.assertEqual(c.get_document(), before)
            self.assertEqual(list(ws.iterdir()), [])
            self.assertEqual(c.cam_preview(ids, SPEC, **c.guard()), p)
