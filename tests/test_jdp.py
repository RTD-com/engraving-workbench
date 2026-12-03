import math
from pathlib import Path
from struct import pack_into
from tempfile import TemporaryDirectory
import unittest

from fixture_support import NATIVE_BAMBOO_JDP, NATIVE_JDP_EVIDENCE, WORKSPACE, require_local_fixtures
from engraving.document import WorkbenchError
from engraving.geometry import Circle, Polyline, combined_bounds


SAMPLE = NATIVE_BAMBOO_JDP
CAPTURES = NATIVE_JDP_EVIDENCE


class JdpTests(unittest.TestCase):
    def test_native_bamboo_return_with_unnamed_empty_slot_does_not_shadow_named_layer(self):
        from engraving.jdp import read_jdp

        returned = WORKSPACE / "work" / "jdpaint-5.21-core2d" / "evidence" / "bamboo-jdpaint.jdp"
        require_local_fixtures(self, returned)
        drawing = read_jdp(returned)
        self.assertEqual(len(drawing.entities), 719)
        self.assertEqual(sum(layer.name == "图层4" for layer in drawing.layers), 1)
        self.assertAlmostEqual(combined_bounds(e.geometry for e in drawing.entities).width, 279.436271, places=4)

    def test_native_controlled_blank_and_mixed_projects(self):
        from engraving.jdp import read_jdp

        blank, mixed = CAPTURES / "blank.jdp", CAPTURES / "mixed-native.jdp"
        require_local_fixtures(self, blank, mixed)
        self.assertFalse(read_jdp(blank).entities)
        drawing = read_jdp(mixed)
        self.assertEqual(len(drawing.entities), 5)
        self.assertEqual({(layer.name, layer.color) for layer in drawing.layers if layer.name in {"CUT", "MARK"}},
                         {("CUT", 3), ("MARK", 5)})
        self.assertEqual([(entity.layer, entity.color) for entity in drawing.entities],
                         [("CUT", 256), ("CUT", 256), ("CUT", 6), ("MARK", 2), ("MARK", 4)])
        self.assertEqual(drawing.entities[0].geometry, Circle((64.0, 8.0), 5.25))
        self.assertTrue(drawing.entities[1].geometry.closed)
        vertices = drawing.entities[2].geometry.vertices
        self.assertAlmostEqual(vertices[0].bulge, 0.5, places=6)
        self.assertAlmostEqual(vertices[1].bulge, -0.375, places=6)
        self.assertEqual(drawing.entities[3].geometry.vertices[0].xy, (-16.0, 3.0))

    def test_original_bamboo_uses_all_layers_and_planar_objects(self):
        from engraving.jdp import read_jdp

        require_local_fixtures(self, SAMPLE)
        drawing = read_jdp(SAMPLE)
        self.assertEqual(len(drawing.entities), 719)
        self.assertEqual(sum(isinstance(entity.geometry, Circle) for entity in drawing.entities), 2)
        self.assertEqual(sum(isinstance(entity.geometry, Polyline) and entity.geometry.closed
                             for entity in drawing.entities), 22)
        self.assertEqual({entity.layer for entity in drawing.entities}, {"0"})
        self.assertIn("主绘图层", {layer.name for layer in drawing.layers})
        bounds = combined_bounds(entity.geometry for entity in drawing.entities)
        self.assertAlmostEqual(bounds.width, 279.436271, delta=0.01)
        self.assertAlmostEqual(bounds.height, 225, delta=0.01)
        self.assertAlmostEqual(drawing.entities[167].geometry.radius, 0.536991, places=6)

    def test_composite_preserves_direction_and_closed_rectangle(self):
        from engraving.jdp import read_jdp

        require_local_fixtures(self, SAMPLE)
        drawing = read_jdp(SAMPLE, source_unit="mm")
        closed = drawing.entities[0].geometry
        self.assertTrue(closed.closed)
        self.assertEqual(len(closed.vertices), 6)
        self.assertAlmostEqual(closed.vertices[1].x, -57.355492, places=5)
        self.assertAlmostEqual(closed.vertices[4].y, 107.411858, places=5)

        chain = drawing.entities[2].geometry
        self.assertFalse(chain.closed)
        self.assertEqual(len(chain.vertices), 17)
        self.assertAlmostEqual(chain.vertices[0].bulge, -0.060684, places=6)
        self.assertAlmostEqual(chain.vertices[4].bulge, 0.005527, places=6)
        self.assertLess(math.dist(chain.vertices[-1].xy, (24.431011, -45.206619)), 0.0001)

    def test_bad_signature_version_and_truncation_raise_workbench_error(self):
        from engraving.jdp import read_jdp

        # A minimal header suffices for the signature, version and short-file checks.
        if SAMPLE.is_file():
            data = SAMPLE.read_bytes()
        else:
            header = bytearray(0x118)
            header[:8] = b"JDPAINT\0"
            pack_into("<I", header, 0x14, 0x5021)
            data = bytes(header)
        old = bytearray(data)
        pack_into("<I", old, 0x14, 0x5020)
        cases = (
            (b"incorrect" + data[9:], "INVALID_FILE"),
            (old, "UNSUPPORTED_JDP_VERSION"),
            (data[:-10], "INVALID_FILE"),
        )
        with TemporaryDirectory() as folder:
            broken = Path(folder) / "bad.jdp"
            for payload, code in cases:
                with self.subTest(code=code):
                    broken.write_bytes(payload)
                    with self.assertRaises(WorkbenchError) as raised:
                        read_jdp(broken)
                    self.assertEqual(raised.exception.code, code)

    def test_unsupported_record_reports_its_file_position(self):
        from engraving.jdp import read_jdp

        require_local_fixtures(self, SAMPLE)
        data = bytearray(SAMPLE.read_bytes())
        pack_into("<I", data, 0x180C, 99)
        with TemporaryDirectory() as folder:
            unsupported = Path(folder) / "type.jdp"
            unsupported.write_bytes(data)
            with self.assertRaisesRegex(WorkbenchError, "0x180C") as raised:
                read_jdp(unsupported)
            self.assertEqual(raised.exception.code, "UNSUPPORTED_GEOMETRY")

    def test_serialized_layer_flags_keep_objects_hidden_and_locked(self):
        from engraving.jdp import read_jdp

        require_local_fixtures(self, SAMPLE)
        data = bytearray(SAMPLE.read_bytes())
        # CEntity::Serialize stores its flag word before the layer suffix.
        pack_into("<I", data, 0x17C8 + 6, 0x10)
        with TemporaryDirectory() as folder:
            project = Path(folder) / "layer-flags.jdp"
            project.write_bytes(data)
            drawing = read_jdp(project)
        layer = next(layer for layer in drawing.layers if layer.name == "0")
        self.assertTrue(layer.off)
        self.assertTrue(layer.locked)
        self.assertFalse(layer.visible)
        self.assertEqual(len(drawing.entities), 719)

