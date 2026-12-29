"""Independent, synthetic A-218 missing-source restoration cases for local execution."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import ezdxf

from engraving import sheet_restore, storage
from engraving.dimension_records import Dimension
from engraving.document import CamOperation, Document, DrawingGroup, Entity, WorkbenchError
from engraving.geometry import Line


class SheetRestoreTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "original.DXF"
        raw = ezdxf.new("R12")
        raw.layers.new("Ink", dxfattribs={"color": 3})
        space = raw.modelspace()
        space.add_line((0, 2), (7, 4))
        space.add_polyline2d([(7, -1, -.4), (9, 5, .25), (12, 9, 0)], format="xyb", close=False,
                             dxfattribs={"layer": "Ink", "color": 2})
        space.add_circle((4, 7), 1.5)
        space.add_arc((6, 11), 1.25, 330, 25)
        raw.saveas(self.path)
        self.original = storage.read_dxf(self.path, "mm", track_r12_source_ordinals=True)
        self.digest = sha256(self.path.read_bytes()).hexdigest()
        self.source_id = self.original.r12_source_index.source_id

    def lost(self, *ordinals, base=None):
        doc = Document(self.original if base is None else base)
        doc.edit(replace(doc.drawing, entities=tuple(
            e for i, e in enumerate(doc.drawing.entities, 1) if i not in ordinals)))
        return doc

    def restore(self, doc, ordinals, **changes):
        options = dict(workspace=self.root, filename=self.path.name, source_id=self.source_id,
                       source_sha256=self.digest, ordinals=ordinals)
        return sheet_restore.stage(doc.drawing, **(options | changes))

    def rejects(self, code, call):
        with self.assertRaises(WorkbenchError) as caught:
            call()
        self.assertEqual(caught.exception.code, code)

    def test_restore_two_exact_entities_without_restoring_roles_and_group(self):
        a, b, c, d = self.original.entities
        drawing = replace(self.original, groups=(DrawingGroup("g", "Group", (a.id, b.id)),),
                          contour_roles=((a.id, "ignore"), (b.id, "on_line")))
        doc = self.lost(2, 4, base=drawing)
        before, revision = doc.drawing, doc.revision
        result = self.restore(doc, [4, 2])
        self.assertIs(doc.drawing, before)                    # cancel/abandon: no edit
        self.assertEqual(doc.revision, revision)
        self.assertEqual(result.restored_ids, (d.id, b.id))  # explicit request order
        self.assertEqual([row["ordinal"] for row in result.rows], [4, 2])
        self.assertTrue(all(row["current_id"] is None and row["result_id"] == row["original_id"]
                            for row in result.rows))
        self.assertFalse(result.staged.entities[1].geometry.closed)
        self.assertEqual(result.staged.entities, (a, b, c, d))  # native bulges, layer, ACI & arc orientation
        self.assertEqual(result.staged.sources, self.original.sources)
        self.assertIs(result.staged.r12_source_index, self.original.r12_source_index)
        self.assertEqual(result.staged.contour_roles, ((a.id, "ignore"),))
        self.assertEqual(result.staged.groups[0].entity_ids, (a.id,))
        self.assertEqual(result.staged.cam_operations, ())
        result.witness.check_current(self.root)
        doc.edit(result.staged)                              # stand-in for *local* accepted ticket
        doc.undo()
        self.assertIs(doc.drawing, before)
        doc.redo()
        self.assertEqual(doc.drawing.entities, self.original.entities)
        storage.save_project(doc.drawing, self.root / "restored.cad.json")
        self.assertEqual(storage.read_project(self.root / "restored.cad.json"), doc.drawing)
        self.assertEqual(self.digest, sha256(self.path.read_bytes()).hexdigest())

    def test_missing_identity_not_truncated_or_inferred_from_shape(self):
        doc = self.lost(2)
        before = doc.drawing
        clone = replace(self.original.entities[1], id=uuid4().hex)
        doc.edit(replace(before, entities=before.entities + (clone,)))
        self.rejects("SHEET_RESTORE_BLOCKED", lambda: self.restore(doc, [2]))
        self.assertIs(doc.drawing.entities[-1], clone)

    def test_present_modified_or_one_present_in_batch_rejects_everything(self):
        doc = self.lost(2)
        live = doc.drawing.entities
        doc.edit(replace(doc.drawing, entities=(replace(live[0], geometry=Line((0, 0), (8, 9))),) + live[1:]))
        before = doc.drawing
        for request in ([1], [2, 3], [4]):
            self.rejects("SHEET_RESTORE_BLOCKED", lambda: self.restore(doc, request))
        self.assertIs(before, doc.drawing)

    def test_requires_matching_record_and_checks_bytes_before_parsing(self):
        doc = self.lost(2)
        self.rejects("R12_SOURCE_MISMATCH", lambda: self.restore(doc, [2], source_id="0" * 32))
        with patch.object(storage, "_read_native_r12_snapshot", side_effect=AssertionError("must not parse")):
            self.path.write_bytes(b"different unrelated content")
            self.rejects("R12_SOURCE_MISMATCH", lambda: self.restore(doc, [2]))
        from engraving.document import Drawing
        self.rejects("R12_SOURCE_INDEX_UNAVAILABLE", lambda: self.restore(Document(Drawing()), [1]))

    def test_changed_file_after_preview_cannot_be_confirmed_and_workspace_is_bound(self):
        doc = self.lost(2)
        old_rev = doc.revision
        result = self.restore(doc, [2])
        other = self.root / "work"
        other.mkdir()
        self.rejects("STALE_PREVIEW", lambda: result.witness.check_current(other))
        self.path.write_bytes(self.path.read_bytes() + b"\n")
        self.rejects("REFERENCE_FILE_CHANGED", lambda: result.witness.check_current(self.root))
        self.assertEqual(old_rev, doc.revision)

    def test_valid_root_recheck_succeeds_and_invalid_workspace_is_not_a_file_or_missing_path(self):
        doc = self.lost(2)
        before, revision = doc.drawing, doc.revision
        result = self.restore(doc, [2])
        self.assertIsNone(result.witness.check_current(self.root))
        self.assertEqual(result.restored_ids, (self.original.entities[1].id,))
        for invalid in (self.path, self.root / "missing-root"):
            with self.subTest(workspace=invalid.name):
                self.rejects("STALE_PREVIEW", lambda: self.restore(doc, [2], workspace=invalid))
                self.rejects("STALE_PREVIEW", lambda: result.witness.check_current(invalid))
        for error in (OSError("unavailable"), RuntimeError("invalid link")):
            with patch.object(Path, "resolve", side_effect=error):
                self.rejects("STALE_PREVIEW", lambda: result.witness.check_current(self.root))
        self.assertIs(doc.drawing, before)
        self.assertEqual(doc.revision, revision)

    def test_outside_absolute_parent_and_symlink_rejected(self):
        doc = self.lost(2)
        for path in ("../original.DXF", self.path.as_posix(), "C:/tmp/file.dxf", "a/../b.dxf"):
            self.rejects("PATH_OUTSIDE_WORKSPACE", lambda: self.restore(doc, [2], filename=path))
        link = self.root / "link.dxf"
        try:
            link.symlink_to(self.path)
        except OSError:
            self.skipTest("ordinary Windows account may not create a link")
        self.rejects("INVALID_FILE", lambda: self.restore(doc, [2], filename=link.name))

    def test_layer_protection_or_missing_original_layer_refuses_without_changing_layer(self):
        doc = self.lost(2)
        for change in ({"locked": True}, {"frozen": True}, {"off": True}, {"name": "Renamed"}):
            with self.subTest(change=change):
                other = Document(replace(doc.drawing, layers=tuple(
                    replace(l, **change) if l.name == "Ink" else l for l in doc.drawing.layers)))
                self.rejects("SHEET_RESTORE_BLOCKED", lambda: self.restore(other, [2]))

    def test_no_orphan_dimension_or_historical_machining_reactivation(self):
        doc = self.lost(2)
        original_id = self.original.entities[1].id
        dim = Dimension("test-dim", "length", (original_id,), ("POLYLINE",), (), (1.0, 2.0), 2, "")
        op = CamOperation("test-op", "r", "p", "s", (original_id,), "{}")
        for changes in ({"dimensions": (dim,)}, {"cam_operations": (op,)}):
            with self.subTest(field=list(changes)):
                other = Document(replace(doc.drawing, **changes))
                self.rejects("SHEET_RESTORE_BLOCKED", lambda: self.restore(other, [2]))

    def test_preexisting_new_entities_keep_relative_order_and_reordered_anchors_do_not_get_sorted(self):
        doc = self.lost(2, 4)
        a, c = doc.drawing.entities
        new = Entity(uuid4().hex, Line((-2, 4), (-4, 3)))
        other = Document(replace(doc.drawing, entities=(a, new, c)))
        result = self.restore(other, [2, 4])
        self.assertEqual(result.staged.entities, (a, new, self.original.entities[1], c, self.original.entities[3]))
        reordered = Document(replace(doc.drawing, entities=(c, new, a)))
        self.rejects("SHEET_RESTORE_BLOCKED", lambda: self.restore(reordered, [2]))
        self.assertEqual(reordered.drawing.entities, (c, new, a))

    def test_missing_path_text_baseline_cannot_be_silently_rebound(self):
        from engraving.editable_text import make_editable_text
        from engraving.path_text import bind_text
        doc = self.lost(1)
        line = self.original.entities[0]
        text = make_editable_text(dict(text="Q", font_family="Sample", fallback_family="Fallback",
                                      anchor_mm=[0, 0], direction="horizontal", height_mm=1,
                                      letter_spacing_mm=0, line_spacing_mm=0))
        bound = Entity("text", bind_text(text, line.id, line.geometry,
                       dict(distance_mm=1, offset_mm=0, alignment="start", reverse=False,
                            orientation="tangent")))
        doc.edit(replace(doc.drawing, entities=doc.drawing.entities + (bound,)))
        self.rejects("SHEET_RESTORE_BLOCKED", lambda: self.restore(doc, [1]))

    def test_restore_when_every_original_was_removed_original_ids_are_not_new_ids(self):
        doc = self.lost(1, 2, 3, 4)
        new = Entity(uuid4().hex, Line((-2, 4), (-4, 3)))
        doc.edit(replace(doc.drawing, entities=(new,)))
        result = self.restore(doc, [4, 1])
        self.assertEqual(result.staged.entities, (new, self.original.entities[0], self.original.entities[3]))
        self.assertEqual(result.staged.sources[0].entity_ids, (self.original.entities[0].id, self.original.entities[3].id))

    def test_even_an_unselected_tampered_ordinal_digest_rejects_and_requests_are_bounded(self):
        doc = self.lost(2)
        for invalid in ([0], [True], [1, 1], [], [5], list(range(1, 34))):
            self.rejects("INVALID_ARGUMENT", lambda: self.restore(doc, invalid))
        idx = doc.drawing.r12_source_index
        first = replace(idx.entries[0], geometry_sha256="f" * 64)
        other = Document(replace(doc.drawing, r12_source_index=replace(idx, entries=(first,) + idx.entries[1:])))
        self.rejects("R12_SOURCE_MISMATCH", lambda: self.restore(other, [2]))
