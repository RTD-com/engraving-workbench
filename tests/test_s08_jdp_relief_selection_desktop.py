"""Use the actual File menu on authored JDP candidates; no real files or devices."""

from hashlib import sha256
import json
from struct import pack_into
import unittest
from unittest.mock import patch

from menu_test_support import entries
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton
from shiboken6 import isValid

from engraving import jdp_relief_selection, storage
from engraving.height_grid import SOURCE_Z
from engraving.jdp_relief_selection_panel import DIALOG_TITLE
from test_s07_jdp_sections import framed
from test_s08_height_grid import grid_payload
import test_s08_jdp_height_grid_datum_desktop as gui
import test_s08_jdp_relief_selection as api

_PREFIX = "jdpReliefSource"
_ACTION = "JDP 5.21：追加浮雕网格…"


class JDPReliefSelectionDesktopTests(unittest.TestCase):
    ui = gui.JDPHeightGridDatumDesktopTests
    fixture = api.JDPReliefSourceSelectionTests

    @classmethod
    def setUpClass(cls):
        cls.ui.setUpClass()
        cls.app = cls.ui.app

    setUp, action, dialog = ui.setUp, ui.action, ui.dialog
    click_action, normal_save_as_open = ui.click_action, ui.normal_save_as_open
    call, state, source, tool, prepare = fixture.call, fixture.state, fixture.source, fixture.tool, fixture.prepare
    auth = staticmethod(fixture.auth)

    def enter(self):
        action = self.action(_ACTION)
        self.assertTrue(any(path[0].text() == "文件" and path[-1] is action
                            for path in entries(self.window.menuBar())))
        action.trigger()
        self.app.processEvents()
        form = self.dialog(DIALOG_TITLE)
        self.assertEqual(form.objectName(), _PREFIX+"Dialog")
        self.path = form.findChild(QLineEdit, _PREFIX+"Path")
        self.name = form.findChild(QLineEdit, _PREFIX+"Name")
        self.grid = form.findChild(QComboBox, _PREFIX+"Grid")
        self.catalog = form.findChild(QPlainTextEdit, _PREFIX+"Catalog")
        self.samples = form.findChild(QPlainTextEdit, _PREFIX+"Samples")
        self.status = form.findChild(QLabel, _PREFIX+"Status")
        self.timer = form.findChild(QTimer, _PREFIX+"Watch")
        self.btn = {key: form.findChild(QPushButton, _PREFIX+key)
                    for key in ("Pick", "Inspect", "Preview", "Confirm", "Cancel", "Close")}
        self.assertIsNone(self.grid.currentData())
        self.assertFalse(self.btn["Confirm"].isEnabled() or self.btn["Preview"].isEnabled())
        self.assertEqual((self.path.text(), self.name.text()), ("", ""))
        return form

    def click(self, key):
        QTest.mouseClick(self.btn[key], Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def read(self, file=None):
        if file is None:
            self.path.setText(api._PATH)
        else:
            with patch("engraving.jdp_relief_selection_panel.QFileDialog.getOpenFileName", return_value=(str(file), "")):
                self.click("Pick")
        self.click("Inspect")

    def select(self, index=1, name="来源已核后的浮雕"):
        row = next(i for i in range(self.grid.count())
                   if self.grid.itemData(i) is not None and self.grid.itemData(i)["index"] == index)
        self.grid.setCurrentIndex(row)
        self.name.setText(name)

    def assert_no_preview(self, *, inventory=True):
        self.assertEqual(self.samples.toPlainText(), "")
        self.assertFalse(self.btn["Confirm"].isEnabled())
        if not inventory:
            self.assertEqual(self.catalog.toPlainText(), "")
            self.assertIsNone(self.grid.currentData())

    def check_import(self, far):
        file, raw, offsets, expected, _, colors = self.source(far=far)
        # Equal dimensions, but independent original XY/pitch and native records.
        changed_pitch = bytearray(raw)
        pack_into("<2f", changed_pitch, offsets["low"]+36+20,
                  expected.pitch_xy_mm[0]+.125, expected.pitch_xy_mm[1]+.25)
        raw = bytes(changed_pitch)
        file.write_bytes(raw)
        native_line = self.c.create_line([1., 1.], [2., 3.], **self.c.guard())["entity_id"]
        self.c.select_entities([native_line])
        initial = self.state()
        dlg = self.enter()
        with (patch.object(self.c, "import_jdp_height_grid", side_effect=AssertionError("cannot bypass source review")),
              patch.object(self.c, "inspect_jdp_sections", side_effect=AssertionError("no old serial-only route")),
              patch.object(storage, "save_project", side_effect=AssertionError("no write before ordinary save"))):
            self.assertEqual(self.state(), initial)
            actual_catalog = self.tool(api._LIST, path=api._PATH)
            self.read(file if far else None)
            self.assertTrue(self.timer.isActive())
            self.assertTrue(self.catalog.isReadOnly() and self.samples.isReadOnly())
            self.assertIn(sha256(raw).hexdigest(), self.catalog.toPlainText())
            for i, label in enumerate(("Low", "Crest")):
                self.assertIn(f"原序 {i+1} · {label} · {expected.nx} × {expected.ny}", self.catalog.toPlainText())
                self.assertEqual(self.grid.itemData(i+1), actual_catalog["reliefs"][i])
                self.assertIn(f"0x{offsets[('low','high')[i]]:X}", self.catalog.toPlainText())
            self.assertNotEqual(self.grid.itemData(1)["origin_xy_mm"], self.grid.itemData(2)["origin_xy_mm"])
            self.assertNotEqual(self.grid.itemData(1)["pitch_xy_mm"], self.grid.itemData(2)["pitch_xy_mm"])
            self.assertIsNone(self.grid.currentData())
            self.assertEqual(self.state(), initial)
            expected_review = self.tool(api._PREVIEW, path=api._PATH, source_hash=actual_catalog["source_hash"],
                                        index=1, name="来源已核后的浮雕")
            self.select()
            bound = self.c._preview_jdp_height_grid_import_owned
            actions = []

            def project(*a, **kw):
                result = bound(*a, **kw)
                actions.append(result)
                return result

            with patch.object(self.c, "_preview_jdp_height_grid_import_owned", side_effect=project):
                QTest.keyClick(self.name, Qt.Key.Key_Return)
                self.assertIs(self.window._operation_form, dlg)
                self.assertEqual(actions, [])
                self.click("Preview")
            self.assertEqual(len(actions), 1)
            actual = actions[0]
            self.assertEqual(actual["source"], expected_review["source"])
            self.assertEqual(actual["samples"], expected_review["samples"])
            self.assertTrue(self.btn["Confirm"].isEnabled(), self.status.text())
            self.assertIn("原序 2", self.samples.toPlainText())
            self.assertIn("料顶/工件 Z=0 另定", self.samples.toPlainText())
            for sample in actual["samples"]:
                self.assertIn(f"行 {sample['row']+1} · 列 {sample['column']+1} · 原 Z {sample['z_mm']} mm",
                              self.samples.toPlainText())
            dlg.resize(750, 475)
            self.app.processEvents()
            self.assertLessEqual(dlg.height(), 475)
            self.assertTrue(dlg.rect().contains(self.btn["Confirm"].mapTo(dlg, self.btn["Confirm"].rect().center())))
            self.assertEqual(self.state(), initial)
            single = self.c.confirm_jdp_height_grid_import
            with patch.object(self.c, "confirm_jdp_height_grid_import", wraps=single) as confirmed:
                confirm = self.btn["Confirm"]
                self.click("Confirm")
                if isValid(confirm) and confirm.isVisible():
                    self.fail("successful command is still visible")
                confirmed.assert_called_once()
            self.assertIn("可撤销", self.window.status.text())
        doc = self.c.document
        grid, = doc.drawing.height_grids
        self.assertEqual((grid.name, grid.z_basis, grid.z_datum_mm), ("来源已核后的浮雕", SOURCE_Z, None))
        self.assertEqual((grid.elevations, grid.color_triplets, grid.origin_xy_mm),
                         (expected.elevations, colors, expected.origin_xy_mm))
        self.assertEqual(doc.selection, (native_line,))
        self.assertEqual(file.read_bytes(), raw)
        self.assertFalse(doc.drawing.cam_operations)
        self.action("撤销").trigger()
        self.assertEqual(self.c.document.drawing, initial[2])
        self.action("重做").trigger()
        persisted = self.normal_save_as_open("选件后普通保存.cad.json")
        body = json.loads(persisted.read_bytes())
        self.assertEqual(body["schema_version"], 6)
        self.assertEqual(self.c.document.drawing.height_grids, (grid,))
        self.assertEqual(self.c.document.drawing.entities, initial[2].entities)

    def test_near_actual_file_menu_reopen_and_registered_original_samples(self):
        self.check_import(False)

    def test_mirrored_far_actual_file_picker_reopen_and_registered_original_samples(self):
        self.check_import(True)

    def test_same_byte_early_and_confirming_late_and_bad_last_record_clear_whole_review(self):
        file, raw, offsets, grid, _, _ = self.source()
        dlg = self.enter()
        self.read()
        self.select()
        self.click("Preview")
        replacement = file.with_suffix(".copy")
        replacement.write_bytes(raw)
        replacement.replace(file)
        with patch.object(jdp_relief_selection, "_file", side_effect=AssertionError("watch does not revisit payload")):
            self.timer.timeout.emit()
        self.assert_no_preview(inventory=False)
        self.assertIn("CHANGED", self.status.text())
        self.assertFalse(self.c.document.drawing.height_grids)

        self.click("Inspect")
        self.select()
        self.click("Preview")
        original = jdp_relief_selection._file

        def replaced(*a, **kw):
            read = original(*a, **kw)
            replacement.write_bytes(raw)
            replacement.replace(file)
            return read

        with patch.object(jdp_relief_selection, "_file", side_effect=replaced):
            self.click("Confirm")
        self.assert_no_preview(inventory=False)
        self.assertIn("CHANGED", self.status.text())
        self.assertFalse(self.c.document.drawing.height_grids)

        corrupt = bytearray(raw)
        pack_into("<f", corrupt, offsets["high"]+36+20+28+(grid.count-1)*4, float("nan"))
        file.write_bytes(corrupt)
        self.click("Inspect")
        self.assert_no_preview(inventory=False)
        self.assertIn("非有限", self.status.text())
        self.assertTrue(dlg.isVisible())

    def test_only_own_ticket_cancel_late_hidden_and_selection_aba(self):
        file, _, _, _, _, _ = self.source()
        dlg = self.enter()
        self.read()
        self.select()
        self.click("Preview")
        foreign = self.tool(api._PREVIEW, path=api._PATH, source_hash=self.tool(api._LIST, path=api._PATH)["source_hash"],
                            index=0, name="后来的登记 MCP 票")
        self.click("Cancel")
        self.assert_no_preview()
        self.assertEqual(self.c._jdp_relief_selection.pending.preview_id, foreign["preview_id"])
        # The MCP ticket is real; execute its commit on the Qt owner thread
        # (the loopback MCP test proxy normally dispatches on a test worker).
        accepted = self.c.confirm_jdp_height_grid_import(**self.auth(foreign), **self.c.guard(),
                                                          confirmed=True, workspace=self.root)
        self.assertEqual(accepted["height_grid"]["name"], "后来的登记 MCP 票")
        self.assertEqual(len(self.c.document.drawing.height_grids), 1)
        dlg.reject()

        dlg = self.enter()
        self.read()
        self.select()
        bound = self.c._preview_jdp_height_grid_import_owned
        race = {}

        def late(*a, **kw):
            report = bound(*a, **kw)
            race.update(self.tool(api._PREVIEW, path=api._PATH, source_hash=report["source_hash"],
                                  index=0, name="更晚 MCP 票"))
            dlg.hide()
            dlg.show()
            return report

        with patch.object(self.c, "_preview_jdp_height_grid_import_owned", side_effect=late):
            self.click("Preview")
        self.assert_no_preview(inventory=False)
        self.assertEqual(self.c._jdp_relief_selection.pending.preview_id, race["preview_id"])

        self.click("Inspect")
        self.select()
        self.click("Preview")
        original = jdp_relief_selection._file

        def hidden(*a, **kw):
            read = original(*a, **kw)
            dlg.hide()
            dlg.show()
            return read

        initial = self.state()
        with patch.object(jdp_relief_selection, "_file", side_effect=hidden):
            self.click("Confirm")
        self.assert_no_preview(inventory=False)
        self.assertEqual(self.state(), initial)

        native = self.c.create_line((1., 2.), (3., 4.), **self.c.guard())["entity_id"]
        dlg.reject()
        dlg = self.enter()
        self.read(file)
        self.select()
        self.click("Preview")
        self.c.select_entities([native])
        self.c.select_entities([])
        self.assert_no_preview(inventory=False)
        self.assertFalse(self.btn["Inspect"].isEnabled())
        self.assertEqual(len(self.c.document.drawing.height_grids), 1)

    def test_single_candidate_requires_real_selection_and_preview_even_after_source_aba(self):
        file = self.root / "只有原网格.jdp"
        file.write_bytes(framed([("Only", [("only", 256, grid_payload())])])[0])
        dlg = self.enter()
        self.read(file)
        self.assertEqual(self.grid.count(), 2)
        self.assertIsNone(self.grid.currentData())
        self.assertFalse(self.btn["Preview"].isEnabled())
        self.select(0)
        self.click("Preview")
        self.assertTrue(self.btn["Confirm"].isEnabled())
        path = self.path.text()
        self.path.setText("other.jdp")
        self.path.setText(path)
        self.assert_no_preview(inventory=False)
        self.assertFalse(self.btn["Preview"].isEnabled())
        self.click("Inspect")
        self.assertIsNone(self.grid.currentData())
        self.select(0)
        self.click("Preview")
        dlg.showMinimized()
        self.app.processEvents()
        dlg.showNormal()
        self.app.processEvents()
        self.assert_no_preview(inventory=False)
        self.assertFalse(self.c.document.drawing.height_grids)
