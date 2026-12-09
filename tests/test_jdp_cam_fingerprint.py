"""A JDP round trip must preserve the source fingerprint without hiding edits."""

import json
from math import pi
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest

from engraving.cam import canonical_digest, geometry_fingerprint, serialized_shape
from engraving.commands import Commands
from test_jdp_plate_roundtrip import SOURCE, SPEC, synthesize_plate
from test_jdp_preflight import drawing


class JdpCamFingerprintTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name).resolve()
        self.c = Commands()
        self.saved = self.workspace / "saved.cad.json"

    def test_mixed_straight_and_true_arc_keep_geometry_and_hash(self):
        src = self.workspace / "mixed.jdp"
        line = pack("<HHffHffH", 1, 2, 0, 0, 0, 4, 0, 0)
        arc = pack("<H5f", 5, 4, 2, 2, -pi / 2, pi / 2)
        raw, _ = drawing([("MIXED", [(1, pack("<II", 0, 2) + line + arc)])])
        src.write_bytes(raw)

        self.c.import_jdp(src, **self.c.guard())
        before = list(self.c.document.drawing.entities)
        vertices = before[0].geometry.vertices
        self.assertEqual(len(vertices), 3)
        self.assertEqual(vertices[0].xy, (0, 0))
        self.assertEqual(vertices[0].bulge, 0)
        self.assertAlmostEqual(vertices[1].bulge, 1, places=6)
        for vertex, point in zip(vertices[1:], ((4, 0), (4, 4)), strict=True):
            self.assertAlmostEqual(vertex.x, point[0], places=6)
            self.assertAlmostEqual(vertex.y, point[1], places=6)

        self.c.save_project_as(self.saved, **self.c.guard())
        self.c.open_project(self.saved, **self.c.guard())
        after = list(self.c.document.drawing.entities)
        self.assertEqual(after, before)
        self.assertEqual(geometry_fingerprint(after), geometry_fingerprint(before))
        self.assertEqual(src.read_bytes(), raw)

    def test_legacy_source_hash_only_changes_after_explicit_refresh(self):
        originals = synthesize_plate(self.workspace)
        src = self.workspace / SOURCE
        self.c.import_jdp(src, **self.c.guard())
        selected = list(self.c.document.drawing.entities[:3])
        args = {"entity_ids": [e.id for e in selected], "spec": SPEC, **self.c.guard()}
        plan = self.c.cam_preview(**args)
        op_id = self.c.cam_commit(request_id="jdp-legacy", plan_hash=plan["plan_hash"], **args)["operation_id"]
        self.c.save_project_as(self.saved, **self.c.guard())

        data = json.loads(self.saved.read_text(encoding="utf-8"))
        shapes = [serialized_shape(e.geometry) | {"id": e.id} for e in selected]
        # Recreate the old pre-save hash for the closed straight JDP outline.
        for vertex in shapes[0]["vertices"]:
            vertex[2] = 0
        data["cam_operations"][0]["source_hash"] = canonical_digest(shapes)
        legacy_path = self.workspace / "legacy.cad.json"
        legacy_bytes = json.dumps(data, allow_nan=False).encode("utf-8")
        legacy_path.write_bytes(legacy_bytes)

        self.c.open_project(legacy_path, **self.c.guard())
        before = self.c.get_document()
        status = self.c.cam_get(self.c.document.id, op_id)
        self.assertTrue(status["stale"])
        self.assertIsNone(status["preview"])
        self.assertEqual(self.c.get_document(), before)

        refresh = self.c.cam_refresh_preview(op_id, **self.c.guard())
        self.assertEqual(refresh["preview"]["levels"], plan["levels"])
        self.assertEqual(self.c.get_document(), before)
        self.assertTrue(self.c.cam_refresh_commit(op_id, refresh_hash=refresh["refresh_hash"],
                                                  **self.c.guard())["changed"])
        restored = self.c.cam_get(self.c.document.id, op_id)
        self.assertEqual((restored["operation_id"], restored["stale"]), (op_id, False))
        self.assertEqual(restored["preview"]["levels"], plan["levels"])
        copy_path = self.workspace / "refreshed.cad.json"
        self.c.save_project_as(copy_path, **self.c.guard())
        self.c.open_project(copy_path, **self.c.guard())
        persisted = self.c.cam_get(self.c.document.id, op_id)
        self.assertFalse(persisted["stale"])
        self.assertEqual(persisted["preview"]["levels"], plan["levels"])
        self.assertEqual(src.read_bytes(), originals[SOURCE])
        self.assertEqual(legacy_path.read_bytes(), legacy_bytes)
