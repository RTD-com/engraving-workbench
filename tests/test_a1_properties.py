"""A-109 local acceptance code on self-built drawings. No private fixtures."""

from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLineEdit, QSpinBox

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.workspace_properties import layer_rows, selection_properties


class PropertyProjectionTests(unittest.TestCase):
    def test_mixed_is_based_on_raw_values_not_rendered_color_or_first_entity(self):
        c = Commands()
        c.create_layer("Cut", 4, **c.guard())
        c.create_layer("Other", 4, **c.guard())
        a = c.create_line((-13.25, -6), (7.75, 4), layer="Cut", **c.guard())["entity_id"]
        b = c.create_circle((17, -8), 3.25, layer="Other", **c.guard())["entity_id"]
        c.set_entity_style([a], color=4, **c.guard())
        c.set_entity_style([b], color=256, **c.guard())
        c.create_drawing_group("same-display", [b], **c.guard())
        c.select_entities([b, a])
        before = c.document.drawing, c.guard(), c.document.selection_epoch
        snap = selection_properties(c.document.drawing, c.document.selection)
        self.assertEqual(snap.ids, (b, a))
        self.assertEqual(snap.types.values, ("CIRCLE", "LINE"))
        self.assertEqual(snap.layers.values, ("Other", "Cut"))
        self.assertEqual(snap.colors.values, (256, 4))
        self.assertEqual(snap.groups.kind, "mixed")
        self.assertEqual(snap.sizes.values, ((6.5, 6.5), (21.0, 10.0)))
        self.assertEqual(snap.editable_count, 2)
        self.assertEqual(snap.overall_size, (33.5, 15.25))
        self.assertEqual((c.document.drawing, c.guard(), c.document.selection_epoch), before)

    def test_layer_state_distinguishes_hidden_frozen_locked_and_empty(self):
        c = Commands()
        for name in ("unused", "hidden", "freeze", "locked"):
            c.create_layer(name, **c.guard())
        a = c.create_circle((0, 0), 2, layer="hidden", **c.guard())["entity_id"]
        b = c.create_line((0, 0), (2, 1), layer="locked", **c.guard())["entity_id"]
        c.update_layer("hidden", off=True, **c.guard())
        c.update_layer("freeze", frozen=True, **c.guard())
        c.update_layer("locked", locked=True, **c.guard())
        c.select_entities([a, b])
        self.assertEqual(c.document.selection, (b,))
        snap = selection_properties(c.document.drawing, c.document.selection)
        self.assertEqual((snap.editable_count, snap.locked_count), (0, 1))
        self.assertEqual(snap.layers.value, "locked")
        rows = {row.name: row for row in layer_rows(c.document.drawing)}
        self.assertEqual(rows["unused"].count, 0)
        self.assertTrue(rows["hidden"].off)
        self.assertFalse(rows["hidden"].frozen)
        self.assertTrue(rows["freeze"].frozen)
        self.assertFalse(rows["freeze"].off)
        self.assertTrue(rows["locked"].visible)
        self.assertFalse(rows["locked"].editable)


class WorkspacePropertiesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.window = WorkbenchWindow(self.root)
        self.window.resize(1400, 900)
        self.window.show()
        self.app.processEvents()
        self.c = self.window.commands
        self.addCleanup(self._dispose_window)

    def _dispose_window(self):
        if self.window._operation_form is not None:
            self.window._operation_form.reject()
        self.window.hide()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def action(self, key):
        return next(a for a in self.window.actions() if a.property("catalogEntryId") == key)

    def snapshot(self):
        d = self.c.document
        return (d, d.drawing, d.id, d.revision, d.selection, d.selection_epoch,
                tuple(d._history), d._index, d._saved, d.dirty, d.project_path,
                tuple((p.name, p.read_bytes()) for p in sorted(self.root.iterdir()) if p.is_file()))

    def objects(self):
        self.c.create_layer("Outline", 3, **self.c.guard())
        self.c.create_layer("Marks", 3, **self.c.guard())
        a = self.c.create_line((-12, -4), (4, 9), layer="Outline", **self.c.guard())["entity_id"]
        b = self.c.create_circle((23, 8), 2.25, layer="Marks", **self.c.guard())["entity_id"]
        self.c.set_entity_style([a], color=3, **self.c.guard())
        self.c.set_entity_style([b], color=256, **self.c.guard())
        self.c.select_entities([b, a])
        return a, b

    def dialog(self):
        self.app.processEvents()
        result = self.window._operation_form
        self.assertIsNotNone(result)
        return result

    @staticmethod
    def field(dialog, kind, name):
        return next(w for w in dialog.findChildren(kind) if w.accessibleName() == name)

    @staticmethod
    def ok(dialog):
        return dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)

    def choose_layer(self, name):
        self.action("view.workspace_layers").trigger()
        model = self.window.layer_rows_model
        index = next(model.index(i, 0) for i, item in enumerate(model.rows) if item.name == name)
        self.window.layer_list.setCurrentIndex(index)
        self.app.processEvents()
        return index

    def test_readonly_mixed_selection_properties_and_panel_layout_do_not_edit(self):
        a, b = self.objects()
        group = self.c.create_drawing_group("Group A", [a], **self.c.guard())["group"]["id"]
        self.c.select_entities([b, a])
        before = self.snapshot()
        text = self.window.selection_details.text()
        for expected in ("类型：混合", "图层：混合", "自身 ACI：混合", "直接分组：混合",
                         "单件外框：混合", "可编辑：2/2"):
            self.assertIn(expected, text)
        self.assertEqual(self.window._properties_snapshot.ids, (b, a))
        self.assertIn(group, self.window.selection_details.toolTip())
        for key in ("view.workspace_layers", "view.workspace_properties", "view.workspace_reset"):
            self.action(key).trigger()
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.window.workspace_style.isEnabled())

    def test_style_defaults_keep_everything_and_explicit_mixed_color_change_is_one_edit(self):
        a, b = self.objects()
        before = self.snapshot()
        self.action("layer.entity_style").trigger()
        dlg = self.dialog()
        color = dlg.findChild(QSpinBox, "selectionColor")
        check = dlg.findChild(QCheckBox, "changeSelectionColor")
        self.assertFalse(check.isChecked())
        self.assertEqual(color.value(), -1)
        self.ok(dlg).click()
        self.assertEqual(self.snapshot(), before)

        self.action("layer.entity_style").trigger()
        dlg = self.dialog()
        color = dlg.findChild(QSpinBox, "selectionColor")
        check = dlg.findChild(QCheckBox, "changeSelectionColor")
        check.setChecked(True)
        self.ok(dlg).click()
        self.assertIs(self.window._operation_form, dlg)
        self.assertEqual(self.snapshot(), before)
        color.setValue(0)
        with patch.object(self.c, "set_entity_style", wraps=self.c.set_entity_style) as call:
            self.ok(dlg).click()
            self.assertEqual(call.call_args.args[0], [b, a])
            self.assertEqual(call.call_args.kwargs["color"], 0)
            self.assertIsNone(call.call_args.kwargs["layer"])
        self.assertEqual(self.c.document.revision, before[3] + 1)
        self.assertEqual(self.c.document.selection, (b, a))
        self.assertEqual([self.c.get_entity(self.c.document.id,i)["color"] for i in (a,b)], [0,0])
        self.assertEqual([self.c.get_entity(self.c.document.id,i)["layer"] for i in (a,b)], ["Outline","Marks"])
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, before[1])
        self.assertTrue(self.c.document.can_redo)

    def test_layer_only_style_preserves_raw_color_and_group_and_same_value_keeps_redo(self):
        a, b = self.objects()
        group = self.c.create_drawing_group("wood-group", [a,b], **self.c.guard())["group"]["id"]
        self.c.select_entities([b,a])
        before = self.c.document.drawing
        self.action("layer.entity_style").trigger()
        dlg = self.dialog()
        target = self.field(dlg, QComboBox, "目标图层")
        target.setCurrentIndex(target.findData("Outline"))
        self.ok(dlg).click()
        after = self.c.document.drawing
        self.assertEqual([self.c.get_entity(self.c.document.id,i)["color"] for i in (a,b)], [3,256])
        self.assertEqual(self.c.document.drawing.groups, before.groups)
        self.assertEqual(self.c.document.drawing.groups[0].id, group)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, before)
        snap = self.snapshot()
        self.action("layer.entity_style").trigger()
        self.ok(self.dialog()).click()
        self.assertEqual(self.snapshot(), snap)
        self.c.redo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, after)
        path = self.root / "example.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        self.c.open_project(path, **self.c.guard())
        self.assertEqual(self.c.document.drawing.groups, after.groups)
        self.assertEqual(self.c.document.drawing.entities, after.entities)

    def test_complete_layers_prefill_hidden_row_and_guard_stale_identity(self):
        a, b = self.objects()
        for name in ("Empty", "Frozen"):
            self.c.create_layer(name, **self.c.guard())
        self.c.update_layer("Frozen", frozen=True, **self.c.guard())
        self.c.update_layer("Marks", off=True, locked=True, **self.c.guard())
        self.assertTrue({"0","Outline","Marks","Empty","Frozen"} <=
                        {row.name for row in self.window.layer_rows_model.rows})
        old_index = self.choose_layer("Marks")
        old_stamp = self.window.layer_rows_model.stamp
        row = self.window.layer_rows_model.row_at(old_index, old_stamp)
        self.assertTrue(row.off and row.locked and not row.editable)
        self.assertFalse(self.window.workspace_layer_activate.isEnabled())
        self.assertTrue(self.window.workspace_layer_edit.isEnabled())
        self.window.workspace_layer_edit.click()
        dlg = self.dialog()
        self.assertEqual(self.field(dlg,QComboBox,"图层").currentText(), "Marks")
        boxes = {w.text(): w for w in dlg.findChildren(QCheckBox)}
        self.assertTrue(boxes["隐藏"].isChecked())
        self.assertTrue(boxes["锁定"].isChecked())
        # Explicit state changes via the existing update_layer form.
        boxes["隐藏"].setChecked(False)
        boxes["锁定"].setChecked(False)
        with patch.object(self.c,"update_layer",wraps=self.c.update_layer) as update:
            self.ok(dlg).click()
            self.assertEqual(update.call_args.args[0], "Marks")
        self.assertIsNone(self.window.layer_rows_model.row_at(old_index, old_stamp))
        self.assertEqual(self.c.document.selection, (a,))
        self.assertTrue(next(r for r in self.window.layer_rows_model.rows if r.name=="Marks").editable)

    def test_lock_guard_rejects_whole_batch_on_desktop_and_business_target(self):
        a, b = self.objects()
        self.c.update_layer("Marks", locked=True, **self.c.guard())
        self.c.select_entities([b,a])
        self.assertFalse(self.window.workspace_style.isEnabled())
        self.assertIn("可编辑：1/2", self.window.selection_details.text())
        before = self.snapshot()
        self.action("layer.entity_style").trigger()
        dlg = self.dialog()
        dlg.findChild(QCheckBox, "changeSelectionColor").setChecked(True)
        dlg.findChild(QSpinBox, "selectionColor").setValue(7)
        self.ok(dlg).click()
        self.assertEqual(self.snapshot(),before)
        dlg.reject()
        with self.assertRaises(WorkbenchError) as blocked:
            self.c.set_entity_style([a], layer="Marks", **self.c.guard())
        self.assertEqual(blocked.exception.code,"LAYER_NOT_EDITABLE")
        self.assertEqual(self.snapshot(),before)

    def test_activate_layer_is_view_preference_and_retires_old_capture(self):
        self.objects()
        self.c.create_layer("New work", **self.c.guard())
        self.action("draw.line.mouse").trigger()
        self.assertTrue(self.window.canvas.picking)
        before = self.snapshot()
        self.choose_layer("New work")
        self.window.workspace_layer_activate.click()
        self.assertEqual(self.window.active_layer(), "New work")
        self.assertFalse(self.window.canvas.picking)
        self.assertEqual(self.snapshot(), before)
        self.c.update_layer("New work", locked=True, **self.c.guard())
        self.assertNotEqual(self.window.active_layer(), "New work")
        self.assertIn("原绘制层不可用", self.window.active_layer_note.text())
        for row in tuple(self.c.document.drawing.layers):
            if not row.locked:
                self.c.update_layer(row.name, locked=True, **self.c.guard())
        self.assertFalse(self.window.active_layer_box.isEnabled())
        self.assertIn("没有可编辑", self.window.active_layer_note.text())

    def test_group_locate_uses_group_id_not_duplicate_name_and_keeps_hidden_out(self):
        a,b = self.objects()
        p = self.c.create_drawing_group("Same", [a], **self.c.guard())["group"]["id"]
        child = self.c.create_drawing_group("Same", [b], parent_id=p, **self.c.guard())["group"]["id"]
        self.c.select_entities([b])
        self.action("view.workspace_properties").trigger()
        before = self.snapshot()
        self.assertIn(child,self.window.selection_details.text())
        self.assertIn(p,self.window.selection_details.text())
        self.window.workspace_group.click()
        dlg = self.dialog()
        combo = self.field(dlg,QComboBox,"分组")
        self.assertEqual(combo.currentData(),child)
        dlg.reject()
        self.assertEqual(self.snapshot(),before)
        self.c.select_entities([b,a])
        self.window.workspace_group.click()
        dlg = self.dialog()
        combo = self.field(dlg,QComboBox,"分组")
        self.assertEqual(combo.currentIndex(),-1)
        before = self.snapshot()
        self.ok(dlg).click()
        self.assertEqual(self.snapshot(),before)
        combo.setCurrentIndex(combo.findData(p))
        self.ok(dlg).click()
        self.assertEqual(self.c.document.selection,(a,b))  # existing drawing order
        self.assertEqual(self.c.document.revision,before[3])
        self.c.update_layer("Marks",off=True,**self.c.guard())
        self.c.select_entities([a])
        self.window.workspace_group.click()
        dlg = self.dialog()
        self.assertEqual(self.field(dlg,QComboBox,"分组").currentData(),p)
        rev = self.c.document.revision
        self.ok(dlg).click()
        self.assertEqual(self.c.document.selection,(a,))
        self.assertEqual(self.c.document.revision,rev)

    def test_old_style_form_does_not_write_after_selection_aba_or_new_revision(self):
        a,b = self.objects()
        self.action("layer.entity_style").trigger()
        dlg = self.dialog()
        dlg.findChild(QCheckBox,"changeSelectionColor").setChecked(True)
        dlg.findChild(QSpinBox,"selectionColor").setValue(8)
        self.c.select_entities([a])
        self.c.select_entities([b,a])
        before = self.snapshot()
        self.ok(dlg).click()
        self.assertEqual(self.snapshot(),before)
        self.action("layer.entity_style").trigger()
        fresh = self.dialog()
        self.c.update_layer("Marks",locked=True, **self.c.guard())
        before = self.snapshot()
        self.ok(fresh).click()
        self.assertEqual(self.snapshot(),before)

    def test_reentrant_outgoing_form_cannot_rebind_old_style_to_new_selection(self):
        a,b = self.objects()
        original = self.window._command_form
        def changed(title):
            self.c.select_entities([a])
            return original(title)
        before = self.c.document.drawing, self.c.document.revision
        with patch.object(self.window, "_command_form", side_effect=changed):
            self.window.editor.set_style()
        self.assertEqual((self.c.document.drawing, self.c.document.revision),before)
        self.assertEqual(self.c.document.selection,(a,))
        self.assertIsNone(self.window._operation_form)
        self.assertIn("变化",self.window.status.text())
