"""Independently read generated R12 references; never open original JDP files."""

from hashlib import sha256
import json
from math import atan, cos, dist, hypot, pi, sin, tan
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import ezdxf

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "make_jdp_curve_references.py"
FILENAMES = {"straight-control.dxf", "open-curve.dxf", "closed-curve.dxf", "reference.json", "observation-template.json"}


def measure(entities):
    """Reconstruct real arcs from on-disk vertex bulges, without product geometry code."""
    point = lambda p: (p.x, p.y)
    entity, = entities
    if entity.dxftype() == "LINE":
        start, end = point(entity.dxf.start), point(entity.dxf.end)
        midpoint = tuple((a + b) / 2 for a, b in zip(start, end, strict=True))
        return [start, midpoint, end], dist(start, end), None

    vertices = entity.vertices
    sections = list(zip(vertices, vertices[1:]))
    if entity.is_closed:
        sections.append((vertices[-1], vertices[0]))
    samples, length, area = [], 0.0, 0.0
    for a, b in sections:
        x, y = point(a.dxf.location)
        xx, yy = point(b.dxf.location)
        dx, dy = xx - x, yy - y
        chord = hypot(dx, dy)
        bulge = a.dxf.bulge
        length += chord if not bulge else 0
        area += (x * yy - xx * y) / 2
        samples.append((x, y))
        if bulge:
            sweep = 4 * atan(bulge)
            offset = chord / (2 * tan(sweep / 2))
            cx, cy = (x + xx) / 2 - dy * offset / chord, (y + yy) / 2 + dx * offset / chord
            radius = hypot(x - cx, y - cy)
            for i in range(1, 17):
                angle = sweep * i / 16
                samples.append((cx + (x - cx) * cos(angle) - (y - cy) * sin(angle),
                                cy + (x - cx) * sin(angle) + (y - cy) * cos(angle)))
            length += radius * abs(sweep)
            area += radius**2 * (sweep - sin(sweep)) / 2
    samples.append(point(sections[-1][1].dxf.location))
    return samples, length, area if entity.is_closed else None


class JdpCurveReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve()
        self.target = self.parent / "curve reference"

    def run_generator(self, path):
        return subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, timeout=30)

    def test_cli_and_independent_readback_preserve_metrics_and_closed_flag(self):
        result = self.run_generator(self.target)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual({p.name for p in self.target.iterdir()}, FILENAMES)
        ref = json.loads((self.target / "reference.json").read_text(encoding="utf-8"))
        self.assertEqual((ref["schema_version"], ref["source_unit"], ref["source"]), (1, "mm", "synthetic_geometry_reference"))
        template = json.loads((self.target / "observation-template.json").read_text(encoding="utf-8"))
        self.assertEqual(template["status"], "awaiting_original_observation")
        self.assertEqual([x["case_id"] for x in template["captures"]], ["straight-control", "open-curve", "closed-curve"])
        self.assertTrue(all(row["native_file"] is None and row["exchange_file"] is None
                            and row["observed"]["closed"] is None for row in template["captures"]))

        read_polylines = []
        expected = (
            ("straight-control", "LINE", False, (25, 5), 30, None),
            ("open-curve", "POLYLINE", False, (25, 20), 15 * pi, None),
            ("closed-curve", "POLYLINE", True, (25, 20), 15 * pi + 30, 112.5 * pi),
        )
        for row, (name, kind, closed, checkpoint, amount, area) in zip(ref["references"], expected, strict=True):
            with self.subTest(case=name):
                self.assertEqual((row["case_id"], row["file"], row["closed"]), (name, f"{name}.dxf", closed))
                path = self.target / row["file"]
                self.assertEqual(row["sha256"], sha256(path.read_bytes()).hexdigest())
                doc = ezdxf.readfile(path)
                self.assertEqual((doc.dxfversion, ref["dxf_version"]), ("AC1009", "AC1009"))
                self.assertFalse(doc.audit().errors)
                self.assertEqual(doc.units, 0)
                obj, = doc.modelspace()
                self.assertEqual((obj.dxftype(), obj.dxf.layer), (kind, "0"))
                if kind == "POLYLINE":
                    self.assertEqual(obj.is_closed, closed)
                    self.assertEqual(len(obj.vertices), 3)
                    read_polylines.append([(tuple(v.dxf.location), v.dxf.bulge) for v in obj.vertices])
                points, length, enclosed_area = measure([obj])
                self.assertEqual(points[0], (40, 5))
                self.assertEqual(points[-1], (40, 5) if closed else (10, 5))
                self.assertEqual((row["start_mm"], row["end_mm"]), (list(points[0]), list(points[-1])))
                self.assertEqual(row["last_explicit_point_mm"], [10, 5])
                self.assertEqual(row["checkpoint_mm"], list(checkpoint))
                self.assertLess(min(dist(p, checkpoint) for p in points), 1e-8)
                x, y = zip(*points, strict=True)
                box = (min(x), min(y), max(x), max(y))
                for actual, independent, recorded in zip(box, (10, 5, 40, checkpoint[1]), row["bounds_mm"], strict=True):
                    self.assertAlmostEqual(actual, independent, places=8)
                    self.assertAlmostEqual(recorded, independent, places=8)
                self.assertAlmostEqual(length, amount, places=8)
                self.assertAlmostEqual(row["length_mm"], amount, places=8)
                self.assertEqual(enclosed_area is None, area is None)
                if area is None:
                    self.assertIsNone(row["area_mm2"])
                else:
                    self.assertAlmostEqual(enclosed_area, area, places=8)
                    self.assertAlmostEqual(row["area_mm2"], area, places=8)
        self.assertEqual(read_polylines[0], read_polylines[1])

    def test_existing_destination_is_refused_without_touching_contents(self):
        self.target.mkdir()
        current = self.target / "straight-control.dxf"
        current.write_bytes(b"earlier reference")
        result = self.run_generator(self.target)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"Refusing to overwrite", result.stderr)
        self.assertEqual({p.name for p in self.target.iterdir()}, {current.name})
        self.assertEqual(current.read_bytes(), b"earlier reference")
