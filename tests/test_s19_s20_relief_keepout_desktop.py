"""Real S19 and S20 Qt menus over the same protected heightfield as registered MCP."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QWidget

from engraving import relief_finishing, relief_process
from engraving.mcp_bridge import make_server
from engraving.relief_finishing_panel import MENU_TITLE as FINISHING_MENU, ResidualPlot
from engraving.relief_process_panel import MENU_TITLE as PROCESS_MENU, PAGE_SIZE, ProcessReview
import test_s19_relief_rectangular_keepout as core
import test_s19_residual_desktop as finish_controls
import test_s20_relief_desktop as process_controls


_BOX = ("KeepoutLeft", "KeepoutBottom", "KeepoutRight", "KeepoutTop")
_NAMES = ("左侧", "右侧", "下侧", "上侧")
_SIDES = ("left", "right", "below", "above")
_CHOICE = "rectangular_keepout"
_CASES = (((0.,0.), False), ((-608_541.125,493_117.375), True))


class ReliefKeepoutDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        process_controls.S20ReliefDesktopTests.setUpClass()
        cls.application = process_controls.S20ReliefDesktopTests.application

    def setUp(self):
        process_controls.S20ReliefDesktopTests.setUp(self)
        self.server = make_server(self.root)
        self.workspace = self.root
        (self.root / "保留.txt").write_bytes(b"unchanged test sandbox file")

    close_window = process_controls.S20ReliefDesktopTests.close_window
    install = process_controls.S20ReliefDesktopTests.install
    action = process_controls.S20ReliefDesktopTests.action
    inspect_table = process_controls.S20ReliefDesktopTests.inspect_table
    state_of = core.RectangularKeepoutTests.state

    def state(self):
        return self.state_of(self.c)

    def via(self, tool, settings, case, **more):
        grid, keepout = case
        return core.RectangularKeepoutTests.tool(self, self.c, tool,
            {"grid_id": grid, "spec": settings, "keepout_work_mm": keepout, **self.c.guard(), **more})

    def open(self, *, process=False):
        self.action(PROCESS_MENU if process else FINISHING_MENU).trigger()
        self.application.processEvents()
        dialog = self.window._operation_form
        self.assertIsNotNone(dialog)
        return dialog

    def widget(self, dialog, cls, key, process):
        return dialog.findChild(cls, ("reliefProcess" if process else "reliefFinishing") + key)

    def entry(self, dialog, field, *, process=True):
        return self.widget(dialog, QLineEdit, field, process)

    def label(self, dialog, key, *, process=True):
        return self.widget(dialog, QLabel, key, process).text()

    def control(self, dialog, cls, field):
        return self.widget(dialog, cls, field, True)

    def select(self, dialog, domain, *, process):
        mode = self.widget(dialog, QComboBox, "BoundaryMode", process)
        self.assertGreaterEqual(mode.findData(domain), 0)
        mode.setCurrentIndex(mode.findData(domain))

    def prepare(self, dialog, grid, setup, *, process):
        control = self.widget(dialog, QWidget, "KeepoutFields", process)
        self.assertTrue(control.isHidden())
        self.select(dialog, _CHOICE, process=process)
        self.assertTrue(control.isVisible())
        self.assertTrue(self.widget(dialog, QWidget, "CutoutFields", process).isHidden())
        self.assertTrue(all(not self.entry(dialog, key, process=process).text() for key in _BOX))
        self.assertIsNone(self.widget(dialog, QComboBox, "Grid", process).currentData())
        if process:
            for field in ("Rough", "Finish"):
                self.assertFalse(self.control(dialog, QCheckBox, field).isChecked())
            process_controls.S20ReliefDesktopTests.populate_setup(self, dialog, grid.id, setup)
            for stage in reversed(setup["stages"]):
                process_controls.S20ReliefDesktopTests.populate_stage(self, dialog, stage)
        else:
            picker = self.widget(dialog, QComboBox, "Grid", False)
            picker.setCurrentIndex(picker.findData(grid.id))
            for key, value in finish_controls.field_values(setup).items():
                self.entry(dialog, key, process=False).setText(str(value))

    def fill(self, dialog, bounds, *, process):
        for key, value in zip(_BOX, bounds, strict=True):
            self.entry(dialog, key, process=process).setText(str(value))

    def error(self, dialog):
        return dialog.findChild(QLabel, "error").text()

    def reset_assertions(self, dialog, *, process):
        plot = self.widget(dialog, ResidualPlot, "KeepoutPlot" if process else "Plot", process)
        witness = self.widget(dialog, QComboBox, "KeepoutWitness", process)
        self.assertIsNone(plot.snapshot)
        self.assertFalse(plot._keepout or plot._cuts)
        self.assertEqual(witness.count(), 1)
        self.assertFalse(witness.isEnabled())
        self.assertEqual(self.label(dialog, "KeepoutDetail" if process else "Detail", process=process), "")
        if process:
            review = self.control(dialog, ProcessReview, "Review")
            process_controls.S20ReliefDesktopTests.assert_cleared(self, review)
            self.assertTrue(review.keepout_panel.isHidden())
            for name in ("Save", "SaveL", "SaveKeepout"):
                self.assertFalse(self.control(dialog, QPushButton, name).isEnabled())

    def inspect_pixels(self, plot, keepout, cuts):
        self.application.processEvents()
        view = plot._view()
        image = plot.grab().toImage()

        def pixel(x, y):
            p = view.to_pixels(x,y)
            scale = image.devicePixelRatio()
            return image.pixelColor(round(p.x()*scale),round(p.y()*scale)).name()

        i, j, k, l = keepout
        self.assertEqual(pixel((i+k)/2,(j+l)/2), "#e8e0ee")
        center = view.to_pixels((i+k)/2,(j+l)/2).toPoint()
        if cuts:
            rather_than_guessed = next(row for row in cuts if row["motion"] == "cut")
            a, b = rather_than_guessed["start_mm"], rather_than_guessed["end_mm"]
            self.assertIn(pixel((a[0]+b[0])/2,a[1]), ("#376aae","#14806c","#aa690c","#a33547"))
        return center

    def test_s19_actual_qt_near_and_mirrored_frozen_cuts_excluded_pixels_and_four_original_witnesses(self):
        for frame, mirror in _CASES:
            with self.subTest(frame=frame):
                grid, spec, keepout, _ = core.fixture(frame, mirrored=mirror)
                self.install(grid)
                before = self.state()
                dialog = self.open()
                self.prepare(dialog, grid, spec, process=False)
                preview = self.widget(dialog, QPushButton, "Preview", False)
                witness = self.widget(dialog, QComboBox, "KeepoutWitness", False)
                c = self.c
                with (patch.object(c, "_relief_finishing_keepout_snapshot", wraps=c._relief_finishing_keepout_snapshot) as solve,
                      patch.object(c, "_relief_finishing_l_snapshot", side_effect=AssertionError("used L domain"))):
                    preview.click()
                    self.assertIn("保留", self.error(dialog))
                    solve.assert_not_called()
                    self.fill(dialog, keepout, process=False)
                    QTest.mouseClick(preview, Qt.MouseButton.LeftButton)
                    solve.assert_called_once_with(grid.id,spec,keepout,**c.guard())
                    plot = self.widget(dialog, ResidualPlot, "Plot", False)
                    frozen = plot.snapshot
                    self.assertIsNotNone(frozen)
                    self.assertIn("已排除", self.label(dialog, "Summary", process=False))
                    self.assertIsNone(witness.currentData())
                    self.assertEqual(witness.count(), 5)
                    for index in range(1,5):
                        witness.setCurrentIndex(index)
                        action = frozen.steps[witness.currentData()]
                        text = self.label(dialog, "Detail", process=False)
                        self.assertIn(_NAMES[index-1], text)
                        self.assertIn(", ".join(map(str, action.start_mm)), text)
                        self.assertIn(", ".join(map(str, action.end_mm)), text)
                    solve.assert_called_once()
                registered, rows = self.via(core._S19,spec,(grid.id,keepout),limit=45), []
                page = registered
                while True:
                    self.assertEqual(frozen.page(page["offset"],45),page)
                    rows.extend(page["steps"])
                    if page["next_offset"] is None:
                        break
                    page = self.via(core._S19,spec,(grid.id,keepout),limit=45,offset=page["next_offset"],
                                    plan_hash=registered["plan_hash"])
                self.assertEqual(tuple(registered["keepout_witness_action_indices"][name] for name in _SIDES),
                                 tuple(witness.itemData(j) for j in range(1,5)))
                cuts = [row for row in rows if row["motion"]=="cut"]
                self.assertTrue(any(row["start_mm"][2]!=row["end_mm"][2] for row in cuts))
                self.assertEqual({i for i,_ in plot._cuts},{row["index"] for row in cuts})
                center = self.inspect_pixels(plot,keepout,cuts)
                QTest.mouseClick(plot,Qt.MouseButton.LeftButton,pos=center)
                details = self.label(dialog, "Detail", process=False)
                self.assertIn("已排除、未评估", details)
                self.assertNotIn("工件 XYZ", details)
                self.assertEqual(self.state(),before)
                dialog.reject()
                self.reset_assertions(dialog, process=False)

    def test_s20_actual_stages_match_mcp_and_only_selected_actual_layer_drawn_with_witness_navigation(self):
        for frame, mirror in _CASES:
            with self.subTest(frame=frame):
                grid, spec, keepout, _ = core.fixture(frame, mirrored=mirror)
                stages = core.process(spec)
                self.install(grid)
                before = self.state()
                dialog = self.open(process=True)
                self.prepare(dialog, grid, stages, process=True)
                preview = self.control(dialog, QPushButton, "Preview")
                review = self.control(dialog, ProcessReview,"Review")
                c = self.c
                with patch.object(c,"_relief_process_keepout_snapshot",wraps=c._relief_process_keepout_snapshot) as solve:
                    preview.click()
                    self.assertIn("保留",self.error(dialog))
                    solve.assert_not_called()
                    self.fill(dialog,keepout,process=True)
                    QTest.mouseClick(preview,Qt.MouseButton.LeftButton)
                    solve.assert_called_once_with(grid.id,stages,keepout,**c.guard())
                    snapshot = review.snapshot
                    first = snapshot.page(0,PAGE_SIZE)
                    self.assertTrue(review.keepout_panel.isVisible())
                    self.assertFalse(review.keepout_plot._cuts)
                    self.assertFalse(review.keepout_witness.isEnabled())
                    self.assertIn("不",self.label(dialog,"Scope"))
                    self.assertIn("未评估",review.summary.text())
                    self.assertEqual(review.keepout_plot._keepout,tuple(keepout))
                    self.inspect_pixels(review.keepout_plot,keepout,[])
                    for stage in first["stages"]:
                        layer = stage["layers"][-1]
                        start = layer["first_step_index"]
                        review.layers.setCurrentIndex(review.layers.findData(start))
                        self.assertTrue(review.keepout_witness.isEnabled())
                        rows = snapshot.steps[start:start+layer["step_count"]]
                        actual = {i for i,row in enumerate(rows,start) if row.line.motion=="cut"}
                        plotted = {i for i,_ in review.keepout_plot._cuts}
                        self.assertEqual(actual,plotted)
                        cuts = [row.report(i, grid.id, first["boundary_id"]) for i,row in enumerate(rows,start)
                                if row.line.motion=="cut"]
                        if stage["kind"]=="finish":
                            self.assertTrue(any(row["start_mm"][2]!=row["end_mm"][2] for row in cuts))
                        self.inspect_pixels(review.keepout_plot,keepout,cuts)
                        # An actual witness in a later table page (including
                        # the source-to-layer offset after an initial connect).
                        pick = review.keepout_witness
                        pick.setCurrentIndex(4)
                        index = pick.currentData()
                        source = first["source_keepout_witness_action_indices"]["above"]
                        self.assertEqual(index, start+layer["step_count"]-len(snapshot.source.steps)+source)
                        self.assertEqual(review.offset,index//PAGE_SIZE*PAGE_SIZE)
                        self.assertEqual(review.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole),index)
                        detail = review.keepout_detail.text()
                        self.assertIn(f"S19 来源动作 {source+1}",detail)
                        self.assertIn(str(stage["stage_id"]),detail)
                        self.assertIn(", ".join(map(str,snapshot.steps[index].line.end_mm)),detail)
                    solve.assert_called_once()
                via_first = self.via(core._S20,stages,(grid.id,keepout),limit=PAGE_SIZE)
                self.assertEqual(first,via_first)
                via_page = self.via(core._S20,stages,(grid.id,keepout),limit=PAGE_SIZE,offset=review.offset,
                                    plan_hash=first["plan_hash"])
                self.inspect_table(review,via_page)
                self.assertEqual(via_page,snapshot.page(review.offset,PAGE_SIZE))
                self.assertFalse(set(i for i,row in enumerate(snapshot.steps) if row.line.motion=="connect")
                                 & {i for i,_ in review.keepout_plot._cuts})
                review.layers.setCurrentIndex(0)
                self.assertFalse(review.keepout_plot._cuts)
                for name in ("Save","SaveL"):
                    button = self.control(dialog,QPushButton,name)
                    self.assertTrue(button.isHidden())
                    self.assertFalse(button.isEnabled())
                    button.clicked.emit()  # old queued clicks may not save a distinct scope
                self.assertEqual(self.state(),before)
                self.assertEqual(self.window.canvas._cam_paths,())
                dialog.reject()
                self.reset_assertions(dialog,process=True)

    def test_stale_invalid_tails_hiding_and_input_or_selection_aba_leave_no_old_result(self):
        grid, setup, keepout, _ = core.fixture()
        self.install(grid)
        c = self.c
        unique = c.create_line((0.,0.), (1.,2.), **c.guard())["entity_id"]
        c.select_entities([])
        for is_process in (False,True):
            with self.subTest(process=is_process):
                spec = core.process(setup) if is_process else setup
                solve_name = "_relief_process_keepout_snapshot" if is_process else "_relief_finishing_keepout_snapshot"
                real = getattr(c,solve_name)
                dialog = self.open(process=is_process)
                self.prepare(dialog,grid,spec,process=is_process)
                self.fill(dialog,keepout,process=is_process)
                preview = self.widget(dialog,QPushButton,"Preview",is_process)

                def late(*a,**kw):
                    plan = real(*a,**kw)
                    bound = self.entry(dialog,"KeepoutTop",process=is_process)
                    before = bound.text()
                    bound.setText(str(keepout[3]+.25))
                    bound.setText(before)
                    return plan

                with patch.object(c,solve_name,side_effect=late):
                    preview.click()
                    self.reset_assertions(dialog,process=is_process)
                preview.click()
                plan = self.control(dialog,ProcessReview,"Review").snapshot if is_process else (
                    self.widget(dialog,ResidualPlot,"Plot",False).snapshot)
                self.assertIsNotNone(plan)
                self.select(dialog,"orthogonal_l",process=is_process)
                self.select(dialog,_CHOICE,process=is_process)
                self.reset_assertions(dialog,process=is_process)
                self.assertTrue(all(not self.entry(dialog,key,process=is_process).text() for key in _BOX))
                self.fill(dialog,[-1.75,*keepout[1:]],process=is_process)
                preview.click()
                self.assertIn("INVALID_RELIEF_RECTANGULAR_KEEPOUT",self.error(dialog))
                self.reset_assertions(dialog,process=is_process)
                self.fill(dialog,keepout,process=is_process)
                if is_process:
                    self.entry(dialog,"FinishStepdown").setText(".125")
                    preview.click()
                    self.assertIn("RELIEF_PROCESS_STEPDOWN",self.error(dialog))
                    self.reset_assertions(dialog,process=True)
                    self.entry(dialog,"FinishStepdown").setText(".625")
                    actual = real(grid.id,spec,keepout,**c.guard())
                    end = actual.steps[-1]
                    invalid = replace(actual, steps=(*actual.steps[:-1], replace(end,line=replace(end.line,row_index=992))))
                    invalid = replace(invalid,plan_hash=relief_process.plan_identity(invalid.source,invalid.stages,invalid.steps))
                else:
                    actual = real(grid.id,spec,keepout,**c.guard())
                    invalid = replace(actual,keepout_witnesses=actual.keepout_witnesses[::-1])
                    invalid = replace(invalid,plan_hash=relief_finishing.plan_identity(
                        c.document.id,c.document.revision,grid,invalid.scope,invalid.boundary_id,
                        invalid.parameters,invalid.steps,keepout_witnesses=invalid.keepout_witnesses))
                with patch.object(c,solve_name,return_value=invalid):
                    preview.click()
                    self.assertIn("PREVIEW_MISMATCH",self.error(dialog))
                    self.reset_assertions(dialog,process=is_process)
                preview.click()
                if is_process:
                    review = self.control(dialog,ProcessReview,"Review")
                    real_page = relief_process.ProcessSnapshot.page

                    def late_page(self_snapshot, offset, limit):
                        got = real_page(self_snapshot,offset,limit)
                        dialog.hide()
                        dialog.show()
                        return got

                    with patch.object(relief_process.ProcessSnapshot,"page",late_page):
                        review.layers.setCurrentIndex(1)
                    self.reset_assertions(dialog,process=True)
                    preview.click()

                    def wrong_page(self_snapshot, offset, limit):
                        got = real_page(self_snapshot,offset,limit)
                        return got | {"steps": [got["steps"][0] | {"span_index": 927}, *got["steps"][1:]]}

                    with patch.object(relief_process.ProcessSnapshot,"page",wrong_page):
                        review.layers.setCurrentIndex(1)
                        self.assertIn("PREVIEW_MISMATCH",review.summary.text())
                        self.assertEqual(review.table.rowCount(),0)
                        self.assertIsNone(review.keepout_plot.snapshot)
                    preview.click()
                self.window.showMinimized()
                self.application.processEvents()
                self.reset_assertions(dialog,process=is_process)
                self.window.showNormal()
                dialog.showNormal()
                self.application.processEvents()
                self.reset_assertions(dialog,process=is_process)
                preview.click()
                if not is_process:
                    self.action(PROCESS_MENU).trigger()
                    self.reset_assertions(dialog,process=False)
                    self.window._operation_form.reject()
                else:
                    c.select_entities([unique])
                    c.select_entities([])
                    self.reset_assertions(dialog,process=True)
                    dialog.reject()
        self.assertEqual({p.name for p in self.root.iterdir()}, {"保留.txt"})

    def test_valid_rectangle_save_cannot_leak_into_keepout_or_reappear_on_mode_return(self):
        grid, setup, keepout, _ = core.fixture(inside_high=False)
        self.install(grid)
        c = self.c
        before = self.state()
        dialog = self.open(process=True)
        rect = core.process(setup)
        process_controls.S20ReliefDesktopTests.populate_setup(self,dialog,grid.id,rect)
        for stage in rect["stages"]:
            process_controls.S20ReliefDesktopTests.populate_stage(self,dialog,stage)
        calculate = self.control(dialog,QPushButton,"Preview")
        save, save_l, save_keepout = (self.control(dialog,QPushButton,name) for name in ("Save","SaveL","SaveKeepout"))
        calculate.click()
        self.assertTrue(save.isEnabled() and save.isVisible())
        self.assertTrue(save_keepout.isHidden())
        with (patch.object(c,"cam_commit_relief_process",side_effect=AssertionError("leaked rectangle save")),
              patch.object(c,"cam_commit_relief_process_l_boundary",side_effect=AssertionError("leaked L save"))):
            self.select(dialog,_CHOICE,process=True)
            self.reset_assertions(dialog,process=True)
            self.fill(dialog,keepout,process=True)
            calculate.click()
            review = self.control(dialog,ProcessReview,"Review")
            self.assertIsNotNone(review.snapshot)
            self.assertTrue(save.isHidden() and save_l.isHidden())
            self.assertTrue(save_keepout.isEnabled() and save_keepout.isVisible())
            save.clicked.emit()
            save_l.clicked.emit()
            self.select(dialog,"rectangle",process=True)
            self.reset_assertions(dialog,process=True)
            save.clicked.emit()
            save_keepout.clicked.emit()
            calculate.click()
            self.assertTrue(save.isEnabled() and save.isVisible())
            self.assertTrue(save_keepout.isHidden())
        self.assertEqual(self.state(),before)


if __name__ == "__main__":
    unittest.main()
