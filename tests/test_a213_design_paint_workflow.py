"""Synthetic presentation-only transactions: no original files, fonts or machine outputs."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from engraving.cam import geometry_fingerprint
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import WorkbenchError
import test_a1_privacy as transport


COLOR = dict(fill_rgb="#51b4a8", stroke_rgb=None, stroke_visible=True, opacity=72)


def preview(c, ids, action="apply", spec=COLOR):
    return c.preview_design_paint(ids, action, spec, c.document.selection_epoch, **c.guard())


def select_apply(c, ids, spec=COLOR):
    c.select_entities(ids)
    return c._confirm_design_paint(preview(c, ids, spec=spec)["design_paint_preview_id"])


def circle(c, center, radius, **options):
    return c.create_circle(center, radius, **options, **c.guard())["entity_id"]


class DesignPaintWorkflowTests(TestCase):
    def setUp(self):
        self.c = c = Commands()
        self.d = c.document
        self.outer = circle(c, [0,0], 20)
        self.hole = circle(c, [0,0], 10)
        self.island = circle(c, [0,0], 2)
        self.ids = [self.outer, self.hole, self.island]
        c.select_entities(self.ids)

    def review(self, key):
        return self.c.get_entity(self.d.id, key, review_precision=True,
                                 expected_revision=self.d.revision)["geometry_review"].get("design_paint")

    def test_shared_external_preview_only_local_confirmation_one_undo_and_no_geometry_or_role_change(self):
        c, d = self.c, self.d
        baseline, rev = d.drawing, d.revision
        h = d.history_status["undo_steps"]
        before = geometry_fingerprint(list(baseline.entities))
        with TemporaryDirectory() as ws:
            request = dict(entity_ids=self.ids, action="apply", specification=COLOR,
                           selection_epoch=d.selection_epoch, **c.guard())
            report = c.call_local("preview_design_paint", request, Path(ws))
            token = report["design_paint_preview_id"]
            self.assertTrue(report["requires_local_confirmation"])
            self.assertIs(d.drawing, baseline)
            self.assertEqual(d.revision, rev)
            self.assertIsNone(self.review(self.outer))
            self.assertEqual([r["role"] for r in report["review"]["rings"]], ["outer","hole","island"])
            self.assertEqual(report["review"]["styles"][0]["fill_rgb"], "#51B4A8")
            self.assertFalse(report["review"]["affects_machining"])
            self.assertIsNot(c.review_design_paint_drawing(token), baseline)
            for name in ("_confirm_design_paint","_drop_design_paint","review_design_paint_drawing"):
                self.assertNotIn(name, PUBLIC_TOOLS)
                with self.assertRaises(WorkbenchError):
                    c.call_local(name, {"token":token}, Path(ws))
            self.assertEqual(c._confirm_design_paint(token)["entity_ids"], self.ids)
        self.assertEqual(self.review(self.hole)["state"], "current")
        self.assertEqual(d.history_status["undo_steps"], h+1)
        self.assertIs(d.drawing.entities, baseline.entities)
        self.assertIs(d.drawing.layers, baseline.layers)
        self.assertIs(d.drawing.contour_roles, baseline.contour_roles)
        self.assertEqual(geometry_fingerprint(list(d.drawing.entities)), before)
        with self.assertRaises(WorkbenchError):
            c._confirm_design_paint(token)
        c.undo(**c.guard())
        self.assertIs(d.drawing, baseline)
        c.redo(**c.guard())
        self.assertIs(d.drawing.entities, baseline.entities)
        self.assertEqual(d.drawing.design_paints[0].opacity, 72)

    def test_reorder_clear_and_partial_hole_refusal_preserve_entity_order(self):
        c, d = self.c, self.d
        select_apply(c, self.ids[:2])
        select_apply(c, [self.island], COLOR | {"stroke_rgb":"#ff0000"})
        original = d.drawing
        for action,spec in (("apply",COLOR),("clear",None),("front",None)):
            c.select_entities([self.hole])
            with self.assertRaises(WorkbenchError) as exc:
                preview(c,[self.hole],action,spec)
            self.assertEqual(exc.exception.code, "INCOMPLETE_PAINT_SELECTION")
        c.select_entities(self.ids[:2])
        ticket = preview(c,self.ids[:2],"front",None)
        c._confirm_design_paint(ticket["design_paint_preview_id"])
        self.assertEqual([p.ids for p in d.drawing.design_paints], [(self.island,), tuple(self.ids[:2])])
        self.assertIs(d.drawing.entities, original.entities)
        with self.assertRaises(WorkbenchError):
            preview(c,self.ids[:2],"front",None)
        ticket = preview(c,self.ids[:2],"clear",None)
        c._confirm_design_paint(ticket["design_paint_preview_id"])
        self.assertIsNone(self.review(self.hole))
        c.undo(**c.guard())
        c.undo(**c.guard())
        self.assertIs(d.drawing, original)

    def test_open_tangent_and_cross_layer_rejected_not_silently_closed(self):
        c, d = self.c, self.d
        open_line = c.create_line([15,0], [30,0], **c.guard())["entity_id"]
        touching = circle(c, [22,0], 2)
        c.create_layer("other", **c.guard())
        other = circle(c, [0,0], 1, layer="other")
        before = d.drawing
        for ids in ([open_line],[self.outer,touching],[self.outer,other]):
            c.select_entities(ids)
            with self.assertRaises(WorkbenchError):
                preview(c,ids)
        self.assertIs(d.drawing,before)
        select_apply(c, [open_line], COLOR | {"fill_rgb":None,"stroke_rgb":"#abcdef","opacity":0})
        self.assertEqual(self.review(open_line)["stroke_rgb"],"#ABCDEF")
        self.assertEqual(self.review(open_line)["opacity"],0)
        self.assertIs(d.drawing.entities,before.entities)

    def test_hidden_frozen_locked_and_mismatched_selected_order_are_not_writeable(self):
        c, d = self.c,self.d
        with self.assertRaises(WorkbenchError) as ctx:
            preview(c,list(reversed(self.ids)))
        self.assertEqual(ctx.exception.code,"STALE_SELECTION")
        c.create_layer("bounded", **c.guard())
        target = circle(c,[80,0],4,layer="bounded")
        for flag in ("locked","off","frozen"):
            c.update_layer("bounded",**{flag:True},**c.guard())
            c.select_entities([target])
            with self.assertRaises(WorkbenchError) as ctx:
                preview(c,[target])
            self.assertEqual(ctx.exception.code,"LAYER_NOT_EDITABLE")
            c.update_layer("bounded",**{flag:False},**c.guard())
        self.assertFalse(d.drawing.design_paints)

    def test_strict_schema_no_net_edit_and_explicit_stale_rebind(self):
        c, d = self.c,self.d
        for bad in (COLOR | {"opacity":True}, COLOR | {"stroke_visible":1}, COLOR | {"opacity":101},
                    COLOR | {"feed":250}, COLOR | {"stroke_rgb":"wheat"}):
            with self.assertRaises(WorkbenchError):
                preview(c,self.ids,spec=bad)
        select_apply(c,self.ids)
        with self.assertRaises(WorkbenchError):
            preview(c,self.ids)
        c.move_entities([self.island],[1,0],**c.guard())
        self.assertEqual(self.review(self.outer)["state"], "changed")
        select_apply(c,self.ids)
        self.assertEqual(self.review(self.outer)["state"], "current")
        self.assertEqual(d.drawing.design_paints[0].ids, tuple(self.ids))

    def test_selection_aba_expiry_and_replacement_never_replay(self):
        c,d = self.c,self.d
        before = d.drawing
        a,b = preview(c,self.ids), preview(c,self.ids)
        with self.assertRaises(WorkbenchError):
            c._confirm_design_paint(a["design_paint_preview_id"])
        c.select_entities([self.hole])
        c.select_entities(self.ids)
        with self.assertRaises(WorkbenchError):
            c._confirm_design_paint(b["design_paint_preview_id"])
        t = preview(c,self.ids)
        c._paint_ticket = replace(c._paint_ticket, expires=0.)
        with self.assertRaises(WorkbenchError):
            c._confirm_design_paint(t["design_paint_preview_id"])
        self.assertIs(d.drawing,before)


class DesignPaintTransportFailureTests(TestCase):
    setUpClass = classmethod(transport.PrivacyTransportTests.setUpClass.__func__)
    setUp = transport.PrivacyTransportTests.setUp
    dispatch = transport.PrivacyTransportTests.dispatch

    def test_unsent_response_withdraws_exact_request_not_newer_proposal(self):
        c = self.c
        ids = [circle(c,[0,0],5)]
        c.select_entities(ids)
        old = c.document.drawing
        a,b = preview(c,ids),preview(c,ids)
        self.dispatch({"ok":True,"result":a}, short=True)
        self.assertEqual(c.review_design_paint_preview(), b)
        self.dispatch({"ok":True,"result":b}, fail=True)
        with self.assertRaises(WorkbenchError):
            c._confirm_design_paint(b["design_paint_preview_id"])
        self.assertIs(c.document.drawing,old)
