"""A-212 public fixtures for local execution; no fonts, customer paths or native machine files."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import file_exchange, storage
from engraving.document import CamOperation, Drawing, DrawingGroup, Entity, Layer, WorkbenchError
from engraving.editable_text import make_editable_text
from engraving.geometry import Arc, DesignPoint, Line, geometry_dict, geometry_from_dict, geometry_type
from engraving.path_text import PathText, bind_text


def master():
    return make_editable_text(dict(text="AB木9", font_family="Uninstalled Design Face",
                                   fallback_family="Declared Alternative", anchor_mm=[11, -3],
                                   direction="horizontal", height_mm=1.5,
                                   letter_spacing_mm=.25, line_spacing_mm=.5))


def binding(baseline_id="guide", guide=None):
    if guide is None:
        guide = Line((0., 0.), (75., 0.))
    settings = dict(distance_mm=12., offset_mm=.75, alignment="center",
                    reverse=True, orientation="tangent")
    return bind_text(master(), baseline_id, guide, settings)


class PathTextProjectTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "sign.cad.json"

    def model(self):
        guide = Arc((11., 4.), 40., 20., 172.)
        text = Entity("letters", binding(guide=guide), "标签", 5)
        return Drawing((Layer("0"), Layer("标签", 5)),
                       (Entity("guide", guide), text, Entity("point", DesignPoint((0, 0)))),
                       groups=(DrawingGroup("assembly", "可编辑牌", ("guide", "letters"), kind="collection"),))

    def dump(self, d):
        storage.save_project(d, self.path)
        return json.loads(self.path.read_text("utf-8"))

    def invalid(self, value):
        self.path.write_text(json.dumps(value), "utf-8")
        with self.assertRaises(WorkbenchError) as e:
            storage.read_project(self.path)
        self.assertEqual(e.exception.code, "INVALID_FILE")

    def test_roundtrip_envelope_preserves_binding_and_master_not_machining_geometry(self):
        model = self.model()
        saved = self.dump(model)
        self.assertEqual([saved[k] for k in ("schema_version", "path_text_base_schema_version",
                                             "text_base_schema_version", "layout_base_schema_version",
                                             "base_schema_version")], [29, 28, 27, 24, 4])
        row = saved["entities"][1]
        self.assertEqual(row["type"], "PATH_TEXT")
        self.assertEqual(row["baseline_id"], "guide")
        self.assertEqual(row["baseline"], {"type": "ARC", **geometry_dict(model.entities[0].geometry)})
        self.assertEqual(row["layout"], dict(distance_mm=12., offset_mm=.75, alignment="center",
                                              reverse=True, orientation="tangent"))
        self.assertEqual(row["text"], "AB木9")
        self.assertEqual(set(row), set(master().as_fields()) |
                         {"id", "type", "color", "layer", "baseline", "baseline_id", "layout"})
        readback = storage.read_project(self.path)
        self.assertEqual(readback, model)
        restored = readback.entities[1].geometry
        self.assertIsInstance(restored, PathText)
        self.assertEqual(geometry_type(restored), "PATH_TEXT")
        self.assertEqual(geometry_from_dict("PATH_TEXT", row), restored)

    def test_stale_or_removed_guide_never_rebound_on_reopen_even_if_equal_other_shape_exists(self):
        alternate = Entity("same-geometry-not-same-guide", Line((0., 0.), (75., 0.)))
        letters = Entity("letters", binding())
        replacement = Entity("guide", Line((0., 0.), (150., 0.)))
        for extras in ((alternate,), (alternate, replacement)):
            with self.subTest(extras=extras):
                path = self.root / f"stale{len(extras)}.cad.json"
                model = Drawing(entities=(letters, *extras))
                storage.save_project(model, path)
                data = storage.read_project(path)
                self.assertEqual(data, model)
                saved = data.entities[0].geometry
                self.assertEqual(saved.baseline_id, "guide")
                self.assertEqual(saved.baseline_geometry, alternate.geometry)
                self.assertNotEqual(saved.baseline_geometry, replacement.geometry)

    def test_schema_marker_required_only_for_bound_text(self):
        model = self.model()
        raw = self.dump(model)
        for v in (True, 2, 27, 28., 29, None):
            with self.subTest(base=v):
                self.invalid(raw | {"path_text_base_schema_version": v})
        bad = dict(raw, schema_version=28)
        self.invalid(bad)
        del bad["path_text_base_schema_version"]
        self.invalid(bad)
        for marker in ("path_text_base_schema_version", "text_base_schema_version"):
            self.invalid({k: v for k, v in raw.items() if k != marker})
        # Removing only the actual bound object cannot leave an empty v29 envelope.
        plain = Entity("letters", master(), "标签", 5).as_dict()
        self.invalid(raw | {"entities": [raw["entities"][0], plain, raw["entities"][2]]})
        for name, geometry, expected in (("plain", master(), 28), ("old", Line((0, 0), (7, 2)), 2)):
            model = Drawing(entities=(Entity("a", geometry),))
            path = self.root / f"{name}.cad.json"
            storage.save_project(model, path)
            raw2 = json.loads(path.read_text("utf-8"))
            self.assertEqual(raw2["schema_version"], expected)
            self.assertNotIn("path_text_base_schema_version", raw2)
            self.assertEqual(storage.read_project(path), model)

    def test_rejects_nested_text_mismatched_fields_and_illegal_snapshot_metadata(self):
        raw = self.dump(self.model())
        row = raw["entities"][1]
        # Never follow a pathname/ID or deserialize another text object as a baseline.
        bad = [
            {"baseline": {**row["baseline"], "path": "arbitrary"}},
            {"baseline": {"type": "EDITABLE_TEXT", **master().as_fields()}},
            {"baseline": {"type": "PATH_TEXT", **{k: v for k, v in row.items()
                                                  if k not in {"type", "layer", "id", "color"}}}},
            {"layout": {**row["layout"], "reverse": 1}},
            {"layout": {**row["layout"], "fit_to_length": True}},
            {"baseline_id": ""}, {"cached_cutter_path": []},
        ]
        for changed in bad:
            with self.subTest(changed=changed):
                variant = deepcopy(raw)
                variant["entities"][1].update(changed)
                self.invalid(variant)

    def test_text_to_text_and_self_references_rejected_without_overwriting_old_file(self):
        original = self.model()
        raw = self.dump(original)
        for target in ("letters", "second-text"):
            with self.subTest(target=target):
                source = self.root / ("safe-" + target + ".cad.json")
                storage.save_project(original, source)
                expected = source.read_bytes()
                model = Drawing(entities=(Entity("letters", binding(baseline_id=target)),
                                          Entity("second-text", binding(baseline_id="letters"))))
                with self.assertRaises(WorkbenchError) as e:
                    storage.save_project(model, source, overwrite=True)
                self.assertEqual(e.exception.code, "INVALID_PROJECT_METADATA")
                self.assertEqual(source.read_bytes(), expected)
                variant = deepcopy(raw)
                variant["entities"][1]["baseline_id"] = target
                variant["entities"].append(Entity("second-text", master()).as_dict())
                self.invalid(variant)

    def test_r12_rejects_bound_master_but_other_layers_remain_representable(self):
        original = self.model()
        res = file_exchange.r12_review(original, original, scoped=False)
        self.assertFalse(res["representable"])
        self.assertEqual(res["geometry_types"]["PATH_TEXT"], 1)
        self.assertEqual([b["code"] for b in res["blockers"]], ["PATH_TEXT"])
        dest = self.root / "letters.dxf"
        with self.assertRaises(WorkbenchError) as e:
            storage.export_dxf(original, dest)
        self.assertEqual(e.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertFalse(dest.exists())
        guide_layer = Drawing(entities=(original.entities[0], original.entities[2]))
        self.assertTrue(file_exchange.r12_review(original, guide_layer, scoped=True)["representable"])

    def test_text_remains_ineligible_as_planar_cam_source_or_cutting_role(self):
        good = self.model()
        op = CamOperation("op", "r", "0"*64, "1"*64, ("letters",), "{}")
        for key, data in (("role", replace(good, contour_roles=(("letters", "on_line"),))),
                          ("cam", replace(good, cam_operations=(op,)))):
            target = self.root / f"invalid-{key}.cad.json"
            with self.subTest(key=key), self.assertRaises(WorkbenchError) as e:
                storage.save_project(data, target)
            self.assertEqual(e.exception.code, "INVALID_PROJECT_METADATA")
            self.assertFalse(target.exists())
