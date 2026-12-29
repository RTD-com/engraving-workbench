"""Original, deliberately asymmetric software-only fixtures; no original-product acceptance."""
import asyncio
from hashlib import sha256
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QPlainTextEdit

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import BezierPath
from engraving.mcp_bridge import make_server
from test_s06_open_bezier import POINTS, payload
from test_s07_jdp_sections import edge, framed, relief_payload


def drawing():
    single = pack("<II", 0, 1) + payload()
    mixed = pack("<II", 0, 2) + edge(-7)[1][8:] + payload()
    return framed([("Hardwood", [("folder", 17, [("small", 17, [("pathA", 1, single)]),
                                               ("edge", *edge(-19))])]),
                   ("Other", [("mixed", 1, mixed), ("unknown", 1, pack("<IIH", 0, 1, 909))]),
                   ("Reference", [("surface", 256, relief_payload()), ("existing", 19, "unknown")])])


class A204LayerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "original-synthetic.jdp"
        self.raw, self.pos = drawing()
        self.path.write_bytes(self.raw)
        self.c = Commands()
        self.key = sha256(self.raw).hexdigest()

    def browse(self, layer=None, address=None, **options):
        args = {"review_layers": True}
        if layer is not None:
            args.update(layer=layer, index_path=address, source_sha256=self.key)
        return self.c.inspect_jdp_sections(self.path, **(args | options))

    def test_catalog_identity_and_paging_do_not_validate_unselected_geometry(self):
        first = self.browse(limit=1)
        self.assertEqual(first["source_sha256"], self.key)
        self.assertEqual(first["next_offset"], 1)
        self.assertFalse(first["validates_whole_design"])
        self.assertTrue(first["rows"][0]["visible"])
        self.assertEqual(self.browse(offset=1, limit=1, source_sha256=self.key)["rows"][0]["layer"], "Other")
        with self.assertRaises(WorkbenchError):
            self.browse(offset=1)
        self.assertEqual(self.browse("Hardwood", [0])["rows"][0]["index_path"], [0, 0])

    def test_exact_group_path_to_an_open_cubic_keeps_source_order_shared_anchor_and_bounds(self):
        x = self.browse("Hardwood", [0, 0, 0])
        self.assertTrue(x["design_importable"])
        self.assertEqual(x["geometry_type"], "BEZIERPATH")
        self.assertEqual(x["record"]["object_offset"], self.pos["pathA"])
        self.assertEqual(x["rows"][0]["cubic_spans_mm"],
                         [[list(p) for p in POINTS[0:4]], [list(p) for p in POINTS[3:7]]])
        y = self.browse("Hardwood", [0, 1])
        self.assertTrue(y["design_importable"])
        self.assertEqual(y["curve_semantics"], "no_type3")
        self.assertEqual(y["rows"][0]["start_mm"], [-19, 4])

    def test_mixed_evidence_is_segment_local_not_permission_to_convert_to_a203_native_chain(self):
        p = self.browse("Other", [0], limit=1)
        self.assertFalse(p["design_importable"])
        self.assertTrue(p["segment_details_available"])
        self.assertEqual(p["next_offset"], 1)
        self.assertEqual(p["issue"]["issue_offset"], self.pos["mixed"] + 44 + len(edge(-7)[1][8:]))
        self.assertEqual(self.browse("Other", [0], offset=1, limit=1)["rows"][0]["segment_index"], 1)
        unknown = self.browse("Other", [1])
        self.assertFalse(unknown["segment_details_available"])
        self.assertNotIn("rows", unknown)
        self.assertEqual(unknown["segment_issue"]["issue_offset"], self.pos["unknown"] + 44)

    def test_second_structure_keeps_reversed_arc_angles_and_rejects_closed_cubic_guess(self):
        # A different layer order, no group tree, and opposite (decreasing) arc angles.
        raw, _ = framed([("Reverse", [("arc", 1, pack("<IIH5f", 0, 1, 5, 5, -3, 7, 1.5, 0.25)),
                                      ("sealed", 1, pack("<II", 1, 1) + payload())])])
        self.path.write_bytes(raw)
        self.key = sha256(raw).hexdigest()
        arc = self.browse("Reverse", [0])
        self.assertTrue(arc["design_importable"])
        self.assertEqual(arc["rows"][0]["angles_rad"], [1.5, 0.25])
        closed = self.browse("Reverse", [1])
        self.assertTrue(closed["closed"])
        self.assertFalse(closed["design_importable"])
        self.assertEqual(closed["curve_semantics"], "unverified")
        self.assertNotIn("cubic_spans_mm", closed["rows"][0])

    def test_selected_layer_import_preserves_group_structure_and_round_trip(self):
        before = self.c.document
        with self.assertRaises(WorkbenchError):
            self.c.import_jdp_design_only(self.path, **self.c.guard())
        self.assertIs(before, self.c.document)
        out = self.c.import_jdp_design_only(self.path, layer="Hardwood", source_sha256=self.key, **self.c.guard())
        info = out["jdp_import"]
        self.assertEqual((info["scope"], info["imported_planar_count"], info["omitted_other_planar_count"]),
                         ("one_design_layer_only", 2, 2))
        self.assertEqual((info["omitted_recorded_path_count"], info["omitted_relief_count"]), (1, 1))
        doc = self.c.document.drawing
        first, second = doc.entities
        self.assertIsInstance(first.geometry, BezierPath)
        self.assertEqual(first.geometry.points, POINTS)
        self.assertEqual(doc.groups[0].entity_ids, (second.id,))
        self.assertEqual(doc.groups[1].parent_id, doc.groups[0].id)
        self.assertFalse(doc.cam_operations)
        outpath = self.root / "kit.cad.json"
        self.c.save_project_as(outpath, **self.c.guard())
        self.c.open_project(outpath, **self.c.guard())
        self.assertEqual(self.c.document.drawing, doc)
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_entire_bad_selected_layer_fails_with_location_no_half_project(self):
        before = self.c.document
        with self.assertRaises(WorkbenchError) as caught:
            self.c.import_jdp_design_only(self.path, layer="Other", source_sha256=self.key, **self.c.guard())
        err = caught.exception
        self.assertEqual((err.source_layer, err.index_path, err.object_offset), ("Other", (0,), self.pos["mixed"]))
        self.assertIs(self.c.document, before)

    def test_bad_parent_in_another_layer_cannot_be_skipped_even_when_digest_matches(self):
        pack_into("<I", self.raw, self.pos["folder"] + 4, self.pos["folder"] + 8)
        self.path.write_bytes(self.raw)
        with self.assertRaises(WorkbenchError) as caught:
            self.c.import_jdp_design_only(self.path, layer="Other", source_sha256=sha256(self.raw).hexdigest(),
                                          **self.c.guard())
        self.assertEqual(caught.exception.code, "INVALID_FILE")
        self.assertEqual(caught.exception.index_path, (0,))
        self.assertEqual(caught.exception.offset, self.pos["folder"])
        self.assertFalse(self.c.document.drawing.entities)

    def test_invalid_value_within_proven_child_reports_nested_record_and_exact_field(self):
        start = self.pos["pathA"]
        pack_into("<f", self.raw, start + 48, float("nan"))
        self.path.write_bytes(self.raw)
        old_view = self.c.inspect_jdp_sections(self.path, offset=0, limit=1)
        issue = old_view["design_blockers"][0]
        self.assertEqual(issue["index_path"], [0, 0, 0])
        self.assertEqual((issue["object_offset"], issue["issue_offset"]), (start, start + 48))
        self.assertGreater(issue["end_exclusive"], start + 48)

    def test_nested_shape_invalidates_on_same_size_replacement(self):
        start = self.pos["edge"]
        pack_into("<f", self.raw, start + 48, 31.25)  # same frame length, changed starting X
        self.path.write_bytes(self.raw)
        with self.assertRaises(WorkbenchError) as lookup:
            self.browse("Hardwood", [0, 1])
        self.assertEqual(lookup.exception.code, "JDP_SOURCE_CHANGED")
        with self.assertRaises(WorkbenchError) as imp:
            self.c.import_jdp_design_only(self.path, layer="Hardwood", source_sha256=self.key, **self.c.guard())
        self.assertEqual(imp.exception.code, "JDP_SOURCE_CHANGED")
        self.assertFalse(self.c.document.drawing.entities)

    def test_reference_never_exposes_payload_or_enters_a_design_only_import(self):
        for k, role in enumerate(("relief_reference", "stored_path_reference")):
            row = self.browse("Reference", [k])
            self.assertTrue(row["reference_only"])
            self.assertFalse(row["design_importable"])
            self.assertEqual(row["record"]["role"], role)
            self.assertNotIn("rows", row)
            self.assertNotIn("geometry", row)
        with self.assertRaises(WorkbenchError) as exc:
            self.c.import_jdp_design_only(self.path, layer="Reference", source_sha256=self.key, **self.c.guard())
        self.assertEqual(exc.exception.code, "NO_JDP_DESIGN")

    def test_selectors_do_not_alias_or_follow_leaf_and_partial_args_are_rejected(self):
        for name, path in (("hardwood", []), ("Hardwood", [9]), ("Hardwood", [0, 1, 0]),
                           ("Hardwood", [True]), ("Hardwood", [-1]), ("Hardwood", [0]*34)):
            with self.subTest(name=name, path=path), self.assertRaises(WorkbenchError):
                self.browse(name, path)
        for kw in ({"layer": "Hardwood"}, {"source_sha256": self.key}, {"layer": "Hardwood", "source_sha256": ""}):
            with self.subTest(kw=kw), self.assertRaises(WorkbenchError):
                self.c.import_jdp_design_only(self.path, **self.c.guard(), **kw)

    def test_mcp_schema_dispatch_uses_same_guarded_read_and_import(self):
        async def run():
            server = make_server(self.root)
            def dispatch(workspace, name, params):
                return {"ok": True, "result": self.c.call_local(name, params, workspace)}
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                inp = {"path": self.path.name, "review_layers": True}
                catalog = (await server.call_tool("inspect_jdp_sections", inp)).structured_content["result"]
                opts = {"source_sha256": catalog["source_sha256"], "layer": "Hardwood"}
                obj = (await server.call_tool("inspect_jdp_sections", inp | opts | {"index_path": [0, 0, 0]}))
                self.assertTrue(obj.structured_content["result"]["design_importable"])
                ret = await server.call_tool("import_jdp_design_only", {"path": self.path.name} | opts | self.c.guard())
                self.assertEqual(ret.structured_content["result"]["jdp_import"]["scope"], "one_design_layer_only")
        asyncio.run(run())

    def test_desktop_actions_browse_cancel_and_explicit_import_do_not_implicitly_switch_modes(self):
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        def cleanup():
            w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
        self.addCleanup(cleanup)
        actions = {a.text(): a for a in w.actions()}
        before = w.commands.document
        def first(_w, _title, _msg, items, *args):
            return items[0], True
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "JDP")):
            with patch.object(QInputDialog, "getItem", side_effect=first):
                actions["按层核对 JDP 原始对象…"].trigger()
            report = w.findChild(QPlainTextEdit, "jdpDesignRecordReport")
            self.assertTrue(report.isReadOnly())
            self.assertIn("cubic_bezier", report.toPlainText())
            report.window().reject()
            self.assertIs(before, w.commands.document)
            with patch.object(QInputDialog, "getItem", return_value=("", False)):
                actions["JDP 5.21：只导入一个设计层…"].trigger()
            self.assertIs(before, w.commands.document)
            with patch.object(QInputDialog, "getItem", side_effect=first):
                actions["JDP 5.21：只导入一个设计层…"].trigger()
            self.assertIn("Hardwood", w.status.text())
            self.assertEqual(len(w.commands.document.drawing.entities), 2)
