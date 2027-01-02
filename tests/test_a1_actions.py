"""A-104 local acceptance: real Qt entry identities, input ownership and conflicts."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from time import monotonic

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QInputMethodEvent, QKeySequence, QShortcutEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDockWidget, QDoubleSpinBox, QLineEdit,
    QMenu, QPlainTextEdit, QPushButton, QTreeWidget, QVBoxLayout, QWidget,
)

from engraving.desktop import WorkbenchWindow
from engraving.desktop_actions import _APP_FILTER_NAME, _AppShortcutFilter, entry_location, locate_entry


class ActionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.window = WorkbenchWindow(self.root)
        self.addCleanup(self.dispose, self.window)
        self.window.show()
        self.focus(self.window.canvas)
        self.commands = self.window.commands
        self.entity = self.commands.create_line((-7, 1), (12, 23), **self.commands.guard())["entity_id"]
        self.commands.select_entities([self.entity])

    def dispose(self, w):
        if (popup := self.app.activePopupWidget()) is not None:
            popup.close()
        w.hide()
        w.deleteLater()
        self.app.processEvents()

    def focus(self, widget):
        widget.window().activateWindow()
        self.app.setActiveWindow(widget.window())
        widget.setFocus()
        self.app.processEvents()

    def action(self, entry):
        return next(a for a in self.window.actions() if a.property("catalogEntryId") == entry)

    def state(self):
        d = self.commands.document
        return (d, d.drawing, d.revision, d.selection_epoch, tuple(d.selection), d.dirty,
                tuple(d._history), d._index, self.window._operation_form,
                self.window._command_serial, self.window.canvas.picking)

    def catalogue(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.action("view.catalog").trigger()
        self.app.processEvents()
        dialog = self.window.findChild(QDialog, "commandCatalogDialog")
        return dialog, dialog.findChild(QTreeWidget, "catalogEntries"), dialog.findChild(QLineEdit, "catalogSearch")

    @staticmethod
    def row(tree, entry):
        desktop = tree.topLevelItem(0)
        role = Qt.ItemDataRole.UserRole.value + 1
        return next(desktop.child(i) for i in range(desktop.childCount())
                    if desktop.child(i).data(0, role) == entry)

    def test_search_by_chinese_identity_and_key_without_dispatch(self):
        before = self.state()
        with patch.object(self.commands, "call_local", side_effect=AssertionError("dispatch")):
            dialog, tree, search = self.catalogue()
            search.setText("鼠标画圆")
            self.assertFalse(self.row(tree, "draw.circle.mouse").isHidden())
            self.assertTrue(self.row(tree, "draw.circle.form").isHidden())
            search.setText("draw.circle.form")
            form = self.row(tree, "draw.circle.form")
            self.assertFalse(form.isHidden())
            self.assertTrue(self.row(tree, "draw.circle.mouse").isHidden())
            tree.setCurrentItem(form)
            search.setText("ctrl+z")
            self.assertFalse(self.row(tree, "history.undo").isHidden())
            self.assertTrue(form.isHidden())
            self.assertIsNone(tree.currentItem())
            self.focus(search)
            QTest.keyClick(search, Qt.Key.Key_Return)
            self.assertTrue(dialog.isVisible())
            self.assertEqual(before, self.state())

    def test_menu_toolbar_locations_use_same_action_and_do_not_execute(self):
        entry = "draw.circle.mouse"
        before = self.state()
        for source, name in (("menu", "catalogLocateMenu"), ("toolbar", "catalogLocateToolbar")):
            expected, control, _ = entry_location(self.window, entry, source)
            self.assertIs(expected, self.action(entry))
            self.assertIsInstance(control, QMenu)
            dialog, tree, _ = self.catalogue()
            tree.setCurrentItem(self.row(tree, entry))
            dialog.findChild(QPushButton, name).click()
            self.app.processEvents()
            self.assertTrue(control.isVisible())
            self.assertIs(control.activeAction(), expected)
            self.assertEqual(self.state(), before)
            control.close()
            self.app.processEvents()
        # Start the original QAction with a real menu click, only after locating.
        dialog, tree, _ = self.catalogue()
        tree.setCurrentItem(self.row(tree, entry))
        dialog.findChild(QPushButton, "catalogLocateToolbar").click()
        self.app.processEvents()
        triggers = QSignalSpy(expected.triggered)
        QTest.mouseClick(control, Qt.MouseButton.LeftButton,
                         pos=control.actionGeometry(expected).center())
        self.assertTrue(self.window.canvas.picking)
        self.assertEqual(triggers.count(), 1)

    def test_disabled_and_stale_listing_cannot_submit_or_switch(self):
        entry = "history.undo"
        action = self.action(entry)
        dialog, tree, _ = self.catalogue()
        tree.setCurrentItem(self.row(tree, entry))
        before = self.state()
        action.setEnabled(False)
        try:
            dialog.findChild(QPushButton, "catalogLocateMenu").click()
            self.app.processEvents()
            action.trigger()
            QApplication.sendEvent(action, QShortcutEvent(action.shortcut(), 0))
            self.assertEqual(self.state(), before)
        finally:
            action.setEnabled(True)
            if (popup := self.app.activePopupWidget()) is not None:
                popup.close()
        dialog, tree, _ = self.catalogue()
        tree.setCurrentItem(self.row(tree, "draw.circle.form"))
        alias = self.action("draw.circle.mouse")
        old = alias.property("catalogEntryId")
        try:
            alias.setProperty("catalogEntryId", "draw.circle.form")
            dialog.findChild(QPushButton, "catalogLocateMenu").click()
            self.assertTrue(dialog.isVisible())  # no unique current entry to navigate to
            self.assertEqual(before, self.state())
        finally:
            alias.setProperty("catalogEntryId", old)

    def test_mcp_registration_only_row_not_navigable(self):
        dialog, tree, search = self.catalogue()
        search.setText("get_document")
        group = tree.topLevelItem(1)
        task = next(group.child(i) for i in range(group.childCount()) if group.child(i).text(0) == "get_document")
        tree.setCurrentItem(task)
        for name in ("catalogLocateMenu", "catalogLocateToolbar"):
            self.assertFalse(dialog.findChild(QPushButton, name).isEnabled())

    def test_duplicate_key_reports_both_locations_and_does_not_undo(self):
        undo = self.action("history.undo")
        circle = self.action("draw.circle.form")
        old = circle.shortcuts()
        before = self.state()
        try:
            circle.setShortcut(undo.shortcut())
            issues = [p["detail"] for p in self.window.command_catalog()["problems"]
                      if p["code"] == "DUPLICATE_SHORTCUT"]
            self.assertEqual(len(issues), 1)
            for text in ("history.undo", "draw.circle.form", "编辑", "绘图 / 圆与圆弧", "Ctrl+Z"):
                self.assertIn(text, issues[0])
            self.focus(self.window.canvas)
            QTest.keyClick(self.window.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            QApplication.sendEvent(undo, QShortcutEvent(QKeySequence("Ctrl+Z"), 0, True))
            self.assertEqual(self.state(), before)
            self.assertIn("快捷键冲突", self.window.status.text())
        finally:
            circle.setShortcuts(old)
        QTest.keyClick(self.window.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.commands.get_document()["entity_count"], 0)

    def test_ime_and_text_edit_keys_stay_in_editor(self):
        before = self.state()
        dialog, _, search = self.catalogue()
        self.focus(search)
        QApplication.sendEvent(search, QInputMethodEvent("mu", []))
        commit = QInputMethodEvent()
        commit.setCommitString("木雕")
        QApplication.sendEvent(search, commit)
        self.assertIn("木雕", search.text())
        QTest.keyClick(search, Qt.Key.Key_F)
        self.assertIn("f", search.text().lower())
        QTest.keyClick(search, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(search.selectedText(), search.text())
        QTest.keyClick(search, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.state(), before)
        QTest.keyClick(search, Qt.Key.Key_Escape)
        self.app.processEvents()
        still_open = self.window.findChild(QDialog, "commandCatalogDialog")
        self.assertTrue(still_open is None or not still_open.isVisible())
        self.assertEqual(self.state(), before)

    def test_number_and_combo_focus_do_not_steal_canvas_pick(self):
        self.action("draw.line.mouse").trigger()
        parent = QWidget()
        layout = QVBoxLayout(parent)
        number = QDoubleSpinBox()
        number.setRange(-100, 100)
        number.setDecimals(2)
        combo = QComboBox()
        combo.setEditable(True)
        plain = QPlainTextEdit()
        for child in (number, combo, plain):
            layout.addWidget(child)
        dock = QDockWidget("synthetic fields", self.window)
        dock.setWidget(parent)
        self.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.show()
        dock.setFloating(True)
        self.app.processEvents()
        before = self.state()
        edit = number.findChild(QLineEdit)
        self.focus(edit)
        QTest.keyClick(edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(edit, "-13.25")
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.assertAlmostEqual(number.value(), -13.25)
        for widget in (combo.lineEdit(), plain):
            self.focus(widget)
            QTest.keyClicks(widget, "fox")
            QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(widget, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.state(), before)
        self.assertEqual(self.state(), before)
        self.focus(self.window.canvas)
        QTest.keyClick(self.window.canvas, Qt.Key.Key_Escape)
        self.assertFalse(self.window.canvas.picking)

    def test_popup_escape_and_layout_reset_leave_current_command(self):
        self.action("draw.line.mouse").trigger()
        before = self.state()
        target, menu, position = entry_location(self.window, "view.catalog", "toolbar")
        self.assertIs(target, self.action("view.catalog"))
        menu.popup(position)
        self.app.processEvents()
        QTest.keyClick(menu, Qt.Key.Key_Escape)
        self.assertFalse(menu.isVisible())
        self.assertEqual(self.state(), before)
        self.action("view.workspace_reset").trigger()
        self.assertEqual(self.state(), before)
        self.assertIsNotNone(entry_location(self.window, "view.catalog", "toolbar"))

    def test_shortcut_event_for_inactive_window_cannot_modify_it(self):
        other = WorkbenchWindow(self.root)
        self.addCleanup(self.dispose, other)
        other.show()
        self.focus(other.canvas)
        before = self.state()
        undo = self.action("history.undo")
        QApplication.sendEvent(undo, QShortcutEvent(undo.shortcut(), 0))
        self.assertEqual(self.state(), before)

    def test_other_window_modal_dialog_does_not_block_active_window_escape(self):
        other = WorkbenchWindow(self.root)
        self.addCleanup(self.dispose, other)
        other.show()
        dialog = QDialog(other)
        self.addCleanup(dialog.close)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.open()
        self.app.processEvents()
        self.assertIs(QApplication.activeModalWidget(), dialog)
        self.focus(self.window.canvas)
        self.action("draw.line.mouse").trigger()
        self.assertTrue(self.window.canvas.picking)
        QTest.keyClick(self.window.canvas, Qt.Key.Key_Escape)
        self.assertFalse(self.window.canvas.picking)
        self.assertTrue(locate_entry(self.window, "draw.circle.mouse", "menu"))
        self.app.processEvents()
        if (popup := self.app.activePopupWidget()) is not None:
            popup.close()
            self.app.processEvents()
        dialog.reject()
        self.app.processEvents()

    def test_many_windows_share_single_app_shortcut_filter(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        for _ in range(60):
            extra = WorkbenchWindow(self.root)
            extra.hide()
            extra.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        filters = self.app.findChildren(_AppShortcutFilter, _APP_FILTER_NAME)
        self.assertEqual(len(filters), 1)
        self.assertNotIn(None, filters[0]._guards)
        self.assertEqual(list(filters[0]._guards.keys()), [self.window])
        start = monotonic()
        QTest.qWait(100)
        self.assertLess(monotonic() - start, 1.0)
