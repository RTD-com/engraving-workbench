import tempfile
import unittest
from pathlib import Path

import ezdxf

from engraving import storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Arc, Circle, Line, Polyline, Vertex


class TraceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.commands = Commands()

    def test_trace_commit_creates_both_layers_in_one_undo(self):
        existing = self.commands.create_line((0, 0), (1, 0), **self.commands.guard())
        before = self.commands.document.drawing
        items = [
            ("body", Line((1, 2), (8, 2))),
            ("body", Circle((4, 5), 2)),
            ("body", Arc((4, 5), 3, 10, 140)),
            ("annotation", Line((3, 10), (5, 12))),
        ]
        result = self.commands.commit_image_trace(items, **self.commands.guard())
        self.assertEqual(result["document_id"], existing["document_id"])
        self.assertEqual(result["revision"], existing["revision"] + 1)
        self.assertEqual(set(result["layer_names"]), {"body", "annotation"})
        added = self.commands.document.drawing.entities[1:]
        self.assertEqual([entity.id for entity in added], result["entity_ids"])
        self.assertEqual(self.commands.document.selection, tuple(result["entity_ids"]))
        self.assertEqual([(entity.layer, entity.geometry) for entity in added],
                         [(result["layer_names"][role], geometry) for role, geometry in items])
        published = self.commands.document.drawing
        self.assertEqual({layer.name for layer in published.layers},
                         {"0", *result["layer_names"].values()})

        self.commands.undo(**self.commands.guard())
        self.assertEqual(self.commands.document.drawing, before)
        self.commands.redo(**self.commands.guard())
        self.assertEqual(self.commands.document.drawing, published)

    def test_trace_batches_have_distinct_case_insensitive_layer_names(self):
        self.commands.create_layer("trace_001_note", **self.commands.guard())
        one_item = [("body", Circle((0, 0), 1))]
        first = self.commands.commit_image_trace(one_item, **self.commands.guard())
        second = self.commands.commit_image_trace(one_item + [("annotation", Line((0, 5), (3, 5)))],
                                                  **self.commands.guard())
        self.assertEqual(set(first["layer_names"]), {"body"})
        self.assertEqual(set(second["layer_names"]), {"body", "annotation"})
        names = [layer.name for layer in self.commands.document.drawing.layers]
        self.assertEqual(len(names), 5)
        self.assertEqual(len(set(map(str.casefold, names))), len(names))
        self.assertTrue(all(name.isascii() for name in names))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "batches.cad.json"
            self.commands.save_project_as(path, **self.commands.guard())
            self.commands.open_project(path, **self.commands.guard())
        self.assertEqual([layer.name for layer in self.commands.document.drawing.layers], names)
        self.assertEqual([entity.id for entity in self.commands.document.drawing.entities],
                         first["entity_ids"] + second["entity_ids"])

    def test_trace_rejects_invalid_item_before_publishing_anything(self):
        good = Line((0, 0), (1, 0))
        self.commands.create_line((0, 0), (1, 1), **self.commands.guard())
        before = self.commands.document.drawing
        before_selection = self.commands.document.selection
        guard = self.commands.guard()
        malformed_batches = [
            [],
            [("body", good), ("pending", good)],
            [("body", good), ("annotation", Circle((0, 0), -2))],
            [("body", good), ("annotation", Arc((0, 0), 2, float("nan"), 50))],
            [("body", good), ("annotation", Polyline((Vertex(0, 0), Vertex(1, 1, float("inf")))))],
            [("body", good), ("annotation", Polyline((Vertex(0, 0),), True))],
            [("body", good), ("annotation", Line((4, 5), (4, 5)))],
            [("body", good), ("annotation", "line")],
            [("body", good), ("annotation",)],
            [{"body": None, good: None}],
            [("body", Line((-1e308, 0), (-1e308, 1))), ("annotation", Line((1e308, 0), (1e308, 1)))],
        ]
        for batch in malformed_batches:
            with self.subTest(batch=batch):
                with self.assertRaises(WorkbenchError) as failure:
                    self.commands.commit_image_trace(batch, **guard)
                self.assertEqual(failure.exception.code, "INVALID_ARGUMENT")
                self.assertEqual(self.commands.guard(), guard)
                self.assertEqual(self.commands.document.drawing, before)
                self.assertEqual(self.commands.document.selection, before_selection)

    def test_trace_rejects_stale_document_identity_or_revision(self):
        original = self.commands.guard()
        self.commands.create_layer("existing", **original)
        current = self.commands.guard()
        for guard in (original, {**current, "document_id": "other-document"}):
            with self.subTest(guard=guard):
                with self.assertRaises(WorkbenchError) as failure:
                    self.commands.commit_image_trace([("body", Line((0, 0), (3, 4)))], **guard)
                self.assertEqual(failure.exception.code, "STALE_DOCUMENT")
                self.assertEqual(self.commands.guard(), current)
                self.assertEqual(self.commands.get_document()["entity_count"], 0)

    def test_layer_export_writes_only_requested_modelspace_entities(self):
        self.commands.create_layer("Body", 2, **self.commands.guard())
        self.commands.create_layer("Notes", 3, **self.commands.guard())
        self.commands.create_layer("Unrelated", 4, **self.commands.guard())
        outline = [(3, 5), (23, 5), (23, 15), (3, 15, -0.5)]
        self.commands.create_polyline(outline, True, layer="Body", **self.commands.guard())
        self.commands.create_circle((10, 8), 2, layer="Body", **self.commands.guard())
        self.commands.create_arc((10, 5), (13, 8), (10, 11), layer="Body", **self.commands.guard())
        self.commands.create_line((3, 5), (3, 20), layer="Notes", **self.commands.guard())
        self.commands.create_line((40, 40), (50, 50), layer="Unrelated", **self.commands.guard())
        self.commands.update_layer("Notes", off=True, frozen=True, locked=True, **self.commands.guard())
        guard = self.commands.guard()

        with tempfile.TemporaryDirectory() as directory:
            body = Path(directory) / "body.dxf"
            dual = Path(directory) / "dual.dxf"
            full = Path(directory) / "full.dxf"
            body_result = self.commands.export_dxf(body, layer_names=["bOdY", "BODY"], **guard)
            dual_result = self.commands.export_dxf(dual, layer_names=["Notes", "BODY"], **guard)
            full_result = self.commands.export_dxf(full, **guard)
            self.assertEqual([file["entity_count"] for file in (body_result, dual_result, full_result)], [3, 4, 5])
            self.assertEqual(body_result["revision"], guard["expected_revision"])
            self.assertEqual(body_result["bytes"], body.stat().st_size)
            body_file, dual_file, full_file = (ezdxf.readfile(path) for path in (body, dual, full))
            self.assertEqual(body_file.dxfversion, "AC1009")
            self.assertEqual(body_file.header["$DWGCODEPAGE"], "ANSI_936")
            self.assertNotIn(b"\n", body.read_bytes().replace(b"\r\n", b""))
            self.assertEqual([(entity.dxf.layer, entity.dxftype()) for entity in body_file.modelspace()],
                             [("Body", "POLYLINE"), ("Body", "CIRCLE"), ("Body", "ARC")])
            self.assertEqual([entity.dxf.layer for entity in dual_file.modelspace()],
                             ["Body", "Body", "Body", "Notes"])
            self.assertEqual([entity.dxf.layer for entity in full_file.modelspace()],
                             ["Body", "Body", "Body", "Notes", "Unrelated"])
            self.assertIn("0", body_file.layers)
            self.assertNotIn("Notes", body_file.layers)
            self.assertNotIn("Unrelated", dual_file.layers)
            note_layer = dual_file.layers.get("Notes")
            self.assertTrue(note_layer.is_off())
            self.assertTrue(note_layer.is_frozen())
            self.assertTrue(note_layer.is_locked())
            self.assertEqual(note_layer.color, 3)
            geometry = [entity.geometry for entity in storage.read_dxf(body, "mm").entities]
            self.assertEqual(geometry, [Polyline((Vertex(3, 5), Vertex(23, 5),
                                                  Vertex(23, 15), Vertex(3, 15, -0.5)), True),
                                        Circle((10, 8), 2), Arc((10, 8), 3, 270, 450)])
        self.assertEqual(self.commands.guard(), guard)

    def test_layer_export_rejects_empty_unknown_or_malformed_scope(self):
        self.commands.create_line((0, 0), (1, 1), **self.commands.guard())
        self.commands.create_layer("Empty", **self.commands.guard())
        guard = self.commands.guard()
        scopes = [
            ([], "INVALID_ARGUMENT"),
            (["0", "missing"], "UNKNOWN_LAYER"),
            (["Empty"], "INVALID_ARGUMENT"),
            ("0", "INVALID_ARGUMENT"),
            ([0], "INVALID_ARGUMENT"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.dxf"
            for names, error in scopes:
                with self.subTest(names=names):
                    with self.assertRaises(WorkbenchError) as failure:
                        self.commands.export_dxf(path, layer_names=names, **guard)
                    self.assertEqual(failure.exception.code, error)
                    self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(self.commands.guard(), guard)

    def test_layer_export_preserves_target_and_path_and_revision_guards(self):
        stale = self.commands.guard()
        self.commands.create_line((0, 0), (1, 1), **stale)
        guard = self.commands.guard()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.commands.export_dxf(root / "existing.dxf", **guard)
            existing = (root / "existing.dxf").read_bytes()
            failures = [
                ("existing.dxf", guard, "OUTPUT_EXISTS"),
                ("stale.dxf", stale, "STALE_DOCUMENT"),
                ("../outside.dxf", guard, "PATH_OUTSIDE_WORKSPACE"),
                ("missing-directory/failed.dxf", guard, "IO_ERROR"),
            ]
            for path, version, error in failures:
                with self.subTest(path=path):
                    with self.assertRaises(WorkbenchError) as failure:
                        self.commands.call_local("export_dxf", {"path": path, "layer_names": ["0"], **version}, root)
                    self.assertEqual(failure.exception.code, error)
                    self.assertEqual(list(root.iterdir()), [root / "existing.dxf"])
                    self.assertEqual((root / "existing.dxf").read_bytes(), existing)


if __name__ == "__main__":
    unittest.main()
