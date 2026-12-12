"""Exercise the real CAM menu with two explicitly trusted offline files."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QElapsedTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from engraving.desktop import WorkbenchWindow
from engraving.paired_plaque_check_panel import MENU_TITLE
from test_capsule_layer_batch import DXF, PROJECT, independently_write_r12, setup_jobs
from test_paired_plaque_check import CHECK
from test_paired_plaque_setup import RECIPE

B_LABEL = "B <木牌> & 校对"


class PairedPlaqueCheckPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate, message, timeout=3000):
        elapsed = QElapsedTimer()
        elapsed.start()
        while not predicate():
            if elapsed.elapsed() > timeout:
                self.fail(message)
            QTest.qWait(10)

    def fixture(self, root):
        independently_write_r12(root / DXF, second_line_y=0)
        w = WorkbenchWindow(root)
        self.addCleanup(w.deleteLater)
        w.resize(1040, 700)
        w.show()
        cmd = w.commands
        w.load_dxf(root / DXF, cmd.guard(), source_unit="mm")
        cmd.save_project_as(root / PROJECT, **cmd.guard())
        jobs = setup_jobs()
        jobs[1]["label"] = B_LABEL
        recipe = cmd.save_paired_plaque_setup(workspace=root, output_path=RECIPE, jobs=jobs, **cmd.guard())
        rs = recipe["recipe_sha256"]
        report = cmd.save_paired_plaque_check(workspace=root, path=RECIPE, expected_sha256=rs,
                                              output_path=CHECK, **cmd.guard())
        # The underlying previous-batch fixture independently asserts all
        # Z and numeric bounds. This entry preserves a literal label in Qt.
        raw = (root / CHECK).read_bytes()
        self.assertEqual(report["sha256"], sha256(raw).hexdigest())
        self.assertEqual(json.loads(raw)["jobs"][1]["label"], B_LABEL)
        cmd.open_project(root / PROJECT, **cmd.guard())
        menu = next(a.menu() for a in w.menuBar().actions() if a.text() == "加工")
        action = next(a for a in menu.actions() if a.text() == MENU_TITLE)
        action.trigger()
        self.wait_for(lambda: w._paired_plaque_check_dialog is not None and w._paired_plaque_check_dialog.isVisible(),
                      "加工菜单没有打开交接清单复核窗口。")
        return w, action, w._paired_plaque_check_dialog, {"check":report["sha256"], "recipe":rs}

    @staticmethod
    def choose(dialog, key, path):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            dialog.choices[key].click()

    def fill(self, d, root, digests):
        self.choose(d, "check", root / CHECK)
        self.choose(d, "recipe", root / RECIPE)
        for key, value in digests.items():
            d.digests[key].setText(value)
        self.assertTrue(d.verify.isEnabled())

    def assert_empty(self, dialog):
        self.assertIsNone(dialog.verified)
        self.assertFalse(any(r.text() or r.isVisible() for r in dialog.result_rows))
        self.assertFalse(dialog.watcher.files())

    def assert_success(self, dialog):
        self.assertIsNotNone(dialog.verified)
        self.assertIn("未做实机验证", dialog.status.text())
        self.assertEqual([x.text() for x in dialog.result_rows], [
            "工件 1 · A 木牌：刻纹 1 层；孔与外形 3 层",
            f"工件 2 · {B_LABEL}：刻纹 1 层；孔与外形 3 层",
        ])
        self.assertTrue(all(x.isVisible() and x.textFormat() == Qt.TextFormat.PlainText for x in dialog.result_rows))
        self.assertEqual(len(dialog.watcher.files()), 2)

    def test_real_cam_menu_two_explicit_hashes_and_results_at_wide_and_narrow_sizes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, action, d, trusted = self.fixture(root)
            cmd = w.commands
            current = cmd.get_document()
            files = {p: p.read_bytes() for p in root.iterdir()}
            self.assert_empty(d)
            self.assertFalse(d.verify.isEnabled())
            self.choose(d,"check",root / CHECK)
            self.choose(d,"recipe",root / RECIPE)
            self.assertEqual([f.text() for f in d.digests.values()], ["",""])
            d.digests["check"].setText(trusted["check"])
            self.assertFalse(d.verify.isEnabled())
            d.digests["recipe"].setText(trusted["recipe"]+"0")
            self.assertFalse(d.verify.isEnabled())
            d.digests["recipe"].setText(trusted["recipe"])
            with patch.object(cmd, "verify_saved_paired_plaque_check", wraps=cmd.verify_saved_paired_plaque_check) as tool:
                QTest.mouseClick(d.verify, Qt.MouseButton.LeftButton)
            tool.assert_called_once_with(workspace=root, path=CHECK, expected_sha256=trusted["check"],
                                         recipe_path=RECIPE, expected_recipe_sha256=trusted["recipe"], **cmd.guard())
            self.assert_success(d)
            current_stamp = d.verified
            for key in ("check","recipe"):
                self.choose(d,key,"")
                self.assertEqual(d.verified, current_stamp)
                self.assert_success(d)
            notes, = cmd.list_entities(layer="Notes", **cmd.guard())["entities"]
            for selection in ([notes["id"]], []):
                cmd.select_entities(selection)
                self.assertEqual(d.verified,current_stamp)
                self.assert_success(d)
            action.trigger()
            self.assertIs(w._paired_plaque_check_dialog,d)
            for width,height in ((920,690),(405,350)):
                d.resize(width,height)
                self.wait_for(lambda: (d.width(),d.height()) == (width,height),
                              "复核窗口未采用预期宽窄尺寸。")
                self.assert_success(d)
                d.scroll.ensureWidgetVisible(d.result_rows[1])
                self.assertFalse(d.grab().isNull())
                self.assertEqual(d.scroll.horizontalScrollBar().maximum(), 0)
            self.assertEqual(cmd.get_document(),current)
            self.assertEqual(cmd.document.selection,())
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"],[])
            self.assertEqual({p:p.read_bytes() for p in root.iterdir()},files)
            d.close()
            self.assertIsNone(w._paired_plaque_check_dialog)
            action.trigger()
            new = w._paired_plaque_check_dialog
            self.assertIsNot(new,d)
            self.assert_empty(new)
            self.assertTrue(all(not field.text() for field in (*new.paths.values(), *new.digests.values())))
            new.close()
            w.hide()

    def test_reject_bad_hash_outside_and_same_final_depth_with_exact_error_location(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, _, d, trusted = self.fixture(root)
            cmd = w.commands
            self.fill(d,root,trusted)
            d.digests["recipe"].setText("0"*64)
            d.verify.click()
            self.assert_empty(d)
            self.assertIn("配方字节与可信摘要不符",d.status.text())
            d.digests["recipe"].setText(trusted["recipe"])
            d.digests["check"].setText("f"*64)
            d.verify.click()
            self.assert_empty(d)
            self.assertIn("清单字节与原可信摘要不符",d.status.text())
            d.digests["check"].setText(trusted["check"])
            d.verify.click()
            self.assert_success(d)
            self.choose(d,"check",root / "outside" / CHECK)
            self.assert_empty(d)
            self.assertIn("工作区顶层",d.status.text())

            specimen = root / ("other." + CHECK)
            data = json.loads((root / CHECK).read_bytes())
            levels = data["jobs"][1]["stages"][1]["levels"]
            self.assertEqual([row["z_mm"] for row in levels], [-.75,-1.5,-2.25])
            levels[0]["z_mm"], levels[1]["z_mm"] = -.9,-1.8
            specimen.write_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))
            self.choose(d,"check",specimen)
            self.assertFalse(d.verify.isEnabled())
            self.assertEqual(d.digests["check"].text(),"")
            d.digests["check"].setText(sha256(specimen.read_bytes()).hexdigest())
            untouched = {p:p.read_bytes() for p in root.iterdir()}
            current = cmd.get_document()
            d.verify.click()
            self.assert_empty(d)
            for part in ("工件 2", B_LABEL, "holes_and_outer_profile", "第 1 层", "z_mm"):
                self.assertIn(part,d.status.text())
            self.assertEqual(cmd.get_document(),current)
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"],[])
            self.assertEqual({p:p.read_bytes() for p in root.iterdir()},untouched)
            d.close()
            w.hide()

    def test_both_file_watches_and_cad_or_input_races_clear_old_success(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, _, d, trusted = self.fixture(root)
            cmd = w.commands
            self.fill(d,root,trusted)
            for file in (root / CHECK, root / RECIPE):
                d.verify.click()
                self.assert_success(d)
                raw = file.read_bytes()
                file.write_bytes(raw+b" ")
                self.wait_for(lambda: d.verified is None, f"{file.name} 改变后没有清掉复核状态。")
                self.assert_empty(d)
                file.write_bytes(raw)

            verify = cmd.verify_saved_paired_plaque_check
            original = {p:p.read_bytes() for p in root.iterdir()}
            for race in ("check", "recipe", "geometry", "file replaced by identical bytes", "file after verification"):
                with self.subTest(race=race):
                    d.verify.click()
                    self.assert_success(d)

                    changed_file = []
                    replacement = root / "temporary-copy.json"

                    def verify_then_change(**kwargs):
                        result = verify(**kwargs)
                        if race in trusted:
                            d.digests[race].setText("0"*64)
                            d.digests[race].setText(trusted[race])
                        elif race == "geometry":
                            line, = cmd.list_entities(layer="B_Stroke", **cmd.guard())["entities"]
                            cmd.move_entities([line["id"]], [0, .25], **cmd.guard())
                            cmd.undo(**cmd.guard())
                        elif race == "file replaced by identical bytes":
                            target = root / CHECK
                            before = target.stat()
                            replacement.write_bytes(original[target])
                            replacement.replace(target)
                            after = target.stat()
                            changed_file.extend(((before.st_dev, before.st_ino), (after.st_dev, after.st_ino)))
                        else:
                            (root / CHECK).write_bytes(original[root / CHECK]+b" ")
                        return result

                    with ExitStack() as stack:
                        if race == "file replaced by identical bytes":
                            # Real fileChanged delivery was already exercised for both
                            # inputs above. Here isolate the post-verification file
                            # identity check from native watcher handle sharing; a
                            # refused Windows rename is not the race under test.
                            self.assertFalse(d.watcher.removePaths(d.watcher.files()))
                            registered = set()

                            def track(paths):
                                registered.update(paths)
                                return []

                            def untrack(paths):
                                registered.difference_update(paths)
                                return []

                            stack.enter_context(patch.object(d.watcher, "addPaths", side_effect=track))
                            stack.enter_context(patch.object(d.watcher, "removePaths", side_effect=untrack))
                            stack.enter_context(patch.object(d.watcher, "files", side_effect=lambda: sorted(registered)))
                        stack.enter_context(patch.object(cmd, "verify_saved_paired_plaque_check",
                                                         side_effect=verify_then_change))
                        d.verify.click()
                    if race == "file replaced by identical bytes":
                        self.assertEqual(len(changed_file), 2, f"替换未完成：{d.status.text()}")
                        self.assertNotEqual(*changed_file, "新文件必须有不同的实际身份。")
                        self.assertFalse(replacement.exists())
                        self.assertEqual((root / CHECK).read_bytes(), original[root / CHECK])
                        self.assertIn("已变化，请重新复核", d.status.text())
                    self.assert_empty(d)
                    if race == "file after verification":
                        (root / CHECK).write_bytes(original[root / CHECK])
            d.verify.click()
            self.assert_success(d)
            cmd.open_project(root / PROJECT, **cmd.guard())
            self.assert_empty(d)
            d.verify.click()
            self.assert_success(d)
            line, = cmd.list_entities(layer="B_Stroke", **cmd.guard())["entities"]
            cmd.move_entities([line["id"]], [0, .25], **cmd.guard())
            self.assert_empty(d)
            d.verify.click()
            self.assert_empty(d)
            self.assertIn("工件 2",d.status.text())
            self.assertEqual({p:p.read_bytes() for p in root.iterdir()},original)
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"],[])
            d.close()
            w.hide()
