"""Normal Qt reopen of two same-named native grids, then explicit datum and rough/finish."""

import json
import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton

from engraving.height_grid import DESIGN_Z, SOURCE_Z
from engraving.height_grid_datum_panel import MENU_TITLE as DATUM
from engraving.relief_ball_panel import MENU_TITLE as BALL, PAGE_SIZE as BALL_PAGE_SIZE
from engraving.relief_rough_ball_panel import MENU_TITLE as ROUGH
from engraving.relief_process_panel import PAGE_SIZE
from test_s08_jdp_relief_selection import _CONFIRM
import test_s08_jdp_relief_selection_desktop as jdp_gui
import test_s19_relief_ball_desktop as ball_gui
from test_s19_relief_ball_finishing import _ENTRY as BALL_TOOL
from test_s19_residual_desktop import field_values
from test_s20_relief_rough_ball import _ENTRY as ROUGH_TOOL, spec_pair
import test_s20_relief_rough_ball_desktop as rough_gui
from test_s21_saved_rough_ball_relief import _READ


class ReopenedGridIdentityDesktopTests(unittest.TestCase):
    support = jdp_gui.JDPReliefSelectionDesktopTests
    setUp = support.setUp
    action = support.action
    dialog = support.dialog
    click_action = support.click_action
    normal_save_as_open = support.normal_save_as_open
    call, state, source, tool, prepare = support.call, support.state, support.source, support.tool, support.prepare
    ball = ball_gui.S19BallDesktopTests
    rough = rough_gui.RoughBallDesktopTests
    control, input = staticmethod(rough.control), rough.input

    @classmethod
    def setUpClass(cls):
        cls.support.setUpClass()
        cls.app = cls.support.app

    def choose_second(self, picker, grids):
        offset = 1 if picker.itemData(0) is None else 0
        self.assertIsNone(picker.currentData())
        self.assertEqual([picker.itemText(offset + i) for i in (0, 1)],
                         ["1. 同名浮雕 · 6 × 5", "2. 同名浮雕 · 6 × 5"])
        label = picker.window().findChild(QLabel, picker.objectName() + "Evidence")
        self.assertEqual(label.text(), "")
        self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
        for i, grid in enumerate(grids):
            row = offset + i
            picker.setCurrentIndex(row)
            value = picker.currentData()
            self.assertEqual(value["id"] if type(value) is dict else value, grid.id)
            self.assertIn(grid.id, label.text())
            self.assertNotIn(grids[1-i].id, label.text())
            self.assertIn(f"图纸原点 {grid.origin_xy_mm}", label.text())
            self.assertIn(f"原高度 {grid.z_range_mm[0]} 至 {grid.z_range_mm[1]} mm", label.text())
            datum = "来源未确认" if grid.z_datum_mm is None else f"{grid.z_datum_mm} mm"
            self.assertIn(f"设计 Z 基准：{datum}", label.text())
            self.assertEqual(label.text(), picker.itemData(row, Qt.ItemDataRole.ToolTipRole))
        return picker.currentIndex()

    def test_two_equal_size_and_name_native_reliefs_reopen_and_choose_intended_source_before_calculation(self):
        file, _, _, _, setup, _ = self.source(far=True)
        for ordinal in (0, 1):
            _, review, _ = self.prepare(index=ordinal, name="同名浮雕")
            self.tool(_CONFIRM, **self.support.auth(review), confirmed=True)
        path = self.normal_save_as_open("同名原浮雕.cad.json")
        file.unlink()
        grid_a, grid_b = self.c.document.drawing.height_grids
        self.assertNotEqual(grid_a.origin_xy_mm, grid_b.origin_xy_mm)
        self.assertNotEqual(grid_a.z_range_mm, grid_b.z_range_mm)
        self.assertEqual((grid_a.z_basis, grid_b.z_basis), (SOURCE_Z, SOURCE_Z))

        self.click_action("查看工程高度网格…")
        report = self.dialog("工程高度网格")
        text = report.findChild(QPlainTextEdit, "heightGridsReport").toPlainText()
        self.assertLess(text.index(grid_a.id), text.index(grid_b.id))
        self.assertIn(f"图纸原点 {grid_b.origin_xy_mm}", text)
        report.reject()

        original = path.read_bytes()
        self.click_action(DATUM)
        dialog = self.window._operation_form
        pick = dialog.findChild(QComboBox, "heightGridDatumGrid")
        self.choose_second(pick, (grid_a, grid_b))
        dialog.findChild(QLineEdit, "heightGridDatumValue").setText("-41.125")
        basis = dialog.findChild(QComboBox, "heightGridDatumBasis")
        basis.setCurrentIndex(basis.findData("drawing_reviewed"))
        before = self.state()
        dialog.findChild(QPushButton, "heightGridDatumPreview").click()
        self.assertEqual(self.state(), before)
        dialog.findChild(QPushButton, "heightGridDatumConfirm").click()
        one, two = self.c.document.drawing.height_grids
        self.assertEqual(one, grid_a)
        self.assertEqual((two.id, two.elevations, two.color_triplets), (grid_b.id, grid_b.elevations, grid_b.color_triplets))
        self.assertEqual((two.z_basis, two.z_datum_mm), (DESIGN_Z, -41.125))
        self.assertEqual(path.read_bytes(), original)
        self.normal_save_as_open("只声明第二件.cad.json")

        self.click_action(BALL)
        dialog = self.window._operation_form
        pick = self.ball.widget(dialog, QComboBox, "Grid")
        selected = self.choose_second(pick, (one, two))
        for key, value in field_values(setup).items():
            self.ball.widget(dialog, QLineEdit, key).setText(str(value))
        before = self.state()
        self.ball.widget(dialog, QPushButton, "Preview").click()
        expected = self.tool(BALL_TOOL, grid_id=two.id, spec=setup, limit=BALL_PAGE_SIZE)
        self.ball.check_page(self, dialog, expected)
        self.assertTrue(any(s["motion"] == "cut" and s["start_mm"][2] != s["end_mm"][2] for s in expected["steps"]))
        self.assertEqual(self.state(), before)
        pick.setCurrentIndex(selected-1)
        self.ball.empty(self, dialog)
        self.ball.widget(dialog, QPushButton, "Preview").click()
        self.assertIn("RELIEF_DESIGN_DATUM_REQUIRED", dialog.findChild(QLabel, "error").text())
        pick.setCurrentIndex(selected)
        self.ball.empty(self, dialog)
        dialog.reject()

        self.click_action(ROUGH)
        dialog = self.window._operation_form
        pick = self.control(dialog, QComboBox, "Grid")
        selected = self.choose_second(pick, (one, two))
        spec = spec_pair(setup)
        self.rough.fill(self, dialog, two, spec)
        self.assertEqual(pick.currentIndex(), selected)
        self.control(dialog, QPushButton, "Prepare").click()
        problems = dialog.findChild(QLabel, "error").text()
        self.assertFalse(problems, problems)
        for phase in ("rough", "finish"):
            switch = self.control(dialog, QComboBox, "Phase")
            switch.setCurrentIndex(switch.findData(phase))
            expected = self.tool(ROUGH_TOOL, grid_id=two.id, spec=spec, phase=phase, limit=PAGE_SIZE)
            view = self.rough.review(dialog).snapshot.group.page(phase, 0, PAGE_SIZE)
            self.assertEqual(view, expected)
        self.assertEqual(self.state(), before)
        self.control(dialog, QPushButton, "Save").click()
        out = self.normal_save_as_open("存原网格两相配方.cad.json")
        archive = json.loads(out.read_bytes())
        self.assertEqual(archive["schema_version"], 20)
        operation, = self.c.document.drawing.cam_operations
        self.assertEqual(operation.grid_id, two.id)
        self.assertFalse(file.exists())
        saved = self.tool(_READ, operation_id=operation.id, phase="finish", limit=PAGE_SIZE)
        self.assertEqual(saved["steps"], expected["steps"])

    widget = staticmethod(ball.widget)
