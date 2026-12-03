from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ezdxf

from fixture_support import BAMBOO_DXF, bamboo_or_sample_dxf, require_local_fixtures
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Document, Drawing, Entity, Layer, WorkbenchError
from engraving.geometry import Arc, Polyline, arc_span, bounds_of, make_polyline
from engraving.storage import read_dxf


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.commands = Commands()

    def load_fixture(self):
        path, count = bamboo_or_sample_dxf(self)
        state = self.commands.import_dxf(path, source_unit="mm", **self.guard())
        self.assertEqual(state["entity_count"], count)
        return state

    def guard(self):
        status = self.commands.get_document()
        return {"document_id": status["document_id"], "expected_revision": status["revision"]}

    def test_bamboo_count_and_analytic_extents(self):
        require_local_fixtures(self, BAMBOO_DXF)
        info = self.commands.import_dxf(BAMBOO_DXF, source_unit="mm", **self.guard())
        self.assertEqual(info["entity_counts"], {"POLYLINE": 717, "CIRCLE": 2})
        bounds = self.commands.measure_bounds(info["document_id"])
        self.assertAlmostEqual(bounds["bounds"]["width"], 279.436271, places=5)
        self.assertAlmostEqual(bounds["bounds"]["height"], 225)
        self.assertEqual(sum(len(item.geometry.vertices) for item in self.commands.document.drawing.entities
                             if isinstance(item.geometry, Polyline)), 4176)

    def test_selection_circle_undo_redo_and_stale_edit(self):
        info = self.load_fixture()
        count = info["entity_count"]
        all_ids = [item.id for item in self.commands.document.drawing.entities]
        self.assertEqual(len(self.commands.get_selection(info["document_id"])["entities"]), 0)
        self.commands.select_entities(all_ids[:1])
        self.assertEqual(len(self.commands.get_selection(info["document_id"])["entities"]), 1)
        self.commands.select_entities(all_ids)
        self.assertEqual(len(self.commands.get_selection(info["document_id"])["entities"]), count)
        self.assertEqual(self.commands.get_document()["revision"], info["revision"])
        old = self.guard()
        circle = self.commands.create_circle([0, 0], 5, **old)
        self.assertEqual(self.commands.get_document()["entity_count"], count + 1)
        entity = self.commands.get_entity(info["document_id"], circle["entity_id"])
        self.assertEqual(entity["radius"], 5)
        self.assertEqual(entity["center"], [0, 0])
        with self.assertRaises(WorkbenchError) as failure:
            self.commands.create_circle([0, 0], 5, **old)
        self.assertEqual(failure.exception.code, "STALE_DOCUMENT")
        self.assertEqual(self.commands.undo(**self.guard())["entity_count"], count)
        self.assertEqual(self.commands.redo(**self.guard())["entity_count"], count + 1)
        self.assertEqual(self.commands.get_entity(info["document_id"], circle["entity_id"]), entity)

    def test_copy_entities_keeps_source_metadata_and_undoes_as_one_batch(self):
        self.assertIn("copy_entities", PUBLIC_TOOLS)
        contour = Entity("edge", make_polyline([(0, 0, 0.5), (10, 0)], False), "OUTLINE", 6)
        self.commands.document = Document(Drawing((Layer("OUTLINE", 3),), (contour,)))
        old = self.guard()
        result = self.commands.copy_entities(["edge", "edge"], (60, 0), **old)
        copy_id, = result["entity_ids"]
        self.assertNotEqual(copy_id, contour.id)
        self.assertEqual(result["revision"], 1)
        self.assertEqual(self.commands.document.drawing.entities[0], contour)
        new = self.commands.get_entity(result["document_id"], copy_id)
        self.assertEqual(new["vertices"], [[60, 0, 0.5], [70, 0, 0]])
        self.assertEqual((new["layer"], new["color"]), ("OUTLINE", 6))
        self.assertEqual(self.commands.document.selection, (copy_id,))
        with self.assertRaises(WorkbenchError) as failure:
            self.commands.copy_entities(["edge"], (60, 0), **old)
        self.assertEqual(failure.exception.code, "STALE_DOCUMENT")
        self.assertEqual(self.commands.undo(**self.guard())["entity_count"], 1)
        self.assertEqual(self.commands.redo(**self.guard())["entity_count"], 2)
        self.assertEqual(self.commands.get_entity(result["document_id"], copy_id), new)

    def test_rotate_entities_preserves_center_radius_and_counterclockwise_sweep(self):
        self.assertIn("rotate_entities", PUBLIC_TOOLS)
        rectangle = Entity("rect", make_polyline([(0, 0), (10, 0), (10, 5), (0, 5)], True))
        curved = Entity("arc", Arc((3, 4), 2, 330, 55))
        self.commands.document = Document(Drawing(entities=(rectangle, curved)))
        edits = self.commands.rotate_entities(["rect", "arc"], (0, 0), 90, **self.guard())
        self.assertEqual(edits["entity_ids"], ["rect", "arc"])
        rotated_rect, rotated_arc = self.commands.document.drawing.entities
        self.assertAlmostEqual(bounds_of(rotated_rect.geometry).width, 5)
        self.assertAlmostEqual(bounds_of(rotated_rect.geometry).height, 10)
        span = arc_span(rotated_arc.geometry)
        self.assertAlmostEqual(span.center[0], -4)
        self.assertAlmostEqual(span.center[1], 3)
        self.assertEqual((span.radius, span.start, span.sweep), (2, 60, 85))

    def test_mirror_entities_reverses_arc_endpoint_order_and_bulge_direction(self):
        self.assertIn("mirror_entities", PUBLIC_TOOLS)
        curved = Entity("arc", Arc((3, 4), 2, 330, 55))
        contour = Entity("bulge", make_polyline([(0, 1, 0.5), (2, 1), (2, 3, -0.25)], True))
        self.commands.document = Document(Drawing(entities=(curved, contour)))
        result = self.commands.mirror_entities(["arc", "bulge"], (0, 0), (1, 0),
                                               keep_original=True, **self.guard())
        self.assertEqual(len(result["entity_ids"]), 2)
        self.assertEqual(self.commands.document.drawing.entities[:2], (curved, contour))
        mirrored, mirrored_contour = self.commands.document.drawing.entities[2:]
        span = arc_span(mirrored.geometry)
        self.assertEqual((span.center, span.radius, span.start, span.sweep), ((3, -4), 2, 305, 85))
        self.assertTrue(mirrored_contour.geometry.closed)
        self.assertEqual([(v.xy, v.bulge) for v in mirrored_contour.geometry.vertices],
                         [((0, -1), -0.5), ((2, -1), 0), ((2, -3), 0.25)])
        diagonal = self.commands.mirror_entities(["arc"], (2, 2), (3, 3), **self.guard())
        curve = self.commands.get_entity(diagonal["document_id"], "arc")
        self.assertAlmostEqual(curve["center"][0], 4)
        self.assertAlmostEqual(curve["center"][1], 3)
        self.assertAlmostEqual(curve["start_angle"], 35)

    def test_scale_entities_is_uniform_and_invalid_transforms_preserve_history(self):
        self.assertIn("scale_entities", PUBLIC_TOOLS)
        current = self.commands.create_circle((12, 3), 5, **self.guard())
        entity_id = current["entity_id"]
        ids = [entity_id]
        original = self.commands.get_document()
        invalid = (
            (self.commands.scale_entities, (ids, (10, 0), 0)),
            (self.commands.scale_entities, (ids, (10, 0), float("inf"))),
            (self.commands.mirror_entities, (ids, (1, 1), (1, 1))),
            (self.commands.rotate_entities, (ids, (0, 0), float("nan"))),
            (self.commands.copy_entities, ([], (1, 0))),
        )
        for transform, arguments in invalid:
            with self.subTest(transform=transform.__name__, arguments=arguments):
                with self.assertRaises(WorkbenchError) as failure:
                    transform(*arguments, **self.guard())
                self.assertEqual(failure.exception.code, "INVALID_ARGUMENT")
                self.assertEqual(self.commands.get_document(), original)
        state = self.commands.scale_entities(ids, (10, 0), 2, **self.guard())
        scaled = self.commands.get_entity(state["document_id"], entity_id)
        self.assertEqual((scaled["center"], scaled["radius"]), ([14, 6], 10))
        self.assertEqual(state["revision"], original["revision"] + 1)

    def test_project_reopen_preserves_object_id_and_output_collision(self):
        count = self.load_fixture()["entity_count"]
        circle = self.commands.create_circle([0, 0], 5, **self.guard())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "含测试圆.cad.json"
            self.commands.save_project_as(path, **self.guard())
            data = path.read_bytes()
            with self.assertRaises(WorkbenchError) as failure:
                self.commands.save_project_as(path, **self.guard())
            self.assertEqual(failure.exception.code, "OUTPUT_EXISTS")
            self.assertEqual(path.read_bytes(), data)
            reopened = self.commands.open_project(path, **self.guard())
        self.assertEqual(reopened["entity_count"], count + 1)
        self.assertEqual(self.commands.get_entity(reopened["document_id"], circle["entity_id"])["radius"], 5)

    def test_r12_roundtrip_keeps_bulges_and_layers(self):
        path, _ = bamboo_or_sample_dxf(self)
        initial = read_dxf(path, "mm")
        self.commands.import_dxf(path, source_unit="mm", **self.guard())
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "竹-回读.dxf"
            self.commands.export_dxf(out, **self.guard())
            raw = out.read_bytes()
            self.assertIn(b"\r\n", raw)
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
            self.assertNotIn(b"\r\r\n", raw)
            self.assertEqual(ezdxf.readfile(out).dxfversion, "AC1009")
            result = read_dxf(out, "mm")
        self.assertEqual(initial.layers, result.layers)
        self.assertEqual([e.geometry for e in initial.entities], [e.geometry for e in result.entities])

    def test_units_bad_dxf_and_unsaved_changes_keep_current_document(self):
        initial = self.commands.get_document()
        path, _ = bamboo_or_sample_dxf(self)
        with self.assertRaises(WorkbenchError) as failure:
            self.commands.import_dxf(path, **self.guard())
        self.assertEqual(failure.exception.code, "UNIT_REQUIRED")
        self.assertEqual(initial, self.commands.get_document())
        with tempfile.TemporaryDirectory() as directory:
            valid = Path(directory) / "英寸.dxf"
            drawing = ezdxf.new("R2000")
            drawing.units = 1
            drawing.modelspace().add_line((0, 0), (1, 0))
            drawing.saveas(valid)
            one = self.commands.import_dxf(valid, **self.guard())
            self.assertAlmostEqual(self.commands.measure_bounds(one["document_id"])["bounds"]["width"], 25.4)
            broken = Path(directory) / "坏图.dxf"
            broken.write_bytes(b"invalid dxf")
            before = self.commands.get_document()
            with self.assertRaises(WorkbenchError) as failure:
                self.commands.import_dxf(broken, source_unit="mm", **self.guard())
            self.assertEqual(failure.exception.code, "INVALID_FILE")
            self.assertEqual(before, self.commands.get_document())
            self.commands.create_circle([0, 0], 1, **self.guard())
            with self.assertRaises(WorkbenchError) as failure:
                self.commands.import_dxf(valid, **self.guard())
            self.assertEqual(failure.exception.code, "UNSAVED_CHANGES")

    def test_unsupported_modelspace_entity_leaves_active_document_intact(self):
        before = self.load_fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "带块图纸.dxf"
            source = ezdxf.new("R2000")
            source.blocks.new("PART").add_line((0, 0), (1, 0))
            source.modelspace().add_blockref("PART", (0, 0))
            source.saveas(path)
            with self.assertRaises(WorkbenchError) as failure:
                self.commands.import_dxf(path, **self.guard())
        self.assertEqual(failure.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertIn("INSERT", str(failure.exception))
        self.assertEqual(before, self.commands.get_document())

    def test_parameter_shapes_move_with_undo(self):
        rectangle = self.commands.create_polyline(
            [(0, 0), (20, 0), (20, 10), (0, 10)], closed=True, **self.guard())
        line = self.commands.create_line([0, 0], [4, 6], **self.guard())
        before = self.commands.get_entity(line["document_id"], line["entity_id"])
        self.commands.move_entities([line["entity_id"]], [10, -1], **self.guard())
        moved = self.commands.get_entity(line["document_id"], line["entity_id"])
        self.assertEqual(moved["start"], [10, -1])
        self.assertEqual(moved["end"], [14, 5])
        self.commands.undo(**self.guard())
        self.assertEqual(self.commands.get_entity(line["document_id"], line["entity_id"]), before)
        self.assertTrue(self.commands.get_entity(rectangle["document_id"], rectangle["entity_id"])["closed"])

    def test_hidden_geometry_does_not_become_visible_on_import(self):
        before = self.load_fixture()
        with tempfile.TemporaryDirectory() as directory:
            for mode in ("off", "frozen", "invisible"):
                with self.subTest(mode=mode):
                    path = Path(directory) / f"{mode}.dxf"
                    source = ezdxf.new("R2000")
                    layer = source.layers.new("CONSTRUCTION")
                    if mode == "off":
                        layer.off()
                    elif mode == "frozen":
                        layer.freeze()
                    source.modelspace().add_circle(
                        (0, 0), 10, dxfattribs={"layer": layer.dxf.name, "invisible": int(mode == "invisible")})
                    source.saveas(path)
                    with self.assertRaises(WorkbenchError) as failure:
                        self.commands.import_dxf(path, **self.guard())
                    self.assertEqual(failure.exception.code, "UNSUPPORTED_GEOMETRY")
                    self.assertEqual(before, self.commands.get_document())

    def test_failed_r12_readback_does_not_publish_output(self):
        before = self.load_fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "回读失败.dxf"
            with patch("engraving.storage.read_dxf", return_value=Drawing()) as readback:
                with self.assertRaises(WorkbenchError) as failure:
                    self.commands.export_dxf(path, **self.guard())
            self.assertEqual(failure.exception.code, "DXF_VERIFY_FAILED")
            readback.assert_called_once()
            self.assertFalse(path.exists())
            self.assertFalse(list(Path(directory).iterdir()))
        self.assertEqual(before, self.commands.get_document())

