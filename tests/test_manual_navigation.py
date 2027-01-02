"""Supplemental A-UI-01: native Windows/Qt checks for local execution only."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from engraving.command_catalog import ROWS
from engraving.desktop import CommandTab, WorkbenchWindow
from engraving.desktop_actions import entry_location
from engraving.manual_navigation import MENU_GROUPS
from menu_test_support import entries, mouse_menu, path_to


class ManualNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = WorkbenchWindow(Path(self.enterContext(TemporaryDirectory())))
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)

    def test_every_catalogued_action_has_exactly_one_manual_primary_path(self):
        spec = [(key, tuple(path.split("/"))) for path, keys in MENU_GROUPS for key in keys]
        self.assertEqual(len(dict(spec)), len(spec))
        self.assertEqual(set(dict(spec)), {key for key, _ in ROWS})
        actual = list(entries(self.window.menuBar()))
        self.assertEqual(len(actual), len(self.window.actions()))
        for chain in actual:
            key = chain[-1].property("catalogEntryId")
            self.assertEqual(tuple(a.text() for a in chain[:-1]), dict(spec)[key])
            self.assertIs(entry_location(self.window, key, "menu")[0], chain[-1])
        self.assertEqual({c[-1] for c in actual}, set(self.window.actions()))

    def test_section_paths_keep_design_separate_from_cutting(self):
        expected = {
            "draw.sculpt.brush": ("虚拟雕塑", "雕刻与检查"),
            "draw.basic_surface": ("曲面", "曲面构造与修补"),
            "cam.declared_drill": ("刀具路径", "点与二维路径"),
            "cam.material_frame": ("刀具路径", "模拟与复核"),
            "file.eng_reference": ("刀具路径", "参考对照（只读）"),
            "cam.paired_plaque_review": ("刀具路径", "专用流程", "板件与配方"),
        }
        for key, path in expected.items():
            self.assertEqual(tuple(a.text() for a in path_to(self.window, key)[:-1]), path)

    def test_hover_families_share_leaf_identity_and_navigable_catalogue(self):
        w = self.window
        data = w.command_catalog()["desktop"]
        for tab in w.findChildren(CommandTab):
            self.assertTrue(all(a.menu() is not None for a in tab.menu().actions()))
            for group, action in entries(tab.menu()):
                key = action.property("catalogEntryId")
                self.assertIs(action, path_to(w, key)[-1])
                self.assertIs(entry_location(w, key, "toolbar")[0], action)
                self.assertIn(" / ".join(("顶部", tab.text(), group.text(), action.text())),
                              data[key]["toolbar_paths"])

    def test_mouse_menu_can_start_drawing_without_automatic_commit(self):
        doc = self.window.commands.document
        before = doc.revision
        mouse_menu(self.window, "draw.line.mouse")
        self.assertTrue(self.window.canvas.picking)
        self.assertEqual(doc.revision, before)
