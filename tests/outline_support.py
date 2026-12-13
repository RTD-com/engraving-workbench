"""Shared Qt font setup for straight and circular outline tests."""
import os
from pathlib import Path
import sys
import unittest


class OutlineTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])
        families = set(QFontDatabase.families())
        if not families and sys.platform == "win32":
            # Qt offscreen may not enumerate installed Windows fonts.
            for name in ("arial.ttf", "msyh.ttc"):
                path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name
                if path.is_file():
                    font_id = QFontDatabase.addApplicationFont(str(path))
                    if font_id >= 0:
                        cls.addClassCleanup(QFontDatabase.removeApplicationFont, font_id)
                        families.update(QFontDatabase.applicationFontFamilies(font_id))
                        break
        cls.family = next((font for font in ("DejaVu Sans", "Arial", "Liberation Sans", "Microsoft YaHei")
                           if font in families), None)
        if cls.family is None:
            raise unittest.SkipTest("需要 DejaVu Sans、Arial、Liberation Sans 或微软雅黑测试字体。")
