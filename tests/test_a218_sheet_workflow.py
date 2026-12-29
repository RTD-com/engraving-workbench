"""A-218: ordinary synthetic DXF through public query/trial and genuine desktop-only approval."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from engraving import storage
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Document, Drawing, Entity, WorkbenchError
from engraving.geometry import Circle
from engraving.catalog_bridge import registered_catalog_tools
import test_a1_privacy as transport
from test_s10_r12_source_index import write_drawing


class SheetCommandsTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = write_drawing(self.root / "door.dxf")
        self.c = Commands()
        self.c.import_dxf(self.path, source_unit="mm", track_r12_source_ordinals=True, **self.c.guard())
        self.doc = self.c.document
        index = self.doc.drawing.r12_source_index
        self.binding = dict(source_id=index.source_id, source_sha256=index.source_sha256)
        self.ids = [e.id for e in self.doc.drawing.entities]

    def invoke(self, name, **args):
        return self.c.call_local(name, self.c.guard() | args, self.root)

    def request_role(self, ordinal, before, after, **args):
        return self.invoke("preview_sheet_role_resolution", ordinal=ordinal, expected_role=before, role=after,
                           selection_epoch=self.doc.selection_epoch, **(self.binding | args))

    def remove(self, *ids):
        self.doc.edit(replace(self.doc.drawing, entities=tuple(e for e in self.doc.drawing.entities if e.id not in ids)))

    def restore(self, ordinals, **args):
        return self.invoke("preview_sheet_restore", **(self.binding | dict(source_path=self.path.name,
                           ordinals=ordinals, selection_epoch=self.doc.selection_epoch) | args))

    def test_explicit_role_and_conflict_resolution_flow(self):
        self.c.select_entities([self.ids[0]])
        before = self.doc.drawing
        t = self.request_role(1, None, "on_line")
        self.assertIs(before, self.doc.drawing)
        self.assertEqual(t, self.c.review_sheet_preview())
        token = t["sheet_preview_id"]
        self.assertNotIn("source_path", t)
        self.c._confirm_sheet_preview(token, workspace=self.root)
        self.assertEqual(dict(self.doc.drawing.contour_roles)[self.ids[0]], "on_line")
        review = self.invoke("review_sheet_inventory", **self.binding, category="conflict",
                             proposals=[{"ordinal":1, "role":"ignore"}])
        self.assertEqual([r["ordinal"] for r in review["rows"]], [1])
        with self.assertRaises(WorkbenchError):
            self.request_role(1,None,"ignore")  # must name the prior role
        t = self.request_role(1,"on_line","ignore")
        self.assertEqual(t["rows"][0]["before_role"], "on_line")
        self.c._confirm_sheet_preview(t["sheet_preview_id"], workspace=self.root)
        self.assertEqual(self.doc.drawing.entities, before.entities)
        self.c.undo(**self.c.guard())
        self.assertEqual(dict(self.doc.drawing.contour_roles)[self.ids[0]], "on_line")
        with self.assertRaises(WorkbenchError):
            self.c._confirm_sheet_preview(token, workspace=self.root)

    def test_cannot_assign_before_selecting_or_assign_region_around_open_curve(self):
        self.c.select_entities([self.ids[1]])
        with self.assertRaises(WorkbenchError):
            self.request_role(1, None, "ignore")
        self.c.select_entities([self.ids[0]])
        with self.assertRaises(WorkbenchError):
            self.request_role(1, None, "region")
        with self.assertRaises(WorkbenchError):
            self.request_role(1, None, "hold")
        with self.assertRaises(WorkbenchError):
            self.invoke("preview_sheet_role_resolution", entity_id=self.ids[0], expected_role=None, role="ignore",
                        selection_epoch=self.doc.selection_epoch)
        self.assertFalse(self.doc.drawing.contour_roles)

    def test_file_proof_and_exact_restore_once_with_one_undo(self):
        old = self.doc.drawing
        self.remove(self.ids[0], self.ids[2])
        before = self.doc.drawing
        history = self.doc.history_status["undo_steps"]
        self.c.select_entities([self.ids[-1]])
        t = self.restore([3,1])
        self.assertTrue(t["requires_local_confirmation"])
        self.assertIs(before, self.doc.drawing)
        self.assertEqual([r["result_id"] for r in t["rows"]], [self.ids[2],self.ids[0]])
        self.assertNotIn(str(self.root), json.dumps(t))
        self.assertNotIn(self.path.name, json.dumps(t))
        self.assertEqual(self.c._review_sheet_preview(t["sheet_preview_id"]).entities, old.entities)
        self.c._confirm_sheet_preview(t["sheet_preview_id"], workspace=self.root)
        self.assertEqual(self.doc.drawing.entities, old.entities)
        self.assertEqual(self.doc.history_status["undo_steps"],history+1)
        self.assertEqual(self.doc.selection,(self.ids[-1],))
        self.assertFalse(self.doc.drawing.contour_roles)
        saved = self.root/"reviewed.cad.json"
        storage.save_project(self.doc.drawing,saved)
        self.assertEqual(storage.read_project(saved), self.doc.drawing)
        self.c.undo(**self.c.guard())
        self.assertIs(self.doc.drawing,before)
        self.c.redo(**self.c.guard())
        self.assertEqual(self.doc.drawing.entities,old.entities)

    def test_same_file_name_other_bytes_or_other_workspace_denies_and_consumes(self):
        self.remove(self.ids[0])
        old = self.doc.drawing
        token = self.restore([1])["sheet_preview_id"]
        mkdir = self.root/"other"
        mkdir.mkdir()
        with self.assertRaises(WorkbenchError):
            self.c._confirm_sheet_preview(token,workspace=mkdir)
        with self.assertRaises(WorkbenchError):
            self.c.review_sheet_preview()
        token = self.restore([1])["sheet_preview_id"]
        self.path.write_bytes(self.path.read_bytes()+b" ")
        with self.assertRaises(WorkbenchError):
            self.c._confirm_sheet_preview(token, workspace=self.root)
        self.assertIs(self.doc.drawing, old)
        with self.assertRaises(WorkbenchError):
            self.c.review_sheet_preview()

    def test_deleted_or_non_directory_workspace_rejects_preview_and_consumes_confirmation_ticket(self):
        self.remove(self.ids[0])
        before, revision = self.doc.drawing, self.doc.revision
        args = self.binding | dict(source_path=self.path.name, ordinals=[1],
                                    selection_epoch=self.doc.selection_epoch)
        for invalid in (self.path, self.root / "missing-root"):
            with self.subTest(workspace=invalid.name):
                with self.assertRaises(WorkbenchError) as caught:
                    self.c.preview_sheet_restore(**self.c.guard(), workspace=invalid, **args)
                self.assertEqual(caught.exception.code, "STALE_PREVIEW")
                ticket = self.restore([1])["sheet_preview_id"]
                with self.assertRaises(WorkbenchError) as caught:
                    self.c._confirm_sheet_preview(ticket, workspace=invalid)
                self.assertEqual(caught.exception.code, "STALE_PREVIEW")
                with self.assertRaises(WorkbenchError):
                    self.c.review_sheet_preview()
        self.assertIs(self.doc.drawing, before)
        self.assertEqual(self.doc.revision, revision)
        ticket = self.restore([1])["sheet_preview_id"]
        self.c._confirm_sheet_preview(ticket, workspace=self.root)
        self.assertIn(self.ids[0], {e.id for e in self.doc.drawing.entities})

    def test_no_external_confirmation_or_workspace_escape(self):
        for name in ("_confirm_sheet_preview","_review_sheet_preview","_drop_sheet_preview","review_sheet_preview"):
            self.assertNotIn(name,PUBLIC_TOOLS)
            with self.assertRaises(WorkbenchError):
                self.invoke(name,token="not-a-grant")
        self.remove(self.ids[0])
        with self.assertRaises(WorkbenchError):
            self.restore([1], source_path="../other.dxf")
        with self.assertRaises(WorkbenchError):
            self.restore([1], workspace=str(self.root.parent))
        with self.assertRaises(WorkbenchError):
            self.restore([1], source_sha256="f"*64)

    def test_replacement_selection_aba_and_cancellation(self):
        self.c.select_entities([self.ids[0]])
        first = self.request_role(1,None,"ignore")["sheet_preview_id"]
        second = self.request_role(1,None,"on_line")["sheet_preview_id"]
        self.c._drop_sheet_preview(first)
        self.assertEqual(self.c.review_sheet_preview()["sheet_preview_id"],second)
        self.c.select_entities([self.ids[1]])
        self.c.select_entities([self.ids[0]])
        with self.assertRaises(WorkbenchError):
            self.c._confirm_sheet_preview(second,workspace=self.root)
        self.assertFalse(self.doc.drawing.contour_roles)
        current = self.request_role(1,None,"on_line")["sheet_preview_id"]
        self.c._drop_sheet_preview(current)
        with self.assertRaises(WorkbenchError):
            self.c._confirm_sheet_preview(current,workspace=self.root)

    def test_manual_unindexed_object_and_no_private_datasets_needed(self):
        self.c.document = self.doc = Document(Drawing(entities=(Entity("hand-drawn",Circle((1,9),3)),)))
        self.c.select_entities(["hand-drawn"])
        census = self.invoke("review_sheet_inventory")
        self.assertFalse(census["missing_determinable"])
        t=self.invoke("preview_sheet_role_resolution",expected_role=None,role="region",
                      entity_id="hand-drawn",selection_epoch=self.doc.selection_epoch)
        self.assertIsNone(t["rows"][0]["ordinal"])
        self.c._confirm_sheet_preview(t["sheet_preview_id"],workspace=self.root)
        self.assertEqual(self.doc.drawing.contour_roles,(("hand-drawn","region"),))
        self.assertFalse(self.doc.drawing.cam_operations)

    def test_strict_registered_tools_not_a_hidden_commit(self):
        tools = registered_catalog_tools(self.root)
        for name, effect in (("review_sheet_inventory","read"),("preview_sheet_restore","preview"),
                             ("preview_sheet_role_resolution","preview")):
            tool = tools[name]
            self.assertTrue(tool.registered and tool.admitted and tool.strict)
            self.assertEqual(tool.effect, effect)
            self.assertFalse({"token", "confirmed", "workspace"} & {p.name for p in tool.parameters})
        self.assertNotIn("review_sheet_preview", tools)


class SheetTransportTests(TestCase):
    setUpClass = classmethod(transport.PrivacyTransportTests.setUpClass.__func__)
    setUp = transport.PrivacyTransportTests.setUp
    dispatch = transport.PrivacyTransportTests.dispatch

    def trial(self):
        self.c.select_entities([self.a])
        return self.c.preview_sheet_role_resolution(entity_id=self.a, expected_role=None, role="ignore",
                       selection_epoch=self.c.document.selection_epoch, **self.c.guard())

    def test_truncated_response_only_clears_its_own_trial_and_listener_closes_current(self):
        a,b=self.trial(),self.trial()
        self.dispatch({"ok":True, "result":a},short=True)
        self.assertEqual(self.c.review_sheet_preview(),b)
        self.dispatch({"ok":True, "result":b},short=True)
        with self.assertRaises(WorkbenchError):
            self.c.review_sheet_preview()
        self.trial()
        self.server.close()
        with self.assertRaises(WorkbenchError):
            self.c.review_sheet_preview()
        self.assertFalse(self.c.document.drawing.contour_roles)
