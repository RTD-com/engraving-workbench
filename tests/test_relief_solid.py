"""Verify that the optional bottom turns the heightfield into a closed OBJ."""

import asyncio
from collections import defaultdict
from math import fsum, inf, nextafter, ulp
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png
from test_relief_obj import read_mesh, SCALE


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


class ReliefSolidTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.input = self.root / "plane.png"
        self.output = self.root / "closed.obj"
        self.input.write_bytes(png(((20, 30, 40), (10, 20, 30), (0, 10, 20))))

    def test_closed_topology_bounds_outward_normals_and_volume(self):
        c = Commands()
        for flat in (False, True):
            with self.subTest(flat=flat):
                if flat:
                    self.input.write_bytes(png(((5, 5, 5),) * 3))
                r = c.relief_export_obj(self.input, self.output, **SCALE, base_z_mm=-2)
                self.assertEqual((r["surface"], r["vertex_count"], r["triangle_count"]), ("closed", 18, 32))
                vertices, faces = read_mesh(self.output)
                self.assertEqual(len(set(vertices)), 18)
                self.assertEqual([(min(axis), max(axis)) for axis in zip(*vertices)],
                                 [(0, 40), (0, 20), (-2, 5 if flat else 40)])
                self.assertEqual(len(faces), 32)
                edges = defaultdict(list)
                tetrahedra = []
                for ids in faces:
                    self.assertEqual(len(set(ids)), 3)
                    self.assertTrue(all(1 <= i <= 18 for i in ids))
                    a, b, c3 = [vertices[i - 1] for i in ids]
                    u, v = ([x - y for x, y in zip(vector, a, strict=True)] for vector in (b, c3))
                    nx, ny, nz = cross(u, v)
                    self.assertNotEqual((nx, ny, nz), (0, 0, 0))
                    if all(z == -2 for _, _, z in (a, b, c3)):
                        self.assertLess(nz, 0)
                    elif all(z > -2 for _, _, z in (a, b, c3)):
                        self.assertGreater(nz, 0)
                    else:
                        self.assertEqual(nz, 0)
                        self.assertGreater(nx * (a[0] - 20) + ny * (a[1] - 10), 0)
                    tetrahedra.append(sum(x * y for x, y in zip(a, cross(b, c3), strict=True)) / 6)
                    for start, end in zip(ids, (*ids[1:], ids[0]), strict=True):
                        edges[tuple(sorted((start, end)))].append((start, end))
                self.assertTrue(all(len(dirs) == 2 and dirs[0] == dirs[1][::-1] for dirs in edges.values()))
                self.assertEqual(len(vertices) - len(edges) + len(faces), 2)
                self.assertAlmostEqual(fsum(tetrahedra), 40 * 20 * (7 if flat else 22))
                self.output.unlink()

    def test_decimal_minimum_base_thickness_agrees_with_readonly_measurement(self):
        c = Commands()
        original = png(((0, 0), (0, 0)))
        self.input.write_bytes(original)
        before = c.get_document(), c.document.drawing
        for i, (top, base) in enumerate(((0.7, 0.699999), (-0.699999, -0.7), (999999.0, 999998.999999))):
            options = dict(path=self.input.name, width_mm=2, height_mm=3, z_min_mm=top, z_max_mm=top + 1)
            for clearance in (base, nextafter(base, -inf)):
                with self.subTest(top=top, base=clearance):
                    out = self.root / f"threshold-{i}-{str(clearance)}.obj"
                    args = options | {"base_z_mm": clearance}
                    measured = c.call_local("relief_measure", args, self.root)
                    self.assertFalse(out.exists())
                    exported = c.call_local("relief_export_obj", args | {"output_path": out.name}, self.root)
                    vertices, _ = read_mesh(out)
                    self.assertEqual((exported["surface"], min(v[2] for v in vertices), max(v[2] for v in vertices)),
                                     ("closed", clearance, top))
                    self.assertEqual(measured["top_area_mm2"], 6)
                    self.assertEqual(measured["volume_mm3"], 6 * (top - clearance))
                    self.assertAlmostEqual(measured["volume_mm3"], 6e-6, delta=6 * (ulp(top) + ulp(clearance)))
            existing = set(self.root.iterdir())
            thin = options | {"base_z_mm": nextafter(base, inf)}
            for tool in ("relief_measure", "relief_export_obj"):
                params = thin | {"output_path": f"too-thin-{i}.obj"} if tool.endswith("obj") else thin
                with self.subTest(top=top, tool=tool):
                    with self.assertRaises(WorkbenchError) as rejected:
                        c.call_local(tool, params, self.root)
                    self.assertEqual(rejected.exception.code, "INVALID_RELIEF_BASE")
                    self.assertEqual(set(self.root.iterdir()), existing)
        self.assertEqual(self.input.read_bytes(), original)
        self.assertEqual((c.get_document(), c.document.drawing), before)

    def test_nonsquare_mesh_seals_without_changing_the_open_top_and_bounds_base_by_interior_minimum(self):
        c = Commands()
        content = png(((31, 17, 100, 7), (8, 13, 3, 53), (29, 21, 13, 121)))
        self.input.write_bytes(content)
        before = c.guard(), c.document.drawing
        args = {"path": self.input.name, **SCALE, "width_mm": 45.75, "height_mm": 31.25}
        unsealed = self.root / "open.obj"
        visible = c.call_local("relief_export_obj", args | {"output_path": unsealed.name}, self.root)
        self.assertEqual((visible["surface"], visible["vertex_count"], visible["triangle_count"]), ("open", 12, 12))
        top_vertices, top_faces = read_mesh(unsealed)
        self.assertEqual(min(top_vertices, key=lambda v: v[2]), (30.5, 15.625, 3))

        base = 2.999999
        for too_high in (nextafter(base, inf), 3.25):
            with self.subTest(base_z_mm=too_high):
                with self.assertRaises(WorkbenchError) as error:
                    c.call_local("relief_export_obj", args | {"output_path": self.output.name, "base_z_mm": too_high},
                                 self.root)
                self.assertEqual(error.exception.code, "INVALID_RELIEF_BASE")
                self.assertEqual(set(self.root.iterdir()), {self.input, unsealed})
        sealed = c.call_local("relief_export_obj", args | {"output_path": self.output.name, "base_z_mm": base},
                              self.root)
        self.assertEqual((sealed["surface"], sealed["vertex_count"], sealed["triangle_count"]), ("closed", 23, 42))
        vertices, faces = read_mesh(self.output)
        self.assertEqual((vertices[:12], faces[:12]), (top_vertices, top_faces))
        perimeter = {(x, y) for x, y, _ in top_vertices if x in (0, 45.75) or y in (0, 31.25)}
        self.assertEqual({(x, y) for x, y, z in vertices[12:-1] if z == base}, perimeter)
        self.assertEqual(vertices[-1], (22.875, 15.625, base))
        self.assertEqual(len(set(vertices)), 23)

        edges, base_faces, wall_faces = defaultdict(list), 0, 0
        for indices in faces:
            a, b, d = [vertices[i-1] for i in indices]
            if any(z == base for _, _, z in (a, b, d)):
                ab, ad = ([x-y for x, y in zip(p, a, strict=True)] for p in (b, d))
                nx, ny, nz = cross(ab, ad)
                if all(z == base for _, _, z in (a, b, d)):
                    self.assertLess(nz, 0)
                    base_faces += 1
                else:
                    self.assertEqual(nz, 0)
                    self.assertGreater(nx*(a[0]-22.875)+ny*(a[1]-15.625), 0)
                    self.assertTrue(any(len({p[axis] for p in (a, b, d)}) == 1
                                        and a[axis] in bounds
                                        for axis, bounds in enumerate(((0, 45.75), (0, 31.25)))))
                    wall_faces += 1
            for start, end in zip(indices, (*indices[1:], indices[0]), strict=True):
                edges[tuple(sorted((start, end)))].append((start, end))
        self.assertEqual((base_faces, wall_faces), (10, 20))
        self.assertTrue(all(len(pair) == 2 and pair[0] == pair[1][::-1] for pair in edges.values()))
        self.assertEqual(self.input.read_bytes(), content)
        self.assertEqual((c.guard(), c.document.drawing), before)
        self.assertEqual(set(self.root.iterdir()), {self.input, unsealed, self.output})

    def test_invalid_base_destination_and_open_compatibility(self):
        c = Commands()
        args = {"path": self.input.name, "output_path": self.output.name, **SCALE}
        for z in (0.0, 2.0, -0.0000005, -1000001.0, float("nan"), True, "-2"):
            with self.subTest(base=z):
                with self.assertRaises(WorkbenchError) as error:
                    c.call_local("relief_export_obj", args | {"base_z_mm": z}, self.root)
                self.assertEqual(error.exception.code, "INVALID_RELIEF_BASE")
        with self.assertRaises(WorkbenchError) as error:
            c.call_local("relief_export_obj", args | {"base_z_mm": -2, "output_path": "../outside.obj"}, self.root)
        self.assertEqual(error.exception.code, "PATH_OUTSIDE_WORKSPACE")
        self.assertEqual(list(self.root.iterdir()), [self.input])
        result = c.call_local("relief_export_obj", args, self.root)
        self.assertEqual((result["surface"], result["vertex_count"], result["triangle_count"]), ("open", 9, 8))
        original = self.output.read_bytes()
        with self.assertRaises(WorkbenchError) as error:
            c.call_local("relief_export_obj", args | {"base_z_mm": -2}, self.root)
        self.assertEqual(error.exception.code, "RELIEF_OBJ_EXISTS")
        self.assertEqual(self.output.read_bytes(), original)
        # The actual lowest sample, not the user-entered black-level mapping, bounds the base.
        self.input.write_bytes(png(((10, 10), (10, 10))))
        self.output.unlink()
        self.assertEqual(c.call_local("relief_export_obj", args | {"base_z_mm": 9.0}, self.root)["surface"], "closed")

    def test_desktop_and_mcp_closed_export_match_and_preserve_drawing(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        try:
            c = window.commands
            c.create_line((0, 0), (1, 1), **c.guard())
            before = (c.guard(), c.document.drawing)

            async def request():
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                           {"ok": True, "result": c.call_local(tool, args, ws)}):
                    response = await make_server(self.root).call_tool("relief_export_obj", {
                        "path": self.input.name, "output_path": self.output.name, "base_z_mm": -2.0, **SCALE})
                    return response.structured_content["result"]

            self.assertEqual(asyncio.run(request())["surface"], "closed")
            target = self.root / "desktop.obj"
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.input), "PNG")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕导出 OBJ")).trigger()
            dialog = window._operation_form
            field = dialog.findChild(QLineEdit, "base_z_mm")
            for name, value in SCALE.items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            button = next(w for w in dialog.findChildren(QPushButton) if w.text() == "导出 OBJ")
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "OBJ")):
                field.setText("0")
                button.click()
                self.assertFalse(target.exists())
                self.assertIn("实际最低", dialog.findChild(QLabel, "reliefHeightSummary").text())
                field.setText("-2")
                button.click()
                self.assertIn("封闭网格", dialog.findChild(QLabel, "reliefHeightSummary").text())
            self.assertEqual(target.read_bytes(), self.output.read_bytes())
            self.assertEqual((c.guard(), c.document.drawing), before)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
