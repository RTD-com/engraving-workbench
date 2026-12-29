"""Synthetic integration of registered read/proposal tools, local confirmation and A208/A209."""
from dataclasses import replace
from math import pi
from unittest import TestCase

from engraving import storage
from engraving.cam import geometry_fingerprint
from engraving.commands import PUBLIC_TOOLS
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Circle, Line
import test_a207_design_repair as base
import test_a1_privacy as transport


def specification(kind="diameter", anchors=(), **options):
    return dict(kind=kind, anchors=list(anchors), placement_mm=[12., 15.],
                decimals=2, prefix="设计") | options


class DimensionHandoffTests(TestCase):
    setUp = base.DesignRepairTests.setUp
    tool = base.DesignRepairTests.tool
    design = base.DesignRepairTests.design
    repair = base.DesignRepairTests.apply
    propose = base.DesignRepairTests.propose

    def params(self):
        return dict(entity_ids=list(self.c.document.selection), selection_epoch=self.c.document.selection_epoch,
                    **self.c.guard())

    def page(self):
        return self.tool("list_design_dimensions", self.c.guard())

    def preview(self, spec, action="create"):
        return self.tool("preview_design_dimension", self.params() | dict(action=action, specification=spec))

    def accept(self, spec, action="create"):
        return self.c._confirm_design_dimension(self.preview(spec, action)["dimension_preview_id"])["dimension_id"]

    def test_read_only_mcp_and_confirm_once_never_change_machining(self):
        d = self.design(Circle((3, 5), 2.123))
        original, history = d.drawing, d.history_status["undo_steps"]
        geo = geometry_fingerprint(list(original.entities))
        result = self.tool("review_design_measurement", self.params() | dict(kind="radius", anchors=[]))
        self.assertTrue(result["read_only"])
        self.assertEqual(result["measurement"]["value"], 2.123)
        self.assertEqual(d.history_status["undo_steps"], history)
        trial = self.preview(specification("radius", decimals=0))
        token = trial["dimension_preview_id"]
        self.assertIs(d.drawing, original)
        self.assertTrue(trial["requires_local_confirmation"])
        self.assertFalse(trial["changes_machining"])
        for name in ("_confirm_design_dimension", "_drop_design_dimension", "review_design_dimension_drawing"):
            self.assertNotIn(name, PUBLIC_TOOLS)
        self.c._confirm_design_dimension(token)
        r, = self.page()["dimensions"]
        self.assertEqual((r["measurement"]["unit"], r["measurement"]["value"]), ("mm", 2.123))
        self.assertIn("2 mm", r["text"])
        self.assertIs(d.drawing.entities, original.entities)
        self.assertIs(d.drawing.cam_operations, original.cam_operations)
        self.assertEqual(geometry_fingerprint(list(d.drawing.entities)), geo)
        self.assertEqual(d.history_status["undo_steps"], history+1)
        with self.assertRaises(WorkbenchError):
            self.c._confirm_design_dimension(token)
        self.c.undo(**self.c.guard())
        self.assertIs(d.drawing, original)
        self.c.redo(**self.c.guard())
        self.assertEqual(self.page()["dimensions"][0]["id"], r["id"])

    def test_style_only_update_preserves_measured_value_and_strict_parameter_whitelist(self):
        d = self.design(Line((1, 1), (4, 5)))
        key = self.accept(specification("length"))
        before = d.drawing
        style = dict(dimension_id=key, placement_mm=[-3, 8], decimals=4, prefix="复核")
        bad_specs = [style | {"value": 800}, style | {"decimals": True}, style | {"placement_mm": [1]},
                     style | {"dimension_id": "absent"}, style | {"placement_mm": [1, False]}]
        for spec in bad_specs:
            with self.assertRaises(WorkbenchError):
                self.c.preview_design_dimension(**self.params(), action="update", specification=spec)
            self.assertIs(d.drawing, before)
        self.accept(style, "update")
        r, = self.page()["dimensions"]
        self.assertEqual((r["measurement"]["value"], r["placement_mm"]), (5, [-3., 8.]))
        self.assertIn("5.0000", r["text"])
        self.c.undo(**self.c.guard())
        self.assertIs(d.drawing, before)

    def test_real_a209_move_then_anisotropic_circle_turns_incompatible_no_silent_rebind(self):
        d = self.design(Circle((0, 0), 2), Circle((3, 4), 1))
        key = self.accept(specification("distance"))
        row, = self.page()["dimensions"]
        self.assertEqual(row["anchors"], ["center", "center"])
        self.assertEqual(row["measurement"]["value"], 5)
        self.c.select_entities(["shape1"])
        self.repair("transform", mode="move", keep_original=False, base_mm=[3, 4], target_mm=[6, 8])
        self.assertEqual(self.page()["dimensions"][0]["measurement"]["value"], 10)
        self.repair("transform", mode="scale", keep_original=False, base_mm=[6, 8], factors=[1, 2])
        row, = self.page()["dimensions"]
        self.assertEqual((row["id"], row["state"], row["measurement"]), (key, "incompatible", None))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.page()["dimensions"][0]["measurement"]["value"], 10)
        self.assertEqual(d.drawing.dimensions[0].ids, ("shape0", "shape1"))

    def test_region_boolean_does_not_rebind_to_created_equivalent_boundaries(self):
        d = self.design(Circle((0, 0), 6), Circle((0, 0), 2))
        self.c.select_entities(["shape0"])
        key = self.accept(specification("length"))
        self.c.select_entities(["shape0", "shape1"])
        self.repair("region_boolean", mode="difference", subject_ids=["shape0"])
        row, = self.page()["dimensions"]
        self.assertGreater(len(d.drawing.entities), 2)
        self.assertEqual((row["id"], row["ids"], row["state"]), (key, ["shape0"], "current"))
        self.assertAlmostEqual(row["measurement"]["value"], 12*pi)
        self.assertEqual(len(d.drawing.dimensions), 1)

    def test_deleted_sources_can_be_removed_by_explicit_annotation_id_not_by_proximity(self):
        d = self.design(Circle((0, 0), 6))
        key = self.accept(specification())
        d.edit(replace(d.drawing, entities=(Entity("identical-but-new", Circle((0, 0), 6)),)))
        self.c.select_entities(["identical-but-new"])
        with self.assertRaises(WorkbenchError):
            self.c.preview_design_dimension(**self.params(), action="remove", specification={"dimension_id": key})
        self.c.select_entities([])
        rec, = self.page()["dimensions"]
        self.assertEqual((rec["state"], rec["measurement"]), ("missing", None))
        path = self.workspace / "lost-source.cad.json"
        storage.save_project(d.drawing, path)
        self.assertEqual(storage.read_project(path).dimensions, d.drawing.dimensions)
        self.accept(dict(dimension_id=key), "remove")
        self.assertEqual(self.page()["total"], 0)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.page()["dimensions"][0]["state"], "missing")

    def test_locked_geometry_remains_readable_but_not_writable_hidden_measurement_not_disclosed(self):
        from engraving.document import Layer
        d = self.design(Circle((4, 5), 2), layers=(Layer("0"), Layer("尺寸源")))
        c = self.c
        c.set_entity_style(["shape0"], layer="尺寸源", **c.guard())
        self.accept(specification())
        c.update_layer("尺寸源", locked=True, **c.guard())
        c.select_entities(["shape0"])
        self.assertEqual(self.tool("review_design_measurement", self.params() | dict(kind="radius", anchors=[]))
                         ["measurement"]["value"], 2)
        with self.assertRaises(WorkbenchError) as exc:
            c.preview_design_dimension(**self.params(), action="create", specification=specification())
        self.assertEqual(exc.exception.code, "LAYER_NOT_EDITABLE")
        c.update_layer("尺寸源", locked=False, off=True, **c.guard())
        row, = self.page()["dimensions"]
        self.assertEqual((row["state"], row["measurement"]), ("hidden", None))
        self.assertEqual(len(d.drawing.dimensions), 1)

    def test_explicit_spline_estimate_is_query_only_not_a_committable_measurement(self):
        from engraving.geometry import BezierPath
        d = self.design(BezierPath(((0, 0), (1, 0), (2, 1), (3, 3))))
        old = d.drawing
        measurement = self.tool("review_design_measurement", self.params()
                                | dict(kind="curve_length_estimate", anchors=[]))["measurement"]
        self.assertTrue(measurement["estimated"])
        self.assertFalse(measurement["certified"])
        with self.assertRaises(WorkbenchError):
            self.c.preview_design_dimension(**self.params(), action="create",
                                            specification=specification("curve_length_estimate"))
        self.assertIs(d.drawing, old)

    def test_superseded_expired_or_selection_aba_tickets_are_not_confirmable(self):
        d = self.design(Circle((0, 0), 6))
        original = d.drawing
        t1, t2 = (self.preview(specification())["dimension_preview_id"] for _ in range(2))
        with self.assertRaises(WorkbenchError):
            self.c._confirm_design_dimension(t1)
        self.c.select_entities([])
        self.c.select_entities(["shape0"])
        with self.assertRaises(WorkbenchError):
            self.c._confirm_design_dimension(t2)
        old = self.preview(specification())["dimension_preview_id"]
        self.c._dimension_ticket = replace(self.c._dimension_ticket, expires=0)
        with self.assertRaises(WorkbenchError):
            self.c._confirm_design_dimension(old)
        self.assertIs(d.drawing, original)


class DimensionTransportTests(TestCase):
    setUpClass = classmethod(transport.PrivacyTransportTests.setUpClass.__func__)
    setUp = transport.PrivacyTransportTests.setUp
    dispatch = transport.PrivacyTransportTests.dispatch

    def test_lost_response_withdraws_only_the_matching_ticket(self):
        c = self.c
        ids = [c.create_circle([3, 7], 5, **c.guard())["entity_id"]]
        c.select_entities(ids)
        args = dict(entity_ids=ids, selection_epoch=c.document.selection_epoch,
                    action="create", specification=specification(), **c.guard())
        first, second = (c.preview_design_dimension(**args) for _ in range(2))
        self.dispatch({"ok": True, "result": first}, short=True)
        self.assertEqual(c.review_design_dimension_preview(), second)
        self.dispatch({"ok": True, "result": second}, fail=True)
        with self.assertRaises(WorkbenchError):
            c._confirm_design_dimension(second["dimension_preview_id"])
        self.assertFalse(c.document.drawing.dimensions)
