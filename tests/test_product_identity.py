"""Product identity across source runs, MCP, frozen runtime and native installer."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from engraving.desktop import WorkbenchWindow
from engraving.mcp_bridge import WorkbenchMCPServer
import test_a1_candidate as candidate


ROOT = Path(__file__).resolve().parents[1]
NAME = "森鑫墨琢 SenxinCraft"
ICON = "src/engraving/senxincraft.ico"


class Identity(TestCase):
    def test_qt_and_mcp_display(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            window = WorkbenchWindow(Path(tmp), installed_version="2.0.0")
            self.addCleanup(window.deleteLater)
            self.assertIn(NAME, window.windowTitle())
            self.assertEqual(WorkbenchMCPServer().name, NAME)
            icon = window.windowIcon()
            self.assertEqual(sorted(s.width() for s in icon.availableSizes()),
                             [16,20,24,32,40,48,64,96,128,256])
            self.assertFalse(icon.pixmap(32).isNull())

    def test_runtime_contains_exact_i4(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp).resolve() / "app.zip"
            candidate.core.build_package(ROOT, archive)
            payload = candidate.core.verify_package(archive, sha256(archive.read_bytes()).hexdigest()).payload
            self.assertIn(ICON, payload.keys())
            self.assertEqual(sha256(payload[ICON]).hexdigest(),
                             "1fbfbba5f0f361fcd3a0bd30c249b4fa40c71c273a546f578fc6ee7f216ea595")
            self.assertFalse(candidate.core._plain_path("src/engraving/unapproved.ico"))

    def test_windows_install_identity(self):
        engine = candidate.engine
        self.assertEqual(engine.APP, NAME)
        with patch.object(engine.WindowsHooks, "_known_folder", return_value=ROOT):
            self.assertEqual(engine.WindowsHooks().desktop(), ROOT / (NAME+".lnk"))
        setup = (ROOT/"installer/setup.iss").read_text("utf-8")
        self.assertIn("AppName="+NAME+"\n", setup)
        self.assertIn("SetupIconFile=app.ico", setup)
        native = (ROOT/"installer/native_launcher.cpp").read_text("utf-8")
        self.assertIn('SetDescription(L"'+NAME+'")', native)
        self.assertIn('SetIconLocation(target.c_str(), 0)', native)
