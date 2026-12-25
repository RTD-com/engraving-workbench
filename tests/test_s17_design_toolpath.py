"""S17 uses synthetic design geometry and the existing offline path model only."""

import asyncio
from copy import deepcopy
import json
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving import cam
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.toolpath_model import parse_toolpath
from test_s13_machining_setup import declare


SPEC = {"mode": "on_line", "work_origin_mm": [11, -9], "stock_bounds_mm": [-5, -5, 74, 64],
        "tool_diameter_mm": 2, "depth_mm": 2, "max_stepdown_mm": 1.5, "safety_z_mm": 5}


class S17DesignToolpathTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.commands = Commands()
        c = self.commands
        self.trace = c.create_polyline([(23, 13, -1), (29, 13), (31, 14)], **c.guard())["entity_id"]
        self.outer = c.create_circle((49, 29), 15, **c.guard())["entity_id"]
        self.inner = c.create_circle((49, 29), 6, **c.guard())["entity_id"]

    def state(self):
        c = self.commands
        return deepcopy((c.get_document(), c.document.drawing, c.document.selection))

    def read(self, ids=None, spec=None, setup=None, intent="trace", **paging):
        spec = SPEC if spec is None else spec
        primer = declare(cam.parameters(spec), "synthetic") if setup is None else setup
        return self.commands.preview_design_toolpath([self.trace] if ids is None else ids, spec, primer,
                                                      intent, **self.commands.guard(), **paging)

    def refuses(self, code, call):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            call()
        self.assertEqual(error.exception.code, code)
        self.assertEqual(before, self.state())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_open_stroke_computes_true_arc_and_exact_order_without_saving(self):
        before = self.state()
        page = self.read(limit=2)
        self.assertEqual(page["scope"], "offline_design_toolpath_preview")
        self.assertTrue(page["operation_id"].startswith("preview:"))
        self.assertEqual(page["source"]["entity_ids"], [self.trace])
        self.assertEqual(page["frame"]["origin_drawing_xy_mm"], [11, -9])
        self.assertEqual(page["intent"], "trace")
        self.assertEqual(page["step_count"], 9)
        steps = page["steps"]
        while page["next_offset"] is not None:
            page = self.read(offset=page["next_offset"], limit=2, model_hash=page["model_hash"])
            steps += page["steps"]
        self.assertEqual([r["index"] for r in steps], list(range(9)))
        self.assertEqual([r["motion"] for r in steps],
                         ["approach", "cut", "cut", "retract", "connect", "approach", "cut", "cut", "retract"])
        self.assertEqual([r["sweep_deg"] for r in steps if r["type"] == "arc"], [-180, -180])
        arc = steps[1]
        self.assertEqual((arc["start_mm"], arc["end_mm"], arc["center_mm"], arc["radius_mm"]),
                         ([12, 22, -1.5], [18, 22, -1.5], [15, 22, -1.5], 3))
        self.assertEqual(steps[4]["start_mm"], [20, 23, 5])
        self.assertEqual(steps[4]["end_mm"], [12, 22, 5])
        self.assertEqual(steps[-1]["start_mm"], [20, 23, -2])
        self.assertTrue(all(row["path_closed"] is False for row in steps))
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(steps, steps[1:])))
        # The actions still satisfy S14 independently of the preview wrapper.
        parsed = parse_toolpath({"schema_version": page["schema_version"], "scope": page["model_scope"], "units": "mm",
                                 "operations": [{**{k: page[k] for k in ("operation_id", "tool", "frame", "source")},
                                                 "steps": [{k: v for k, v in step.items() if k != "index"}
                                                           for step in steps]}]})
        self.assertEqual(len(parsed.operations[0].steps), 9)
        self.assertEqual(before, self.state())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_profile_compensates_inner_outer_and_preserves_requested_winding(self):
        before = self.state()
        for direction, sweep in (("clockwise", -180), ("counterclockwise", 180)):
            spec = SPEC | {"mode": "closed_profile", "direction": direction, "max_stepdown_mm": 2}
            out = self.read([self.outer, self.inner], spec, intent="profile")
            self.assertEqual(out["intent"], "profile")
            cuts = [r for r in out["steps"] if r["motion"] == "cut"]
            self.assertEqual([r["entity_id"] for r in cuts], [self.inner, self.inner, self.outer, self.outer])
            self.assertEqual([r["radius_mm"] for r in cuts], [5, 5, 16, 16])
            self.assertEqual([r["sweep_deg"] for r in cuts], [sweep] * 4)
            self.assertTrue(all(r["type"] == "arc" and r["path_closed"] for r in cuts))
            self.assertEqual([r["path_ref"] for r in cuts], [[0, 0], [0, 0], [0, 1], [0, 1]])
            self.assertEqual(cuts[0]["start_mm"], cuts[1]["end_mm"])
            self.assertEqual(cuts[2]["start_mm"], cuts[3]["end_mm"])
        self.assertEqual(before, self.state())

    def test_through_cut_is_explicit_closed_and_exactly_at_declared_bottom(self):
        closed = SPEC | {"mode": "closed_profile", "depth_mm": 4}
        setup = declare(cam.parameters(closed))
        setup["stock"]["thickness_mm"] = 4
        report = self.read([self.outer], closed, setup, "through_cut")
        self.assertEqual(report["intent"], "through_cut")
        self.assertEqual(report["stock"]["thickness_mm"], 4)
        self.assertEqual(min(r["end_mm"][2] for r in report["steps"]), -4)
        self.assertTrue(all(r["type"] in ("line", "arc") for r in report["steps"]))
        for depth in (nextafter(4, 0), nextafter(4, inf)):
            self.refuses("INVALID_CONTOUR_DEPTH",
                         lambda: self.read([self.outer], closed | {"depth_mm": depth}, setup, "through_cut"))
        self.refuses("INVALID_CONTOUR_DEPTH", lambda: self.read([self.outer], closed, setup, "profile"))
        for depth in (4, 4.7):
            self.refuses("INVALID_CONTOUR_DEPTH", lambda: self.read([self.trace], SPEC | {"depth_mm": depth}, setup))
        self.refuses("INVALID_CONTOUR_INTENT", lambda: self.read(intent="through_cut"))
        self.refuses("INVALID_CONTOUR_INTENT", lambda: self.read([self.outer], closed, setup, "trace"))
        self.refuses("OPEN_CONTOUR", lambda: self.read([self.trace], closed, setup, "through_cut"))

    def test_hash_binds_setup_and_selection_and_stale_revision_rejects(self):
        old_guard = self.commands.guard()
        first = self.read(limit=1)
        self.assertEqual(first["next_offset"], 1)
        args = dict(offset=1, limit=1)
        self.refuses("PREVIEW_MISMATCH", lambda: self.read(**args))
        self.refuses("INVALID_ARGUMENT", lambda: self.read(limit=101))
        self.refuses("INVALID_ARGUMENT", lambda: self.read(offset=True))
        self.refuses("INVALID_ARGUMENT", lambda: self.read(model_hash="bad"))
        h = first["model_hash"]
        page = self.read(model_hash=h, **args)
        self.assertEqual(page["steps"][0]["index"], 1)
        self.refuses("INVALID_ARGUMENT", lambda: self.read(model_hash=h, offset=first["step_count"] + 1))
        end = self.read(model_hash=h, offset=first["step_count"])
        self.assertEqual(end["steps"], [])
        self.assertIsNone(end["next_offset"])
        # Same geometry & S14 action list but a larger declared thickness.
        larger_stock = declare(cam.parameters(SPEC), "synthetic")
        larger_stock["stock"]["thickness_mm"] = 10
        self.refuses("PREVIEW_MISMATCH", lambda: self.read(setup=larger_stock, model_hash=h, **args))
        self.refuses("PREVIEW_MISMATCH", lambda: self.read([self.outer], model_hash=h, **args))
        self.commands.create_line((19, 12), (20, 16), **old_guard)
        self.refuses("STALE_DOCUMENT", lambda: self.commands.preview_design_toolpath(
            [self.trace], SPEC, declare(cam.parameters(SPEC)), "trace", **old_guard, model_hash=h, **args))

    def test_invalid_setup_and_unsupported_modes_cannot_produce_partial_models(self):
        for kind in ("ball_end", "v_bit"):
            self.refuses("UNSUPPORTED_TOOLPATH_TOOL",
                         lambda: self.read(setup=declare(cam.parameters(SPEC), kind=kind)))
        wrong_frame = declare(cam.parameters(SPEC))
        wrong_frame["frame"]["origin_drawing_xy_mm"] = [0, 0]
        self.refuses("INVALID_MACHINING_SETUP", lambda: self.read(setup=wrong_frame))
        unknown_source = declare(cam.parameters(SPEC))
        unknown_source["sources"].pop("tool")
        self.refuses("INVALID_MACHINING_SETUP", lambda: self.read(setup=unknown_source))
        self.refuses("INVALID_ARGUMENT", lambda: self.read([self.trace, self.trace]))
        self.refuses("UNSUPPORTED_TOOLPATH_SOURCE", lambda: self.read(spec=SPEC | {"mode": "drill_points"}))
        with patch("engraving.toolpath_model.MAX_JSON_BYTES", 250):
            self.refuses("TOOLPATH_LIMIT", lambda: self.read(limit=1))

    def test_registered_mcp_uses_same_dispatcher_and_keeps_document_clean(self):
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        c, before = self.commands, self.state()
        params = dict(entity_ids=[self.trace], spec=SPEC, setup=declare(cam.parameters(SPEC), "synthetic"),
                      intent="trace", limit=1, **c.guard())

        def dispatch(workspace, name, args):
            payload = json.dumps({"tool": name, "arguments": args}).encode("utf-8")
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=workspace), payload)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                server = make_server(self.root)
                first = (await server.call_tool("preview_design_toolpath", params)).structured_content["result"]
                self.assertEqual(first, self.read(limit=1))
                following = {**params, "offset": first["next_offset"], "model_hash": first["model_hash"]}
                response = (await server.call_tool("preview_design_toolpath", following)).structured_content["result"]
                self.assertEqual(response, self.read(limit=1, offset=1, model_hash=first["model_hash"]))

        asyncio.run(run())
        self.assertEqual(before, self.state())
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
