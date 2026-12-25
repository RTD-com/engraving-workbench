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

    def test_work_origin_rounding_cannot_merge_targets_or_hide_projection_overhang(self):
        c = self.c
        distant = 10**16
        far_spec = {**SPEC, "work_origin_mm": [-distant, 0],
                    "stock_bounds_mm": [distant - 10, 0, distant + 80, 40]}
        wider = c.create_circle((20, 15), 2.5, **c.guard())["entity_id"]
        small = c.create_circle((20, 15), 0.4, **c.guard())["entity_id"]
        shifted = c.create_circle((20.5, 15), 2, **c.guard())["entity_id"]

        # These distinct drawing centers round to one work center, even though each error is below EPSILON.
        nearby = [c.create_circle((x, 15), 2, **c.guard())["entity_id"] for x in (20 - 7e-9, 20 + 7e-9)]
        origin = 2**27
        close_spec = {**SPEC, "work_origin_mm": [-origin, 0],
                      "stock_bounds_mm": [origin - 10, 0, origin + 80, 40]}
        # The radius protrudes 0.5 mm past the left wall although the rounded bounds touch it.
        tight_stock = {**far_spec, "tool_diameter_mm": 5,
                       "stock_bounds_mm": [distant + 18, 0, distant + 80, 40]}
        before = c.get_document()
        cases = (
            ("merged work centers", nearby, close_spec, "DEGENERATE_GEOMETRY"),
            ("shifted drawing center", [shifted], far_spec, "DEGENERATE_GEOMETRY"),
            ("rounded stock overhang", [wider], tight_stock, "OUT_OF_BOUNDS"),
            ("collapsed work projection", [small], {**far_spec, "tool_diameter_mm": 0.8}, "DEGENERATE_GEOMETRY"),
            ("distorted work projection", [wider], {**far_spec, "tool_diameter_mm": 5}, "DEGENERATE_GEOMETRY"),
        )
        for case, ids, spec, code in cases:
            with self.subTest(case=case):
                with self.assertRaises(WorkbenchError) as error:
                    c.cam_preview(ids, spec, **c.guard())
                self.assertEqual(error.exception.code, code)
                self.assertEqual(c.get_document(), before)

    def test_saved_drill_preview_labels_the_green_circles_as_projections(self):
        from PySide6.QtWidgets import QApplication
        from engraving.desktop import WorkbenchWindow

        c = self.c
        preview = c.cam_preview(self.ids, SPEC, **c.guard())
        saved = c.cam_commit(self.ids, SPEC, **c.guard(),
                             plan_hash=preview["plan_hash"], request_id="drill-legend")
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "drill.cad.json"
            c.save_project_as(project, **c.guard())
            window = WorkbenchWindow(root)
            try:
                window.commands.open_project(project, **window.commands.guard())
                window.show()
                def choose(_parent, _title, _prompt, items, *, editable):
                    self.assertFalse(editable)
                    self.assertEqual(items, [f"1. {saved['operation_id'][:8]} · 已启用"])
                    return items[0], True

                with patch("engraving.desktop.QInputDialog.getItem", side_effect=choose):
                    window.open_saved_cam_preview()
                self.assertEqual(len(window.canvas._cam_paths), 2)
                self.assertIn("钻孔投影", window._cam_status.text())
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()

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
