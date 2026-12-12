"""Explicit winding belongs to a compensated preview, not to drawing edits."""
import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
from math import copysign, pi, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ezdxf.math import bulge_to_arc

from engraving import cam
from engraving.cam_cli import main
from engraving.commands import Commands
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Arc, geometry_from_dict

SPEC = dict(mode="closed_profile", tool_diameter_mm=4, depth_mm=2.5, max_stepdown_mm=1,
            safety_z_mm=5, stock_bounds_mm=[-5, -5, 85, 45], work_origin_mm=[10, -5])


def shape(c):
    outer = c.create_rounded_rectangle([10, -5], 80, 40, 6, **c.guard())["entity_id"]
    hole = c.create_circle([30, 15], 5, **c.guard())["entity_id"]
    return [outer, hole]


def area_and_arcs(row):
    """Integrate DXF chords and signed circular sectors independently of engraving."""
    vertices = row["vertices"]
    pairs = zip(vertices, vertices[1:] + vertices[:1])
    area, arcs = 0.0, []
    for (x, y, bulge), (u, v, _) in pairs:
        area += (x * v - y * u) / 2
        if bulge:
            _, first, last, radius = bulge_to_arc((x, y), (u, v), bulge)
            sweep = copysign((last - first) % (2 * pi), bulge)
            area += radius ** 2 * (sweep - sin(sweep)) / 2
            arcs.append((radius, sweep))
    return area, arcs


class CamDirectionTests(unittest.TestCase):
    def test_winding_and_true_arcs_change_without_changing_compensation(self):
        c = Commands()
        ids = shape(c)
        guard = c.guard()
        before = c.get_document()
        legacy = c.cam_preview(ids, SPEC, **guard)
        preserve = c.cam_preview(ids, SPEC | {"direction": "preserve"}, **guard)
        self.assertEqual(legacy, preserve)
        self.assertEqual(legacy["levels"][0]["paths"][0]["centerline"]["type"], "CIRCLE")
        right = c.cam_preview(ids, SPEC | {"direction": "clockwise"}, **guard)
        left = c.cam_preview(ids, SPEC | {"direction": "counterclockwise"}, **guard)
        self.assertEqual(right, c.cam_preview(ids, SPEC | {"direction": "clockwise"}, **guard))
        self.assertNotEqual(right["plan_hash"], left["plan_hash"])
        self.assertEqual(right["scope"], "offline_preview_only")
        self.assertEqual([l["z_mm"] for l in right["levels"]], [-1, -2, -2.5])
        for base, cw, ccw in zip(legacy["levels"], right["levels"], left["levels"], strict=True):
            self.assertEqual(base["z_mm"], cw["z_mm"])
            self.assertEqual(cw["z_mm"], ccw["z_mm"])
            for level in (base, cw, ccw):
                self.assertEqual([(p["entity_id"], p["side"]) for p in level["paths"]],
                                 [(ids[1], "inside"), (ids[0], "outside")])
            for index, (original, reverse, forward) in enumerate(zip(base["paths"], cw["paths"], ccw["paths"], strict=True)):
                for path in (reverse, forward):
                    self.assertTrue(path["centerline"]["closed"])
                    for key, expected in original["bounds_mm"].items():
                        self.assertAlmostEqual(path["bounds_mm"][key], expected)
                    # Same entry/exit points, Z depths and transfers.
                    self.assertEqual(path["motions"], original["motions"])
                actual, right_arcs = area_and_arcs(reverse["centerline"])
                expected, left_arcs = area_and_arcs(forward["centerline"])
                radius, count, sweep = (3, 2, pi) if index == 0 else (8, 4, pi / 2)
                ideal_area = pi * 3**2 if index == 0 else 84 * 44 - (4 - pi) * 8**2
                self.assertAlmostEqual(actual, -ideal_area)
                self.assertAlmostEqual(expected, ideal_area)
                for arcs, sign in ((right_arcs, -1), (left_arcs, 1)):
                    self.assertEqual(len(arcs), count)
                    for r, a in arcs:
                        self.assertAlmostEqual(r, radius)
                        self.assertAlmostEqual(a, sign * sweep)
        self.assertEqual(c.get_document(), before)
        self.assertFalse(c.document.drawing.cam_operations)

    def test_uncompensated_clockwise_source_and_full_arc_keep_start(self):
        c = Commands()
        key = c.create_polyline([[3, 10], [3, 20], [13, 10]], True, **c.guard())["entity_id"]
        spec = SPEC | {"compensation": "none", "work_origin_mm": [0, 0]}
        original = c.cam_preview([key], spec, **c.guard())["levels"][0]["paths"][0]
        self.assertLess(area_and_arcs(original["centerline"])[0], 0)
        for direction, signed_area in (("clockwise", -50), ("counterclockwise", 50)):
            path = c.cam_preview([key], spec | {"direction": direction}, **c.guard())["levels"][0]["paths"][0]
            self.assertEqual(path["centerline"]["vertices"][0][:2], [3, 10])
            self.assertEqual(area_and_arcs(path["centerline"]), (signed_area, []))
        # A full-turn ARC is geometrically a circle, including in legacy CAM.
        arc = Entity("full", Arc((20, 20), 5, 35, 395), "0", None)
        path = cam.preview([arc], spec | {"direction": "clockwise"})["levels"][0]["paths"][0]
        self.assertEqual(path["centerline"]["vertices"], [[25, 20, -1], [15, 20, -1]])
        self.assertAlmostEqual(area_and_arcs(path["centerline"])[0], -pi * 25)

    def test_invalid_direction_and_open_contour_refuse_without_writes(self):
        c = Commands()
        outer, hole = shape(c)
        line = c.create_line((10, -4), (20, 12), **c.guard())["entity_id"]
        before = c.get_document()
        for ids, settings, code in (
            ([outer], SPEC | {"direction": "climb"}, "INVALID_DIRECTION"),
            ([outer], SPEC | {"direction": None}, "INVALID_DIRECTION"),
            ([line], SPEC | {"mode": "on_line", "direction": "clockwise"}, "INVALID_DIRECTION"),
            ([line], SPEC | {"mode": "on_line", "direction": "preserve"}, "INVALID_DIRECTION"),
            ([hole], SPEC | {"mode": "drill_points", "direction": "clockwise"}, "INVALID_DIRECTION"),
            ([hole], SPEC | {"mode": "round_pocket", "stepover_mm": 2, "direction": "counterclockwise"}, "INVALID_DIRECTION"),
            ([line], SPEC | {"direction": "clockwise"}, "OPEN_CONTOUR"),
        ):
            with self.subTest(code=code, settings=settings), self.assertRaises(WorkbenchError) as error:
                c.cam_preview(ids, settings, **c.guard())
            self.assertEqual(error.exception.code, code)
            self.assertEqual(c.get_document(), before)

    def test_persisted_settings_cli_and_request_replay(self):
        c = Commands()
        ids = shape(c)
        old_guard = c.guard()
        old = c.cam_preview(ids, SPEC, **old_guard)
        legacy = c.cam_commit(ids, SPEC, **old_guard, plan_hash=old["plan_hash"], request_id="legacy")
        self.assertTrue(c.cam_commit(ids, SPEC | {"direction": "preserve"}, **old_guard,
                                     plan_hash=old["plan_hash"], request_id="legacy")["replayed"])
        spec = SPEC | {"direction": "clockwise"}
        guard = c.guard()
        wanted = c.cam_preview(ids, spec, **guard)
        actual = c.cam_commit(ids, spec, **guard, plan_hash=wanted["plan_hash"], request_id="cw")
        with self.assertRaises(WorkbenchError) as error:
            c.cam_commit(ids, spec | {"direction": "counterclockwise"}, **guard,
                         plan_hash=wanted["plan_hash"], request_id="cw")
        self.assertEqual(error.exception.code, "REQUEST_CONFLICT")
        with TemporaryDirectory() as temp:
            project, settings = Path(temp, "part.cad.json"), Path(temp, "params.json")
            c.save_project_as(project, **c.guard())
            before = project.read_bytes()
            operations = json.loads(before)["cam_operations"]
            self.assertNotIn("direction", operations[0]["parameters"])
            self.assertEqual(operations[1]["parameters"]["direction"], "clockwise")
            c.open_project(project, **c.guard())
            saved = c.cam_get(c.document.id, actual["operation_id"])["preview"]
            self.assertEqual(saved["levels"], wanted["levels"])
            self.assertEqual(c.cam_get(c.document.id, legacy["operation_id"])["preview"]["levels"], old["levels"])
            settings.write_text(json.dumps(spec), encoding="utf-8")
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--workspace", temp, "--drawing", project.name,
                                       "--settings", settings.name, "--all-entities"]), 0)
            self.assertEqual(json.loads(output.getvalue())["levels"], wanted["levels"])
            self.assertEqual(project.read_bytes(), before)

    def test_desktop_and_typed_mcp_share_direction_and_invalidate_on_change(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp:
            window = WorkbenchWindow(Path(temp))
            try:
                c = window.commands
                ids = shape(c)
                c.select_entities(ids)
                before = c.get_document()

                async def read_mcp():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                               {"ok": True, "result": c.call_local(tool, args, ws)}):
                        spec = SPEC | {"work_origin_mm": [0, 0], "stock_bounds_mm": [5, -10, 95, 40],
                                       "direction": "clockwise"}
                        reply = await make_server(window.workspace).call_tool(
                            "cam_preview", {"entity_ids": ids, "spec": spec, **c.guard()})
                        return reply.structured_content["result"]

                expected = asyncio.run(read_mcp())
                window.open_cam_preview()
                dock = window._cam_dock
                combos = dock.findChildren(QComboBox)
                direction = next(w for w in combos if w.accessibleName() == "闭环刀路走向")
                mode = next(w for w in combos if w.accessibleName() == "刀路方式")
                buttons = {button.text(): button for button in dock.findChildren(QPushButton)}
                preview, commit = buttons["计算预览"], buttons["保存工序"]
                direction.setCurrentIndex(direction.findData("clockwise"))
                with patch.object(window.canvas, "set_cam_preview", wraps=window.canvas.set_cam_preview) as rendered:
                    preview.click()
                    paths = expected["levels"][0]["paths"]
                    self.assertEqual(rendered.call_args.args[0], [
                        geometry_from_dict(p["centerline"]["type"], p["centerline"]) for p in paths])
                    self.assertIn("顺时针", window._cam_status.text())
                    self.assertTrue(commit.isEnabled())
                    self.assertEqual(c.get_document(), before)
                    direction.setCurrentIndex(direction.findData("counterclockwise"))
                    self.assertFalse(commit.isEnabled())
                    self.assertEqual(rendered.call_args.args, ())
                mode.setCurrentIndex(mode.findText("线上：单线 / 曲线"))
                self.assertFalse(direction.isEnabled())
                preview.click()
                self.assertTrue(commit.isEnabled(), window._cam_status.text())
                self.assertEqual(c.get_document(), before)
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
