"""Menu and viewport input + genuine desktop confirmation of a registered MCP proposal."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import QCoreApplication,QEvent,QPointF,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QComboBox,QDialogButtonBox,QPushButton
from engraving.desktop import WorkbenchWindow
from engraving.geometry import Line
from engraving.mcp_bridge import make_server
import test_s17_split_convex_line_toolpath as registered


class NodeMouseTests(unittest.TestCase):
    tool=registered.SplitConvexLineToolpathTests.tool
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w=WorkbenchWindow(self.workspace);self.c=self.w.commands
        self.server=make_server(self.workspace)
        def close():
            self.w.hide();self.w.deleteLater()
            QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);self.app.processEvents()
        self.addCleanup(close)
        self.w.resize(1050,740);self.w.show();self.app.processEvents()
        self.id=self.c.create_line([0,0],[8,0],**self.c.guard())["entity_id"]
        self.c.select_entities([self.id]);self.app.processEvents()
        c=self.w.canvas;c.resetTransform();c.scale(9,9);c.centerOn(QPointF())

    def menu(self,name):
        bar=self.w.menuBar();edit=next(a for a in bar.actions() if a.text()=="编辑")
        QTest.mouseClick(bar,Qt.MouseButton.LeftButton,pos=bar.actionGeometry(edit).center())
        self.app.processEvents()
        menu=edit.menu();action=next(a for a in menu.actions() if a.text()==name)
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu,Qt.MouseButton.LeftButton,pos=menu.actionGeometry(action).center())
        self.app.processEvents()
        return self.w._operation_form

    def click(self,b):
        self.assertTrue(b.isEnabled());QTest.mouseClick(b,Qt.MouseButton.LeftButton);self.app.processEvents()

    def test_mouse_pick_anchor_insert_preview_edit_invalidates_and_undo(self):
        f=self.menu("原生节点编辑…")
        mode=f.findChild(QComboBox,"nodeMode");mode.setCurrentIndex(mode.findData("insert"))
        self.click(f.findChild(QPushButton,"nodePick"))
        c=self.w.canvas
        self.assertTrue(c.picking);self.assertTrue(c.node_guides)
        QTest.mouseClick(c.viewport(),Qt.MouseButton.LeftButton,pos=c.mapFromScene(QPointF()))
        self.app.processEvents()
        self.assertEqual(f.findChild(QComboBox,"nodeIndex").currentData(),0)
        self.click(f.findChild(QPushButton,"nodeHalf"));self.click(f.findChild(QPushButton,"commandPreview"))
        ok=f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        self.assertTrue(ok.isEnabled())
        mode.setCurrentIndex(mode.findData("delete"));self.assertFalse(ok.isEnabled())
        mode.setCurrentIndex(mode.findData("insert"));self.click(f.findChild(QPushButton,"commandPreview"))
        self.click(ok)
        g=self.c.document.drawing.entities[0].geometry
        self.assertEqual([v.xy for v in g.vertices],[(0,0),(4,0),(8,0)])
        self.c.undo(**self.c.guard());self.assertEqual(self.c.document.drawing.entities[0].geometry,Line((0,0),(8,0)))

    def test_external_current_proposal_only_after_manual_ok_and_not_after_cancel(self):
        spec={"entity_ids":[self.id],"selection_epoch":self.c.document.selection_epoch,
              "specification":{"operation":"insert","index":0,"t":.25},**self.c.guard()}
        self.tool("preview_node_edit",spec)
        f=self.menu("接回外部节点提议…");buttons=f.findChild(QDialogButtonBox)
        self.assertFalse(buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        self.click(f.findChild(QPushButton,"commandPreview"));self.click(buttons.button(QDialogButtonBox.StandardButton.Cancel))
        self.assertIsInstance(self.c.document.drawing.entities[0].geometry,Line)
        self.tool("preview_node_edit",spec)
        f=self.menu("接回外部节点提议…");self.click(f.findChild(QPushButton,"commandPreview"))
        self.click(f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok))
        self.assertEqual(self.c.document.drawing.entities[0].geometry.vertices[1].xy,(2,0))


    def test_press_drag_release_records_only_preview_parameters_until_ok(self):
        f=self.menu("原生节点编辑…")
        mode=f.findChild(QComboBox,"nodeMode");mode.setCurrentIndex(mode.findData("move"))
        self.click(f.findChild(QPushButton,"nodeDrag"))
        c=self.w.canvas
        start,end=(c.mapFromScene(QPointF(x,-y)) for x,y in ((0,0),(3,4)))
        QTest.mousePress(c.viewport(),Qt.MouseButton.LeftButton,pos=start)
        QTest.mouseMove(c.viewport(),end)
        QTest.mouseRelease(c.viewport(),Qt.MouseButton.LeftButton,pos=end)
        self.app.processEvents()
        self.assertEqual(self.c.document.drawing.entities[0].geometry.start,(0,0))
        self.click(f.findChild(QPushButton,"commandPreview"))
        self.click(f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok))
        xy=self.c.document.drawing.entities[0].geometry.start
        self.assertAlmostEqual(xy[0],3,delta=.12);self.assertAlmostEqual(xy[1],4,delta=.12)
