"""Real menu, viewport picks and local confirmation, no synthetic confirm through MCP."""
from unittest import TestCase
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialogButtonBox, QPushButton, QSpinBox
import test_a206_node_mouse as ui


class TransformMouseTests(TestCase):
    setUpClass=classmethod(ui.NodeMouseTests.setUpClass.__func__)
    setUp=ui.NodeMouseTests.setUp
    click=ui.NodeMouseTests.click
    tool=ui.NodeMouseTests.tool
    menu=ui.NodeMouseTests.menu

    def test_real_two_picks_preview_and_one_undo(self):
        old=self.c.document.drawing
        bar=self.w.menuBar();top=next(a for a in bar.actions() if a.text()=="变换")
        QTest.mouseClick(bar,Qt.MouseButton.LeftButton,pos=bar.actionGeometry(top).center());self.app.processEvents()
        action=next(a for a in top.menu().actions() if a.text()=="精确变换与阵列…")
        QTest.mouseClick(top.menu(),Qt.MouseButton.LeftButton,pos=top.menu().actionGeometry(action).center())
        self.app.processEvents()
        f=self.w._operation_form
        keep=f.findChild(QCheckBox,"transformKeep")
        QTest.mouseClick(keep,Qt.MouseButton.LeftButton,pos=QPoint(8,keep.height()//2));self.app.processEvents()
        self.assertFalse(keep.isChecked())
        for name,xy in (("拾取基点 / 中心",(0,0)),("拾取目标点 / 轴上第二点",(4,3))):
            self.click(next(b for b in f.findChildren(QPushButton) if b.accessibleName()==name))
            cv=self.w.canvas
            self.assertTrue(cv.picking)
            QTest.mouseClick(cv.viewport(),Qt.MouseButton.LeftButton,pos=cv.mapFromScene(QPointF(xy[0],-xy[1])))
            self.app.processEvents()
        self.click(f.findChild(QPushButton,"commandPreview"))
        self.assertIs(old,self.c.document.drawing)
        self.click(f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok))
        line=self.c.document.drawing.entities[0].geometry
        self.assertAlmostEqual(line.start[0],4,delta=.12);self.assertAlmostEqual(line.start[1],3,delta=.12)
        self.c.undo(**self.c.guard());self.assertEqual(old,self.c.document.drawing)

    def test_position_limits_follow_mode_and_number_of_moving_items(self):
        other = self.c.create_line([0, 1], [8, 1], **self.c.guard())["entity_id"]
        self.c.select_entities([self.id, other])
        top = next(a for a in self.w.menuBar().actions() if a.text() == "变换")
        next(a for a in top.menu().actions() if a.text() == "精确变换与阵列…").trigger()
        self.app.processEvents()
        form = self.w._operation_form
        mode = form.findChild(QComboBox, "designTransformMode")
        count = next(w for w in form.findChildren(QSpinBox) if w.accessibleName().startswith("位置数"))
        mode.setCurrentIndex(mode.findData("polar"))
        self.assertEqual((count.minimum(), count.maximum()), (2, 65))
        mode.setCurrentIndex(mode.findData("along"))
        self.assertEqual((count.minimum(), count.maximum()), (1, 128))
        self.click(form.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel))

    def test_external_rotation_cancel(self):
        d=self.c.document;old=d.drawing
        result=self.tool("preview_design_repair",dict(entity_ids=[self.id],selection_epoch=d.selection_epoch,
                         specification=dict(operation="transform",mode="rotate",keep_original=True,
                                  base_mm=[0,0],reference_mm=[2,0],angle_deg=90),**self.c.guard()))
        self.assertTrue(result["requires_local_confirmation"])
        f=self.menu("接回几何修整提案…")
        self.click(f.findChild(QPushButton,"commandPreview"))
        self.click(f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel))
        self.assertIsNone(self.c._repair_proposal);self.assertIs(old,d.drawing)
