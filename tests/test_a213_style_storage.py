"""Public constructed design-only fixtures; no real drawings or toolpath data."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import cam, file_exchange, storage
from engraving.design_paint import (DesignPaint, MAX_MEMBERS, MAX_PAINTS, binding_state,
                                    geometry_digest, validate_styles)
from engraving.document import Document, Drawing, Entity, Layer, WorkbenchError
from engraving.geometry import Circle, Line
from engraving.editable_text import make_editable_text
from engraving.path_text import bind_text


def style(entities, fill="#00AA22", **kw):
    fields = dict(fill_rgb=fill, stroke_rgb=None, stroke_visible=True, opacity=85)
    return DesignPaint(tuple(e.id for e in entities), geometry_digest(entities), **(fields | kw))


class DesignPaintProjectTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "design.cad.json"
        self.rings = (Entity("rim", Circle((0, 0), 18)), Entity("hole", Circle((0, 0), 5)))
        self.line = Entity("edge", Line((3, 3), (18, 35)), "指南", 3)
        self.base = Drawing((Layer("0"), Layer("指南")), (*self.rings, self.line))
        self.decorated = replace(self.base, design_paints=(style(self.rings),
                                 style((self.line,), None, stroke_rgb="#deab9c", opacity=0)))

    def state(self, drawing, index=0):
        return binding_state(drawing.design_paints[index], {e.id: e for e in drawing.entities})

    def write(self, drawing, path=None):
        path = path or self.path
        storage.save_project(drawing, path)
        return json.loads(path.read_text("utf-8"))

    def invalid(self, raw):
        self.path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(WorkbenchError) as err:
            storage.read_project(self.path)
        self.assertEqual(err.exception.code, "INVALID_FILE")

    def test_old_format_unchanged_and_styled_roundtrip_keeps_order_roles_and_aci(self):
        plain = self.write(self.base, self.folder / "old.cad.json")
        raw = self.write(self.decorated)
        self.assertEqual(raw["schema_version"], 30)
        self.assertEqual(raw["paint_base_schema_version"], plain["schema_version"])
        stripped = {k: v for k, v in raw.items() if k not in {"paint_base_schema_version", "design_paints"}}
        self.assertEqual(stripped | {"schema_version": raw["paint_base_schema_version"]}, plain)
        self.assertEqual(raw["design_paints"][1]["stroke_rgb"], "#DEAB9C")
        again = storage.read_project(self.path)
        self.assertEqual(again, self.decorated)
        self.assertEqual([self.state(again, i) for i in (0, 1)], ["current", "current"])
        self.assertEqual(again.design_paints[0].ids, ("rim", "hole"))
        self.assertEqual(again.contour_roles, ())
        self.assertEqual(again.cam_operations, ())

    def test_v30_wraps_v29_without_flattening_native_text_or_enabling_its_fill(self):
        master = make_editable_text(dict(text="Sign", font_family="Example face", fallback_family=None,
                                         direction="horizontal", anchor_mm=[1, 2], height_mm=3,
                                         letter_spacing_mm=0, line_spacing_mm=0))
        text = Entity("caption", bind_text(master, self.line.id, self.line.geometry,
                            dict(distance_mm=2., offset_mm=0., alignment="start",
                                 reverse=False, orientation="tangent")))
        d = replace(self.decorated, entities=(*self.decorated.entities, text),
                    design_paints=(*self.decorated.design_paints, style((text,), None)))
        raw = self.write(d)
        self.assertEqual([raw[k] for k in ("schema_version", "paint_base_schema_version",
                                           "path_text_base_schema_version")], [30, 29, 28])
        self.assertEqual(storage.read_project(self.path), d)
        self.invalid(raw | {"design_paints": [*raw["design_paints"][:-1],
                                             raw["design_paints"][-1] | {"fill_rgb": "#ABCDEF"}]})

    def test_binding_includes_order_and_identity_but_not_display_layer_or_numeric_spelling(self):
        a, b = self.rings
        self.assertNotEqual(geometry_digest((a, b)), geometry_digest((b, a)))
        self.assertNotEqual(geometry_digest((a,)), geometry_digest((replace(a, id="other"),)))
        self.assertEqual(geometry_digest((a,)), geometry_digest((replace(a, layer="指南", color=4,
                         geometry=Circle((-0., 0.), 18.)),)))
        self.assertEqual(cam.geometry_fingerprint(list(self.decorated.entities)),
                         cam.geometry_fingerprint(list(self.base.entities)))

    def test_delete_member_or_change_its_layer_drops_entire_fill_only_and_undo_restores_exactly(self):
        for replacement in (self.rings[:1], (self.rings[0], replace(self.rings[1], layer="指南"))):
            with self.subTest(replacement=replacement):
                doc = Document(self.decorated)
                doc.edit(replace(doc.drawing, entities=(*replacement, self.line)))
                self.assertEqual(doc.drawing.design_paints, (self.decorated.design_paints[1],))
                doc.undo()
                self.assertIs(doc.drawing, self.decorated)
                doc.redo()
                self.assertEqual(doc.drawing.design_paints, (self.decorated.design_paints[1],))

    def test_geometry_change_suspend_group_across_save_reopen_and_undo(self):
        doc = Document(self.decorated)
        changed = replace(self.rings[1], geometry=Circle((1.5, 0.), 4))
        doc.edit(replace(doc.drawing, entities=(self.rings[0], changed, self.line)))
        self.assertEqual(self.state(doc.drawing), "changed")
        self.assertEqual(doc.drawing.design_paints, self.decorated.design_paints)
        self.write(doc.drawing)
        self.assertEqual(self.state(storage.read_project(self.path)), "changed")
        doc.undo()
        self.assertEqual(self.state(doc.drawing), "current")

    def test_hidden_frozen_locked_layer_flags_are_unchanged_by_persistence(self):
        d = replace(self.decorated, layers=(Layer("0", off=True, locked=True), Layer("指南", frozen=True)))
        self.write(d)
        self.assertEqual(storage.read_project(self.path), d)

    def test_rejects_duplicate_ids_excess_and_noncanonical_payload_types(self):
        row = self.decorated.design_paints[1].as_dict()
        for extra in ({"ids": []}, {"ids": ["edge", "edge"]}, {"ids": ["a"] * (MAX_MEMBERS+1)},
                      {"ids": [12]}, {"ids": [""]}, {"ids": [None]}, {"unexpected": 1},
                      {"geometry_sha256": "not-bound"}, {"stroke_visible": 1}, {"opacity": True},
                      {"opacity": 20.0}, {"opacity": 101}, {"opacity": -1},
                      {"fill_rgb": "#fff"}, {"stroke_rgb": "red"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                DesignPaint.from_dict(row | extra)
        p = self.decorated.design_paints[0]
        for rows in ([p], (p, p), (p,) * (MAX_PAINTS+1)):
            with self.subTest(rows_type=type(rows)), self.assertRaises(ValueError):
                validate_styles(rows)

    def test_invalid_envelope_range_duplicate_fields_and_smuggling_rejected(self):
        raw = self.write(self.decorated)
        rows = raw["design_paints"]
        for extra in ({"paint_base_schema_version": 30}, {"paint_base_schema_version": True},
                      {"paint_base_schema_version": 1}, {"design_paints": []}, {"design_paints": {}},
                      {"schema_version": 2}, {"extra": 1}, {"design_paints": rows*2},
                      {"layers": [raw["layers"][0] | {"extra": True}, raw["layers"][1]]}):
            with self.subTest(keys=tuple(extra)):
                self.invalid(raw | extra)
        self.invalid({k: v for k, v in raw.items() if k != "paint_base_schema_version"})
        self.invalid({k: v for k, v in raw.items() if k != "design_paints"})
        self.invalid(({k: v for k, v in raw.items() if k != "paint_base_schema_version"}) | {"schema_version": 2})

    def test_missing_members_cross_layer_and_forged_current_open_fill_rejected_on_read(self):
        raw = self.write(self.decorated)
        rows = raw["design_paints"]
        self.invalid(raw | {"design_paints": [rows[0] | {"ids": ["rim", "absent"]}]})
        self.invalid(raw | {"entities": [raw["entities"][0], raw["entities"][1] | {"layer": "指南"},
                                        raw["entities"][2]]})
        # Matching identity+geometry is not a topology certificate.
        self.invalid(raw | {"design_paints": [rows[1] | {"fill_rgb": "#AA2233"}]})

    def test_r12_notice_counts_only_groups_touching_scoped_objects(self):
        def losses(target, scope):
            report = file_exchange.r12_review(self.decorated, target, scoped=scope)
            return {r["code"]: r["count"] for r in report["losses"]}
        self.assertEqual(losses(self.decorated, False)["design_paints"], 2)
        self.assertEqual(losses(Drawing(entities=(self.rings[1],)), True)["design_paints"], 1)
        self.assertNotIn("design_paints", losses(Drawing(), True))
