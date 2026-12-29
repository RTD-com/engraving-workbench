"""Public, font-independent A-211 design-document and exchange regressions (for local execution)."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import storage
from engraving.commands import Commands
from engraving.document import Document, Drawing, DrawingGroup, Entity, Layer, WorkbenchError
from engraving.editable_text import make_editable_text
from engraving.geometry import (DesignPoint, Line, bounds_of, geometry_dict, geometry_from_dict,
                                geometry_type, replacement_geometry, rotate)


def declaration(**update):
    return dict(text="甲乙\n\nAB", font_family="Public Synthetic Missing Family", fallback_family=None,
                anchor_mm=[12.5, -10.25], height_mm=4., letter_spacing_mm=1.5, line_spacing_mm=2.,
                direction="horizontal") | update


class EditableTextStorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "worked.cad.json"

    def test_schema_roundtrip_mixed_group_old_shapes_and_font_intent(self):
        g = make_editable_text(declaration(direction="vertical", fallback_family="Explicit Substitute"))
        e = Entity("label", g, "牌字", 6)
        model = Drawing((Layer("0"), Layer("牌字", 4, locked=True)),
                        (Entity("datum", DesignPoint((-5, 7))), e),
                        groups=(DrawingGroup("g1", "统一选择", ("datum", "label"), kind="collection"),)
                        ).with_import_source("synthetic", "mm", "explicit")
        c = Commands()
        c.document = Document(model)
        c.save_project_as(self.path, **c.guard())
        row = json.loads(self.path.read_text("utf-8"))
        self.assertEqual([row[k] for k in ("schema_version", "text_base_schema_version",
                                           "layout_base_schema_version", "base_schema_version")], [28, 27, 24, 4])
        self.assertEqual(row["entities"][1], {"id": "label", "layer": "牌字", "color": 6, "type": "EDITABLE_TEXT",
                                             **declaration(direction="vertical", fallback_family="Explicit Substitute")})
        c = Commands()
        self.assertEqual(c.open_project(self.path, **c.guard())["entity_counts"]["EDITABLE_TEXT"], 1)
        self.assertEqual(c.document.drawing, model)
        self.assertIsNot(c.document.drawing.entities[1], e)

    def test_no_font_resolution_during_save_load_and_legacy_schema_unchanged(self):
        label = make_editable_text(declaration(text="e\u0301\n木𠮷\n"))
        model = Drawing(entities=(Entity("unchanged", label),))
        storage.save_project(model, self.path)
        actual = storage.read_project(self.path)
        self.assertEqual(actual.entities[0].geometry, label)
        self.assertIsNone(actual.entities[0].geometry.fallback_family)
        plain = replace(model, entities=(Entity("edge", Line((0, 0), (3, 4))),))
        p = self.root / "legacy.cad.json"
        storage.save_project(plain, p)
        self.assertEqual(json.loads(p.read_text("utf-8"))["schema_version"], 2)
        self.assertEqual(storage.read_project(p), plain)

    def test_old_base_cannot_smuggle_text_and_v28_must_really_contain_it(self):
        storage.save_project(Drawing(entities=(Entity("label", make_editable_text(declaration())),)), self.path)
        good = json.loads(self.path.read_text("utf-8"))
        edge = Entity("edge", Line((1, 4), (3, -8))).as_dict()
        bad = [good | {"schema_version": 2}, good | {"text_base_schema_version": 28},
               good | {"text_base_schema_version": True}, good | {"text_base_schema_version": 1},
               good | {"schema_version": 2}, good | {"entities": [edge]}, good | {"unknown_top_field": 5},
               good | {"entities": [good["entities"][0] | {"is_outline": True}]},
               good | {"entities": [{k: v for k, v in good["entities"][0].items() if k != "fallback_family"}]}]
        del bad[4]["text_base_schema_version"]
        for obj in bad:
            self.path.write_text(json.dumps(obj), "utf-8")
            with self.subTest(obj=obj), self.assertRaises(WorkbenchError) as cm:
                storage.read_project(self.path)
            self.assertEqual(cm.exception.code, "INVALID_FILE")

    def test_logical_box_honours_blank_lines_spacing_and_direction_not_ink(self):
        g = make_editable_text(declaration())
        self.assertEqual(g.layout_box_mm(), (12.5, -26.25, 22., -10.25))
        self.assertEqual(replace(g, direction="vertical").layout_box_mm(), (.5, -19.75, 16.5, -10.25))
        self.assertEqual(bounds_of(g).width, 9.5)
        self.assertEqual(geometry_type(g), "EDITABLE_TEXT")
        self.assertEqual(geometry_from_dict("EDITABLE_TEXT", geometry_dict(g)), g)
        with self.assertRaises(ValueError):
            replacement_geometry(g, {"type": "EDITABLE_TEXT", **geometry_dict(g)})
        with self.assertRaises(ValueError):
            rotate(g, (0, 0), 45)

    def test_input_domain_is_bounded_and_json_cannot_override_implementation(self):
        for update in [dict(text="\t"), dict(text="\rX"), dict(text="\ud800"), dict(text="a"*2049),
                       dict(text="\n"*128+"x"), dict(font_family=" "),
                       dict(font_family="D:/fonts/test.ttf"), dict(fallback_family="Public Synthetic Missing Family"),
                       dict(font_family=7), dict(direction="sideways"), dict(anchor_mm=[0]), dict(height_mm=True),
                       dict(height_mm=0), dict(line_spacing_mm=-1), dict(letter_spacing_mm=float("inf")),
                       dict(anchor_mm=[1e30, 0]), dict(anchor_mm=[2**53+1, 0]),
                       dict(anchor_mm=[1e14, 0], letter_spacing_mm=1e-9),
                       dict(height_mm=1e308), dict(unknown="field")]:
            with self.subTest(update=update), self.assertRaises(ValueError):
                make_editable_text(declaration(**update))

    def test_text_is_not_silently_exported_or_dropped_from_r12(self):
        e = Entity("letters", make_editable_text(declaration()))
        edge = Entity("edge", Line((1, 1), (2, 2)))
        d = Drawing(entities=(edge, e))
        target = self.root / "refuse.dxf"
        with self.assertRaises(WorkbenchError) as cm:
            storage.export_dxf(d, target)
        self.assertEqual(cm.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertFalse(target.exists())
        self.assertEqual(d.entities, (edge, e))

    def test_text_cannot_be_saved_as_implicit_cam_source(self):
        e = Entity("letters", make_editable_text(declaration()))
        d = Drawing(entities=(e,), contour_roles=(("letters", "outline"),))
        with self.assertRaises(WorkbenchError) as cm:
            storage.save_project(d, self.path)
        self.assertEqual(cm.exception.code, "INVALID_PROJECT_METADATA")
        self.assertFalse(self.path.exists())
