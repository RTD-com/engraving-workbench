"""S07 synthetic project provenance checks. No production source files or devices."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QPlainTextEdit, QPushButton

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import Document, Drawing, DrawingGroup, Entity, WorkbenchError
from engraving.geometry import BezierPath, Line
from engraving.jdp_project_source_panel import MENU_TITLE, PAGE
from engraving.mcp_bridge import make_server
from test_project_metadata import legacy, write
from test_s07_jdp_sections import sample

TOOL = "inspect_project_jdp_sources"


def archive_drawing(size=3):
    # Specimen of already imported metadata. Source membership order deliberately
    # differs from entity order; a geometry twin and a foreign group stay unrelated.
    items = tuple(Entity(f"edge-{i}", Line((0, 0), (4, 0))) for i in range(size))
    drawing = Drawing(entities=items).with_import_source("jdp", "mm", "known_format")
    ids = tuple(e.id for e in items)
    jdp = replace(drawing.sources[0], id="saved-instance", entity_ids=ids[::-1])
    other = replace(jdp, kind="dxf", id="not-jdp", entity_ids=("twin",))
    return replace(drawing, entities=(*items, Entity("twin", items[0].geometry)),
                   sources=(other, jdp), groups=(DrawingGroup("g0", "父组", (), None),
                       DrawingGroup("g1", "直接组", (ids[-1],), "g0"),
                       DrawingGroup("alien", "JDP", ("twin",), None)))


class SavedJdpSourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.c = Commands()

    def read(self, **params):
        return self.c.call_local(TOOL, {**self.c.guard(), **params}, self.root)

    def test_synthetic_design_only_then_reopen_without_original_never_reconstructs_omissions(self):
        source = self.root / "public-synthetic.jdp"
        source.write_bytes(sample()[0])
        receipt = self.c.import_jdp_design_only(source, **self.c.guard())["jdp_import"]
        self.assertEqual((receipt["omitted_relief_count"], receipt["omitted_recorded_path_count"]), (1, 1))
        old = self.c.guard()
        project = self.root / "renamed.cad.json"
        self.c.save_project_as(project, **old)
        self.assertEqual(json.loads(project.read_bytes())["schema_version"], 4)
        source.unlink()
        original_bytes = project.read_bytes()
        self.c.open_project(project, **old)
        drawing = self.c.document.drawing
        key = drawing.sources[0].id
        self.c.select_entities([drawing.entities[1].id])
        context = self.c.get_document(), self.c.document.selection, self.c.document.selection_epoch
        with patch("pathlib.Path.open", side_effect=AssertionError("must not read a file")):
            summary = self.read()
            details = self.read(source_id=key)
        self.assertEqual([s["source_id"] for s in summary["sources"]], [key])
        self.assertEqual(summary["sources"][0]["current_member_count"], 5)
        self.assertEqual([r["entity_id"] for r in details["members"]], list(drawing.sources[0].entity_ids))
        self.assertEqual(details["members"][1]["current_direct_group"]["parent_id"], drawing.groups[0].id)
        self.assertIsNone(details["members"][-1]["current_direct_group"])
        self.assertEqual(details["history"], {"status": "not_recorded_in_source_row", "import_mode": None,
                         "original_file_identity": None, "original_member_count": None,
                         "omitted_relief_count": None, "omitted_recorded_path_count": None})
        self.assertEqual(context, (self.c.get_document(), self.c.document.selection, self.c.document.selection_epoch))
        self.assertEqual(project.read_bytes(), original_bytes)
        with self.assertRaisesRegex(WorkbenchError, "工程或版本已变化"):
            self.c.call_local(TOOL, old, self.root)

    def test_saved_source_order_current_groups_edit_delete_undo_and_exact_kind_only(self):
        self.c.document = Document(archive_drawing(), source_path=self.root / "fake.jdp")
        g = self.c.guard()
        first = self.read(source_id="saved-instance", limit=2)
        self.assertEqual((first["total"], first["next_offset"]), (3, 2))
        self.assertEqual([i["entity_id"] for i in first["members"]], ["edge-2", "edge-1"])
        self.assertEqual(first["members"][0]["current_direct_group"],
                         {"id": "g1", "name": "直接组", "parent_id": "g0"})
        self.assertEqual(self.read(source_id="saved-instance", offset=2)["members"][0]["entity_id"], "edge-0")
        self.assertNotIn("twin", str(first["members"]))
        doc = self.c.document
        drawing = doc.drawing
        doc.edit(replace(drawing, entities=drawing.entities[1:],
                         groups=(drawing.groups[0], replace(drawing.groups[1], name="改组"), drawing.groups[2])))
        changed = self.read(source_id="saved-instance")
        self.assertEqual(changed["total"], 2)
        self.assertEqual(changed["members"][0]["current_direct_group"]["name"], "改组")
        self.assertIsNone(changed["history"]["original_member_count"])
        doc.undo()
        self.assertEqual(self.read(source_id="saved-instance")["total"], 3)
        with self.assertRaisesRegex(WorkbenchError, "工程或版本已变化"):
            self.c.call_local(TOOL, g, self.root)
        for params in ({"source_id": "not-jdp"}, {"source_id": "not-there"}, {"source_id": False},
                       {"offset": True}, {"limit": True}, {"limit": 0}, {"limit": 101}, {"offset": -1}):
            with self.subTest(params=params), self.assertRaises(WorkbenchError):
                self.read(**params)
        self.assertEqual(self.read(source_id="saved-instance", offset=10**50)["members"], [])
        self.assertEqual(self.read(offset=10**50)["sources"], [])

    def test_legacy_no_source_is_not_proof_and_duplicates_never_infer_a_source(self):
        filename = self.root / "jdp-source.jdp.cad.json"
        write(filename, legacy(2))
        self.c.open_project(filename, **self.c.guard())
        self.assertEqual(self.read()["sources"], [])
        self.assertIsNone(self.read()["history"]["original_file_identity"])
        drawing = archive_drawing()
        dxf = replace(drawing.sources[0], entity_ids=())
        first = replace(drawing.sources[1], id="second-alphabetically", entity_ids=())
        second = replace(first, id="first-alphabetically", entity_ids=("edge-2",))
        self.c.document = Document(replace(drawing, sources=(first, dxf, second)))
        a, b = self.read(limit=1), self.read(offset=1, limit=1)
        self.assertEqual(([s["source_id"] for s in a["sources"]], a["next_offset"]), ([first.id], 1))
        self.assertEqual(([s["source_id"] for s in b["sources"]], b["next_offset"]), ([second.id], None))
        self.assertEqual(self.read(source_id=first.id)["members"], [])
        self.assertIsNone(self.read(source_id=first.id)["history"]["original_member_count"])

    def test_v5_reopen_retains_actual_curve_id_without_implying_any_original_data(self):
        points = ((1, 2), (2, 5), (6, 4), (8, 2))
        drawing = Drawing(entities=(Entity("curve-id", BezierPath(points)),)).with_import_source(
            "jdp", "mm", "known_format")
        self.c.document = Document(drawing)
        path = self.root / "curve.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 5)
        self.c.open_project(path, **self.c.guard())
        members = self.read(source_id=drawing.sources[0].id)["members"]
        self.assertEqual([(m["entity_id"], m["type"]) for m in members], [("curve-id", "BEZIERPATH")])
        self.assertEqual(self.c.document.drawing.entities[0].geometry.points, points)

    def test_r12_source_never_reclassified_as_jdp_after_reopen(self):
        import ezdxf
        source = self.root / "looks-like-jdp.dxf"
        drawing = ezdxf.new("R12")
        drawing.modelspace().add_line((1, 2), (3, 4))
        drawing.saveas(source)
        self.c.import_dxf(source, source_unit="mm", **self.c.guard())
        path = self.root / "jdp-in-file-name.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        self.c.open_project(path, **self.c.guard())
        self.assertEqual(self.read()["sources"], [])
        with self.assertRaises(WorkbenchError) as caught:
            self.read(source_id=self.c.document.drawing.sources[0].id)
        self.assertEqual(caught.exception.code, "UNKNOWN_JDP_SOURCE")

    @unittest.skipUnless(Path(__file__).with_name("test_s21_project_r12_trace_plan.py").is_file(),
                         "S21 traced R12 projects (v23) are not available yet")
    def test_v23_r12_source_never_reclassified_as_jdp_after_reopen(self):
        import test_s21_project_r12_trace_plan as r12

        helper = r12.ProjectR12TraceTests()
        self.addCleanup(helper.doCleanups)
        h = helper.example()
        helper.accepted(h)
        path = self.root / "jdp-in-file-name.cad.json"
        h.c.save_project_as(path, **h.c.guard())
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 23)
        self.c.open_project(path, **self.c.guard())
        self.assertEqual(self.read()["sources"], [])
        with self.assertRaises(WorkbenchError) as caught:
            self.read(source_id=self.c.document.drawing.r12_source_index.source_id)
        self.assertEqual(caught.exception.code, "UNKNOWN_JDP_SOURCE")

    def test_document_replaced_during_read_does_not_return_old_members(self):
        from engraving import jdp_project_source

        self.c.document = Document(archive_drawing())
        inspect = jdp_project_source.inspect
        def replaced(*args):
            result = inspect(*args)
            self.c.document = Document(archive_drawing())
            return result
        with patch.object(jdp_project_source, "inspect", side_effect=replaced), self.assertRaises(WorkbenchError) as caught:
            self.read(source_id="saved-instance")
        self.assertEqual(caught.exception.code, "STALE_DOCUMENT")

    def test_registered_mcp_same_result_and_rejects_mistyped_or_unrequested_fields(self):
        self.c.document = Document(archive_drawing())
        args = {**self.c.guard(), "source_id": "saved-instance", "offset": 1, "limit": 1}
        expected = self.read(**args)
        def dispatch(workspace, name, params):
            return {"ok": True, "result": self.c.call_local(name, params, workspace)}
        async def check():
            server = make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                reply = await server.call_tool(TOOL, args)
                self.assertEqual(reply.structured_content["result"], expected)
                for extra in ({"limit": True}, {"offset": -1}, {"path": "unrelated.jdp"}, {"select": True}):
                    with self.subTest(extra=extra), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, args | extra)
        asyncio.run(check())

    def test_offscreen_menu_requires_choice_paginates_keeps_selection_and_expires(self):
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        c = window.commands
        c.document = Document(archive_drawing(PAGE + 2))
        c._changed()
        c.select_entities(["edge-0"])
        before = c.get_document(), c.document.selection, c.document.selection_epoch
        action = next(a for a in window.actions() if a.text() == MENU_TITLE)
        action.trigger()
        dialog = window.findChild(QDialog, "projectJdpSourcesDialog")
        choice = dialog.findChild(QComboBox, "projectJdpSourceChoice")
        report = dialog.findChild(QPlainTextEdit, "projectJdpSourceReport")
        nxt = dialog.findChild(QPushButton, "projectJdpNextMembers")
        prev = dialog.findChild(QPushButton, "projectJdpPreviousMembers")
        self.assertEqual((choice.count(), choice.currentIndex()), (1, -1))
        self.assertIn("未记录不等于 0", report.toPlainText())
        self.assertTrue(report.isReadOnly())
        choice.setCurrentIndex(0)
        self.assertIn(f"edge-{PAGE+1} · LINE", report.toPlainText())
        self.assertTrue(nxt.isEnabled())
        nxt.click()
        self.assertTrue(prev.isEnabled())
        self.assertFalse(nxt.isEnabled())
        self.assertIn("edge-0 · LINE", report.toPlainText())
        self.assertNotIn("twin", report.toPlainText())
        self.assertEqual(before, (c.get_document(), c.document.selection, c.document.selection_epoch))
        c.select_entities(["twin"])
        self.assertIn("edge-0 · LINE", report.toPlainText())  # independent of unrelated selection
        c.document = Document(archive_drawing())
        c._changed()
        self.assertIn("工程或版本已变化", report.toPlainText())
        self.assertNotIn("edge-", report.toPlainText())
        self.assertEqual(choice.count(), 0)
        self.assertFalse(prev.isEnabled())
        dialog.reject()
