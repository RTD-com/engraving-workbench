"""Real processing QAction; synthetic saved v21 rectangle, no native IPC or machine evidence."""

from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QMenu, QPlainTextEdit, QPushButton, QTableWidget

from engraving import cam, rectangle_contour_toolpath, storage
from engraving.desktop import WorkbenchWindow
from engraving.rectangle_contour_points_panel import MENU_TITLE
import test_s21_project_rectangle_contour_plan as archive

_PREFIX = "rectangleContourPoints"
_READ = "read_project_rectangle_contour_plan"
_PROBE = "inspect_project_rectangle_contour_plan_points"


class RectanglePointsDesktopTests(TestCase):
    support = archive.ProjectRectangleContourPlanTests
    tool, state, draw = support.tool, support.state, support.draw
    request, approve, identify, save = support.request, support.approve, support.identify, support.save

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.support.setUp(self)
        self.win = WorkbenchWindow(self.workspace)
        self.c = self.win.commands
        self.win.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.win.hide()
        self.win.deleteLater()
        self.app.processEvents()

    def project(self, origin=(-850001.125, 765071.25), mirror=True, inside=False):
        # Populate the synthetic archive via registered tools without calling Qt from their worker.
        with patch.object(self.c, "on_change", None):
            receipt, _ = self.draw(origin, mirror)
            record, _ = self.approve(self.request(receipt, origin, mirror, compensation="inside" if inside else "outside"))
            self.path = self.save("合成四边矩形.cad.json")
        self.c.open_project(self.path, **self.c.guard())  # Desktop callbacks run on the GUI thread.
        return record, receipt

    def open(self):
        menu = next(m for m in self.win.menuBar().findChildren(QMenu) if m.title() == "加工")
        action, = [a for a in menu.actions() if isinstance(a, QAction) and a.text() == MENU_TITLE]
        action.trigger()
        self.app.processEvents()
        d = self.win._operation_form
        self.assertEqual(d.objectName(), _PREFIX + "Dialog")
        self.sel, self.frame = (d.findChild(QComboBox, _PREFIX + s) for s in ("Plan", "Frame"))
        self.input = d.findChild(QPlainTextEdit, _PREFIX + "Input")
        self.inspect = d.findChild(QPushButton, _PREFIX + "Inspect")
        self.reload = d.findChild(QPushButton, _PREFIX + "Reload")
        self.table = d.findChild(QTableWidget, _PREFIX + "Table")
        self.status, self.origin, self.detail = (d.findChild(QLabel, _PREFIX+s) for s in ("Status", "Source", "Detail"))
        return d

    def click(self, button):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def bind(self, rec):
        self.assertIsNone(self.sel.currentData())
        index = self.sel.findData(rec["id"])
        self.assertGreater(index, 0)
        self.sel.setCurrentIndex(index)
        self.assertEqual(self.input.toPlainText(), "")
        self.assertFalse(self.inspect.isEnabled())
        self.assertIn(rec["name"], self.origin.text())
        self.assertIn(rec["id"], self.origin.text())

    def blank(self):
        self.assertEqual(self.table.rowCount(), 0)
        self.assertFalse(self.frame.isEnabled())
        self.assertIsNone(self.frame.currentData())
        self.assertEqual(self.detail.text(), "")
        self.assertFalse(self.win.canvas._preview)

    def compare(self, origin, mirror, inside):
        rec, receipt = self.project(origin, mirror, inside)
        # An unrelated selected circle is not a substitute for the four named sources.
        self.c.select_entities([receipt["entities"][-1]["id"]])
        state = self.state()
        ctx = self.identify(rec)
        page = self.tool(_READ, ctx | {"limit": 100})
        if inside:
            points = [[12., 2.], [2., 2.], [10., 11.]]
        else:
            arc = next(s for s in page["steps"] if s["type"] == "arc")
            cx, cy, _ = arc["center_mm"]
            points = [[cx-2.625, cy-2.625], [-10., 11.], page["steps"][0]["end_mm"][:2]]
        report = self.tool(_PROBE, ctx | {"review_hash": page["review_hash"], "points_work_xy_mm": points})
        with (patch.object(self.c, _READ, wraps=getattr(self.c, _READ)) as read,
              patch.object(self.c, _PROBE, wraps=getattr(self.c, _PROBE)) as probe,
              patch.object(storage, "save_project", side_effect=AssertionError("desktop wrote a project"))):
            self.open()
            self.bind(rec)
            self.assertIn(f"({origin[0]}, {origin[1]})", self.origin.text())
            self.assertIn("Z=0", self.origin.text())
            self.assertIn(str(page["parameters"]["safety_z_mm"]), self.origin.text())
            self.input.setPlainText("\n".join(f"{x}，{y}" for x, y in points))
            read.assert_not_called()
            probe.assert_not_called()
            self.click(self.inspect)
            read.assert_called_once_with(**ctx, limit=1)
            probe.assert_called_once_with(**ctx, review_hash=page["review_hash"], points_work_xy_mm=points)
        self.assertTrue(self.frame.isEnabled(), self.status.text())
        self.assertIsNone(self.frame.currentData())
        self.assertEqual(self.table.rowCount(), 0)
        for frame in report["frames"]:
            self.frame.setCurrentIndex(self.frame.findData(frame["frame_index"]))
            self.assertEqual([self.table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(self.table.rowCount())],
                             frame["samples"])
        self.table.setCurrentCell(0, 0)
        if not inside:
            self.assertIn("真四分之一圆弧", self.detail.text())
            for edge in rec["recipe"]["edges"][:2]:
                self.assertIn(edge["entity_id"], self.detail.text())
            self.assertNotIn(receipt["entities"][-1]["id"], self.detail.text())
        self.assertEqual(self.state(), state)
        self.assertFalse(self.win.canvas._preview)

    def test_far_mirrored_rounded_corners_match_mcp_all_frames(self):
        self.compare((-850001.125, 765071.25), True, False)

    def test_near_inside_original_lines_match_mcp(self):
        self.compare((0., 0.), False, True)

    def test_empty_stale_and_selection_aba_never_reuse_native_geometry(self):
        with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("metadata recalculated")):
            self.open()
            self.assertFalse(self.inspect.isEnabled())
            self.assertFalse(self.sel.isEnabled())
            self.assertIn("未保存", self.status.text())
        rec, _ = self.project()
        self.open()
        self.bind(rec)
        self.input.setPlainText("-10, 11")
        self.click(self.inspect)
        self.frame.setCurrentIndex(self.frame.count()-1)
        self.assertEqual(self.table.rowCount(), 1)
        edge = rec["recipe"]["edges"][1]["entity_id"]
        self.c.select_entities([edge])
        self.c.select_entities([])
        self.blank()
        self.assertFalse(self.reload.isEnabled())
        self.assertEqual(self.sel.count(), 1)
        self.c.move_entities([edge], [.5, 0], **self.c.guard())
        with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("stale recomputed")):
            self.open()
            self.assertIn("失效", self.status.text())
            self.assertIn(edge, self.status.text())
            self.assertFalse(self.inspect.isEnabled())
            self.blank()

    def test_no_defaults_bad_points_and_altered_or_replayed_receipt(self):
        rec, _ = self.project()
        self.open()
        self.bind(rec)
        for invalid in ("1e-999,0", "9007199254740993,0", "1;2", "\n".join(f"{i},0" for i in range(17)),
                        "0,0\n0,0", "-200,11"):
            self.input.setPlainText(invalid)
            self.click(self.inspect)
            self.assertIn("未复核样点", self.status.text())
            self.blank()
        self.input.setPlainText("\n".join(f"{i},0" for i in range(16)))
        self.click(self.inspect)
        self.assertTrue(self.frame.isEnabled(), self.status.text())
        self.frame.setCurrentIndex(self.frame.count()-1)
        self.assertEqual(self.table.rowCount(), 16)
        self.input.setPlainText("0,0")
        self.blank()
        real = getattr(self.c, _PROBE)

        def tamper(**kw):
            result = real(**kw)
            result["frame"] = result["frame"] | {"frame_id": "another frame"}
            result["probe_hash"] = cam.canonical_digest({k: v for k, v in result.items() if k != "probe_hash"})
            return result
        with patch.object(self.c, _PROBE, side_effect=tamper):
            self.click(self.inspect)
        self.assertIn("PREVIEW_MISMATCH", self.status.text())
        self.blank()
        # A valid receipt for different stated coordinates is unusable, even with its real checksum.
        with patch.object(self.c, _PROBE, side_effect=lambda **kw: real(**(kw | {"points_work_xy_mm": [[1., 1.]]}))):
            self.click(self.inspect)
        self.assertIn("PREVIEW_MISMATCH", self.status.text())
        self.blank()

    def test_late_input_and_selection_hide_project_switch_and_reopen(self):
        rec, _ = self.project()
        d = self.open()
        self.bind(rec)
        self.input.setPlainText("-10,11")
        real = getattr(self.c, _READ)
        def late_read(**kw):
            result = real(**kw)
            self.input.setPlainText("-9,11")
            self.input.setPlainText("-10,11")
            return result
        with (patch.object(self.c, _READ, side_effect=late_read),
              patch.object(self.c, _PROBE, side_effect=AssertionError("stale read advanced"))):
            self.click(self.inspect)
        self.blank()
        original = getattr(self.c, _PROBE)
        def late_probe(**kw):
            result = original(**kw)
            self.sel.setCurrentIndex(0)
            self.sel.setCurrentIndex(1)
            return result
        with patch.object(self.c, _PROBE, side_effect=late_probe):
            self.click(self.inspect)
        self.blank()
        self.assertEqual(self.input.toPlainText(), "")
        self.input.setPlainText("-10,11")
        self.click(self.inspect)
        d.hide()
        d.show()
        self.app.processEvents()
        self.blank()
        self.assertIsNone(self.sel.currentData())
        self.click(self.reload)
        self.bind(rec)
        self.input.setPlainText("-10,11")
        self.click(self.inspect)
        self.c.open_project(self.path, **self.c.guard())
        self.blank()
        self.assertFalse(self.inspect.isEnabled())
        self.open()
        self.bind(rec)
        self.input.setPlainText("-10,11")
        self.click(self.inspect)
        self.assertTrue(self.frame.isEnabled(), self.status.text())

    def test_minimize_and_external_plan_removal_during_probe(self):
        rec, _ = self.project()
        d = self.open()
        self.bind(rec)
        self.input.setPlainText("-10,11")
        self.click(self.inspect)
        self.frame.setCurrentIndex(self.frame.count()-1)
        self.assertEqual(self.table.rowCount(), 1)
        self.win.showMinimized()
        self.app.processEvents()
        self.win.showNormal()
        d.showNormal()
        self.app.processEvents()
        self.blank()
        self.assertEqual(self.sel.count(), 1)
        self.click(self.reload)
        self.bind(rec)
        self.input.setPlainText("-10,11")
        probe = getattr(self.c, _PROBE)

        def remove_then_return(**kwargs):
            result = probe(**kwargs)
            self.c.remove_project_rectangle_contour_plan(**self.identify(rec), confirmed=True)
            return result

        with patch.object(self.c, _PROBE, side_effect=remove_then_return):
            self.click(self.inspect)
        self.blank()
        self.assertFalse(self.reload.isEnabled())
        self.open()
        self.assertIn("未保存", self.status.text())
        self.assertFalse(self.inspect.isEnabled())
