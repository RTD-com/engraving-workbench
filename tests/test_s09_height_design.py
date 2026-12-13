"""Synthetic image orientation, masked edits and independent design view checks."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton, QSlider

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.height_design_panel import EDIT_TITLE, GRAY_TITLE, VIEW_TITLE
from engraving.mcp_bridge import make_server
from test_relief import png
from test_s08_height_grid import bundled


GRAY = ((10, 22, 51), (4, 11, 2))


class S09HeightDesignTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.png = self.root / "asymmetric.png"
        self.png.write_bytes(png(GRAY))
        self.mask = self.root / "mask.png"
        self.mask.write_bytes(png(((0, 255), (255, 0))))
        self.c = Commands()

    def load(self, commands=None, **overrides):
        c = commands or self.c
        options = dict(width_mm=8, height_mm=3, z_min_mm=-5, z_max_mm=250, origin_xy_mm=(-3, 7),
                       z_datum_mm=-2)
        return c.import_gray_height_grid(self.png, **(options | overrides), **c.guard())["height_grid"]

    def heights(self, grid_id):
        return [item["z_mm"] for item in self.c.get_height_grid(self.c.document.id, grid_id)["samples"]]

    def test_gray_image_world_orientation_width_height_and_native_reopen(self):
        grid = self.load()
        self.assertEqual((grid["nx"], grid["ny"], grid["origin_xy_mm"], grid["pitch_xy_mm"],
                          grid["last_xy_mm"]), (3, 2, [-3, 7], [4, 3], [5, 10]))
        self.assertEqual(self.heights(grid["id"]), [-1, 6, -3, 5, 17, 46])
        self.assertEqual(grid["z_datum_mm"], -2)
        self.assertIsNone(grid["color_layout"])
        self.assertEqual(self.c.document.drawing.entities, ())
        self.assertEqual(self.c.document.drawing.cam_operations, ())
        project = self.root / "grid.cad.json"
        self.c.save_project_as(project, **self.c.guard())
        self.png.unlink()
        self.c.open_project(project, **self.c.guard())
        self.assertEqual(self.heights(grid["id"]), [-1, 6, -3, 5, 17, 46])

    def test_masked_signed_edit_preview_then_exact_undo_redo_keeps_metadata(self):
        grid = self.load()
        before = self.c.document.drawing
        params = dict(grid_id=grid["id"], region=[1, 0, 3, 2], operation="add",
                      amount_mm=-2.5, mask_path=self.mask, **self.c.guard())
        preview = self.c.edit_height_grid(**params)
        self.assertEqual(preview["changed_cells"], 2)
        self.assertEqual(self.c.document.drawing, before)
        self.c.edit_height_grid(**params, preview=False, plan_hash=preview["plan_hash"])
        self.assertEqual(self.heights(grid["id"]), [-1, 3.5, -3, 5, 17, 43.5])
        updated = self.c.document.drawing
        self.assertEqual(updated.height_grids[0].z_datum_mm, -2)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, before)
        self.c.redo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, updated)
        positive = dict(grid_id=grid["id"], region=[0, 0, 1, 1], operation="add",
                        amount_mm=4, **self.c.guard())
        p = self.c.edit_height_grid(**positive)
        self.c.edit_height_grid(**positive, preview=False, plan_hash=p["plan_hash"])
        self.assertEqual(self.heights(grid["id"])[0], 3)

    def test_smooth_reads_pre_edit_neighbors_without_cascade_and_keeps_colors(self):
        raw, _ = bundled()
        self.png.with_suffix(".jdp").write_bytes(raw)
        g = self.c.import_jdp_height_grid(self.png.with_suffix(".jdp"), 0, **self.c.guard())["height_grid"]
        src = self.c.document.drawing.height_grids[0]
        before = self.heights(g["id"])
        params = dict(grid_id=g["id"], region=[0, 0, g["nx"], g["ny"]], operation="smooth",
                      strength=0.5, **self.c.guard())
        p = self.c.edit_height_grid(**params)
        self.c.edit_height_grid(**params, preview=False, plan_hash=p["plan_hash"])
        actual = self.heights(g["id"])
        for y in range(g["ny"]):
            for x in range(g["nx"]):
                near = [before[j * g["nx"] + i]
                        for j in range(g["ny"]) for i in range(g["nx"])
                        if abs(x - i) <= 1 and abs(y - j) <= 1]
                i = y * g["nx"] + x
                self.assertAlmostEqual(actual[i], (before[i] + sum(near) / len(near)) / 2, places=6)
        after = self.c.document.drawing.height_grids[0]
        self.assertEqual((after.color_triplets, after.color_marker_raw), (src.color_triplets, src.color_marker_raw))

    def test_partial_gray_strength_scale_collapse_and_changed_drawing(self):
        with self.assertRaisesRegex(WorkbenchError, "精度重合"):
            self.load(z_min_mm=10_000, z_max_mm=10_000.0001)
        self.assertEqual(self.c.get_document()["height_grid_count"], 0)
        g = self.load()
        params = dict(grid_id=g["id"], operation="add", region=[0, 0, 2, 2], amount_mm=255,
                      mask_path=self.mask, **self.c.guard())
        self.mask.write_bytes(png(((0, 0), (128, 0))))
        stale = self.c.edit_height_grid(**params)
        self.c.create_line((0, 0), (1, 4), **self.c.guard())
        with self.assertRaises(WorkbenchError) as changed:
            self.c.edit_height_grid(**params, preview=False, plan_hash=stale["plan_hash"])
        self.assertEqual(changed.exception.code, "STALE_DOCUMENT")
        params.update(self.c.guard())
        fresh = self.c.edit_height_grid(**params)
        self.c.edit_height_grid(**params, preview=False, plan_hash=fresh["plan_hash"])
        self.assertEqual(self.heights(g["id"]), [127, 6, -3, 5, 17, 46])

    def test_replaced_mask_and_bad_edits_are_atomic(self):
        g = self.load()
        before = self.c.get_document()
        args = dict(grid_id=g["id"], operation="add", region=[0, 0, 2, 2], amount_mm=3,
                    mask_path=self.mask, **self.c.guard())
        preview = self.c.edit_height_grid(**args)
        self.mask.write_bytes(png(((255, 0), (0, 0))))
        with self.assertRaises(WorkbenchError) as stale:
            self.c.edit_height_grid(**args, preview=False, plan_hash=preview["plan_hash"])
        self.assertEqual(stale.exception.code, "PREVIEW_MISMATCH")
        for change in (dict(region=[0, 0, 3, 2]), dict(region=[-1, 0, 2, 2]),
                       dict(amount_mm=float("inf")), dict(operation="smooth", strength=1, amount_mm=2)):
            with self.subTest(change=change), self.assertRaises(WorkbenchError):
                self.c.edit_height_grid(**(args | change))
        self.assertEqual(self.c.get_document(), before)
        self.mask.write_bytes(png(((0, 0), (0, 0))))
        zero = self.c.edit_height_grid(**args)
        self.assertEqual(zero["changed_cells"], 0)
        self.c.edit_height_grid(**args, preview=False, plan_hash=zero["plan_hash"])
        self.assertEqual(self.c.get_document(), before)
        with self.assertRaises(WorkbenchError) as outside:
            self.c.call_local("edit_height_grid", args | {"mask_path": "../out.png"}, self.root)
        self.assertEqual(outside.exception.code, "PATH_OUTSIDE_WORKSPACE")

    def test_bilinear_section_uses_origin_and_rotation_is_read_only(self):
        g = self.load()
        before = self.c.document.drawing
        doc = self.c.document.id
        p = self.c.height_grid_section(g["id"], doc, (-3, 7), (5, 10), 5)["samples"]
        self.assertEqual((p[0]["xy_mm"], p[0]["z_mm"], p[-1]["xy_mm"], p[-1]["z_mm"]),
                         ([-3, 7], -1, [5, 10], 46))
        self.assertEqual(p[2]["z_mm"], (6 + 17) / 2)
        q = self.c.height_grid_section(g["id"], doc, (5, 10), (-3, 7), 5)["samples"]
        self.assertEqual([p1["z_mm"] for p1 in p], [q1["z_mm"] for q1 in q[::-1]])
        one = self.c.view_height_grid(g["id"], doc, yaw_deg=0, pitch_deg=60, max_side=2)
        two = self.c.view_height_grid(g["id"], doc, yaw_deg=90, pitch_deg=35, max_side=2)
        self.assertEqual((one["row_indices"], one["column_indices"]), ([0, 1], [0, 2]))
        self.assertNotEqual(one["projected_rows"], two["projected_rows"])
        self.assertEqual(self.c.document.drawing, before)

    def test_workspace_mcp_schema_and_desktop_confirmation_and_rotation(self):
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        c = window.commands
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.png), "PNG")):
            next(a for a in window.actions() if a.text() == GRAY_TITLE).trigger()
        form = window._operation_form
        for edit, value in zip(form.findChildren(QLineEdit), (-3, 7, 8, 3, -5, 250), strict=True):
            edit.setText(str(value))
        next(button for button in form.findChildren(QPushButton) if button.text() == "确定").click()
        grid, = c.list_height_grids(c.document.id)["height_grids"]
        self.assertEqual(grid["origin_xy_mm"], [-3, 7])

        async def check():
            server = make_server(self.root)
            args = dict(grid_id=grid["id"], operation="add", region=[0, 0, 2, 2], amount_mm=1,
                        mask_path=self.mask.name, **c.guard())
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, data:
                       {"ok": True, "result": c.call_local(name, data, ws)}):
                with self.assertRaises(ToolError):
                    await server.call_tool("edit_height_grid", args | dict(region=[True, 0, 2, 2]))
                result = await server.call_tool("edit_height_grid", args)
                self.assertEqual(result.structured_content["result"]["changed_cells"], 2)
        asyncio.run(check())
        next(a for a in window.actions() if a.text() == EDIT_TITLE).trigger()
        dialog = window._operation_form
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        self.assertFalse(buttons["应用修改"].isEnabled())
        buttons["预览修改"].click()
        self.assertTrue(buttons["应用修改"].isEnabled())
        self.assertIn("6 个采样", dialog.findChild(QLabel, "heightGridEditResult").text())
        buttons["应用修改"].click()
        self.assertIn("已更新 6 个", window.status.text())
        after = c.get_document()
        next(a for a in window.actions() if a.text() == VIEW_TITLE).trigger()
        view = window._operation_form
        mesh = view.findChild(QLabel, "heightGridWireframe")
        old = mesh.pixmap().cacheKey()
        view.findChild(QSlider, "heightGridYaw").setValue(63)
        self.assertNotEqual(old, mesh.pixmap().cacheKey())
        self.assertFalse(view.findChild(QLabel, "heightGridSection").pixmap().isNull())
        self.assertEqual(c.get_document(), after)
