"""Offscreen S24 real menu, shared reports, signed arcs and stale evidence."""

import asyncio
import json
from math import atan2, degrees
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QPushButton, QTabWidget,
)

from engraving import eng_reference_compare
from engraving.desktop import WorkbenchWindow
from engraving.eng_comparison_panel import DIALOG_TITLE, MENU_TITLE, EngComparisonReview
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_playback_panel import PLANAR_MENU_TITLE
from test_s22_planar_playback import BASE, configured
from test_s24_eng_reference_compare import archive, pair


PATH = "原始 对照/带空格 参考.ENG"
POINTS_A = [(3., 5.), (9., 5.)] + [(10.+i, 10.+.375*(i % 2)) for i in range(14)]
POINTS_B = [(24., 14.), (16., 14.), (12., 19.)]


def ref_position(xy, z, shift):
    return xy[0] - shift[0], xy[1] - shift[1], z - shift[2]


class S24EngComparisonDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.window = WorkbenchWindow(self.root)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.show()
        self.app.processEvents()
        self.c = self.window.commands
        self.source = self.root / PATH
        self.source.parent.mkdir()

    def installed(self):
        c = self.c
        a = c.create_polyline([(*POINTS_A[0], 1.), *POINTS_A[1:]], **c.guard())["entity_id"]
        one = configured(c, [a], BASE | {"depth_mm": 1.}, "front")
        origin = (712_310.5, -688_101.125)
        b_points = [(x + origin[0], y + origin[1]) for x, y in POINTS_B]
        b = c.create_polyline([(*b_points[0], -1.), *b_points[1:]], **c.guard())["entity_id"]
        two = configured(c, [b], BASE | {"depth_mm": 1.25, "max_stepdown_mm": 1.25, "tool_diameter_mm": 3.5,
                                        "work_origin_mm": list(origin)}, "rear")
        shift_a, shift_b = (11., -3., 2.), (-10., 3., -2.)
        records_a = [(17, *ref_position(POINTS_A[1], -1., shift_a)[:2],
                      *ref_position((6., 5.), -1., shift_a)[:2])]
        for xy in (*POINTS_A[2:], POINTS_A[-1]):
            x, y, z = ref_position(xy, -1., shift_a)
            records_a.append((7, x, y, -z))
        records_b = [(17, *ref_position(POINTS_B[1], -1.25, shift_b)[:2],
                      *ref_position((20., 14.), -1.25, shift_b)[:2])]
        blocks = [
            (0, 1, 0x5E, ref_position(POINTS_A[0], -1., shift_a), records_a, b"\xb1"),
            (1, 1, 0x7A, ref_position(POINTS_B[0], -1.25, shift_b), records_b, b""),
        ]
        raw, _, offsets = archive(blocks)
        self.source.write_bytes(raw)
        spec = {"units": "mm", "position_tolerance_mm": 0., "angle_tolerance_deg": 0.,
                "pairs": [pair(0, one, "frame-front", 1, shift_a, records=len(records_a), actions=len(POINTS_A)-1),
                          pair(1, two, "frame-rear", 1, shift_b, records=1, actions=2)]}
        return one, two, raw, offsets, spec

    def state(self):
        return (self.c.get_document(), self.c.document.drawing, self.c.document.selection,
                {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def action(self, title):
        menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "加工")
        return next(action for action in menu.actions() if action.text() == title)

    def open(self):
        self.action(MENU_TITLE).trigger()
        self.app.processEvents()
        return next(dialog for dialog in self.window.findChildren(QDialog)
                    if dialog.isVisible() and dialog.windowTitle() == DIALOG_TITLE)

    @staticmethod
    def widget(parent, cls, key):
        return parent.findChild(cls, "engComparison" + key)

    def button(self, parent, key):
        return self.widget(parent, QPushButton, key)

    def review(self, dialog):
        return self.widget(dialog, EngComparisonReview, "Review")

    def fields(self, dialog, spec):
        for key, value in (("Path", PATH), ("PositionTolerance", spec["position_tolerance_mm"]),
                           ("AngleTolerance", spec["angle_tolerance_deg"])):
            self.widget(dialog, QLineEdit, key).setText(str(value))
        tabs = self.widget(dialog, QTabWidget, "Mappings")
        for i, source in enumerate(spec["pairs"]):
            if i >= tabs.count():
                self.button(dialog, "AddMapping").click()
            page = tabs.widget(i)
            operation = self.widget(page, QComboBox, "Operation")
            operation.setCurrentIndex(next(i for i in range(1, operation.count())
                                         if operation.itemData(i)["operation_id"] == source["operation_id"]))
            frame = self.widget(page, QComboBox, "WorkFrame")
            self.assertEqual(frame.currentIndex(), 0)
            self.assertEqual(frame.itemData(1), source["work_frame_id"])
            frame.setCurrentIndex(1)
            fields = ("BlockIndex", "RecordStart", "RecordCount", "ActionStart", "ActionCount",
                      "TranslateX", "TranslateY", "TranslateZ")
            values = [source[key] for key in ("block_index", "record_start", "record_count", "action_start", "action_count")]
            for name, value in zip(fields, (*values, *source["reference_to_work_mm"]), strict=True):
                self.widget(page, QLineEdit, name).setText(str(value))
            check = self.widget(page, QCheckBox, "Aligned")
            self.assertFalse(check.isChecked())
            check.setChecked(True)
        self.assertTrue(self.button(dialog, "Prepare").isEnabled())

    def assert_clear(self, review):
        self.assertIsNone(review.snapshot)
        self.assertIsNone(review.page)
        self.assertIsNone(review.selected_index)
        self.assertEqual(review.rows.rowCount(), 0)
        self.assertEqual(review.pair_detail.toPlainText(), "")
        self.assertEqual(review.detail.toPlainText(), "")
        self.assertFalse(review.timer.isActive())
        self.assertFalse(review.next.isEnabled())

    def test_actual_action_compare_by_page_mcp_signed_arcs_tool_and_gap_detail(self):
        c = self.c
        one, two, _, offsets, spec = self.installed()
        before = self.state()
        dialog = self.open()
        review = self.review(dialog)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        tabs = self.widget(dialog, QTabWidget, "Mappings")
        self.assertEqual(tabs.count(), 1)
        self.assertIsNone(self.widget(tabs.widget(0), QComboBox, "Operation").currentData())
        self.assertEqual(self.widget(dialog, QLineEdit, "PositionTolerance").text(), "")
        self.assert_clear(review)

        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def through_mcp(snapshot, pages):
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                guard = dict(path=PATH, spec=spec, **c.guard())
                result = (await api.call_tool("compare_eng_reference", guard)).structured_content["result"]
                self.assertEqual(result, snapshot.summary())
                for expected in pages:
                    args = guard | {"comparison_hash": result["comparison_hash"], "offset": expected["offset"], "limit": 12}
                    page = (await api.call_tool("read_eng_comparison_rows", args)).structured_content["result"]
                    self.assertEqual(page, expected)

        with patch.object(c, "_eng_comparison", wraps=c._eng_comparison) as build:
            self.fields(dialog, spec)
            build.assert_not_called()
            QTest.mouseClick(self.button(dialog, "Prepare"), Qt.MouseButton.LeftButton)
            build.assert_called_once_with(PATH, spec, **c.guard(), workspace=self.root)
            snap = review.snapshot
            self.assertIsNotNone(snap)
            self.assertFalse(hasattr(snap.reference_identity, "raw"))
            self.assertEqual(snap.summary()["counts"], {"difference": 1, "match": 15, "plan_only": 1, "reference_only": 1})
            self.assertEqual(review.offset, 0)
            self.assertEqual(review.rows.rowCount(), 12)
            self.assertIn("未验证运动分类", review.summary.text())
            self.assertIn(one, review.pair_detail.toPlainText())
            self.assertIn("参考刀表 0", review.pair_detail.toPlainText())
            self.assertIn("刀径 (mm)：参考 2.0，计划 2.0", review.pair_detail.toPlainText())
            self.assertIn("块起点", review.pair_detail.toPlainText())
            self.assertIn("块末点：未配到可核的块边界", review.pair_detail.toPlainText())
            pages = [review.page]
            with patch("engraving.eng_reference_compare.read_reference",
                       side_effect=AssertionError("frozen navigation reread bytes")):
                item = review.rows.item(0, 0)
                QTest.mouseClick(review.rows.viewport(), Qt.MouseButton.LeftButton,
                                 pos=review.rows.visualItemRect(item).center())
                self.assertEqual(review.selected_index, 0)
                text = review.detail.toPlainText()
                for word in (f"0x{offsets[0][0]:X}", "记录 0", "动作 1", "工件 XYZ", "层 0 · 路径 0",
                             "扫角 +180.0°（逆时针）"):
                    self.assertIn(word, text)
                review.next.click()
                pages.append(review.page)
                self.assertEqual(review.offset, 12)
                self.assertIn("仅参考有记录", [review.rows.item(i, 1).text() for i in range(review.rows.rowCount())])
                review.pairs.setCurrentIndex(1)
                pages.append(review.page)
                self.assertEqual(review.offset, 16)
                self.assertIn(two, review.pair_detail.toPlainText())
                self.assertIn("刀径 (mm)：参考 3.5，计划 3.5", review.pair_detail.toPlainText())
                review.rows.setCurrentCell(0, 0)
                text = review.detail.toPlainText()
                for word in (f"0x{offsets[1][0]:X}", "扫角 +180.0°（逆时针）", "扫角 -180.0°（顺时针）", "弧方向：有差异"):
                    self.assertIn(word, text)
                review.rows.setCurrentCell(1, 0)
                self.assertIn("参考：本区间无对应记录", review.detail.toPlainText())
                build.assert_called_once()
        asyncio.run(through_mcp(snap, pages))
        self.assertEqual(self.state(), before)

    def test_rounded_radius_detail_identifies_exact_exterior_side(self):
        _, operation, _, offsets, _ = self.installed()
        before = self.state()
        dialog = self.open()
        review = self.review(dialog)
        spec = {"units": "mm", "position_tolerance_mm": .125, "angle_tolerance_deg": .001,
                "pairs": [pair(1, operation, "frame-rear", 1, (20., 14., 0.), records=1, actions=1)]}
        self.fields(dialog, spec)
        read_blocks = eng_reference_compare._read_selected_blocks

        for radius, y, center_x, side, explanation in (
            (4.125, 0., 0., None, ""),
            (4.125, 2.**-29, 0., "above_maximum", "精确半径高于允许上限"),
            (3.875, 0., 0., None, ""),
            (3.875, 0., 2.**-60, "below_minimum", "精确半径低于允许下限"),
        ):
            with self.subTest(display_radius=radius, exact_side=side):
                def neutral_radius(raw, mappings):
                    # Keep the public fixture's actual decoded location, type and
                    # explicit mapping; vary only the neutral geometry it hands off.
                    original = read_blocks(raw, mappings)[1][0]
                    start_angle = degrees(atan2(y, radius - center_x))
                    return {1: (SimpleNamespace(
                        offset=original.offset, opcode=original.opcode, kind=original.kind,
                        start_xyz_mm=(radius, y, -1.25), xyz_mm=(-radius, 0., -1.25),
                        center_xy_mm=(center_x, 0.), sweep_deg=-180. - start_angle,
                    ),)}

                with patch.object(eng_reference_compare, "_read_selected_blocks", side_effect=neutral_radius):
                    self.button(dialog, "Prepare").click()
                    snapshot = review.snapshot
                    self.assertIsNotNone(snapshot)
                    report = snapshot.summary()
                    status = "difference" if side else "match"
                    self.assertEqual(report["counts"], {status: 1})
                    page = self.c.read_eng_comparison_rows(
                        PATH, spec, report["comparison_hash"], **self.c.guard(), workspace=self.root, offset=0, limit=12,
                    )
                self.assertEqual(review.page, page)
                row, = page["rows"]
                self.assertEqual((report["pairs"][0]["block_index"], row["pair_index"],
                                  row["record_index"], row["action_index"], row["reference"]["offset"]),
                                 (1, 0, 0, 1, offsets[1][0]))
                expected = {"reference": radius, "plan": 4., "delta": radius - 4., "within_tolerance": side is None}
                if side:
                    expected["exact_radius_range_relation"] = side
                self.assertEqual(row["checks"]["arc_start_radius"], expected)
                self.assertEqual([key for key, value in row["checks"].items() if not value["within_tolerance"]],
                                 ["arc_start_radius"] if side else [])
                self.assertEqual(review.rows.item(0, 4).text(), "起半径" if side else "—")
                review.rows.setCurrentCell(0, 0)
                text = review.detail.toPlainText()
                self.assertIn(f"参考块 1 · 记录 0 · 字节 0x{offsets[1][0]:X}", text)
                self.assertIn("计划动作 1", text)
                detail = next(line for line in text.splitlines() if line.startswith("起半径："))
                self.assertIn(f"参考 {radius}，计划 4.0，差 {radius-4.}", detail)
                self.assertIn("参考半径和差值为近似显示", detail)
                if side:
                    self.assertIn(explanation, detail)
                else:
                    self.assertNotIn("精确半径", detail)
        self.assertEqual(self.state(), before)

    def test_reference_replacement_stops_paging_locating_and_periodic_watch(self):
        _, _, raw, _, spec = self.installed()
        dialog = self.open()
        self.fields(dialog, spec)
        go, review = self.button(dialog, "Prepare"), self.review(dialog)
        err = dialog.findChild(QLabel, "error")
        go.click()
        self.assertTrue(review.timer.isActive())
        self.assertIsNotNone(review.snapshot)

        def swap():
            before = self.source.stat()
            next_file = self.source.with_name("replacement.eng")
            next_file.write_bytes(raw)
            os.utime(next_file, ns=(before.st_atime_ns, before.st_mtime_ns))
            next_file.replace(self.source)

        for notify in (review.next.click, lambda: review.rows.setCurrentCell(0, 0)):
            before = self.state()
            swap()
            with patch.object(self.c, "_eng_comparison", side_effect=AssertionError("stale form recomputed")):
                notify()
            self.assert_clear(review)
            self.assertIn("ENG_REFERENCE_CHANGED", err.text())
            self.assertEqual(self.state(), before)
            go.click()
            self.assertIsNotNone(review.snapshot)
        swap()
        with patch("engraving.eng_reference_compare.read_reference", side_effect=AssertionError("watch read bytes")):
            for _ in range(12):
                QTest.qWait(50)
                if review.snapshot is None:
                    break
        self.assert_clear(review)
        self.assertIn("ENG_REFERENCE_CHANGED", err.text())
        self.assertEqual(self.source.read_bytes(), raw)

    def test_form_input_aba_reference_errors_and_all_lifecycle_retire_old_snapshot(self):
        _, _, raw, _, spec = self.installed()
        c = self.c
        dialog = self.open()
        self.fields(dialog, spec)
        review = self.review(dialog)
        go = self.button(dialog, "Prepare")
        arg = self.widget(dialog, QLineEdit, "PositionTolerance")
        before = self.state()
        real = c._eng_comparison

        def returns_after_edit(*args, **kwargs):
            snapshot = real(*args, **kwargs)
            old = arg.text()
            arg.setText(".001")
            arg.setText(old)
            return snapshot

        with patch.object(c, "_eng_comparison", side_effect=returns_after_edit):
            go.click()
            self.assert_clear(review)
        go.click()
        self.assertIsNotNone(review.snapshot)
        frame = self.widget(dialog, QTabWidget, "Mappings").widget(0)
        self.widget(frame, QLineEdit, "TranslateX").setText("11.01")
        self.assert_clear(review)
        self.widget(frame, QLineEdit, "TranslateX").setText("11.")
        review.timer.timeout.emit()
        self.assert_clear(review)
        go.click()
        self.window.showMinimized()
        self.app.processEvents()
        self.assert_clear(review)
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        review.timer.timeout.emit()
        self.assert_clear(review)
        go.click()
        dialog.hide()
        self.assert_clear(review)
        dialog.open()
        go.click()
        self.source.write_bytes(raw[:-1])
        go.click()
        self.assert_clear(review)
        self.assertIn("INVALID_ENG", dialog.findChild(QLabel, "error").text())
        self.source.write_bytes(raw)
        go.click()
        self.assertIsNotNone(review.snapshot)
        self.assertEqual(self.state(), before)
        c.create_circle((29., 17.), .75, **c.guard())
        self.assert_clear(review)
        self.assertFalse(go.isEnabled())
        go.clicked.emit()
        self.assert_clear(review)
        fresh = self.open()
        self.fields(fresh, spec)
        self.button(fresh, "Prepare").click()
        live = self.review(fresh)
        self.assertIsNotNone(live.snapshot)
        self.action(PLANAR_MENU_TITLE).trigger()
        self.assert_clear(live)
        self.assertFalse(fresh.isVisible())
        fresh = self.open()
        self.fields(fresh, spec)
        self.button(fresh, "Prepare").click()
        live = self.review(fresh)
        self.assertIsNotNone(live.snapshot)
        fresh.close()
        self.assert_clear(live)
        self.assertEqual(self.source.read_bytes(), raw)
