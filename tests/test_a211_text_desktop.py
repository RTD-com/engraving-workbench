"""Synthetic real Qt menu, viewport, text editor and local confirmation interactions."""
import json
import os
import subprocess
import sys
from time import monotonic, sleep
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from engraving.local_ipc import LocalCommandServer


class EditableTextMouseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(self.workspace)
        self.c = self.w.commands
        self.server = make_server(self.workspace)

        def close():
            self.w.hide()
            self.w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

        self.addCleanup(close)
        self.w.resize(1100, 760)
        self.w.show()
        self.app.processEvents()
        self.w.canvas.resetTransform()
        self.w.canvas.scale(8, 8)
        self.w.canvas.centerOn(QPointF())
        self.w.snap_enabled.setChecked(False)

    def menu(self, menu_title, title):
        bar = self.w.menuBar()
        parent = next(a for a in bar.actions() if a.text() == menu_title)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(parent).center())
        self.app.processEvents()
        menu = parent.menu()
        self.assertTrue(menu.isVisible())
        action = next(a for a in menu.actions() if a.text() == title)
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()
        return self.w._operation_form

    def click(self, field):
        self.assertTrue(field.isVisible() and field.isEnabled())
        QTest.mouseClick(field, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def viewport(self, x, y):
        viewport = self.w.canvas.viewport()
        where = self.w.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(viewport.rect().contains(where))
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=where)
        self.app.processEvents()

    def preview(self, dialog):
        self.click(dialog.findChild(QPushButton, "commandPreview"))

    @staticmethod
    def button(dialog, name):
        return dialog.findChild(QDialogButtonBox).button(getattr(QDialogButtonBox.StandardButton, name))

    def propose(self, text):
        args = {
            **self.c.guard(), "entity_ids": [], "selection_epoch": self.c.document.selection_epoch,
            "specification": dict(anchor_mm=[3., 4.], text=text, font_family="A211 Test Absent",
                                  fallback_family=None, direction="horizontal", height_mm=5.,
                                  letter_spacing_mm=.25, line_spacing_mm=1.5),
        }
        # The SDK client is a separate OS process in production; run it in a
        # real child subprocess over the named pipe so Windows QLocalSocket
        # overlapped I/O never deadlocks a same-process worker thread and font
        # evidence is still gathered on the actual desktop Qt main thread.
        if not hasattr(self, "listener"):
            self.listener = LocalCommandServer(self.c, self.workspace, self.w)
            self.addCleanup(self.listener.close)

        src = str(Path(__file__).resolve().parents[1] / "src")
        env = dict(os.environ)
        env["PYTHONPATH"] = src if not env.get("PYTHONPATH") else f"{src}{os.pathsep}{env['PYTHONPATH']}"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        child = (
            "import asyncio, json, sys; from pathlib import Path; "
            "from engraving.mcp_bridge import make_server; "
            "s = make_server(Path(sys.argv[1])); "
            "r = asyncio.run(s.call_tool('preview_editable_text', json.loads(sys.argv[2]))); "
            "print(json.dumps(r.structured_content, ensure_ascii=True))"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", child, str(self.workspace), json.dumps(args, ensure_ascii=True)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env,
        )
        deadline = monotonic() + 25
        while proc.poll() is None and monotonic() < deadline:
            self.app.processEvents()
            sleep(.002)
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
            self.fail("本机 MCP ↔ Qt 编辑窗口超时。")
        out, err = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0, err)
        envelope = json.loads(out.strip().splitlines()[-1])
        self.assertTrue(envelope["ok"], envelope.get("error"))
        return envelope["result"]

    def test_canvas_place_edit_change_font_and_undo(self):
        dialog = self.menu("绘制", "新建可编辑文字…")
        ok = self.button(dialog, "Ok")
        self.assertFalse(ok.isEnabled())
        picker = next(b for b in dialog.findChildren(QPushButton) if b.accessibleName() == "拾取首字格左上角")
        self.click(picker)
        self.assertTrue(self.w.canvas.picking)
        self.viewport(2, 3)
        self.assertFalse(self.w.canvas.picking)
        content = dialog.findChild(QPlainTextEdit, "editableTextContent")
        content.setPlainText("春\n秋")
        dialog.findChild(QComboBox, "editableTextFamily").setCurrentText("A211 Test Absent")
        self.preview(dialog)
        self.assertTrue(ok.isEnabled())
        self.assertFalse(self.c.document.drawing.entities)
        # Typing in an editable family combo invalidates the old ticket just
        # like editing an ordinary numeric field; no mutation from preview.
        dialog.findChild(QComboBox, "editableTextFallback").setEditText("Other A211 Test Absent")
        self.assertFalse(ok.isEnabled())
        self.preview(dialog)
        self.assertIn("A211 Test Absent", dialog.findChild(QLabel, "editableTextReview").text())
        self.click(ok)
        first, = self.c.document.drawing.entities
        self.assertEqual(first.geometry.text, "春\n秋")
        self.assertAlmostEqual(first.geometry.anchor_mm[0], 2, delta=.14)
        self.assertAlmostEqual(first.geometry.anchor_mm[1], 3, delta=.14)
        self.assertEqual(first.geometry.fallback_family, "Other A211 Test Absent")
        self.assertIn("可编辑文字", self.w.type_label.text())

        self.c.select_entities([])
        self.app.processEvents()
        # In the absence of a local face the missing-font marker must still be
        # selectable with the ordinary viewport. Use a vertex on its painted
        # marker, not an assumed ink/metric point.
        item = self.w.canvas.items_by_id[first.id]
        path = item.path()
        self.assertFalse(path.isEmpty())
        element = path.elementAt(0)
        target = item.mapToScene(QPointF(element.x, element.y))
        self.viewport(target.x(), -target.y())
        self.assertEqual(self.c.document.selection, (first.id,))
        again = self.menu("编辑", "编辑选中文字…")
        self.assertEqual(again.findChild(QPlainTextEdit, "editableTextContent").toPlainText(), "春\n秋")
        self.assertEqual(again.findChild(QComboBox, "editableTextFamily").currentText(), "A211 Test Absent")
        direction = again.findChild(QComboBox, "editableTextDirection")
        direction.setCurrentIndex(direction.findData("vertical"))
        again.findChild(QLineEdit, "line_spacing_mm").setText("3")
        self.preview(again)
        self.click(self.button(again, "Ok"))
        revised, = self.c.document.drawing.entities
        self.assertEqual((revised.id, revised.layer), (first.id, first.layer))
        self.assertEqual((revised.geometry.direction, revised.geometry.line_spacing_mm), ("vertical", 3))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, (first,))

    def test_external_replacement_cancel_and_reaccept_current_only(self):
        original = self.c.document.drawing
        a = self.propose("甲")
        dialog = self.menu("编辑", "接回外部文字提案…")
        self.assertFalse(self.button(dialog, "Ok").isEnabled())
        b = self.propose("乙")
        self.assertNotEqual(a["text_preview_id"], b["text_preview_id"])
        self.preview(dialog)
        self.assertFalse(self.button(dialog, "Ok").isEnabled())
        self.click(self.button(dialog, "Cancel"))
        self.assertIs(self.c.document.drawing, original)
        self.assertEqual(self.c.review_editable_text_preview()["text_preview_id"], b["text_preview_id"])

        dialog = self.menu("编辑", "接回外部文字提案…")
        self.preview(dialog)
        self.click(self.button(dialog, "Cancel"))
        with self.assertRaises(WorkbenchError):
            self.c.review_editable_text_preview()
        self.assertIs(self.c.document.drawing, original)
        self.propose("另一份\n文本")
        dialog = self.menu("编辑", "接回外部文字提案…")
        self.assertIn("另一份\n文本", dialog.findChild(QLabel, "editableTextReview").text())
        self.preview(dialog)
        self.click(self.button(dialog, "Ok"))
        self.assertEqual(self.c.document.drawing.entities[0].geometry.text, "另一份\n文本")

    def test_context_invalidates_external_without_editing_original(self):
        line = self.c.create_line([0, 0], [0, 6], **self.c.guard())["entity_id"]
        self.c.select_entities([])
        original = self.c.document.drawing
        self.propose("不能陈旧确认")
        dialog = self.menu("编辑", "接回外部文字提案…")
        self.preview(dialog)
        self.c.select_entities([line])
        self.app.processEvents()
        self.assertIsNone(self.w._operation_form)
        self.assertIs(self.c.document.drawing, original)
        with self.assertRaises(WorkbenchError):
            self.c.review_editable_text_preview()
