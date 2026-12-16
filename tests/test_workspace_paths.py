"""Use a syntactically noncanonical workspace without changing its trust boundary."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_ai_2d_roundtrip import write_plate
from test_relief import png
from test_relief_obj import SCALE


class WorkspacePathTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.base / "project"
        (self.root / "sub").mkdir(parents=True)
        self.alias = self.root / "sub" / ".."
        self.height = self.root / "height.png"
        self.height.write_bytes(png(((0, 255), (128, 64))))
        self.dxf = self.root / "plate.dxf"
        write_plate(self.dxf)
        self.c = Commands()

    def test_same_project_alias_for_preview_section_preflight_import_export_and_save(self):
        c = self.c
        before = c.get_document()
        for path in (self.height.name, str(self.height), "sub/../height.png"):
            with self.subTest(path=path):
                r = c.call_local("relief_preview", {"path": path, **SCALE}, self.alias)
                self.assertEqual(r, c.relief_preview(self.height, **SCALE))
        args = {"path": self.height.name, **SCALE, "start_mm": [0, 20], "end_mm": [40, 0], "sample_count": 5}
        self.assertEqual(c.call_local("relief_section", args, self.alias),
                         c.relief_section(self.height, **{k: v for k, v in args.items() if k != "path"}))
        self.assertTrue(c.call_local("preflight_dxf", {"path": self.dxf.name, "source_unit": "mm"},
                                     self.alias)["ready_to_import"])
        self.assertEqual(c.get_document(), before)
        self.assertEqual(c.call_local("import_dxf", {"path": self.dxf.name, "source_unit": "mm", **c.guard()},
                                      self.alias)["entity_count"], 5)
        c.call_local("export_dxf", {"path": "sub/../result.dxf", **c.guard()}, self.alias)
        c.call_local("save_project_as", {"path": "result.cad.json", **c.guard()}, self.alias)
        self.assertTrue((self.root / "result.dxf").is_file())
        self.assertTrue((self.root / "result.cad.json").is_file())

    def test_sibling_inputs_and_outputs_are_rejected(self):
        c = self.c
        outside = self.base / "sibling"
        outside.mkdir()
        before = c.get_document()
        for name, params in (
            ("relief_preview", {"path": str(outside / "height.png"), **SCALE}),
            ("preflight_dxf", {"path": "../sibling/plate.dxf"}),
            ("export_dxf", {"path": "../sibling/test.dxf", **c.guard()}),
            ("relief_export_obj", {"path": self.height.name, "output_path": "../sibling/surface.obj", **SCALE}),
        ):
            with self.subTest(name=name), self.assertRaises(WorkbenchError) as raised:
                c.call_local(name, params, self.alias)
            self.assertEqual(raised.exception.code, "PATH_OUTSIDE_WORKSPACE")
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(c.get_document(), before)

    def test_project_symlink_alias_is_valid_but_outside_links_are_not(self):
        c = self.c
        link = self.base / "workspace-link"
        outside = self.base / "outside"
        outside.mkdir()
        (outside / self.height.name).write_bytes(self.height.read_bytes())
        try:
            link.symlink_to(self.root, target_is_directory=True)
            (self.root / "external-link").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")
        self.assertEqual(c.call_local("relief_preview", {"path": self.height.name, **SCALE}, link),
                         c.relief_preview(self.height, **SCALE))
        for name, params in (
            ("relief_preview", {"path": "external-link/height.png", **SCALE}),
            ("export_dxf", {"path": "external-link/blocked.dxf", **c.guard()}),
            ("relief_export_obj", {"path": self.height.name, "output_path": "external-link/blocked.obj", **SCALE}),
        ):
            with self.subTest(name=name), self.assertRaises(WorkbenchError) as raised:
                c.call_local(name, params, link)
            self.assertEqual(raised.exception.code, "PATH_OUTSIDE_WORKSPACE")
        self.assertEqual([p.name for p in outside.iterdir()], [self.height.name])
