"""S28 real desktop action, bound pages and selection-only confirmation."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPushButton

from menu_test_support import entries
from engraving.desktop import CommandTab, WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import Line
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.selection_candidates_panel import DIALOG_TITLE, MENU_TITLE
from test_s13_machining_setup import SPEC, attach_existing


class DesktopSelectionCandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "untouched.txt").write_bytes(b"public sentinel")
        self.window = WorkbenchWindow(self.workspace)
        self.commands = self.window.commands
        self.canvas = self.window.canvas
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, title):
        return next(action for action in self.window.actions() if action.text() == title)

    def open_candidates(self):
        self.action(MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), DIALOG_TITLE)
        self.assertFalse(dialog.isModal())
        return dialog

    @staticmethod
    def control(dialog, widget, suffix):
        return dialog.findChild(widget, "selectionCandidates" + suffix)

    def choose(self, dialog, suffix, value):
        control = self.control(dialog, QComboBox, suffix)
        index = control.findData(value)
        self.assertGreaterEqual(index, 0)
        control.setCurrentIndex(index)

    def button(self, dialog, suffix):
        return self.control(dialog, QPushButton, suffix)

    def review(self, dialog):
        return next(child for child in dialog.children() if child.objectName() == "selectionCandidatesReview")

    def prepare(self, dialog, scope="drawing"):
        self.choose(dialog, "Scope", scope)
        self.button(dialog, "Prepare").click()
        return self.review(dialog)

    def unchanged(self):
        doc = self.commands.document
        return (self.commands.get_document(), doc.drawing, tuple(doc._history), doc._index,
                {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def fixture(self, x, y, *, with_operation=False):
        commands = self.commands
        pos = lambda a, b: (x+a, y+b)
        for name in ("木纹与轮廓", "同形对象", "锁住", "隐藏", "冻结"):
            commands.create_layer(name, **commands.guard())
        ids = [commands.create_circle(pos(12.5, 7.5), 3.5, layer=name, **commands.guard())["entity_id"]
               for name in ("木纹与轮廓", "同形对象", "锁住", "隐藏", "冻结")]
        ids += [commands.create_line(pos(i, -4), pos(i, -8), **commands.guard())["entity_id"]
                for i in range(6, 14)]
        arc = commands.create_arc(pos(-8, 11), pos(-3, 16), pos(2, 11), **commands.guard())["entity_id"]
        ids.append(arc)
        group = commands.create_drawing_group("第一组", [ids[0], ids[1]], **commands.guard())["group"]["id"]
        commands.set_contour_roles([{"entity_id": ids[0], "role": "region"},
                                    {"entity_id": arc, "role": "on_line"}], **commands.guard())
        commands.update_layer("锁住", locked=True, **commands.guard())
        commands.update_layer("隐藏", off=True, **commands.guard())
        commands.update_layer("冻结", frozen=True, **commands.guard())
        if with_operation:
            attach_existing(commands, [arc], SPEC | {"work_origin_mm": [x-10., y-10.]}, request_id="baseline-cam")
        commands.select_entities([ids[6]])
        self.canvas.fit_all()
        self.app.processEvents()
        return ids, group

    def mcp_pages(self, expected):
        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=self.commands, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def calls():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.workspace)
                args = dict(query=expected[0]["query"], **self.commands.guard())
                first = (await api.call_tool("query_selection_candidates", args | {"limit": 12})).structured_content
                self.assertEqual(first["result"], expected[0])
                args |= dict(candidate_hash=expected[0]["candidate_hash"],
                             expected_selection_epoch=expected[0]["selection_epoch"], offset=12, limit=12)
                next_page = (await api.call_tool("read_selection_candidates", args)).structured_content
                self.assertEqual(next_page["result"], expected[1])
        asyncio.run(calls())

    def test_real_action_paints_world_marks_and_uses_frozen_mcp_pages_without_auto_selection(self):
        commands, canvas = self.commands, self.canvas
        x, y = 536_000.125, -312_000.75
        ids, group = self.fixture(x, y, with_operation=True)
        before = self.unchanged()
        tab = next(tab for tab in self.window.findChildren(CommandTab) if tab.text() == "视图与选择")
        self.assertIn(self.action(MENU_TITLE), [path[-1] for path in entries(tab.menu())])
        dialog = self.open_candidates()
        self.assertIsNone(self.control(dialog, QComboBox, "Scope").currentData())
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.choose(dialog, "LayerState", "all")
        original_items = tuple(canvas.scene().items())
        unpainted = canvas.viewport().grab().toImage()
        with patch.object(commands, "_selection_candidates_snapshot", wraps=commands._selection_candidates_snapshot) as read:
            review = self.prepare(dialog)
            self.assertIn("多个候选", review.summary.text())
            self.assertEqual((review.page["total"], review.page["selectable_count"]), (14, 11))
            self.assertEqual([review.rows.cellWidget(i, 0).property("entity_id") for i in range(12)], ids[:12])
            self.assertFalse(any(review.rows.cellWidget(i, 0).isChecked() for i in range(12)))
            self.assertEqual(review.rows.item(0, 3).text(), ids[0])
            self.assertIn("锁定", review.rows.item(2, 4).text())
            self.assertIn("隐藏或冻结", review.rows.item(3, 4).text())
            self.assertTrue(all(not review.rows.cellWidget(i, 0).isEnabled() for i in (2, 3, 4)))
            mark0 = (x+9, y+4, x+16, y+11)
            self.assertEqual(canvas.selection_candidate_marks[:2], ((ids[0], 0, mark0), (ids[1], 1, mark0)))
            self.assertEqual([row[0] for row in canvas.selection_candidate_marks], [*ids[:2], *ids[5:12]])
            self.assertEqual(tuple(canvas.scene().items()), original_items)
            self.assertEqual(commands.document.selection, (ids[6],))
            self.assertEqual({item.entity_id for item in canvas.scene().selectedItems()}, {ids[6]})
            picked = []
            canvas.begin_pick(picked.append, reference_ids=[ids[0]])
            east = QPointF(canvas.mapFromScene(QPointF(x+16, -(y+7.5))))
            self.assertEqual(canvas._reference_at(east), ids[0])
            self.assertEqual(picked, [])
            canvas.cancel_pick()
            self.app.processEvents()
            painted = canvas.viewport().grab().toImage()
            # A dashed foreground border has real orange pixels at the translated box,
            # not at a guessed origin or as a hidden record drawn into the scene.
            anchor = canvas.mapFromScene(QPointF(x+9, -(y+11)))
            def is_orange(image):
                colors = (image.pixelColor(anchor.x()+dx, anchor.y()+dy)
                          for dx in range(0, 16) for dy in range(-2, 3))
                return any(c.red() > c.green()+32 and c.green() > c.blue()+18 for c in colors)
            self.assertTrue(is_orange(painted))
            self.assertFalse(is_orange(unpainted))
            self.assertFalse(review.confirm.isEnabled())
            old_choice = review.rows.cellWidget(0, 0)
            QTest.mouseClick(old_choice, Qt.MouseButton.LeftButton, pos=QPoint(8, old_choice.height()//2))
            self.assertTrue(review.confirm.isEnabled())
            first = review.page
            review.next.click()
            self.assertEqual(review.page["offset"], 12)
            self.assertEqual([row[0] for row in canvas.selection_candidate_marks], ids[12:])
            self.assertEqual(canvas.selection_candidate_marks[-1], (ids[-1], 13, (x-8, y+11, x+2, y+16)))
            old_choice.toggled.emit(True)  # Old deferred signal from the previous page.
            self.assertFalse(review.confirm.isEnabled())
            second = review.page
            review.previous.click()
            self.assertFalse(review.rows.cellWidget(0, 0).isChecked())
            self.assertEqual(review.page, first)
            read.assert_called_once()
        self.mcp_pages([first, second])
        self.assertEqual(self.unchanged(), before)
        # Check order in UI does not invent a second selection order/state: confirmed
        # IDs are submitted in displayed drawing order, without touching CAD/CAM history.
        review.rows.cellWidget(1, 0).click()
        review.rows.cellWidget(0, 0).click()
        with patch.object(commands, "confirm_selection_candidates", wraps=commands.confirm_selection_candidates) as select:
            review.confirm.click()
            review.confirm.clicked.emit()
            select.assert_called_once_with(first["query"], ids[:2], first["candidate_hash"], first["document_id"],
                                          first["revision"], first["selection_epoch"])
        self.assertEqual(commands.document.selection, tuple(ids[:2]))
        self.assertFalse(canvas.selection_candidate_marks)
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.unchanged(), before)

    def test_exact_fields_zero_unique_locked_and_same_value_never_implicitly_select(self):
        ids, group = self.fixture(10, -15)
        commands = self.commands
        dialog = self.open_candidates()
        exact = self.control(dialog, QLineEdit, "EntityId")
        exact.setText(ids[0])
        review = self.prepare(dialog, "selected")
        self.assertIn("没有命中", review.summary.text())
        self.assertIsNone(review.page["next_offset"])
        self.assertFalse(self.canvas.selection_candidate_marks)
        self.control(dialog, QLineEdit, "GroupId").setText(group)
        self.control(dialog, QLineEdit, "Layer").setText("木纹与轮廓")
        self.choose(dialog, "EntityType", "CIRCLE")
        self.choose(dialog, "Role", "region")
        self.prepare(dialog)
        self.assertIn("唯一候选", review.summary.text())
        self.assertFalse(review.confirm.isEnabled())
        self.assertEqual(commands.document.selection, (ids[6],))
        self.assertEqual(review.page["candidates"][0]["direct_group_id"], group)
        fixed = self.unchanged()
        dialog.close()
        commands.select_entities([ids[0]])
        dialog = self.open_candidates()
        exact = self.control(dialog, QLineEdit, "EntityId")
        exact.setText(ids[2])
        review = self.prepare(dialog)
        self.assertIn("唯一候选", review.summary.text())
        self.assertFalse(review.rows.cellWidget(0, 0).isEnabled())
        self.assertFalse(review.confirm.isEnabled())
        self.assertFalse(self.canvas.selection_candidate_marks)
        exact.setText(ids[0])
        review = self.prepare(dialog, "selected")
        epoch = commands.document.selection_epoch
        review.rows.cellWidget(0, 0).click()
        review.confirm.click()
        self.assertEqual(commands.document.selection, (ids[0],))
        self.assertEqual(commands.document.selection_epoch, epoch)
        self.assertEqual(self.unchanged(), fixed)

    def test_input_context_visibility_and_stale_callbacks_retire_candidate_only(self):
        commands, canvas = self.commands, self.canvas
        ids, group = self.fixture(-20, 53)
        dialog = self.open_candidates()
        review = self.prepare(dialog)
        review.rows.cellWidget(0, 0).click()
        old_choice, apply = review.rows.cellWidget(0, 0), review.confirm
        epoch = commands.document.selection_epoch
        draw = Line((1, 1), (2, 3))
        canvas.set_preview([draw])
        canvas.set_cam_preview([draw], [draw])
        canvas.mark_positions([(8, 12)])
        canvas.set_layout_frame((1, 1), (20, 30))
        unrelated = (canvas._preview, canvas._cam_paths, canvas._cam_travel, canvas._marked, canvas._frame)
        picked = []
        canvas.begin_pick(picked.append, reference_ids=[ids[0]])
        layer = self.control(dialog, QLineEdit, "Layer")
        layer.setText("木纹与轮廓")
        layer.clear()  # Input ABA may not revive old highlights or approval.
        self.assertTrue(canvas.picking)
        self.assertEqual(picked, [])
        old_choice.toggled.emit(True)
        apply.clicked.emit()
        self.assertIsNone(review.page)
        self.assertFalse(canvas.selection_candidate_marks)
        self.assertEqual((canvas._preview, canvas._cam_paths, canvas._cam_travel, canvas._marked, canvas._frame), unrelated)
        self.assertEqual(commands.document.selection_epoch, epoch)
        canvas.cancel_pick()

        for hide, restore in ((dialog.hide, dialog.show), (dialog.showMinimized, dialog.showNormal),
                              (self.window.hide, self.window.show), (self.window.showMinimized, self.window.showNormal)):
            if not dialog.isVisible():
                dialog.show()
            self.prepare(dialog)
            review.rows.cellWidget(0, 0).click()
            hide()
            self.app.processEvents()
            self.assertIsNone(review.snapshot)
            self.assertFalse(canvas.selection_candidate_marks)
            apply.clicked.emit()
            restore()
            self.app.processEvents()
            self.assertIsNone(review.page)
            self.assertEqual(commands.document.selection, (ids[6],))

        self.prepare(dialog)
        review.rows.cellWidget(0, 0).click()
        commands.select_entities([ids[1]])
        commands.select_entities([ids[6]])
        self.assertIsNone(review.snapshot)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertIn("选区已变化", dialog.findChild(QLabel, "error").text())
        apply.clicked.emit()
        self.assertEqual(commands.document.selection, (ids[6],))
        dialog = self.open_candidates()
        review = self.prepare(dialog)
        commands.update_layer("木纹与轮廓", locked=True, **commands.guard())
        self.assertIsNone(review.page)
        self.assertFalse(canvas.selection_candidate_marks)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        dialog = self.open_candidates()
        review = self.prepare(dialog)
        self.action("圆角矩形").trigger()
        self.assertIsNone(review.page)
        self.assertFalse(canvas.selection_candidate_marks)
        review.confirm.clicked.emit()
        self.assertEqual(commands.document.selection, (ids[6],))

    def test_opened_project_keeps_its_own_selection_and_never_restores_outgoing_candidates(self):
        commands = self.commands
        ids, _ = self.fixture(-7, 85)
        first_path = self.workspace / "项目手工保存.cad.json"
        commands.save_project_as(first_path, **commands.guard())
        previous_id = commands.document.id
        dialog = self.open_candidates()
        review = self.prepare(dialog)
        review.rows.cellWidget(0, 0).click()
        guard = commands.guard()
        before = {item.name: item.read_bytes() for item in self.workspace.iterdir()}
        commands.open_project(first_path, **guard)
        self.assertNotEqual(commands.document.id, previous_id)
        self.assertEqual(commands.document.selection, ())
        self.assertIsNone(review.snapshot)
        self.assertFalse(self.canvas.selection_candidate_marks)
        review.confirm.clicked.emit()
        self.assertEqual(commands.document.selection, ())
        self.assertTrue(set(ids) <= {entity.id for entity in commands.document.drawing.entities})
        self.assertEqual({item.name: item.read_bytes() for item in self.workspace.iterdir()}, before)

    def test_reentrant_query_and_failure_never_publish_old_prefix_or_write(self):
        commands = self.commands
        ids, _ = self.fixture(-70, 20)
        dialog = self.open_candidates()
        before = self.unchanged()
        original = commands._selection_candidates_snapshot
        layer = self.control(dialog, QLineEdit, "Layer")
        def reenter(*args, **kwargs):
            result = original(*args, **kwargs)
            layer.setText("同形对象")
            layer.clear()
            return result
        with patch.object(commands, "_selection_candidates_snapshot", side_effect=reenter):
            review = self.prepare(dialog)
        self.assertIsNone(review.snapshot)
        self.assertFalse(self.canvas.selection_candidate_marks)
        self.prepare(dialog)
        review.rows.cellWidget(0, 0).click()
        with patch.object(commands, "confirm_selection_candidates", side_effect=WorkbenchError("PREVIEW_MISMATCH", "旧候选")):
            review.confirm.click()
        self.assertIn("PREVIEW_MISMATCH", dialog.findChild(QLabel, "error").text())
        self.assertIsNone(review.snapshot)
        self.assertEqual(commands.document.selection, (ids[6],))
        self.assertEqual(self.unchanged(), before)
        layer.setText("不存在")
        self.button(dialog, "Prepare").click()
        self.assertIn("UNKNOWN_LAYER", dialog.findChild(QLabel, "error").text())
        self.assertIsNone(review.snapshot)
        self.assertFalse(self.canvas.selection_candidate_marks)
