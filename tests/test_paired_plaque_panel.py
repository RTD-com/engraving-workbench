"""Use the actual CAM menu, command guards, and Qt SVG renderer."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QElapsedTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from engraving.desktop import WorkbenchWindow
from engraving.paired_plaque_panel import MENU_TITLE
from test_capsule_layer_batch import DXF, PROJECT, independently_write_r12
from test_paired_plaque_review import B_LABEL, assert_svg, inputs
from test_paired_plaque_setup import RECIPE


class PairedPlaquePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate, message, timeout=3000):
        elapsed = QElapsedTimer()
        elapsed.start()
        while not predicate():
            if elapsed.elapsed() >= timeout:
                self.fail(message)
            QTest.qWait(10)

    def fixture(self, root):
        independently_write_r12(root / DXF)
        window = WorkbenchWindow(root)
        self.addCleanup(window.deleteLater)
        window.resize(1040, 700)
        window.show()
        cmd = window.commands
        window.load_dxf(root / DXF, cmd.guard(), source_unit="mm")
        cmd.save_project_as(root / PROJECT, **cmd.guard())
        jobs, _ = inputs()
        receipt = cmd.save_paired_plaque_setup(workspace=root, output_path=RECIPE, jobs=jobs, **cmd.guard())
        cmd.open_project(root / PROJECT, **cmd.guard())
        menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "加工")
        action = next(a for a in menu.actions() if a.text() == MENU_TITLE)
        action.trigger()
        self.wait_for(lambda: window._paired_plaque_dialog is not None and window._paired_plaque_dialog.isVisible(),
                      "加工菜单没有打开双木牌审图。")
        return window, action, window._paired_plaque_dialog, receipt["recipe_sha256"]

    def pick_file(self, dialog, path):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            dialog.choose_recipe()

    def pick_depths(self, dialog):
        self.assertFalse(dialog.render.isEnabled())
        self.assertTrue(all(box.currentIndex() == -1 for group in dialog.levels for box in group.values()))
        for i, group in enumerate(dialog.levels, 1):
            group["engraving"].setCurrentIndex(0)
            group["profile"].setCurrentIndex(i)
        self.assertTrue(dialog.render.isEnabled())

    def assert_empty(self, dialog, *, verified=False):
        self.assertFalse(dialog.tabs.isTabEnabled(1))
        self.assertFalse(dialog.view.renderer().isValid())
        if not verified:
            self.assertIsNone(dialog.verified)
            self.assertFalse(dialog.render.isEnabled())
            self.assertTrue(all(not box.count() for group in dialog.levels for box in group.values()))

    def test_menu_renders_exact_four_panels_at_wide_and_narrow_sizes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, action, d, digest = self.fixture(root)
            cmd = w.commands
            state = cmd.get_document()
            files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
            self.assertEqual(cmd.document.selection, ())
            self.assert_empty(d)
            self.pick_file(d, root / RECIPE)
            self.assertFalse(d.verify.isEnabled())
            self.assertEqual(d.sha.text(), "")
            d.sha.setText(digest)
            self.assertTrue(d.verify.isEnabled())
            with patch.object(cmd,"inspect_saved_paired_plaque_setup",
                              wraps=cmd.inspect_saved_paired_plaque_setup) as inspect:
                d.verify.click()
            self.assertEqual(inspect.call_args.kwargs["expected_sha256"], digest)
            self.assertEqual([label.text() for label in d.names], ["工件 1 · A 木牌", "工件 2 · "+B_LABEL])
            self.assertEqual(d.names[1].textFormat().name, "PlainText")
            self.assertEqual([d.levels[0]["profile"].itemText(i) for i in range(3)], ["-1 mm","-2 mm","-2.5 mm"])
            self.assertEqual([d.levels[1]["profile"].itemText(i) for i in range(3)], ["-0.75 mm","-1.5 mm","-2.25 mm"])
            self.pick_depths(d)
            args = dict(workspace=root,path=RECIPE,expected_sha256=digest,**cmd.guard(),selections=[
                {"label":"A 木牌","engraving_level_index":0,"profile_level_index":1},
                {"label":B_LABEL,"engraving_level_index":0,"profile_level_index":2},
            ])
            expected = cmd.render_paired_plaque_setup_review(**args)
            assert_svg(self,expected,["A 木牌",B_LABEL])
            with patch.object(d.view,"load",wraps=d.view.load) as actual_load:
                d.render.click()
                self.wait_for(lambda: d.tabs.currentIndex() == 1 and d.view.renderer().isValid(),
                              d.status.text())
                self.assertEqual(bytes(actual_load.call_args.args[0]), expected["svg"].encode("utf-8"))
                self.assertEqual(d.view.renderer().defaultSize().toTuple(), (1040,950))
                count = actual_load.call_count
                notes, = cmd.list_entities(layer="Notes", **cmd.guard())["entities"]
                cmd.select_entities([notes["id"]])
                cmd.select_entities([])
                action.trigger()
                self.assertIs(w._paired_plaque_dialog,d)
                self.assertEqual(actual_load.call_count,count)
                self.assertEqual(d.tabs.currentIndex(),1)
                for width,height in ((920,710),(405,330)):
                    d.resize(width,height)
                    self.wait_for(lambda: d.width() >= width and d.height() >= height and d.view.isVisible(),
                                  "转到目标窗口尺寸时没有显示审图窗格。")
                    self.assertTrue(d.view.renderer().isValid())
                    self.assertFalse(d.view.grab().isNull())
                    self.assertEqual(d.view.renderer().defaultSize().toTuple(), (1040,950))
            self.assertEqual(cmd.get_document(), state)
            self.assertEqual(cmd.document.selection, ())
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"],[])
            self.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},files)
            d.close()
            w.hide()

    def test_depth_cancel_bad_digest_file_watcher_and_reopen_clear_stale_sheet(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, action, d, digest = self.fixture(root)
            cmd = w.commands
            file = root / RECIPE
            raw = file.read_bytes()
            self.pick_file(d,file)
            d.sha.setText("0"*64)
            d.verify.click()
            self.assert_empty(d)
            self.assertIn("摘要",d.status.text())
            d.sha.setText(digest)

            def generate():
                d.verify.click()
                self.pick_depths(d)
                d.render.click()
                self.wait_for(lambda: d.tabs.currentIndex() == 1 and d.view.renderer().isValid(), d.status.text())

            generate()
            with patch.object(QFileDialog,"getOpenFileName",return_value=("","")):
                d.choose_recipe()
            self.assertEqual(d.tabs.currentIndex(),1)
            self.assertTrue(d.view.renderer().isValid())
            d.levels[1]["profile"].setCurrentIndex(1)
            self.assert_empty(d, verified=True)
            d.render.click()
            self.assertTrue(d.view.renderer().isValid())
            file.write_bytes(raw+b" ")
            self.wait_for(lambda: not d.tabs.isTabEnabled(1) and d.verified is None,
                          "配方改变后旧审图未清除。")
            self.assert_empty(d)
            file.write_bytes(raw)
            generate()

            # Changing a bound layer while the dialog is open clears it even
            # when the selected object list is unchanged.
            cmd.update_layer("B_HalfArc", frozen=True, **cmd.guard())
            self.assert_empty(d)
            d.verify.click()
            self.assert_empty(d)
            self.assertIn("图层",d.status.text())
            cmd.undo(**cmd.guard())
            generate()
            cmd.open_project(root / PROJECT, **cmd.guard())
            self.assert_empty(d)
            generate()
            d.close()
            self.assertIsNone(w._paired_plaque_dialog)
            action.trigger()
            reopened = w._paired_plaque_dialog
            self.assertIsNot(d,reopened)
            self.assert_empty(reopened)
            self.assertEqual((reopened.path.text(), reopened.sha.text()),("",""))
            reopened.close()
            w.hide()

    def test_second_plaque_mismatch_and_during_compute_parameter_race_show_no_partial_result(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, _, d, digest = self.fixture(root)
            cmd = w.commands
            paths = {file.name:file.read_bytes() for file in root.iterdir() if file.is_file()}
            self.pick_file(d,root / RECIPE)
            d.sha.setText(digest)
            d.verify.click()
            self.pick_depths(d)
            render = cmd.render_paired_plaque_setup_review

            def change_then_restore(**kwargs):
                result = render(**kwargs)
                d.sha.setText("f"*64)
                d.sha.setText(digest)
                return result

            with patch.object(cmd,"render_paired_plaque_setup_review",side_effect=change_then_restore):
                d.render.click()
            self.assert_empty(d)
            d.verify.click()
            self.pick_depths(d)
            d.render.click()
            self.assertTrue(d.view.renderer().isValid())
            line, = cmd.list_entities(layer="B_Stroke", **cmd.guard())["entities"]
            cmd.move_entities([line["id"]], [.25,0], **cmd.guard())
            self.assert_empty(d)
            d.verify.click()
            self.assert_empty(d)
            self.assertIn("工件 2", d.status.text())
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"],[])
            self.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},paths)
            d.close()
            w.hide()
