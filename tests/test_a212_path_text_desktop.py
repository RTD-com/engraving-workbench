"""Desktop acceptance scripts for mouse-baseline selection, review and explicit outline copies."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialogButtonBox, QLabel, QLineEdit,
                               QPushButton)

from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from outline_support import OutlineTestCase


class PathTextDesktopTests(OutlineTestCase):
    def setUp(self):
        self.ws = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.win = WorkbenchWindow(self.ws)
        self.cmd = self.win.commands

        def close():
            self.win.hide()
            self.win.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(close)
        self.win.resize(1150, 780)
        self.win.show()
        self.app.processEvents()
        self.win.canvas.resetTransform()
        self.win.canvas.scale(7, 7)
        self.win.canvas.centerOn(QPointF())
        self.win.snap_enabled.setChecked(False)

        self.line = self.cmd.create_line([-24, -9], [24, -9], **self.cmd.guard())["entity_id"]
        self.cmd.select_entities([])
        spec = dict(anchor_mm=[-12, 10], text="O8", font_family=self.family, fallback_family=None,
                    direction="horizontal", height_mm=3.5, letter_spacing_mm=1.9, line_spacing_mm=0)
        proposal = self.cmd.preview_editable_text([], spec, self.cmd.document.selection_epoch,
                                                  **self.cmd.guard())
        self.text = self.cmd._confirm_editable_text(proposal["text_preview_id"])["entity_ids"][0]
        self.cmd.select_entities([])
        self.app.processEvents()

    def menu(self, label, title):
        bar = self.win.menuBar()
        top = next(action for action in bar.actions() if action.text() == label)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(top).center())
        self.app.processEvents()
        menu = top.menu()
        self.assertTrue(menu.isVisible())
        action = next(a for a in menu.actions() if a.text() == title)
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()
        return self.win._operation_form

    def click(self, widget):
        self.assertTrue(widget.isVisible() and widget.isEnabled())
        if isinstance(widget, QCheckBox):
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(8, widget.height() // 2))
        else:
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def viewport(self, scene_pos, modifiers=Qt.KeyboardModifier.NoModifier):
        pos = self.win.canvas.mapFromScene(scene_pos)
        self.assertTrue(self.win.canvas.viewport().rect().contains(pos))
        QTest.mouseClick(self.win.canvas.viewport(), Qt.MouseButton.LeftButton, modifiers, pos)
        self.app.processEvents()

    @staticmethod
    def button(dialog, name):
        return dialog.findChild(QDialogButtonBox).button(getattr(QDialogButtonBox.StandardButton, name))

    def preview(self, dialog):
        self.click(dialog.findChild(QPushButton, "commandPreview"))

    def pick_text(self):
        item = self.win.canvas.items_by_id[self.text]
        start = item.path().elementAt(0)
        self.viewport(item.mapToScene(QPointF(start.x, start.y)))
        self.assertEqual(self.cmd.document.selection, (self.text,))

    def external(self, action, layout=None):
        if not hasattr(self, "listener"):
            self.listener = LocalCommandServer(self.cmd, self.ws, self.win)
            self.addCleanup(self.listener.close)
        args = dict(**self.cmd.guard(), entity_ids=list(self.cmd.document.selection), action=action,
                    layout=layout, selection_epoch=self.cmd.document.selection_epoch)
        # Spawn a separate client process so Windows QLocalSocket I/O does not contend with the GUI thread.
        code = (
            "import asyncio, json, sys; from pathlib import Path; "
            "from engraving.mcp_bridge import make_server; "
            "ws, args = Path(sys.argv[1]), json.loads(sys.argv[2]); "
            "resp = asyncio.run(make_server(ws).call_tool('preview_path_text', args)); "
            "print(json.dumps(resp.structured_content, ensure_ascii=True))"
        )
        env = dict(os.environ)
        src_dir = str(Path(__file__).resolve().parents[1] / "src")
        env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [sys.executable, "-c", code, str(self.ws), json.dumps(args, ensure_ascii=True)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        deadline = monotonic() + 25
        while proc.poll() is None and monotonic() < deadline:
            self.app.processEvents()
            sleep(.002)
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
            self.fail("真实本机 IPC 请求未按时返回")
        stdout, stderr = proc.communicate()
        self.assertEqual(proc.returncode, 0, stderr or stdout)
        result = json.loads(stdout.strip().splitlines()[-1])
        self.assertTrue(result["ok"], result.get("error"))
        return result["result"]

    def test_mouse_pick_review_change_confirm_detach_and_undo(self):
        original = self.cmd.document.drawing
        self.pick_text()
        self.menu("绘制", "沿基线排字…")
        self.assertTrue(self.win.canvas.picking)
        self.viewport(QPointF(0, 9))  # CAD y=-9 in the viewport scene
        self.assertEqual(self.cmd.document.selection, (self.text, self.line))
        form = self.win._operation_form
        self.assertEqual(form.windowTitle(), "沿基线排字")
        self.assertFalse(self.button(form, "Ok").isEnabled())
        self.preview(form)
        self.assertIs(self.cmd.document.drawing, original)
        self.assertTrue(self.button(form, "Ok").isEnabled())
        self.click(form.findChild(QCheckBox, "pathTextReverse"))
        self.assertFalse(self.button(form, "Ok").isEnabled())
        form.findChild(QLineEdit, "pathTextDistance").setText("12.5")
        orientation = form.findChild(QComboBox, "pathTextOrientation")
        orientation.setCurrentIndex(orientation.findData("upright"))
        self.preview(form)
        self.assertIn(self.line, form.findChild(QLabel, "pathTextReport").text())
        self.click(self.button(form, "Ok"))
        row = self.cmd.get_entity(self.cmd.document.id, self.text)
        self.assertEqual((row["type"], row["text"], row["baseline_id"]), ("PATH_TEXT", "O8", self.line))
        self.assertEqual((row["layout"]["reverse"], row["layout"]["distance_mm"],
                          row["layout"]["orientation"]), (True, 12.5, "upright"))
        self.assertEqual(self.cmd.get_entity(self.cmd.document.id, self.line)["type"], "LINE")
        self.cmd.select_entities([self.text])
        form = self.menu("编辑", "解除文字基线关联…")
        self.preview(form)
        self.click(self.button(form, "Ok"))
        plain = self.cmd.get_entity(self.cmd.document.id, self.text)
        self.assertEqual((plain["type"], plain["anchor_mm"]), ("EDITABLE_TEXT", [-12., 10.]))
        self.cmd.undo(**self.cmd.guard())
        self.assertEqual(self.cmd.get_entity(self.cmd.document.id, self.text), row)

    def test_picker_cancel_keeps_master_and_selection(self):
        self.pick_text()
        previous = self.cmd.document.drawing
        self.menu("绘制", "沿基线排字…")
        self.click(self.win.findChild(QPushButton, "cancelPathTextPick"))
        self.assertIsNone(self.win._operation_form)
        self.assertFalse(self.win.canvas.picking)
        self.assertIs(self.cmd.document.drawing, previous)
        self.assertEqual(self.cmd.document.selection, (self.text,))

    def test_external_replace_cancel_then_explicit_outline_rights(self):
        self.cmd.select_entities([self.text, self.line])
        layout = dict(distance_mm=5., offset_mm=0., alignment="start", reverse=False, orientation="tangent")
        original = self.cmd.document.drawing
        a = self.external("bind", layout)
        form = self.menu("编辑", "接回外部沿线排字提案…")
        b = self.external("bind", {**layout, "offset_mm": 1.25})
        self.assertNotEqual(a["path_text_preview_id"], b["path_text_preview_id"])
        self.preview(form)
        self.assertFalse(self.button(form, "Ok").isEnabled())
        self.click(self.button(form, "Cancel"))
        self.assertEqual(self.cmd.review_path_text_preview()["path_text_preview_id"], b["path_text_preview_id"])
        form = self.menu("编辑", "接回外部沿线排字提案…")
        self.preview(form)
        self.click(self.button(form, "Cancel"))
        self.assertIs(self.cmd.document.drawing, original)
        with self.assertRaises(WorkbenchError):
            self.cmd.review_path_text_preview()

        self.external("bind", layout)
        form = self.menu("编辑", "接回外部沿线排字提案…")
        self.preview(form)
        self.click(self.button(form, "Ok"))
        self.cmd.select_entities([self.text])
        bound = self.cmd.document.drawing
        source = self.cmd.get_entity(self.cmd.document.id, self.text)
        before_ids = {e.id for e in bound.entities}
        response = self.external("outlines")
        self.assertEqual((response["preview"], response["preview_geometry"]), ([], "desktop_only"))
        self.assertGreater(len(self.cmd.review_path_text_preview()["preview"]), 1)
        form = self.menu("编辑", "接回外部沿线排字提案…")
        rights = form.findChild(QCheckBox, "pathTextOutlineRights")
        self.assertFalse(rights.isChecked() or rights.isEnabled())
        self.preview(form)
        self.click(self.button(form, "Ok"))
        self.assertIs(self.win._operation_form, form)
        self.assertIs(self.cmd.document.drawing, bound)
        self.click(rights)
        self.assertTrue(rights.isChecked())
        self.preview(form)
        self.assertFalse(rights.isChecked(), "重新预览不得继承之前的字体使用确认")
        self.click(rights)
        self.click(self.button(form, "Ok"))
        created = [e for e in self.cmd.document.drawing.entities if e.id not in before_ids]
        self.assertGreater(len(created), 1)  # O and 8 have independent counters
        self.assertTrue(all(e.as_dict()["type"] == "POLYLINE" for e in created))
        self.assertEqual(self.cmd.get_entity(self.cmd.document.id, self.text), source)
        self.cmd.undo(**self.cmd.guard())
        self.assertEqual(self.cmd.document.drawing, bound)
