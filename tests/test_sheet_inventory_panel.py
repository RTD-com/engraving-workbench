"""Local Qt acceptance candidates on new synthetic geometry only; no machine data."""
import os
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QComboBox, QDialogButtonBox, QFileDialog, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QTableWidget)

from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from test_s10_r12_source_index import write_drawing


class SheetInventoryUiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(self.root)
        self.c = self.w.commands
        self.w.resize(1200, 800)
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        if self.w._operation_form is not None:
            self.w._operation_form.reject()
        self.w.hide()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    @property
    def form(self):
        return self.w._operation_form

    def click(self, widget):
        self.assertTrue(widget and widget.isVisible() and widget.isEnabled())
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())
        self.app.processEvents()

    def choice(self, field, value):
        cb = self.form.findChild(QComboBox, field)
        self.assertNotEqual(cb.findData(value), -1)
        cb.setCurrentIndex(cb.findData(value))

    def button(self, key):
        return self.form.findChild(QPushButton, key)

    def press(self, key):
        self.click(self.button(key))

    def inventory(self, external=False):
        bar = self.w.menuBar()
        menu = next(a for a in bar.actions() if a.text() == ("编辑" if external else "视图"))
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(menu).center())
        self.app.processEvents()
        popup = menu.menu()
        key = "edit.sheet.review" if external else "view.sheet.inventory"
        action = next(a for a in popup.actions() if a.property("catalogEntryId") == key)
        self.assertTrue(popup.isVisible() and action.isEnabled())
        QTest.mouseClick(popup, Qt.MouseButton.LeftButton, pos=popup.actionGeometry(action).center())
        self.app.processEvents()
        return self.form

    def fixture(self):
        path = write_drawing(self.root / "test-sheet.dxf")
        self.c.import_dxf(path, source_unit="mm", preserve_layer_state=True, track_r12_source_ordinals=True,
                          **self.c.guard())
        doc = self.c.document
        return path, doc, [e.id for e in doc.drawing.entities]

    def bind(self, path):
        self.choice("sheetSource", self.c.document.drawing.r12_source_index.source_id)
        self.form.findChild(QLineEdit, "sheetDigest").setText(sha256(path.read_bytes()).hexdigest().upper())

    def report(self):
        return self.form.findChild(QTableWidget, "sheetRows")

    def footer(self):
        return self.form.findChild(QLabel, "sheetStatus").text()

    def verify(self, ok):
        return self.form.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Ok if ok else QDialogButtonBox.StandardButton.Cancel)

    def test_unindexed_unknown_and_disjoint_pages_are_not_missing(self):
        for n in range(57):
            self.c.create_circle((3*n, n), 1, **self.c.guard())
        old = self.c.document.drawing
        self.inventory()
        rows = self.report()
        self.assertEqual(rows.rowCount(), 50)
        first = {rows.item(n, 6).text() for n in range(50)}
        self.assertIn("缺件未知", self.footer())
        self.assertNotIn("原件缺失 0", self.footer())
        self.press("sheetNext")
        self.assertEqual(rows.rowCount(), 7)
        self.assertTrue(first.isdisjoint(rows.item(n, 6).text() for n in range(7)))
        self.press("sheetPrev")
        self.assertEqual(rows.rowCount(), 50)
        self.assertIs(old, self.c.document.drawing)

    def test_read_only_rejects_unbound_proposals_and_resolves_exact_selection(self):
        path, doc, ids = self.fixture()
        # #3 and #4 have the same shape, so comparing geometry cannot answer this query.
        self.c.select_entities([ids[3]])
        self.inventory()
        self.press("sheetFromSelection")
        self.assertEqual(self.report().item(0, 0).text(), "#4")
        self.form.findChild(QLineEdit, "sheetLookup").setText("#3")
        self.press("sheetQuery")
        self.assertEqual(self.report().item(0, 6).text(), ids[2])
        self.assertEqual(doc.selection, (ids[3],))
        self.press("sheetLocate")
        self.assertEqual(doc.selection, (ids[2],))
        self.assertEqual(self.report().item(0, 6).text(), ids[2])
        self.form.findChild(QPlainTextEdit, "sheetProposals").setPlainText("3 hold")
        self.press("sheetQuery")
        self.assertEqual(self.report().rowCount(), 0)
        self.assertFalse(self.button("sheetRolePreview").isEnabled())
        self.bind(path)
        self.press("sheetQuery")
        self.assertEqual(self.report().item(0, 4).text(), "暂留")
        self.assertIn("只读来源标注", self.report().item(0, 5).text())
        self.assertFalse(doc.drawing.contour_roles)

    def test_conflicting_role_is_not_applied_until_explicitly_selected_previewed_confirmed(self):
        path, doc, ids = self.fixture()
        self.c.set_contour_roles([{"entity_id":ids[6], "role":"ignore"}], **self.c.guard())
        self.c.select_entities([ids[6]])
        old = doc.drawing
        self.inventory()
        self.bind(path)
        self.form.findChild(QPlainTextEdit, "sheetProposals").setPlainText("7 outline")
        self.choice("sheetCategory","conflict")
        self.press("sheetQuery")
        self.assertEqual(self.report().rowCount(), 1)
        self.assertEqual(self.report().item(0, 6).text(), ids[6])
        self.assertIn("角色冲突", self.report().item(0, 5).text())
        self.assertFalse(self.button("sheetRolePreview").isEnabled())
        self.choice("sheetResolveTo","outline")
        self.press("sheetRolePreview")
        self.assertFalse(self.verify(True).isEnabled())
        self.press("commandPreview")
        self.assertIn("忽略 → 外框", self.form.findChild(QPlainTextEdit, "sheetReviewDetail").toPlainText())
        self.assertIs(doc.drawing, old)
        self.click(self.verify(True))
        self.assertEqual(dict(doc.drawing.contour_roles)[ids[6]], "outline")
        self.c.undo(**self.c.guard())
        self.assertEqual(doc.drawing, old)

    def test_removed_id_cannot_be_selected_and_restore_requires_local_review(self):
        path, doc, ids = self.fixture()
        spec = {"operation":"join","entity_ids":ids[:2]}
        preview = self.c.preview_contour_repair(spec, **self.c.guard())
        self.c.confirm_contour_repair(spec, preview["confirmation_token"], **self.c.guard())
        old = doc.drawing
        for commit in (False, True):
            self.inventory()
            self.bind(path)
            self.choice("sheetCategory","missing")
            self.press("sheetQuery")
            self.assertEqual(self.report().rowCount(),1)
            self.assertEqual(self.report().item(0,0).text(),"#2")
            self.assertFalse(self.button("sheetLocate").isEnabled())
            self.assertFalse(self.button("sheetRolePreview").isEnabled())
            with patch.object(QFileDialog,"getOpenFileName", return_value=(str(path),"DXF")):
                self.press("sheetRestore")
            self.assertFalse(self.verify(True).isEnabled())
            self.press("commandPreview")
            self.assertIn("#2",self.form.findChild(QPlainTextEdit, "sheetReviewDetail").toPlainText())
            self.assertIs(doc.drawing,old)
            self.click(self.verify(commit))
            if not commit:
                self.assertIs(doc.drawing, old)
        self.assertEqual(sum(e.id == ids[1] for e in doc.drawing.entities),1)
        self.assertNotIn(ids[1], dict(doc.drawing.contour_roles))
        self.c.undo(**self.c.guard())
        self.assertEqual(doc.drawing,old)

    def test_external_replacement_is_not_confirmed_or_cancelled_by_older_window(self):
        path, doc, ids = self.fixture()
        self.c.select_entities([ids[6]])
        old = doc.drawing
        kwargs = dict(**self.c.guard(), source_id=doc.drawing.r12_source_index.source_id,
                      source_sha256=sha256(path.read_bytes()).hexdigest(),
                      ordinal=7, expected_role=None, selection_epoch=doc.selection_epoch)
        one = self.c.preview_sheet_role_resolution(**kwargs, role="ignore")
        self.inventory(external=True)
        self.press("commandPreview")
        two = self.c.preview_sheet_role_resolution(**kwargs, role="outline")
        self.assertNotEqual(one["sheet_preview_id"], two["sheet_preview_id"])
        self.click(self.verify(True))
        self.assertIs(doc.drawing,old)
        self.click(self.verify(False))
        self.assertEqual(self.c.review_sheet_preview()["sheet_preview_id"], two["sheet_preview_id"])
        self.inventory(external=True)
        self.click(self.verify(False))
        with self.assertRaises(WorkbenchError):
            self.c.review_sheet_preview()

    def test_unknown_source_current_object_can_be_explicitly_reviewed_without_provenance(self):
        key = self.c.create_circle((5,3), 2, **self.c.guard())["entity_id"]
        self.c.select_entities([key])
        old = self.c.document.drawing
        self.inventory()
        self.press("sheetFromSelection")
        self.assertEqual(self.report().item(0,0).text(),"无原序")
        self.choice("sheetResolveTo","on_line")
        self.press("sheetRolePreview")
        self.press("commandPreview")
        self.assertIn("无原序",self.form.findChild(QPlainTextEdit, "sheetReviewDetail").toPlainText())
        self.assertIs(self.c.document.drawing,old)
        self.click(self.verify(True))
        self.assertEqual(dict(self.c.document.drawing.contour_roles)[key],"on_line")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing,old)

    def test_pick_canvas_reopens_bound_inventory_and_selects_exact_original(self):
        path, doc, ids = self.fixture()
        self.c.select_entities([])
        self.w.canvas.fit_all()
        self.inventory()
        self.bind(path)
        before = doc.drawing
        self.press("sheetPick")
        self.assertTrue(self.w.canvas.picking)
        pos = self.w.canvas.mapFromScene(QPointF(2.5, 0))
        QTest.mouseClick(self.w.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.app.processEvents()
        self.assertFalse(self.w.canvas.picking)
        self.assertEqual(doc.selection, (ids[0],))
        self.assertEqual(self.report().rowCount(), 1)
        self.assertEqual(self.report().item(0,0).text(), "#1")
        self.assertIs(doc.drawing, before)
