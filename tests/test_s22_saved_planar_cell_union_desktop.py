"""Offline Qt parity for the explicit target-Z union proof of one saved operation."""
from copy import deepcopy
from math import inf, nextafter
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTabWidget, QTableWidget,
)
from shiboken6 import isValid

from engraving.cam import canonical_digest
from engraving.relief_playback_panel import PlaybackReview
import test_s22_planar_playback_desktop as old
import test_s22_saved_planar_cell_union as proof
import test_s22_saved_planar_cells_desktop as single


_TOOL = "inspect_planar_playback_cell_union"


class S22SavedCellUnionDesktopTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = old.S22PlanarDesktopTests.setUp
    state = old.S22PlanarDesktopTests.state
    action = old.S22PlanarDesktopTests.action
    open = old.S22PlanarDesktopTests.open
    save = old.S22PlanarDesktopTests.save
    choose = old.S22PlanarDesktopTests.choose
    control = staticmethod(old.S22PlanarDesktopTests.control)
    pick_id = single.S22SavedPlanarCellsDesktopTests.pick_id
    registered = single.S22SavedPlanarCellsDesktopTests.registered
    scene = proof.S22SavedPlanarCellUnionTests.scene

    def setup_page(self):
        d = self.open()
        self.pick = self.control(d, QComboBox, "Operation")
        self.tabs = self.control(d, QTabWidget, "Tabs")
        self.assertEqual(self.tabs.tabText(2), "目标深度联合整格")
        for suffix, widget in (("Bind", QPushButton), ("Inspect", QPushButton), ("Input", QPlainTextEdit),
                               ("Table", QTableWidget), ("Binding", QLabel), ("Scope", QLabel), ("Status", QLabel),
                               ("Source", QLabel), ("Target", QLineEdit), ("Detail", QPlainTextEdit)):
            setattr(self, suffix, self.control(d, widget, "CellUnion" + suffix))
        self.tabs.setCurrentIndex(2)
        return d

    def fill(self, boxes, depth="-1.75"):
        self.Input.setPlainText("\n".join(", ".join(map(str, b)) for b in boxes))
        self.Target.setText(depth)

    def rows(self):
        return [self.Table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(self.Table.rowCount())]

    def test_union_only_footprint_single_cut_and_unknown_match_registered_and_source_actions(self):
        self.parity((0., 0.))

    def test_far_origin_keeps_work_frame_and_exact_union_leaf_identity(self):
        self.parity((652771.125, -529071.625))

    def parity(self, anchor):
        c = self.c
        oid, (x, y) = self.scene(anchor)
        boxes = [[x+9.875, y+7.875, x+10.125, nextafter(y+9.875, inf)],
                 [x+4.5, y+7.875, x+5.25, y+8.125], [x+1., y+1., x+1.5, y+2.]]
        before, transform = self.state(), self.window.canvas.transform()
        check = getattr(c, _TOOL)
        with (patch.object(c, _TOOL, wraps=check) as asked,
              patch.object(c, "inspect_toolpath_model", wraps=c.inspect_toolpath_model) as read_model):
            d = self.setup_page()
            self.assertEqual(self.Target.text(), "")
            self.assertFalse(self.Bind.isEnabled())
            self.pick_id(oid)
            self.assertFalse(self.Input.isEnabled())
            self.assertFalse(self.Target.isEnabled())
            self.assertEqual(self.Source.text(), "")
            read_model.assert_not_called()
            QTest.mouseClick(self.Bind, Qt.MouseButton.LeftButton)
            read_model.assert_called_once_with([oid], **c.guard())
            self.assertIn("图纸 (0.125, 0.25)", self.Source.text())
            self.assertEqual(self.Input.toPlainText(), "")
            self.assertEqual(self.Target.text(), "")
            self.fill(boxes, "")
            self.assertFalse(self.Inspect.isEnabled())
            self.Target.setText("-1.75")
            self.assertTrue(self.Inspect.isEnabled())
            asked.assert_not_called()
            QTest.mouseClick(self.Inspect, Qt.MouseButton.LeftButton)
            asked.assert_called_once()
            request = asked.call_args.kwargs
        result = self.registered(_TOOL, request)["result"]
        self.assertEqual(request, {"operation_id": oid, "cells_work_xy_mm": boxes, "target_z_mm": -1.75,
                                  "model_hash": result["source_model_hash"], **c.guard()})
        self.assertIn(result["source_model_hash"], self.Source.text())
        self.assertEqual(self.rows(), result["cells"])
        self.assertEqual([len(row["leaves"]) for row in self.rows()], [2, 1, 0])
        self.assertIn("2 格名义已证，1 格未知", self.Status.text())
        self.assertIn("不等于未切", self.Table.item(2, 2).text())
        s14 = self.registered("read_toolpath_model_steps", {"operation_ids": [oid], "operation_id": oid,
                              "model_hash": request["model_hash"], **c.guard(), "limit": 100})["result"]
        for row in (0, 1):
            self.Table.setCurrentCell(row, 0)
            for leaf in self.rows()[row]["leaves"]:
                w = leaf["witness"]
                actual = s14["steps"][w["action_index"]]
                self.assertEqual((actual["motion"], actual["type"]), ("cut", "line"))
                self.assertIn(f"层 {w['layer_index']} · 路径 {actual['path_ref'][1]} · 动作 {actual['index']}",
                              self.Detail.toPlainText())
                self.assertIn(str(leaf["dyadic_bounds"]), self.Detail.toPlainText())
                for field in ("start_mm", "end_mm"):
                    self.assertIn(str(actual[field]), self.Detail.toPlainText())
        self.Table.setCurrentCell(2, 0)
        self.assertIn(result["cells"][2]["unknown_reason"], self.Detail.toPlainText())
        self.assertNotIn("动作 ", self.Detail.toPlainText())
        self.tabs.setCurrentIndex(1)
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.Detail.toPlainText())
        self.control(d, QPushButton, "CellBind").click()
        self.control(d, QPlainTextEdit, "CellInput").setPlainText("\n".join(",".join(map(str, b)) for b in boxes))
        self.control(d, QPushButton, "CellInspect").click()
        self.assertEqual(self.control(d, QTableWidget, "CellTable").item(0, 0).data(Qt.ItemDataRole.UserRole)
                         ["status"], "unknown")
        self.assertIsNone(self.control(d, PlaybackReview, "Review").snapshot)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.window.canvas.transform(), transform)

    def test_real_one_ulp_slit_or_unreached_depth_show_unknown_never_partial(self):
        oid, (x, y) = self.scene((-651111.25, 553066.625), second_y=10., gap=True)
        boxes = [[x+11.875, y+7.875, x+12.125, y+10.125]]
        self.setup_page()
        self.pick_id(oid)
        self.Bind.click()
        for depth in ("-1.75", "-4.25"):
            self.fill(boxes, depth)
            self.Inspect.click()
            self.assertEqual(len(self.rows()), 1)
            result, = self.rows()
            self.assertEqual((result["status"], result["leaves"]), ("unknown", []))
            self.assertIn(result["unknown_reason"], self.Detail.toPlainText())
            self.assertIn("未知", self.Table.item(0, 2).text())
            if depth == "-4.25":
                self.assertIn("NO_CUT_AT_TARGET_DEPTH", self.Detail.toPlainText())

    def test_reject_invalid_inputs_and_stale_source_panel_does_not_change_project(self):
        oid, (x, y) = self.scene()
        _, arc = self.save((0., 0.), "arc")
        _, off = self.save((64., 64.), "off")
        moved, stale = self.save((99., 45.), "stale")
        self.c.move_entities([moved], (.125, 0.), **self.c.guard())
        self.c.cam_set_enabled(off, False, **self.c.guard())
        before = self.state()
        d = self.setup_page()
        for identity, message in ((off, "停用"), (stale, "过期"), (arc, "UNSUPPORTED_PLANAR_CELL_MOTION")):
            self.pick_id(identity)
            self.Bind.click()
            self.assertIn(message, self.Binding.text())
            self.Inspect.clicked.emit()
            self.assertFalse(self.Target.isEnabled())
            self.assertFalse(self.rows())
        self.pick_id(oid)
        self.Bind.click()
        boxes = [[x+9.875, y+7.875, x+10.125, y+9.875]]
        self.fill(boxes)
        self.Inspect.click()
        self.assertTrue(self.rows())
        for invalid, z in ((boxes*9, "-1.75"), (boxes*2, "-1.75"), ([[x-1, y, x+1, y+5]], "-1.75"),
                           (boxes, "nan"), (boxes, "0"), (boxes, "-4.3"), (boxes, "-1e-900")):
            self.fill(invalid, z)
            self.assertFalse(self.rows())
            self.Inspect.click()
            self.assertIn("未复核", self.Status.text())
            self.assertFalse(self.rows())
            self.assertFalse(self.Detail.toPlainText())
        self.assertEqual(self.state(), before)
        self.fill(boxes)
        self.Inspect.click()
        self.assertTrue(self.rows())
        self.c.cam_set_enabled(oid, False, **self.c.guard())
        self.assertFalse(isValid(d) and self.rows())
        self.assertFalse(isValid(self.Inspect) and self.Inspect.isEnabled())

    def test_typed_depth_and_rectangle_or_page_aba_late_results_cannot_reappear(self):
        oid, (x, y) = self.scene()
        _, other = self.save((62., 31.), "other")
        d = self.setup_page()
        self.pick_id(oid)
        boxes = [[x+9.875, y+7.875, x+10.125, y+9.875]]
        source, inspect = self.c.inspect_toolpath_model, getattr(self.c, _TOOL)

        def stale_source(*args, **kw):
            result = source(*args, **kw)
            self.pick_id(other)
            self.pick_id(oid)
            return result
        with patch.object(self.c, "inspect_toolpath_model", side_effect=stale_source):
            self.Bind.click()
        self.assertFalse(self.Target.isEnabled())
        self.assertEqual(self.Source.text(), "")
        def delayed(mode, **kw):
            result = inspect(**kw)
            if mode == "z":
                self.Target.setText("-1")
                self.Target.setText("-1.75")
            elif mode == "box":
                raw = self.Input.toPlainText()
                self.Input.setPlainText("1,1,2,2")
                self.Input.setPlainText(raw)
            elif mode == "tab":
                self.tabs.setCurrentIndex(1)
                self.tabs.setCurrentIndex(2)
            elif mode == "operation":
                self.pick_id(other)
                self.pick_id(oid)
            elif mode == "hidden":
                d.hide()
                d.show()
                self.app.processEvents()
            elif mode == "minimized":
                self.window.showMinimized()
                self.app.processEvents()
                self.window.showNormal()
                self.app.processEvents()
            else:
                d.reject()
            return result
        for mode in ("z", "box", "tab", "operation", "hidden", "minimized", "close"):
            with self.subTest(mode=mode):
                self.assertTrue(self.Bind.isEnabled(), mode)
                self.Bind.click()
                self.fill(boxes)
                with patch.object(self.c, _TOOL, side_effect=lambda **kw: delayed(mode, **kw)) as called:
                    self.Inspect.click()
                    called.assert_called_once()
                self.assertFalse(isValid(self.Table) and self.rows())
                self.assertFalse(isValid(self.Detail) and self.Detail.toPlainText())

    def test_project_reopen_keeps_operation_not_model_and_never_writes_project(self):
        oid, (x, y) = self.scene()
        c = self.c
        file = Path(c.save_project_as(self.root / "synthetic.cad.json", **c.guard())["path"])
        original = file.read_bytes()
        self.setup_page()
        self.pick_id(oid)
        self.Bind.click()
        boxes = [[x+9.875, y+7.875, x+10.125, y+9.875]]
        self.fill(boxes)
        with patch.object(c, _TOOL, wraps=getattr(c, _TOOL)) as checked:
            self.Inspect.click()
            previous = checked.call_args.kwargs
        canonical = self.rows()
        self.assertTrue(canonical)
        c.open_project(file, **c.guard())
        self.app.processEvents()
        self.assertFalse(isValid(self.Table) and self.rows())
        self.setup_page()
        self.assertEqual(self.pick.currentIndex(), 0)
        self.pick_id(oid)
        self.assertFalse(self.Source.text())
        self.assertFalse(self.Target.isEnabled())
        self.Bind.click()
        self.assertNotIn(previous["model_hash"], self.Source.text())
        self.assertEqual(self.Input.toPlainText(), "")
        self.assertEqual(self.Target.text(), "")
        self.fill(boxes)
        self.Inspect.click()
        self.assertEqual(self.rows(), canonical)
        self.assertEqual(self.registered(_TOOL, previous)["error"]["code"], "STALE_DOCUMENT")
        self.assertEqual(file.read_bytes(), original)

    def test_reject_mixed_or_corrupt_response_without_publishing_first_valid_cell(self):
        oid, (x, y) = self.scene()
        self.setup_page()
        self.pick_id(oid)
        self.Bind.click()
        self.fill([[x+9.875, y+7.875, x+10.125, y+9.875], [x+2, y+1, x+3, y+2]])
        original = getattr(self.c, _TOOL)
        def wrong(mode, **kw):
            result = deepcopy(original(**kw))
            if mode == "model":
                result["source_model_hash"] = "e"*64
            elif mode == "depth":
                result["target_z_mm"] = -2.625
            elif mode == "digest":
                result["union_probe_hash"] = "f"*64
                return result
            elif mode == "last":
                result["cells"][1]["leaves"] = result["cells"][0]["leaves"]
            elif mode == "leaf":
                result["cells"][0]["leaves"][-1]["witness"]["path_ref"][0] = 77
            result["union_probe_hash"] = canonical_digest({k: v for k, v in result.items() if k != "union_probe_hash"})
            return result
        for mode in ("model", "depth", "digest", "last", "leaf"):
            with patch.object(self.c, _TOOL, side_effect=lambda **kw: wrong(mode, **kw)):
                self.Inspect.click()
                self.assertFalse(self.rows(), mode)
                self.assertFalse(self.Detail.toPlainText(), mode)
                self.assertIn("未复核", self.Status.text())
