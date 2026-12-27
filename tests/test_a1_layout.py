"""A-103 synthetic, local-run-only checks; the final monitor and client checks need Windows."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.desktop_layout import LEFT, RIGHT
from engraving.local_ipc import LocalCommandServer
from engraving.workspace_layout import Layout, MAX_BYTES, decode_layout, fit_to_screens, read_layout, write_layout


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "user" / "layout.json"

    def test_missing_roundtrip_and_explicit_v0_migration(self):
        self.assertEqual(read_layout(self.path).status, "missing")
        expected = Layout((-1220, 20, 1050, 640), True, "hidden", "operations", "left",
                          (-700, 30, 250, 440), 299, "left")
        self.assertTrue(write_layout(self.path, expected))
        self.assertEqual(read_layout(self.path).layout, expected)
        self.path.write_text('{"version":0,"inspector_visible":false,"dock_side":"left"}')
        old = read_layout(self.path)
        self.assertEqual((old.status, old.layout.visibility, old.layout.side), ("migrated", "hidden", "left"))
        self.assertTrue(write_layout(self.path, old.layout))
        self.assertEqual((read_layout(self.path).layout, read_layout(self.path).status), (old.layout, "ready"))

    def test_corruption_and_foreign_data_are_never_partially_consumed(self):
        self.assertTrue(write_layout(self.path, Layout()))
        good = json.loads(self.path.read_bytes())
        samples = [b'{"version":', b'{"version":0,"version":1}', b'\xff',
                   json.dumps({**good, "floating": [4, 3, True, 20]}).encode(),
                   json.dumps({**good, "page": ["layers"]}).encode(),
                   json.dumps({**good, "trace_side": "bottom"}).encode(),
                   json.dumps({**good, "workspace": "/not-a-setting"}).encode()]
        for raw in samples:
            with self.subTest(raw=raw):
                broken = decode_layout(raw)
                self.assertEqual((broken.layout, broken.status), (Layout(), "invalid"))
        for raw in (b'{"version":20,"future":"untouched"}', b'x' * (MAX_BYTES + 1)):
            self.path.write_bytes(raw)
            self.assertFalse(write_layout(self.path, Layout()))
            self.assertEqual(self.path.read_bytes(), raw)

    def test_failed_replace_leaves_prior_bytes_and_no_scratch_file(self):
        self.assertTrue(write_layout(self.path, Layout(page="layers")))
        before = self.path.read_bytes()
        with patch("engraving.workspace_layout.os.replace", side_effect=PermissionError("synthetic")):
            self.assertFalse(write_layout(self.path, Layout()))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_removed_negative_and_disjoint_real_screens(self):
        primary = (0, 0, 1280, 720)
        left = (-1700, -90, 1500, 860)
        second = (-1500, -30, 900, 620)
        self.assertEqual(fit_to_screens(second, (primary, left)), second)
        self.assertEqual(fit_to_screens(second, (primary,)), (0, 0, 900, 620))
        # This strip is in the virtual desktop's bounding box but on neither real display.
        self.assertEqual(fit_to_screens((-150, 40, 90, 80), (primary, left)), (0, 40, 90, 80))
        self.assertEqual(fit_to_screens((-300, -800, 3000, 2500), (primary,)), primary)
        self.assertEqual(fit_to_screens(second, ()), second)


class WorkspaceWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.project = temp / "project"
        self.project.mkdir()
        self.path = temp / "private-settings" / "workspace-layout.json"

    def window(self):
        w = WorkbenchWindow(self.project, layout_path=self.path)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.show()
        self.app.processEvents()
        return w

    @staticmethod
    def action(w, key):
        return next(a for a in w.actions() if a.property("catalogEntryId") == key)

    @staticmethod
    def project_snapshot(w):
        d = w.commands.document
        return (d, d.drawing, tuple(d.selection), d.selection_epoch, d.revision, d.dirty, d.project_path,
                tuple(d._history), d._index, d._saved, w._command_serial, w.canvas.picking)

    def test_accepted_close_restores_user_preference_not_project_or_transient_jobs(self):
        w = self.window()
        w.addDockWidget(LEFT, w.inspector_dock)
        self.action(w, "view.workspace_layers").trigger()
        self.assertEqual(w.workspace_tabs.currentIndex(), 1)
        w.inspector_dock.close()
        self.assertEqual(w._inspector_preference, False)
        self.assertFalse(self.path.exists())
        self.assertTrue(w.close())
        saved = read_layout(self.path).layout
        self.assertEqual((saved.page, saved.side, saved.visibility), ("layers", "left", "hidden"))
        fresh = self.window()
        self.assertTrue(fresh.inspector_dock.isHidden())
        self.assertEqual(fresh.dockWidgetArea(fresh.inspector_dock), LEFT)
        self.action(fresh, "view.workspace_operations").trigger()
        self.assertTrue(fresh.inspector_dock.isVisible())
        self.assertEqual(fresh.workspace_tabs.currentIndex(), 2)
        self.assertEqual(fresh.stored_operations.rowCount(), 0)
        self.assertIsNone(fresh._cam_dock)
        self.assertTrue(fresh.trace_dock.isHidden())
        self.assertEqual(list(self.project.iterdir()), [])
        self.assertNotIn(str(self.project), self.path.read_text())

    def test_bad_layout_and_offscreen_floating_dock_are_recoverable(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b"truncated")
        w = self.window()
        self.assertEqual(w.workspace_layout.loaded.status, "invalid")
        self.action(w, "view.workspace_layers").trigger()
        self.assertTrue(w.inspector_dock.isVisible())
        with patch("engraving.desktop_layout._screens", return_value=((0, 0, 1360, 840),)):
            w.workspace_layout.apply(Layout(window=(7000, 8000, 980, 590), visibility="shown", page="layers",
                                            floating=(7000, -4000, 260, 480)))
            w.workspace_layout.recover()
            for widget in (w, w.inspector_dock):
                title = widget.frameGeometry().topLeft()
                self.assertTrue(0 <= title.x() < 1360 and 0 <= title.y() < 840, title)
            self.assertTrue(w.inspector_dock.isFloating())
            self.action(w, "view.workspace_reset").trigger()
            self.assertFalse(w.inspector_dock.isFloating())
            self.assertEqual(w.dockWidgetArea(w.inspector_dock), RIGHT)
            self.assertEqual(w.workspace_tabs.currentIndex(), 0)
            self.assertTrue(w.canvas.isVisible())

    def test_page_reset_does_not_retire_picker_change_selection_or_write_dirty_project(self):
        w = self.window()
        line = w.commands.create_line((-9, 3), (22, 7), **w.commands.guard())["entity_id"]
        w.commands.select_entities([line])
        self.action(w, "draw.line.mouse").trigger()
        self.assertTrue(w.canvas.picking)
        before = self.project_snapshot(w)
        for key in ("view.workspace_layers", "view.workspace_operations", "view.workspace_reset"):
            self.action(w, key).trigger()
            self.assertEqual(self.project_snapshot(w), before)
        with patch.object(w, "_replacement_choice", return_value="cancel"):
            self.assertFalse(w.close())
        self.assertEqual(self.project_snapshot(w), before)
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.project.iterdir()), [])

    def test_existing_trace_temporarily_yields_space_but_manual_reopen_is_possible(self):
        w = self.window()
        self.action(w, "view.workspace_properties").trigger()
        before = self.project_snapshot(w)
        w.trace_dock.show()
        self.app.processEvents()
        self.assertTrue(w.inspector_dock.isHidden())
        self.assertIs(w._inspector_preference, True)
        self.action(w, "view.workspace_layers").trigger()
        self.assertTrue(w.inspector_dock.isVisible())
        self.action(w, "view.workspace_reset").trigger()
        self.assertTrue(w.trace_dock.isVisible())
        self.assertEqual(self.project_snapshot(w), before)
        w.trace_dock.hide()

    def test_layout_does_not_accept_save_or_recalculate_an_active_cam_preview(self):
        w = self.window()
        circle = w.commands.create_circle((3, 9), 5, **w.commands.guard())["entity_id"]
        w.commands.select_entities([circle])
        w.open_cam_preview()
        self.app.processEvents()
        dock = w._cam_dock
        buttons = {b.text(): b for b in dock.findChildren(QPushButton)}
        buttons["计算预览"].click()
        self.assertTrue(buttons["保存工序"].isEnabled())
        before, epoch = self.project_snapshot(w), w._cam_epoch
        with patch.object(w.commands, "cam_preview", side_effect=AssertionError("unexpected recalculation")):
            self.action(w, "view.workspace_operations").trigger()
            self.action(w, "view.workspace_reset").trigger()
        self.assertEqual(self.project_snapshot(w), before)
        self.assertEqual(w._cam_epoch, epoch)
        self.assertIs(w._cam_dock, dock)
        self.assertEqual(w.stored_operations.rowCount(), 0)
        buttons["保存工序"].click()  # separate explicit original action
        self.assertEqual(w.stored_operations.rowCount(), 1)
        self.assertEqual(w.stored_operations.data(w.stored_operations.index(0, 0), Qt.ItemDataRole.ToolTipRole),
                         w.commands.document.drawing.cam_operations[0].id)

    def test_newer_preferences_survive_session_and_status_never_claims_an_external_client(self):
        self.path.parent.mkdir()
        newer = b'{"version":999,"notes":"keep"}'
        self.path.write_bytes(newer)
        w = self.window()
        self.assertIn("未启动", w.bridge.text())
        bridge = LocalCommandServer(w.commands, self.project, parent=w)
        self.addCleanup(bridge.close)
        bridge.listening_changed.connect(w.set_bridge_ready)
        w.set_bridge_ready(bridge.server.isListening())
        self.assertIn("可连接", w.bridge.text())
        self.assertIn("没有确认外部客户端", w.bridge.toolTip())
        bridge.close()
        self.assertIn("未启动", w.bridge.text())
        data = w.command_catalog()
        for key in ("view.workspace_properties", "view.workspace_layers", "view.workspace_operations",
                    "view.workspace_reset"):
            self.assertFalse(data["desktop"][key]["mcp"])
        self.action(w, "view.workspace_reset").trigger()
        self.assertTrue(w.close())
        self.assertEqual(self.path.read_bytes(), newer)
