"""Public synthetic designs: SDK proposals, local confirmation, shelf and persistence."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from engraving import storage
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Document, Drawing, WorkbenchError
from engraving.editable_text import make_editable_text
from engraving.geometry import Circle, Line
import test_a207_design_repair as base
import test_a211_editable_text_workflow as text_examples
import test_a1_privacy as transport


class ArtworkWorkflowTests(TestCase):
    setUp = base.DesignRepairTests.setUp
    tool = base.DesignRepairTests.tool
    design = base.DesignRepairTests.design

    def params(self):
        d = self.c.document
        return dict(entity_ids=list(d.selection), selection_epoch=d.selection_epoch, **self.c.guard())

    def submit(self, action, **kwargs):
        return self.tool("preview_artwork_library", self.params() | dict(action=action, specification=kwargs))

    def capture(self, name="master"):
        trial = self.submit("capture", name=name, origin_mm=[5, 7])
        self.c._confirm_artwork_library(trial["artwork_preview_id"])
        return trial

    def test_shelf_requires_local_confirmation_without_dirtying_source_or_granting_remote_file_access(self):
        d = self.design(Circle((6, 7), 1))
        original, history = d.drawing, d.history_status
        trial = self.submit("capture", name="Corner", origin_mm=[5, 7])
        self.assertEqual(self.tool("list_artwork_library", self.c.guard())["entries"], [])
        self.assertTrue(trial["requires_local_confirmation"])
        for tool in ("_confirm_artwork_library", "_drop_artwork_library", "_preview_artwork_file", "_save_artwork_file"):
            self.assertNotIn(tool, PUBLIC_TOOLS)
        self.c._confirm_artwork_library(trial["artwork_preview_id"])
        self.assertIs(d.drawing, original)
        self.assertEqual(d.history_status, history)
        self.assertEqual(self.tool("list_artwork_library", self.c.guard())["entries"],
                         [{"name":"Corner", "entity_count":1}])
        with self.assertRaises(WorkbenchError):
            self.c._confirm_artwork_library(trial["artwork_preview_id"])
        with self.assertRaises(WorkbenchError):
            self.c.preview_artwork_library(**self.params(), action="capture",
                                           specification={"name":"CORNER","origin_mm":[0,0]})

    def test_session_copy_survives_new_document_but_cannot_inherit_previous_selection_or_ids(self):
        src = self.design(Line((5, 7), (12, 8)), Circle((5, 9), 1))
        original = src.drawing
        self.capture()
        self.c.document = target = Document()
        report = self.submit("insert", name="master", position_mm=[3, 8])
        self.assertEqual(target.drawing.entities, ())
        self.assertFalse(report["changes_machining"])
        self.c._confirm_artwork_library(report["artwork_preview_id"])
        self.assertEqual([e.geometry for e in target.drawing.entities],
                         [Line((3,8),(10,9)), Circle((3,10),1)])
        self.assertFalse({e.id for e in original.entities}.intersection(report["result_ids"]))
        self.assertEqual(target.selection, tuple(report["result_ids"]))
        self.assertEqual(target.history_status["undo_steps"],1)
        self.c.undo(**self.c.guard())
        self.assertEqual(target.drawing.entities, ())
        self.assertIs(src.drawing, original)

    def test_stale_selection_back_to_same_and_replaced_ticket_do_not_write(self):
        self.design(Circle((7, 5), 2))
        old = self.submit("capture", name="A", origin_mm=[1, 1])
        new = self.submit("capture", name="B", origin_mm=[1, 1])
        self.c._drop_artwork_library(old["artwork_preview_id"])
        self.assertEqual(self.c.review_artwork_library_preview()["artwork_preview_id"], new["artwork_preview_id"])
        self.c.select_entities([])
        self.c.select_entities(["shape0"])
        with self.assertRaises(WorkbenchError):
            self.c._confirm_artwork_library(new["artwork_preview_id"])
        self.assertEqual(self.c.list_artwork_library(**self.c.guard())["entries"],[])

    def test_expiry_and_save_as_invalidate_without_affecting_new_shelf(self):
        self.design(Circle((0,0),2))
        trial=self.submit("capture",name="A",origin_mm=[0,0])
        self.c._artwork_ticket = replace(self.c._artwork_ticket, expires=0)
        with self.assertRaises(WorkbenchError):
            self.c._confirm_artwork_library(trial["artwork_preview_id"])
        trial=self.submit("capture",name="B",origin_mm=[0,0])
        self.c.document.saved(self.workspace/"changed.cad.json")
        with self.assertRaises(WorkbenchError):
            self.c._confirm_artwork_library(trial["artwork_preview_id"])

    def test_portable_motif_can_be_loaded_after_restart_and_source_file_is_not_reread_to_confirm(self):
        self.design(Circle((5, 9), 1))
        self.capture()
        p=self.workspace/"tiles.motif.cad.json"
        self.c._save_artwork_file(p,"master",**self.c.guard())
        contents=p.read_bytes()
        with self.assertRaises(WorkbenchError):
            self.c._save_artwork_file(p,"master",**self.c.guard())
        self.assertEqual(p.read_bytes(), contents)
        c=Commands()
        self.assertFalse(c.list_artwork_library(**c.guard())["entries"])
        t=c._preview_artwork_file(p,"tiles",[],c.document.selection_epoch,**c.guard())
        p.write_text("invalid now",encoding="utf-8")
        c._confirm_artwork_library(t["artwork_preview_id"])
        rev=c.document.revision
        t=c.preview_artwork_library([], "insert", {"name":"tiles","position_mm":[7,0]},
                                    c.document.selection_epoch,**c.guard())
        c._confirm_artwork_library(t["artwork_preview_id"])
        self.assertEqual(c.document.drawing.entities[0].geometry,Circle((7,2),1))
        self.assertEqual(c.document.revision,rev+1)

    def test_input_limit_precedes_parsing_and_no_shelf_item_on_failure(self):
        p=self.workspace/"too-large.cad.json"
        with p.open("wb") as f:
            f.truncate(8*1024*1024+1)
        with self.assertRaises(WorkbenchError) as ex:
            self.c._preview_artwork_file(p, "oversize", [], self.c.document.selection_epoch, **self.c.guard())
        self.assertEqual(ex.exception.code,"PROJECT_FILE_LIMIT")
        self.assertFalse(self.c.list_artwork_library(**self.c.guard())["entries"])

    def test_selected_numbering_is_single_undo_and_text_confirmation_rechecks_font_evidence(self):
        text=lambda value: make_editable_text(text_examples.spec(text=value))
        doc=self.design(text("old-A"),text("old-B"),text("old-C"))
        original=doc.drawing
        self.c.select_entities(["shape2","shape0","shape1"])
        spec={"template_text":"牌-${n}", "sequence":{"variable":"n","start":7,"increment":2,"width":3,"count":3}}
        with patch("engraving.editable_text_display.font_report",return_value={"status":"primary"}) as fonts:
            r=self.submit("number_selection",**spec)
            fonts.return_value={"status":"missing_font"}
            with self.assertRaises(WorkbenchError):
                self.c._confirm_artwork_library(r["artwork_preview_id"])
            self.assertIs(doc.drawing,original)
            r=self.submit("number_selection",**spec)
            self.c._confirm_artwork_library(r["artwork_preview_id"])
        self.assertEqual([e.geometry.text for e in doc.drawing.entities], ["牌-009","牌-011","牌-007"])
        self.c.undo(**self.c.guard())
        self.assertIs(doc.drawing,original)

    def test_literal_replace_then_export_reopen_does_not_store_hidden_template_state(self):
        d=self.design(make_editable_text(text_examples.spec(text="O.1 / O.1")))
        with patch("engraving.editable_text_display.font_report",return_value={"status":"missing_font"}):
            self.capture()
            report=self.submit("replace", find="O.1", replacement="A2")
            self.c._confirm_artwork_library(report["artwork_preview_id"])
        entity=d.drawing.entities[0]
        self.assertEqual((entity.id,entity.geometry.text),("shape0","A2 / A2"))
        path=self.workspace/"selected.cad.json"
        storage.save_project(d.drawing,path)
        self.assertEqual(storage.read_project(path),d.drawing)
        self.assertNotIn("master",path.read_text(encoding="utf-8"))

    def test_readonly_print_plan_uses_identical_selected_design_extent_and_does_not_mutate_doc(self):
        d=self.design(Circle((0,0),5), Line((30,-2),(70,8)))
        self.c.select_entities(["shape0"])
        orig=d.drawing
        data={"scope":"selection","margins_mm":[10,10,10,10],"page_size_mm":[210,297],
              "scale_denominator":2,"fit":False}
        report=self.tool("review_paper_preview",self.params()|{"specification":data})
        self.assertFalse(report["dispatches_printer"])
        self.assertTrue(report["read_only"])
        self.assertEqual(report["paper"]["entity_count"],1)
        self.assertIs(d.drawing,orig)
        self.assertFalse(d.can_undo)
        with self.assertRaises(WorkbenchError):
            self.c.review_paper_preview(**self.params(),specification=data|{"printer":"auto"})


class ArtworkResponseTransportTests(TestCase):
    setUpClass=classmethod(transport.PrivacyTransportTests.setUpClass.__func__)
    setUp=transport.PrivacyTransportTests.setUp
    dispatch=transport.PrivacyTransportTests.dispatch

    def trial(self):
        self.c.select_entities([self.a])
        return self.c.preview_artwork_library([self.a],"capture",{"name":"entry","origin_mm":[0,0]},
                                             self.c.document.selection_epoch,**self.c.guard())

    def test_short_response_drops_only_returned_proposal_and_not_a_newer_one(self):
        old,new=self.trial(),self.trial()
        self.dispatch({"ok":True,"result":old},short=True)
        self.assertEqual(self.c.review_artwork_library_preview()["artwork_preview_id"],new["artwork_preview_id"])
        self.dispatch({"ok":True,"result":new},short=True)
        with self.assertRaises(WorkbenchError):
            self.c._confirm_artwork_library(new["artwork_preview_id"])
        self.assertEqual(self.c.list_artwork_library(**self.c.guard())["entries"],[])
