"""A301 synthetic design data: source-free round trips, loss boundaries and atomic edits."""
from dataclasses import replace
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import json
import unittest

from engraving import file_exchange, storage
from engraving.document import Document, Drawing, Entity, WorkbenchError
from engraving.geometry import Circle, DesignPoint, Line
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
from engraving.spatial_design import DesignPlane, Origin, SpatialObject, add_objects, inventory, lift_xy


class SpatialDesignTests(unittest.TestCase):
    def setUp(self):
        self.base = Drawing(entities=(
            Entity("segment", Line((-35, 12.5), (45, -20))),
            Entity("marker", DesignPoint((2, 5))),
        )).with_import_source("dxf", "cm", "header", (10., 0., 0., 0., 10., 0.))
        self.plane = DesignPlane((-8, 3, 6), (1, 0, 0), (0, .6, .8))
        self.terrain = HeightGrid("terrain", "grid", 3, 2, (-2, 5), (.5, 3), pack("<6f", 4, 9, 2, -2, 5, 0))
        self.patch = SpatialObject("patch", "bilinear_patch", Origin("authored"),
                                   ((0, 0, 0), (2, 0, 0), (2, 3, 4), (0, 3, 0)))
        self.mesh = SpatialObject("mesh", "triangle_mesh", Origin("unrecorded"),
                                  ((1, 2, 3), (4, 2, 3), (1, 5, 7)), ((2, 1, 0),))

    def test_snapshot_lift_one_undo_and_redo_source_units_not_reapplied(self):
        doc = Document(self.base)
        pending = lift_xy(doc.drawing, ["marker", "segment"], self.plane)
        self.assertIs(doc.drawing, self.base)
        doc.edit(pending)
        pt, line = doc.drawing.spatial_objects
        self.assertEqual(pt.vertices, ((-6., 6., 10.),))
        self.assertEqual(line.vertices, ((-43., 10.5, 16.), (37., -9., -10.)))
        self.assertEqual(line.origin, Origin("lifted_xy", "segment", self.base.sources[0].id, self.plane))
        self.assertEqual(doc.drawing.entities, self.base.entities)
        doc.undo()
        self.assertIs(doc.drawing, self.base)
        doc.redo()
        self.assertEqual(doc.drawing.spatial_objects, (pt, line))
        self.assertFalse(doc.drawing.cam_operations)

    def test_migrate_old_then_roundtrip_with_no_source_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / "old.cad.json"
            storage.save_project(self.base, old)
            legacy = json.loads(old.read_text(encoding="utf-8"))
            self.assertEqual((legacy["schema_version"], legacy["base_schema_version"]), (24, 4))
            baseline = storage.read_project(old)
            self.assertFalse(baseline.spatial_objects)
            lifted = lift_xy(baseline, ["segment"], self.plane)
            drawing = add_objects(replace(lifted, height_grids=(
                self.terrain, replace(self.terrain, id="zero", z_basis=DESIGN_Z, z_datum_mm=0.),
            )), (self.mesh, self.patch))
            old.unlink()
            for n in range(2):
                p = root / f"reopen-{n}.cad.json"
                storage.save_project(drawing, p)
                data = json.loads(p.read_text(encoding="utf-8"))
                self.assertEqual((data["schema_version"], data["spatial_base_schema_version"], data["base_schema_version"]), (32, 24, 6))
                restored = storage.read_project(p)
                self.assertEqual(restored, drawing)
                objects = inventory(restored)
                self.assertEqual([o["kind"] for o in objects],
                                 ["line", "triangle_mesh", "bilinear_patch", "height_field", "height_field"])
                self.assertEqual([o["z_basis"] for o in objects[-2:]], [SOURCE_Z, DESIGN_Z])
                self.assertEqual([o["z_datum_mm"] for o in objects[-2:]], [None, 0.])
                self.assertEqual(restored.spatial_objects[1].faces, ((2, 1, 0),))
                self.assertEqual(restored.height_grids[0].elevations, self.terrain.elevations)
                self.assertEqual(restored.spatial_objects[0].vertices, ((-43., 10.5, 16.), (37., -9., -10.)))
                drawing = restored

    def test_height_only_with_declared_source_preserves_unknown_datum(self):
        with TemporaryDirectory() as directory:
            p = Path(directory) / "height.cad.json"
            g = replace(self.terrain, design_origin=Origin("imported", import_id="input-h"))
            drawing = Drawing(height_grids=(g,))
            storage.save_project(drawing, p)
            actual = storage.read_project(p)
            self.assertEqual(actual, drawing)
            row, = inventory(actual)
            self.assertEqual(row["source"]["import_id"], "input-h")
            self.assertIsNone(row["z_datum_mm"])

    def test_invalid_frames_records_and_colliding_ids_rejected(self):
        with self.assertRaises(ValueError):
            DesignPlane((0, 0, 0), (1, 0, 0), (1, 0, 0))
        with self.assertRaises(ValueError):
            DesignPlane((0, 0, 0), (1, 0, 0), (0, 2, 0))
        for obj, kwargs in (
            (self.patch, {"vertices": ((0, 0, 0), (2, 1, 0), (2, 0, 0), (0, 1, 0))}),
            (self.mesh, {"faces": ((0, True, 2),)}), (self.mesh, {"faces": ((0, 1, 3),)}),
            (self.mesh, {"vertices": ((0, 0, 1), (1, 1, 1), (2, 2, 1))}),
            (self.mesh, {"faces": ((0, 1, 2), (2, 1, 0))}),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                replace(obj, **kwargs)
        for bad in ("segment", "terrain"):
            with self.assertRaises(ValueError):
                add_objects(replace(self.base, height_grids=(self.terrain,)), (replace(self.mesh, id=bad),))
        with self.assertRaises(ValueError):
            lift_xy(self.base, ["marker"], None)

    def test_mixed_selection_fails_atomically_and_history_keeps_snapshot(self):
        doc = Document(replace(self.base, entities=self.base.entities + (Entity("arc", Circle((1, 1), 4)),)))
        with self.assertRaises(ValueError):
            lift_xy(doc.drawing, ("segment", "arc"), self.plane)
        self.assertFalse(doc.can_undo)
        doc.edit(lift_xy(doc.drawing, ["segment"], self.plane))
        snapshot, = doc.drawing.spatial_objects
        doc.edit(replace(doc.drawing, entities=doc.drawing.entities[1:]))
        self.assertEqual(doc.drawing.spatial_objects, (snapshot,))
        self.assertEqual(snapshot.origin.entity_id, "segment")

    def test_reader_does_not_downgrade_or_ignore_invalid_spatial_data(self):
        with TemporaryDirectory() as directory:
            p = Path(directory) / "candidate.cad.json"
            storage.save_project(add_objects(self.base, (self.mesh,)), p)
            original = p.read_text(encoding="utf-8")
            for mutate in (
                lambda d: d.update(schema_version=4),
                lambda d: d.update(spatial_base_schema_version=32),
                lambda d: d.update(spatial_frame="machine_xyz_mm"),
                lambda d: d["spatial_objects"][0].update(extra=True),
                lambda d: d["spatial_objects"][0].update(xyz_mm=[[0, 0, 1e300], [0, 0, 1e300], [1, 0, 0]]),
            ):
                d = json.loads(original)
                mutate(d)
                p.write_text(json.dumps(d), encoding="utf-8")
                with self.assertRaises(WorkbenchError) as ctx:
                    storage.read_project(p)
                self.assertEqual(ctx.exception.code, "INVALID_FILE")

    def test_whole_exchange_rejected_not_silently_flattened(self):
        drawing = add_objects(self.base, (self.patch,))
        full = file_exchange.r12_review(drawing, drawing, scoped=False)
        self.assertFalse(full["representable"])
        self.assertIn("SPATIAL_DESIGN", [b["code"] for b in full["blockers"]])
        review = file_exchange.r12_review(drawing, self.base, scoped=True)
        self.assertTrue(review["representable"])
        self.assertIn("spatial_objects", [r["code"] for r in review["losses"]])
        with TemporaryDirectory() as directory:
            p = Path(directory) / "not-planar.dxf"
            with self.assertRaises(WorkbenchError) as ctx:
                storage.export_dxf(drawing, p)
            self.assertEqual(ctx.exception.code, "UNSUPPORTED_GEOMETRY")
            self.assertFalse(p.exists())
