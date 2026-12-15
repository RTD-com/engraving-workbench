"""Test the OBJ as an independent reader, and drive desktop plus MCP export."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png


SCALE = dict(width_mm=40.0, height_mm=20.0, z_min_mm=0.0, z_max_mm=255.0)


def read_mesh(path):
    vertices, faces = [], []
    for line in path.read_text(encoding="ascii").splitlines():
        if line.startswith("v "):
            vertices.append(tuple(map(float, line.split()[1:])))
        if line.startswith("f "):
            faces.append(tuple(map(int, line.split()[1:])))
    return vertices, faces


class ReliefObjTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.source = self.root / "height.png"
        self.source.write_bytes(png(((0, 255), (128, 64))))
        self.target = self.root / "surface.obj"
        self.cmd = Commands()

    def test_exact_vertices_and_top_face_winding_for_two_fixture_sizes(self):
        for pixels, expected in (
            (((0, 255), (128, 64)), [(0, 20, 0), (40, 20, 255), (0, 0, 128), (40, 0, 64)]),
            (((0, 128, 255), (255, 64, 16)),
             [(0, 20, 0), (20, 20, 128), (40, 20, 255), (0, 0, 255), (20, 0, 64), (40, 0, 16)]),
        ):
            with self.subTest(columns=len(pixels[0])):
                self.source.write_bytes(png(pixels))
                result = self.cmd.relief_export_obj(self.source, self.target, **SCALE)
                vertices, faces = read_mesh(self.target)
                self.assertEqual(vertices, expected)
                self.assertEqual(result["vertex_count"], len(expected))
                self.assertEqual(result["triangle_count"], 2 * (len(pixels[0]) - 1))
                self.assertEqual(len(faces), result["triangle_count"])
                self.assertEqual(faces, ([(1, 3, 4), (1, 4, 2)] if len(pixels[0]) == 2 else
                                         [(1, 4, 5), (1, 5, 2), (2, 5, 6), (2, 6, 3)]))
                self.assertEqual(result["bytes_written"], self.target.stat().st_size)
                self.assertEqual(result["surface"], "open")
                edges = {}
                for indices in faces:
                    self.assertTrue(all(1 <= v <= len(vertices) for v in indices))
                    (ax, ay, _), (bx, by, _), (cx, cy, _) = (vertices[v - 1] for v in indices)
                    self.assertGreater((bx - ax) * (cy - ay) - (by - ay) * (cx - ax), 0)
                    for start, end in zip(indices, (*indices[1:], indices[0]), strict=True):
                        key = tuple(sorted((start, end)))
                        edges[key] = edges.get(key, 0) + 1
                self.assertEqual(sum(n == 1 for n in edges.values()), 2 * len(pixels[0]))
                self.assertFalse(any(n > 2 for n in edges.values()))
                self.target.unlink()

    def test_failures_do_not_overwrite_or_leave_partial_files(self):
        c = self.cmd
        before = (c.guard(), c.document.drawing)
        self.target.write_bytes(b"keep me")
        args = dict(path=self.source.name, output_path=self.target.name, **SCALE)
        for patch_values, code in (
            ({}, "RELIEF_OBJ_EXISTS"),
            ({"output_path": "../escape.obj"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"path": "../outside.png"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"output_path": self.source.name}, "INVALID_RELIEF_OBJ_PATH"),
            ({"output_path": "absent/mesh.obj"}, "RELIEF_OBJ_IO"),
            ({"output_path": "invalid-scale.obj", "width_mm": 0.0}, "INVALID_RELIEF_SCALE"),
        ):
            with self.subTest(patch=patch_values):
                with self.assertRaises(WorkbenchError) as error:
                    c.call_local("relief_export_obj", args | patch_values, self.root)
                self.assertEqual(error.exception.code, code)
        with patch("engraving.relief.os.link", side_effect=OSError("fixture publication failure")):
            with self.assertRaises(WorkbenchError) as error:
                c.call_local("relief_export_obj", args | {"output_path": "failed.obj"}, self.root)
            self.assertEqual(error.exception.code, "RELIEF_OBJ_IO")
        self.assertEqual(set(self.root.iterdir()), {self.source, self.target})
        self.assertEqual(set(self.base.iterdir()), {self.root})
        self.assertEqual(self.source.read_bytes(), png(((0, 255), (128, 64))))
        self.assertEqual(self.target.read_bytes(), b"keep me")
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_existing_hard_link_keeps_both_names_and_content(self):
        original = self.root / "existing.obj"
        payload = b"# preserve both hard-linked names"
        original.write_bytes(payload)
        self.target.hardlink_to(original)
        identity = original.stat()
        before = (self.cmd.guard(), self.cmd.document.drawing)

        with self.assertRaises(WorkbenchError) as error:
            self.cmd.call_local("relief_export_obj",
                                dict(path=self.source.name, output_path=self.target.name, **SCALE), self.root)

        self.assertEqual(error.exception.code, "RELIEF_OBJ_EXISTS")
        self.assertTrue(self.target.samefile(original))
        self.assertEqual(self.target.stat().st_ino, identity.st_ino)
        self.assertEqual(self.target.read_bytes(), payload)
        self.assertEqual(original.read_bytes(), payload)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.target, original})
        self.assertEqual((self.cmd.guard(), self.cmd.document.drawing), before)

    def test_symlink_cannot_redirect_export(self):
        outside = self.base / "new.obj"
        try:
            self.target.symlink_to(outside)
            (self.root / "alias").symlink_to(self.base, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        for target, code in (("surface.obj", "RELIEF_OBJ_EXISTS"), ("alias/new.obj", "PATH_OUTSIDE_WORKSPACE")):
            with self.assertRaises(WorkbenchError) as error:
                self.cmd.call_local("relief_export_obj", dict(path=self.source.name, output_path=target, **SCALE), self.root)
            self.assertEqual(error.exception.code, code)
            self.assertFalse(outside.exists())

    def test_mcp_and_desktop_export_identical_obj_without_editing_project(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        try:
            c = window.commands
            c.create_line((0, 0), (10, 10), **c.guard())
            before = (c.guard(), c.document.drawing)

            async def request():
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                           {"ok": True, "result": c.call_local(tool, args, ws)}):
                    response = await make_server(self.root).call_tool("relief_export_obj", {
                        "path": self.source.name, "output_path": self.target.name, **SCALE})
                    return response.structured_content["result"]

            result = asyncio.run(request())
            self.assertEqual(result["triangle_count"], 2)
            desktop_file = self.root / "desktop.obj"
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.source), "PNG (*.png)")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕导出 OBJ")).trigger()
            dialog = window._operation_form
            for name, value in SCALE.items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            button = next(w for w in dialog.findChildren(QPushButton) if w.text() == "导出 OBJ")
            with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
                button.click()
            self.assertFalse(desktop_file.exists())
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(desktop_file), "OBJ")):
                button.click()
                summary = dialog.findChild(QLabel, "reliefHeightSummary")
                self.assertIn("4 顶点 / 2 三角面", summary.text())
                self.assertEqual(desktop_file.read_bytes(), self.target.read_bytes())
                button.click()
                self.assertIn("不会覆盖", summary.text())
            self.assertEqual((c.guard(), c.document.drawing), before)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
