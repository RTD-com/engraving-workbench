import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import ezdxf
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from engraving import storage
from engraving.document import Drawing, Entity, Layer, WorkbenchError
from engraving.geometry import Polyline, Line, combined_bounds


class LayerStorageTests(unittest.TestCase):
    def test_old_project_keeps_id_type_layer_and_default_state(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "旧项目.cad.json"
            path.write_text(json.dumps({
                "schema_version": 1,
                "units": "mm",
                "layers": [{"name": "0", "color": 7}, {"name": "轮廓", "color": 4}],
                "entities": [{
                    "id": "legacy-object", "type": "LINE", "layer": "轮廓", "color": 256,
                    "start": [1.25, -2], "end": [4, -2],
                }],
            }), encoding="utf-8")

            drawing = storage.read_project(path)
            self.assertEqual(drawing.entities, (Entity("legacy-object", Line((1.25, -2), (4, -2)), "轮廓"),))
            layer = drawing.layers[1]
            self.assertEqual((layer.name, layer.color, layer.off, layer.frozen, layer.locked, layer.visible),
                             ("轮廓", 4, False, False, False, True))

    def test_v2_retains_hidden_frozen_and_locked_layers(self):
        drawing = Drawing(
            (Layer("0"), Layer("轮廓", 4, off=True, frozen=True, locked=True)),
            (Entity("keep-id", Line((0, 0), (5, 0)), "轮廓", 3),),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "含图层.cad.json"
            storage.save_project(drawing, path)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["schema_version"], 2)
            self.assertEqual(storage.read_project(path), drawing)
            self.assertFalse(storage.read_project(path).layers[1].visible)

    def test_r12_roundtrip_retains_layer_state_and_geometry(self):
        drawing = Drawing(
            (Layer("0"), Layer("刀口", 6, off=True, frozen=True, locked=True)),
            (Entity("example", Line((0, 0), (10, 2)), "刀口", 256),),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "状态.dxf"
            storage.export_dxf(drawing, path)
            recovered = ezdxf.readfile(path)
            dxflayer = recovered.layers.get("刀口")
            self.assertEqual(recovered.dxfversion, "AC1009")
            self.assertEqual((dxflayer.color, dxflayer.is_off(), dxflayer.is_frozen(), dxflayer.is_locked()),
                             (6, True, True, True))
            result = storage.read_dxf(path, "mm", preserve_layer_state=True)
            self.assertIn(Layer("刀口", 6, off=True, frozen=True, locked=True), result.layers)
            self.assertEqual(result.entities[0].geometry, Line((0, 0), (10, 2)))
            self.assertEqual((result.entities[0].layer, result.entities[0].color), ("刀口", 256))
            with self.assertRaises(WorkbenchError) as failure:
                storage.read_dxf(path, "mm")
            self.assertEqual(failure.exception.code, "UNSUPPORTED_GEOMETRY")

    def test_layer_opt_in_does_not_reveal_individually_invisible_entities(self):
        source = ezdxf.new()
        source.modelspace().add_line((0, 0), (10, 2), dxfattribs={"invisible": 1})
        with TemporaryDirectory() as directory:
            path = Path(directory) / "隐藏实体.dxf"
            source.saveas(path)
            with self.assertRaises(WorkbenchError) as failure:
                storage.read_dxf(path, preserve_layer_state=True)
            self.assertEqual(failure.exception.code, "UNSUPPORTED_GEOMETRY")


class GlyphOutlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication(["workbench-test", "-platform", "offscreen"])
        cls.font_family = "Microsoft YaHei"
        if cls.font_family not in QFontDatabase.families():
            font_file = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
            if not font_file.is_file():
                raise unittest.SkipTest("所用的中英文字形测试字体需要 Windows 微软雅黑。")
            font_id = QFontDatabase.addApplicationFont(str(font_file))
            cls.addClassCleanup(QFontDatabase.removeApplicationFont, font_id)

    def test_letter_counter_is_a_distinct_closed_outline(self):
        from engraving.glyphs import text_contours

        outlines = text_contours("O", self.font_family, 20, (10, 15))
        self.assertEqual(len(outlines), 2)
        self.assertTrue(all(isinstance(outline, Polyline) and outline.closed for outline in outlines))
        areas = [sum(a.x * b.y - b.x * a.y for a, b in outline.segments()) / 2 for outline in outlines]
        self.assertLess(areas[0] * areas[1], 0)
        base = combined_bounds(outlines)
        shifted = combined_bounds(text_contours("O", self.font_family, 20, (-3, 8)))
        self.assertAlmostEqual(base.min_x - shifted.min_x, 13)
        self.assertAlmostEqual(base.max_y - shifted.max_y, 7)
        self.assertGreater(base.max_y, 29)
        self.assertGreater(base.width, 10)

    def test_chinese_and_latin_outlines_roundtrip_through_r12(self):
        from engraving.glyphs import text_contours

        contours = text_contours("O 中", self.font_family, 10, (0, 0))
        self.assertGreater(len(contours), 2)
        self.assertGreater(combined_bounds(contours).max_x, 15)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "字形轮廓.dxf"
            storage.export_dxf(Drawing(entities=tuple(Entity(str(i), g) for i, g in enumerate(contours))), path)
            self.assertEqual(tuple(item.geometry for item in storage.read_dxf(path, "mm").entities), contours)

    def test_requested_font_reports_a_missing_glyph(self):
        from engraving.glyphs import text_contours

        with self.assertRaisesRegex(ValueError, r"U\+10FFFF"):
            text_contours("O\U0010ffff", self.font_family, 10, (0, 0))

    def test_unknown_font_does_not_substitute_another_family(self):
        from engraving.glyphs import text_contours

        with self.assertRaisesRegex(ValueError, "字体"):
            text_contours("O", "Workbench No Such Font Family", 10, (0, 0))

    @unittest.skipUnless(sys.platform == "win32", "原生 Windows 字体后端。")
    def test_native_font_keeps_the_advance_of_a_space_without_drawing_it(self):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", """
from PySide6.QtWidgets import QApplication
from engraving.geometry import combined_bounds
from engraving.glyphs import text_contours

app = QApplication(["workbench-font-test", "-platform", "windows"])
compact = text_contours("OO", "Microsoft YaHei", 20, (0, 0))
spaced = text_contours("O O", "Microsoft YaHei", 20, (0, 0))
print(f"{len(spaced)},{combined_bounds(spaced).width - combined_bounds(compact).width}")
"""],
            capture_output=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        count, spacing = result.stdout.strip().split(",")
        self.assertEqual(int(count), 4)
        self.assertGreater(float(spacing), 5)
