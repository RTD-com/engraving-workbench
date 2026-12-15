"""Registered saved-planar whole-cell proof using only public synthetic drawings."""
import asyncio
from dataclasses import replace
from fractions import Fraction as F
import json
from math import inf, nextafter
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, planar_playback, relief_playback, toolpath_model
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import attach_existing
from test_s22_engraving_region_preview_cells import corners
from test_s22_engraving_region_preview_points import distance2
import test_s22_planar_playback as saved_playback
from test_s22_planar_playback import BASE, SAMPLE, configured

_TOOL = "inspect_planar_playback_cells"


class S22SavedPlanarCellsTests(unittest.TestCase):
    setUp = saved_playback.S22PlanarPlaybackTests.setUp
    state = saved_playback.S22PlanarPlaybackTests.state

    def registered(self, request):
        def dispatch(workspace, name, args):
            wire = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), wire)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as call:
                answer = await make_server(self.root).call_tool(_TOOL, request)
                call.assert_called_once()
                return answer.structured_content

        return asyncio.run(run())

    def refuse(self, code, request):
        state = self.state()
        with self.assertRaises(WorkbenchError) as error:
            self.c.inspect_planar_playback_cells(**request)
        self.assertEqual(error.exception.code, code)
        self.assertEqual(self.state(), state)
        wire = self.registered(request)
        self.assertEqual(wire["error"]["code"], code)
        self.assertNotIn("result", wire)
        return error.exception

    def scene(self, anchor=(0., 0.)):
        c = self.c
        ox, oy = .125, .25
        wx, wy = anchor[0]-ox, anchor[1]-oy
        def drawn(x, y):
            return [anchor[0]+x, anchor[1]+y]

        ids = [c.create_line(drawn(*a), drawn(*b), **c.guard())["entity_id"]
               for a, b in (((5., 5.), (17., 14.)), ((5., 18.), (22., 18.)), ((22., 20.25), (5., 20.25)))]
        params = BASE | {"work_origin_mm": [ox, oy], "stock_bounds_mm": [wx, wy, wx+31, wy+27], "tool_diameter_mm": 2.5}
        oid = configured(c, ids, params, "cells")
        return ids, oid, params, (wx, wy)

    def request(self, oid, cells):
        current = self.c.inspect_toolpath_model([oid], **self.c.guard())
        return {"operation_id": oid, "model_hash": current["model_hash"], "cells_work_xy_mm": cells, **self.c.guard()}

    def test_near_far_actual_saved_path_finite_capsules_and_witness_parity(self):
        for anchor in ((0., 0.), (540_322.375, -671_277.625)):
            with self.subTest(anchor=anchor):
                self.c = c = Commands()
                ids, oid, _, (wx, wy) = self.scene(anchor)

                def work(x0, y0, x1, y1):
                    return [wx+x0, wy+y0, wx+x1, wy+y1]

                diagonal = work(10.5, 9., 11.25, 9.625)
                # Even a positive corner proof must come from one and the same
                # cut. All four corners here are within at least one swept disk.
                union_only = work(11., 17.75, 12., 20.5)
                tie = work(11., 19.0625, 12., 19.1875)
                tangent = work(11., 21.125, 12., 21.5)
                outside = tangent[:-1] + [nextafter(tangent[-1], inf)]
                endpoint = work(23., 19.125, 23.125, 19.375)
                virtual = work(21.875, 18.875, 22.125, 19.375)
                cells = [diagonal, union_only, tie, tangent, outside, endpoint, virtual]
                req = self.request(oid, cells)
                state = self.state()
                original = c.inspect_planar_playback(oid, SAMPLE, **c.guard())
                metadata = c.inspect_toolpath_model([oid], **c.guard())["operations"][0]
                steps = c.read_toolpath_model_steps([oid], oid, req["model_hash"], **c.guard(), limit=100)["steps"]
                self.assertEqual(len(steps), metadata["step_count"])
                self.assertTrue(any(s["motion"] == "connect" and all(distance2(p, s) <= F(25, 16)
                                    for p in corners(virtual)) for s in steps))
                cuts = [s for s in steps if s["motion"] == "cut"]
                self.assertTrue(all(any(distance2(p, s) <= F(25, 16) for s in cuts) for p in corners(union_only)))
                result = c.inspect_planar_playback_cells(**req)
                self.assertEqual(self.registered(req), {"ok": True, "result": result})
                self.assertEqual(c.inspect_planar_playback(oid, SAMPLE, **c.guard()), original)
                self.assertEqual(result["scope"], "offline_saved_planar_cell_probe")
                self.assertEqual(result["source_model_hash"], original["source_model_hash"])
                self.assertEqual(result["stock"], original["stock"])
                self.assertEqual(result["tool"], original["tool"])
                self.assertEqual(result["frame"], original["frame"])
                self.assertEqual(result["source"]["entity_ids"], ids)
                self.assertEqual(result["source"], metadata["source"])
                self.assertEqual(result["operation_id"], oid)
                self.assertEqual(result["cut_action_count"], len(cuts))
                self.assertEqual(result["max_corner_action_checks"], len(cuts)*len(cells)*4)
                self.assertFalse(any(result[k] for k in ("coverage_verified", "physical_verified", "machine_ready")))
                self.assertNotIn("steps", result)
                self.assertNotIn("frames", result)
                for index, (box, cell) in enumerate(zip(cells, result["cells"], strict=True)):
                    found = [step for step in cuts if all(distance2(p, step) <= F(25, 16) for p in corners(box))]
                    winner = min(found, key=lambda m: (m["end_mm"][2], m["index"])) if found else None
                    self.assertEqual(cell, {
                        "index": index, "bounds_work_xy_mm": box,
                        "status": "proven_nominal" if winner else "unknown",
                        "z_mm": winner["end_mm"][2] if winner else None,
                        "witness": ({"layer_index": winner["path_ref"][0], "path_ref": winner["path_ref"],
                                     "action_index": winner["index"]} if winner else None),
                    })
                self.assertEqual([row["z_mm"] for row in result["cells"][:6]], [-2.625, None, -2.625, -2.625, None, None])
                self.assertEqual(result["cells"][-1]["status"], "unknown")
                self.assertEqual(result["cell_probe_hash"], cam.canonical_digest(
                    {k: v for k, v in result.items() if k != "cell_probe_hash"}))
                self.assertEqual(self.state(), state)

    def test_same_saved_identity_after_reopen_but_new_model_and_no_early_rebind(self):
        c = self.c
        ids, oid, params, _ = self.scene()
        rect = [[11, 18, 12, 18.5]]
        first = self.request(oid, rect)
        first_result = c.inspect_planar_playback_cells(**first)
        extra = configured(c, [ids[0]], params, "extra")
        current = self.request(oid, rect)
        c.cam_set_enabled(oid, False, **c.guard())
        self.refuse("DISABLED_OPERATION", current | c.guard())
        c.cam_set_enabled(oid, True, **c.guard())
        self.refuse("PREVIEW_MISMATCH", current | c.guard())
        current = self.request(oid, rect)
        other = self.request(extra, rect)
        aggregate = c.inspect_toolpath_model([oid, extra], **c.guard())["model_hash"]
        creation = c.cam_preview(ids, params, **c.guard())["plan_hash"]
        for wrong in (other["model_hash"], aggregate, creation, first_result["cell_probe_hash"]):
            self.refuse("PREVIEW_MISMATCH", current | {"model_hash": wrong})
        path = Path(c.save_project_as(self.root / "nominal.cad.json", **c.guard())["path"])
        raw = path.read_bytes()
        c.open_project(path, **c.guard())
        self.refuse("STALE_DOCUMENT", current)
        self.refuse("PREVIEW_MISMATCH", current | c.guard())
        reopened = self.request(oid, rect)
        reopened_result = c.inspect_planar_playback_cells(**reopened)
        self.assertEqual(self.registered(reopened)["result"], reopened_result)
        for key in ("operation_id", "source", "frame", "stock", "tool", "cells"):
            self.assertEqual(first_result[key], reopened_result[key])
        self.assertNotEqual(first_result["cell_probe_hash"], reopened_result["cell_probe_hash"])
        c.move_entities(ids[1:2], (.375, 0.), **c.guard())
        stale = reopened | c.guard()
        self.refuse("STALE_OPERATION", stale)
        p = c.cam_refresh_preview(oid, **c.guard())
        self.refuse("STALE_OPERATION", stale)
        c.cam_refresh_commit(oid, refresh_hash=p["refresh_hash"], **c.guard())
        self.refuse("PREVIEW_MISMATCH", reopened | c.guard())
        self.assertEqual(c.inspect_planar_playback_cells(**self.request(oid, rect))["cells"][0]["z_mm"], -2.625)
        self.assertEqual(path.read_bytes(), raw)

    def test_true_arc_rejected_without_passing_its_chord_to_cell_check_or_changing_point_path(self):
        c = self.c
        line = c.create_line([4., 6.], [14., 6.], **c.guard())["entity_id"]
        arc = c.create_polyline([(25., 15., -1.), (17., 15.)], **c.guard())["entity_id"]
        oid = configured(c, [line, arc], BASE, "mixed")
        req = self.request(oid, [[5., 5.5, 6., 6.5]])
        points = c.inspect_planar_playback(oid, SAMPLE, **c.guard())
        steps = c.read_toolpath_model_steps([oid], oid, req["model_hash"], **c.guard(), limit=100)["steps"]
        actual_arc = next(s for s in steps if s["type"] == "arc")
        self.assertEqual(actual_arc["sweep_deg"], -180.)
        self.assertTrue(any(s["motion"] == "cut" and s["type"] == "line" for s in steps[:actual_arc["index"]]))
        state = self.state()
        with patch.object(planar_playback._Move, "depth_at") as score:
            error = self.refuse("UNSUPPORTED_PLANAR_CELL_MOTION", req)
            self.assertEqual(error.location.action_index, actual_arc["index"])
            self.assertEqual(error.location.path_ref, tuple(actual_arc["path_ref"]))
            score.assert_not_called()
        self.assertEqual(self.state(), state)
        self.assertEqual(c.inspect_planar_playback(oid, SAMPLE, **c.guard()), points)
        self.assertEqual(c.read_toolpath_model_steps([oid], oid, req["model_hash"], **c.guard(), limit=100)["steps"], steps)

    def test_setup_and_membership_rejection_before_cells_and_late_action_failure(self):
        c = self.c
        ids, oid, params, _ = self.scene()
        no_setup = attach_existing(c, [ids[0]], params, request_id="missing-stock")
        ball = configured(c, [ids[0]], params, "ball-stock", kind="ball_end")
        history = configured(c, [ids[0]], params, "old-dependencies")
        c.document.edit(replace(c.document.drawing, cam_operations=tuple(
            replace(row, dependency_hash=None) if row.id == history else row for row in c.document.drawing.cam_operations
        )))
        req = self.request(oid, [[10.5, 9., 11., 9.5]])
        self.refuse("TOOLPATH_SETUP_REQUIRED", req | {"operation_id": no_setup})
        self.refuse("UNSUPPORTED_PLANAR_PLAYBACK_SETUP", self.request(ball, req["cells_work_xy_mm"]))
        self.refuse("UNKNOWN_OPERATION_DEPENDENCIES", req | {"operation_id": history})
        self.refuse("UNKNOWN_OPERATION", req | {"operation_id": "preview:temporary"})
        self.refuse("INVALID_ARGUMENT", req | {"model_hash": "x"})
        self.refuse("INVALID_ARGUMENT", req | {"cells_work_xy_mm": [[0, 0, 2**54+1, 1]]})
        self.refuse("PLANAR_PROBE_OUTSIDE_STOCK", req | {"cells_work_xy_mm": req["cells_work_xy_mm"] + [[-1, 0, 2, 1]]})
        for delta in ({"destination": "not_requested.dxf"}, {"cells_work_xy_mm": [[True, 0, 2, 1]]},
                      {"cells_work_xy_mm": req["cells_work_xy_mm"]*33}):
            with self.subTest(delta=delta), self.assertRaises(ToolError):
                self.registered(req | delta)
        with patch.object(relief_playback, "MAX_POINT_TESTS", 1):
            self.refuse("RELIEF_PLAYBACK_LIMIT", req)

        model, context = c._offline_toolpath_model([oid], **c.guard())
        path, = model.operations
        bad = replace(path.steps[-1], end=(*path.steps[-1].end[:2], 0.))
        broken = toolpath_model.Toolpath((replace(path, steps=(*path.steps[:-1], bad)),))
        with (patch.object(c, "_offline_toolpath_model", return_value=(broken, context)),
              patch.object(planar_playback._Move, "depth_at") as score):
            error = self.refuse("INVALID_PLANAR_PLAYBACK_PATH", req)
            self.assertEqual(error.location.action_index, len(path.steps)-1)
            self.assertEqual(error.location.end_mm, bad.end)
            score.assert_not_called()
        valid = replace(path.steps[-1], path_closed=not path.steps[-1].path_closed)
        altered = toolpath_model.Toolpath((replace(path, steps=(*path.steps[:-1], valid)),))
        with patch.object(c, "_offline_toolpath_model", return_value=(altered, context)):
            self.refuse("PREVIEW_MISMATCH", req)
        c.document.edit(replace(c.document.drawing, entities=tuple(e for e in c.document.drawing.entities if e.id != ids[1])))
        self.refuse("STALE_OPERATION", req | c.guard())
