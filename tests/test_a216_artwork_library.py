"""Native motif reuse and plain-text composition, using independent small drawings."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import artwork_library as lib, storage
from engraving.dimension_records import Dimension
from engraving.document import Drawing, DrawingGroup, Entity, Layer
from engraving.editable_text import EditableText
from engraving.geometry import Arc, Circle, DesignPoint, Line, Polyline, Vertex
from engraving.path_text import bind_text


def lettering(s, x=2, y=12):
    return EditableText((x, y), s, "Example Regular", "Example Fallback",
                        "horizontal", 2, .125, .5)


def plaque():
    return Drawing(layers=(Layer("0"), Layer("Marks", 3)), entities=(
        Entity("round", Circle((8, 11), 1.5), "Marks", 4),
        Entity("sweep", Arc((6, 9), 2, 330, 30), "Marks"),
        Entity("curve", Polyline((Vertex(9, 7, -.5), Vertex(15, 8)), False), "Marks", 2),
        Entity("letter", lettering("号 ${no} · ${part}"), "Marks"),
    ))


class ArtworkLibraryTests(unittest.TestCase):
    def test_relative_capture_source_order_native_curve_and_standalone_roundtrip(self):
        src = plaque()
        keys = tuple(e.id for e in reversed(src.entities))
        motif = lib.capture_artwork(src, keys, (5, 3))
        self.assertEqual([type(e.geometry) for e in motif.entities], [Circle, Arc, Polyline, EditableText])
        self.assertEqual(motif.entities[0].geometry, Circle((3, 8), 1.5))
        self.assertEqual(motif.entities[1].geometry, Arc((1, 6), 2, 330, 30))
        self.assertEqual(motif.entities[2].geometry.vertices, (Vertex(4, 4, -.5), Vertex(10, 5)))
        self.assertTrue(set(keys).isdisjoint(e.id for e in motif.entities))
        meta = lib.validate_artwork(motif)
        self.assertEqual((meta["entity_count"], meta["layer_names"], meta["anchor_mm"]), (4, ["Marks"], [0, 0]))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "motif.cad.json"
            storage.save_project(motif, path)
            self.assertEqual(storage.read_project(path), motif)
        self.assertEqual(src, plaque())

    def test_insert_same_and_other_drawings_rebinds_only_matching_layer_names(self):
        src = plaque()
        motif = lib.capture_artwork(src, ["round", "letter"], (8, 11))
        same, ids1, _ = lib.insert_artwork(src, motif, (30, 14))
        self.assertEqual(same.entities[:len(src.entities)], src.entities)
        to = Drawing(layers=(Layer("0", 1, locked=True), Layer("marks", 3)))
        staged, ids2, summary = lib.insert_artwork(to, motif, (70, 61))
        self.assertTrue(set(ids1).isdisjoint(ids2))
        self.assertTrue(set(ids2).isdisjoint(e.id for e in motif.entities))
        self.assertEqual(staged.entities[0], Entity(ids2[0], Circle((70, 61), 1.5), "marks", 4))
        self.assertEqual(staged.entities[1].geometry, lettering("号 ${no} · ${part}", 64, 62))
        self.assertEqual(summary["new_layers"], [])
        new, _, review = lib.insert_artwork(Drawing(), motif, (-9, 10))
        self.assertEqual((new.layers[-1], review["new_layers"]), (Layer("Marks", 3), ["Marks"]))
        self.assertEqual(to.entities, ())

    def test_dependency_partial_bindings_and_layer_conflicts_refuse_without_changes(self):
        src = plaque()
        linked = Dimension("dim", "diameter", ("round",), ("CIRCLE",), (), (0, 2), 2, "")
        for decorated in (replace(src, dimensions=(linked,)),
                          replace(src, groups=(DrawingGroup("g", "pair", ("round", "letter")),)),
                          replace(src, contour_roles=(("round", "region"),)),
                          src.with_import_source("dxf", "in", "explicit")):
            with self.subTest(decorated=decorated), self.assertRaises(ValueError):
                lib.capture_artwork(decorated, ["round"], (0, 0))
        motif = lib.capture_artwork(src, ["round"], (0, 0))
        for layer in (Layer("marks", 5), Layer("Marks", 3, locked=True),
                      Layer("Marks", 3, frozen=True), Layer("Marks", 3, off=True)):
            dest = Drawing(layers=(Layer("0"), layer))
            with self.subTest(layer=layer), self.assertRaises(ValueError):
                lib.insert_artwork(dest, motif, (0, 0))
            self.assertEqual(dest.entities, ())

    def test_bound_path_text_and_guide_rejected_without_turning_into_plain_text(self):
        line = Line((0., 0.), (90., 0.))
        bound = bind_text(lettering("label"), "guide", line,
                          dict(distance_mm=3., offset_mm=0., alignment="start", reverse=False, orientation="upright"))
        drawing = Drawing(entities=(Entity("guide", line), Entity("text", bound)))
        for keys in (("guide",), ("text",), ("guide", "text")):
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                lib.capture_artwork(drawing, keys, (0, 0))
        with self.assertRaises(ValueError):
            lib.replace_artwork_text(drawing, ["text"], "label", "changed")

    def test_serial_mixes_literal_strings_and_integer_rows_preserving_font_requests(self):
        src = plaque()
        motif = lib.capture_artwork(src, ["round", "letter"], (2, 12))
        rows = [{"no": "0009", "part": "${no}"}, {"no": 10, "part": "甲"}]
        staged, keys, review = lib.serial_artwork(Drawing(), motif, (4, 10), (31, -3), rows)
        self.assertEqual([e.geometry.text for e in staged.entities if type(e.geometry) is EditableText],
                         ["号 0009 · ${no}", "号 10 · 甲"])
        self.assertEqual(staged.entities[3].geometry.anchor_mm, (35, 7))
        self.assertEqual((len(set(keys)), review["copies"], review["added_count"]), (4, 2, 4))
        self.assertEqual(review["font_requests"], [dict(font_family="Example Regular", fallback_family="Example Fallback")])
        # Replacing a definition does not retarget anything already inserted.
        changed, _, _ = lib.replace_artwork_text(motif, [motif.entities[1].id], "号", "码")
        self.assertNotEqual(changed, motif)
        self.assertEqual(staged.entities[1].geometry.text, "号 0009 · ${no}")

    def test_rows_reject_missing_extra_duplicate_invalid_or_oversized_result_atomically(self):
        src = plaque()
        motif = lib.capture_artwork(src, ["letter"], (2, 12))
        first = {"no": "02", "part": "x"}
        for rows in ([first, {**first, "unused": "x"}], [first, {"no": "3"}],
                     [first, first], [first, {**first, "part": "a"*2048}],
                     [first, {**first, "no": True}], [dict(no=8, part="x"), dict(no="8", part="x")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                lib.serial_artwork(src, motif, (3, 7), (-20, 1), rows)
            self.assertEqual(src, plaque())
        for text in ("${no:03}", "${user.name}", "${x[0]}", "${bad", "${好}"):
            broken = Drawing(entities=(Entity("t", lettering(text)),))
            with self.subTest(text=text), self.assertRaises(ValueError):
                lib.serial_artwork(src, broken, (0, 0), (1, 1), [{"no": "1"}])

    def test_serial_sequence_fixed_width_does_not_truncate_or_wrap(self):
        self.assertEqual(lib.serial_rows("no", 3, -2, 3, 2),
                         [{"no": "03"}, {"no": "01"}, {"no": "-01"}])
        self.assertEqual(lib.serial_rows("no", 99, 1, 2, 0)[1], {"no": "100"})
        for args in (("no", 99, 1, 2, 2), ("no", 1, 0, 2, 2), ("no", 1, 1, 65, 1),
                     ("2no", 1, 1, 1, 0), ("no", True, 1, 1, 0), ("no", 1, 1, 1, 30)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                lib.serial_rows(*args)

    def test_selected_order_not_drawing_order_keeps_all_entity_identities_and_other_text(self):
        src = Drawing(entities=(Entity("a", lettering("first")), Entity("b", lettering("keep", 5)),
                                Entity("c", lettering("last", 9))))
        staged, ids, result = lib.serial_selected_text(src, ["c", "a"], "新 ${no}",
                                                      lib.serial_rows("no", 9, 1, 2, 2))
        self.assertEqual(ids, ("c", "a"))
        self.assertEqual([e.geometry.text for e in staged.entities], ["新 10", "keep", "新 09"])
        self.assertEqual([e.id for e in staged.entities], ["a", "b", "c"])
        self.assertEqual(result["changed_count"], 2)
        with self.assertRaises(ValueError):
            lib.serial_selected_text(staged, ["a", "c"], "${n}", [{"n": "same"}, {"n": "same"}])
        with self.assertRaises(ValueError):
            lib.serial_selected_text(staged, ["a", "c"], "${n}", [{"n": "x"}])

    def test_literal_replacement_nonregex_no_recursive_substitutions_and_invalid_late_row(self):
        src = Drawing(entities=(Entity("a", lettering("a.*a.*")), Entity("b", lettering("aXXa")),
                                Entity("c", lettering(".*"))))
        staged, ids, result = lib.replace_artwork_text(src, ["a", "b", "c"], ".*", ".*x")
        self.assertEqual(ids, ("a", "c"))
        self.assertEqual(result["match_count"], 3)
        self.assertEqual(staged.entities[0].geometry.text, "a.*xa.*x")
        self.assertIs(staged.entities[1], src.entities[1])
        with self.assertRaises(ValueError):
            lib.replace_artwork_text(src, ["a", "c"], ".*", "")  # c would be blank
        self.assertEqual(src.entities[0].geometry.text, "a.*a.*")
        for find, repl in (("NotThere", "a"), ("", "a"), ("a", "a")):
            with self.subTest(find=find), self.assertRaises(ValueError):
                lib.replace_artwork_text(src, ["a", "b"], find, repl)

    def test_imported_extra_records_duplicate_ids_and_output_limit_block_whole_job(self):
        src = Drawing(entities=(Entity("tag", lettering("${n}")),))
        unsafe = (replace(src, groups=(DrawingGroup("g", "group", ("tag",)),)),
                  replace(src, layers=(Layer("0"), Layer("stray"))),
                  replace(src, entities=src.entities * 2))
        for bad in unsafe:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                lib.insert_artwork(Drawing(), bad, (5, 4))
        many = Drawing(entities=tuple(Entity(str(i), lettering("${n}", i)) for i in range(5)))
        with self.assertRaises(ValueError):
            lib.serial_artwork(src, many, (0, 0), (0, 31), lib.serial_rows("n", 1, 1, 64, 2))

    def test_cross_entity_and_row_spacing_collapse_is_not_silently_accepted(self):
        src = Drawing(entities=(Entity("a", DesignPoint((0., 3.))), Entity("b", DesignPoint((1., 3.)))))
        with self.assertRaises(ValueError):
            lib.insert_artwork(Drawing(), src, (2.**54, 0))
        far = Drawing(entities=(Entity("dots", DesignPoint((10.**6, 1))), Entity("t", lettering("${n}"))))
        with self.assertRaises(ValueError):
            lib.serial_artwork(Drawing(), far, (1., 0), (1.e-11, 1), lib.serial_rows("n", 1, 1, 2, 0))
        with self.assertRaises(ValueError):
            lib.serial_artwork(Drawing(), far, (1., 0), (0., 0.), lib.serial_rows("n", 1, 1, 2, 0))

    def test_grid_row_and_column_traversals_partial_final_strip_keep_input_labels(self):
        motif = Drawing(entities=(Entity("v", lettering("${n}", 0, 0)),))
        for order, expected in (
                ("row_major", [(5, 7), (17, 7), (29, 7), (5, -2), (17, -2)]),
                ("column_major", [(5, 7), (5, -2), (5, -11), (17, 7), (17, -2)])):
            with self.subTest(order=order):
                draw, _, info = lib.serial_artwork(Drawing(), motif, (5, 7), None,
                    lib.serial_rows("n", 7, 2, 5, 2), grid=dict(order=order, span=3, pitch_mm=[12, -9]))
                self.assertEqual([e.geometry.anchor_mm for e in draw.entities], expected)
                self.assertEqual(info["placements_mm"], [list(v) for v in expected])
                self.assertEqual([e.geometry.text for e in draw.entities], ["07", "09", "11", "13", "15"])

    def test_grid_refuses_ambiguous_layout_collapsed_or_unused_implied_positions(self):
        motif = Drawing(entities=(Entity("v", lettering("${n}", 0, 0)),))
        rows = lib.serial_rows("n", 1, 1, 4, 2)
        spec = dict(order="row_major", span=2, pitch_mm=[4, 0])
        for linear, grid in ((None, spec), ((4, 3), {**spec, "pitch_mm": [4, 3]}),
                             (None, {**spec, "order": "zigzag"}), (None, {**spec, "span": 0})):
            with self.subTest(grid=grid), self.assertRaises(ValueError):
                lib.serial_artwork(Drawing(), motif, (5, 7), linear, rows, grid=grid)
        # A single column does not need a fabricated horizontal pitch.
        draw, _, _ = lib.serial_artwork(Drawing(), motif, (0, 0), None, rows,
                                        grid=dict(order="row_major", span=1, pitch_mm=[0, -4]))
        self.assertEqual([e.geometry.anchor_mm for e in draw.entities], [(0, 0), (0, -4), (0, -8), (0, -12)])
