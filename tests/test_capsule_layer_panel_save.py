"""Real desktop save flow: mock only the path picker in user scenarios."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from PySide6.QtWidgets import QFileDialog, QLineEdit, QPushButton

from engraving import storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
import test_capsule_layer_panel
from test_capsule_layer_review import NS
from test_capsule_layer_workflow import DXF, LAYERS, layer_arguments, write_synthetic_dxf


class CapsuleLayerPanelSaveTests(unittest.TestCase):
    _panel = test_capsule_layer_panel.CapsuleLayerPanelTests

    @classmethod
    def setUpClass(cls):
        cls._panel.setUpClass()
        cls.app = cls._panel.app

    _fixture = _panel._fixture
    _pick = _panel._pick
    _assert_empty = _panel._assert_empty

    def _prepare(self, root):
        window, dock, boxes, run, stage, depth = self._fixture(root)
        save = dock.findChild(QPushButton, "capsuleReviewSave")
        self.assertFalse(save.isEnabled())
        for key, value in LAYERS.items():
            self._pick(boxes, key, value)
        self.assertFalse(save.isEnabled())
        run.click()
        self.assertTrue(save.isEnabled(), window._cam_status.text())
        return window, dock, boxes, run, stage, depth, save

    def test_layer_panel_saves_two_remembered_depths_as_one_svg(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            window, dock, _, run, stage, depth, save = self._prepare(root)
            cmd = window.commands
            project = root / "source.cad.json"
            cmd.save_project_as(project, **cmd.guard())
            run.click()
            before = {name: (root / name).read_bytes() for name in (DXF, project.name)}
            state = cmd.get_document()
            self.assertEqual((stage.currentIndex(), depth.currentIndex()), (0, 0))
            stage.setCurrentIndex(1)
            depth.setCurrentIndex(2)
            stage.setCurrentIndex(0)
            self.assertEqual(depth.currentText(), "-0.5 mm")
            stage.setCurrentIndex(1)
            self.assertEqual(depth.currentText(), "-2.5 mm")
            self.assertEqual(len(window.canvas._cam_paths), 3)
            stage.setCurrentIndex(0)
            self.assertIn("刻纹 -0.5 mm，轮廓 -2.5 mm", save.toolTip())
            self.assertEqual(len(window.canvas._cam_paths), 2)
            note = cmd.list_entities(**cmd.guard(), layer="Notes")["entities"][0]["id"]
            cmd.select_entities([note])
            self.assertTrue(save.isEnabled())
            selected = cmd.get_selection(cmd.document.id)
            (root / "sub").mkdir()
            names = {p.name for p in root.iterdir()}
            path = root / "review.svg"
            alias = root / "sub" / ".." / path.name
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(alias), "SVG")) as ask:
                save.click()
            self.assertIn("离线审图.svg", ask.call_args.args[2])
            self.assertIn(path.name, window._cam_status.text())
            self.assertTrue(save.isEnabled())
            self.assertEqual({p.name for p in root.iterdir()}, names | {path.name})
            svg = ET.fromstring(path.read_bytes())
            a = svg.find('.//s:g[@id="engraving"]', NS)
            b = svg.find('.//s:g[@id="profile"]', NS)
            self.assertIn("-0.5 mm", "".join(a.itertext()))
            self.assertIn("-2.5 mm", "".join(b.itertext()))
            self.assertIn("不能上机", "".join(svg.itertext()))
            self.assertEqual(a.find('s:rect[@class="stock"]', NS).attrib,
                             b.find('s:rect[@class="stock"]', NS).attrib)
            self.assertEqual(cmd.get_document(), state)
            self.assertEqual(cmd.get_selection(cmd.document.id), selected)
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"], [])
            self.assertEqual({name: (root / name).read_bytes() for name in before}, before)
            stage.setCurrentIndex(1)
            self.assertEqual(depth.currentText(), "-2.5 mm")
            run.click()
            stage.setCurrentIndex(1)
            self.assertEqual(depth.currentText(), "-1 mm")  # recalculation resets both

    def test_close_depths_stay_distinct_in_picker_tooltip_and_saved_svg(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            window, dock, _, run, stage, depth, save = self._prepare(root)
            before = window.commands.get_document()
            dock.findChild(QLineEdit, "profile_depth_mm").setText("2.0000000000001")
            run.click()
            stage.setCurrentIndex(1)
            depth.setCurrentIndex(2)
            path = root / "close-depths.svg"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "SVG")):
                save.click()
            profile = ET.fromstring(path.read_bytes()).find('.//s:g[@id="profile"]', NS)
            self.assertEqual(depth.itemText(1), "-2 mm")
            for where, text in (("picker", depth.currentText()), ("tip", save.toolTip()),
                                ("svg", "".join(profile.itertext()))):
                with self.subTest(where=where):
                    self.assertIn("-2.0000000000001 mm", text)
            self.assertEqual(window.commands.get_document(), before)

    def test_layer_panel_rejects_stale_dialog_and_protects_files(self):
        with TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            root = base / "work"
            root.mkdir()
            window, dock, boxes, run, stage, depth, save = self._prepare(root)
            cmd = window.commands
            path = root / "new.svg"
            old = root / "existing.svg"
            old.write_bytes(b"keep existing")
            wrong_suffix = root / "other.dxf"
            original = (root / DXF).read_bytes()
            names = {p.name for p in root.iterdir()}
            for target, feedback in (("", None), (str(old), "已存在"), (str(wrong_suffix), "扩展名"),
                                     (str(base / "outside.svg"), "工作区内")):
                with self.subTest(target=target):
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(target, "SVG")):
                        save.click()
                    if feedback:
                        self.assertIn(feedback, window._cam_status.text())
                    self.assertTrue(save.isEnabled())
                    self.assertEqual({p.name for p in root.iterdir()}, names)
            self.assertFalse((base / "outside.svg").exists())
            self.assertEqual(old.read_bytes(), b"keep existing")

            stage.setCurrentIndex(1)
            depth.setCurrentIndex(2)
            def change_depth_and_back(*args, **kwargs):
                depth.setCurrentIndex(1)
                depth.setCurrentIndex(2)
                return str(path), "SVG"

            with patch.object(QFileDialog, "getSaveFileName", side_effect=change_depth_and_back):
                save.click()
            self.assertFalse(path.exists())
            self.assertIn("深度已变化", window._cam_status.text())
            self.assertTrue(save.isEnabled())

            def change_drawing(*args, **kwargs):
                cmd.create_layer("DURING_SAVE", **cmd.guard())
                return str(path), "SVG"

            with patch.object(QFileDialog, "getSaveFileName", side_effect=change_drawing):
                save.click()
            self._assert_empty(window, stage, depth)
            self.assertFalse(save.isEnabled())
            self.assertFalse(path.exists())
            run.click()
            field = dock.findChild(QLineEdit, "safety_z_mm")

            def change_parameter(*args, **kwargs):
                field.setText("6")
                return str(path), "SVG"

            with patch.object(QFileDialog, "getSaveFileName", side_effect=change_parameter):
                save.click()
            self.assertFalse(path.exists())
            self.assertFalse(save.isEnabled())
            field.setText("5")
            run.click()
            self._pick(boxes, "arc", "Empty")
            self.assertFalse(save.isEnabled())
            run.click()
            self.assertFalse(save.isEnabled())
            self.assertIn("实际有 0", window._cam_status.text())
            self._pick(boxes, "arc", LAYERS["arc"])
            run.click()
            self.assertTrue(save.isEnabled())
            # A valid numeric preview can still be too small at the fixed SVG
            # scale. The actual renderer refuses it without writing a file.
            stock = dock.findChild(QLineEdit, "stock_bounds_mm")
            stock.setText("-1000000, -1000000, 1000000, 1000000")
            run.click()
            self.assertTrue(save.isEnabled())
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "SVG")):
                save.click()
            self.assertIn("审图比例", window._cam_status.text())
            self.assertFalse(path.exists())
            dock.close()
            self.assertFalse(save.isEnabled())
            self.assertEqual({p.name for p in root.iterdir()}, names)
            self.assertEqual((root / DXF).read_bytes(), original)


class CapsuleReviewStorageTests(unittest.TestCase):
    def _review(self, root):
        source = root / DXF
        write_synthetic_dxf(source)
        c = Commands()
        c.import_dxf(source, source_unit="mm", preserve_layer_state=True, **c.guard())
        return c.render_capsule_plate_layer_review(**layer_arguments(c.get_document()),
                                                    engraving_level_index=0, profile_level_index=2)

    def test_review_atomic_failure_leaves_no_partial_svg(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            report = self._review(root)
            for filename in (".svg", "NUL.svg", "drawing.svg:stream"):
                with self.subTest(filename=filename), self.assertRaises(WorkbenchError) as e:
                    storage.write_capsule_review_svg(report, root / filename, root)
                self.assertEqual(e.exception.code, "INVALID_FILE")
            with patch("engraving.storage.os.fsync", side_effect=OSError("simulation: cannot sync")):
                with self.assertRaises(WorkbenchError) as e:
                    storage.write_capsule_review_svg(report, root / "failed.svg", root)
                self.assertEqual(e.exception.code, "IO_ERROR")
            self.assertEqual({p.name for p in root.iterdir()}, {DXF})

    def test_review_workspace_links_cannot_escape_and_never_replace_link(self):
        with TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            root, outside = base / "work", base / "other"
            root.mkdir()
            outside.mkdir()
            existing = outside / "untouched.svg"
            existing.write_bytes(b"untouched")
            alias, output = root / "escape", root / "link.svg"
            try:
                alias.symlink_to(outside, target_is_directory=True)
                output.symlink_to(outside / "missing.svg")
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"filesystem link capability unavailable: {error}")
            report = self._review(root)
            for candidate, code in ((alias / "untouched.svg", "PATH_OUTSIDE_WORKSPACE"),
                                    (alias / "new.svg", "PATH_OUTSIDE_WORKSPACE"), (output, "OUTPUT_EXISTS")):
                with self.subTest(path=candidate), self.assertRaises(WorkbenchError) as e:
                    storage.write_capsule_review_svg(report, candidate, root)
                self.assertEqual(e.exception.code, code)
            self.assertTrue(output.is_symlink())
            self.assertEqual(existing.read_bytes(), b"untouched")
            self.assertEqual({p.name for p in outside.iterdir()}, {existing.name})
