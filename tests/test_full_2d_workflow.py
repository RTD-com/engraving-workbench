import tempfile
import unittest
from pathlib import Path

from engraving.commands import Commands
from engraving.document import WorkbenchError


class Full2DWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.commands = Commands()

    def rectangle(self, x, y, width, height):
        vertices = [(x, y), (x + width, y), (x + width, y + height), (x, y + height)]
        return self.commands.create_polyline(vertices, True, **self.commands.guard())["entity_id"]

    def test_boolean_difference_keeps_the_inner_hole_in_project_and_r12(self):
        outer = self.rectangle(0, 0, 10, 10)
        inner = self.rectangle(4, 4, 2, 2)
        guard = self.commands.guard()
        preview = self.commands.boolean_contours([outer], [inner], "difference", preview=True, **guard)
        self.assertEqual(len(preview["preview"]), 2)
        self.assertEqual(self.commands.guard(), guard)
        result = self.commands.boolean_contours([outer], [inner], "difference", keep_original=False, **guard)
        self.assertEqual(result["entity_count"], 2)
        keys = result["entity_ids"]
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "带孔.cad.json"
            dxf = Path(directory) / "带孔.dxf"
            self.commands.save_project_as(project, **self.commands.guard())
            self.commands.open_project(project, **self.commands.guard())
            self.assertAlmostEqual(self.commands.measure_geometry(self.commands.document.id, keys)["area_mm2"], 96)
            self.commands.export_dxf(dxf, **self.commands.guard())
            self.commands.import_dxf(dxf, source_unit="mm", **self.commands.guard())
            reread = self.commands.measure_geometry(self.commands.document.id)
            self.assertAlmostEqual(reread["area_mm2"], 96)
            self.assertAlmostEqual(reread["length_mm"], 48)

    def test_offset_returns_a_new_radius_and_one_undo(self):
        circle = self.commands.create_circle((0, 0), 5, **self.commands.guard())["entity_id"]
        result = self.commands.offset_contours([circle], 2, "outside", **self.commands.guard())
        self.assertEqual(result["entity_count"], 2)
        self.assertEqual(self.commands.get_entity(self.commands.document.id, result["entity_ids"][0])["radius"], 7)
        self.assertEqual(self.commands.undo(**self.commands.guard())["entity_count"], 1)

    def test_closed_offset_preserves_dimensions_far_from_the_origin(self):
        origin = 10_000_000_000.0
        outline = self.rectangle(origin, origin, 8, 8)
        result = self.commands.offset_contours([outline], 0.5, "outside", **self.commands.guard())
        bounds = self.commands.measure_bounds(self.commands.document.id, result["entity_ids"])["bounds"]
        self.assertEqual((bounds["min_x"], bounds["max_y"]), (origin - 0.5, origin + 8.5))
        self.assertEqual((bounds["width"], bounds["height"]), (9.0, 9.0))

    def test_hidden_layer_is_excluded_from_snap_and_locked_layer_cannot_move(self):
        self.commands.create_layer("轮廓", 2, **self.commands.guard())
        source = self.commands.create_line((1, 2), (5, 2), layer="轮廓",
                                           **self.commands.guard())["entity_id"]
        self.commands.update_layer("轮廓", locked=True, **self.commands.guard())
        guard = self.commands.guard()
        with self.assertRaisesRegex(WorkbenchError, "锁定"):
            self.commands.move_entities([source], (1, 0), **guard)
        self.assertEqual(self.commands.guard(), guard)
        self.assertEqual(self.commands.snap_point(self.commands.document.id, (1, 2), 0)["hit"]["entity_id"], source)
        self.commands.update_layer("轮廓", off=True, **guard)
        self.assertIsNone(self.commands.snap_point(self.commands.document.id, (1, 2), 0)["hit"])
        self.assertEqual(self.commands.get_selection(self.commands.document.id)["count"], 0)

    def test_layer_rename_and_color_are_in_one_history_entry(self):
        self.commands.create_layer("轮廓", 2, **self.commands.guard())
        source = self.commands.create_line((1, 2), (5, 2), layer="轮廓",
                                           **self.commands.guard())["entity_id"]
        self.commands.update_layer("轮廓", new_name="成品", color=5, **self.commands.guard())
        self.assertEqual(self.commands.get_entity(self.commands.document.id, source)["layer"], "成品")
        self.commands.undo(**self.commands.guard())
        self.assertEqual(self.commands.get_entity(self.commands.document.id, source)["layer"], "轮廓")
        self.assertEqual(self.commands.list_layers(self.commands.document.id)["layers"][-1]["color"], 2)

    def test_polar_array_count_includes_original(self):
        circle = self.commands.create_circle((10, 0), 1, **self.commands.guard())["entity_id"]
        result = self.commands.array_polar([circle], (0, 0), 4, **self.commands.guard())
        centers = [tuple(round(n, 8) for n in self.commands.get_entity(self.commands.document.id, key)["center"])
                   for key in result["entity_ids"]]
        self.assertEqual(centers, [(0.0, 10.0), (-10.0, 0.0), (0.0, -10.0)])

    def test_gap_array_and_distribution_respect_each_shape_width(self):
        first = self.rectangle(0, 0, 2, 2)
        middle = self.rectangle(3, 0, 4, 2)
        last = self.rectangle(18, 0, 2, 2)
        self.commands.distribute_entities([first, middle, last], "x", **self.commands.guard())
        limits = self.commands.measure_bounds(self.commands.document.id, [middle])["bounds"]
        self.assertEqual((limits["min_x"], limits["max_x"]), (8.0, 12.0))
        result = self.commands.array_rectangular([middle], 1, 2, 3, 0, spacing_mode="gap", **self.commands.guard())
        self.assertEqual(self.commands.measure_bounds(self.commands.document.id,
                                                      result["entity_ids"])["bounds"]["min_x"], 15.0)
