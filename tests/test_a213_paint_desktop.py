"""Synthetic A-213 Qt, real menu/selection and SDK-to-local-socket review cases."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest import TestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLabel,
                               QLineEdit, QPushButton, QSpinBox)

from engraving.canvas import Canvas
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer


class DesignPaintDesktopTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ws = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(self.ws)
        self.c = self.w.commands

        def dispose():
            if self.w._operation_form is not None:
                self.w._operation_form.reject()
            self.w.hide()
            self.w.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(dispose)
        self.w.resize(1150, 760)
        self.w.show()
        self.ids = [self.c.create_circle((0, 0), r, **self.c.guard())["entity_id"] for r in (12, 4)]
        self.c.select_entities([])
        self.w.canvas.set_layout_frame((-30, -20), (30, 20))
        self.w.canvas.fit_all()
        self.app.processEvents()

    def menu(self, external=False):
        bar = self.w.menuBar()
        top = next(a for a in bar.actions() if a.text() == "编辑")
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(top).center())
        self.app.processEvents()
        menu = top.menu()
        entry = "edit.design_paint.review" if external else "edit.design_paint.style"
        action = next(a for a in menu.actions() if a.property("catalogEntryId") == entry)
        self.assertTrue(menu.isVisible() and action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()
        return self.w._operation_form

    def click(self, widget):
        self.assertTrue(widget.isVisible() and widget.isEnabled())
        pos = QPoint(7, widget.height() // 2) if isinstance(widget, QCheckBox) else widget.rect().center()
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=pos)
        self.app.processEvents()

    @staticmethod
    def button(form, name):
        return form.findChild(QDialogButtonBox).button(getattr(QDialogButtonBox.StandardButton, name))

    def preview(self, form):
        self.click(form.findChild(QPushButton, "commandPreview"))

    def select_rings_by_mouse(self):
        view = self.w.canvas
        a, b = [view.mapFromScene(QPointF(x, y)) for x, y in ((-15, -15), (15, 15))]
        self.assertTrue(all(view.viewport().rect().contains(p) for p in (a, b)))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=a)
        QTest.mouseMove(view.viewport(), b)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=b)
        self.app.processEvents()
        self.assertEqual(self.c.document.selection, tuple(self.ids))

    def style(self, form, opacity=37):
        for name, rgb in (("designFill", "#2A9364"), ("designStroke", "#B35229")):
            self.click(form.findChild(QCheckBox, name + "Enabled"))
            form.findChild(QLineEdit, name + "RGB").setText(rgb)
        form.findChild(QSpinBox, "designPaintOpacity").setValue(opacity)

    def external(self, action, spec):
        if not hasattr(self, "listener"):
            self.listener = LocalCommandServer(self.c, self.ws, self.w)
            self.addCleanup(self.listener.close)
        args = dict(**self.c.guard(), entity_ids=list(self.c.document.selection), action=action,
                    specification=spec, selection_epoch=self.c.document.selection_epoch)
        # Spawn a separate client process so Windows QLocalSocket I/O does not contend with the GUI thread.
        code = (
            "import asyncio, json, sys; from pathlib import Path; "
            "from engraving.mcp_bridge import make_server; "
            "ws, args = Path(sys.argv[1]), json.loads(sys.argv[2]); "
            "reply = asyncio.run(make_server(ws).call_tool('preview_design_paint', args)); "
            "print(json.dumps(reply.structured_content, ensure_ascii=True))"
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
            self.fail("本机 SDK/IPC 请求超时")
        stdout, stderr = proc.communicate()
        self.assertEqual(proc.returncode, 0, stderr or stdout)
        data = json.loads(stdout.strip().splitlines()[-1])
        self.assertTrue(data["ok"], data.get("error"))
        return data["result"]

    def test_mouse_multiring_colour_proof_cancel_commit_and_undo(self):
        self.select_rings_by_mouse()
        original = self.c.document.drawing
        revision = self.c.document.revision
        form = self.menu()
        self.assertFalse(self.button(form, "Ok").isEnabled())
        self.style(form)
        self.preview(form)
        proof = form.findChild(Canvas, "designPaintProof")
        self.assertTrue(proof.isVisible())
        self.assertIs(self.c.document.drawing, original)
        self.assertEqual(self.c.document.revision, revision)
        self.assertEqual(self.c.document.selection, tuple(self.ids))
        self.assertFalse(proof.scene().selectedItems())
        owner = proof.items_by_id[self.ids[0]]
        self.assertFalse(owner.shape().contains(QPointF(0, 0)), "中孔不能变成实心预览")
        self.assertTrue(owner.shape().contains(QPointF(8, 0)))
        self.assertIn("#2A9364", form.findChild(QLabel, "designPaintReport").text())
        form.findChild(QSpinBox, "designPaintOpacity").setValue(52)
        self.assertFalse(self.button(form, "Ok").isEnabled())
        self.assertFalse(proof.isVisible())
        self.click(self.button(form, "Cancel"))
        self.assertIs(self.c.document.drawing, original)
        with self.assertRaises(WorkbenchError):
            self.c.review_design_paint_preview()

        form = self.menu()
        self.style(form, 52)
        self.preview(form)
        self.click(self.button(form, "Ok"))
        painted = self.c.document.drawing
        self.assertEqual(len(painted.design_paints), 1)
        style = painted.design_paints[0]
        self.assertEqual((style.ids, style.fill_rgb, style.stroke_rgb, style.opacity),
                         (tuple(self.ids), "#2A9364", "#B35229", 52))
        self.assertEqual((original.entities, original.layers), (painted.entities, painted.layers))
        self.assertEqual(self.c.document.revision, revision + 1)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, original)
        self.c.redo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, painted)

    def test_external_replacement_stale_form_cannot_commit_or_cancel_successor(self):
        self.c.select_entities(self.ids)
        original = self.c.document.drawing
        spec = dict(fill_rgb="#B47720", stroke_rgb=None, stroke_visible=True, opacity=76)
        a = self.external("apply", spec)
        form = self.menu(external=True)
        self.preview(form)
        b = self.external("apply", {**spec, "opacity": 42})
        self.assertNotEqual(a["design_paint_preview_id"], b["design_paint_preview_id"])
        self.click(self.button(form, "Ok"))
        self.assertIs(self.w._operation_form, form)
        self.assertFalse(self.button(form, "Ok").isEnabled())
        self.assertIs(self.c.document.drawing, original)
        self.click(self.button(form, "Cancel"))
        self.assertEqual(self.c.review_design_paint_preview()["design_paint_preview_id"], b["design_paint_preview_id"])
        form = self.menu(external=True)
        self.preview(form)
        self.assertIn("42%", form.findChild(QLabel, "designPaintReport").text().replace("％", "%"))
        self.click(self.button(form, "Ok"))
        self.assertEqual(self.c.document.drawing.design_paints[0].opacity, 42)
        self.assertEqual(self.c.document.selection, tuple(self.ids))
        with self.assertRaises(WorkbenchError):
            self.c.review_design_paint_preview()

    def test_stack_actions_reorder_only_styles_then_clear(self):
        # Separate groups also exercise the selected style's defaults when reopening the panel.
        for key in self.ids:
            self.c.select_entities([key])
            form = self.menu()
            self.click(form.findChild(QCheckBox, "designFillEnabled"))
            self.preview(form)
            self.click(self.button(form, "Ok"))
        c = self.c
        source = c.document.drawing
        for action, key, expected in (("back", self.ids[1], self.ids[::-1]),
                                      ("front", self.ids[1], self.ids),
                                      ("clear", self.ids[0], self.ids[1:])):
            c.select_entities([key])
            form = self.menu()
            combo = form.findChild(QComboBox, "designPaintAction")
            combo.setCurrentIndex(combo.findData(action))
            self.assertFalse(form.findChild(QSpinBox, "designPaintOpacity").isVisible())
            self.preview(form)
            self.click(self.button(form, "Ok"))
            self.assertEqual(c.document.drawing.entities, source.entities)
            self.assertEqual([p.ids[0] for p in c.document.drawing.design_paints], expected)

    def test_open_line_fill_fails_then_contour_only_colour_allowed(self):
        key = self.c.create_line((15, -5), (25, 5), **self.c.guard())["entity_id"]
        self.c.select_entities([key])
        original = self.c.document.drawing
        form = self.menu()
        self.style(form)
        self.preview(form)
        self.assertFalse(self.button(form, "Ok").isEnabled())
        self.assertIs(self.c.document.drawing, original)
        self.click(form.findChild(QCheckBox, "designFillEnabled"))
        self.preview(form)
        self.click(self.button(form, "Ok"))
        style = self.c.document.drawing.design_paints[0]
        self.assertEqual((style.fill_rgb, style.stroke_rgb, style.ids), (None, "#B35229", (key,)))
