"""Independent synthetic observations of the neutral path object, never machine data."""

import asyncio
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
import json
from math import cos, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Arc
from engraving.toolpath_model import SCOPE, parse_toolpath, read_toolpath_json
from test_s13_machining_setup import SPEC, attach_existing, declare


def line(a, b, motion="cut"):
    return dict(type="line", motion=motion, start_mm=a, end_mm=b,
                entity_id="design-edge", path_ref=[0, 0], path_closed=False)


def arc(a, b, ctr, r, angle, sweep, closed=False):
    return dict(line(a, b), type="arc", center_mm=ctr, radius_mm=r,
                start_angle_deg=angle, sweep_deg=sweep, path_closed=closed)


def declared_frame(name, xy):
    return dict(frame_id=name, origin_drawing_xy_mm=xy, xy_axes="drawing_xy_aligned", z_zero="stock_top")


def known_tool(name, r, kind="flat_end"):
    return dict(tool_id=name, kind=kind, diameter_mm=2 * r)


def review_source(name):
    return dict(kind="explicit_design_review", record_id=name, entity_ids=["design-edge"], parameter_sources={})


def independent_model():
    a, b = [3, 0, -1], [0, -3, -1]
    q, t = [-2, -3, -1], [-2, -3, 4]
    first = dict(operation_id="op-first", frame=declared_frame("frame-A", [12, -8]),
                 tool=known_tool("tool-A", 1), source=review_source("record-A"),
                 steps=[
                     dict(type="event", event="tool_change", at_mm=[3, 0, 4], tool_id="tool-A"),
                     line([3, 0, 4], a, "approach"), arc(a, b, [0, 0, -1], 3, 0, -90),
                     dict(type="event", event="pause", at_mm=b),
                     line(b, q), line(q, t, "retract"), line(t, [9, 2, 4], "connect"),
                 ])
    p = [27, 11, -2]
    second = dict(operation_id="op-second", frame=declared_frame("frame-B", [50, -16]),
                  tool=known_tool("tool-B", 2, "ball_end"), source=review_source("record-B"),
                  steps=[arc(p, p, [27, 5, -2], 6, 90, -360, closed=True)])
    return dict(schema_version=1, scope=SCOPE, units="mm", operations=[first, second])


class S14ToolpathTests(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()

    def test_reject_expanded_json_before_returning_a_model_that_cannot_roundtrip(self):
        raw = json.dumps(independent_model(), separators=(",", ":"))
        actual = len(read_toolpath_json(raw).to_json().encode())
        self.assertGreater(actual, len(raw.encode()))
        with patch("engraving.toolpath_model.MAX_JSON_BYTES", actual - 1):
            with self.assertRaises(WorkbenchError) as error:
                read_toolpath_json(raw)
            self.assertEqual(error.exception.code, "INVALID_TOOLPATH")
        with patch("engraving.toolpath_model.MAX_JSON_BYTES", actual):
            self.assertEqual(read_toolpath_json(raw), read_toolpath_json(read_toolpath_json(raw).to_json()))

    def test_motion_metrics_separate_frames_ignore_events_and_include_arc_extrema(self):
        from math import pi, sqrt
        first, second = parse_toolpath(independent_model()).operations
        a, b = first.metrics(), second.metrics()
        self.assertEqual(a["min_mm"], [-2, -3, -1])
        self.assertEqual(a["max_mm"], [9, 2, 4])
        self.assertEqual(a["line_count"], 4)
        self.assertAlmostEqual(a["length_mm"], 12 + 1.5*pi + sqrt(146))
        self.assertEqual(b["min_mm"], [21, -1, -2])
        self.assertEqual(b["max_mm"], [33, 11, -2])
        self.assertAlmostEqual(b["length_mm"], 12*pi)

    def test_immutable_roundtrip_preserves_two_frames_tool_profiles_events_and_true_arcs(self):
        raw = independent_model()
        parsed = parse_toolpath(raw)
        self.assertEqual(parsed.as_dict(), raw)
        self.assertEqual(read_toolpath_json(parsed.to_json()), parsed)
        a, b = parsed.operations
        self.assertEqual((a.operation_id, b.operation_id), ("op-first", "op-second"))
        self.assertEqual(a.steps[2].arc.sweep, -90)
        self.assertEqual(b.steps[0].arc.sweep, -360)
        self.assertEqual(b.tool.kind, "ball_end")
        self.assertNotEqual(a.steps[-1].end, b.steps[0].start)
        self.assertEqual(a.steps[3].at, a.steps[2].end)
        with self.assertRaises(FrozenInstanceError):
            b.steps[0].motion = "connect"
        raw["operations"][0]["steps"][2]["end_mm"][0] = 17
        self.assertEqual(a.steps[2].end, (0, -3, -1))
        with self.assertRaises(WorkbenchError) as dup:
            read_toolpath_json(parsed.to_json().replace('"schema_version":1', '"schema_version":1,"schema_version":1', 1))
        self.assertIn("重复", str(dup.exception))

    def test_short_cross_zero_and_same_endpoint_long_arc_have_distinct_sweeps(self):
        raw = independent_model()
        op = raw["operations"][0]
        center = [8, 10, -3]
        p = [8 + 5 * cos(radians(350)), 10 + 5 * sin(radians(350)), -3]
        q = [8 + 5 * cos(radians(20)), 10 + 5 * sin(radians(20)), -3]
        op["steps"] = [arc(p, q, center, 5, 350, 30)]
        self.assertEqual(parse_toolpath(raw).operations[0].steps[0].arc.sweep, 30)
        op["steps"] = [arc(p, q, center, 5, 350, -330)]
        self.assertEqual(parse_toolpath(raw).operations[0].steps[0].arc.sweep, -330)
        op["steps"][0]["sweep_deg"] = 330
        with self.assertRaises(WorkbenchError):
            parse_toolpath(raw)

    def test_errors_are_located_for_discontinuity_duplicate_setup_unknown_type_and_numeric_overflow(self):
        def ref(raw):
            return raw["operations"][0]["steps"]
        changes = (
            ("steps[2]", lambda x: ref(x)[2].update(sweep_deg=90)),
            ("steps[2]", lambda x: ref(x)[2].update(start_angle_deg=10)),
            ("steps[2]", lambda x: ref(x)[2].update(end_mm=[0, -3, 0])),
            ("steps[3]", lambda x: ref(x)[3].update(at_mm=[0.0000000001, -3, -1])),
            ("steps[3]", lambda x: ref(x)[3].update(event="controller-code")),
            ("steps[6]", lambda x: ref(x)[6].update(start_mm=[-2, -3.00000000001, 4])),
            ("steps[6]", lambda x: ref(x)[6].update(end_mm=[float("inf"), 2, 4])),
            ("steps[6]", lambda x: ref(x)[6].update(entity_id="unlisted")),
            ("steps[6]", lambda x: ref(x)[6].update(path_closed=True)),
            ("operations[1]", lambda x: x["operations"][1].update(operation_id="op-first")),
            ("operations[1]", lambda x: x["operations"][1]["tool"].update(tool_id="tool-A")),
            ("operations[1]", lambda x: x["operations"][1]["frame"].update(frame_id="frame-A")),
        )
        for where, change in changes:
            with self.subTest(where=where, change=change):
                raw = independent_model()
                change(raw)
                with self.assertRaises(WorkbenchError) as err:
                    parse_toolpath(raw)
                self.assertEqual(err.exception.code, "INVALID_TOOLPATH")
                self.assertIn(where, str(err.exception))
        raw = independent_model()
        raw["operations"][0]["steps"] = [line([-1.7e308, 0, 0], [1.7e308, 0, 0])]
        with self.assertRaises(WorkbenchError):
            parse_toolpath(raw)
        with patch("engraving.toolpath_model.MAX_STEPS", 1):
            with self.assertRaises(WorkbenchError):
                parse_toolpath(independent_model())

    def attach_setup(self, c, ids, spec, name, kind="flat_end"):
        op_id = attach_existing(c, ids, spec, request_id=name)
        settings = c.get_machining_setup(op_id, **c.guard())["parameters"]
        setup = declare(settings, name, kind)
        guard = c.guard()
        p = c.preview_machining_setup(op_id, setup, **guard)
        c.commit_machining_setup(op_id, setup, p["confirmation_token"], **guard)
        return op_id

    def create_two(self, c):
        first = c.create_polyline([(10, 10, -1), (16, 10), (18, 10)], **c.guard())["entity_id"]
        off = SPEC | {"work_origin_mm": [4, 3], "stock_bounds_mm": [0, 0, 40, 40], "depth_mm": 2}
        first_id = self.attach_setup(c, [first], off, "positive")
        doc = c.document
        full = Entity("full-arc-retains-start", Arc((-25., -15.), 2.5, 45., 405.))
        doc.edit(replace(doc.drawing, entities=(*doc.drawing.entities, full)))
        second = SPEC | {"mode": "closed_profile", "compensation": "none", "work_origin_mm": [-30, -20],
                         "stock_bounds_mm": [0, 0, 25, 25], "depth_mm": 1}
        second_id = self.attach_setup(c, [full.id], second, "negative", "ball_end")
        return first, first_id, second_id

    def test_shared_adapter_preserves_order_layers_no_interoperation_motion_and_signed_arc(self):
        c = Commands()
        first_source, first, second = self.create_two(c)
        ordered = [second, first]
        snapshot = (c.guard(), c.document.drawing, list(self.root.iterdir()))
        guard = c.guard()
        summary = c.inspect_toolpath_model(ordered, **guard)
        a, b = summary["operations"]
        self.assertEqual([a["operation_id"], b["operation_id"]], [first, second])
        self.assertEqual(a["frame"]["origin_drawing_xy_mm"], [4, 3])
        self.assertEqual(a["source"]["entity_ids"], [first_source])
        self.assertEqual(a["arc_count"], 2)
        self.assertEqual(b["arc_count"], 2)
        self.assertNotEqual(a["tool"]["tool_id"], b["tool"]["tool_id"])
        p = c.read_toolpath_model_steps(ordered, first, summary["model_hash"], **guard, offset=1, limit=2)
        arc_step, line_step = p["steps"]
        self.assertEqual((arc_step["motion"], arc_step["start_mm"], arc_step["end_mm"], arc_step["sweep_deg"]),
                         ("cut", [6, 7, -1], [12, 7, -1], -180))
        self.assertEqual(arc_step["center_mm"], [9, 7, -1])
        self.assertEqual(line_step["start_mm"], arc_step["end_mm"])
        latter = c.read_toolpath_model_steps(ordered, first, summary["model_hash"], **guard, offset=p["next_offset"])
        self.assertTrue(any(s["path_ref"] == [1, 0] and s["motion"] == "connect" for s in latter["steps"]))
        second_view = c.read_toolpath_model_steps(ordered, second, summary["model_hash"], **guard)
        self.assertEqual(second_view["steps"][0]["motion"], "approach")
        self.assertEqual([s["start_angle_deg"] for s in second_view["steps"] if s["type"] == "arc"], [45, 225])
        self.assertTrue(all(s["path_closed"] for s in second_view["steps"]))
        self.assertEqual((c.guard(), c.document.drawing, list(self.root.iterdir())), snapshot)
        with self.assertRaises(WorkbenchError) as stale:
            c.read_toolpath_model_steps([first], first, summary["model_hash"], **guard)
        self.assertEqual(stale.exception.code, "PREVIEW_MISMATCH")

    def test_requires_the_declared_setup_and_rejects_stale_without_partial_return(self):
        c = Commands()
        source = c.create_circle((4, 9), 1, **c.guard())["entity_id"]
        s = SPEC | {"mode": "drill_points", "stock_bounds_mm": [0, 0, 30, 30]}
        legacy = attach_existing(c, [source], s)
        guard = c.guard()
        before = c.document.drawing
        with self.assertRaises(WorkbenchError) as unknown:
            c.inspect_toolpath_model([legacy], **guard)
        self.assertEqual(unknown.exception.code, "TOOLPATH_SETUP_REQUIRED")
        self.assertEqual(c.document.drawing, before)
        params = c.get_machining_setup(legacy, **guard)["parameters"]
        setup = declare(params, "drill")
        proof = c.preview_machining_setup(legacy, setup, **guard)
        c.commit_machining_setup(legacy, setup, proof["confirmation_token"], **guard)
        result = c.inspect_toolpath_model([legacy], **c.guard())
        self.assertEqual(result["operations"][0]["action_counts"], {"drill": 3, "retract": 3})
        p = c.read_toolpath_model_steps([legacy], legacy, result["model_hash"], **c.guard())
        self.assertTrue(all(row["type"] == "line" and not row["path_closed"] for row in p["steps"]))
        c.move_entities([source], (1, 0), **c.guard())
        with self.assertRaises(WorkbenchError) as stale:
            c.inspect_toolpath_model([legacy], **c.guard())
        self.assertEqual(stale.exception.code, "STALE_OPERATION")

    def test_real_desktop_summary_and_mcp_pages_use_shared_model_without_writing(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QListWidget, QPlainTextEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server
        from engraving.toolpath_panel import MENU_TITLE
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        try:
            c = w.commands
            _, first, second = self.create_two(c)
            guard = c.guard()
            next(a for a in w.actions() if a.text() == MENU_TITLE).trigger()
            dlg = w._operation_form
            chosen = dlg.findChild(QListWidget, "toolpathOperationChoices")
            for i in range(chosen.count()):
                chosen.item(i).setCheckState(Qt.CheckState.Checked)
            dlg.findChild(QPushButton, "toolpathReview").click()
            summary = dlg.findChild(QPlainTextEdit, "toolpathSummary").toPlainText()
            self.assertIn("运动长度", summary)
            self.assertIn("2 道工序", summary)
            self.assertLess(summary.index(first), summary.index(second))

            def request(ws, name, params):
                return {"ok": True, "result": c.call_local(name, params, ws)}

            async def run():
                with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                    server = make_server(self.root)
                    inputs = dict(operation_ids=[first, second], **guard)
                    rs = (await server.call_tool("inspect_toolpath_model", inputs)).structured_content["result"]
                    self.assertGreater(rs["operations"][0]["length_mm"], 0)
                    self.assertEqual(rs["operation_count"], 2)
                    rs2 = await server.call_tool("read_toolpath_model_steps", inputs | dict(
                        operation_id=first, model_hash=rs["model_hash"], offset=1, limit=1))
                    self.assertEqual(rs2.structured_content["result"]["steps"][0]["sweep_deg"], -180)

            asyncio.run(run())
            self.assertEqual(c.guard(), guard)
            self.assertEqual(list(self.root.iterdir()), [])
        finally:
            w.hide()
            w.deleteLater()
            app.processEvents()
