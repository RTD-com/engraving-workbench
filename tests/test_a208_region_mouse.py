"""Real menu + button handling; the internal assistant cannot confirm this proposal."""
from unittest import TestCase
from PySide6.QtWidgets import QComboBox,QDialogButtonBox,QPlainTextEdit,QPushButton
import test_a206_node_mouse as mouse


class RegionMouseTests(TestCase):
    setUpClass=classmethod(mouse.NodeMouseTests.setUpClass.__func__)
    menu=mouse.NodeMouseTests.menu
    click=mouse.NodeMouseTests.click
    tool=mouse.NodeMouseTests.tool
    def setUp(self):
        mouse.NodeMouseTests.setUp(self)
        self.ids=[self.c.create_circle([0,0],d,**self.c.guard())["entity_id"] for d in (12,3)]
        self.c.select_entities(self.ids);self.app.processEvents()

    def test_read_only_menu(self):
        old=self.c.document.drawing
        f=self.menu("二维区域诊断…")
        self.assertIn("孔",f.findChild(QPlainTextEdit,"regionTopologyReport").toPlainText())
        self.click(f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok))
        self.assertIs(old,self.c.document.drawing)

    def test_parameter_change_revokes_preview_and_confirm_is_one_undo(self):
        old=self.c.document.drawing
        f=self.menu("区域布尔提案…")
        ok=f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        mode=f.findChild(QComboBox)
        preview=f.findChild(QPushButton,"commandPreview")
        self.assertFalse(ok.isEnabled())
        self.click(preview);self.assertTrue(ok.isEnabled())
        mode.setCurrentIndex(mode.findData("difference"));self.assertFalse(ok.isEnabled())
        self.click(f.findChild(QPushButton,"regionCheck"));self.assertIsNone(self.c._repair_proposal)
        self.assertIn("孔",f.findChild(QPlainTextEdit,"regionTopologyReport").toPlainText())
        self.click(preview);self.click(ok)
        self.assertEqual(len(self.c.document.drawing.entities),len(old.entities)+2)
        self.c.undo(**self.c.guard());self.assertEqual(old,self.c.document.drawing)

    def test_external_proposal_cancel_is_read_only(self):
        old=self.c.document.drawing
        report=self.tool("preview_design_repair",dict(entity_ids=self.ids,selection_epoch=self.c.document.selection_epoch,
                    specification=dict(operation="region_boolean",mode="difference",subject_ids=self.ids[:1]),**self.c.guard()))
        self.assertTrue(report["requires_local_confirmation"])
        f=self.menu("接回几何修整提案…")
        self.click(f.findChild(QPushButton,"commandPreview"))
        self.click(f.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel))
        self.assertIsNone(self.c._repair_proposal);self.assertIs(old,self.c.document.drawing)
