"""Real menu and viewport picks through the A210 guarded layout proposal."""
from unittest import TestCase
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QLabel, QLineEdit, QPushButton
import test_a206_node_mouse as ui


class LayoutMouseTests(TestCase):
    setUpClass = classmethod(ui.NodeMouseTests.setUpClass.__func__)
    setUp = ui.NodeMouseTests.setUp
    click = ui.NodeMouseTests.click
    tool = ui.NodeMouseTests.tool
    menu = ui.NodeMouseTests.menu

    def form(self, mode):
        bar = self.w.menuBar()
        transform = next(a for a in bar.actions() if a.text() == "变换")
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(transform).center())
        self.app.processEvents()
        menu = transform.menu()
        action = next(a for a in menu.actions() if a.text() == "分组、对齐与排样…")
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()
        form = self.w._operation_form
        self.choose(form, "designLayoutMode", mode)
        return form

    def choose(self, form, name, value):
        field = form.findChild(QComboBox, name)
        index = field.findData(value)
        self.assertGreaterEqual(index, 0)
        field.setCurrentIndex(index)
        self.app.processEvents()

    def ok(self, form):
        return form.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)

    def preview(self, form):
        self.click(form.findChild(QPushButton, "commandPreview"))

    def test_alignment_reference_is_last_and_repreview_after_parameter_change(self):
        c = self.c
        other = c.create_line([3, 5], [7, 8], **c.guard())["entity_id"]
        c.select_entities([self.id, other])
        self.app.processEvents()
        old = c.document.drawing
        old_revision = c.document.revision
        f = self.form("align")
        self.assertFalse(self.ok(f).isEnabled())
        self.choose(f, "layoutAlignX", "min")
        self.preview(f)
        self.assertTrue(self.ok(f).isEnabled())
        self.assertIs(old, c.document.drawing)
        self.assertIn("新边界", f.findChild(QLabel, "layoutPreviewDetails").text())
        self.choose(f, "layoutAlignX", "max")
        self.assertFalse(self.ok(f).isEnabled())
        self.assertIsNone(c._repair_proposal)
        self.choose(f, "layoutAlignX", "min")
        self.preview(f)
        self.click(self.ok(f))
        self.assertEqual(c.document.revision, old_revision + 1)
        self.assertEqual(c.document.drawing.entities[0].geometry.start, (3, 0))
        self.assertEqual(c.document.drawing.entities[1], old.entities[1])
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, old)

    def test_rectangle_corners_are_real_viewport_picks_and_cancel_clears_ticket(self):
        c = self.c
        a = c.create_circle([1, 4], 1, **c.guard())["entity_id"]
        b = c.create_circle([7, 5], 2, **c.guard())["entity_id"]
        c.select_entities([a, b])
        cv = self.w.canvas
        self.app.processEvents()
        cv.resetTransform()
        cv.scale(9, 9)
        cv.centerOn(QPointF())
        old = c.document.drawing
        f = self.form("nest")
        self.choose(f, "layoutRowAxis", "x")
        f.findChild(QLineEdit, "layoutGap").setText("1")
        f.findChild(QLineEdit, "layoutMargin").setText("1")
        for name, xy in (("拾取排样矩形第一角", (-12, 8)),
                         ("拾取排样矩形对角", (12, 20))):
            self.click(next(b for b in f.findChildren(QPushButton) if b.accessibleName() == name))
            self.assertTrue(cv.picking)
            QTest.mouseClick(cv.viewport(), Qt.MouseButton.LeftButton,
                             pos=cv.mapFromScene(QPointF(xy[0], -xy[1])))
            self.app.processEvents()
        self.preview(f)
        self.assertTrue(self.ok(f).isEnabled())
        self.assertIs(old, c.document.drawing)
        self.assertIsNotNone(c._repair_proposal)
        self.assertIn("separated_selected_piece_envelopes", f.findChild(QLabel, "layoutPreviewDetails").text())
        self.click(f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel))
        self.assertIsNone(c._repair_proposal)
        self.assertIs(old, c.document.drawing)

    def test_external_layout_reconnect_requires_human_confirmation(self):
        c = self.c
        old = c.document.drawing
        out = self.tool("preview_design_repair", {
            "entity_ids": [self.id], "selection_epoch": c.document.selection_epoch,
            "specification": {"operation": "layout", "mode": "reverse"}, **c.guard(),
        })
        self.assertTrue(out["requires_local_confirmation"])
        self.assertIs(old, c.document.drawing)
        f = self.menu("接回几何修整提案…")
        self.assertFalse(self.ok(f).isEnabled())
        self.preview(f)
        self.click(self.ok(f))
        self.assertEqual(c.document.drawing.entities[0].geometry.start, (8, 0))
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, old)

    def test_group_form_only_changes_metadata_after_confirm_and_undo(self):
        c = self.c
        other = c.create_line([3, 5], [7, 8], **c.guard())["entity_id"]
        c.select_entities([self.id, other])
        self.app.processEvents()
        old = c.document.drawing
        f = self.form("group")
        f.findChild(QLineEdit, "layoutName").setText("排版组合")
        self.preview(f)
        self.assertTrue(self.ok(f).isEnabled())
        self.assertIs(old, c.document.drawing)
        self.click(self.ok(f))
        actual = c.document.drawing
        self.assertEqual(actual.entities, old.entities)
        self.assertEqual(actual.groups[-1].entity_ids, (self.id, other))
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, old)
