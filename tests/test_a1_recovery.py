"""A116 public synthetic crash/checkpoint tests, intended for local execution."""

from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QFileDialog

from engraving import storage
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.handoff_context import context_arguments
from engraving.recovery import RecoveryStore, _stamp
import test_project_metadata as legacy
import test_s21_project_r12_trace_plan as r12_plan


def shape(c, offset=0):
    return c.create_line((1 + offset, -5), (8 + offset, 3), **c.guard())["entity_id"]


def state(c):
    doc = c.document
    return (doc, doc.drawing, doc.revision, doc.project_path, doc.source_path, doc.dirty,
            doc.selection, doc.selection_epoch, tuple(doc._history), doc._saved, doc.history_status,
            c._edit_transaction_ticket, c._edit_transaction_generation)


def refuse(test, code, call):
    with test.assertRaises(WorkbenchError) as err:
        call()
    test.assertEqual(err.exception.code, code, str(err.exception))


class RecoveryStoreTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.workspace = root / "job"
        self.workspace.mkdir()
        self.base = root / "local-recovery"
        self.store = RecoveryStore(self.workspace, self.base)
        self.c = Commands()

    def manifest(self, row):
        return self.store.directory / row.manifest_name

    def payload(self, row):
        return self.store.directory / row.payload_name

    def test_committed_drawing_only_vanishing_preview_and_two_generations(self):
        c = self.c
        self.assertEqual(self.store.scan().entries, ())
        self.assertFalse(self.base.exists())
        self.assertIsNone(self.store.checkpoint(c))
        a = shape(c)
        c.select_entities([a])
        steps = [{"operation": "move_entities", "entity_ids": [a], "delta_mm": [2., 0.]}]
        ctx = context_arguments(c.read_handoff_context(self.workspace))
        intent = c.validate_edit_intent(steps, "mm", **ctx, workspace=self.workspace)
        trial = c.call_local("preview_edit_transaction", {"steps": intent["steps"], **c.guard(),
                            "handoff": {"expected_workspace_key": ctx["expected_workspace_key"],
                                        "expected_selection_epoch": ctx["expected_selection_epoch"],
                                        "units": "mm", "intent_hash": intent["intent_hash"]}}, self.workspace)
        self.assertTrue(trial["local_confirmation_required"])
        before = state(c)
        first = self.store.checkpoint(c)
        self.assertEqual(state(c), before)  # No saved marker, history or preview change.
        self.assertEqual(self.store.read(first), before[1])
        contents = self.manifest(first).read_text()
        self.assertNotIn(trial["preview_id"], contents)
        self.assertNotIn(trial["plan_hash"], contents)
        self.assertFalse(list(self.workspace.iterdir()))
        c._cancel_managed_edit_handoff(self.workspace)  # No listener required; no replay on restart.
        shape(c, 13)
        before = state(c)
        second = self.store.checkpoint(c)
        self.assertEqual(state(c), before)
        self.assertNotEqual(second.snapshot_id, first.snapshot_id)
        self.assertEqual(self.store.scan().entries, (second,))
        self.assertFalse(self.payload(first).exists())
        refuse(self, "RECOVERY_CHANGED", lambda: self.store.read(first))
        self.assertEqual(self.store.read(second), before[1])

    def test_write_full_and_manifest_failure_keep_original_and_previous_checkpoint(self):
        c = self.c
        shape(c)
        original = self.workspace / "work.cad.json"
        c.save_project_as(original, **c.guard())
        data = original.read_bytes()
        shape(c, 9)
        first = self.store.checkpoint(c)
        manifest, payload = self.manifest(first).read_bytes(), self.payload(first).read_bytes()
        shape(c, 18)
        before = state(c)
        with patch("engraving.storage.os.fsync", side_effect=OSError(28, "synthetic disk full")):
            refuse(self, "IO_ERROR", lambda: self.store.checkpoint(c))
        self.assertEqual(state(c), before)
        self.assertEqual(self.manifest(first).read_bytes(), manifest)
        self.assertEqual(self.payload(first).read_bytes(), payload)
        atomic = storage._atomic_write

        def fail_manifest(path, *a, **kw):
            if path.name.endswith(".recovery.json"):
                raise WorkbenchError("IO_ERROR", "synthetic completion write failure")
            return atomic(path, *a, **kw)

        with patch("engraving.storage._atomic_write", side_effect=fail_manifest):
            refuse(self, "IO_ERROR", lambda: self.store.checkpoint(c))
        report = self.store.scan()
        self.assertEqual(report.entries, (first,))
        self.assertGreaterEqual(report.incomplete_count, 1)
        self.assertEqual(self.store.read(first), storage.read_project(self.payload(first)))
        self.assertEqual(state(c), before)
        self.assertEqual(original.read_bytes(), data)
        self.assertEqual(len(storage.read_project(original).entities), 1)

    def test_replace_occupied_and_safe_link_checks_keep_previous(self):
        shape(self.c)
        old = self.store.checkpoint(self.c)
        shape(self.c, 12)
        before = self.manifest(old).read_bytes()
        with patch("engraving.storage.os.replace", side_effect=PermissionError("synthetic file occupied")):
            refuse(self, "IO_ERROR", lambda: self.store.checkpoint(self.c))
        self.assertEqual(self.manifest(old).read_bytes(), before)
        self.assertEqual(self.store.scan().entries, (old,))
        self.assertEqual(len(self.store.read(old).entities), 1)
        link = self.workspace / "destination.cad.json"
        try:
            link.symlink_to(self.workspace / "absent.cad.json")
        except OSError:
            return  # Windows symlink privilege may be unavailable; occupation is still tested.
        refuse(self, "OUTPUT_EXISTS", lambda: self.store.save_copy(old, link, confirm_current=lambda: None))
        self.assertTrue(link.is_symlink())
        self.assertFalse(link.exists())

    def test_first_failed_generation_has_no_complete_manifest(self):
        shape(self.c)
        with patch("engraving.storage.os.fsync", side_effect=OSError("synthetic first failure")):
            refuse(self, "IO_ERROR", lambda: self.store.checkpoint(self.c))
        self.assertEqual(self.store.scan().entries, ())
        self.assertTrue(self.c.document.dirty)

    def test_stale_in_final_manifest_publish_keeps_previous_after_edit_undo(self):
        c = self.c
        shape(c)
        first = self.store.checkpoint(c)
        shape(c, 10)
        before = state(c)
        atomic = storage._atomic_write

        def reenter(path, *a, **kw):
            if path.name.endswith(".recovery.json"):
                actual = kw["verify"]

                def verify(temporary):
                    shape(c, 30)
                    c.undo(**c.guard())
                    actual(temporary)

                kw["verify"] = verify
            return atomic(path, *a, **kw)

        with patch("engraving.storage._atomic_write", side_effect=reenter):
            refuse(self, "RECOVERY_CHANGED", lambda: self.store.checkpoint(c))
        self.assertIs(c.document.drawing, before[1])
        self.assertGreater(c.document.revision, before[2])
        self.assertTrue(c.document.can_redo)
        self.assertEqual(self.store.scan().entries, (first,))
        self.assertEqual(len(self.store.read(first).entities), 1)

    def test_copy_explicit_new_path_and_origin_conflict_including_deleted_original(self):
        c = self.c
        shape(c)
        original = self.workspace / "origin.cad.json"
        c.save_project_as(original, **c.guard())
        source = original.read_bytes()
        shape(c, 10)
        row = self.store.checkpoint(c)
        self.assertEqual(row.original_state, "known")
        self.assertIn("一致", self.store.conflict(row))
        before = state(c)
        refuse(self, "RECOVERY_ORIGINAL", lambda: self.store.save_copy(row, original, confirm_current=lambda: None))
        target = self.workspace / "different.cad.json"
        target.write_bytes(b"other")
        refuse(self, "OUTPUT_EXISTS", lambda: self.store.save_copy(row, target, confirm_current=lambda: None))
        self.assertEqual(target.read_bytes(), b"other")
        refuse(self, "RECOVERY_ORIGINAL", lambda: self.store.save_copy(
            row, self.store.directory / "outside-copy.cad.json", confirm_current=lambda: None))
        mode = stat.S_IMODE(original.stat().st_mode)
        original.chmod(stat.S_IREAD)
        try:
            refuse(self, "READ_ONLY_PROJECT", lambda: c.save_current_project())
            self.assertEqual(original.read_bytes(), source)
        finally:
            original.chmod(mode)
        # Another process's valid different contents: never replace it when recovering.
        other = Commands()
        shape(other, 77)
        storage.save_project(other.document.drawing, original, overwrite=True)
        changed = original.read_bytes()
        self.assertIn("已变化", self.store.conflict(row))
        new = self.workspace / "fresh-copy.cad.json"
        refuse(self, "IO_ERROR", lambda: self._fail_copy_publish(row, new))
        self.assertFalse(new.exists())
        self.assertEqual(self.store.save_copy(row, new, confirm_current=lambda: None), new)
        self.assertEqual(storage.read_project(new), before[1])
        self.assertEqual(original.read_bytes(), changed)
        self.assertEqual(state(c), before)
        original.unlink()
        self.assertIn("不存在", self.store.conflict(row))
        refuse(self, "RECOVERY_ORIGINAL", lambda: self.store.save_copy(row, original, confirm_current=lambda: None))
        self.assertFalse(original.exists())

    def _fail_copy_publish(self, row, target):
        with patch("engraving.storage.os.fsync", side_effect=OSError("synthetic occupied write")):
            self.store.save_copy(row, target, confirm_current=lambda: None)

    def test_windows_cross_stat_creation_vs_change_time_is_not_a_false_conflict(self):
        shared = dict(st_dev=7, st_ino=31, st_mode=stat.S_IFREG, st_size=99, st_mtime_ns=23, st_birthtime_ns=17)
        path_stat = SimpleNamespace(**shared, st_ctime_ns=17)
        handle_stat = SimpleNamespace(**shared, st_ctime_ns=29)
        with patch("engraving.recovery.os.name", "nt"):
            self.assertEqual(_stamp(path_stat, across_interfaces=True), _stamp(handle_stat, across_interfaces=True))
            self.assertNotEqual(_stamp(path_stat), _stamp(handle_stat))
            changed_handle = SimpleNamespace(**(shared | {"st_size": 100}), st_ctime_ns=29)
            self.assertNotEqual(_stamp(path_stat, across_interfaces=True),
                                _stamp(changed_handle, across_interfaces=True))

    def test_corrupted_payload_manifest_and_record_path_are_not_accepted(self):
        shape(self.c)
        row = self.store.checkpoint(self.c)
        before = state(self.c)
        data = self.payload(row).read_bytes()
        self.payload(row).write_bytes(data[:-1] + b" ")
        self.assertNotEqual(sha256(data[:-1] + b" ").hexdigest(), row.payload_sha256)
        refuse(self, "RECOVERY_CHANGED", lambda: self.store.read(row))
        self.payload(row).write_bytes(data)
        forged = replace(row, document_id="../outside")
        refuse(self, "RECOVERY_CHANGED", lambda: self.store.read(forged))
        m = self.manifest(row)
        entry = json.loads(m.read_bytes())
        entry["original_relative"] = "../../external.cad.json"
        m.write_text(json.dumps(entry), encoding="utf-8")
        report = self.store.scan()
        self.assertEqual(report.entries, ())
        self.assertEqual(report.invalid_count, 1)
        refuse(self, "RECOVERY_CHANGED", lambda: self.store.read(row))
        self.assertEqual(state(self.c), before)

    def test_old_records_not_retired_by_new_run_or_wrong_workspace(self):
        shape(self.c)
        first = self.store.checkpoint(self.c)
        other_workspace = self.workspace.parent / "other"
        other_workspace.mkdir()
        other = RecoveryStore(other_workspace, self.base)
        self.assertEqual(other.scan().entries, ())
        refuse(self, "RECOVERY_CHANGED", lambda: other.read(first))
        reopened = RecoveryStore(self.workspace, self.base)
        self.assertFalse(reopened.retire_owned(first.document_id))
        new = Commands()
        shape(new, 42)
        second = reopened.checkpoint(new)
        self.assertEqual(set(reopened.scan().entries), {first, second})
        self.assertTrue(reopened.retire_owned(second.document_id))
        self.assertEqual(reopened.scan().entries, (first,))
        refuse(self, "RECOVERY_UNSAFE_PATH",
               lambda: RecoveryStore(self.workspace, self.workspace / ".local"))

    def test_legacy_v1_v4_and_v23_source_plan_full_readback(self):
        for version, raw in ((1, legacy.legacy(1)), (4, legacy.metadata())):
            with self.subTest(version=version):
                source = self.workspace / f"v{version}.cad.json"
                legacy.write(source, raw)
                bytes_before = source.read_bytes()
                c = Commands()
                c.open_project(source, **c.guard())
                shape(c, version * 20)
                row = self.store.checkpoint(c)
                self.assertEqual(self.store.read(row), c.document.drawing)
                self.store.save_copy(row, self.workspace / f"v{version}-copy.cad.json", confirm_current=lambda: None)
                self.assertEqual(source.read_bytes(), bytes_before)
        # Reuse only the existing public synthetic S21 fixture builder.
        harness = r12_plan.ProjectR12TraceTests()
        self.addCleanup(harness.doCleanups)
        helper = harness.example()
        harness.accepted(helper)
        r12_store = RecoveryStore(helper.root.resolve(), self.base)
        row = r12_store.checkpoint(helper.c)
        self.assertEqual(json.loads((r12_store.directory / row.payload_name).read_bytes())["schema_version"], 23)
        self.assertEqual(r12_store.read(row), helper.c.document.drawing)

    def test_completed_checkpoint_survives_abrupt_synthetic_child_exit(self):
        code = """
import os, sys
from pathlib import Path
from engraving.commands import Commands
from engraving.recovery import RecoveryStore
workspace, root = map(Path, sys.argv[1:])
c = Commands()
c.create_circle([12, -4], 3, **c.guard())
RecoveryStore(workspace, root).checkpoint(c)
os._exit(47)
"""
        job = subprocess.run([sys.executable, "-c", code, str(self.workspace), str(self.base)],
                             capture_output=True, timeout=30)
        self.assertEqual(job.returncode, 47, job.stderr.decode(errors="replace"))
        new_run = RecoveryStore(self.workspace, self.base)
        row, = new_run.scan().entries
        drawing = new_run.read(row)
        self.assertEqual(drawing.entities[0].geometry.center, (12., -4.))
        self.assertEqual(drawing.entities[0].geometry.radius, 3.)
        self.assertFalse(self.c.document.dirty)
        self.assertEqual(self.c.document.drawing.entities, ())
        self.assertFalse(new_run.retire_owned(row.document_id))

    def test_temporary_cleanup_failure_does_not_mask_success_or_original_error(self):
        c = self.c
        shape(c)
        original = self.workspace / "ordinary.cad.json"
        real = Path.unlink

        def no_temp_cleanup(path, *a, **kw):
            if path.name.startswith(".engraving-"):
                raise OSError("synthetic cleanup failure")
            return real(path, *a, **kw)

        with patch.object(Path, "unlink", no_temp_cleanup):
            c.save_project_as(original, **c.guard())
            self.assertEqual(storage.read_project(original), c.document.drawing)
            self.assertFalse(c.document.dirty)
            data = original.read_bytes()
            shape(c, 8)
            with patch("engraving.storage.os.fsync", side_effect=OSError("synthetic write failure")):
                refuse(self, "IO_ERROR", c.save_current_project)
            self.assertEqual(original.read_bytes(), data)
            self.assertTrue(c.document.dirty)


class RecoveryDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.base = root / "appdata" / "recovery"
        self.w = WorkbenchWindow(self.workspace)
        self.w.show()
        self.app.processEvents()
        self.c = self.w.commands
        self.addCleanup(self.dispose)

    def dispose(self):
        if self.w._recovery is not None:
            self.w._recovery.stop()
        self.w.hide()
        self.w.deleteLater()
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def enable(self):
        self.w.enable_recovery(self.base)
        return self.w._recovery

    def test_startup_preview_save_as_ignore_do_not_replace_active_document(self):
        previous = Commands()
        expected_id = shape(previous, 33)
        old_store = RecoveryStore(self.workspace, self.base)
        saved = old_store.checkpoint(previous)
        # Explicit startup input and its current state remain untouched.
        input_path = self.workspace / "input.cad.json"
        independent = Commands()
        shape(independent, -22)
        independent.save_project_as(input_path, **independent.guard())
        self.c.open_project(input_path, **self.c.guard())
        before = state(self.c)
        controller = self.enable()
        controller.startup_offer()
        self.app.processEvents()
        dialog = controller.dialog
        self.assertTrue(dialog.isVisible())
        self.assertIsNone(dialog.reviewed)
        self.assertFalse(dialog.copy.isEnabled())
        dialog.rows.setCurrentRow(0)
        dialog.preview.click()
        self.assertEqual(dialog.reviewed, saved)
        self.assertIn(expected_id, dialog.canvas.items_by_id)
        self.assertEqual(state(self.c), before)
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            dialog.copy.click()
        self.assertTrue(dialog.copy.isEnabled())
        new = self.workspace / "restored-copy.cad.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(new), "")):
            dialog.copy.click()
        self.assertEqual(storage.read_project(new), previous.document.drawing)
        self.assertEqual(state(self.c), before)
        dialog.close()
        self.app.processEvents()
        self.assertEqual(controller.store.scan().entries, (saved,))
        self.assertEqual(storage.read_project(input_path), independent.document.drawing)
        action = next(a for a in self.w.actions() if a.property("catalogEntryId") == "file.recovery_review")
        action.trigger()
        self.assertTrue(dialog.isVisible())
        self.assertNotIn("recovery_review", PUBLIC_TOOLS)
        self.assertEqual(state(self.c), before)

    def test_periodic_actual_drawing_only_save_and_failed_save_retirement(self):
        controller = self.enable()
        a = shape(self.c)
        controller.tick()
        first, = controller.store.scan().entries
        self.c.select_entities([a])
        with patch.object(controller.store, "checkpoint", wraps=controller.store.checkpoint) as call:
            controller.tick()
            call.assert_not_called()
        self.assertEqual(controller.store.scan().entries, (first,))
        original = self.workspace / "work.cad.json"
        with patch("engraving.storage.os.fsync", side_effect=OSError("synthetic write denied")):
            refuse(self, "IO_ERROR", lambda: self.c.save_project_as(original, **self.c.guard()))
        self.assertEqual(controller.store.scan().entries, (first,))
        self.c.save_project_as(original, **self.c.guard())
        self.assertEqual(controller.store.scan().entries, ())
        self.assertFalse(self.c.document.dirty)
        shape(self.c, 12)
        controller.tick()
        second, = controller.store.scan().entries
        with patch.object(self.w, "_replacement_choice", return_value="cancel"):
            self.w.new_project()
        self.assertEqual(controller.store.scan().entries, (second,))
        with patch.object(self.w, "_replacement_choice", return_value="discard"):
            self.w.new_project()
        self.assertEqual(controller.store.scan().entries, ())
        self.assertFalse(self.c.document.dirty)

    def test_old_recovery_chooser_interleaving_never_saves_new_active_document(self):
        earlier = Commands()
        shape(earlier)
        RecoveryStore(self.workspace, self.base).checkpoint(earlier)
        controller = self.enable()
        controller.open_review()
        self.app.processEvents()
        dialog = controller.dialog
        dialog.rows.setCurrentRow(0)
        dialog.preview.click()
        target = self.workspace / "stale.cad.json"

        def during_chooser(*a, **kw):
            shape(self.c, 55)
            return str(target), ""

        with patch.object(QFileDialog, "getSaveFileName", side_effect=during_chooser):
            dialog.copy.click()
        self.assertFalse(target.exists())
        self.assertTrue(self.c.document.dirty)
        self.assertEqual(len(self.c.document.drawing.entities), 1)
        self.assertEqual(len(controller.store.scan().entries), 1)
