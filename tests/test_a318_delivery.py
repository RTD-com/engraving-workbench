"""Synthetic modeling delivery checks. No original JDP or machine data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QProgressDialog, QPushButton
from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import Drawing, WorkbenchError
from engraving.height_grid import HeightGrid
from engraving.recovery import RecoveryStore
from engraving.sculpt_layer_panel import open_sculpt
from engraving.sculpt_layers import initialize, read_rows


def grid(nx=501, ny=601):
    return HeightGrid("base", "test", nx, ny, (-1., 2.), (.1, .1),
                      bytes(nx*ny*4), bytes((50, 60, 70))*(nx*ny))


class Delivery(TestCase):
    def setUp(self):
        # A runner's TEMP can be an alias. Recovery pins the physical root.
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.c = Commands()

    def test_large_model_local_edit_and_standalone_reopen(self):
        c = self.c
        original = grid()
        c.document.edit(Drawing(height_grids=(original,)))
        proposal = c.preview_sculpt_layers("initialize", "base", **c.guard())
        c._commit_sculpt(proposal["sculpt_preview_id"])
        k = proposal["result_id"]
        before = c.document.drawing
        query = c.preview_sculpt_layers("set_sample", k, **c.guard(), target="flow",
                                        cell=[600,500], height_mm=1.)
        self.assertEqual(query["changed_points"], 1)
        c._commit_sculpt(query["sculpt_preview_id"])
        result = c.document.drawing
        self.assertEqual(result.height_grids[0], original)
        self.assertEqual(result.height_grids[1].elevations[:-4], original.elevations[:-4])
        self.assertEqual(result.sculpt_layers[0].labels[-4:], bytes([1,50,60,70]))
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, before)
        c.redo(**c.guard())
        folder = self.root / "workspace"
        folder.mkdir()
        recovery = RecoveryStore(folder, self.root / "snapshots")
        row = recovery.checkpoint(c)
        self.assertEqual(RecoveryStore(folder, self.root / "snapshots").read(row), result)
        path = folder / "model.cad.json"
        c.save_project_as(path, **c.guard())
        fresh = Commands()
        fresh.open_project(path, **fresh.guard())
        self.assertEqual(fresh.document.drawing, result)
        self.assertEqual(fresh.inspect_sculpt_layers(fresh.document.id, k, offset=original.count-1)
                         ["samples"][0]["height_mm"], 1.)

    def test_large_color_edit_reports_exact_bounds_without_touching_height(self):
        c = self.c
        g = grid(401, 201)
        model, derived = initialize(g, "copy")
        c.document.edit(Drawing(height_grids=(g, derived), sculpt_layers=(model,)))
        proposal = c.preview_sculpt_effect("level_color", "copy", cell=[0,0], swatch=[1,2,3],
                                           side="at_least", **c.guard())
        self.assertEqual(proposal["changed_cells_xy"], (0,0,400,200))
        self.assertEqual(proposal["changed_points"], g.count)
        c._commit_sculpt(proposal["sculpt_preview_id"])
        self.assertEqual(c.document.drawing.height_grids, (g,derived))

    def test_small_legacy_read_does_not_reserve_full_project_limit(self):
        from engraving import storage
        path = self.root / "old.cad.json"
        storage.save_project(Drawing(), path)
        size = path.stat().st_size
        with path.open("rb") as source, patch.object(Path, "open", return_value=source), \
                patch.object(source, "read", wraps=source.read) as read:
            self.assertEqual(storage.read_project(path), Drawing())
            self.assertLessEqual(read.call_args_list[0].args[0], size + 1)
        with patch.object(storage.os, "fstat") as fstat:
            fstat.return_value.st_size = size - 1
            with self.assertRaises(WorkbenchError):
                storage.read_project(path)

    def test_out_of_memory_on_reopen_preserves_active_project(self):
        from engraving import storage
        path = self.root / "old.cad.json"
        storage.save_project(Drawing(), path)
        old = self.c.document
        with patch.object(storage.json, "loads", side_effect=MemoryError):
            with self.assertRaises(WorkbenchError) as e:
                self.c.open_project(path, **self.c.guard())
        self.assertEqual(e.exception.code, "PROJECT_MEMORY_LIMIT")
        self.assertIs(self.c.document, old)

    def test_total_limit_checked_before_allocating_or_decoding(self):
        c = self.c
        g = grid(3, 2)
        model, derived = initialize(g, "copy")
        c.document.edit(Drawing(height_grids=(g, derived), sculpt_layers=(model,)))
        with patch("engraving.sculpt_layers.MAX_POINTS", 10):
            with patch("engraving.sculpt_layer_commands.initialize", side_effect=AssertionError):
                with self.assertRaisesRegex(WorkbenchError, "总采样"):
                    c.preview_sculpt_layers("initialize", "base", **c.guard())
            with patch("engraving.sculpt_layers._blob", side_effect=AssertionError):
                with self.assertRaisesRegex(ValueError, "总采样"):
                    read_rows([model.wire(), dict(model.wire(), grid_id="copy2")])
        self.assertIsNone(c._sculpt_ticket)

    def test_cancel_large_preview_without_creating_ticket(self):
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        self.addCleanup(w.deleteLater)
        c = w.commands
        base = Drawing(height_grids=(grid(257,257),))
        c.document.edit(base)
        dlg = open_sculpt(w)
        self.addCleanup(dlg.reject)
        seen = []
        def cancel():
            p = dlg.findChild(QProgressDialog)
            if p is not None:
                seen.append(p.value())
                p.cancel()
        QTimer.singleShot(0, cancel)
        dlg.findChild(QPushButton, "commandPreview").click()
        app.processEvents()
        self.assertTrue(seen)
        self.assertIs(c.document.drawing, base)
        self.assertIsNone(c._sculpt_ticket)
        self.assertFalse(dlg._preview_confirm.isEnabled())
        dlg.findChild(QPushButton, "commandPreview").click()
        self.assertTrue(dlg._preview_confirm.isEnabled())
        dlg._preview_confirm.click()
        self.assertEqual(c.document.drawing.height_grids[0], base.height_grids[0])
        self.assertEqual(len(c.document.drawing.sculpt_layers), 1)
