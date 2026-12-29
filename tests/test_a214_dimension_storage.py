"""Independently constructed 2D geometry; no private samples or machine output."""
from dataclasses import replace
import json
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import cam, file_exchange, storage
from engraving.design_paint import DesignPaint, geometry_digest
from engraving.dimension_records import Dimension, MAX_DIMENSIONS, project, validate_dimensions
from engraving.document import Document, Drawing, Entity, Layer, WorkbenchError
from engraving.geometry import Arc, Circle, Line


class AssociativeDimensionProjectTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "plain.cad.json"
        self.edge = Entity("member", Line((1, 2), (4, 6)), "线", 4)
        self.arc = Entity("arc", Arc((7, 12), 3, 35, 395))
        self.base = Drawing(layers=(Layer("0"), Layer("线")), entities=(self.edge, self.arc))
        self.dim = Dimension("label-1", "length", ("member",), ("LINE",), (), (20., -3.), 3, "边")
        self.drawing = replace(self.base, dimensions=(self.dim,))

    def write(self, drawing, name="test.cad.json"):
        path = self.folder / name
        storage.save_project(drawing, path)
        return json.loads(path.read_text("utf-8")), storage.read_project(path)

    def invalid(self, raw):
        self.path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(WorkbenchError) as ctx:
            storage.read_project(self.path)
        self.assertEqual(ctx.exception.code, "INVALID_FILE")

    def live(self, draw, dim=None):
        return project(dim or draw.dimensions[0], {e.id: e for e in draw.entities})

    def test_dimensionless_and_v31_v30_have_strict_nested_envelopes(self):
        plain, old = self.write(self.base, "base.cad.json")
        self.assertNotIn("dimensions", plain)
        self.assertEqual(old.dimensions, ())
        paint = DesignPaint(("member",), geometry_digest((self.edge,)), None, "#A49683", True, 70)
        decorated = replace(self.drawing, design_paints=(paint,))
        raw, read = self.write(decorated)
        self.assertEqual((raw["schema_version"], raw["dimension_base_schema_version"],
                          raw["paint_base_schema_version"]), (31, 30, plain["schema_version"]))
        self.assertEqual(read, decorated)
        self.assertEqual(raw["dimensions"], [self.dim.as_dict()])
        self.assertEqual(self.live(read)["text"], "边 · 长度 5.000 mm")

    def test_nonaxis_updates_reversibly_without_rounding_geometry_or_reading(self):
        doc = Document(self.drawing)
        changed = replace(self.edge, geometry=Line((1, 2), (2, 3)))
        doc.edit(replace(doc.drawing, entities=(changed, self.arc)))
        report = self.live(doc.drawing)
        self.assertEqual(report["state"], "current")
        self.assertAlmostEqual(report["measurement"]["value"], hypot(1, 1))
        self.assertEqual(report["text"], "边 · 长度 1.414 mm")
        self.assertEqual(doc.drawing.entities[0].geometry.end, (2, 3))
        doc.undo()
        self.assertEqual(self.live(doc.drawing)["measurement"]["value"], 5)
        doc.redo()
        self.assertEqual(self.live(doc.drawing), report)

    def test_deleted_replaced_in_same_location_is_not_rebound_and_survives_reopen(self):
        another = replace(self.edge, id="lookalike")
        doc = Document(self.drawing)
        doc.edit(replace(doc.drawing, entities=(another, self.arc)))
        self.assertEqual(doc.drawing.dimensions, (self.dim,))
        _, reopened = self.write(doc.drawing)
        result = self.live(reopened)
        self.assertEqual(result["state"], "missing")
        self.assertIn("member", result["reason"])
        self.assertIsNone(result["measurement"])
        self.assertNotIn("5.000", result["text"])
        doc.undo()
        self.assertEqual(self.live(doc.drawing)["state"], "current")
        doc.redo()
        self.assertEqual(self.live(doc.drawing)["state"], "missing")

    def test_changed_type_same_id_and_undefined_geometry_are_distinguished(self):
        other = replace(self.edge, geometry=Circle((1, 2), 5.))
        _, loaded = self.write(replace(self.drawing, entities=(other,)), "other.cad.json")
        self.assertEqual(self.live(loaded)["state"], "incompatible")
        left, vertex, right = (Entity(k, Circle(xy, 1)) for k, xy in (
            ("left", (0, 0)), ("vertex", (0, 0)), ("right", (1, 2))))
        angle = Dimension("angle", "three_point_angle", ("left", "vertex", "right"), ("CIRCLE",)*3,
                          ("center",)*3, (5., 6.), 0, "")
        drawing = Drawing(entities=(left, vertex, right), dimensions=(angle,))
        self.assertEqual(self.live(drawing)["state"], "invalid")
        self.assertIsNone(self.live(drawing)["measurement"])

    def test_full_turn_remains_angular_and_circle_radius_is_not_the_diameter(self):
        ring = Entity("ring", Circle((2, 17), 2.25))
        a = Dimension("angle", "arc_sweep", ("arc",), ("ARC",), (), (-5., 8.), 0, "")
        b = Dimension("width", "diameter", ("ring",), ("CIRCLE",), (), (7., 5.), 2, "")
        _, restored = self.write(replace(self.base, entities=(self.arc, ring), dimensions=(a,b)))
        angle = self.live(restored, a)
        self.assertEqual((angle["measurement"]["value"], angle["measurement"]["unit"]), (360., "deg"))
        self.assertIn("360°", angle["text"])
        self.assertEqual(self.live(restored, b)["measurement"]["value"], 4.5)

    def test_features_order_retain_identities_across_entity_reorder_and_layer_flags(self):
        ring = Entity("ring", Circle((1, 1), 2.2), "标", 2)
        d = Dimension("span", "distance", ("ring", "member"), ("CIRCLE", "LINE"),
                      ("center","end"), (3., 8.), 4, "")
        draw = replace(self.base, layers=(*self.base.layers, Layer("标", locked=True)),
                       entities=(self.edge, ring), dimensions=(d,))
        _, back = self.write(draw)
        self.assertEqual(back.dimensions[0].anchors, ("center", "end"))
        self.assertEqual(self.live(back)["measurement"]["value"], hypot(3, 5))
        self.assertEqual(self.live(replace(back, entities=(ring,self.edge))), self.live(back))
        self.assertTrue(back.layers[-1].locked)

    def test_malformed_wrappers_cannot_hide_fields_or_fake_digit_values(self):
        row, _ = self.write(self.drawing)
        self.assertEqual(row["dimension_base_schema_version"], 2)
        for malformed in (row | {"dimension_base_schema_version":True}, row | {"dimension_base_schema_version":31},
                          row | {"dimensions":[]}, row | {"dimensions":[self.dim.as_dict()]*2},
                          {k:v for k,v in row.items() if k != "dimensions"}, row | {"schema_version":2},
                          row | {"unverified_reading_mm":0}, row | {"layers":[l | {"extra":0} for l in row["layers"]]},
                          row | {"entities":[e | {"cache_mm":0} for e in row["entities"]]}):
            with self.subTest(keys=list(malformed)):
                self.invalid(malformed)

    def test_bad_shapes_and_labels_reject_instead_of_inventing_anchor_or_unit(self):
        row = self.dim.as_dict()
        for changes in ({"ids":["","a"]}, {"ids":["member","member"]}, {"types":["TYPO"]},
                        {"decimals":True}, {"decimals":13}, {"prefix":"a\nb"},
                        {"prefix":"x"*65}, {"anchors":["nearest"]}, {"kind":"bounds"},
                        {"kind":"line_angle"}, {"kind":"radius"}, {"types":[]},
                        {"kind":"arc_sweep", "types":["CIRCLE"]}, {"types":["BEZIERPATH"]},
                        {"placement_mm":[True,0]}, {"placement_mm":[1e99,float("inf")]},
                        {"placement_mm":[2**53+1,0]}, {"measurement":{"value":5}},
                        {"kind":"distance","ids":["a","b"],"types":["CIRCLE","LINE"],"anchors":[]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                Dimension.from_dict(row|changes)
        for rows in ([self.dim], (self.dim,self.dim), (self.dim,)*(MAX_DIMENSIONS+1)):
            with self.assertRaises(ValueError):
                validate_dimensions(rows)

    def test_duplicate_entity_identity_rejected_atomically_by_document_edit(self):
        doc = Document(self.drawing)
        with self.assertRaises(WorkbenchError):
            doc.edit(replace(doc.drawing, entities=(self.edge,self.edge,self.arc)))
        self.assertIs(doc.drawing, self.drawing)
        self.assertEqual(doc.history_status["undo_steps"], 0)

    def test_no_extra_cut_entities_and_geometry_only_export_scopes_loss_notice(self):
        self.assertEqual(cam.geometry_fingerprint(list(self.base.entities)),
                         cam.geometry_fingerprint(list(self.drawing.entities)))
        self.assertEqual(self.drawing.cam_operations, ())
        orphan = replace(self.dim, id="other", ids=("removed",))
        draw = replace(self.drawing, dimensions=(self.dim,orphan))
        def losses(exchange, scoped):
            report = file_exchange.r12_review(draw, exchange, scoped=scoped)
            self.assertFalse(report["writes_toolpath"])
            return {r["code"]:r["count"] for r in report["losses"]}
        self.assertEqual(losses(draw, False)["dimensions"], 2)
        self.assertEqual(losses(Drawing(entities=(self.edge,)), True)["dimensions"], 1)
        self.assertNotIn("dimensions", losses(Drawing(entities=(self.arc,)), True))
