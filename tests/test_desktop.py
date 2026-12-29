import os
from pathlib import Path
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDockWidget, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QInputDialog,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QToolButton,
)

from fixture_support import bamboo_or_sample_dxf
from engraving.desktop import CommandTab, WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer


ROOT = Path(__file__).resolve().parents[2]


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def visible_dialog(self, window, title):
        self.application.processEvents()
        dialog = next((candidate for candidate in window.findChildren(QDialog)
                       if candidate.isVisible() and candidate.windowTitle() == title), None)
        self.assertIsNotNone(dialog)
        return dialog

    def test_join_preview_and_commit_from_edit_menu(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        created = [
            window.commands.create_line(a, b, **window.commands.guard())["entity_id"]
            for a, b in [((0, 0), (10, 0)), ((10, 0), (10, 10))]
        ]
        window.commands.select_entities(created)
        action = next((item for item in window.actions() if item.text() == "拼接"), None)
        self.assertIsNotNone(action)
        action.trigger()
        dialog = self.visible_dialog(window, "拼接")
        before = window.commands.guard()
        preview = next(button for button in dialog.findChildren(QPushButton) if button.text() == "预览")
        preview.click()
        self.assertEqual(window.commands.guard(), before)
        result = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        result.click()
        state = window.commands.get_document()
        self.assertEqual(state["entity_counts"], {"POLYLINE": 1})

    def test_continuous_polyline_accepts_points_and_enter_as_one_edit(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        self.application.processEvents()
        action = next((item for item in window.actions() if item.text() == "连续多段线"), None)
        self.assertIsNotNone(action)
        window.snap_enabled.setChecked(False)
        action.trigger()
        for world in (QPointF(0, 0), QPointF(20, 0), QPointF(20, -10)):
            position = window.canvas.mapFromScene(world)
            QTest.mouseClick(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=position)
        self.assertEqual(window.commands.get_document()["revision"], 0)
        QTest.keyClick(window.canvas, Qt.Key.Key_Return)
        state = window.commands.get_document()
        self.assertEqual((state["entity_count"], state["revision"]), (1, 1))

    def test_constrained_angle_line_is_previewed_then_created(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        action = next((item for item in window.actions() if item.text() == "约束直线"), None)
        self.assertIsNotNone(action)
        action.trigger()
        dialog = self.visible_dialog(window, "约束直线")
        dialog.findChild(QLineEdit, "start_mm").setText("1,2")
        dialog.findChild(QLineEdit, "angle_deg").setText("90")
        dialog.findChild(QLineEdit, "length_mm").setText("10")
        next(button for button in dialog.findChildren(QPushButton) if button.text() == "预览").click()
        self.assertTrue(window.canvas._preview)
        self.assertEqual(window.commands.document.revision, 0)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        entity, = window.commands.document.drawing.entities
        self.assertEqual((entity.geometry.start, entity.geometry.end), ((1, 2), (1, 12)))

    def test_reference_pick_accepts_an_overlapped_line_below_a_circle(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        commands = window.commands
        commands.create_line([-0.05, 5], [0.05, 5], **commands.guard())
        commands.create_circle([0, 0], 5, **commands.guard())
        window.canvas.fit_all()
        next(item for item in window.actions() if item.text() == "约束直线").trigger()
        dialog = self.visible_dialog(window, "约束直线")
        modes = dialog.findChild(QComboBox, "constructionMode")
        modes.setCurrentIndex(modes.findData("parallel_distance"))
        choose = next(button for button in dialog.findChildren(QPushButton, "line") if button.isVisible())
        choose.click()
        at = window.canvas.mapFromScene(QPointF(0, -5))
        QTest.mouseClick(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        self.visible_dialog(window, "约束直线")
        self.assertEqual(choose.text(), "已拾取")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertAlmostEqual(commands.document.drawing.entities[-1].geometry.start[1], 10.0)

    def test_segment_draft_can_undo_one_step_before_committing(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        action = next((item for item in window.actions() if item.text() == "逐段多义线"), None)
        self.assertIsNotNone(action)
        action.trigger()
        dialog = self.visible_dialog(window, "逐段多义线")
        mode = dialog.findChild(QComboBox, "constructionMode")
        dialog.findChild(QLineEdit, "line_end_mm").setText("20,0")
        dialog.findChild(QPushButton, "appendSegment").click()
        mode.setCurrentIndex(mode.findData("center_sweep"))
        dialog.findChild(QLineEdit, "center_sweep_center_mm").setText("20,10")
        dialog.findChild(QLineEdit, "center_sweep_sweep_deg").setText("90")
        dialog.findChild(QPushButton, "appendSegment").click()
        dialog.findChild(QPushButton, "undoSegment").click()
        self.assertEqual(window.commands.document.revision, 0)
        dialog.findChild(QPushButton, "appendSegment").click()
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        entity, = window.commands.document.drawing.entities
        self.assertEqual(entity.geometry.vertices[-1].xy, (30, 10))
        self.assertGreater(entity.geometry.vertices[1].bulge, 0)
        self.assertEqual(window.commands.document.revision, 1)

    def test_segment_draft_cancel_never_commits_an_unadded_preview(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        next(item for item in window.actions() if item.text() == "逐段多义线").trigger()
        dialog = self.visible_dialog(window, "逐段多义线")
        dialog.findChild(QLineEdit, "line_end_mm").setText("20,0")
        dialog.findChild(QPushButton, "appendSegment").click()
        dialog.findChild(QLineEdit, "line_end_mm").setText("20,10")
        next(button for button in dialog.findChildren(QPushButton) if button.text() == "预览").click()
        self.assertEqual(window.canvas._preview[0].elementCount(), 2)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        shape, = window.commands.document.drawing.entities
        self.assertEqual(len(shape.geometry.vertices), 2)
        self.assertEqual(shape.geometry.vertices[-1].xy, (20, 0))

    def test_precise_polyline_preview_and_edit_preserve_endpoint_fields(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        action = next((item for item in window.actions() if item.text() == "精确多段线"), None)
        self.assertIsNotNone(action)
        action.trigger()
        dialog = self.visible_dialog(window, "精确多段线")
        editor = dialog.findChild(QPlainTextEdit, "polylineVertices")
        editor.setPlainText("0, 0\n2, 0, 0.325\n2, 2, -0.075\n0, 0, 1.23e290")
        preview = next(button for button in dialog.findChildren(QPushButton) if button.text() == "预览")
        preview.click()
        self.assertEqual(window.commands.document.revision, 0)
        self.assertEqual(len(window.canvas._preview), 1)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        doc = window.commands.document
        self.assertEqual(doc.revision, 1)
        entity_id, = doc.selection
        entity = window.commands.get_entity(doc.id, entity_id)
        self.assertFalse(entity["closed"])
        self.assertEqual(entity["vertices"], [[0, 0, 0], [2, 0, 0.325], [2, 2, -0.075], [0, 0, 1.23e290]])
        window.commands.undo(**window.commands.guard())
        self.assertFalse(doc.drawing.entities)

    def test_precise_polyline_rejects_a_malformed_row_and_cancel_leaves_no_shape(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        action = next((item for item in window.actions() if item.text() == "精确多段线"), None)
        self.assertIsNotNone(action)
        action.trigger()
        dialog = self.visible_dialog(window, "精确多段线")
        editor = dialog.findChild(QPlainTextEdit, "polylineVertices")
        editor.setPlainText("0, 0\n2, test, 0.325")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertIn("第 2 行", dialog.findChild(QLabel, "error").text())
        self.assertEqual(window.commands.document.revision, 0)
        editor.setPlainText("0, 0\n2, 0, 0.325")
        next(button for button in dialog.findChildren(QPushButton) if button.text() == "预览").click()
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel).click()
        self.assertFalse(window.commands.document.drawing.entities)
        self.assertFalse(window.canvas._preview)

    def test_precise_polyline_preview_fits_geometry_outside_the_current_view(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.resize(1100, 850)
        window.show()
        next(item for item in window.actions() if item.text() == "精确多段线").trigger()
        dialog = self.visible_dialog(window, "精确多段线")
        dialog.findChild(QPlainTextEdit, "polylineVertices").setPlainText("-208,-117\n-180,100,0.3\n-85,100")
        next(button for button in dialog.findChildren(QPushButton) if button.text() == "预览").click()
        self.application.processEvents()
        path, = window.canvas._preview
        pixels = window.canvas.mapFromScene(path.boundingRect()).boundingRect()
        self.assertTrue(window.canvas.viewport().rect().contains(pixels))
        self.assertEqual(window.commands.document.revision, 0)

    def test_fit_window_includes_the_workpiece_frame(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        window.commands.create_circle((0, 0), 10, **window.commands.guard())
        window.canvas.set_layout_frame((-100, -75), (100, 75))
        window.canvas.fit_all()
        extent = window.canvas.viewport().rect()
        self.assertTrue(extent.contains(window.canvas.mapFromScene(QPointF(-100, 75))))
        self.assertTrue(extent.contains(window.canvas.mapFromScene(QPointF(100, -75))))

    def test_extend_dialog_picks_the_actual_end_on_the_canvas(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        commands = window.commands
        line = commands.create_line((0, 0), (10, 0), **commands.guard())["entity_id"]
        stop = commands.create_line((15, -5), (15, 5), **commands.guard())["entity_id"]
        commands.select_entities([line, stop])
        window.canvas.fit_all()
        next(item for item in window.actions() if item.text() == "延伸").trigger()
        dialog = self.visible_dialog(window, "延伸")
        next(button for button in dialog.findChildren(QPushButton) if button.text() == "在画布拾取端点").click()
        position = window.canvas.mapFromScene(QPointF(10, 0))
        QTest.mouseClick(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=position)
        dialog = self.visible_dialog(window, "延伸")
        endpoint = next(box for box in dialog.findChildren(QComboBox) if box.accessibleName() == "延伸端")
        self.assertEqual(endpoint.currentData(), "end")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertEqual(commands.get_entity(commands.document.id, line)["end"], [15.0, 0.0])

    def test_light_workbench_has_shared_menu_actions_and_a_collapsible_inspector(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        menu_actions = window.menuBar().actions()
        self.assertEqual([action.text() for action in menu_actions], ["文件", "编辑", "变换", "绘制", "视图", "加工", "帮助"])
        file_menu = menu_actions[0].menu()
        save = next(action for action in file_menu.actions() if action.text() == "保存")
        self.assertTrue(any(button.defaultAction() is save for button in window.findChildren(QToolButton)))

        view_menu = menu_actions[4].menu()
        inspector_toggle = next(action for action in view_menu.actions() if action.text() == "显示属性面板")
        self.assertTrue(window.inspector.isVisible())
        window.resize(920, 580)
        self.application.processEvents()
        self.assertFalse(window.inspector.isVisible())
        self.assertFalse(inspector_toggle.isChecked())
        inspector_toggle.trigger()
        self.assertTrue(window.inspector.isVisible())
        self.assertTrue(window.canvas.isVisible())

    def _open_circle_cam_panel(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        item = window.commands.create_circle((10, 10), 5, **window.commands.guard())["entity_id"]
        window.commands.select_entities([item])
        window.open_cam_preview()
        self.application.processEvents()
        panel = window.findChild(QDockWidget, "camPreviewDock")
        self.assertTrue(panel.isVisible())
        return window, item, panel

    def test_cam_panel_calls_shared_preview_and_can_commit(self):
        window, item, panel = self._open_circle_cam_panel()
        button = next(b for b in panel.findChildren(QPushButton) if b.text() == "计算预览")
        commit = next(b for b in panel.findChildren(QPushButton) if b.text() == "保存工序")
        self.assertFalse(commit.isEnabled())
        with patch.object(window.commands, "cam_preview", wraps=window.commands.cam_preview) as shared:
            button.click()
        args, kwargs = shared.call_args
        expected = window.commands.cam_preview(*args, **kwargs)
        self.assertEqual(len(window.canvas._cam_paths), 1)
        self.assertTrue(commit.isEnabled())
        picker = next(x for x in panel.findChildren(QComboBox) if x.accessibleName() == "刀路深度")
        self.assertEqual([picker.itemText(i) for i in range(picker.count())], ["-1 mm", "-2 mm", "-2.5 mm"])
        picker.setCurrentIndex(2)
        commit.click()
        operations = window.commands.cam_list(window.commands.document.id)["operations"]
        saved = window.commands.cam_get(window.commands.document.id, operations[0]["operation_id"])
        self.assertEqual(saved["preview"]["levels"], expected["levels"])
        window.commands.move_entities([item], (1, 0), **window.commands.guard())
        self.assertFalse(window.canvas._cam_paths)

    def test_cam_preview_survives_window_minimize_and_restore(self):
        window, _, panel = self._open_circle_cam_panel()
        preview = next(b for b in panel.findChildren(QPushButton) if b.text() == "计算预览")
        preview.click()
        self.assertEqual(len(window.canvas._cam_paths), 1)
        window.showMinimized()
        self.application.processEvents()
        window.showNormal()
        self.application.processEvents()
        self.assertEqual(len(window.canvas._cam_paths), 1)
        panel.close()
        self.assertFalse(window.canvas._cam_paths)

    def test_cam_edit_clears_pending_preview_and_disables_save(self):
        window, item, panel = self._open_circle_cam_panel()
        preview = next(b for b in panel.findChildren(QPushButton) if b.text() == "计算预览")
        commit = next(b for b in panel.findChildren(QPushButton) if b.text() == "保存工序")
        picker = next(x for x in panel.findChildren(QComboBox) if x.accessibleName() == "刀路深度")
        preview.click()
        self.assertEqual(picker.count(), 3)
        self.assertTrue(commit.isEnabled())
        window.commands.move_entities([item], (1, 0), **window.commands.guard())
        self.assertFalse(window.canvas._cam_paths)
        self.assertEqual(picker.count(), 0)
        self.assertFalse(commit.isEnabled())

    def test_workbench_fits_a_small_display_at_150_percent(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        window.resize(820, 460)
        self.application.processEvents()
        self.assertEqual(window.size().toTuple(), (820, 460))
        self.assertFalse(window.inspector.isVisible())
        self.assertIsNone(window.findChild(QScrollArea, "tools"))
        self.assertGreater(window.canvas.width(), 770)
        self.assertTrue(all(not tab.visibleRegion().isEmpty() for tab in window.findChildren(CommandTab)))

    def test_top_command_tabs_open_on_hover_and_share_original_actions(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        self.application.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.application.processEvents()
        drawing, view = window.findChildren(CommandTab)
        self.assertEqual((drawing.text(), view.text()), ("绘制与编辑", "视图与选择"))
        draw_actions = window.menuBar().actions()[3].menu().actions()
        line = next(action for action in draw_actions if action.text() == "直线")
        self.assertIn(line, drawing.menu().actions())
        def enter(tab):
            pos = tab.rect().center()
            # Offscreen Qt has no dependable native cursor or window activation.
            # Model the hover flag Qt sets during dispatch; run the real event and timer.
            tab.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, True)
            QApplication.sendEvent(tab, QEnterEvent(
                QPointF(pos), QPointF(tab.mapTo(window, pos)), QPointF(tab.mapToGlobal(pos)),
            ))

        def leave(tab):
            tab.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
            QApplication.sendEvent(tab, QEvent(QEvent.Type.Leave))

        for tab in (drawing, view):
            with self.subTest(tab=tab.text()):
                self.addCleanup(tab.menu().close)
                self.assertFalse(tab.menu().isVisible())
                enter(tab)
                self.assertTrue(tab._hover.isActive())
                leave(tab)
                self.assertFalse(tab._hover.isActive())
                self.assertFalse(tab.menu().isVisible())
                enter(tab)
                try:
                    deadline = monotonic() + 1.5
                    while not tab.menu().isVisible() and monotonic() < deadline:
                        QTest.qWait(10)
                    self.assertTrue(tab.menu().isVisible())
                    QTest.keyClick(tab.menu(), Qt.Key.Key_Escape)
                    self.assertFalse(tab.menu().isVisible())
                finally:
                    tab.menu().close()
                    leave(tab)

        # Qt can open this popup in a nested event loop or return immediately.
        # Arm Escape only when it actually opens, and keep the timer owned by it.
        view.setFocus()
        menu = view.menu()
        timer = QTimer(menu)
        timer.setSingleShot(True)
        shown, escaped = [], []

        def send_escape():
            escaped.append(menu.isVisible())
            QTest.keyClick(menu, Qt.Key.Key_Escape)

        def on_show():
            shown.append(True)
            timer.start(0)

        timer.timeout.connect(send_escape)
        menu.aboutToShow.connect(on_show)
        try:
            QTest.keyClick(view, Qt.Key.Key_Space)
            deadline = monotonic() + 1.5
            while not escaped and monotonic() < deadline:
                QTest.qWait(10)
            self.assertEqual(shown, [True])
            self.assertEqual(escaped, [True])
            self.assertFalse(menu.isVisible())
        finally:
            timer.stop()
            menu.aboutToShow.disconnect(on_show)
            menu.close()

    def test_canvas_and_commands_share_geometry_and_selection(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        path, count = bamboo_or_sample_dxf(self)
        initial = window.commands.import_dxf(path, source_unit="mm", **window.commands.guard())
        self.application.processEvents()
        items = window.canvas.items_by_id
        self.assertEqual(len(items), count)
        first = next(iter(items))
        items[first].setSelected(True)
        self.application.processEvents()
        selection = window.commands.get_selection(initial["document_id"])
        self.assertEqual(selection["count"], 1)
        self.assertEqual(selection["entities"][0]["id"], first)
        self.assertEqual(selection["revision"], 0)
        window.canvas.select_all()
        self.assertEqual(window.commands.get_selection(initial["document_id"])["count"], count)
        created = window.commands.create_circle((0, 0), 5, **window.commands.guard())
        self.application.processEvents()
        self.assertIn(created["entity_id"], window.canvas.items_by_id)
        self.assertEqual(len(window.canvas.items_by_id), count + 1)
        window.commands.undo(**window.commands.guard())
        self.assertEqual(len(window.canvas.items_by_id), count)

    def test_scale_menu_uses_selection_and_retains_original_from_dialog(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        action = next((item for item in window.transform_menu.actions() if item.text() == "等比缩放"), None)
        self.assertIsNotNone(action)
        self.assertFalse(action.isEnabled())
        original = window.commands.create_circle((2, 3), 5, **window.commands.guard())
        self.assertTrue(action.isEnabled())

        action.trigger()
        dialog = self.visible_dialog(window, "等比缩放")
        fields = dialog.findChildren(QLineEdit)
        self.assertEqual([field.text() for field in fields], ["2.0", "3.0", "1"])
        for field, value in zip(fields, ("0", "0", "2")):
            field.setText(value)
        dialog.findChild(QCheckBox).setChecked(True)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        state = window.commands.get_document()
        self.assertEqual((state["entity_count"], state["revision"]), (2, 2))
        selected = window.commands.get_selection(state["document_id"])["entities"]
        scaled_id = selected[0]["id"]
        self.assertNotEqual(scaled_id, original["entity_id"])
        scaled = window.commands.get_entity(state["document_id"], scaled_id)
        self.assertEqual((scaled["center"], scaled["radius"]), ([4, 6], 10))
        self.assertTrue(window.canvas.items_by_id[scaled_id].isSelected())

    def test_drawing_dialog_keeps_its_original_document_guard(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        window.add_circle()
        dialog = self.visible_dialog(window, "绘制圆")
        path, count = bamboo_or_sample_dxf(self)
        window.commands.import_dxf(path, source_unit="mm", **window.commands.guard())
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertEqual(window.commands.get_document()["entity_count"], count)
        self.assertIn("已变化", dialog.findChild(QLabel, "error").text())
        dialog.reject()

    def test_pick_refills_precise_coordinates_and_escape_preserves_existing_fields(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        self.assertIsNotNone(window.findChild(QCheckBox, "snap"))
        window.commands.create_line((20, 30), (50, 40), **window.commands.guard())
        self.application.processEvents()
        window.canvas.fit_all()
        window.add_circle()
        dialog = self.visible_dialog(window, "绘制圆")
        fields = dialog.findChildren(QLineEdit)
        picker = next((button for button in dialog.findChildren(QPushButton)
                       if button.accessibleName() == "拾取圆心"), None)
        self.assertIsNotNone(picker)
        picker.click()
        self.assertFalse(dialog.isVisible())
        endpoint = window.canvas.mapFromScene(QPointF(20, -30))
        QTest.mouseClick(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=endpoint + QPoint(3, 2))
        self.assertIs(self.visible_dialog(window, "绘制圆"), dialog)
        self.assertEqual([float(field.text()) for field in fields[:2]], [20, 30])
        self.assertEqual(window.commands.get_document()["entity_count"], 1)
        self.assertEqual(len(window.commands.document.selection), 1)

        picker.click()
        QTest.keyClick(window.canvas, Qt.Key.Key_Escape)
        self.assertIs(self.visible_dialog(window, "绘制圆"), dialog)
        self.assertEqual([float(field.text()) for field in fields[:2]], [20, 30])
        fields[2].setText("6")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertEqual(window.commands.document.drawing.entities[-1].geometry.center, (20, 30))
        self.assertEqual(window.commands.document.drawing.entities[-1].geometry.radius, 3)

    def test_document_replacement_cancels_an_active_pick(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        window.add_line()
        dialog = self.visible_dialog(window, "绘制直线")
        picker = next((button for button in dialog.findChildren(QPushButton)
                       if button.accessibleName() == "拾取终点"), None)
        self.assertIsNotNone(picker)
        picker.click()
        self.assertTrue(window.canvas.picking)
        path, count = bamboo_or_sample_dxf(self)
        window.commands.import_dxf(path, source_unit="mm", **window.commands.guard())
        self.assertIs(self.visible_dialog(window, "绘制直线"), dialog)
        self.assertFalse(window.canvas.picking)
        self.assertIn("已变化", dialog.findChild(QLabel, "error").text())
        self.assertFalse(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        self.assertEqual(window.commands.get_document()["entity_count"], count)
        dialog.reject()

    def test_alignment_picks_a_fixed_reference_through_the_canvas(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        base = window.commands.create_line((10, 5), (30, 15), **window.commands.guard())["entity_id"]
        moving = window.commands.create_line((40, 20), (50, 25), **window.commands.guard())["entity_id"]
        enclosing = window.commands.create_circle((20, 10), 20, **window.commands.guard())["entity_id"]
        window.commands.select_entities([base, moving, enclosing])
        self.application.processEvents()
        window.canvas.fit_all()
        action = next((item for item in window.transform_menu.actions() if item.text() == "对齐"), None)
        self.assertIsNotNone(action)
        action.trigger()
        dialog = self.visible_dialog(window, "对齐")
        dialog.findChild(QComboBox).setCurrentIndex(2)
        picker = next(button for button in dialog.findChildren(QPushButton) if button.text() == "点选基准")
        picker.click()
        base_pos = window.canvas.mapFromScene(QPointF(20, -10))
        QTest.mouseClick(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=base_pos)
        self.assertIs(self.visible_dialog(window, "对齐"), dialog)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertEqual(window.commands.get_entity(window.commands.document.id, moving)["end"], [30, 25])
        self.assertEqual(window.commands.get_entity(window.commands.document.id, base)["end"], [30, 15])
        self.assertEqual(window.commands.get_entity(window.commands.document.id, enclosing)["center"], [10, 10])

    def test_array_dialog_previews_the_number_of_added_objects_and_commits(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        window.show()
        window.commands.create_line((10, 5), (30, 5), **window.commands.guard())
        action = next((item for item in window.transform_menu.actions() if item.text() == "矩形阵列"), None)
        self.assertIsNotNone(action)
        action.trigger()
        dialog = self.visible_dialog(window, "矩形阵列")
        rows, columns, dx, dy = dialog.findChildren(QLineEdit)
        rows.setText("2")
        columns.setText("3")
        dx.setText("25")
        dy.setText("-10")
        self.assertEqual(dialog.findChild(QLabel, "arrayCount").text(), "预计新增 5 个对象")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        state = window.commands.get_document()
        self.assertEqual((state["entity_count"], state["revision"]), (6, 2))
        self.assertEqual(window.commands.document.drawing.entities[-1].geometry.start, (60, -5))

    def test_export_dialog_cannot_write_a_newly_replaced_document(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        path, _ = bamboo_or_sample_dxf(self)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "同时切换.dxf"

            def change_document_while_choosing_path(*args, **kwargs):
                window.commands.import_dxf(path, source_unit="mm", **window.commands.guard())
                return str(target), "DXF"

            with patch.object(QFileDialog, "getSaveFileName", side_effect=change_document_while_choosing_path):
                with patch.object(window, "show_error") as shown:
                    window.export()
            self.assertFalse(target.exists())
        self.assertEqual(shown.call_args.args[0].code, "STALE_DOCUMENT")

    def test_startup_and_dialog_import_use_file_units_or_prompt(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        unitless, count = bamboo_or_sample_dxf(self)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "英寸图.dxf"
            dxf = ezdxf.new("R2000")
            dxf.units = 1
            dxf.modelspace().add_line((0, 0), (1, 0))
            dxf.saveas(path)
            with patch.object(QInputDialog, "getItem", return_value=("毫米 (mm)", True)) as choose:
                window.load_dxf(path, window.commands.guard())
                choose.assert_not_called()
                doc = window.commands.get_document()
                bounds = window.commands.measure_bounds(doc["document_id"])["bounds"]
                self.assertAlmostEqual(bounds["width"], 25.4)
                window.load_dxf(unitless, window.commands.guard())
                choose.assert_called_once()
                self.assertEqual(window.commands.get_document()["entity_count"], count)

    def test_only_one_local_server_can_own_a_workspace(self):
        window = WorkbenchWindow(ROOT)
        self.addCleanup(window.deleteLater)
        with tempfile.TemporaryDirectory() as folder:
            first = Path(folder) / "one"
            second = Path(folder) / "two"
            first.mkdir()
            second.mkdir()
            left = LocalCommandServer(window.commands, first)
            right = LocalCommandServer(window.commands, second)
            try:
                with self.assertRaises(WorkbenchError) as failure:
                    LocalCommandServer(window.commands, first)
                self.assertEqual(failure.exception.code, "APP_ALREADY_RUNNING")
            finally:
                right.close()
                left.close()
            restarted = LocalCommandServer(window.commands, first)
            restarted.close()

