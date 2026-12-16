"""Select an existing compensated start node without changing the toolpath."""
import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.cam_cli import main
from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_cam_direction import SPEC, shape


def directed_edges(path):
    nodes = path["centerline"]["vertices"]
    return {tuple(a) + tuple(b[:2]) for a, b in zip(nodes, nodes[1:] + nodes[:1])}


def approach(path):
    return next(m for m in path["motions"] if m["kind"] == "approach")


class CamStartHintTests(unittest.TestCase):
    def test_compensated_paths_rotate_without_changing_arcs_or_order(self):
        c = Commands()
        outer, hole = ids = shape(c)
        before = c.get_document()
        for direction in ("clockwise", "counterclockwise"):
            with self.subTest(direction=direction):
                spec = SPEC | {"direction": direction}
                baseline = c.cam_preview(ids, spec, **c.guard())
                result = c.cam_preview(ids, spec | {"start_near_mm": [0, 8]}, **c.guard())
                self.assertNotEqual(result["plan_hash"], baseline["plan_hash"])
                self.assertEqual(result["scope"], "offline_preview_only")
                self.assertEqual([row["z_mm"] for row in result["levels"]], [-1, -2, -2.5])
                last = None
                for new, old in zip(result["levels"], baseline["levels"], strict=True):
                    self.assertEqual([p["entity_id"] for p in new["paths"]], [hole, outer])
                    self.assertEqual([p["side"] for p in new["paths"]], ["inside", "outside"])
                    for path, previous, xy in zip(new["paths"], old["paths"], ([17, 20], [-2, 6]), strict=True):
                        self.assertEqual(approach(path)["from_mm"], [*xy, 5])
                        self.assertEqual(approach(path)["to_mm"], [*xy, new["z_mm"]])
                        self.assertEqual(path["motions"][-1]["from_mm"], [*xy, new["z_mm"]])
                        self.assertEqual(path["motions"][-1]["to_mm"], [*xy, 5])
                        self.assertEqual(path["centerline"]["vertices"][0][:2], xy)
                        self.assertEqual(directed_edges(path), directed_edges(previous))
                        self.assertEqual(path["bounds_mm"], previous["bounds_mm"])
                        transfers = [m for m in path["motions"] if m["kind"] == "travel"]
                        expect = [{"kind": "travel", "from_mm": [*last, 5], "to_mm": [*xy, 5]}] if last else []
                        self.assertEqual(transfers, expect)
                        last = xy
        self.assertEqual(c.get_document(), before)

    def test_ties_use_x_then_y_and_large_references_remain_deterministic(self):
        c = Commands()
        key = c.create_polyline([[20, 20], [10, 20], [10, 10], [20, 10]], True, **c.guard())["entity_id"]
        spec = SPEC | {"compensation": "none", "work_origin_mm": [0, 0]}
        before = c.cam_preview([key], spec, **c.guard())
        self.assertNotIn("start_near_mm", before["parameters"])
        for direction in ("clockwise", "counterclockwise"):
            for hint, expected in (([15, 15], [10, 10]), ([1e308, 1e308], [20, 20])):
                r = c.cam_preview([key], spec | {"direction": direction, "start_near_mm": hint}, **c.guard())
                self.assertEqual(approach(r["levels"][0]["paths"][0])["from_mm"][:2], expected)

    def test_circle_uses_existing_halfarc_nodes_without_explicit_direction(self):
        c = Commands()
        _, hole = shape(c)
        before = c.cam_preview([hole], SPEC, **c.guard())
        self.assertEqual(before["levels"][0]["paths"][0]["centerline"]["type"], "CIRCLE")
        self.assertEqual(approach(before["levels"][0]["paths"][0])["from_mm"], [27, 20, 5])
        for hint, start in (([10, 20], 13), ([40, 20], 27), ([20, 20], 13)):
            r = c.cam_preview([hole], SPEC | {"start_near_mm": hint}, **c.guard())
            row = r["levels"][0]["paths"][0]
            self.assertEqual(row["centerline"]["vertices"],
                             [[start, 20, 1], [40-start, 20, 1]])
            self.assertEqual(approach(row)["from_mm"], [start, 20, 5])

    def test_unsupported_modes_invalid_coordinates_and_open_geometry_refuse(self):
        c = Commands()
        outer, hole = shape(c)
        line = c.create_line((10, -5), (12, 5), **c.guard())["entity_id"]
        before = c.get_document()
        for hint in (None, [1], [1, 2, 3], ["1", 2], [True, 2], [float("inf"), 3]):
            with self.subTest(hint=hint), self.assertRaises(WorkbenchError) as exc:
                c.cam_preview([outer], SPEC | {"start_near_mm": hint}, **c.guard())
            self.assertEqual(exc.exception.code, "INVALID_START_HINT")
        for key, mode, extra in ((line, "on_line", {}), (hole, "drill_points", {}),
                                 (hole, "round_pocket", {"stepover_mm": 2})):
            with self.subTest(mode=mode), self.assertRaises(WorkbenchError) as exc:
                c.cam_preview([key], SPEC | extra | {"mode": mode, "start_near_mm": [0, 0]}, **c.guard())
            self.assertEqual(exc.exception.code, "INVALID_START_HINT")
        with self.assertRaises(WorkbenchError) as exc:
            c.cam_preview([line], SPEC | {"start_near_mm": [0, 0]}, **c.guard())
        self.assertEqual(exc.exception.code, "OPEN_CONTOUR")
        self.assertEqual(c.get_document(), before)

    def test_cli_save_reopen_and_replay_keep_the_explicit_hint(self):
        c = Commands()
        ids = shape(c)
        spec = SPEC | {"direction": "clockwise", "start_near_mm": [0, 8]}
        guard = c.guard()
        wanted = c.cam_preview(ids, spec, **guard)
        args = dict(**guard, plan_hash=wanted["plan_hash"], request_id="start-test")
        saved = c.cam_commit(ids, spec, **args)
        self.assertTrue(c.cam_commit(ids, spec, **args)["replayed"])
        with self.assertRaises(WorkbenchError) as exc:
            c.cam_commit(ids, spec | {"start_near_mm": [82, 40]}, **args)
        self.assertEqual(exc.exception.code, "REQUEST_CONFLICT")
        with TemporaryDirectory() as tmp:
            project = Path(tmp, "part.cad.json")
            params = Path(tmp, "params.json")
            c.save_project_as(project, **c.guard())
            before = project.read_bytes()
            c.open_project(project, **c.guard())
            row = c.cam_get(c.document.id, saved["operation_id"])
            self.assertEqual(row["parameters"]["start_near_mm"], [0, 8])
            self.assertEqual(row["preview"]["levels"], wanted["levels"])
            params.write_text(json.dumps(spec), encoding="utf-8")
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--workspace", tmp, "--drawing", project.name,
                                       "--settings", params.name, "--all-entities"]), 0)
            self.assertEqual(json.loads(output.getvalue())["levels"], wanted["levels"])
            self.assertEqual(project.read_bytes(), before)

    def test_desktop_and_mcp_share_work_origin_and_invalidate_on_edit(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            window = WorkbenchWindow(Path(tmp))
            try:
                c = window.commands
                ids = shape(c)
                c.select_entities(ids)
                before = c.get_document()
                spec = SPEC | {"start_near_mm": [0, 8], "direction": "clockwise"}

                async def read_mcp():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                               {"ok": True, "result": c.call_local(tool, args, ws)}):
                        reply = await make_server(window.workspace).call_tool(
                            "cam_preview", {"entity_ids": ids, "spec": spec, **c.guard()})
                        return reply.structured_content["result"]

                want = asyncio.run(read_mcp())
                window.open_cam_preview()
                dock = window._cam_dock
                fields = {f.accessibleName(): f for f in dock.findChildren(QLineEdit)}
                hint = fields["闭环起点参考 X,Y (mm)"]
                fields["工件原点 X,Y (mm)"].setText("10, -5")
                fields["毛坯左,下,右,上 (mm)"].setText("-5, -5, 85, 45")
                direction = next(w for w in dock.findChildren(QComboBox) if w.accessibleName() == "闭环刀路走向")
                direction.setCurrentIndex(direction.findData("clockwise"))
                hint.setText("0，8")
                buttons = {b.text(): b for b in dock.findChildren(QPushButton)}
                preview, commit = buttons["计算预览"], buttons["保存工序"]
                with patch.object(window, "_render_cam_level", wraps=window._render_cam_level) as render:
                    preview.click()
                    self.assertEqual(render.call_args.args[0], want)
                    self.assertIn("首条起点 (17, 20) mm", window._cam_status.text())
                    self.assertTrue(commit.isEnabled())
                    hint.setText("bad")
                    self.assertFalse(commit.isEnabled())
                    self.assertEqual(window.canvas._cam_paths, ())
                    preview.click()
                    self.assertFalse(commit.isEnabled())
                self.assertEqual(c.get_document(), before)
                mode = next(w for w in dock.findChildren(QComboBox) if w.accessibleName() == "刀路方式")
                mode.setCurrentIndex(mode.findText("线上：单线 / 曲线"))
                self.assertFalse(hint.isEnabled())
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
