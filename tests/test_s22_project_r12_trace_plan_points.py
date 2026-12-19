"""Real saved R12 plan, independent cut-point witnesses, Commands and registered MCP."""

import asyncio
from dataclasses import replace
from fractions import Fraction as F
from hashlib import sha256
import json
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, planar_playback, r12_trace_probe
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_s17_r12_trace_toolpath as trace
import test_s21_project_r12_trace_plan as archive

_TOOL = "inspect_project_r12_trace_plan_points"
_POINTS = [[18.25, 14.25], [26., 8.], [26., 4.], [6., 6.75],
           [6., nextafter(6.75, inf)], [12., 6.], [19., 12.], [21.5, 7.5]]


class R12TracePointProbeTests(unittest.TestCase):
    def plan(self, origin=trace.FAR, *, narrow=False):
        support = archive.ProjectR12TraceTests()
        self.addCleanup(support.doCleanups)
        h = support.example(origin)
        c = h.c
        if narrow:
            box = [0., 0., 32.5, 32.]
            h.spec = h.spec | {"stock_bounds_mm": box}
            h.setup = h.setup | {"stock": h.setup["stock"] | {"bounds_work_mm": box}}
        record = support.accepted(h)["plan"]
        before = c.read_project_r12_trace_plan(**support.rights(record, c), limit=1)
        path = h.root / "wood.cad.json"
        c.save_project_as(path, **c.guard())
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 23)
        h.path.unlink()
        c.open_project(path, **c.guard())
        rights = support.rights(record, c)
        now = c.read_project_r12_trace_plan(**rights, limit=1)
        self.assertNotEqual(now["review_hash"], before["review_hash"])
        return h, record, rights, before, now

    def refused(self, h, code, **request):
        unchanged = h.state()
        with self.assertRaises(WorkbenchError) as caught:
            h.c.inspect_project_r12_trace_plan_points(**request)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(h.state(), unchanged)
        return caught.exception

    def test_signed_arcs_finite_exact_edge_and_only_cut_actions_after_reopen(self):
        for origin in ([11.25, -9.5], trace.FAR):
            with self.subTest(origin=origin):
                h, plan, rights, _, now = self.plan(origin)
                c = h.c
                # The unrequested, coincident #2 still has its own along-line role.
                self.assertEqual(h.originals[1]["geometry_sha256"], h.originals[2]["geometry_sha256"])
                c.select_entities([h.ids[2], h.ids[7]])
                before = h.state()
                ask = rights | {"review_hash": now["review_hash"], "points_work_xy_mm": _POINTS}
                got = c.inspect_project_r12_trace_plan_points(**ask)
                self.assertEqual(got["scope"], r12_trace_probe.SCOPE)
                self.assertEqual(got["evaluated_motion"], "cut_only")
                self.assertEqual(got["r12_source"], plan["r12_source"])
                self.assertEqual(got["frame"]["origin_drawing_xy_mm"], list(origin))
                self.assertEqual(got["source_review_hash"], now["review_hash"])
                self.assertEqual(got["source_model_hash"], now["s17_model_hash"])
                self.assertEqual(got["probe_hash"], cam.canonical_digest({k: v for k, v in got.items()
                                                                        if k != "probe_hash"}))
                self.assertNotEqual(got["probe_hash"], now["review_hash"])
                self.assertEqual(got["point_action_checks"], 8 * len(_POINTS))
                base, middle, final = got["frames"]
                expected_first = [1, 9, None, 5, None, None, 1, None]
                expected_last = [14, 22, None, 18, None, None, 14, None]
                self.assertTrue(all(p["status"] == "unreached" for p in base["samples"]))
                self.assertEqual([p["first_contact_action_index"] for p in final["samples"]], expected_first)
                self.assertEqual([p["last_lowering_action_index"] for p in final["samples"]], expected_last)
                for frame, z in ((middle, -.75), (final, -1.25)):
                    self.assertEqual([p["status"] for p in frame["samples"]],
                                     ["lowered" if i is not None else "unreached" for i in expected_first])
                    self.assertEqual([p["z_mm"] for p in frame["samples"]],
                                     [z if i is not None else 0. for i in expected_first])
                cut_actions = {row["index"]: row for row in got["cut_actions"]}
                only = {1: 3, 5: 1, 9: 8, 14: 3, 18: 1, 22: 8}
                self.assertEqual(set(cut_actions), set(only))
                self.assertEqual((cut_actions[1]["sweep_deg"], cut_actions[9]["sweep_deg"]), (90., -180.))
                published = c.read_project_r12_trace_plan(**rights, review_hash=now["review_hash"], limit=100)["steps"]
                self.assertEqual((published[0]["motion"], published[7]["motion"], published[20]["motion"]),
                                 ("approach", "connect", "connect"))
                for i, ordinal in only.items():
                    row = cut_actions[i]
                    self.assertEqual((row["entity_id"], row["ordinal"]), (h.ids[ordinal], ordinal))
                    self.assertEqual({k: v for k, v in row.items() if k not in ("ordinal", "original_type")}, published[i])
                for flag in ("coverage_verified", "physical_verified", "machine_ready", "active_cam_operation",
                             "supports_export", "writes_files"):
                    self.assertIs(got[flag], False)
                self.assertEqual(h.state(), before)

    def test_exact_half_tangent_and_adjacent_points_on_reopened_original_arc(self):
        center = (10.5, 9.5)
        for origin, start, axis in (((0., 0.), 0, 1), ((712_315.25, -330_012.125), 60, 0),
                                    ((-621_105.25, 431_002.125), 150, 1)):
            with self.subTest(start=start, origin=origin), TemporaryDirectory() as directory:
                root, c = Path(directory), Commands()
                source = root / "synthetic-arc.dxf"
                dxf = ezdxf.new("R12")
                for _ in range(2):
                    drawing_center = tuple(a + b for a, b in zip(center, origin, strict=True))
                    dxf.modelspace().add_arc(drawing_center, 1., start, start + 30)
                dxf.saveas(source)
                c.import_dxf(source, source_unit="mm", track_r12_source_ordinals=True, **c.guard())
                header = c.inspect_r12_source_index(**c.guard())
                indices = {"source_id": header["source_id"], "source_sha256": sha256(source.read_bytes()).hexdigest()}
                original, twin = c.inspect_r12_source_index(ordinals=[1, 2], **indices, **c.guard())["rows"]
                self.assertEqual(original["geometry_sha256"], twin["geometry_sha256"])
                self.assertNotEqual(original["original_id"], twin["original_id"])
                key = original["original_id"]
                c.set_contour_roles([{"entity_id": key, "role": "on_line"},
                                     {"entity_id": twin["original_id"], "role": "ignore"}], **c.guard())
                spec = dict(mode="on_line", compensation="none", work_origin_mm=list(origin),
                            stock_bounds_mm=[0., 0., 20., 16.], tool_diameter_mm=2., depth_mm=1.25,
                            max_stepdown_mm=.75, safety_z_mm=3.)
                setup = {
                    "units": "mm",
                    "stock": {"stock_id": "sample-stock", "bounds_work_mm": spec["stock_bounds_mm"], "thickness_mm": 6.},
                    "tool": {"tool_id": "sample-flat", "kind": "flat_end", "diameter_mm": 2.},
                    "frame": {"frame_id": "sample-frame", "origin_drawing_xy_mm": list(origin),
                              "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
                    "sources": dict.fromkeys(("stock", "tool", "frame", *spec), "operator_confirmed"),
                }
                args = indices | c.guard() | dict(ordinals=[1], spec=spec, setup=setup, intent="trace")
                trial = c.preview_r12_trace_toolpath(**args)
                plan = c.confirm_project_r12_trace_plan(name="圆弧木饰边缘", model_hash=trial["model_hash"],
                                                       confirmed=True, **args)["plan"]
                old = c.read_project_r12_trace_plan(**archive.ProjectR12TraceTests.rights(plan, c))["review_hash"]
                path = root / "trace.cad.json"
                c.save_project_as(path, **c.guard())
                raw = path.read_bytes()
                self.assertEqual(json.loads(raw)["schema_version"], 23)
                source.unlink()
                c.open_project(path, **c.guard())
                rights = archive.ProjectR12TraceTests.rights(plan, c)
                now = c.read_project_r12_trace_plan(**rights)
                tangent = center[axis] + 1.
                points = []
                for x in (nextafter(tangent, -inf), tangent, nextafter(tangent, inf)):
                    xy = list(center)
                    xy[axis] = x
                    points.append(xy)
                # The radial projection lies outside the arc, and the nearer
                # endpoint's component in the sample direction is exactly 1/2.
                # Thus the analytic squared distances are 1 + h² - h.
                radial = [F(xy[axis]) - F(center[axis]) for xy in points]
                distances = [1 + h*h - h for h in radial]
                self.assertLess(distances[0], 1)
                self.assertEqual(distances[1], 1)
                self.assertGreater(distances[2], 1)
                doc = c.document
                before = doc.drawing, doc.selection, doc.selection_epoch, tuple(doc._history), c.guard()
                with self.assertRaises(WorkbenchError) as stale:
                    c.inspect_project_r12_trace_plan_points(**rights, review_hash=old, points_work_xy_mm=points)
                self.assertEqual(stale.exception.code, "PREVIEW_MISMATCH")
                report = c.inspect_project_r12_trace_plan_points(**rights, review_hash=now["review_hash"],
                                                                points_work_xy_mm=points)
                cuts = [step for step in now["steps"] if step["motion"] == "cut"]
                self.assertEqual([(step["entity_id"], step["start_angle_deg"], step["sweep_deg"], step["radius_mm"])
                                  for step in cuts], [(key, start, 30., 1.)] * 2)
                self.assertEqual(report["cut_actions"], [step | {"ordinal": 1, "original_type": "ARC"} for step in cuts])
                for i, expected_z in enumerate((-.75, -1.25)):
                    rows = report["frames"][i+1]["samples"]
                    self.assertEqual([(p["status"], p["z_mm"], p["first_contact_action_index"],
                                       p["last_lowering_action_index"]) for p in rows],
                                     [("lowered", expected_z, cuts[0]["index"], cuts[i]["index"])] * 2
                                     + [("unreached", 0., None, None)])
                self.assertFalse(report["coverage_verified"] or report["physical_verified"] or report["machine_ready"])
                self.assertIs(c.document, doc)
                self.assertEqual((doc.drawing, doc.selection, doc.selection_epoch, tuple(doc._history), c.guard()), before)
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(set(root.iterdir()), {path})

    def test_requires_exact_current_record_review_points_and_source(self):
        h, _, rights, old, now = self.plan()
        c = h.c
        req = rights | {"review_hash": now["review_hash"], "points_work_xy_mm": [[26., 8.]]}
        for code, bad in (
            ("PREVIEW_MISMATCH", {"review_hash": old["review_hash"]}),
            ("PREVIEW_MISMATCH", {"review_hash": now["s17_model_hash"]}),
            ("PROJECT_R12_TRACE_PLAN_MISMATCH", {"record_hash": "0"*64}),
            ("PROJECT_R12_TRACE_PLAN_MISMATCH", {"name": "另一个名称"}),
            ("INVALID_ARGUMENT", {"review_hash": None}),
            ("INVALID_ARGUMENT", {"points_work_xy_mm": [[True, 6.]]}),
            ("INVALID_ARGUMENT", {"points_work_xy_mm": [[6, 6], [6., 6.]]}),
            ("INVALID_ARGUMENT", {"points_work_xy_mm": [[(1 << 53) + 1, 6.]]}),
            ("PLANAR_PROBE_OUTSIDE_STOCK", {"points_work_xy_mm": [[6., 6.], [43., 6.]]}),
        ):
            with self.subTest(code=code, bad=bad):
                self.refused(h, code, **(req | bad))
        c.move_entities([h.ids[2]], [.25, 0.], **c.guard())
        self.refused(h, "STALE_DOCUMENT", **req)
        self.refused(h, "PREVIEW_MISMATCH", **(req | c.guard()))
        refreshed = c.read_project_r12_trace_plan(**(rights | c.guard()), limit=1)
        c.set_contour_roles([{"entity_id": h.ids[8], "role": "outline"}], **c.guard())
        request = req | c.guard() | {"review_hash": refreshed["review_hash"]}
        with patch.object(planar_playback, "prepare_preview_cut_probe", side_effect=AssertionError("stale source sampled")):
            self.refused(h, "STALE_PROJECT_R12_TRACE_PLAN_SOURCE", **request)
        c.undo(**c.guard())
        revived = c.read_project_r12_trace_plan(**(rights | c.guard()), limit=1)
        self.refused(h, "PREVIEW_MISMATCH", **(request | c.guard()))
        self.assertEqual(c.inspect_project_r12_trace_plan_points(
            **(request | c.guard() | {"review_hash": revived["review_hash"]}))["frames"][-1]["samples"][0]["status"],
            "lowered")

    def test_valid_s17_centerline_does_not_excuse_late_disk_over_stock(self):
        h, _, rights, _, now = self.plan(narrow=True)
        current = h.c.read_project_r12_trace_plan(**rights, review_hash=now["review_hash"], limit=100)
        self.assertEqual(current["steps"][10]["end_mm"][:2], [32., 7.])
        with patch.object(planar_playback._PreparedProbe, "evaluate", side_effect=AssertionError("partial frame")):
            error = self.refused(h, "INVALID_PLANAR_PLAYBACK_PATH", **rights, review_hash=now["review_hash"],
                                 points_work_xy_mm=[[18.25, 14.25]])
        self.assertIn("完整平底刀圆盘", str(error))
        self.assertIn("动作 10", str(error))

    def test_mismatched_model_even_at_valid_arc_endpoints_is_rejected(self):
        h, _, rights, _, now = self.plan()
        c = h.c
        genuine = c._r12_trace_toolpath_snapshot

        def corrupted(*args, **kwargs):
            operation, report = genuine(*args, **kwargs)
            moves = list(operation.steps)
            # The other semicircle has the same endpoints. Its signed
            # geometry is different even though endpoint checks would agree.
            moves[9] = replace(moves[9], arc=replace(moves[9].arc, sweep=180.))
            return replace(operation, steps=tuple(moves)), report

        with (patch.object(c, "_r12_trace_toolpath_snapshot", side_effect=corrupted),
              patch.object(planar_playback, "prepare_preview_cut_probe", side_effect=AssertionError("wrong S14 sampled"))):
            self.refused(h, "PREVIEW_MISMATCH", **rights, review_hash=now["review_hash"],
                         points_work_xy_mm=[[26., 8.]])

    def test_late_document_change_keeps_external_edit_but_gives_no_result(self):
        h, _, rights, _, now = self.plan()
        c = h.c
        prior = c.document.revision
        original = planar_playback._PreparedProbe.evaluate

        def delayed(prepared):
            frames = original(prepared)
            c.move_entities([h.ids[7]], [.25, 0.], **c.guard())
            return frames

        with patch.object(planar_playback._PreparedProbe, "evaluate", delayed):
            with self.assertRaises(WorkbenchError) as caught:
                c.inspect_project_r12_trace_plan_points(**rights, review_hash=now["review_hash"],
                                                         points_work_xy_mm=[[26., 8.]])
        self.assertEqual(caught.exception.code, "STALE_DOCUMENT")
        self.assertEqual(c.document.revision, prior + 1)

    def test_registered_mcp_uses_exact_points_without_state_changes(self):
        h, _, rights, _, now = self.plan()
        c = h.c
        request = rights | {"review_hash": now["review_hash"], "points_work_xy_mm": [[26., 8.], [12., 6.]]}
        unchanged = h.state()

        def dispatch(workspace, name, args):
            raw = json.dumps({"tool": name, "arguments": args}, allow_nan=False).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=workspace), raw)

        async def exercise():
            server = make_server(h.root)
            tools = {tool.name: tool for tool in await server.list_tools()}
            schema = tools[_TOOL].input_schema
            self.assertEqual(set(schema["required"]), request.keys())
            self.assertFalse(schema["additionalProperties"])
            given = (await server.call_tool(_TOOL, request)).structured_content
            self.assertEqual(given["result"], c.inspect_project_r12_trace_plan_points(**request))
            wrong = (await server.call_tool(_TOOL, request | {"review_hash": now["s17_model_hash"]})).structured_content
            self.assertEqual((wrong["ok"], wrong["error"]["code"]), (False, "PREVIEW_MISMATCH"))
            self.assertNotIn("result", wrong)
            with self.assertRaises(ToolError):
                await server.call_tool(_TOOL, request | {"points_work_xy_mm": [[i, 6] for i in range(17)]})

        with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
            asyncio.run(exercise())
        self.assertEqual(h.state(), unchanged)
