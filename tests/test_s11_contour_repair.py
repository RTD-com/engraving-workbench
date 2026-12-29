"""S11 with independently constructed planar geometry and no private samples."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving import storage
from engraving.commands import Commands
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Arc, BezierPath, Line


def line(c, a, b):
    return c.create_line(a, b, **c.guard())["entity_id"]


class S11ContourRepairTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.c = Commands()

    def assert_rejected_without_change(self, code, callback, c=None):
        c = c or self.c
        before = (c.get_document(), c.document.drawing, c.document.selection, c.document.selection_epoch)
        with self.assertRaises(WorkbenchError) as caught:
            callback()
        self.assertEqual(caught.exception.code, code)
        self.assertEqual((c.get_document(), c.document.drawing, c.document.selection, c.document.selection_epoch),
                         before)

    def test_only_latest_repair_can_be_confirmed_even_after_repeating_identical_preview(self):
        c = self.c
        a, b = line(c, (0, 0), (1, 0)), line(c, (1, 0), (2, 0))
        join = dict(operation="join", entity_ids=[a, b])
        offset = dict(operation="offset", entity_ids=[a], distance_mm=1, side="right")
        guard = c.guard()
        first = c.preview_contour_repair(join, **guard)["confirmation_token"]
        c.preview_contour_repair(offset, **guard)
        self.assert_rejected_without_change("PREVIEW_MISMATCH", lambda: c.confirm_contour_repair(join, first, **guard))
        latest = c.preview_contour_repair(join, **guard)["confirmation_token"]
        self.assertNotEqual(latest, first)
        self.assert_rejected_without_change("PREVIEW_MISMATCH", lambda: c.confirm_contour_repair(join, first, **guard))
        self.assertEqual(c.confirm_contour_repair(join, latest, **guard)["entity_ids"], [a])

    def test_open_two_arc_path_retains_coincident_ends_without_marking_closed_seam(self):
        for closed in (False, True):
            p = self.root / f"arc-{closed}.dxf"
            d = ezdxf.new("R12")
            points = [(-3, 0, 1), (3, 0, 1)]
            d.modelspace().add_polyline2d(points if closed else points + [(-3, 0, 0)], format="xyb", close=closed)
            d.saveas(p)
            c = Commands()
            c.import_dxf(p, source_unit="mm", **c.guard())
            report = c.inspect_contours(c.document.id, [c.document.drawing.entities[0].id])
            self.assertEqual(report["issue_counts"], {} if closed else {"coincident_endpoint": 1})
            if not closed:
                self.assertAlmostEqual(report["issues"][0]["points_mm"][0][0], -3.)

    def test_all_unpaired_endpoints_can_be_located_across_pages(self):
        c = self.c
        ids = [line(c, (0, y), (1, y)) for y in range(130)]
        r = c.inspect_contours(c.document.id, ids)
        self.assertEqual(r["unpaired_endpoint_count"], 260)
        self.assertEqual(r["branch_count"], 0)
        more = c.inspect_contours(entity_ids=ids, **c.guard(), issue_offset=256)
        self.assertEqual(len(more["unpaired_endpoints"]), 4)
        self.assertEqual({e["entity_id"] for e in more["unpaired_endpoints"]}, set(ids[-2:]))

    def test_circle_split_is_neither_a_second_intersection_nor_an_extra_duplicate(self):
        c = self.c
        first, second = [c.create_circle((0, 0), 3, **c.guard())["entity_id"] for _ in range(2)]
        tangent = line(c, (3, -2), (3, 2))
        across = line(c, (-4, 0), (4, 0))
        for other, expected in ((tangent, {"intersection": 1}), (across, {"intersection": 2}),
                                (second, {"duplicate": 1})):
            for pair in ([first, other], [other, first]):
                with self.subTest(pair=pair):
                    self.assertEqual(c.inspect_contours(c.document.id, pair)["issue_counts"], expected)

    def test_ambiguous_join_fails_before_building_every_endpoint_pair(self):
        from math import dist
        from engraving.contours import join_paths
        with patch("engraving.contours.dist", wraps=dist) as measurements:
            with self.assertRaises(ValueError):
                join_paths([Line((0, 0), (1, 0))] * 50, 1.)
            self.assertLess(measurements.call_count, 20)

    def test_diagnostics_distinguish_finite_arc_crossing_overlap_duplicate_gap_and_endpoint(self):
        p = self.root / "two-panels.dxf"
        d = ezdxf.new("R12")
        m = d.modelspace()
        m.add_line((-12, 3), (-6, 3))
        m.add_line((-6, 3), (-12, 3))
        m.add_line((-5.995, 3), (-2, 3))
        m.add_line((-2, 3), (-2, 8))
        m.add_line((-13, 3), (-10, 3))
        m.add_arc((24, 7), 5, 180, 360)
        m.add_line((24, 0), (24, 4))
        m.add_polyline2d([(50, -4), (56, -4), (56, -1), (49, -1)], close=True)
        d.saveas(p)
        c = self.c
        c.import_dxf(p, source_unit="mm", **c.guard())
        ids = [entity.id for entity in c.document.drawing.entities]
        snapshot = (c.guard(), c.document.drawing, c.document.selection, p.read_bytes())
        r = c.inspect_contours(c.document.id, ids, 0.006)

        def rows(kind, pair):
            return [row for row in r["issues"] if row["kind"] == kind
                    and row["entity_ids"] == [ids[i] for i in pair]]

        dup, = rows("duplicate", (0, 1))
        self.assertEqual(dup["points_mm"], [[-12, 3], [-6, 3]])
        hit, = rows("intersection", (5, 6))
        self.assertAlmostEqual(hit["points_mm"][0][0], 24)
        self.assertAlmostEqual(hit["points_mm"][0][1], 2)
        self.assertEqual(hit["segments"], [1, 1])
        self.assertEqual(rows("coincident_endpoint", (2, 3))[0]["points_mm"], [[-2, 3]])
        gap, = rows("gap", (0, 2))
        self.assertAlmostEqual(gap["distance_mm"], 0.005)
        self.assertEqual(rows("overlap", (0, 4))[0]["points_mm"], [[-12, 3], [-10, 3]])
        self.assertTrue(all(ids[7] not in row["entity_ids"] for row in r["issues"]))
        small = c.inspect_contours(c.document.id, ids, 0.004)
        self.assertEqual(small["gaps"], [])
        self.assertEqual(r["unlisted_issue_count"], 0)
        self.assertEqual((c.guard(), c.document.drawing, c.document.selection, p.read_bytes()), snapshot)

    def test_opposite_semicircles_not_duplicates_and_bezier_refuses_without_writing(self):
        c = self.c
        ids = [c.create_polyline([(-3, 0, b), (3, 0, 0)], **c.guard())["entity_id"] for b in (1, -1, 1)]
        r = c.inspect_contours(c.document.id, ids, 0)
        self.assertEqual([row["entity_ids"] for row in r["issues"] if row["kind"] == "duplicate"], [[ids[0], ids[2]]])
        self.assertEqual(r["issue_counts"]["coincident_endpoint"], 4)
        shape = BezierPath(((-1, 4), (0, 5), (1, 2), (3, 4)))
        d = c.document
        d.edit(replace(d.drawing, entities=d.drawing.entities + (Entity("open-bezier", shape),)))
        self.assert_rejected_without_change("UNSUPPORTED_GEOMETRY",
                                            lambda: c.inspect_contours(d.id, [ids[0], "open-bezier"]))

    def test_join_preview_bound_to_parameters_revision_and_selection_aba(self):
        c = self.c
        first, second = line(c, (-8, 4), (-3, 4)), line(c, (-2.995, 4), (2, 5))
        c.select_entities([first, second])
        spec = dict(operation="join", entity_ids=[first, second], tolerance_mm=.01)
        guard = c.guard()
        before = c.document.drawing
        preview = c.preview_contour_repair(spec, **guard)
        token = preview["confirmation_token"]
        self.assertEqual(c.document.drawing, before)
        self.assertEqual(c.guard(), guard)
        self.assertEqual(len(preview["preview"][0]["vertices"]), 4)
        self.assert_rejected_without_change("PREVIEW_MISMATCH", lambda: c.confirm_contour_repair(spec, "", **guard))
        self.assert_rejected_without_change(
            "PREVIEW_MISMATCH", lambda: c.confirm_contour_repair(spec | {"tolerance_mm": .012}, token, **guard))
        c.select_entities([first])
        c.select_entities([first, second])
        self.assertEqual(c.guard(), guard)
        self.assert_rejected_without_change("PREVIEW_MISMATCH", lambda: c.confirm_contour_repair(spec, token, **guard))
        new_token = c.preview_contour_repair(spec, **guard)["confirmation_token"]
        done = c.confirm_contour_repair(spec, new_token, **guard)
        self.assertEqual(done["entity_ids"], [first])
        self.assertEqual(done["removed_entity_ids"], [second])
        self.assert_rejected_without_change("STALE_DOCUMENT", lambda: c.confirm_contour_repair(spec, new_token, **guard))
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, before)

    def test_join_does_not_close_a_cycle_without_explicit_permission(self):
        c = self.c
        ids = [line(c, a, b) for a, b in (((1, 1), (9, 1)), ((9, 1), (6, 4)), ((6, 4), (1, 1)))]
        spec = dict(operation="join", entity_ids=ids)
        self.assert_rejected_without_change("CLOSE_NOT_APPROVED", lambda: c.preview_contour_repair(spec, **c.guard()))
        preview = c.preview_contour_repair(spec | {"allow_close": True}, **c.guard())
        self.assertTrue(preview["preview"][0]["closed"])

    def test_trim_and_offset_keep_exact_arc_and_preserve_unselected_boundary(self):
        c = self.c
        a = c.create_arc((10, 4), (7, 7), (4, 4), **c.guard())["entity_id"]
        cutter = line(c, (7, 3), (7, 10))
        spec = dict(operation="trim", entity_id=a, boundary_ids=[cutter], point_mm=(9.5, 6))
        guard = c.guard()
        r = c.preview_contour_repair(spec, **guard)
        self.assertEqual(r["preview"][0]["type"], "ARC")
        self.assertAlmostEqual(r["preview"][0]["start_angle"], 90)
        self.assertAlmostEqual(r["preview"][0]["end_angle"], 180)
        c.confirm_contour_repair(spec, r["confirmation_token"], **guard)
        self.assertEqual(c.document.drawing.entities[1].geometry, Line((7, 3), (7, 10)))
        spec = dict(operation="offset", entity_ids=[a], side="right", distance_mm=1.25)
        guard = c.guard()
        p = c.preview_contour_repair(spec, **guard)
        c.confirm_contour_repair(spec, p["confirmation_token"], **guard)
        original, _, new = (e.geometry for e in c.document.drawing.entities)
        self.assertIsInstance(original, Arc)
        self.assertIsInstance(new, Arc)
        self.assertAlmostEqual(original.radius, 3)
        self.assertAlmostEqual(new.radius, 4.25)
        self.assertEqual((new.start_angle, new.end_angle), (original.start_angle, original.end_angle))

    def test_roles_roundtrip_v7_stable_id_undo_and_prune_deleted_reference(self):
        c = self.c
        ids = [line(c, (x, 0), (x + 4, 0)) for x in (-8, -4, 10, 26)]
        legacy = self.root / "no-roles.cad.json"
        storage.save_project(c.document.drawing, legacy)
        self.assertEqual(json.loads(legacy.read_text())["schema_version"], 2)
        self.assertFalse(storage.read_project(legacy).contour_roles)
        roles = ("on_line", "region", "outline", "ignore")
        assignments = [{"entity_id": e, "role": r} for e, r in zip(ids, roles)]
        c.set_contour_roles(assignments, **c.guard())
        guard = c.guard()
        self.assertFalse(c.set_contour_roles(assignments, **guard)["changed"])
        self.assertEqual(c.guard(), guard)
        result = c.list_contour_roles(**guard, offset=1, limit=2)
        self.assertEqual(result["roles"], assignments[1:3])
        self.assertEqual(result["next_offset"], 3)
        out = self.root / "with-roles.cad.json"
        c.save_project_as(out, **guard)
        raw = json.loads(out.read_text())
        self.assertEqual(raw["schema_version"], 7)
        self.assertEqual(storage.read_project(out), c.document.drawing)

        spec = dict(operation="join", entity_ids=ids[:2], tolerance_mm=0)
        self.assert_rejected_without_change("ROLE_CONFLICT", lambda: c.preview_contour_repair(spec, **c.guard()))
        c.set_contour_roles([{"entity_id": ids[1], "role": "on_line"}], **c.guard())
        p = c.preview_contour_repair(spec, **c.guard())
        c.confirm_contour_repair(spec, p["confirmation_token"], **c.guard())
        self.assertEqual(dict(c.document.drawing.contour_roles), {ids[i]: roles[i] for i in (0, 2, 3)})
        c.undo(**c.guard())
        self.assertEqual(dict(c.document.drawing.contour_roles), dict(zip(ids, ("on_line", "on_line", "outline", "ignore"))))
        c.redo(**c.guard())
        c.set_contour_roles([{"entity_id": ids[0], "role": None}], **c.guard())
        self.assertNotIn(ids[0], dict(c.document.drawing.contour_roles))
        self.assert_rejected_without_change("INVALID_ARGUMENT",
                                            lambda: c.set_contour_roles(assignments[:1] * 2, **c.guard()))
        bad = self.root / "dangling.cad.json"
        raw["contour_roles"][0]["entity_id"] = "unknown"
        bad.write_text(json.dumps(raw))
        with self.assertRaises(WorkbenchError) as error:
            storage.read_project(bad)
        self.assertEqual(error.exception.code, "INVALID_FILE")

    def test_desktop_required_preview_invalidates_on_hide_edit_parameters_and_switch_but_not_minimize(self):
        from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow

        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        w.show()
        try:
            c = w.commands
            a = line(c, (-9, 3), (-4, 3))
            b = line(c, (-4, 3), (-4, 6))
            c.select_entities([a, b])
            action = next(x for x in w.actions() if x.text() == "拼接")
            action.trigger()
            dialog = w._operation_form
            ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
            preview = dialog.findChild(QPushButton, "commandPreview")
            before = c.guard()
            self.assertFalse(ok.isEnabled())
            ok.click()
            self.assertEqual(c.guard(), before)
            preview.click()
            self.assertTrue(bool(w.canvas._preview) and ok.isEnabled())
            w.showMinimized()
            app.processEvents()
            w.showNormal()
            app.processEvents()
            self.assertTrue(ok.isEnabled())
            dialog.hide()
            self.assertFalse(ok.isEnabled())
            self.assertFalse(w.canvas._preview)
            dialog.show()
            preview.click()
            self.assertTrue(ok.isEnabled())
            dialog.findChild(QLineEdit).setText(".02")
            self.assertFalse(ok.isEnabled())
            self.assertFalse(w.canvas._preview)
            preview.click()
            self.assertTrue(ok.isEnabled())
            next(x for x in w.actions() if x.text() == "偏移").trigger()
            self.assertFalse(ok.isEnabled())
            self.assertEqual(c.guard(), before)
            off = w._operation_form
            off_ok = off.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
            off.findChild(QPushButton, "commandPreview").click()
            self.assertTrue(off_ok.isEnabled())
            c.move_entities([a], (0, 1), **c.guard())
            self.assertFalse(off_ok.isEnabled())
            self.assertFalse(w.canvas._preview)
        finally:
            w.hide()
            w.deleteLater()
            app.processEvents()

    def test_role_document_with_height_grid_and_v6_conversion(self):
        from test_relief import png
        c = self.c
        a = line(c, (0, 6), (8, 8))
        raster = self.root / "tinymap.png"
        raster.write_bytes(png(((10, 22, 51), (4, 11, 2))))
        c.import_gray_height_grid(raster, width_mm=8, height_mm=3, z_min_mm=-5, z_max_mm=250,
                                  origin_xy_mm=(-3, 7), **c.guard())
        pure = self.root / "v6.cad.json"
        c.save_project_as(pure, **c.guard())
        self.assertEqual(json.loads(pure.read_text())["schema_version"], 6)
        c.set_contour_roles([{"entity_id": a, "role": "outline"}], **c.guard())
        combined = self.root / "v7.cad.json"
        c.save_project_as(combined, **c.guard())
        self.assertEqual(json.loads(combined.read_text())["schema_version"], 7)
        self.assertEqual(storage.read_project(combined), c.document.drawing)
        self.assertEqual(storage.read_project(pure).height_grids, c.document.drawing.height_grids)

    def test_desktop_lists_diagnoses_and_assigns_role_only_after_confirm(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QListWidget
        from engraving.desktop import WorkbenchWindow
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        try:
            c = w.commands
            a, b = line(c, (0, 0), (5, 5)), line(c, (0, 5), (5, 0))
            c.select_entities([a, b])
            baseline = c.guard()
            next(ac for ac in w.actions() if ac.text() == "断口检查").trigger()
            diag = w._operation_form
            rows = diag.findChild(QListWidget, "contourIssues")
            self.assertEqual(rows.count(), 1)
            self.assertIn("相交", rows.item(0).text())
            self.assertEqual((w.canvas._marked[0].x(), w.canvas._marked[0].y()), (2.5, -2.5))
            self.assertEqual(c.guard(), baseline)
            next(ac for ac in w.actions() if ac.text() == "设置加工角色…").trigger()
            self.assertFalse(w.canvas._marked)
            role = w._operation_form
            combo = role.findChild(QComboBox)
            self.assertEqual(combo.currentData(), "")
            combo.setCurrentIndex(combo.findData("ignore"))
            self.assertEqual(c.guard(), baseline)
            role.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            self.assertEqual(c.document.drawing.contour_roles, ((a, "ignore"), (b, "ignore")))
            self.assertFalse(c.document.drawing.cam_operations)
        finally:
            w.hide()
            w.deleteLater()
            app.processEvents()

    def test_too_dense_diagnostic_rejects_instead_of_presenting_partial_success(self):
        c = self.c
        ids = [line(c, (1, 4), (10, 4)) for _ in range(3)]
        with patch("engraving.contour_diagnostics.MAX_CANDIDATE_PAIRS", 2):
            self.assert_rejected_without_change("TOO_COMPLEX", lambda: c.inspect_contours(c.document.id, ids))
        with patch("engraving.contour_diagnostics.MAX_ENDPOINT_LINKS", 2):
            self.assert_rejected_without_change("TOO_COMPLEX", lambda: c.inspect_contours(c.document.id, ids))

    def test_strict_mcp_preview_confirm_diagnostics_and_roles_share_document(self):
        from engraving.mcp_bridge import make_server
        c = self.c
        a, b = line(c, (2, 6), (5, 6)), line(c, (5, 6), (8, 6))
        spec = dict(operation="join", entity_ids=[a, b])

        async def run():
            def request(ws, name, params):
                return {"ok": True, "result": c.call_local(name, params, ws)}
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                server = make_server(self.root)

                async def call(name, **args):
                    return (await server.call_tool(name, args)).structured_content["result"]

                r = await call("inspect_contours", entity_ids=[a, b], document_id=c.document.id)
                self.assertEqual(r["issue_counts"]["coincident_endpoint"], 1)
                guard = c.guard()
                preview = await call("preview_contour_repair", spec=spec, **guard)
                self.assertEqual(c.guard(), guard)
                r = await call("confirm_contour_repair", spec=spec, confirmation_token=preview["confirmation_token"], **guard)
                self.assertEqual(r["entity_ids"], [a])
                await call("set_contour_roles", assignments=[dict(entity_id=a, role="on_line")], **c.guard())
                roles = await call("list_contour_roles", **c.guard())
                self.assertEqual(roles["roles"], [dict(entity_id=a, role="on_line")])

        asyncio.run(run())
