"""Layer-by-layer exact geometry and stage proof for the standalone S20 L review."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
from itertools import pairwise
import json
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import relief_finishing, relief_process
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s19_relief_finishing import installed
from test_s19_relief_l_boundary import _NX, _RIM, _VALUES, box_for, envelope, heights, setup

_TOOL = "preview_relief_process_l_boundary"


def spec(anchor=(0., 0.)):
    return {"setup": setup(anchor=anchor), "connection": "virtual_safe_plane", "stages": [
        {"stage_id": "rough-trial", "kind": "rough", "enabled": True,
         "max_stepdown_mm": 1.75, "allowance_mm": .4375},
        {"stage_id": "finish-trial", "kind": "finish", "enabled": True, "max_stepdown_mm": .5}]}


def xy_geometry(row):
    return row["motion"], row["start_mm"][:2], row["end_mm"][:2], row["row_index"], row["span_index"]


class S20ReliefLProcessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / "untouched.txt").write_bytes(b"readonly")

    def state(self, c):
        return (deepcopy(c.get_document()), c.document.drawing, c.document.selection, c.document.selection_epoch,
                c.document._index, tuple(c.document._history), {p.name: p.read_bytes() for p in self.root.iterdir()})

    def args(self, c, corner=None, settings=None, **extras):
        return {"grid_id": "l-domain", "corner_cutout_work_mm": box_for(False, False) if corner is None else corner,
                "spec": spec() if settings is None else settings, **c.guard(), **extras}

    def via_mcp(self, c, args, *, error=False):
        def dispatch(workspace, tool, payload):
            wire = json.dumps({"tool": tool, "arguments": payload}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=c), wire)

        async def go():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as called:
                response = await make_server(self.root).call_tool(_TOOL, args)
                called.assert_called_once()
                return response.structured_content["error" if error else "result"]
        return asyncio.run(go())

    def refuses(self, c, code, *, args=None, via_mcp=False):
        args = self.args(c, limit=1) if args is None else args
        before = self.state(c)
        with self.assertRaises(WorkbenchError) as error:
            c.preview_relief_process_l_boundary(**args)
        self.assertEqual(error.exception.code, code, str(error.exception))
        if via_mcp:
            self.assertEqual(self.via_mcp(c, args, error=True)["code"], code)
        self.assertEqual(self.state(c), before)

    def test_near_and_mirrored_far_frames_reuse_every_continuous_s19_segment_at_each_layer(self):
        for corner, anchor in ((box_for(False, False), (0., 0.)),
                               (box_for(True, False), (603_143.375, -517_827.625))):
            with self.subTest(corner=corner, anchor=anchor):
                c = installed(heights(anchor=anchor))
                settings = spec(anchor)
                args = self.args(c, corner, settings)
                before = self.state(c)
                # Query the real published S19 solver independently of the S20 layering function.
                finish = c.preview_relief_finishing_l_boundary(**(args | {"spec": settings["setup"], "limit": 100}))
                self.assertIsNone(finish["next_offset"])
                with patch.object(c, "_relief_finishing_l_snapshot", wraps=c._relief_finishing_l_snapshot) as make:
                    snapshot = c._relief_process_l_snapshot("l-domain", settings, corner, **c.guard())
                    make.assert_called_once()
                report = snapshot.page(0, len(snapshot.steps))  # Internal immutable snapshot; public bound tested below.
                self.assertEqual(report["source_plan_hash"], finish["plan_hash"])
                self.assertEqual(report["boundary_id"], finish["boundary_id"])
                self.assertEqual(report["source_scope"], finish["scope"])
                self.assertEqual(report["setup"], finish["parameters"])
                self.assertEqual(report["boundary_verification"], finish["boundary_verification"])
                self.assertEqual(report["scope"], "offline_relief_l_boundary_rough_finish_preview")
                self.assertNotEqual(report["plan_hash"], finish["plan_hash"])
                self.assertTrue(report["both_outer_arms_scanned"])
                self.assertFalse(report["coverage_verified"] or report["machine_ready"] or report["physical_verified"])
                self.assertIsNone(report["next_offset"])
                steps, prior = report["steps"], {}
                self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(steps)))
                self.assertGreater(report["stages"][0]["layer_count"], 3)
                self.assertEqual(report["stages"][1]["layer_count"], 1)
                self.assertEqual([s["index"] for s in steps], list(range(report["step_count"])))
                cursor = 0
                for stage in report["stages"]:
                    allowance = F(stage.get("allowance_mm", 0))
                    for layer in stage["layers"]:
                        self.assertEqual(cursor, layer["first_step_index"])
                        rows = steps[cursor:cursor + layer["step_count"]]
                        cursor += len(rows)
                        if layer["first_step_index"]:
                            link, *rows = rows
                            self.assertEqual(link["motion"], "connect")
                            self.assertEqual((link["start_mm"][2], link["end_mm"][2]), (4.25, 4.25))
                            self.assertIsNone(link["nominal_engaged_drop_upper_mm"])
                        self.assertEqual(list(map(xy_geometry, rows)), list(map(xy_geometry, finish["steps"])))
                        self.assertTrue(all(row["stage_id"] == stage["stage_id"]
                                            and row["layer_index"] == layer["layer_index"] for row in rows))
                        current = {}
                        real_peak = variable = horizontal_arm = vertical_arm = False
                        for row, base in zip(rows, finish["steps"], strict=True):
                            a, b = row["start_mm"], row["end_mm"]
                            axy, bxy = tuple(a[:2]), tuple(b[:2])
                            z, w = F(a[2]), F(b[2])
                            if stage["kind"] == "finish":
                                self.assertEqual((a, b), (base["start_mm"], base["end_mm"]))
                            if row["motion"] == "cut":
                                low, high = self.check_sweep(a, b, corner, anchor)
                                self.assertEqual(row["surface_z_bounds_mm"], base["surface_z_bounds_mm"])
                                self.assertGreaterEqual(min(z, w), high + allowance)
                                self.assertGreaterEqual(F(row["residual_upper_mm"]), max(z, w) - low)
                                self.assertTrue(-10 <= min(z, w) <= max(z, w) <= 0)
                                real_peak |= high == F(-1.5)
                                variable |= z != w
                                # Two positive-length cuts in original non-overlapping arms,
                                # not two flags or a square-envelope-only witness.
                                xa, xb = sorted((a[0], b[0]))
                                l, d, r, t = corner
                                horizontal_arm |= a[1] < d and max(l, xa) < min(r, xb)
                                vertical_arm |= d < a[1] < t and (xb > r if l == _RIM[0] else xa < l)
                                for xy, value in ((axy, z), (bxy, w)):
                                    self.assertEqual(current.setdefault(xy, value), value)
                                reference = prior.get(axy, 0), prior.get(bxy, 0)
                                drops = F(reference[0]) - z, F(reference[1]) - w
                            elif row["motion"] == "approach":
                                self.assertEqual((axy, z), (bxy, F(4.25)))
                                self.assertTrue(-10 <= w <= 0)
                                reference = (prior.get(bxy, 0),) * 2
                                drops = (F(reference[0]) - w,) * 2
                            else:
                                self.assertEqual(w, F(4.25))
                                self.assertIn(row["motion"], ("retract", "connect"))
                                self.assertIsNone(row["nominal_engaged_drop_upper_mm"])
                                self.assertIsNone(row["previous_nominal_z_mm"])
                                continue
                            self.assertEqual(row["previous_nominal_z_mm"], list(reference))
                            bound = F(row["nominal_engaged_drop_upper_mm"])
                            self.assertTrue(0 <= min(drops) <= max(drops) <= bound <= F(stage["max_stepdown_mm"]))
                        self.assertTrue(real_peak and horizontal_arm and vertical_arm)
                        if stage["kind"] == "finish":
                            self.assertTrue(variable)
                        prior = current
                self.assertEqual(cursor, len(steps))
                first = c.preview_relief_process_l_boundary(**args, limit=23)
                self.assertEqual(first, snapshot.page(0, 23))
                self.assertEqual(self.via_mcp(c, args | {"limit": 23}), first)
                self.assertEqual(self.via_mcp(c, args | {"offset": 23, "limit": 23, "plan_hash": first["plan_hash"]}),
                                 snapshot.page(23, 23))
                self.assertEqual(self.state(c), before)

    def check_sweep(self, a, b, corner, origin):
        def exact(value, shift):
            return F(value)

        def represented(value, shift):
            return F(value + shift) - F(shift)

        def roundtrip(value, shift):
            return F((value + shift) - shift)

        radius = F(5, 8)
        # At each frame representation, check the bounding rectangle of the
        # *whole* finite cutter sweep against outer edges and the missing corner.
        for convert in (exact, represented, roundtrip):
            ox, oy = origin
            lo, hi = sorted(convert(p[0], ox) for p in (a, b))
            y = convert(a[1], oy)
            self.assertEqual(y, convert(b[1], oy))
            self.assertLess(lo, hi)
            sweep = lo-radius, y-radius, hi+radius, y+radius
            x0, y0, x1, y1 = sweep
            l, d, r, t = [convert(value, shift) for value, shift in zip(_RIM, (ox, oy, ox, oy), strict=True)]
            h, j, k, m = [convert(value, shift) for value, shift in zip(corner, (ox, oy, ox, oy), strict=True)]
            self.assertTrue(l < x0 < x1 < r and d < y0 < y1 < t)
            self.assertTrue(x1 < h or x0 > k or y1 < j or y0 > m)
        # Union of actual work, draw-derived and roundtrip XY bounds cannot
        # have an extremum overlooked by individually probing the three boxes.
        extents = ([convert(p[0], origin[0]) for convert in (exact, represented, roundtrip) for p in (a, b)],
                   [convert(a[1], origin[1]) for convert in (exact, represented, roundtrip)])
        combined = min(extents[0])-radius, min(extents[1])-radius, max(extents[0])+radius, max(extents[1])+radius
        return envelope(combined, _VALUES)

    def test_no_implicit_stages_and_whole_plan_refusal_after_late_failure(self):
        c, settings = installed(heights()), spec()
        rough, finish = settings["stages"]
        rough_only = settings | {"stages": [rough, finish | {"enabled": False}]}
        solo = c._relief_process_l_snapshot("l-domain", rough_only, box_for(False, False), **c.guard())
        self.assertTrue(all(row.stage.kind == "rough" for row in solo.steps))
        self.assertEqual(solo.stages[1].layers, ())
        for rows, code in (([rough | {"enabled": False}, finish], "RELIEF_PROCESS_STEPDOWN"),
                           ([finish], "RELIEF_PROCESS_STEPDOWN"),
                           ([rough, finish | {"max_stepdown_mm": .4}], "RELIEF_PROCESS_STEPDOWN"),
                           ([rough | {"enabled": False}], "INVALID_RELIEF_PROCESS_SETUP"),
                           ([finish, rough], "INVALID_RELIEF_PROCESS_SETUP"),
                           ([rough | {"allowance_mm": nextafter(1.5, inf)}], "RELIEF_PROCESS_ALLOWANCE")):
            with self.subTest(code=code, stages=rows):
                self.refuses(c, code, args=self.args(c, settings=settings | {"stages": rows}, limit=1), via_mcp=True)
        equality = settings | {"stages": [rough | {"allowance_mm": 1.5}]}
        equal = c._relief_process_l_snapshot("l-domain", equality, box_for(False, False), **c.guard())
        self.assertTrue(any(s.line.motion == "cut" and s.line.surface_z_bounds_mm[1] == -1.5
                            and max(s.line.start_mm[2], s.line.end_mm[2]) == 0 for s in equal.steps))
        finish_only = settings | {"stages": [rough | {"enabled": False}, finish | {"max_stepdown_mm": 9}]}
        single = c._relief_process_l_snapshot("l-domain", finish_only, box_for(False, False), **c.guard())
        self.assertEqual(single.stages[0].layers, ())
        self.assertTrue(all(s.stage.kind == "finish" for s in single.steps))
        self.assertTrue(all(s.line == line for s, line in zip(single.steps, single.source.steps, strict=True)))
        for step in single.steps:
            if step.line.motion in ("cut", "approach"):
                self.assertEqual(step.previous_nominal_z_mm, (0., 0.))
        for cap, value in (("MAX_STEPS", 310), ("MAX_LAYERS", 5)):
            with patch.object(relief_process, cap, value):
                self.refuses(c, "RELIEF_PROCESS_LIMIT")

        high = list(_VALUES)
        high[7*_NX+10] = 17.
        changed = installed(heights(values=high))
        missing_high = changed.preview_relief_process_l_boundary(**self.args(changed, limit=1))
        ordinary = c.preview_relief_process_l_boundary(**self.args(c, limit=1))
        self.assertEqual(missing_high["steps"], ordinary["steps"])
        self.assertNotEqual(missing_high["source_plan_hash"], ordinary["source_plan_hash"])
        high[7*_NX+1] = 18.
        self.refuses(installed(heights(values=high)), "RELIEF_FINISHING_Z_RANGE", via_mcp=True)
        self.refuses(c, "RELIEF_TOOL_CLEARANCE", args=self.args(c, [-1.25, 3.25, 13, 7.5], limit=1))
        self.refuses(c, "INVALID_RELIEF_L_BOUNDARY", args=c.guard() | {"grid_id": "l-domain", "spec": settings,
                                                                     "corner_cutout_work_mm": None})
        self.refuses(installed(heights(known=False)), "RELIEF_DESIGN_DATUM_REQUIRED")

    def test_scope_bounds_late_source_fingerprint_and_no_promotion_to_saved_or_refresh(self):
        c, settings = installed(heights()), spec()
        args = self.args(c, limit=1)
        rect_args = c.guard() | {"grid_id": "l-domain", "spec": settings, "limit": 1}
        l = c.preview_relief_process_l_boundary(**args)
        rect = c.preview_relief_process(**rect_args)
        self.assertEqual(rect["scope"], "offline_relief_rough_finish_preview")
        self.assertTrue(rect["boundary_id"].startswith("rect:"))
        self.assertNotIn("source_scope", rect)
        self.assertNotIn("corner_cutout_work_mm", rect["setup"])
        for changes in ({"plan_hash": rect["plan_hash"]}, {"offset": 1},
                        {"corner_cutout_work_mm": box_for(True, False), "offset": 1, "plan_hash": l["plan_hash"]},
                        {"spec": settings | {"stages": [settings["stages"][0]]}, "plan_hash": l["plan_hash"]}):
            self.refuses(c, "PREVIEW_MISMATCH", args=args | changes)
        self.refuses(c, "INVALID_ARGUMENT", args=args | {"offset": l["step_count"]+1, "plan_hash": l["plan_hash"]})
        terminal = c.preview_relief_process_l_boundary(**(args | {"offset": l["step_count"], "plan_hash": l["plan_hash"]}))
        self.assertEqual((terminal["steps"], terminal["next_offset"]), ([], None))
        with self.assertRaises(ToolError):
            self.via_mcp(c, args | {"output": "forbidden.eng"})
        real_source = c._relief_finishing_l_snapshot("l-domain", settings["setup"], box_for(False, False), **c.guard())
        for swapped in (replace(real_source, steps=real_source.steps[:-1]),
                        replace(real_source, scope=relief_finishing.SCOPE),
                        replace(real_source, revision=real_source.revision + 1)):
            with patch.object(c, "_relief_finishing_l_snapshot", return_value=swapped):
                self.refuses(c, "PREVIEW_MISMATCH", args=args)
        before = self.state(c)
        with self.assertRaises(WorkbenchError) as bad:
            c.cam_commit_relief_process("l-domain", settings, **c.guard(), plan_hash=l["plan_hash"], request_id="trial")
        self.assertEqual(bad.exception.code, "PREVIEW_MISMATCH")
        with self.assertRaises(WorkbenchError) as bad:
            c.cam_commit_relief_process("l-domain", settings | {"setup": l["setup"]}, **c.guard(),
                                        plan_hash=l["plan_hash"], request_id="trial")
        self.assertEqual(bad.exception.code, "INVALID_RELIEF_FINISHING_SETUP")
        with patch.object(c, "_relief_finishing_snapshot", return_value=real_source):
            with self.assertRaises(WorkbenchError) as bad:
                c.cam_commit_relief_process("l-domain", settings, **c.guard(), plan_hash=l["plan_hash"], request_id="trial")
            self.assertEqual(bad.exception.code, "PREVIEW_MISMATCH")
        self.assertEqual(self.state(c), before)

        saved = c.cam_commit_relief_process("l-domain", settings, **c.guard(), plan_hash=rect["plan_hash"], request_id="rect")
        oid = saved["operation_id"]
        prior = self.state(c)
        result = c.cam_read_relief_process(oid, **c.guard(), limit=1)
        self.assertTrue(result["boundary_id"].startswith("rect:"))
        with self.assertRaises(WorkbenchError) as bad:
            c.cam_refresh_relief_process_commit(oid, **c.guard(), refresh_hash=l["plan_hash"])
        self.assertEqual(bad.exception.code, "PREVIEW_MISMATCH")
        with self.assertRaises(WorkbenchError) as bad:
            c.cam_refresh_relief_process_preview(oid, **c.guard(), spec=settings | {"setup": l["setup"]})
        self.assertEqual(bad.exception.code, "INVALID_RELIEF_FINISHING_SETUP")
        self.assertEqual(self.state(c), prior)
        self.refuses(c, "STALE_DOCUMENT", args=args | {"offset": 1, "plan_hash": l["plan_hash"]})
        self.refuses(c, "PREVIEW_MISMATCH", args=args | c.guard() | {"offset": 1, "plan_hash": l["plan_hash"]})

        generate = relief_process.generate

        def revision_after_solve(*parameters):
            result = generate(*parameters)
            c.document.edit(replace(c.document.drawing, height_grids=(heights(values=(*_VALUES[:-1], 7)),)))
            return result

        with patch("engraving.relief_process.generate", side_effect=revision_after_solve):
            self.assertEqual(self.via_mcp(c, self.args(c, limit=1), error=True)["code"], "STALE_DOCUMENT")


if __name__ == "__main__":
    unittest.main()
