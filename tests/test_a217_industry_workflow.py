"""Synthetic ordinary woodworking layouts: native/public preview, single local edit and withdrawal."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from engraving import storage
from engraving.commands import PUBLIC_TOOLS
from engraving.document import Document, Drawing, DrawingGroup, Entity, Layer, WorkbenchError
from engraving.geometry import Circle, Line
import test_a207_design_repair as reusable
import test_a1_privacy as transport


def pattern():
    return {"radius_mm": 1, "pitch_mm": [5, 5], "anchor_mm": [0, 0], "edge_gap_mm": 1}


class IndustryWorkflowTests(TestCase):
    setUp = reusable.DesignRepairTests.setUp
    tool = reusable.DesignRepairTests.tool
    design = reusable.DesignRepairTests.design

    def args(self):
        d = self.c.document
        return dict(entity_ids=list(d.selection), specification=pattern(),
                    selection_epoch=d.selection_epoch, **self.c.guard())

    def test_registered_preview_is_pure_and_its_exact_native_geometry_is_committed(self):
        group = DrawingGroup("fixture", "板外框", ("shape0",))
        d = self.design(Circle((0, 0), 7), Line((-2, 0), (6, 0)), groups=(group,),
                        contour_roles=(("shape0", "ignore"),))
        self.c.select_entities(["shape0"])
        old = d.drawing
        t = self.tool("preview_industry_circles", self.args())
        self.assertIs(d.drawing, old)
        self.assertFalse(d.can_undo)
        self.assertTrue(t["requires_local_confirmation"])
        self.assertFalse(t["changes_machining"])
        self.assertFalse(t["checks_other_objects"])
        self.assertEqual(t["preview"]["centers_mm"], [[0, -5], [-5, 0], [0, 0], [5, 0], [0, 5]])
        ids = tuple(t["result_ids"])
        self.assertEqual(self.c.review_industry_circle_preview(), t)
        staged = self.c._review_industry_circles(t["token"])
        self.assertEqual(tuple(e.id for e in staged.entities[2:]), ids)
        self.c._confirm_industry_circles(t["token"])
        self.assertIs(d.drawing, staged)
        self.assertEqual((d.drawing.entities[:2], d.drawing.groups, d.drawing.contour_roles),
                         (old.entities, old.groups, old.contour_roles))
        self.assertEqual((d.history_status["undo_steps"], d.selection), (1, ids))
        with self.assertRaises(WorkbenchError):
            self.c._confirm_industry_circles(t["token"])
        self.c.undo(**self.c.guard())
        self.assertIs(d.drawing, old)
        self.c.redo(**self.c.guard())
        self.assertEqual(d.drawing, staged)
        p = self.workspace / "ordinary-wood-pattern.cad.json"
        storage.save_project(d.drawing, p)
        self.assertEqual(storage.read_project(p), staged)
        self.assertNotIn(t["token"], p.read_text(encoding="utf-8"))

    def test_catalog_access_independent_of_open_shape_and_cannot_commit_or_execute_plugin(self):
        self.design(Line((0, 1), (3, 7)))
        before = self.c.document.drawing
        directory = self.tool("list_industry_routes", {})
        self.assertTrue(directory["families"])
        self.assertIs(self.c.document.drawing, before)
        for hidden in ("_confirm_industry_circles", "_review_industry_circles", "_drop_industry_circles",
                       "review_industry_circle_preview", "run_industry_plugin"):
            self.assertNotIn(hidden, PUBLIC_TOOLS)
            with self.assertRaises(WorkbenchError):
                self.c.call_local(hidden, {}, self.workspace)

    def test_cancel_replace_timeout_path_change_and_selection_roundtrip_block_old_ticket(self):
        d = self.design(Circle((0, 0), 7))
        orig = d.drawing
        a, b = (self.c.preview_industry_circles(**self.args()) for _ in range(2))
        self.c._drop_industry_circles(a["token"])
        self.assertEqual(self.c.review_industry_circle_preview(), b)
        self.c._drop_industry_circles(b["token"])
        with self.assertRaises(WorkbenchError):
            self.c._confirm_industry_circles(b["token"])
        for change in ("expired", "path", "selection", "different_document"):
            t = self.c.preview_industry_circles(**self.args())
            if change == "expired":
                self.c._industry_ticket = replace(self.c._industry_ticket, expires=0)
            elif change == "path":
                d.saved(self.workspace / "moved-wood-design.cad.json")
            elif change == "selection":
                self.c.select_entities([])
                self.c.select_entities(["shape0"])
            else:
                self.c.document = Document()
            with self.assertRaises(WorkbenchError):
                self.c._confirm_industry_circles(t["token"])
            self.assertIs(d.drawing, orig)
            self.assertFalse(d.can_undo)

    def test_invalid_guard_boundary_and_parameters_never_publish_a_partial_edit(self):
        d = self.design(Circle((0, 0), 7))
        args, old = self.args(), d.drawing
        for override in ({"entity_ids": []}, {"entity_ids": ["unknown"]},
                         {"selection_epoch": d.selection_epoch + 1}, {"expected_revision": -1},
                         {"specification": dict(pattern(), controller="example")},
                         {"specification": dict(pattern(), radius_mm=True)},
                         {"specification": dict(pattern(), pitch_mm=[1, 1])}):
            with self.subTest(override=override), self.assertRaises(WorkbenchError):
                self.c.preview_industry_circles(**(args | override))
            self.assertIs(d.drawing, old)
            self.assertFalse(d.can_undo)
        for flag in ("off", "frozen", "locked"):
            self.c.document = d = Document(Drawing(layers=(Layer("0", **{flag:True}),), entities=old.entities))
            d.selection = ("shape0",)
            with self.assertRaises(WorkbenchError):
                self.c.preview_industry_circles(**self.args())
            self.assertFalse(d.can_undo)

    def test_repeating_the_same_grid_rejects_coincident_circles_without_partial_geometry(self):
        d = self.design(Circle((0, 0), 7))
        t = self.c.preview_industry_circles(**self.args())
        self.c._confirm_industry_circles(t["token"])
        old = d.drawing
        self.c.select_entities(["shape0"])
        with self.assertRaises(WorkbenchError) as exc:
            self.c.preview_industry_circles(**self.args())
        self.assertEqual(exc.exception.code, "DUPLICATE_GEOMETRY")
        self.assertIs(d.drawing, old)
        self.assertEqual(d.history_status["undo_steps"], 1)

    def test_identity_collision_with_a_different_existing_object_has_no_side_effects(self):
        d = self.design(Circle((0, 0), 7), Line((-2, 1), (4, 3)))
        self.c.select_entities(["shape0"])
        orig = d.drawing
        with patch("engraving.industry_workflow.circle_pattern", return_value=(
                Entity("shape1", Circle((0, 0), 1)),)), self.assertRaises(WorkbenchError):
            self.c.preview_industry_circles(**self.args())
        self.assertIs(d.drawing, orig)
        self.assertFalse(d.can_undo)


class IndustryTransportTests(TestCase):
    setUpClass = classmethod(transport.PrivacyTransportTests.setUpClass.__func__)
    setUp = transport.PrivacyTransportTests.setUp
    dispatch = transport.PrivacyTransportTests.dispatch

    def trial(self):
        self.c.select_entities([self.a])
        spec = {"radius_mm": 0.5, "pitch_mm": [2, 2], "anchor_mm": [0, 4], "edge_gap_mm": 0}
        return self.c.preview_industry_circles([self.a], spec, self.c.document.selection_epoch, **self.c.guard())

    def test_only_the_unseen_reply_ticket_is_withdrawn_and_shutdown_invalidates_current_ticket(self):
        a, b = self.trial(), self.trial()
        self.dispatch({"ok": True, "result": a}, short=True)
        self.assertEqual(self.c.review_industry_circle_preview(), b)
        self.dispatch({"ok": True, "result": b}, short=True)
        with self.assertRaises(WorkbenchError):
            self.c._confirm_industry_circles(b["token"])
        current = self.trial()
        self.server.close()
        with self.assertRaises(WorkbenchError):
            self.c._confirm_industry_circles(current["token"])
