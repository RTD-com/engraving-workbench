"""Qt menus and v23 synthetic geometry: explicit, current, cut-only R12 witnesses."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QComboBox, QLabel, QPlainTextEdit, QPushButton, QTabWidget, QTableWidget, QWidget
from shiboken6 import isValid

from engraving import cam, storage
from engraving.r12_source_panel import LOOKUP_TITLE
from engraving.r12_trace_plan_panel import MENU_TITLE
import test_s17_r12_trace_toolpath as trace
import test_s21_project_r12_trace_desktop as saved_ui

PROBE = "inspect_project_r12_trace_plan_points"
READ = "read_project_r12_trace_plan"
XY = "18.25, 14.25\n26，8\n12, 6\n6, 6.75\n26, 4"
POINTS = [[18.25, 14.25], [26., 8.], [12., 6.], [6., 6.75], [26., 4.]]


class DesktopR12TracePointsTests(unittest.TestCase):
    def project(self, origin=trace.FAR, *, stale=False):
        support = saved_ui.DesktopProjectR12TraceTests()
        self.addCleanup(support.doCleanups)
        h = support.example(origin)
        record = support.add_with_commands(h)
        if stale:
            h.c.set_contour_roles([{"entity_id": h.ids[1], "role": "outline"}], **h.c.guard())
        path = h.root / "synthetic.cad.json"
        h.c.save_project_as(path, **h.c.guard())
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 23)
        h.path.unlink()
        h.c.open_project(path, **h.c.guard())
        return h, record, support

    def open(self, h, support):
        self.assertIsNotNone(h.action("加工", MENU_TITLE))
        p = support.saved(h)
        p.tabs = p.dialog.findChild(QTabWidget, "r12SavedTraceReviewTabs")
        self.assertIsNotNone(p.tabs)
        p.points = support.children(p.dialog, "r12TracePoints", {
            "Panel": QWidget, "Input": QPlainTextEdit, "Inspect": QPushButton, "Frame": QComboBox,
            "Table": QTableWidget, "Detail": QPlainTextEdit, "Status": QLabel, "Source": QLabel, "Scope": QLabel,
        })
        p.s22 = p.tabs.indexOf(p.points.panel)
        self.assertGreater(p.s22, 0)
        self.assertFalse(p.tabs.isTabEnabled(p.s22))
        self.assertEqual(p.points.input.toPlainText(), "")
        self.assertFalse(p.points.inspect.isEnabled())
        self.assertTrue(p.points.detail.isReadOnly())
        self.empty(p)
        return p

    def bind(self, h, p):
        p.recalculate.click()
        self.assertTrue(p.tabs.isTabEnabled(p.s22), p.status.text())
        p.tabs.setCurrentIndex(p.s22)
        h.app.processEvents()
        self.assertTrue(p.points.panel.isVisible())
        self.assertTrue(p.points.input.isEnabled())
        self.assertFalse(p.points.inspect.isEnabled())

    def empty(self, p):
        self.assertEqual(p.points.table.rowCount(), 0)
        self.assertIsNone(p.points.frame.currentData())
        self.assertFalse(p.points.frame.isEnabled())
        self.assertEqual(p.points.detail.toPlainText(), "")

    def probe(self, p, text=XY):
        p.points.input.setPlainText(text)
        self.assertTrue(p.points.inspect.isEnabled())
        p.points.inspect.click()

    @staticmethod
    def last(p):
        p.points.frame.setCurrentIndex(p.points.frame.count() - 1)

    def test_current_reopened_named_plan_explicit_points_and_real_arc_witnesses_in_qt(self):
        for origin in ([11.25, -9.5], trace.FAR):
            with self.subTest(origin=origin):
                h, record, support = self.project(origin)
                c = h.c
                c.select_entities([h.ids[2], h.ids[7]])
                before = h.snapshot()
                args = {"plan_id": record["id"], "name": record["name"], "record_hash": record["record_hash"], **c.guard()}
                current = c.read_project_r12_trace_plan(**args, limit=1)
                expected = c.inspect_project_r12_trace_plan_points(
                    **args, review_hash=current["review_hash"], points_work_xy_mm=POINTS)
                with (patch.object(c, READ, wraps=getattr(c, READ)) as read,
                      patch.object(c, PROBE, wraps=getattr(c, PROBE)) as inspect,
                      patch.object(storage, "save_project", side_effect=AssertionError("unexpected project write"))):
                    p = self.open(h, support)
                    p.points.inspect.clicked.emit()
                    read.assert_not_called()
                    inspect.assert_not_called()
                    self.bind(h, p)
                    read.assert_called_once()
                    inspect.assert_not_called()
                    self.assertIn(str(origin[0]), p.points.source.text())
                    self.assertIn("不证明覆盖", p.points.scope.text())
                    self.probe(p)
                    inspect.assert_called_once_with(**args, review_hash=current["review_hash"], points_work_xy_mm=POINTS)
                    read.assert_called_once()  # No extra S21 page call to invent a fresh binding.
                    self.assertIsNone(p.points.frame.currentData())
                    self.assertEqual(p.points.table.rowCount(), 0)
                    p.points.frame.setCurrentIndex(1)
                    self.assertIn("原料顶", p.points.frame.currentText())
                    self.assertIn("未获名义触达证据", p.points.table.item(0, 3).text())
                    self.last(p)
                    self.assertIn("第 2 层结束", p.points.frame.currentText())
                    actual = [[p.points.table.item(i, col).text() for col in range(4, 7)] for i in range(len(POINTS))]
                    self.assertEqual(actual, [[str(s["z_mm"]), *("—" if s[k] is None else str(s[k]) for k in
                                       ("first_contact_action_index", "last_lowering_action_index"))]
                                              for s in expected["frames"][-1]["samples"]])
                    p.points.table.setCurrentCell(0, 0)
                    detail = p.points.detail.toPlainText()
                    self.assertIn("原 #3", detail)
                    self.assertIn(h.ids[3], detail)
                    self.assertIn("真圆弧 +90.0°", detail)
                    self.assertIn("工件 XYZ (mm)", detail)
                    self.assertIn("动作 14", detail)
                    p.points.table.setCurrentCell(1, 0)
                    self.assertIn("原 #8", p.points.detail.toPlainText())
                    self.assertIn("真圆弧 -180.0°", p.points.detail.toPlainText())
                    p.points.table.setCurrentCell(2, 0)
                    self.assertIn("不代表实物未切", p.points.detail.toPlainText())
                    self.assertNotIn("动作", p.points.detail.toPlainText())
                    p.points.table.setCurrentCell(3, 0)
                    self.assertIn("原 #1", p.points.detail.toPlainText())
                    self.assertNotIn(h.ids[2], p.points.detail.toPlainText())
                    inspect.assert_called_once()  # Selecting frames/points just displays existing evidence.
                self.assertEqual(h.snapshot(), before)
                self.assertEqual((h.window.canvas._preview, h.window.canvas._preview_references), ((), ()))

    def test_inputs_must_be_explicit_and_bad_request_cannot_leave_old_result(self):
        h, _, support = self.project()
        p = self.open(h, support)
        self.bind(h, p)
        self.probe(p)
        self.last(p)
        self.assertGreater(p.points.table.rowCount(), 0)
        for invalid in ("6", "9007199254740993, 6", "1e309, 6", "\n".join(f"{n}, 6" for n in range(17))):
            with self.subTest(invalid=invalid):
                p.points.input.setPlainText(invalid)
                self.empty(p)
                with patch.object(h.c, PROBE, side_effect=AssertionError("invalid literals called S22")):
                    p.points.inspect.click()
                self.assertIn("未复核样点", p.points.status.text())
                self.empty(p)
        self.probe(p, "6, 6\n6, 6")
        self.assertIn("INVALID_ARGUMENT", p.points.status.text())
        self.empty(p)
        self.probe(p, "99, 6")
        self.assertIn("PLANAR_PROBE_OUTSIDE_STOCK", p.points.status.text())
        self.empty(p)
        self.probe(p, "6, 6")
        self.assertTrue(p.points.frame.isEnabled())

    def test_foreign_resealed_report_and_noncut_witness_do_not_display(self):
        h, _, support = self.project()
        p = self.open(h, support)
        self.bind(h, p)
        genuine = getattr(h.c, PROBE)
        for bad in ("scope", "review_hash", "ordinal", "virtual", "future_idx", "point"):
            def corrupt(**kw):
                reply = deepcopy(genuine(**kw))
                if bad == "scope":
                    reply["physical_verified"] = True
                elif bad == "review_hash":
                    reply["source_review_hash"] = "0" * 64
                elif bad == "ordinal":
                    reply["cut_actions"][0]["ordinal"] = 2  # Coincident original, not the actual one.
                elif bad == "virtual":
                    reply["cut_actions"][0]["motion"] = "connect"
                elif bad == "future_idx":
                    reply["frames"][1]["samples"][0]["last_lowering_action_index"] = 14
                else:
                    reply["frames"][1]["samples"][0]["xy_mm"] = [9, 12]
                reply["probe_hash"] = cam.canonical_digest({k: v for k, v in reply.items() if k != "probe_hash"})
                return reply

            with self.subTest(bad=bad), patch.object(h.c, PROBE, side_effect=corrupt):
                self.probe(p)
                self.assertIn("PREVIEW_MISMATCH", p.points.status.text())
                self.empty(p)

    def test_input_and_tab_roundtrip_discard_late_results_and_do_not_repeat_probe(self):
        h, _, support = self.project()
        p = self.open(h, support)
        self.bind(h, p)
        original = getattr(h.c, PROBE)
        before = h.snapshot()

        for change in ("input", "tab"):
            with self.subTest(change=change):
                def delayed(**kw):
                    out = original(**kw)
                    p.points.inspect.clicked.emit()
                    if change == "input":
                        p.points.input.setPlainText("9, 7")
                        p.points.input.setPlainText(XY)
                    else:
                        p.tabs.setCurrentIndex(0)
                        p.tabs.setCurrentIndex(p.s22)
                    return out

                with patch.object(h.c, PROBE, side_effect=delayed) as invoked:
                    self.probe(p)
                invoked.assert_called_once()
                self.empty(p)
                self.assertNotIn("已复核", p.points.status.text())
        self.assertEqual(h.snapshot(), before)

    def test_selection_and_menu_switch_keep_late_points_out_of_retired_view(self):
        for reason in ("selection", "menu", "hide"):
            with self.subTest(reason=reason):
                h, _, support = self.project()
                p = self.open(h, support)
                self.bind(h, p)
                original = getattr(h.c, PROBE)
                guard, source = h.c.guard(), h.c.document.drawing

                def delayed(**kw):
                    out = original(**kw)
                    if reason == "selection":
                        h.c.select_entities([h.ids[7]])
                        h.c.select_entities([])
                    elif reason == "menu":
                        h.action("文件", LOOKUP_TITLE).trigger()
                    else:
                        p.dialog.hide()
                        p.dialog.show()
                    return out

                with patch.object(h.c, PROBE, side_effect=delayed) as invoked:
                    self.probe(p)
                    if isValid(p.points.panel):
                        p.points.inspect.clicked.emit()
                invoked.assert_called_once()
                if reason == "menu":
                    self.assertEqual(h.window._operation_form.objectName(), "r12SourceLookupDialog")
                if isValid(p.points.panel):
                    self.empty(p)
                    self.assertFalse(p.tabs.isTabEnabled(p.s22))
                self.assertEqual(h.c.guard(), guard)
                self.assertIs(h.c.document.drawing, source)
                self.assertEqual((h.window.canvas._preview, h.window.canvas._preview_references), ((), ()))

    def test_repagination_removal_and_stale_plan_never_keep_an_old_sample(self):
        h, _, support = self.project()
        p = self.open(h, support)
        self.bind(h, p)
        self.probe(p)
        self.last(p)
        p.next.click()
        self.assertEqual(p.tabs.currentIndex(), 0)
        self.empty(p)
        p.tabs.setCurrentIndex(p.s22)
        self.assertEqual(p.points.input.toPlainText(), "")
        self.assertFalse(p.points.inspect.isEnabled())
        p.prepareremove.click()
        self.assertFalse(p.tabs.isTabEnabled(p.s22))
        p.removecancel.click()
        self.assertTrue(p.tabs.isTabEnabled(p.s22))
        self.empty(p)
        h.c.set_contour_roles([{"entity_id": h.ids[1], "role": "outline"}], **h.c.guard())
        p = self.open(h, support)
        self.assertIn("ROLE_NOT_ON_LINE", p.evidence.toPlainText())
        with patch.object(h.c, PROBE, side_effect=AssertionError("stale origin probed")):
            p.points.inspect.clicked.emit()
            self.assertFalse(p.tabs.isTabEnabled(p.s22))
        self.empty(p)
