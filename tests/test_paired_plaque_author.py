"""Desktop new → preflight → save → inspect, from an independent R12 drawing."""

from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

from PySide6.QtCore import QElapsedTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from engraving.desktop import WorkbenchWindow
from engraving.paired_plaque_author import MENU_TITLE as AUTHOR
from engraving.paired_plaque_panel import MENU_TITLE as VIEW
from test_capsule_layer_batch import DXF, PROJECT, independently_write_r12
from test_paired_plaque_review import B_LABEL, assert_svg, inputs
from test_paired_plaque_setup import RECIPE


class PairedPlaqueAuthorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, check, message):
        clock = QElapsedTimer()
        clock.start()
        while not check():
            if clock.elapsed() >= 3000:
                self.fail(message)
            QTest.qWait(10)

    def fixture(self, root, *, persist=True):
        independently_write_r12(root/DXF)
        w = WorkbenchWindow(root)
        self.addCleanup(w.deleteLater)
        w.resize(920,630)
        w.show()
        c = w.commands
        w.load_dxf(root/DXF,c.guard(),source_unit="mm")
        if persist:
            c.save_project_as(root/PROJECT,**c.guard())
        cam = next(a.menu() for a in w.menuBar().actions() if a.text() == "加工")
        actions = {a.text():a for a in cam.actions()}
        actions[AUTHOR].trigger()
        self.wait_for(lambda: w._paired_plaque_author is not None and w._paired_plaque_author.isVisible(),
                      "加工菜单没有打开配方编辑。")
        return w, actions, w._paired_plaque_author

    def fill(self, d):
        jobs, _ = inputs()
        self.assertFalse(d.save.isEnabled())
        for form, job in zip(d.forms,jobs,strict=True):
            chosen = job["role_layers"]
            for name,value in job.items():
                if name == "role_layers":
                    for key, layer in chosen.items():
                        box = form.roles[key]
                        self.assertGreater(box.findData(layer),0)
                        box.setCurrentIndex(box.findData(layer))
                elif name in ("engraving","profile"):
                    for key,val in value.items():
                        form.entries[f"{name}_{key}"].setText(str(val))
                elif isinstance(value,list):
                    form.entries[name].setText("，".join(map(str,value)))
                else:
                    form.entries[name].setText(str(value))
        self.assertTrue(d.run.isEnabled())
        self.assertFalse(d.save.isEnabled())

    def preflight(self,d):
        d.run.click()
        self.assertTrue(d.save.isEnabled(),d.status.text())

    def select_save(self,d,path):
        with patch.object(QFileDialog,"getSaveFileName",return_value=(str(path),"")):
            d.save.click()

    def test_new_recipe_from_real_menu_reopens_at_matching_depths(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            w,actions,d=self.fixture(root)
            cmd=w.commands
            original={p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}
            before=cmd.get_document()
            self.assertTrue(all(box.currentData() is None for form in d.forms for box in form.roles.values()))
            self.assertFalse(d.run.isEnabled())
            self.assertEqual(d.digest.text(),"")
            self.fill(d)
            for width,height in ((920,710),(405,390)):
                d.resize(width,height)
                self.wait_for(lambda: d.size().toTuple()==(width,height) and d.run.isVisible(),
                              "宽窄窗口预检按钮未就绪。")
                self.assertFalse(d.save.isEnabled())
            self.preflight(d)
            self.assertIn("原点 (10, -5) mm",d.summary.text())
            self.assertIn("原点 (165, -3) mm",d.summary.text())
            self.assertIn("刻纹 -0.5 mm，孔与外形 -1/-2/-2.5 mm",d.summary.text())
            self.assertIn("刻纹 -0.25 mm，孔与外形 -0.75/-1.5/-2.25 mm",d.summary.text())
            self.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},original)
            notes, = cmd.list_entities(layer="Notes",**cmd.guard())["entities"]
            cmd.select_entities([notes["id"]])
            cmd.select_entities([])
            self.assertTrue(d.save.isEnabled())
            actions[AUTHOR].trigger()
            self.assertIs(w._paired_plaque_author,d)
            with patch.object(cmd,"save_paired_plaque_setup",wraps=cmd.save_paired_plaque_setup) as save:
                self.select_save(d,root/RECIPE)
            save.assert_called_once()
            raw=(root/RECIPE).read_bytes()
            digest=sha256(raw).hexdigest()
            self.assertEqual(d.digest.text(),digest)
            self.assertFalse(d.save.isEnabled())
            self.assertEqual(json.loads(raw)["jobs"],inputs()[0])
            self.assertEqual(cmd.get_document(),before)
            self.assertEqual(cmd.document.selection,())
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"],[])
            self.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},original|{RECIPE:raw})
            d.copy_digest.click()
            self.assertEqual(self.app.clipboard().text(),digest)

            # Read back through the 134 desktop entry, with a new Document ID.
            d.close()
            cmd.open_project(root/PROJECT,**cmd.guard())
            self.assertNotEqual(cmd.document.id,before["document_id"])
            actions[VIEW].trigger()
            review=w._paired_plaque_dialog
            with patch.object(QFileDialog,"getOpenFileName",return_value=(str(root/RECIPE),"")):
                review.choose_recipe()
            review.sha.setText(digest)
            review.verify.click()
            self.assertIsNotNone(review.verified,review.status.text())
            choices=[]
            for i,(job,group) in enumerate(zip(inputs()[0],review.levels,strict=True),1):
                group["engraving"].setCurrentIndex(0)
                group["profile"].setCurrentIndex(i)
                choices.append({"label":job["label"],"engraving_level_index":0,"profile_level_index":i})
            args=dict(workspace=root,path=RECIPE,expected_sha256=digest,selections=choices,**cmd.guard())
            expected = cmd.render_paired_plaque_setup_review(**args)
            assert_svg(self,expected,["A 木牌",B_LABEL])
            with patch.object(review.view,"load",wraps=review.view.load) as actual:
                review.render.click()
                self.wait_for(lambda: review.tabs.currentIndex()==1 and review.view.renderer().isValid(),
                              review.status.text())
            self.assertEqual(bytes(actual.call_args.args[0]),expected["svg"].encode("utf-8"))
            self.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},original|{RECIPE:raw})
            review.close()
            w.hide()

    def test_close_terminal_depth_remains_distinct_in_summary_picker_and_review(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, actions, d = self.fixture(root)
            before = w.commands.get_document()
            self.fill(d)
            d.forms[1].entries["profile_depth_mm"].setText("1.5000000000001")
            self.preflight(d)
            summary = d.summary.text()
            self.select_save(d, root / RECIPE)
            actions[VIEW].trigger()
            review = w._paired_plaque_dialog
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(root / RECIPE), "")):
                review.choose_recipe()
            review.sha.setText(d.digest.text())
            review.verify.click()
            for i, group in enumerate(review.levels, 1):
                group["engraving"].setCurrentIndex(0)
                group["profile"].setCurrentIndex(i)
            depth = review.levels[1]["profile"]
            self.assertEqual(depth.itemText(1), "-1.5 mm")
            with patch.object(review.view, "load", wraps=review.view.load) as load:
                review.render.click()
                self.assertTrue(review.view.renderer().isValid(), review.status.text())
                svg = bytes(load.call_args.args[0]).decode("utf-8")
            for where, text in (("summary", summary), ("picker", depth.currentText()), ("svg", svg)):
                with self.subTest(where=where):
                    self.assertIn("-1.5000000000001 mm", text)
            self.assertEqual(w.commands.get_document(), before)
            review.close()
            d.close()
            w.hide()

    def test_second_job_failure_visibility_and_unsaved_cad_refuse_save(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            w,_,d=self.fixture(root,persist=False)
            cmd=w.commands
            self.fill(d)
            d.run.click()
            self.assertFalse(d.save.isEnabled())
            self.assertIn("先在此工作区保存",d.status.text())
            original=(root/DXF).read_bytes()
            cmd.save_project_as(root/PROJECT,**cmd.guard())
            saved=(root/PROJECT).read_bytes()
            self.assertFalse(d.save.isEnabled())
            self.preflight(d)
            b=d.forms[1]
            field=b.entries["minimum_between_marks_mm"]
            field.setText("1.000001")
            self.assertFalse(d.save.isEnabled())
            d.run.click()
            self.assertIn("工件 2",d.status.text())
            self.assertEqual(d.summary.text(),"")
            self.assertFalse(d.save.isEnabled())
            field.setText("1")
            self.preflight(d)
            slot=b.roles["arc"]
            slot.setCurrentIndex(slot.findData("Notes"))
            d.run.click()
            self.assertIn("工件 2",d.status.text())
            self.assertIn("独立圆弧",d.status.text())
            self.assertFalse(d.save.isEnabled())
            slot.setCurrentIndex(slot.findData("B_HalfArc"))
            self.preflight(d)
            cmd.update_layer("B_HalfArc",frozen=True,**cmd.guard())
            self.assertEqual(d.summary.text(),"")
            self.assertIsNone(slot.currentData())
            self.assertFalse(d.run.isEnabled())
            self.assertFalse(d.save.isEnabled())
            self.assertEqual(set(p.name for p in root.iterdir()),{DXF,PROJECT})
            self.assertEqual((root/DXF).read_bytes(),original)
            self.assertEqual((root/PROJECT).read_bytes(),saved)
            d.close()
            w.hide()

    def test_cancel_and_save_dialog_races_never_write_or_replace_recipe(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            w,_,d=self.fixture(root)
            cmd=w.commands
            originals={p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}
            self.fill(d)
            self.preflight(d)
            with patch.object(QFileDialog,"getSaveFileName",return_value=("","")):
                d.save.click()
            self.assertIn("取消",d.status.text())
            self.assertEqual(d.digest.text(),"")
            self.assertFalse(d.save.isEnabled())
            self.preflight(d)
            field=d.forms[1].entries["minimum_between_marks_mm"]

            def edit_then_restore(*args,**kwargs):
                field.setText("1.1")
                field.setText("1")
                return (str(root/RECIPE),"")

            with patch.object(QFileDialog,"getSaveFileName",side_effect=edit_then_restore):
                with patch.object(cmd,"save_paired_plaque_setup",wraps=cmd.save_paired_plaque_setup) as save:
                    d.save.click()
                    save.assert_not_called()
            self.assertFalse((root/RECIPE).exists())
            self.assertIn("已变化",d.status.text())
            self.preflight(d)
            self.select_save(d,root/"outside"/RECIPE)
            self.assertIn("顶层",d.status.text())
            self.preflight(d)
            (root/RECIPE).write_bytes(b"existing")
            self.select_save(d,root/RECIPE)
            self.assertEqual((root/RECIPE).read_bytes(),b"existing")
            self.assertEqual(d.digest.text(),"")
            self.assertFalse(d.save.isEnabled())
            alias=root/("alias."+RECIPE)
            try:
                alias.symlink_to(root/RECIPE)
            except OSError:
                # A Windows sandbox can disable creation; 132 checks the common rule too.
                pass
            else:
                self.preflight(d)
                self.select_save(d,alias)
                self.assertIn("链接",d.status.text())
                self.assertEqual((root/RECIPE).read_bytes(),b"existing")
                self.assertEqual(d.digest.text(),"")
                alias.unlink()
            self.preflight(d)

            def replace_drawing(*args,**kwargs):
                cmd.open_project(root/PROJECT,**cmd.guard())
                return (str(root/("race."+RECIPE)),"")

            with patch.object(QFileDialog,"getSaveFileName",side_effect=replace_drawing):
                d.save.click()
            self.assertIn("已变化",d.status.text())
            self.assertFalse(d.save.isEnabled())
            self.assertEqual(d.digest.text(),"")
            self.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},
                             originals|{RECIPE:b"existing"})
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"],[])
            d.close()
            w.hide()
