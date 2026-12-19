"""Actual two-recipe Qt window for one inactive in-memory project draft."""
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QLineEdit, QPlainTextEdit, QPushButton

from engraving import storage
from engraving.document import WorkbenchError
import test_engraving_recipe_pair_desktop as desktop
import test_s18_r12_l_perimeter_two_pair as native

_INSPECT = "inspect_project_recipe_pair_draft"
_STORE = "store_project_recipe_pair_draft"
_REMOVE = "remove_project_recipe_pair_draft"
_REBIND = "rebind_project_recipe_pair_draft"
_CAPTURE = "capture_engraving_recipe_pair_preset"
_PREPARE = "prepare_engraving_recipe_pair"


class S21ProjectRecipePairDraftDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp

    def tool(self, name, params):
        return self.read_mcp(params, tool=name)

    def public(self, base=(21.125, -27.375), *, mirror=False):
        path = self.workspace / "offline-two-recipes.dxf"
        shape = native.authored_r12(path, base, mirror=mirror)
        self.c.import_dxf(path, source_unit="mm", preserve_layer_state=True, **self.c.guard())
        return native.declaration(self.c, shape, region_first=mirror)

    def handoff(self, declarations):
        return self.tool(_PREPARE, declarations | self.c.guard())["handoff"]

    def open(self):
        desktop.EngravingRecipePairDesktopTests.open(self)
        prefix = "engravingRecipePairDraft"
        for key, cls in (
            ("Name", QLineEdit), ("Status", QLabel), ("Report", QPlainTextEdit),
            *((key, QPushButton) for key in ("Inspect", "Store", "Replace", "Remove", "Confirm", "Cancel", "Rebind", "Load")),
        ):
            widget = self.dialog.findChild(cls, prefix+key)
            self.assertIsNotNone(widget, key)
            setattr(self, "draft_"+key, widget)

    def tab(self):
        self.assertEqual(self.w_Tabs.tabText(3), "配方预设")
        self.assertEqual(self.w_Tabs.tabText(4), "工程配方草稿")
        self.w_Tabs.setCurrentIndex(4)

    def checked(self, handoff):
        self.w_Tabs.setCurrentIndex(0)
        self.w_Input.setPlainText(json.dumps(handoff, ensure_ascii=False))
        self.w_Inspect.click()
        self.assertIn("尚未计算刀路", self.w_Status.text())

    def saved_entry(self, handoff, name):
        preset = self.tool(_CAPTURE, dict(handoff=handoff, **self.c.guard()))
        # Construct the setup on Qt's main thread. The registered bridge is
        # independently used for the same read-only evidence and revived handoff.
        return self.c.store_project_recipe_pair_draft(name, handoff, preset["preset"]["preset_hash"],
                                                      **self.c.guard())["draft"]

    def identity(self, entry):
        return dict(draft_id=entry["id"], record_hash=entry["record_hash"], **self.c.guard())

    def test_actual_store_save_as_reopen_rebind_load_and_separate_review(self):
        c = self.c
        decl, ids = self.public((591_156.75, -457_923.125), mirror=True)
        decl["operations"][1]["recipe"].update(feed_mm_min=122.5, spindle_rpm=3781.)
        handoff = self.handoff(decl)
        c.select_entities([ids["Keep"]])
        self.open()
        old_revision = c.document.revision
        before_files = self.state()[-1]
        with (patch.object(c, _INSPECT, wraps=getattr(c, _INSPECT)) as read,
              patch.object(c, _STORE, wraps=getattr(c, _STORE)) as store,
              patch.object(c, "_engraving_recipe_pair_snapshot") as calculate,
              patch.object(storage, "save_project") as write):
            self.tab()
            read.assert_not_called()
            self.assertFalse(self.draft_Store.isEnabled())
            self.assertFalse(self.draft_Rebind.isEnabled())
            self.assertFalse(self.draft_Load.isEnabled())
            self.draft_Inspect.click()
            self.assertIn("没有离线配方草稿", self.draft_Report.toPlainText())
            self.draft_Name.setText("凸纹与外框 初稿")
            self.draft_Store.clicked.emit()
            store.assert_not_called()
            self.checked(handoff)
            self.tab()
            self.assertFalse(self.draft_Store.isEnabled(), "editing the handoff retired the previous inspection")
            self.draft_Inspect.click()
            self.assertTrue(self.draft_Store.isEnabled())
            QTest.keyClick(self.draft_Name, Qt.Key.Key_Return)
            self.assertTrue(self.dialog.isVisible())
            store.assert_not_called()
            self.draft_Store.click()
            store.assert_called_once()
            values = store.call_args
            self.assertEqual(values.args[:2], ("凸纹与外框 初稿", handoff))
            read.assert_called()
            calculate.assert_not_called()
            write.assert_not_called()
        self.assertEqual(c.document.revision, old_revision+1)
        self.assertIn("已在工程内存存入草稿，未写盘", self.draft_Status.text())
        self.assertFalse(self.draft_Inspect.isEnabled())
        self.assertFalse(self.w_Inspect.isEnabled())
        self.assertFalse(self.w_Calculate.isEnabled())
        self.assertTrue(c.document.dirty)
        self.assertEqual(c.document.selection, (ids["Keep"],))
        self.assertEqual(self.state()[-1], before_files)
        entry = self.tool(_INSPECT, c.guard())["draft"]
        self.assertEqual(values.args[2], entry["preset"]["preset_hash"])
        self.assertNotIn("feed_mm_min", json.dumps(entry))
        self.assertEqual(c.cam_list(c.document.id)["operations"], [])
        self.dialog.reject()

        self.window.undo_action.trigger()
        self.assertEqual(self.tool(_INSPECT, c.guard())["status"], "empty")
        self.window.redo_action.trigger()
        self.assertEqual(self.tool(_INSPECT, c.guard())["draft"], entry)
        identity_before = c.document.id
        path = self.workspace / "explicitly-reviewed.cad.json"
        c.save_project_as(path, **c.guard())
        self.assertEqual(json.loads(path.read_text("utf-8"))["schema_version"], 11)
        c.open_project(path, **c.guard())
        self.assertNotEqual(c.document.id, identity_before)
        actual = self.tool(_REBIND, self.identity(entry))
        before = self.state()
        self.open()
        self.w_Input.setPlainText("尚未核对、预留的手工文本")
        self.tab()
        with (patch.object(c, _REBIND, wraps=getattr(c, _REBIND)) as rebind,
              patch.object(c, "_engraving_recipe_pair_snapshot", wraps=c._engraving_recipe_pair_snapshot) as calculate,
              patch.object(storage, "save_project") as write):
            self.draft_Inspect.click()
            self.assertIn("凸纹与外框 初稿", self.draft_Report.toPlainText())
            self.assertIn(entry["record_hash"], self.draft_Report.toPlainText())
            self.assertIn(entry["id"], self.draft_Report.toPlainText())
            rebind.assert_not_called()
            self.assertTrue(self.draft_Rebind.isEnabled())
            self.assertFalse(self.draft_Load.isEnabled())
            self.draft_Rebind.click()
            rebind.assert_called_once_with(entry["id"], entry["record_hash"], **c.guard())
            self.assertEqual(self.w_Input.toPlainText(), "尚未核对、预留的手工文本")
            self.assertTrue(self.draft_Load.isEnabled())
            self.draft_Load.click()
            self.assertEqual(self.w_Input.toPlainText(), actual["handoff_json"])
            self.assertEqual(self.w_Tabs.currentIndex(), 0)
            self.assertTrue(self.w_Input.hasFocus())
            self.assertFalse(self.w_Calculate.isEnabled())
            self.assertFalse(self.w_Tabs.isTabEnabled(1))
            self.w_Inspect.click()
            self.assertTrue(self.w_Calculate.isEnabled())
            calculate.assert_not_called()
            self.w_Calculate.click()
            calculate.assert_called_once_with(**actual["handoff"])
            write.assert_not_called()
        self.assertEqual(self.state(), before)

    def test_replace_and_remove_require_the_seen_identity_and_separate_confirmation(self):
        c = self.c
        decl, _ = self.public()
        first = self.saved_entry(self.handoff(decl), "原草稿")
        newer = deepcopy(decl)
        newer["operations"][1]["recipe"]["stepover_mm"] = 2.125
        handoff = self.handoff(newer)
        before = self.state()
        self.open()
        self.checked(handoff)
        self.tab()
        self.draft_Inspect.click()
        self.assertIn("原草稿", self.draft_Report.toPlainText())
        self.draft_Name.setText("后续草稿")
        with patch.object(c, _STORE, wraps=getattr(c, _STORE)) as store:
            self.draft_Store.clicked.emit()
            self.draft_Replace.click()
            self.assertTrue(self.draft_Confirm.isEnabled())
            self.assertIn("替换", self.draft_Confirm.text())
            self.w_Tabs.setCurrentIndex(3)
            self.tab()
            self.assertFalse(self.draft_Confirm.isEnabled())
            self.draft_Confirm.clicked.emit()
            self.assertEqual(self.state(), before)
            self.draft_Replace.click()
            self.draft_Cancel.click()
            self.assertFalse(self.draft_Confirm.isEnabled())
            store.assert_not_called()
            self.draft_Replace.click()
            self.draft_Confirm.click()
            store.assert_called_once()
            self.assertEqual(store.call_args.kwargs["expected_draft_id"], first["id"])
            self.assertEqual(store.call_args.kwargs["expected_record_hash"], first["record_hash"])
        changed = self.tool(_INSPECT, c.guard())["draft"]
        self.assertEqual(changed["name"], "后续草稿")
        self.assertEqual(changed["id"], first["id"])
        self.assertNotEqual(changed["record_hash"], first["record_hash"])
        self.assertIn("替换草稿，未写盘", self.draft_Status.text())
        self.assertFalse(self.draft_Inspect.isEnabled())
        self.dialog.reject()

        before = self.state()
        self.open()
        self.tab()
        with patch.object(c, _REMOVE, wraps=getattr(c, _REMOVE)) as remove:
            self.draft_Remove.clicked.emit()
            self.draft_Inspect.click()
            self.draft_Remove.click()
            self.assertTrue(self.draft_Confirm.isEnabled())
            self.assertIn("移除", self.draft_Confirm.text())
            remove.assert_not_called()
            self.assertEqual(self.state(), before)
            self.draft_Confirm.click()
            remove.assert_called_once_with(changed["id"], changed["record_hash"],
                                          document_id=c.document.id, expected_revision=c.document.revision-1)
        self.assertEqual(self.tool(_INSPECT, c.guard())["status"], "empty")
        self.assertIn("移除草稿，未写盘", self.draft_Status.text())
        self.assertEqual(self.state()[-1], before[-1])
        self.dialog.reject()
        self.window.undo_action.trigger()
        self.assertEqual(self.tool(_INSPECT, c.guard())["draft"], changed)

    def test_bad_evidence_input_aba_hidden_and_external_revisions_retire_old_requests(self):
        c = self.c
        decl, ids = self.public()
        handoff = self.handoff(decl)
        self.open()
        self.checked(handoff)
        self.tab()
        self.draft_Inspect.click()
        self.draft_Name.setText("动作前名称")
        actual = c.capture_engraving_recipe_pair_preset

        def changed(*args, **kwargs):
            outcome = actual(*args, **kwargs)
            text = self.draft_Name.text()
            self.draft_Name.setText("被打断")
            self.draft_Name.setText(text)
            return outcome

        def hidden(*args, **kwargs):
            outcome = actual(*args, **kwargs)
            self.dialog.hide()
            self.dialog.show()
            self.app.processEvents()
            return outcome

        before = self.state()
        with patch.object(c, _STORE, wraps=getattr(c, _STORE)) as store:
            for interrupt in (changed, hidden):
                with patch.object(c, _CAPTURE, side_effect=interrupt):
                    self.draft_Store.click()
                store.assert_not_called()
        self.assertFalse(self.draft_Store.isEnabled())
        self.assertEqual(self.state(), before)
        self.dialog.reject()

        entry = self.saved_entry(handoff, "来源保护")
        c.update_layer("Retain", locked=True, **c.guard())
        self.open()
        self.tab()
        self.draft_Inspect.click()
        text = self.draft_Report.toPlainText()
        self.assertIn("原对象锁定", text)
        self.assertIn(ids["Retain"], text)
        self.assertFalse(self.draft_Rebind.isEnabled())
        with patch.object(c, _REBIND, wraps=getattr(c, _REBIND)) as rebind:
            self.draft_Rebind.clicked.emit()
            rebind.assert_not_called()
        self.dialog.reject()
        c.undo(**c.guard())
        self.open()
        self.tab()
        self.draft_Inspect.click()
        with patch.object(c, _REBIND, side_effect=WorkbenchError("STALE_PROJECT_RECIPE_DRAFT_SOURCE", "证据已变化")):
            self.draft_Rebind.click()
        self.assertFalse(self.draft_Load.isEnabled())
        self.assertIn("证据已变化", self.draft_Status.text())
        self.draft_Inspect.click()
        self.draft_Rebind.click()
        self.assertTrue(self.draft_Load.isEnabled())
        c.move_entities([ids["Retain"]], (0, .125), **c.guard())
        self.assertFalse(self.draft_Load.isEnabled())
        self.assertFalse(self.draft_Inspect.isEnabled())
        self.assertEqual(self.draft_Report.toPlainText(), "")
        self.draft_Load.clicked.emit()
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.dialog.reject()
        self.open()
        self.tab()
        self.draft_Inspect.click()
        self.assertIn("原几何已变化", self.draft_Report.toPlainText())
        self.assertFalse(self.draft_Rebind.isEnabled())
        self.assertEqual(self.tool(_INSPECT, c.guard())["draft"], entry)

        self.dialog.reject()
        drawing = c.document.drawing
        c.document.edit(replace(drawing, entities=tuple(item for item in drawing.entities if item.id != ids["Retain"])))
        c._changed()
        self.open()
        self.tab()
        self.draft_Inspect.click()
        self.assertIn("原对象缺失", self.draft_Report.toPlainText())
        self.assertIn(ids["Retain"], self.draft_Report.toPlainText())
        self.assertTrue(self.draft_Remove.isEnabled())
        self.assertFalse(self.draft_Rebind.isEnabled())
        self.assertFalse(self.draft_Load.isEnabled())
