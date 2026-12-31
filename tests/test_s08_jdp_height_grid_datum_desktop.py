"""Real Qt commands on an already loaded native-grid datum, with strict MCP parity."""

import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QLineEdit, QPlainTextEdit, QPushButton

from engraving.height_grid import DESIGN_Z, SOURCE_Z
from engraving.height_grid_datum_panel import DIALOG_TITLE, MENU_TITLE
import test_s08_jdp_height_grid_datum as core
import test_s21_relief_desktop as desktop

_PREFIX = "heightGridDatum"


class JDPHeightGridDatumDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        desktop.S21ReliefDesktopTests.setUpClass()
        cls.app = desktop.S21ReliefDesktopTests.app

    setUp, action, dialog = (desktop.S21ReliefDesktopTests.setUp, desktop.S21ReliefDesktopTests.action,
                             desktop.S21ReliefDesktopTests.dialog)
    _base = core.JDPHeightGridDatumTests
    state, call, tool, source, import_grid, read_grid = (
        _base.state, _base.call, _base.tool, _base.source, _base.import_grid, _base.read_grid,
    )
    setup_for_native = staticmethod(_base.setup_for_native)
    token = staticmethod(_base.token)

    def click_action(self, name):
        self.action(name).trigger()
        self.app.processEvents()

    def normal_save_as_open(self, filename):
        path = self.root / filename
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.click_action("另存为")
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.click_action("打开工程")
        return path

    def open_form(self):
        self.click_action(MENU_TITLE)
        form = self.dialog(DIALOG_TITLE)
        self.assertEqual(form.objectName(), _PREFIX + "Dialog")
        for field, kind in (("Grid", QComboBox), ("Basis", QComboBox), ("Value", QLineEdit), ("Details", QPlainTextEdit),
                            ("Status", QLabel), *((f, QPushButton) for f in ("Preview", "Confirm", "Cancel", "Close"))):
            item = form.findChild(kind, _PREFIX + field)
            self.assertIsNotNone(item, field)
            setattr(self, "ui_" + field, item)
        self.form = form
        self.assertIsNone(self.ui_Grid.currentData())
        self.assertIsNone(self.ui_Basis.currentData())
        self.assertEqual(self.ui_Value.text(), "")
        self.assertFalse(self.ui_Preview.isEnabled() or self.ui_Confirm.isEnabled())
        return form

    @staticmethod
    def press(control):
        QTest.mouseClick(control, Qt.MouseButton.LeftButton)

    def grid(self, identifier):
        i = next(index for index in range(self.ui_Grid.count()) if self.ui_Grid.itemData(index)["id"] == identifier)
        self.ui_Grid.setCurrentIndex(i)

    def fill(self, identifier, value, *, basis="drawing_reviewed"):
        self.grid(identifier)
        self.ui_Value.setText(value)
        self.ui_Basis.setCurrentIndex(self.ui_Basis.findData(basis))

    def render_preview(self):
        original = self.c.preview_height_grid_design_datum
        reports = []

        def remember(*args, **kwargs):
            report = original(*args, **kwargs)
            reports.append(report)
            return report

        with patch.object(self.c, core._PREVIEW, side_effect=remember):
            self.press(self.ui_Preview)
        self.assertEqual(len(reports), 1)
        self.assertTrue(self.ui_Confirm.isEnabled(), self.ui_Status.text())
        return reports[0]

    def old_token_refused(self, report, code="HEIGHT_GRID_DATUM_PREVIEW_REQUIRED"):
        result = self.tool(core._CONFIRM, error=True, confirmed=True, **self.token(report))
        self.assertEqual(result["code"], code, result)

    def clear_result(self):
        self.assertEqual(self.ui_Details.toPlainText(), "")
        self.assertFalse(self.ui_Confirm.isEnabled() or self.ui_Cancel.isEnabled())

    def test_real_menu_declares_without_reimport_or_save_then_reopen_and_refine_only_target(self):
        source = self.source()
        identifier = self.import_grid(source, name="未声明的非正方浮雕")
        other = self.import_grid(source, name="另一张对照浮雕", z_datum_mm=3.75)
        entity = self.tool("create_line", start_mm=[0., .25], end_mm=[.5, 1.])["entity_id"]
        edit = {"grid_id": identifier, "region": [1, 0, 2, 1], "operation": "add", "amount_mm": .125}
        draft = self.tool("edit_height_grid", **edit)
        self.tool("edit_height_grid", **edit, preview=False, plan_hash=draft["plan_hash"])
        path = self.normal_save_as_open("重新打开待声明网格.cad.json")
        source.unlink()
        untouched_bytes = path.read_bytes()
        self.c.select_entities([entity])
        baseline = self.state()
        old_grid = self.c._height_grid(self.c.document, identifier)
        other_before = self.read_grid(other)
        setup = self.setup_for_native()
        self.assertEqual(old_grid.z_basis, SOURCE_Z)
        self.assertEqual(self.tool("preview_relief_finishing", error=True, grid_id=identifier, spec=setup)["code"],
                         "RELIEF_DESIGN_DATUM_REQUIRED")

        form = self.open_form()
        form.resize(575, 400)
        self.app.processEvents()
        self.assertLessEqual(form.height(), 425)
        self.grid(identifier)
        self.ui_Value.setText("-12.125")
        self.assertFalse(self.ui_Preview.isEnabled())
        self.ui_Basis.setCurrentIndex(self.ui_Basis.findData("drawing_reviewed"))
        self.assertFalse(self.ui_Confirm.isEnabled())
        self.assertTrue(self.ui_Preview.isEnabled())
        with patch.object(self.c, core._PREVIEW, wraps=getattr(self.c, core._PREVIEW)) as plan:
            QTest.keyClick(self.ui_Value, Qt.Key.Key_Return)
            plan.assert_not_called()
        self.assertIs(self.window._operation_form, form)
        via_mcp = self.tool(core._PREVIEW, grid_id=identifier, z_datum_mm=-12.125, basis="drawing_reviewed",
                            submit_to_desktop=True)
        via_qt = self.render_preview()
        unspecific = ("plan_hash", "preview_id")
        self.assertEqual({key: value for key, value in via_qt.items() if key not in unspecific},
                         {key: value for key, value in via_mcp.items() if key not in unspecific})
        self.assertNotEqual(via_mcp["preview_id"], via_qt["preview_id"])
        review = self.ui_Details.toPlainText()
        self.assertIn(identifier, review)
        self.assertIn("未声明 → -12.125 mm", review)
        self.assertIn("原采样高程", review)
        self.assertIn("-12.0, 19.0", review)
        self.assertIn("不变", review)
        self.assertIn("工件 Z=0", form.findChild(QLabel, _PREFIX + "Scope").text())
        self.assertEqual(self.state(), baseline)
        self.assertFalse(source.exists())
        self.assertTrue(self.ui_Confirm.isVisibleTo(form))

        confirm = self.ui_Confirm
        with patch.object(self.c, core._CONFIRM, wraps=getattr(self.c, core._CONFIRM)) as apply:
            self.press(confirm)
            confirm.clicked.emit()
            apply.assert_called_once_with(**self.token(via_qt), confirmed=True,
                                          document_id=via_qt["document_id"], expected_revision=via_qt["revision"])
        self.assertIn("内存", self.window.status.text())
        self.assertEqual(self.c.document.selection, (entity,))
        now = self.c._height_grid(self.c.document, identifier)
        self.assertEqual((now.z_basis, now.z_datum_mm, now.elevations, now.color_triplets),
                         (DESIGN_Z, -12.125, old_grid.elevations, old_grid.color_triplets))
        self.assertEqual((now.origin_xy_mm, now.pitch_xy_mm, now.id), (old_grid.origin_xy_mm, old_grid.pitch_xy_mm, identifier))
        self.assertEqual(path.read_bytes(), untouched_bytes)
        self.click_action("撤销")
        self.assertEqual(self.c._height_grid(self.c.document, identifier), old_grid)
        self.click_action("重做")
        self.assertEqual(self.c._height_grid(self.c.document, identifier), now)

        after_save = self.normal_save_as_open("已声明设计基准的工程.cad.json")
        after_bytes = after_save.read_bytes()
        self.assertEqual(json.loads(after_bytes)["schema_version"], 6)
        self.assertEqual(self.c._height_grid(self.c.document, identifier), now)
        first = self.tool("preview_relief_finishing", grid_id=identifier, spec=setup, limit=100)
        self.assertTrue(any(row["motion"] == "cut" and row["start_mm"][2] != row["end_mm"][2] for row in first["steps"]))
        self.assertEqual(first["parameters"]["frame"]["design_height_at_stock_top_mm"], 22.5)
        job = {"setup": setup, "connection": "virtual_safe_plane",
               "stages": [{"stage_id": "native-final", "kind": "finish", "enabled": True, "max_stepdown_mm": 40.}]}
        operation_ids = []
        for i, grid in enumerate((identifier, other)):
            planned = self.tool("preview_relief_process", grid_id=grid, spec=job, limit=1)
            operation_ids.append(self.tool("cam_commit_relief_process", grid_id=grid, spec=job, plan_hash=planned["plan_hash"],
                                           request_id=f"desk-datum-native-{i}")["operation_id"])
        self.open_form()
        self.fill(identifier, "0", basis="operator_confirmed")
        correction = self.render_preview()
        self.assertEqual(correction["dependent_relief_operation_ids"], operation_ids[:1])
        self.assertIn(operation_ids[0], self.ui_Details.toPlainText())
        self.assertNotIn(operation_ids[1], self.ui_Details.toPlainText())
        self.press(self.ui_Confirm)
        by_id = {row["operation_id"]: row for row in self.call("cam_list", {
            "document_id": self.c.document.id,
        })["operations"]}
        self.assertEqual(by_id[operation_ids[0]]["stale_reasons"], ["OPERATION_GRID_CHANGED"])
        self.assertFalse(by_id[operation_ids[1]]["stale"])
        self.assertEqual(self.tool("cam_read_relief_process", operation_id=operation_ids[0], error=True)["code"],
                         "STALE_OPERATION")
        comparable = self.tool("preview_relief_finishing", grid_id=identifier, spec=setup, limit=100)
        self.assertEqual(first["steps"], comparable["steps"])
        self.assertEqual(self.read_grid(other)["samples"], other_before["samples"])
        self.assertEqual(self.read_grid(other)["z_datum_mm"], 3.75)
        self.assertEqual(after_save.read_bytes(), after_bytes)

    def test_bad_and_other_client_tickets_field_grid_aba_and_close_fail_closed(self):
        source = self.source()
        a, b = self.import_grid(source, name="甲网格"), self.import_grid(source, name="乙网格")
        before = self.state()
        form = self.open_form()
        self.fill(a, "9007199254740993")
        self.press(self.ui_Preview)
        self.assertIn("精度", self.ui_Status.text())
        self.clear_result()
        self.fill(a, "4.125")
        saved = self.render_preview()
        self.ui_Value.setText("0")
        self.ui_Value.setText("4.125")
        self.clear_result()
        self.old_token_refused(saved)

        switched = self.render_preview()
        self.grid(b)
        self.grid(a)
        self.clear_result()
        self.old_token_refused(switched)

        cancelled = self.render_preview()
        self.press(self.ui_Cancel)
        self.clear_result()
        self.old_token_refused(cancelled)
        self.render_preview()
        another = self.tool(core._PREVIEW, grid_id=b, z_datum_mm=3., basis="operator_confirmed")
        self.press(self.ui_Confirm)
        self.assertIn("PREVIEW_MISMATCH", self.ui_Status.text())
        self.clear_result()
        preserved = self.tool(core._CONFIRM, confirmed=False, **self.token(another))
        self.assertEqual(preserved["status"], "cancelled")

        real_preview = self.c.preview_height_grid_design_datum

        def broken(*args, **kwargs):
            return real_preview(*args, **kwargs) | {"plan_hash": "0"*64}

        with patch.object(self.c, core._PREVIEW, side_effect=broken):
            self.press(self.ui_Preview)
        self.assertIn("PREVIEW_MISMATCH", self.ui_Status.text())
        self.clear_result()
        final = self.render_preview()
        form.reject()
        self.old_token_refused(final)
        self.assertEqual(self.state(), before)

        self.open_form()
        self.fill(a, "4.125")
        with patch("engraving.commands.monotonic", return_value=10.):
            self.render_preview()
        with patch("engraving.commands.monotonic", return_value=310.):
            self.press(self.ui_Confirm)
        self.clear_result()
        self.assertIn("HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", self.ui_Status.text())
        self.assertEqual(self.state(), before)

    def test_late_hide_before_preview_or_confirmation_and_old_revision_never_apply(self):
        source = self.source()
        a = self.import_grid(source)
        before = self.state()
        form = self.open_form()
        self.fill(a, "5.")
        real_preview = self.c.preview_height_grid_design_datum
        late = []

        def hide_preview(*args, **kwargs):
            result = real_preview(*args, **kwargs)
            late.append(result)
            form.hide()
            form.open()
            return result

        with patch.object(self.c, core._PREVIEW, side_effect=hide_preview):
            self.press(self.ui_Preview)
        self.clear_result()
        self.old_token_refused(late[0])
        held = self.render_preview()
        real_confirm = self.c.confirm_height_grid_design_datum

        def hide_confirm(*args, **kwargs):
            if kwargs["confirmed"]:
                form.hide()
                form.open()
            return real_confirm(*args, **kwargs)

        with patch.object(self.c, core._CONFIRM, side_effect=hide_confirm):
            self.press(self.ui_Confirm)
        self.clear_result()
        self.old_token_refused(held)
        self.assertEqual(self.state(), before)

        initial = self.render_preview()
        form.showMinimized()
        form.showNormal()
        self.app.processEvents()
        self.clear_result()
        self.old_token_refused(initial)
        before_edit = self.render_preview()
        self.tool("create_line", start_mm=[0., 0.], end_mm=[1., 1.])
        self.tool("undo")
        self.clear_result()
        self.assertFalse(self.ui_Preview.isEnabled())
        self.assertIn("重新打开", self.ui_Status.text())
        self.old_token_refused(before_edit)
        self.ui_Confirm.clicked.emit()
        self.assertEqual(self.read_grid(a)["z_basis"], SOURCE_Z)

        form.reject()
        self.open_form()
        self.fill(a, "5.")
        on_switch = self.render_preview()
        self.click_action("编辑浮雕高度网格…")
        self.old_token_refused(on_switch)
        self.assertEqual(self.read_grid(a)["z_basis"], SOURCE_Z)
        self.click_action("查看工程高度网格…")
        report = self.dialog("工程高度网格")
        self.assertIsNotNone(report.findChild(QPlainTextEdit, "heightGridsReport"))
        self.assertIn("来源未确认", report.findChild(QPlainTextEdit, "heightGridsReport").toPlainText())
        self.assertIsInstance(report, QDialog)
        report.reject()
