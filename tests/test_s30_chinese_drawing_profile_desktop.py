"""Synthetic offscreen tests for the live-drawing → four-line S17 review (no file use)."""

import unittest
from unittest.mock import patch

from engraving import rectangle_contour_toolpath
from engraving.document import WorkbenchError
import test_s30_chinese_drawing_desktop as desktop
from test_s30_chinese_drawing_task import circle, line


class DrawingProfileDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.ChineseDrawingDesktopTests.setUpClass.__func__)
    setUp = desktop.ChineseDrawingDesktopTests.setUp
    dispose = desktop.ChineseDrawingDesktopTests.dispose
    action = desktop.ChineseDrawingDesktopTests.action
    open = desktop.ChineseDrawingDesktopTests.open
    state = desktop.ChineseDrawingDesktopTests.state
    mcp = desktop.ChineseDrawingDesktopTests.mcp

    def draw(self, origin=(0., 0.), *, mirror=False):
        dialog, ui = self.open()
        p = ui.profile
        ui.tabs.setCurrentWidget(p)
        self.assertIsNone(p.source)
        self.assertFalse(p.review_button.isEnabled())
        self.assertFalse(p.compute_button.isEnabled())
        ui.tabs.setCurrentWidget(ui.draw_page)
        x, y = origin
        def point(a, b):
            return (x-a if mirror else x+a, y+b)
        a, b, c, d = (point(*v) for v in ((2, 3), (42, 3), (42, 31), (2, 31)))
        # Receipt order is neither contiguous for the contour nor in the intended directed order.
        texts = [circle(point(15, 14), 2), line(d, c), line(a, b), line(point(8, 9), point(11, 5)),
                 line(a, d), line(b, c)]
        ui.task.setPlainText("；".join(texts))
        ui.preview_button.click()
        ui.confirm_button.click()
        self.assertIsNotNone(ui.result)
        ui.tabs.setCurrentWidget(p)
        self.assertIs(ui.result, p.source)
        ids = [r["id"] for r in ui.result["entities"]]
        for cb in p.picks:
            self.assertEqual(cb.count(), 6)  # placeholder + only the five actual native LINEs
            self.assertIsNone(cb.currentData())
            self.assertEqual(cb.findData(ids[0]), -1)
        self.assertTrue(all(cb.currentData() is None for cb in p.options + p.directions))
        self.assertTrue(all(not w.text() for w in p.setup.fields.values()))
        return dialog, ui, p, ids

    def configure(self, p, ids, origin=(0., 0.), *, mirror=False, side="outside"):
        for cb, i in zip(p.picks, (2, 5, 1, 4), strict=True):
            cb.setCurrentIndex(cb.findData(ids[i]))
        for cb, rev in zip(p.directions, (False, False, True, True), strict=True):
            cb.setCurrentIndex(cb.findData(rev))
        for cb, val in zip(p.options, (side, "clockwise" if mirror else "counterclockwise", "profile"), strict=True):
            cb.setCurrentIndex(cb.findData(val))
        for key, value in dict(StockId="stock-a", ToolId="tool-b", FrameId="frame-c", Left=-70., Right=70., Bottom=-48., Top=72.,
                               OriginX=origin[0], OriginY=origin[1], Thickness=9., Diameter=4.,
                               Depth=2.375, Stepdown=.875, SafeZ=4.125).items():
            p.setup.fields[key].setText(str(value))
        p.setup.sources.setCurrentIndex(p.setup.sources.findData("operator_confirmed"))
        self.assertFalse(p.review_button.isEnabled())
        p.setup.axes.setChecked(True)
        self.assertTrue(p.review_button.isEnabled())

    def stage(self, p):
        p.review_button.click()
        self.assertIsNotNone(p.review, p.status.text())
        self.assertFalse(p.review["toolpath_generated"])
        self.assertIsNone(p.page)
        self.assertFalse(p.steps_text.toPlainText())
        self.assertFalse(self.window.canvas._preview)
        return p.review

    def compare(self, origin, *, mirror=False, side="outside"):
        _, ui, p, ids = self.draw(origin, mirror=mirror)
        self.configure(p, ids, origin, mirror=mirror, side=side)
        before = self.state()
        with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("review ran the path engine")):
            r = self.stage(p)
        args = p.args()
        self.assertEqual(self.mcp("prepare_chinese_drawing_rectangle_profile", args)["result"], r)
        self.assertEqual([e["id"] for e in r["excluded_entities"]], [ids[0], ids[3]])
        for text in ("毛坯顶 Z=0", "4.125", "每层上限", "定稿", "反向", "frame-c", "CIRCLE", *ids):
            self.assertIn(text, p.review_text.toPlainText())
        p.compute_button.click()
        self.assertIsNotNone(p.page, p.status.text())
        digest = p.page["model_hash"]
        self.assertNotEqual(digest, p.page["s17_model_hash"])
        rows = []
        while True:
            page = p.page
            args1 = args | dict(review_hash=r["review_hash"], model_hash=digest, offset=page["offset"], limit=10)
            self.assertEqual(self.mcp("preview_chinese_drawing_rectangle_profile", args1)["result"], page)
            self.assertTrue(all(set(cut["entity_ids"]) <= {ids[i] for i in (2, 5, 1, 4)} for cut in page["cut_sources"]))
            self.assertEqual(page["frame"]["origin_drawing_xy_mm"], list(origin))
            self.assertFalse(any(page[k] for k in ("machine_ready", "toolpath_exportable", "writes_files")))
            cuts = [s for s in page["steps"] if s["motion"] == "cut"]
            self.assertEqual(len(self.window.canvas._preview), len(cuts))
            for item, cut in zip(self.window.canvas._preview, cuts, strict=True):
                # The CAD view projects work coordinates at the declared drawing origin and inverts scene Y.
                # Negative sweeps reverse the visual arc endpoints but not the original action direction.
                ends = [cut["start_mm"], cut["end_mm"]]
                if cut["type"] == "arc" and cut["sweep_deg"] < 0:
                    ends.reverse()
                first, last = item.elementAt(0), item.currentPosition()
                for actual, xyz in zip(((first.x, first.y), (last.x(), last.y())), ends, strict=True):
                    self.assertAlmostEqual(actual[0], xyz[0]+origin[0], delta=1e-8)
                    self.assertAlmostEqual(actual[1], -(xyz[1]+origin[1]), delta=1e-8)
            self.assertIn("工件 XYZ", p.steps_text.toPlainText())
            rows.extend(page["steps"])
            if not p.next_button.isEnabled():
                break
            p.next_button.click()
            self.assertIsNotNone(p.page, p.status.text())
        self.assertEqual([s["index"] for s in rows], list(range(30 if side == "outside" else 18)))
        if side == "outside":
            self.assertEqual([s["sweep_deg"] for s in rows if s["type"] == "arc"], [90.*(-1 if mirror else 1)]*12)
        self.assertEqual(min(s["end_mm"][2] for s in rows), -2.375)
        p.prev_button.click()
        self.assertEqual(p.page["offset"], max(0, page["offset"]-10))
        p.cancel_button.click()
        self.assertIsNone(p.page)
        self.assertIsNone(p.review)
        self.assertFalse(self.window.canvas._preview)
        self.assertIs(p.source, ui.result)
        self.assertEqual(self.state(), before)

    def test_far_mirrored_mixed_batch_matches_registered_actions_and_work_frame(self):
        self.compare((-705234.125, 590041.375), mirror=True)

    def test_near_inside_path_only_for_the_four_explicit_edges(self):
        self.compare((.125, -.375), side="inside")

    def test_inputs_tab_cancel_and_rendered_review_cannot_reuse_old_calculation(self):
        _, ui, p, ids = self.draw()
        self.configure(p, ids)
        for change in ("name", "side", "direction", "tab", "text", "packet", "cancel"):
            r = self.stage(p)
            if change == "name":
                p.setup.fields["StockId"].setText("另一个")
                p.setup.fields["StockId"].setText("stock-a")
            elif change == "side":
                p.options[0].setCurrentIndex(1)
                p.options[0].setCurrentIndex(2)
            elif change == "direction":
                p.directions[0].setCurrentIndex(2)
                p.directions[0].setCurrentIndex(1)
            elif change == "tab":
                ui.tabs.setCurrentWidget(ui.dxf)
                ui.tabs.setCurrentWidget(p)
            elif change == "text":
                p.review_text.appendPlainText("不同的范围")
            elif change == "packet":
                r["source_edges"][0]["reverse"] = True
            else:
                p.cancel_button.click()
            with patch.object(self.c, "preview_chinese_drawing_rectangle_profile", side_effect=AssertionError("stale calculation")):
                p.compute_button.clicked.emit()
            self.assertIsNone(p.review)
            self.assertIsNone(p.page)

    def test_reject_bad_chain_and_clear_stale_or_late_model(self):
        _, _, p, ids = self.draw()
        self.configure(p, ids)
        p.directions[2].setCurrentIndex(1)  # wrong direction → opens the chain
        p.review_button.click()
        self.assertIn("INVALID_RECTANGLE_PROFILE_CHAIN", p.status.text())
        self.assertIsNone(p.review)
        p.directions[2].setCurrentIndex(2)
        self.stage(p)
        p.compute_button.click()
        self.assertTrue(self.window.canvas._preview)
        with patch.object(self.c, "preview_chinese_drawing_rectangle_profile",
                          side_effect=WorkbenchError("PREVIEW_MISMATCH", "wrong page")):
            p.next_button.click()
        self.assertIsNone(p.page)
        self.assertFalse(self.window.canvas._preview)
        self.stage(p)
        base = self.c.preview_chinese_drawing_rectangle_profile
        def late(**kw):
            result = base(**kw)
            p.setup.axes.setChecked(False)
            p.setup.axes.setChecked(True)
            return result
        with patch.object(self.c, "preview_chinese_drawing_rectangle_profile", side_effect=late):
            p.compute_button.click()
        self.assertIsNone(p.review)
        self.assertIsNone(p.page)
        self.assertFalse(self.window.canvas._preview)

    def test_selection_aba_and_project_reopen_do_not_restore_receipt(self):
        d, _, p, ids = self.draw()
        self.configure(p, ids)
        self.stage(p)
        p.compute_button.click()
        self.assertTrue(self.window.canvas._preview)
        self.c.select_entities([ids[1]])
        self.c.select_entities([])
        self.assertIsNone(p.source)
        self.assertIsNone(p.review)
        self.assertFalse(self.window.canvas._preview)
        self.assertFalse(p.next_button.isEnabled())
        project = self.workspace / "重开合成图.cad.json"
        self.c.save_project_as(project, **self.c.guard())
        self.c.open_project(project, **self.c.guard())
        d.close()
        _, ui = self.open()
        ui.tabs.setCurrentWidget(ui.profile)
        self.assertIsNone(ui.profile.source)
        self.assertFalse(ui.profile.compute_button.isEnabled())

    def test_hide_retires_preview_overlay_and_does_not_undo_drawing(self):
        dialog, ui, p, ids = self.draw()
        self.configure(p, ids)
        self.stage(p)
        p.compute_button.click()
        self.assertTrue(self.window.canvas._preview)
        before = self.state()
        dialog.hide()
        dialog.show()
        self.app.processEvents()
        self.assertIsNone(ui.result)
        self.assertIsNone(p.source)
        self.assertIsNone(p.page)
        self.assertFalse(p.review_text.toPlainText())
        self.assertFalse(p.steps_text.toPlainText())
        self.assertFalse(self.window.canvas._preview)
        self.assertFalse(p.compute_button.isEnabled())
        self.assertEqual(self.state(), before)

    def test_wrong_later_page_identity_or_truncated_tail_removes_old_overlay(self):
        _, _, p, ids = self.draw()
        self.configure(p, ids)
        original = self.c.preview_chinese_drawing_rectangle_profile
        for change in ({"next_offset": None}, {"model_hash": "f" * 64}):
            self.stage(p)
            p.compute_button.click()
            self.assertTrue(self.window.canvas._preview)
            def tamper(**kw):
                return original(**kw) | change
            with patch.object(self.c, "preview_chinese_drawing_rectangle_profile", side_effect=tamper):
                p.next_button.click()
            self.assertIn("PREVIEW_MISMATCH", p.status.text())
            self.assertIsNone(p.page)
            self.assertFalse(p.review_text.toPlainText())
            self.assertFalse(self.window.canvas._preview)
