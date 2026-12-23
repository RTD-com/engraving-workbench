"""Two authored millimetre R12 drawings and the real join-to-S17 workbench flow."""

import json
import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLabel, QListWidget, QPushButton

from engraving import cam
from engraving.desktop import WorkbenchWindow
from s11_support import ContourMcpMixin

_PREVIEW = "preview_contour_repair"
_CONFIRM = "confirm_contour_repair"


class S11JoinRoleHandoffTests(ContourMcpMixin, unittest.TestCase):

    def state(self):
        d = self.c.document
        return (self.c.guard(), d.drawing, d.selection, d.selection_epoch, tuple(d._history), d._index,
                {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def import_source(self, far):
        x, y = (502311.125, -435620.375) if far else (7., -5.)
        sign = -1 if far else 1
        r12 = ezdxf.new("R12")
        msp = r12.modelspace()
        r12.layers.new("笔画")
        r12.layers.new("定位")
        a, b, c = [(x+sign*u, y+3.) for u in (2., 8., 14.)]
        msp.add_line(b if far else a, a if far else b, dxfattribs={"layer": "笔画"})
        msp.add_polyline2d([(*b, -1.*sign), (*c, 0.)], format="xyb", dxfattribs={"layer": "笔画"})
        msp.add_line((x+30, y+7), (x+36, y+8), dxfattribs={"layer": "定位"})
        source = self.workspace / f"两段原笔画-{far}.dxf"
        r12.saveas(source)
        preflight = self.tool("preflight_dxf", {"path": source.name})
        self.assertEqual(preflight["units"]["error"]["code"], "UNIT_REQUIRED")
        out = self.tool("import_dxf", {"path": source.name, "source_unit": "mm", **self.c.guard()})
        self.assertEqual(out["entity_count"], 3)
        line, arc, reference = [e.id for e in self.c.document.drawing.entities]
        self.assertEqual(self.tool("list_contour_roles", self.c.guard())["roles"], [])
        self.assign({arc: "ignore", reference: "outline"})
        snapshot = self.save_open(f"原件声明-{far}.cad.json")
        self.assertEqual(snapshot["schema_version"], 7)
        inspection = self.tool("inspect_contours", {"entity_ids": [line, arc], "document_id": self.c.document.id,
                                                    "tolerance_mm": 0.})
        self.assertEqual(inspection["issue_counts"], {"coincident_endpoint": 1})
        self.assertEqual(inspection["issues"][0]["points_mm"], [list(b)])
        settings = dict(mode="on_line", work_origin_mm=[x, y], stock_bounds_mm=[-30., -4., 28., 20.],
                        tool_diameter_mm=2., depth_mm=2., max_stepdown_mm=1.5, safety_z_mm=5.)
        return line, arc, reference, sign, settings

    def assign(self, rows):
        return self.tool("set_contour_roles", {"assignments": [{"entity_id": key, "role": role}
                                                                for key, role in rows.items()], **self.c.guard()})

    def save_open(self, name):
        self.tool("save_project_as", {"path": name, **self.c.guard()})
        self.tool("open_project", {"path": name, **self.c.guard()})
        return json.loads((self.workspace / name).read_bytes())

    def assert_role_conflict(self, name, args):
        before = self.state()
        failure = self.tool(name, args, error=True)
        self.assertEqual(failure["code"], "ROLE_CONFLICT", failure)
        self.assertIn("未分配", failure["message"])
        self.assertNotIn("preview", failure)
        self.assertNotIn("confirmation_token", failure)
        self.assertEqual(self.state(), before)

    def _check_join(self, *, toolpath):
        for far in (False, True):
            with self.subTest(far=far):
                if far:
                    self.setUp()
                a, b, ref, sign, machining = self.import_source(far)
                for keys in ([a, b], [b, a]):
                    spec = {"operation": "join", "entity_ids": keys, "tolerance_mm": 0., "allow_close": False}
                    call = {"entity_ids": keys, "tolerance_mm": 0., **self.c.guard()}
                    with patch("engraving.commands.contours.join_paths", side_effect=AssertionError("conflicting role reached join")):
                        self.assert_role_conflict(_PREVIEW, {"spec": spec, **self.c.guard()})
                        self.assert_role_conflict("join_contours", call | {"preview": True})
                        self.assert_role_conflict("join_contours", call | {"preview": False})

                # Conflicting explicit roles also reject the direct join.
                self.assign({a: "on_line"})
                self.assert_role_conflict("join_contours", {"entity_ids": [a, b], **self.c.guard()})
                self.assign({b: "on_line"})
                spec = {"operation": "join", "entity_ids": [a, b], "tolerance_mm": 0., "allow_close": False}
                self.c.select_entities([a, b])
                before = self.state()
                trial = self.tool(_PREVIEW, {"spec": spec, **self.c.guard()})
                self.assertEqual(self.state(), before)
                self.assertFalse(trial["preview"][0]["closed"])
                args = {"spec": spec, "confirmation_token": trial["confirmation_token"], **self.c.guard()}
                done = self.tool(_CONFIRM, args)
                self.assertEqual((done["entity_ids"], done["removed_entity_ids"]), ([a], [b]))
                self.assertEqual(self.c.document.drawing.contour_roles, ((a, "on_line"), (ref, "outline")))
                final = self.c.document.drawing
                self.tool("undo", self.c.guard())
                self.assertEqual(self.state()[1], before[1])
                again = self.tool(_CONFIRM, args | self.c.guard(), error=True)
                self.assertEqual(again["code"], "PREVIEW_MISMATCH")
                self.tool("redo", self.c.guard())
                self.assertEqual(self.c.document.drawing, final)
                self.save_open(f"统一后拼接-{far}.cad.json")
                self.assertEqual(self.c.document.drawing, final)
                if not toolpath:
                    continue
                from test_s13_machining_setup import declare
                path_input = {"entity_ids": [a], "spec": machining, "intent": "trace",
                              "setup": declare(cam.parameters(machining), "joined-trace"), **self.c.guard()}
                result = self.tool("preview_design_toolpath", path_input | {"limit": 100})
                self.assertEqual(result["entity_ids"], [a])
                self.assertEqual(result["source"]["entity_ids"], [a])
                cuts = [row for row in result["steps"] if row["motion"] == "cut"]
                self.assertEqual([row["type"] for row in cuts], ["line", "arc"] * 2)
                for arc, z in zip(cuts[1::2], (-1.5, -2.), strict=True):
                    self.assertEqual((arc["sweep_deg"], arc["radius_mm"]), (-180.*sign, 3.))
                    for key, px in (("start_mm", 8), ("center_mm", 11), ("end_mm", 14)):
                        self.assertAlmostEqual(arc[key][0], px*sign)
                        self.assertAlmostEqual(arc[key][1], 3.)
                        self.assertEqual(arc[key][2], z)
                self.assertEqual(self.c.document.drawing.contour_roles, ((a, "on_line"), (ref, "outline")))

    def test_reopened_r12_refuses_missing_role_in_either_order_then_joins(self):
        self._check_join(toolpath=False)

    def test_join_feeds_signed_arc_to_s17(self):
        if not hasattr(self.c, "preview_design_toolpath"):
            self.skipTest("Requires S17 design toolpath")
        self._check_join(toolpath=True)

    def test_offscreen_reopened_join_shares_blocker_and_does_not_offer_confirmation(self):
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.workspace)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        self.c = window.commands
        window.show()
        a, b, ref, _, _ = self.import_source(False)
        self.c.select_entities([a, b])

        def command(name):
            next(item for item in window.actions() if item.text() == name).trigger()
            app.processEvents()
            return window._operation_form

        dialog = command("断口检查")
        self.assertEqual(dialog.findChild(QListWidget, "contourIssues").count(), 1)
        dialog.reject()
        dialog = command("拼接")
        preview = dialog.findChild(QPushButton, "commandPreview")
        confirm = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        before = self.state()
        preview.click()
        self.assertIn("加工角色不一致", dialog.findChild(QLabel, "error").text())
        self.assertFalse(confirm.isEnabled())
        self.assertFalse(window.canvas._preview)
        self.assertEqual(self.state(), before)
        dialog.reject()

        # Deliberately remove the only assigned role in the selection.
        self.assign({b: None})
        dialog = command("拼接")
        confirm = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        dialog.findChild(QPushButton, "commandPreview").click()
        self.assertTrue(confirm.isEnabled())
        self.assertTrue(window.canvas._preview)
        confirm.click()
        self.assertEqual(self.c.document.drawing.contour_roles, ((ref, "outline"),))
        self.assertEqual([item.id for item in self.c.document.drawing.entities], [a, ref])
        self.assertFalse(self.c.document.drawing.cam_operations)
