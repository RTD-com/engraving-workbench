"""Offline fixed-diameter drilling preview contract."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError

SPEC = dict(mode="drill_points", tool_diameter_mm=4, depth_mm=2.5,
            max_stepdown_mm=1, safety_z_mm=6, stock_bounds_mm=[0, 0, 60, 40],
            work_origin_mm=[10, 5])


class DrillTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.ids = [self.c.create_circle(p, 2, **self.c.guard())["entity_id"]
                    for p in ((45, 25), (20, 15))]

    def test_layers_footprints_and_reopen(self):
        c = self.c
        guard = c.guard()
        plan = c.cam_preview(self.ids, SPEC, **guard)
        self.assertEqual(plan["verification"], "analytic_2d_drill_footprint_bounds")
        self.assertEqual(plan["levels"], c.cam_preview(self.ids[::-1], SPEC, **guard)["levels"])
        self.assertEqual([level["z_mm"] for level in plan["levels"]], [-1, -2, -2.5])
        for level in plan["levels"]:
            for path, xy in zip(level["paths"], ([10, 10], [35, 20]), strict=True):
                self.assertEqual(path["drill_xy_mm"], xy)
                self.assertNotIn("centerline", path)
                self.assertEqual(path["footprint"]["type"], "CIRCLE")
                cut, retract = path["motions"][-2:]
                self.assertEqual(cut, {"kind": "drill", "from_mm": [*xy, 6],
                                       "to_mm": [*xy, level["z_mm"]]})
                self.assertEqual(retract, {"kind": "retract", "from_mm": cut["to_mm"], "to_mm": cut["from_mm"]})
                for travel in path["motions"][:-2]:
                    self.assertEqual(travel["kind"], "travel")
                    self.assertEqual((travel["from_mm"][2], travel["to_mm"][2]), (6, 6))
        saved = c.cam_commit(self.ids, SPEC, **guard, plan_hash=plan["plan_hash"], request_id="drill")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "hole.cad.json"
            c.save_project_as(p, **c.guard())
            q = Path(tmp) / "spec.json"
            q.write_text(json.dumps(SPEC), encoding="utf-8")
            output = subprocess.check_output([sys.executable, "-m", "engraving.cam_cli",
                                              "--workspace", tmp, "--drawing", p.name,
                                              "--settings", q.name, "--all-entities"], timeout=30)
            self.assertEqual(json.loads(output)["levels"], plan["levels"])
            reopened = Commands()
            reopened.open_project(p, **reopened.guard())
            get = lambda: reopened.cam_get(reopened.document.id, saved["operation_id"])
            self.assertEqual(get()["preview"]["levels"], plan["levels"])
            reopened.move_entities([self.ids[0]], (1, 0), **reopened.guard())
            self.assertTrue(get()["stale"])

    def test_invalid_targets_are_read_only(self):
        c = self.c
        line = c.create_line((0, 0), (10, 10), **c.guard())["entity_id"]
        duplicate = c.create_circle((45, 25), 2, **c.guard())["entity_id"]
        wrong = c.create_circle((25, 25), 3, **c.guard())["entity_id"]
        edge = c.create_circle((11, 15), 2, **c.guard())["entity_id"]
        snapshot = c.get_document()
        for ids, code in (([line], "DRILL_CIRCLE_REQUIRED"),
                          ([self.ids[0], duplicate], "DRILL_DUPLICATE_CENTER"),
                          ([wrong], "DRILL_DIAMETER_MISMATCH"), ([edge], "OUT_OF_BOUNDS")):
            with self.subTest(code=code):
                with self.assertRaises(WorkbenchError) as exc:
                    c.cam_preview(ids, SPEC, **c.guard())
                self.assertEqual(exc.exception.code, code)
                self.assertEqual(c.get_document(), snapshot)

    def test_desktop_and_mcp_use_same_payload(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window = WorkbenchWindow(root)
            try:
                window.show()
                c = window.commands
                ids = [c.create_circle(p, 2, **c.guard())["entity_id"] for p in ((10, 10), (20, 20))]
                c.select_entities(ids)
                window.open_cam_preview()
                app.processEvents()
                dock = window._cam_dock
                mode, i = next((w, i) for w in dock.findChildren(QComboBox) for i in range(w.count())
                               if w.itemText(i).startswith("钻孔："))
                mode.setCurrentIndex(i)
                diameter = next(w for w in dock.findChildren(QLineEdit) if "刀径" in w.accessibleName())
                diameter.setText("4")
                click = next(w for w in dock.findChildren(QPushButton) if w.text() == "计算预览")
                with patch.object(c, "cam_preview", wraps=c.cam_preview) as spy:
                    click.click()
                args, kwargs = spy.call_args
                expected = c.cam_preview(*args, **kwargs)
                self.assertEqual(len(window.canvas._cam_paths), 2)
                self.assertEqual(len(window.canvas._cam_travel), 1)

                async def run():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, payload:
                               {"ok": True, "result": c.call_local(name, payload, ws)}):
                        result = await make_server(root).call_tool("cam_preview", {
                            "entity_ids": args[0], "spec": args[1], **kwargs})
                        self.assertEqual(result.structured_content["result"]["levels"], expected["levels"])
                asyncio.run(run())
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
