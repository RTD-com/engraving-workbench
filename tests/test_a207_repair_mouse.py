"""Exercise the actual menu, canvas mouse picker, preview button, and confirmation dialog."""
from unittest import TestCase
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QPushButton
from engraving.geometry import Line
import test_a206_node_mouse as mouse


class RepairMouseTests(TestCase):
    setUpClass = classmethod(mouse.NodeMouseTests.setUpClass.__func__)
    setUp = mouse.NodeMouseTests.setUp
    menu = mouse.NodeMouseTests.menu
    click = mouse.NodeMouseTests.click
    tool = mouse.NodeMouseTests.tool

    def test_select_boundary_then_target_and_pick_extension_end_on_canvas(self):
        edge=self.c.create_line([13,-4],[13,4],**self.c.guard())["entity_id"]
        self.c.select_entities([edge,self.id])
        self.app.processEvents()
        f=self.menu("二维几何修整…");mode=f.findChild(QComboBox,"designRepairMode")
        mode.setCurrentIndex(mode.findData("extend"))
        self.click(f.findChild(QPushButton,"repairTarget"))
        canvas=self.w.canvas
        self.assertTrue(canvas.picking)
        QTest.mouseClick(canvas.viewport(),Qt.MouseButton.LeftButton,pos=canvas.mapFromScene(QPointF(7,0)))
        self.app.processEvents()
        self.assertFalse(canvas.picking)
        ok=f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(ok.isEnabled())
        self.click(f.findChild(QPushButton,"commandPreview"));self.assertTrue(ok.isEnabled())
        self.assertEqual(self.c.document.drawing.entities[0].geometry,Line((0,0),(8,0)))
        self.click(ok)
        self.assertEqual(self.c.document.drawing.entities[0].geometry,Line((0,0),(13,0)))
        self.assertEqual(self.c.document.drawing.entities[1].geometry,Line((13,-4),(13,4)))
        self.c.undo(**self.c.guard());self.assertEqual(self.c.document.drawing.entities[0].geometry.end,(8,0))

    def test_external_offset_must_be_reviewed_and_cancel_never_commits(self):
        args=dict(entity_ids=[self.id],selection_epoch=self.c.document.selection_epoch,
                  specification=dict(operation="offset",side="left",distance_mm=2,join="round"),**self.c.guard())
        for button,count in ((QDialogButtonBox.StandardButton.Cancel,1),(QDialogButtonBox.StandardButton.Ok,2)):
            self.tool("preview_design_repair",args)
            f=self.menu("接回几何修整提案…")
            buttons=f.findChild(QDialogButtonBox)
            self.assertFalse(buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
            self.click(f.findChild(QPushButton,"commandPreview"));self.click(buttons.button(button))
            self.assertEqual(len(self.c.document.drawing.entities),count)
        self.assertEqual(self.c.document.drawing.entities[-1].geometry,Line((0,2),(8,2)))
