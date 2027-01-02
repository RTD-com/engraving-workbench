"""A-101: local-only catalogue acceptance on synthetic drawings and registered tools."""

import asyncio
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QLineEdit, QPlainTextEdit,
    QPushButton, QToolButton, QTreeWidget,
)

from menu_test_support import entries
from engraving.catalog_bridge import registered_catalog_tools
from engraving.command_catalog import definition_issues
from engraving.commands import PUBLIC_TOOLS
from engraving.desktop import CommandTab, WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server


def canonical_path(path):
    """Compare path components, independent of presentation spacing."""
    return tuple(part.strip() for part in re.split(r"→|/|>", path) if part.strip())


class A1CommandCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "sentinel.txt").write_bytes(b"synthetic catalogue sentinel")
        self.window = WorkbenchWindow(self.workspace)
        self.commands = self.window.commands
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def snapshot(self):
        doc = self.commands.document
        return (
            doc, self.commands.get_document(), doc.drawing, doc.selection,
            doc.selection_epoch, tuple(doc._history), doc._index, doc._saved,
            tuple((p.relative_to(self.workspace).as_posix(), p.read_bytes())
                  for p in sorted(self.workspace.rglob("*")) if p.is_file()),
            self.window.canvas.picking, self.window._operation_form, self.window._cam_dock,
        )

    def catalogue(self):
        before = self.snapshot()
        # Building a description must neither execute a bridge handler nor run a
        # command. Registration and parameter inspection themselves are allowed.
        with patch("engraving.mcp_bridge.request_tool", side_effect=AssertionError("unexpected IPC")), \
             patch.object(self.commands, "call_local", side_effect=AssertionError("unexpected dispatch")):
            data = self.window.command_catalog()
        self.assertEqual(before, self.snapshot())
        json.dumps(data, ensure_ascii=False, allow_nan=False)
        return data

    def action(self, entry):
        hits = [a for a in self.window.actions() if a.property("catalogEntryId") == entry]
        self.assertEqual(len(hits), 1, entry)
        return hits[0]

    def row_for_title(self, catalogue, title):
        hits = [r for r in catalogue["desktop"].values() if r["title"] == title]
        self.assertEqual(len(hits), 1, title)
        return hits[0]

    def state(self, data, entry, expected, code=None):
        row = data["desktop"][entry]["availability"]
        self.assertEqual(row["state"], expected, entry)
        if code is not None:
            self.assertEqual(row["code"], code, entry)
        if expected == "blocked":
            self.assertTrue(row["code"], entry)

    def test_every_actual_action_path_and_shortcut_has_a_stable_definition(self):
        data = self.catalogue()
        desktop = data["desktop"]
        self.assertFalse(data["problems"])
        actual_menus = {}

        def collect(menu, prefix):
            for action in menu.actions():
                if action.isSeparator():
                    continue
                if action.menu() is not None:
                    collect(action.menu(), (*prefix, action.text()))
                else:
                    entry = action.property("catalogEntryId")
                    self.assertIsInstance(entry, str, (*prefix, action.text()))
                    actual_menus.setdefault(entry, set()).add((*prefix, action.text()))

        collect(self.window.menuBar(), ())
        actual_actions = {action.property("catalogEntryId"): action
                          for action in self.window.actions() if not action.isSeparator()}
        self.assertNotIn(None, actual_actions)
        self.assertEqual(len(actual_actions), len(self.window.actions()))
        self.assertEqual(set(desktop), set(actual_actions))
        self.assertEqual(set(actual_menus), set(actual_actions))

        toolbar_entries = set()
        for button in self.window.findChildren(QToolButton):
            if isinstance(button, CommandTab):
                for path in entries(button.menu()):
                    action = path[-1]
                    if not action.isSeparator():
                        entry = action.property("catalogEntryId")
                        toolbar_entries.add(entry)
                        self.assertTrue(desktop[entry]["toolbar_paths"], entry)
                        self.assertIs(actual_actions[entry], action)
            elif button.defaultAction() is not None:
                action = button.defaultAction()
                entry = action.property("catalogEntryId")
                toolbar_entries.add(entry)
                self.assertTrue(desktop[entry]["toolbar_paths"], entry)
                self.assertIs(actual_actions[entry], action)
        self.assertTrue(toolbar_entries)
        self.assertEqual(toolbar_entries, {key for key, row in desktop.items() if row["toolbar_paths"]})

        for entry, action in actual_actions.items():
            with self.subTest(entry=entry):
                row = desktop[entry]
                self.assertEqual(row["entry_id"], entry)
                self.assertEqual(row["command_id"], action.property("catalogCommandId"))
                self.assertIn(entry, data["commands"][row["command_id"]])
                self.assertEqual(row["title"], action.text())
                self.assertEqual({canonical_path(p) for p in row["menu_paths"]}, actual_menus[entry])
                self.assertEqual(set(row["shortcuts"]),
                                 {key.toString(QKeySequence.SequenceFormat.PortableText)
                                  for key in action.shortcuts() if not key.isEmpty()})
                self.assertEqual(row["qt_enabled"], action.isEnabled())
                self.assertTrue(all(callable(getattr(self.commands, name, None)) or
                                    callable(getattr(self.window.trace, name, None))
                                    for name in row["business"]))
                self.assertTrue(all(param["name"] and param["unit"] for param in row["parameters"]))
                if not row["mcp"]:
                    self.assertTrue(row["mcp_reason"], entry)

        keys = [key for entries in data["commands"].values() for key in entries]
        self.assertCountEqual(keys, desktop.keys())
        self.assertEqual(desktop["draw.circle.form"]["command_id"], "draw.circle")
        self.assertEqual(desktop["draw.circle.mouse"]["command_id"], "draw.circle")
        self.assertEqual(desktop["draw.circle.form"]["business"], desktop["draw.circle.mouse"]["business"])
        self.assertIn("create_circle", desktop["draw.circle.form"]["business"])
        self.assertIn("create_circle", desktop["draw.circle.form"]["mcp"])
        self.assertIn("mm", {p["unit"] for p in desktop["draw.circle.form"]["parameters"]})

    def test_blank_circle_mixed_locked_and_history_use_honest_target_state(self):
        data = self.catalogue()
        self.state(data, "draw.circle.form", "ready")
        self.state(data, "transform.move", "blocked", "NO_SELECTION")
        self.state(data, "history.undo", "blocked", "NO_UNDO")
        self.state(data, "history.redo", "blocked")
        self.assertFalse(data["desktop"]["history.undo"]["qt_enabled"])
        self.assertTrue(self.row_for_title(data, "新建工程")["mcp_reason"])
        self.assertFalse(data["desktop"]["file.new"]["mcp"])

        circle = self.commands.create_circle((2, 8), 3, **self.commands.guard())["entity_id"]
        self.commands.select_entities([circle])
        data = self.catalogue()
        self.state(data, "transform.move", "ready")
        self.state(data, "history.undo", "ready")
        self.state(data, self.row_for_title(data, "数值编辑对象…")["entry_id"], "ready")
        self.assertTrue(data["desktop"]["history.undo"]["qt_enabled"])
        self.commands.create_layer("synthetic-locked", **self.commands.guard())
        line = self.commands.create_line((-6, 9), (8, 13), layer="synthetic-locked",
                                         **self.commands.guard())["entity_id"]
        self.commands.select_entities([circle, line])
        data = self.catalogue()
        self.state(data, "transform.move", "ready")
        self.state(data, self.row_for_title(data, "数值编辑对象…")["entry_id"], "blocked",
                   "SINGLE_TARGET_REQUIRED")

        self.commands.update_layer("synthetic-locked", locked=True, **self.commands.guard())
        self.commands.select_entities([line])
        data = self.catalogue()
        # A visible locked target is selectable and inspectable, but not writable.
        self.assertEqual(self.commands.document.selection, (line,))
        self.state(data, "selection.all", "ready")
        self.state(data, "transform.move", "blocked", "LAYER_NOT_EDITABLE")
        self.assertEqual(self.commands.get_selection(self.commands.document.id)["count"], 1)
        self.commands.select_entities([circle, line])
        self.state(self.catalogue(), "transform.move", "blocked", "LAYER_NOT_EDITABLE")
        before = self.snapshot()
        with self.assertRaises(WorkbenchError) as raised:
            self.commands.move_entities([circle, line], (2, 0), **self.commands.guard())
        self.assertEqual(raised.exception.code, "LAYER_NOT_EDITABLE")
        self.assertEqual(before, self.snapshot())
        self.commands.undo(**self.commands.guard())
        self.state(self.catalogue(), "history.redo", "ready")
        self.commands.redo(**self.commands.guard())
        self.state(self.catalogue(), "history.redo", "blocked")

    def test_locate_unassigned_stays_ready_with_hidden_only_or_empty_drawing(self):
        self.state(self.catalogue(), "contour.locate_unassigned", "ready")
        self.commands.create_layer("hidden-only", **self.commands.guard())
        hidden_line = self.commands.create_line((0, 0), (10, 0), layer="hidden-only",
                                                **self.commands.guard())["entity_id"]
        self.commands.update_layer("hidden-only", off=True, **self.commands.guard())
        data = self.catalogue()
        self.state(data, "contour.locate_unassigned", "ready")
        roles = self.commands.list_contour_roles(**self.commands.guard(), unassigned_only=True)
        self.assertEqual([row["entity_id"] for row in roles["roles"]], [hidden_line])

    def test_saved_operation_dependency_is_not_a_machine_permission(self):
        before = self.row_for_title(self.catalogue(), "删除保存的工序…")
        self.assertEqual(before["availability"]["state"], "blocked")
        self.assertEqual(before["availability"]["code"], "NO_SAVED_OPERATION")
        line = self.commands.create_line((-6, 9), (8, 13), **self.commands.guard())["entity_id"]
        # Same public on-line preview/commit inputs as the existing S13 synthetic regressions.
        spec = {"mode": "on_line", "work_origin_mm": [-10, 5], "stock_bounds_mm": [0, 0, 60, 50],
                "tool_diameter_mm": 2, "depth_mm": 3, "max_stepdown_mm": 1, "safety_z_mm": 6}
        guard = self.commands.guard()
        preview = self.commands.cam_preview([line], spec, **guard)
        self.commands.cam_commit([line], spec, **guard, plan_hash=preview["plan_hash"],
                                 request_id="catalogue-synthetic")
        data = self.catalogue()
        self.assertEqual(data["desktop"][before["entry_id"]]["availability"]["state"], "ready")
        self.assertIn("cam_preview", data["mcp_tools"])
        self.assertIn("cam_commit", data["mcp_tools"])
        self.assertNotEqual(data["mcp_tools"]["cam_preview"]["effect"], data["mcp_tools"]["cam_commit"]["effect"])

    def test_catalogue_matches_actual_mcp_registration_and_does_not_grant_permissions(self):
        data = self.catalogue()
        with patch("engraving.mcp_bridge.request_tool", side_effect=AssertionError("registration did IPC")):
            actual = {tool.name: tool for tool in asyncio.run(make_server(self.workspace).list_tools())}
        self.assertEqual(set(actual), PUBLIC_TOOLS)
        self.assertEqual(set(data["mcp_tools"]), set(actual))
        for name, tool in actual.items():
            with self.subTest(tool=name):
                row = data["mcp_tools"][name]
                self.assertTrue(row["admitted"])
                self.assertEqual({p["name"] for p in row["parameters"]},
                                 set(tool.input_schema.get("properties", {})))
                self.assertEqual({p["name"] for p in row["parameters"] if p["required"]},
                                 set(tool.input_schema.get("required", [])))
        declared = {name for row in data["desktop"].values() for name in row["mcp"]}
        self.assertLessEqual(declared, set(actual))
        for name in ("get_document", "get_selection", "list_entities"):
            self.assertIn(name, actual)
            self.assertEqual(data["mcp_tools"][name]["effect"], "read")
        for name in ("new_project", "new_blank_project", "save", "save_current_project", "select_entities",
                     "call_local", "write_eng", "machine_start"):
            self.assertNotIn(name, actual)
            with self.assertRaises(WorkbenchError) as raised:
                self.commands.call_local(name, {}, self.workspace)
            self.assertEqual(raised.exception.code, "UNKNOWN_TOOL")
        # File paths from the desktop are not authorization for the bridge.
        outside = self.workspace.parent / "a1-catalogue-outside.cad.json"
        with self.assertRaises(WorkbenchError) as raised:
            self.commands.call_local("save_project_as", {"path": str(outside), **self.commands.guard()},
                                     self.workspace)
        self.assertEqual(raised.exception.code, "PATH_OUTSIDE_WORKSPACE")
        self.assertFalse(data["desktop"]["file.new"]["mcp"])

    def test_runtime_collisions_are_reported_by_id_not_display_name(self):
        line = self.action("draw.line.form")
        circle = self.action("draw.circle.form")
        original_text = circle.text()
        try:
            circle.setText(line.text())
            data = self.catalogue()
            self.assertEqual(data["desktop"]["draw.circle.form"]["title"], line.text())
            self.assertNotEqual(data["desktop"]["draw.circle.form"]["command_id"],
                                data["desktop"]["draw.line.form"]["command_id"])
            self.assertFalse(data["problems"])
        finally:
            circle.setText(original_text)

        old = line.shortcuts()
        try:
            line.setShortcut(self.action("history.undo").shortcut())
            self.assertIn("DUPLICATE_SHORTCUT", {p["code"] for p in self.catalogue()["problems"]})
        finally:
            line.setShortcuts(old)

        entry = circle.property("catalogEntryId")
        try:
            circle.setProperty("catalogEntryId", line.property("catalogEntryId"))
            self.assertIn("DUPLICATE_ENTRY_ID", {p["code"] for p in self.catalogue()["problems"]})
        finally:
            circle.setProperty("catalogEntryId", entry)
        try:
            circle.setProperty("catalogEntryId", "synthetic.unregistered")
            self.assertIn("UNDECLARED_ENTRY", {p["code"] for p in self.catalogue()["problems"]})
        finally:
            circle.setProperty("catalogEntryId", entry)

    def test_read_only_dialog_uses_real_action_and_preserves_current_input_form(self):
        self.window.show()
        self.app.processEvents()
        circle = self.action("draw.circle.form")
        line = self.action("draw.line.form")
        circle.trigger()
        self.app.processEvents()
        form = self.window._operation_form
        self.assertIsNotNone(form)
        self.assertTrue(form.isVisible())
        field = form.findChild(QLineEdit)
        self.assertIsNotNone(field)
        field.setText("17.125")
        old = line.text()
        before = self.snapshot()
        try:
            # Two different meanings with the same presentation text must remain
            # distinguishable in actual read-only rows, not merely in a JSON map.
            line.setText(circle.text())
            with patch("engraving.mcp_bridge.request_tool", side_effect=AssertionError("unexpected IPC")), \
                 patch.object(self.commands, "call_local", side_effect=AssertionError("unexpected dispatch")):
                self.action("view.catalog").trigger()
                self.app.processEvents()
                dialog = self.window.findChild(QDialog, "commandCatalogDialog")
                self.assertIsNotNone(dialog)
                self.assertFalse(dialog.isModal())
                self.assertTrue(dialog.isVisible())
                tree = dialog.findChild(QTreeWidget, "catalogEntries")
                detail = dialog.findChild(QPlainTextEdit, "catalogDetails")
                self.assertIsNotNone(tree)
                self.assertIsNotNone(detail)
                self.assertTrue(detail.isReadOnly())

                def select_entry(entry):
                    parent = tree.topLevelItem(0)
                    matches = [parent.child(i) for i in range(parent.childCount())
                               if f"入口：{entry}\n" in
                               (parent.child(i).data(0, Qt.ItemDataRole.UserRole) or "")]
                    self.assertEqual(len(matches), 1, entry)
                    item = matches[0]
                    tree.setCurrentItem(item)
                    self.assertIn(f"入口：{entry}", detail.toPlainText())
                    return item

                first = select_entry("draw.circle.form")
                second = select_entry("draw.line.form")
                self.assertEqual(first.text(0), second.text(0))
                self.assertNotEqual(first.data(0, Qt.ItemDataRole.UserRole),
                                    second.data(0, Qt.ItemDataRole.UserRole))
                ai = tree.topLevelItem(1)
                row = next(ai.child(i) for i in range(ai.childCount())
                           if ai.child(i).text(0) == "create_circle")
                tree.setCurrentItem(row)
                self.assertIn("create_circle", detail.toPlainText())
                self.assertIn("radius_mm", detail.toPlainText())
                self.assertEqual(before, self.snapshot())
                refresh = next(button for button in dialog.findChildren(QPushButton)
                               if button.text() == "刷新快照")
                refresh.click()
                select_entry("draw.circle.form")
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Close).click()
                self.app.processEvents()
                self.assertEqual(before, self.snapshot())
                self.assertIs(form, self.window._operation_form)
                self.assertTrue(form.isVisible())
                self.assertEqual(field.text(), "17.125")
        finally:
            line.setText(old)

    def test_bridge_registration_drift_is_diagnostic_even_for_delegated_trace_tools(self):
        def fragmented_registry(server, workspace):
            @server.tool(structured_output=True)
            def new_project():
                raise AssertionError("catalogue must not execute the function")

            @server.strict_tool
            def a101_missing_handler():
                raise AssertionError("catalogue must not execute the function")

            @server.strict_tool
            def get_image_trace(job_id: str):
                raise AssertionError("catalogue must not execute the trace function")

        before = self.snapshot()
        # Register an unauthorized declaration, declare an absent business handler,
        # keep one delegated trace registration, and omit another allowlisted trace.
        # This patches only a local recorder input, never the live registry or dispatcher.
        with patch("engraving.mcp_bridge._register_tools", fragmented_registry), \
             patch("engraving.commands.PUBLIC_TOOLS", PUBLIC_TOOLS | {"a101_missing_handler"}), \
             patch("engraving.mcp_bridge.request_tool", side_effect=AssertionError("unexpected IPC")):
            tools = registered_catalog_tools(self.workspace)
            self.assertTrue(tools["new_project"].registered)
            self.assertFalse(tools["new_project"].admitted)
            self.assertEqual(tools["new_project"].reason, "not_public")
            self.assertTrue(tools["a101_missing_handler"].registered)
            self.assertFalse(tools["a101_missing_handler"].admitted)
            self.assertEqual(tools["a101_missing_handler"].reason, "missing_handler")
            self.assertFalse(tools["start_image_trace"].registered)
            self.assertFalse(tools["start_image_trace"].admitted)
            self.assertEqual(tools["start_image_trace"].reason, "not_registered")
            self.assertTrue(tools["get_image_trace"].admitted)
            result = self.catalogue()
            self.assertFalse(result["desktop"]["file.new"]["mcp"])
            self.assertFalse(result["desktop"]["draw.circle.form"]["mcp"])
            self.assertIn("BRIDGE_DISAGREEMENT", {item["code"] for item in result["problems"]})
        self.assertEqual(before, self.snapshot())
        # Removing a delegated handler is a different error from missing registration.
        with patch("engraving.trace_session.TraceSession.get_image_trace", None):
            tool = registered_catalog_tools(self.workspace)["get_image_trace"]
            self.assertTrue(tool.registered)
            self.assertFalse(tool.admitted)
            self.assertEqual(tool.reason, "missing_handler")
        self.assertEqual(before, self.snapshot())

    def test_invalid_definitions_detect_missing_bindings_and_forbidden_mcp(self):
        valid = ("document", "active_layer", ("create_circle",), ("create_circle",),
                 (("radius_mm", "mm"),))
        definitions = [
            ("draw.circle.form", valid), ("draw.circle.form", valid),
            ("draw.bogus", ("document", "none", ("not_a_command",), ("not_a_tool",), ())),
            ("file.new", ("workflow", "none", ("create_circle",), ("create_circle",), ())),
            ("file.export_dxf", ("file", "none", ("export_dxf",), ("export_dxf",), ())),
        ]
        names = {"create_circle", "export_dxf"}
        errors = definition_issues(definitions, names, names, names)
        self.assertIn("file.export_dxf: export_dxf", [p["detail"] for p in errors if p["code"] == "FORBIDDEN_MCP"])
        self.assertTrue({"DUPLICATE_ENTRY_ID", "MISSING_BUSINESS", "MISSING_MCP", "FORBIDDEN_MCP"}
                        <= {problem["code"] for problem in errors})
        for problem in errors:
            self.assertTrue(problem["detail"])


if __name__ == "__main__":
    unittest.main()
