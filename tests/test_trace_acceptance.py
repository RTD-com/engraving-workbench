from hashlib import sha256
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fixture_support import NATIVE_JDP_EVIDENCE, require_local_fixtures

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPen

from engraving.storage import read_dxf


WORKBENCH = Path(__file__).resolve().parents[1]
SCRIPT = WORKBENCH / "scripts" / "acceptance_image_trace.py"


class TraceAcceptanceTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPT), *map(str, args)],
                              capture_output=True, encoding="utf-8", timeout=30)

    def test_manually_reviewed_roles_can_be_replayed_without_complete_geometry_truth(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            image = QImage(90, 60, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.white)
            painter = QPainter(image)
            painter.setPen(QPen(Qt.GlobalColor.black, 1))
            painter.drawLine(10, 15, 65, 15)
            painter.drawLine(20, 40, 50, 40)
            painter.end()
            self.assertTrue(image.save(str(root / "image.png")))
            case = {"id": "reviewed", "mode": "diagnostic", "image": "image.png",
                    "calibration": {"p0_px": [10, 15], "p1_px": [65, 15], "length_mm": 55},
                    "role_overrides": {"p1": "body", "p2": "annotation"}}
            manifest = root / "cases.json"
            manifest.write_text(json.dumps({"cases": [case]}), encoding="utf-8")
            result = self.run_cli("--cases", manifest, "--out", root / "output")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            out = root / "output" / "reviewed"
            self.assertTrue((out / "主体.dxf").is_file(), "已复核的角色未用于导出")
            self.assertEqual(len(read_dxf(out / "主体.dxf", "mm").entities), 1)
            self.assertEqual(len(read_dxf(out / "主体与标注.dxf", "mm").entities), 2)

    def test_batch_traces_a_real_image_and_checks_two_exports(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            image = QImage(110, 90, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.white)
            painter = QPainter(image)
            painter.setPen(QPen(Qt.GlobalColor.black, 1))
            painter.drawRect(QRectF(10, 20, 60, 40))
            painter.drawEllipse(QPointF(42, 38), 7, 7)
            painter.drawLine(QPointF(12, 72), QPointF(54, 72))
            painter.end()
            self.assertTrue(image.save(str(root / "image.png")))
            case = {
                "id": "small", "group": "holdout", "image": "image.png", "image_size_px": [110, 90],
                "line_width_px": 1, "calibration": {"p0_px": [10, 60], "p1_px": [70, 60], "length_mm": 6},
                "checks": [{"label": "height", "p0_px": [10, 60], "p1_px": [10, 20], "length_mm": 4}],
                "settings": {"threshold": 127, "tolerance_px": 0.85}, "max_error_mm": 0.25,
                "paths": [
                    {"id": "frame", "role": "body", "kind": "POLYLINE", "geometry": {
                        "vertices": [[0, 0], [6, 0], [6, 4], [0, 4]], "closed": True}},
                    {"id": "hole", "role": "body", "kind": "CIRCLE", "geometry": {
                        "center": [3.2, 2.2], "radius": 0.7}},
                    {"id": "note", "role": "annotation", "kind": "LINE", "geometry": {
                        "start": [0.2, -1.2], "end": [4.4, -1.2]}},
                ],
            }
            cases = root / "cases.json"
            cases.write_text(json.dumps({"cases": [case]}), encoding="utf-8")
            result = self.run_cli("--cases", cases, "--out", root / "output")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            output = root / "output" / "small"
            report = json.loads((output / "量测.json").read_text(encoding="utf-8"))
            self.assertTrue(report["passed"])
            self.assertEqual(report["calibration"]["checks"][0]["error_mm"], 0)
            self.assertTrue(report["repeat_consistent"])
            self.assertEqual(report["extraction"]["unmatched_expected"], [])
            self.assertLessEqual(report["fitting"]["against_truth"]["max_sampled_error_mm"], 0.25)
            self.assertEqual(len(read_dxf(output / "主体.dxf", "mm").entities), 2)
            self.assertEqual(len(read_dxf(output / "主体与标注.dxf", "mm").entities), 3)
            self.assertEqual(len({entity.layer for entity in read_dxf(output / "主体与标注.dxf", "mm").entities}), 2)
            self.assertTrue((output / "叠图.png").is_file())

            case["checks"][0]["length_mm"] = 5
            cases.write_text(json.dumps({"cases": [case]}), encoding="utf-8")
            bad = self.run_cli("--cases", cases, "--out", root / "bad")
            self.assertEqual(bad.returncode, 1, bad.stderr + bad.stdout)
            failed = json.loads((root / "bad" / "small" / "量测.json").read_text(encoding="utf-8"))
            self.assertFalse(failed["passed"])
            self.assertEqual(failed["calibration"]["checks"][0]["error_mm"], 1)

            case["checks"][0]["length_mm"] = 4
            case["role_error_limits_mm"] = {"body": 0.001}
            cases.write_text(json.dumps({"cases": [case]}), encoding="utf-8")
            result = self.run_cli("--cases", cases, "--out", root / "strict")
            self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
            strict = json.loads((root / "strict" / "small" / "量测.json").read_text(encoding="utf-8"))
            self.assertGreater(strict["fitting"]["against_truth"]["max_by_label_mm"]["body"], 0.001)

    def test_readback_checks_real_jdp_against_the_reference_dxf(self):
        dxf, jdp, blank = (NATIVE_JDP_EVIDENCE / name for name in ("mixed-input.dxf", "mixed-native.jdp", "blank.jdp"))
        require_local_fixtures(self, dxf, jdp, blank)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.json"
            reference.write_text(json.dumps({"id": "native-fixture", "exports": {"dual": {
                "sha256": sha256(dxf.read_bytes()).hexdigest()}}}), encoding="utf-8")
            result = self.run_cli("--verify-readback", dxf, jdp, "--reference", reference, "--out", root / "review")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            report = json.loads((root / "review" / "原版回读.json").read_text(encoding="utf-8"))
            self.assertEqual(report["geometry"]["matched_entities"], 5)
            self.assertLessEqual(report["geometry"]["max_sampled_error_mm"], 0.01)
            self.assertTrue(report["passed"], result.stderr + result.stdout)

            result = self.run_cli("--verify-readback", dxf, blank, "--reference", reference,
                                  "--out", root / "wrong")
            report = json.loads((root / "wrong" / "原版回读.json").read_text(encoding="utf-8"))
            self.assertFalse(report["passed"])
            self.assertEqual(len(report["geometry"]["unmatched_expected"]), 5)
            self.assertEqual(result.returncode, 1)

            bad_jdp = root / "truncated.jdp"
            bad_jdp.write_bytes(jdp.read_bytes()[:8])
            result = self.run_cli("--verify-readback", dxf, bad_jdp, "--reference", reference,
                                  "--out", root / "truncated")
            self.assertEqual(result.returncode, 1)
            failed_report = root / "truncated" / "原版回读.json"
            self.assertTrue(failed_report.is_file())
            self.assertEqual(json.loads(failed_report.read_text(encoding="utf-8"))["error_code"], "INVALID_FILE")
