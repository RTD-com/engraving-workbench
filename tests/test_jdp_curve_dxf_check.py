"""Drive the verifier as a read-only command against synthetic exchange files."""

import json
from math import pi, sqrt
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


class JdpCurveDxfCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.refs = self.root / "references"
        r = subprocess.run([sys.executable, str(SCRIPTS / "make_jdp_curve_references.py"), str(self.refs)],
                           capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace"))
        self.prior = self.root / "unrelated.cad.json"
        self.prior.write_bytes(b"untouched workbench project")

    def check(self, case, path, code, unit=None):
        before = {f.relative_to(self.root): f.read_bytes() for f in self.root.rglob("*") if f.is_file()}
        cmd = [sys.executable, str(SCRIPTS / "check_jdp_curve_dxf.py"), case, str(path)]
        if unit is not None:
            cmd += ["--source-unit", unit]
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        after = {f.relative_to(self.root): f.read_bytes() for f in self.root.rglob("*") if f.is_file()}
        self.assertEqual(after, before)
        return json.loads(result.stdout)

    def custom(self, filename, build, units=4):
        dxf = ezdxf.new("R2007", units=units)
        build(dxf.modelspace())
        path = self.root / filename
        dxf.saveas(path)
        return path

    def test_three_reference_cases_read_without_output_files(self):
        expected = (("straight-control", "LINE", False, 30, None),
                    ("open-curve", "POLYLINE", False, 15 * pi, None),
                    ("closed-curve", "POLYLINE", True, 15 * pi + 30, 112.5 * pi))
        for case, kind, closed, length, area in expected:
            with self.subTest(case=case):
                result = self.check(case, self.refs / f"{case}.dxf", 0, "mm")
                self.assertEqual((result["status"], result["match"]), ("match", True))
                self.assertEqual(result["scope"], "reference_measurements_only")
                self.assertEqual(result["entity_types"], [{"type": kind, "count": 1}])
                self.assertEqual(result["modelspace_count"], 1)
                self.assertEqual(result["source_units"]["source"], "explicit")
                self.assertEqual(result["source_units"]["scale_to_mm"], 1)
                self.assertTrue(all(result["checks"].values()))
                actual = result["actual"]
                self.assertIs(actual["closed"], closed)
                self.assertAlmostEqual(actual["length_mm"], length)
                self.assertAlmostEqual(actual["checkpoint_distance_mm"], 0)
                if area is None:
                    self.assertIsNone(actual["area_mm2"])
                else:
                    self.assertAlmostEqual(actual["area_mm2"], area)

    def test_no_unit_is_blocked_but_header_units_are_used_and_conflicts_fail(self):
        result = self.check("straight-control", self.refs / "straight-control.dxf", 2)
        self.assertEqual(result["error"]["code"], "UNIT_REQUIRED")
        self.assertNotIn("actual", result)
        inch = self.custom("inch.dxf", lambda m: m.add_line((40 / 25.4, 5 / 25.4), (10 / 25.4, 5 / 25.4)), units=1)
        result = self.check("straight-control", inch, 0)
        self.assertEqual(result["source_units"]["source"], "header")
        self.assertAlmostEqual(result["source_units"]["scale_to_mm"], 25.4)
        conflict = self.check("straight-control", inch, 2, "mm")
        self.assertEqual(conflict["error"]["code"], "UNIT_MISMATCH")
        self.assertNotIn("actual", conflict)

    def test_open_and_closed_not_equivalent_even_with_same_endpoints(self):
        for expected, file in (("closed-curve", "open-curve.dxf"), ("open-curve", "closed-curve.dxf")):
            with self.subTest(expected=expected):
                result = self.check(expected, self.refs / file, 1, "mm")
                self.assertFalse(result["checks"]["closed"])
                self.assertTrue(result["checks"]["bounds"])
                self.assertTrue(result["checks"]["checkpoint"])

        b = sqrt(2) - 1
        coincident = self.custom("unflagged.dxf", lambda m: m.add_lwpolyline(
            [(40, 5, b), (25, 20, b), (10, 5, 0), (40, 5, 0)], format="xyb", close=False))
        result = self.check("closed-curve", coincident, 1)
        self.assertEqual(result["actual"]["start_mm"], result["actual"]["end_mm"])
        self.assertTrue(result["checks"]["length"])
        self.assertFalse(result["actual"]["closed"])
        self.assertFalse(result["checks"]["closed"])

    def test_flattened_or_shifted_curve_fails_despite_valid_dxf(self):
        flat = self.check("open-curve", self.refs / "straight-control.dxf", 1, "mm")
        self.assertEqual(flat["status"], "mismatch")
        self.assertEqual(flat["actual"]["checkpoint_distance_mm"], 15)
        self.assertTrue(flat["checks"]["open_endpoints"])
        self.assertFalse(flat["checks"]["checkpoint"])
        self.assertFalse(flat["checks"]["bounds"])
        displaced = self.custom("shifted.dxf", lambda m: m.add_arc((25, 5.05), 15, 0, 180))
        result = self.check("open-curve", displaced, 1)
        self.assertAlmostEqual(result["actual"]["checkpoint_distance_mm"], 0.05)
        self.assertTrue(result["checks"]["length"])
        self.assertFalse(result["checks"]["checkpoint"])

    def test_scope_is_single_supported_shape_without_auto_join(self):
        path = self.custom("two.dxf", lambda m: (m.add_line((40, 5), (25, 5)), m.add_line((25, 5), (10, 5))))
        result = self.check("straight-control", path, 2)
        self.assertEqual(result["modelspace_count"], 2)
        self.assertEqual(result["error"]["code"], "REFERENCE_ENTITY_COUNT")
        unsupported = self.custom("nonplanar.dxf", lambda m: m.add_line((40, 5, 1), (10, 5, 1)))
        result = self.check("straight-control", unsupported, 2)
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("actual", result)
