"""Qt handoff: real menus, staged design, paper proof and current-window approvals."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QComboBox, QDialogButtonBox, QFileDialog, QLineEdit,
                               QPlainTextEdit, QPushButton, QSpinBox, QTextBrowser)

from engraving.canvas import Canvas
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError


class ArtworkPanelTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ws = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(self.ws)
        self.w.resize(1120, 760)
        self.w.show()
        self.c = self.w.commands
        self.doc = self.c.document
        self.app.processEvents()

        def dispose():
            if self.w._operation_form:
                self.w._operation_form.reject()
            self.w.hide()
            self.w.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(dispose)

    def click(self, w):
        self.assertTrue(w is not None and w.isVisible() and w.isEnabled())
        QTest.mouseClick(w, Qt.MouseButton.LeftButton, pos=w.rect().center())
        self.app.processEvents()

    def menu(self, key):
        bar = self.w.menuBar()
        top = next(a for a in bar.actions() if a.text() == ("编辑" if key.startswith("edit.") else "文件"))
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(top).center())
        self.app.processEvents()
        menu = top.menu()
        self.assertTrue(menu.isVisible())
        if key != "file.paper.preview":
            submenu = next(a for a in menu.actions() if a.text() == ("批量文字" if key.startswith("edit.") else "用户图库"))
            pos = menu.actionGeometry(submenu).center()
            self.app.sendEvent(menu, QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), QPointF(menu.mapToGlobal(pos)),
                               Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            menu = submenu.menu()
            for _ in range(40):
                if menu.isVisible():
                    break
                QTest.qWait(25)
            self.assertTrue(menu.isVisible())
        a = next(a for a in menu.actions() if a.property("catalogEntryId") == key)
        self.assertTrue(a.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(a).center())
        self.app.processEvents()
        self.assertIsNotNone(self.w._operation_form)
        return self.w._operation_form

    @staticmethod
    def button(f, name):
        return f.findChild(QDialogButtonBox).button(getattr(QDialogButtonBox.StandardButton, name))

    @staticmethod
    def field(f, key, value):
        f.findChild(QLineEdit, "artwork" + key).setText(str(value))

    @staticmethod
    def point(f, caption, x, y):
        for axis, value in (("X", x), ("Y", y)):
            next(w for w in f.findChildren(QLineEdit) if w.accessibleName() == f"{caption} {axis} (mm)").setText(str(value))

    def preview(self, f):
        self.click(f.findChild(QPushButton, "commandPreview"))

    def report(self, f):
        return f.findChild(QTextBrowser, "artworkReport").toPlainText()

    def create_text(self, text, x=0):
        self.c.select_entities([])
        spec = dict(anchor_mm=[x, 3.], text=text, font_family="A216 Synthetic Absent", fallback_family=None,
                    direction="horizontal", height_mm=3., letter_spacing_mm=0., line_spacing_mm=0.)
        t = self.c.preview_editable_text([], spec, self.doc.selection_epoch, **self.c.guard())
        return self.c._confirm_editable_text(t["text_preview_id"])["entity_ids"][0]

    def capture(self, name, anchor=(0, 0)):
        f = self.menu("file.artwork.capture")
        self.field(f, "Name", name)
        self.point(f, "模板基点", *anchor)
        self.preview(f)
        self.click(self.button(f, "Ok"))

    def test_mouse_capture_cancel_and_place_independent_copy(self):
        line = self.c.create_line((1, 2), (5, 7), **self.c.guard())["entity_id"]
        self.c.select_entities([])
        self.w.canvas.set_layout_frame((-10, -10), (10, 10))
        self.w.canvas.fit_all()
        view = self.w.canvas
        a, b = [view.mapFromScene(p) for p in (QPointF(-1, -9), QPointF(7, 0))]
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=a)
        QTest.mouseMove(view.viewport(), b)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=b)
        self.app.processEvents()
        self.assertEqual(self.doc.selection, (line,))
        original, revision = self.doc.drawing, self.doc.revision
        self.capture("折线", anchor=(1, 2))
        self.assertIs(self.doc.drawing, original)
        self.assertEqual(self.doc.revision, revision)
        self.c.select_entities([])
        f = self.menu("file.artwork.insert")
        self.assertFalse(self.button(f, "Ok").isEnabled())
        self.point(f, "插入位置", 20, 30)
        self.preview(f)
        self.assertTrue(f.findChild(Canvas, "artworkProof").isVisible())
        self.assertIs(self.doc.drawing, original)
        self.point(f, "插入位置", -1, -2)
        self.assertFalse(self.button(f, "Ok").isEnabled())
        self.assertFalse(f.findChild(Canvas, "artworkProof").isVisible())
        self.click(self.button(f, "Cancel"))
        self.assertIs(self.doc.drawing, original)
        f = self.menu("file.artwork.insert")
        self.point(f, "插入位置", 12, 4)
        self.preview(f)
        self.click(self.button(f, "Ok"))
        new = self.doc.drawing.entities[-1]
        self.assertNotEqual(new.id, line)
        self.assertEqual((new.geometry.start, new.geometry.end), ((12., 4.), (16., 9.)))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.doc.drawing, original)

    def test_ordered_number_and_literal_replace_cancel(self):
        a, b = self.create_text("Door"), self.create_text("Window", 33)
        self.c.select_entities([b, a])
        original = self.doc.drawing
        f = self.menu("edit.artwork.number_selection")
        self.field(f, "Template", "Room-${no}")
        self.field(f, "Start", "8")
        self.preview(f)
        review = self.report(f)
        self.assertLess(review.index("Window"), review.index("Door"))
        self.assertIn("Room-008", review)
        self.assertIn("Room-009", review)
        self.assertIs(self.doc.drawing, original)
        self.click(self.button(f, "Ok"))
        self.assertEqual({e.id: e.geometry.text for e in self.doc.drawing.entities}, {a: "Room-009", b: "Room-008"})
        original = self.doc.drawing
        f = self.menu("edit.artwork.replace")
        self.field(f, "Find", "Room")
        self.field(f, "Replacement", "<b>Wing</b>")
        self.preview(f)
        self.assertIn("<b>Wing</b>-008", self.report(f))
        self.click(self.button(f, "Cancel"))
        self.assertIs(self.doc.drawing, original)

    def test_grid_table_values_keep_zeros_and_do_not_mutate_template(self):
        key = self.create_text("${no} / ${name}", 4)
        self.c.select_entities([key])
        self.capture("铭牌", anchor=(4, 3))
        self.c.select_entities([])
        f = self.menu("file.artwork.serial")
        self.point(f, "插入位置", 10, -7)
        arrangement = f.findChild(QComboBox, "artworkArrangement")
        arrangement.setCurrentIndex(arrangement.findData("row_major"))
        f.findChild(QSpinBox, "artworkGridSpan").setValue(2)
        self.field(f, "StepX", 20)
        self.field(f, "StepY", 8)
        source = f.findChild(QComboBox, "artworkRowSource")
        source.setCurrentIndex(source.findData("rows"))
        f.findChild(QPlainTextEdit, "artworkRows").setPlainText("no\tname\n007\tMap\n015\tDesk\n000\tGate")
        self.preview(f)
        self.assertIn("000 / Gate", self.report(f))
        self.click(self.button(f, "Ok"))
        result = [(e.geometry.anchor_mm, e.geometry.text) for e in self.doc.drawing.entities]
        self.assertEqual(result, [((4, 3), "${no} / ${name}"), ((10, -7), "007 / Map"),
                                  ((30, -7), "015 / Desk"), ((10, 1), "000 / Gate")])

    def test_readonly_paper_clipping_and_scale_change(self):
        key = self.c.create_line((0, 0), (54, 20), **self.c.guard())["entity_id"]
        self.c.select_entities([key])
        original, rev = self.doc.drawing, self.doc.revision
        f = self.menu("file.paper.preview")
        self.field(f, "Page宽", 62)
        self.field(f, "Page高", 50)
        self.preview(f)
        self.assertIn("裁切", self.report(f))
        self.field(f, "Scale", 2)
        self.assertEqual(self.report(f), "")
        self.preview(f)
        self.assertIn("1:2", self.report(f))
        self.click(self.button(f, "Ok"))
        self.assertIs(self.doc.drawing, original)
        self.assertEqual(self.doc.revision, rev)
        self.assertEqual(self.doc.selection, (key,))

    def test_explicit_local_template_read_and_write(self):
        key = self.c.create_line((2, 0), (6, 2), **self.c.guard())["entity_id"]
        self.c.select_entities([key])
        self.capture("样线")
        original, rev = self.doc.drawing, self.doc.revision
        path = self.ws / "owned.motif.cad.json"

        def choose(f, save):
            method = "getSaveFileName" if save else "getOpenFileName"
            text = "选择另存位置…" if save else "选择模板文件…"
            with patch.object(QFileDialog, method, return_value=(str(path), "*.cad.json")):
                self.click(next(w for w in f.findChildren(QPushButton) if w.text() == text))

        for keep in (False, True):
            f = self.menu("file.artwork.export")
            choose(f, True)
            self.preview(f)
            self.assertFalse(path.exists())
            self.click(self.button(f, "Ok" if keep else "Cancel"))
        self.assertTrue(path.is_file())
        raw = path.read_bytes()
        f = self.menu("file.artwork.export")
        choose(f, True)
        self.preview(f)
        self.click(self.button(f, "Ok"))
        self.assertEqual(path.read_bytes(), raw)
        self.assertIs(self.w._operation_form, f)
        self.click(self.button(f, "Cancel"))
        f = self.menu("file.artwork.import")
        self.field(f, "Name", "第二份")
        choose(f, False)
        self.preview(f)
        self.assertEqual([e["name"] for e in self.c.list_artwork_library(**self.c.guard())["entries"]], ["样线"])
        self.click(self.button(f, "Ok"))
        self.assertEqual([e["name"] for e in self.c.list_artwork_library(**self.c.guard())["entries"]], ["样线", "第二份"])
        self.assertIs(self.doc.drawing, original)
        self.assertEqual(self.doc.revision, rev)

    def test_external_replacement_stale_form_cannot_drop_successor(self):
        import json
        import os
        import subprocess
        import sys
        from time import monotonic, sleep
        from engraving.local_ipc import LocalCommandServer

        key = self.create_text("Head")
        self.c.select_entities([key])
        original = self.doc.drawing
        listener = LocalCommandServer(self.c, self.ws, self.w)
        self.addCleanup(listener.close)

        def proposal(value):
            args = dict(**self.c.guard(), entity_ids=[key], action="replace", selection_epoch=self.doc.selection_epoch,
                        specification={"find": "Head", "replacement": value})
            code = (
                "import asyncio, json, sys; from pathlib import Path; "
                "from engraving.mcp_bridge import make_server; "
                "ws, args = Path(sys.argv[1]), json.loads(sys.argv[2]); "
                "resp = asyncio.run(make_server(ws).call_tool('preview_artwork_library', args)); "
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
                self.fail("本机 MCP/Qt 请求超时")
            stdout, stderr = proc.communicate()
            self.assertEqual(proc.returncode, 0, stderr or stdout)
            envelope = json.loads(stdout.strip().splitlines()[-1])
            self.assertTrue(envelope["ok"], envelope.get("error"))
            return envelope["result"]

        a = proposal("One")
        f = self.menu("edit.artwork.review")
        self.preview(f)
        b = proposal("Two")
        self.assertNotEqual(a["artwork_preview_id"], b["artwork_preview_id"])
        self.click(self.button(f, "Ok"))
        self.assertIs(self.doc.drawing, original)
        self.assertFalse(self.button(f, "Ok").isEnabled())
        self.click(self.button(f, "Cancel"))
        self.assertEqual(self.c.review_artwork_library_preview()["artwork_preview_id"], b["artwork_preview_id"])
        f = self.menu("edit.artwork.review")
        self.preview(f)
        self.assertIn("Two", self.report(f))
        self.click(self.button(f, "Ok"))
        self.assertEqual(self.doc.drawing.entities[0].geometry.text, "Two")
        with self.assertRaises(WorkbenchError):
            self.c.review_artwork_library_preview()
