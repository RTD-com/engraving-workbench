"""Synthetic catalog and ownership regressions, not validation of original industry plug-ins."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from engraving.catalog_bridge import registered_catalog_tools
from engraving.command_catalog import ROWS
from engraving.industry_routes import industry_routes


class IndustryRouteTests(TestCase):
    def setUp(self):
        self.data = industry_routes()
        self.families = {row["id"]: row for row in self.data["families"]}

    def test_four_domains_with_distinct_scope_and_reference_evidence(self):
        self.assertEqual(set(self.families), {"decorative_plaque", "circle_pattern", "hair_ornament", "shoe_outline"})
        self.assertEqual(len(self.families), len(self.data["families"]))
        self.assertTrue(self.data["read_only"])
        self.assertEqual("unverified", self.data["original_validation"])
        for name, family in self.families.items():
            with self.subTest(name=name):
                self.assertIn("R017", family["source_refs"])
                self.assertTrue(any(x.startswith("D") for x in family["source_refs"]))
                self.assertTrue(family["routes"])
                self.assertTrue(family["extensions"])
                self.assertEqual(len(family["routes"]), len({r["id"] for r in family["routes"]}))

    def test_every_reusable_route_resolves_to_a_real_guarded_desktop_and_mcp_entry(self):
        rows = dict(ROWS)
        with TemporaryDirectory() as root:
            tools = registered_catalog_tools(Path(root))
        for family in self.families.values():
            for route in family["routes"]:
                with self.subTest(family=family["id"], key=route["id"]):
                    entry = rows[route["command_id"]]
                    self.assertIn(route["preview_tool"], entry[3])
                    tool = tools[route["preview_tool"]]
                    self.assertTrue(tool.registered and tool.admitted and tool.strict)
                    self.assertEqual("preview", tool.effect)
                    self.assertIn(route["review_command_id"], rows)
                    self.assertFalse(rows[route["review_command_id"]][3])
                    self.assertTrue(route["scope"] and route["selection"])

    def test_plaque_maps_to_real_text_library_and_layout_not_an_industry_generator(self):
        rows = {r["id"]: r for r in self.families["decorative_plaque"]["routes"]}
        self.assertEqual({"action": "bind"}, rows["bind_text"]["selector"])
        self.assertEqual("draw.path_text.bind", rows["bind_text"]["command_id"])
        self.assertEqual("capture", rows["capture"]["selector"]["action"])
        self.assertEqual("insert", rows["insert"]["selector"]["action"])
        self.assertEqual("preview_artwork_library", rows["insert"]["preview_tool"])
        for key in ("group", "align"):
            self.assertEqual("transform.layout.review", rows[key]["command_id"])
            self.assertEqual({"operation": "layout", "mode": key}, rows[key]["selector"]["specification"])

    def test_circle_area_is_distinct_from_along_curve_and_shoe_copy_preserves_original(self):
        fill, = self.families["circle_pattern"]["routes"]
        self.assertEqual("preview_industry_circles", fill["preview_tool"])
        self.assertIn("轴对齐", fill["selection"])
        along = next(r for r in self.families["hair_ornament"]["routes"] if r["id"] == "along")
        shoe = next(r for r in self.families["shoe_outline"]["routes"] if r["id"] == "mirror")
        for route in (shoe, along):
            self.assertEqual("preview_design_repair", route["preview_tool"])
            self.assertEqual({"operation": "transform", "mode": route["id"], "keep_original": True},
                             route["selector"]["specification"])
        self.assertNotEqual(fill["command_id"], along["command_id"])

    def test_extension_entries_have_rationale_and_never_expose_callable_actions(self):
        extensions = [e for f in self.families.values() for e in f["extensions"]]
        ids = {e["id"] for e in extensions}
        self.assertEqual(len(extensions), len(ids))
        self.assertLessEqual({"seal_templates", "balanced_fill", "redistribute_circles", "hair_drilling",
                              "shoe_grading", "shoe_stations"}, ids)
        for e in extensions:
            self.assertEqual(set(e), {"id", "label", "reason", "status"})
            self.assertEqual("reference_only", e["status"])
            self.assertTrue(e["reason"].strip())

    def test_nested_metadata_is_independent_between_reads_and_between_families(self):
        circle = self.families["circle_pattern"]["routes"][0]
        hair_circle = next(r for r in self.families["hair_ornament"]["routes"] if r["id"] == circle["id"])
        circle["selector"]["example"] = {"client": True}
        self.assertNotIn("example", hair_circle["selector"])
        self.families["hair_ornament"]["extensions"].clear()
        clean = industry_routes()
        self.assertEqual(clean, json.loads(json.dumps(clean, ensure_ascii=False, allow_nan=False)))
        fresh = {r["id"]: r for r in clean["families"]}
        self.assertNotIn("example", fresh["circle_pattern"]["routes"][0]["selector"])
        self.assertTrue(fresh["hair_ornament"]["extensions"])
