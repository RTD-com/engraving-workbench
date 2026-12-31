"""Pre-A301 characterization of the existing 2D/height-grid handoff; no 3D acceptance."""
from dataclasses import replace
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest

import ezdxf
from engraving import storage
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid


class SpatialHandoffBaselineTests(unittest.TestCase):
    def test_source_transform_is_not_reapplied_and_datum_zero_is_not_unknown(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "asymmetric.dxf"
            doc = ezdxf.new("R2010")
            doc.units = 5  # DXF centimetres
            doc.modelspace().add_line((-3.5, 1.25), (4.5, -2))
            doc.saveas(source)
            planar = storage.read_dxf(source)
            line_id = planar.entities[0].id
            source_id = planar.sources[0].id
            data = pack("<6f", -4, 2, 7, 11, -9, 13)
            raw = HeightGrid("grid-raw", "raw", 3, 2, (-3, 5), (2, .5), data)
            zero = replace(raw, id="grid-zero", z_basis=DESIGN_Z, z_datum_mm=0.0)
            drawing = replace(planar, height_grids=(raw, zero))
            source.unlink()
            for turn in range(2):
                native = root / f"pass-{turn}.cad.json"
                storage.save_project(drawing, native)
                drawing = storage.read_project(native)
                entity, = drawing.entities
                provenance, = drawing.sources
                self.assertEqual(entity.id, line_id)
                self.assertEqual(entity.geometry, planar.entities[0].geometry)
                self.assertEqual(drawing.sources, planar.sources)
                for actual, expected in zip(
                    (*entity.geometry.start, *entity.geometry.end),
                    (-35., 12.5, 45., -20.),
                    strict=True,
                ):
                    self.assertAlmostEqual(actual, expected, delta=1e-12)
                self.assertEqual(
                    (provenance.id, provenance.entity_ids, provenance.source_unit, provenance.unit_basis),
                    (source_id, (line_id,), "cm", "header"),
                )
                for actual, expected in zip(
                    provenance.to_project_mm, (10., 0., 0., 0., 10., 0.), strict=True
                ):
                    self.assertAlmostEqual(actual, expected, delta=1e-12)
                self.assertEqual(
                    [(g.id, g.z_basis, g.z_datum_mm) for g in drawing.height_grids],
                    [("grid-raw", SOURCE_Z, None), ("grid-zero", DESIGN_Z, 0.)],
                )
                for grid in drawing.height_grids:
                    self.assertEqual((grid.origin_xy_mm, grid.last_xy_mm), ((-3., 5.), (1., 5.5)))
                    rows = grid.page(2, 2)["samples"]
                    self.assertEqual(
                        [(s["row"], s["column"], s["z_mm"]) for s in rows],
                        [(0, 2, 7.), (1, 0, 11.)],
                    )
                    self.assertEqual(grid.elevations, data)
                self.assertEqual(drawing.cam_operations, ())
