"""A-212 atomic selection, consent, stale baseline and independent-data regressions."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Document, DrawingGroup, DrawingSource, IDENTITY_XY, WorkbenchError
from engraving.geometry import Polyline, Vertex
from engraving.path_text import PathText
import test_a1_privacy as transport


LAYOUT = dict(distance_mm=3., offset_mm=.25, alignment="start", orientation="tangent", reverse=False)
SPEC = dict(text="木08", anchor_mm=[2., 5.], font_family="A212 synthetic absent family", fallback_family=None,
            direction="horizontal", height_mm=3., letter_spacing_mm=.5, line_spacing_mm=0.)
# A synthetic polygon, not data recovered from any font or artwork.
RING = Polyline((Vertex(0., 1.), Vertex(2., 4.), Vertex(4., 1.)), True)


def seed(c):
    c.create_layer("guide", **c.guard())
    c.create_layer("label", **c.guard())
    guide = c.create_line([0, 0], [45, 0], layer="guide", **c.guard())["entity_id"]
    c.select_entities([])
    r = c.preview_editable_text([], SPEC, c.document.selection_epoch, layer="label", **c.guard())
    text, = c._confirm_editable_text(r["text_preview_id"])["entity_ids"]
    c.select_entities([text, guide])
    return text, guide


def request(c, action="bind", layout=LAYOUT):
    doc = c.document
    return c.preview_path_text(list(doc.selection), action, layout, doc.selection_epoch, **c.guard())


class BoundTextWorkflowTests(TestCase):
    def setUp(self):
        self.c = Commands()
        self.ws = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.text, self.line = seed(self.c)
        self.d = self.c.document

    def bind(self, layout=LAYOUT):
        self.c.select_entities([self.text, self.line])
        ticket = request(self.c, layout=layout)["path_text_preview_id"]
        self.c._confirm_path_text(ticket)

    def state(self):
        return self.c.get_entity(self.d.id, self.text, review_precision=True,
                                 expected_revision=self.d.revision)["geometry_review"]["baseline_state"]

    def test_selection_preview_then_atomic_commit_history_and_unchanged_source_group(self):
        c = self.c
        g = DrawingGroup("g", "label", (self.text,))
        src = DrawingSource("s", "workbench", "mm", "explicit", IDENTITY_XY, (self.text,))
        d = self.d = c.document = Document(replace(self.d.drawing, groups=(g,), sources=(src,)))
        c.select_entities([self.text, self.line])
        old = d.drawing
        guide_before = c.get_entity(d.id, self.line)
        t = request(c)
        self.assertTrue(t["requires_local_confirmation"])
        self.assertEqual(t["result_ids"], [self.text])
        self.assertNotIn("_confirm_path_text", PUBLIC_TOOLS)
        self.assertIs(d.drawing, old)
        self.assertEqual(c._confirm_path_text(t["path_text_preview_id"])["entity_ids"], [self.text])
        self.assertEqual(c.get_entity(d.id, self.line), guide_before)
        self.assertEqual((d.drawing.groups, d.drawing.sources), ((g,), (src,)))
        bound = c.get_entity(d.id, self.text)
        self.assertEqual((bound["type"], bound["layer"], bound["text"]), ("PATH_TEXT", "label", SPEC["text"]))
        self.assertEqual(d.history_status["undo_steps"], 1)
        c.undo(**c.guard())
        self.assertIs(d.drawing, old)
        c.redo(**c.guard())
        self.assertEqual(c.get_entity(d.id, self.text), bound)

    def test_bound_content_edit_keeps_reference_and_explicit_detach_restores_anchor(self):
        c, d = self.c, self.d
        self.bind()
        new = SPEC | {"text":"8A7", "height_mm":3.25}
        t = c.preview_editable_text([self.text], new, d.selection_epoch, **c.guard())
        c._confirm_editable_text(t["text_preview_id"])
        bound = c.get_entity(d.id, self.text)
        self.assertEqual((bound["baseline_id"], bound["text"], bound["layout"]), (self.line, "8A7", LAYOUT))
        t = request(c, "detach", None)
        self.assertIn(self.line, t["review"].values())
        c._confirm_path_text(t["path_text_preview_id"])
        row = c.get_entity(d.id, self.text)
        self.assertEqual((row["type"], row["anchor_mm"], row["text"]), ("EDITABLE_TEXT", SPEC["anchor_mm"], "8A7"))
        c.undo(**c.guard())
        self.assertEqual(c.get_entity(d.id, self.text), bound)

    def test_modified_baseline_refuses_content_and_copy_until_explicit_rebind(self):
        c, d = self.c, self.d
        self.bind()
        c.move_entities([self.line], [0, 2], **c.guard())
        self.assertEqual(self.state(), "changed")
        c.select_entities([self.text])
        for attempt in (lambda: request(c, "outlines", None),
                        lambda: c.preview_editable_text([self.text], SPEC | {"text":"B"}, d.selection_epoch, **c.guard())):
            with self.assertRaises(WorkbenchError) as ctx:
                attempt()
            self.assertEqual(ctx.exception.code, "STALE_BASELINE")
        c.select_entities([self.text, self.line])
        t = request(c, layout=LAYOUT | {"reverse":True})
        self.assertEqual(t["review"]["previous_baseline_state"], "changed")
        c._confirm_path_text(t["path_text_preview_id"])
        self.assertEqual(self.state(), "current")
        c.undo(**c.guard())
        self.assertEqual(self.state(), "changed")

    def test_removed_baseline_does_not_reassociate_identical_geometry(self):
        c, d = self.c, self.d
        self.bind()
        old = d.drawing
        d.edit(replace(old, entities=tuple(replace(e, id="new-guide") if e.id == self.line else e for e in old.entities)))
        c.select_entities([self.text])
        self.assertEqual(self.state(), "missing")
        with self.assertRaises(WorkbenchError) as ctx:
            request(c, "outlines", None)
        self.assertEqual(ctx.exception.code, "STALE_BASELINE")
        t = request(c, "detach", None)
        self.assertEqual(t["review"]["baseline_state"], "missing")
        c._confirm_path_text(t["path_text_preview_id"])
        self.assertEqual(c.get_entity(d.id,self.text)["type"], "EDITABLE_TEXT")

    def test_locked_readonly_baseline_is_allowed_hidden_baseline_and_locked_text_are_not(self):
        c, d = self.c, self.d
        c.update_layer("guide", locked=True, **c.guard())
        c.select_entities([self.text, self.line])
        self.assertEqual(request(c)["entity_ids"], [self.text, self.line])
        for name, state in (("guide", {"off":True}), ("label", {"locked":True})):
            if name == "label":
                c.update_layer("guide", off=False, **c.guard())
            c.update_layer(name, **state, **c.guard())
            # A direct invalid ID selection cannot turn hidden or locked geometry into editable data.
            with self.assertRaises(WorkbenchError):
                c.select_entities([self.text, self.line])
                c.preview_path_text([self.text, self.line], "bind", LAYOUT, d.selection_epoch, **c.guard())

    def test_expired_selection_aba_and_replaced_tickets_cannot_commit(self):
        c, d = self.c, self.d
        snapshot = d.drawing
        a, b = request(c), request(c)
        with self.assertRaises(WorkbenchError):
            c._confirm_path_text(a["path_text_preview_id"])
        c.select_entities([self.text])
        c.select_entities([self.text, self.line])
        with self.assertRaises(WorkbenchError):
            c._confirm_path_text(b["path_text_preview_id"])
        now = request(c)
        c._path_text_ticket = replace(c._path_text_ticket, expires=0.)
        with self.assertRaises(WorkbenchError):
            c._confirm_path_text(now["path_text_preview_id"])
        self.assertIs(d.drawing, snapshot)

    def test_no_partial_edit_on_out_of_range_or_changed_font(self):
        c, d = self.c, self.d
        old = d.drawing
        with self.assertRaises(WorkbenchError):
            request(c, layout=LAYOUT | {"distance_mm":45.})
        t = request(c)
        with patch("engraving.editable_text_display.font_report", return_value=t["review"]["font"] | {"status":"different"}):
            with self.assertRaises(WorkbenchError) as ctx:
                c._confirm_path_text(t["path_text_preview_id"])
            self.assertEqual(ctx.exception.code, "STALE_PREVIEW")
        self.assertIs(d.drawing, old)

    def test_external_outline_response_excludes_vertices_and_requires_explicit_true_on_desktop(self):
        c, d = self.c, self.d
        self.bind()
        original = d.drawing
        with patch("engraving.path_text_display.outline_copies", return_value=((RING,), {"used_family":"Synthetic"})):
            r = c.call_local("preview_path_text", dict(entity_ids=[self.text], action="outlines", layout=None,
                                                       selection_epoch=d.selection_epoch, **c.guard()), self.ws)
            token = r["path_text_preview_id"]
            self.assertEqual((r["preview"],r["preview_geometry"]), ([], "desktop_only"))
            self.assertEqual(c.review_path_text_preview()["preview"][0]["type"], "POLYLINE")
            for invalid in (False, 1, "yes"):
                with self.assertRaises(WorkbenchError) as ctx:
                    c._confirm_path_text(token, outline_rights_confirmed=invalid)
                self.assertEqual(ctx.exception.code, "FONT_RIGHTS_REQUIRED")
            self.assertIs(d.drawing, original)
            keys = c._confirm_path_text(token, outline_rights_confirmed=True)["entity_ids"]
        self.assertEqual(len(keys), 1)
        self.assertNotIn(keys[0], (self.text,self.line))
        self.assertEqual(d.drawing.entities[:-1], original.entities)
        self.assertEqual(d.drawing.entities[-1].geometry, RING)
        c.undo(**c.guard())
        self.assertIs(d.drawing, original)

    def test_changed_outline_shape_rejected_even_with_same_face_and_fingerprint_report(self):
        c, d = self.c, self.d
        self.bind()
        old = d.drawing
        face = {"used_family":"Synthetic","copy_sha256":"synthetic-injected-metadata"}
        with patch("engraving.path_text_display.outline_copies", return_value=((RING,), face)):
            t = request(c, "outlines", None)
        changed = replace(RING, vertices=(Vertex(1.,1.), *RING.vertices[1:]))
        with patch("engraving.path_text_display.outline_copies", return_value=((changed,), face)):
            with self.assertRaises(WorkbenchError) as ctx:
                c._confirm_path_text(t["path_text_preview_id"], outline_rights_confirmed=True)
            self.assertEqual(ctx.exception.code, "STALE_PREVIEW")
        self.assertIs(d.drawing, old)
        self.assertIsInstance(next(e for e in old.entities if e.id==self.text).geometry, PathText)


class PathTextTransportFailureTests(TestCase):
    setUpClass = classmethod(transport.PrivacyTransportTests.setUpClass.__func__)
    setUp = transport.PrivacyTransportTests.setUp
    dispatch = transport.PrivacyTransportTests.dispatch

    def test_failed_reply_revokes_only_the_matching_staged_request(self):
        c = self.c
        seed(c)
        a, b = request(c), request(c)
        self.dispatch({"ok":True,"result":a}, short=True)
        self.assertEqual(c.review_path_text_preview(), b)
        old = c.document.drawing
        self.dispatch({"ok":True,"result":b}, fail=True)
        with self.assertRaises(WorkbenchError):
            c._confirm_path_text(b["path_text_preview_id"])
        self.assertIs(c.document.drawing, old)
