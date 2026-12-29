"""S13 setup declarations with synthetic geometry only; no controller paths."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving import cam, storage
from engraving.commands import Commands
from engraving.document import CamOperation, Entity, WorkbenchError
from engraving.geometry import Arc

SPEC = {"mode": "on_line", "work_origin_mm": [-10, 5], "stock_bounds_mm": [0, 0, 60, 50],
        "tool_diameter_mm": 2, "depth_mm": 3, "max_stepdown_mm": 1, "safety_z_mm": 6}


def add_line(c, points):
    return c.create_line(*points, **c.guard())["entity_id"]


def attach_existing(c, ids, values=SPEC, request_id="setup-job"):
    guard = c.guard()
    draft = c.cam_preview(ids, values, **guard)
    return c.cam_commit(ids, values, **guard, plan_hash=draft["plan_hash"],
                        request_id=request_id)["operation_id"]


def declare(params, tag="baseline", kind="flat_end"):
    t = dict(tool_id=f"tool-{tag}", kind=kind, diameter_mm=params["tool_diameter_mm"])
    if kind == "v_bit":
        t.update(included_angle_deg=60, tip_diameter_mm=0.2)
    return {
        "units": "mm", "stock": {"stock_id": f"stock-{tag}", "bounds_work_mm": list(params["stock_bounds_mm"]),
                                 "thickness_mm": 9.5},
        "tool": t,
        "frame": {"frame_id": f"frame-{tag}", "origin_drawing_xy_mm": list(params["work_origin_mm"]),
                  "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
        "sources": {key: "operator_confirmed" for key in ("stock", "tool", "frame", *params)},
    }


class S13MachiningSetupTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.c = Commands()

    def sample(self, c=None):
        c = c or self.c
        ids = [add_line(c, ((-6, 9), (8, 13)))]
        op = attach_existing(c, ids)
        params = c.get_machining_setup(op, **c.guard())["parameters"]
        return ids, op, params

    def assert_atomic_reject(self, code, callback, c=None):
        c = c or self.c
        old = (c.guard(), c.document.drawing, c.document.selection, c.get_document())
        with self.assertRaises(WorkbenchError) as caught:
            callback()
        self.assertEqual(caught.exception.code, code)
        self.assertEqual((c.guard(), c.document.drawing, c.document.selection, c.get_document()), old)
        return caught.exception

    def test_legacy_unknown_and_v8_per_operation_values_transform_provenance_and_reopen(self):
        c = self.c
        ids, one, params = self.sample()
        v3 = self.root / "legacy.cad.json"
        c.save_project_as(v3, **c.guard())
        # Construct the earlier schema on disk rather than dropping new bindings from the writer.
        older = json.loads(v3.read_text())
        older["schema_version"] = 3
        for field in ("groups", "sources", "height_grids", "contour_roles"):
            del older[field]
        for item in older["cam_operations"]:
            for field in ("machining_setup", "enabled", "dependency_hash"):
                del item[field]
        v3.write_text(json.dumps(older), encoding="utf-8")
        c.open_project(v3, **c.guard())
        unknown = c.get_machining_setup(one, **c.guard())
        self.assertEqual((unknown["status"], unknown["setup"]), ("unknown", None))
        self.assertIn("declared_coordinate_frame", unknown["missing"])
        self.assertEqual(unknown["parameters"], params)

        two_id = add_line(c, ((83, -26), (85, -19)))
        second_params = SPEC | {"work_origin_mm": [80, -30], "stock_bounds_mm": [-1, -1, 15, 20],
                                "tool_diameter_mm": 1.75}
        two = attach_existing(c, [two_id], second_params, request_id="independent")
        p2 = c.get_machining_setup(two, **c.guard())["parameters"]
        records = {one: declare(params, "west"), two: declare(p2, "east", "v_bit")}
        records[one]["sources"].update(tool="approved_process_sheet", work_origin_mm="drawing_reviewed")
        records[two]["stock"]["thickness_mm"] = 2
        for op, spec in records.items():
            guard = c.guard()
            before = c.document.drawing
            draft = c.preview_machining_setup(op, spec, **guard)
            self.assertEqual(draft["checked_entity_count"], 1)
            self.assertEqual(c.document.drawing, before)
            result = c.commit_machining_setup(op, spec, draft["confirmation_token"], **guard)
            self.assertEqual(result["setup"], spec)
        conflicting = deepcopy(records[two])
        conflicting["tool"]["tool_id"] = records[one]["tool"]["tool_id"]
        self.assert_atomic_reject("SETUP_ID_CONFLICT",
                                  lambda: c.preview_machining_setup(two, conflicting, **c.guard()))
        conflicting = deepcopy(records[two])
        conflicting["frame"]["frame_id"] = records[one]["frame"]["frame_id"]
        self.assert_atomic_reject("SETUP_ID_CONFLICT",
                                  lambda: c.preview_machining_setup(two, conflicting, **c.guard()))
        first = c.get_machining_setup(one, **c.guard())
        other = c.get_machining_setup(two, **c.guard())
        self.assertEqual(first["drawing_to_work_xy"], [1, 0, 10, 0, 1, -5])
        self.assertEqual(first["work_to_drawing_xy"], [1, 0, -10, 0, 1, 5])
        self.assertEqual(other["drawing_to_work_xy"], [1, 0, -80, 0, 1, 30])
        self.assertEqual(first["warning_codes"], [])
        self.assertEqual(other["warning_codes"],
                         ["DEPTH_EXCEEDS_STOCK_THICKNESS", "LEGACY_PREVIEW_DOES_NOT_MODEL_TOOL_PROFILE"])
        self.assertEqual(first["setup"]["sources"]["tool"], "approved_process_sheet")
        self.assertEqual(first["scope"], "offline_setup_record_only")
        c.cam_reorder([two, one], **c.guard())
        out = self.root / "explicit.cad.json"
        c.save_project_as(out, **c.guard())
        old = json.loads(v3.read_text())
        new = json.loads(out.read_text())
        self.assertEqual(new["schema_version"], 9)
        self.assertEqual(old["cam_operations"][0]["parameters"], new["cam_operations"][1]["parameters"])
        c.open_project(out, **c.guard())
        self.assertEqual([row["operation_id"] for row in c.cam_list(c.document.id)["operations"]], [two, one])
        for op, spec in records.items():
            self.assertEqual(c.get_machining_setup(op, **c.guard())["setup"], spec)
        self.assertEqual(c.document.drawing.entities[0].geometry.start, (-6, 9))
        self.assertEqual(c.document.drawing.entities[0].id, ids[0])

    def test_validation_requires_explicit_basis_all_sources_and_exact_recorded_values(self):
        c = self.c
        _, op, params = self.sample()
        good = declare(params)
        variants = (
            ("units", "cm"), ("stock.thickness_mm", True), ("frame.z_zero", "machine_home"),
            ("frame.xy_axes", "rotated"), ("frame.origin_drawing_xy_mm", [0, 0]),
            ("tool.diameter_mm", 2.000000001), ("stock.bounds_work_mm", [0, 0, 59, 50]),
            ("sources.work_origin_mm", ""), ("tool.kind", "unspecified"),
        )
        for key, value in variants:
            with self.subTest(key):
                bad = deepcopy(good)
                head, _, tail = key.partition(".")
                if tail:
                    bad[head][tail] = value
                else:
                    bad[head] = value
                self.assert_atomic_reject("INVALID_MACHINING_SETUP",
                                          lambda: c.preview_machining_setup(op, bad, **c.guard()))
        tool = declare(params, kind="v_bit")
        tool["tool"]["included_angle_deg"] = 180
        self.assert_atomic_reject("INVALID_MACHINING_SETUP",
                                  lambda: c.preview_machining_setup(op, tool, **c.guard()))
        bad = deepcopy(good)
        del bad["sources"]["mode"]
        self.assert_atomic_reject("INVALID_MACHINING_SETUP",
                                  lambda: c.preview_machining_setup(op, bad, **c.guard()))

    def test_token_rejects_parameter_rebind_selection_aba_and_old_version(self):
        c = self.c
        ids, op, params = self.sample()
        c.select_entities(ids)
        spec = declare(params)
        guard = c.guard()
        draft = c.preview_machining_setup(op, spec, **guard)
        token = draft["confirmation_token"]
        changed = deepcopy(spec)
        changed["sources"]["tool"] = "drawing_reviewed"
        self.assert_atomic_reject("PREVIEW_MISMATCH",
                                  lambda: c.commit_machining_setup(op, changed, token, **guard))
        c.select_entities([])
        c.select_entities(ids)
        self.assert_atomic_reject("PREVIEW_MISMATCH", lambda: c.commit_machining_setup(op, spec, token, **guard))
        new = c.preview_machining_setup(op, spec, **guard)["confirmation_token"]
        c.commit_machining_setup(op, spec, new, **guard)
        self.assert_atomic_reject("STALE_DOCUMENT", lambda: c.commit_machining_setup(op, spec, new, **guard))
        c.undo(**c.guard())
        self.assertEqual(c.get_machining_setup(op, **c.guard())["status"], "unknown")
        c.redo(**c.guard())
        self.assertEqual(c.get_machining_setup(op, **c.guard())["setup"], spec)
        again = c.preview_machining_setup(op, spec, **c.guard())["confirmation_token"]
        guard = c.guard()
        self.assertFalse(c.commit_machining_setup(op, spec, again, **guard)["changed"])
        self.assertEqual(c.guard(), guard)

    def test_newest_preview_wins_across_setup_and_geometry_in_both_directions(self):
        c = self.c
        ids, op, params = self.sample()
        spec = declare(params)
        guard = c.guard()
        def preview():
            return c.preview_machining_setup(op, spec, **guard)["confirmation_token"]

        def reject(key):
            self.assert_atomic_reject("PREVIEW_MISMATCH", lambda: c.commit_machining_setup(op, spec, key, **guard))

        first = preview()
        second = preview()
        reject(first)
        repair = dict(operation="offset", entity_ids=ids, side="right", distance_mm=0.25)
        other = c.preview_contour_repair(repair, **guard)["confirmation_token"]
        reject(second)
        live = preview()
        self.assert_atomic_reject("PREVIEW_MISMATCH", lambda: c.confirm_contour_repair(repair, other, **guard))
        c.commit_machining_setup(op, spec, live, **guard)
        current = c.guard()
        same = c.preview_machining_setup(op, spec, **current)["confirmation_token"]
        self.assertFalse(c.commit_machining_setup(op, spec, same, **current)["changed"])
        self.assert_atomic_reject("PREVIEW_MISMATCH", lambda: c.commit_machining_setup(op, spec, same, **current))

    def test_v22_tracks_setup_roles_and_unchanged_tool_after_scaling(self):
        import ezdxf
        c = self.c
        path = self.root / "stock.dxf"
        src = ezdxf.new("R12")
        src.modelspace().add_line((-6, 9), (8, 13))
        src.saveas(path)
        c.import_dxf(path, source_unit="mm", preserve_layer_state=True,
                     track_r12_source_ordinals=True, **c.guard())
        key = c.document.drawing.entities[0].id
        c.set_contour_roles([dict(entity_id=key, role="on_line")], **c.guard())
        op = attach_existing(c, [key])
        setup = declare(c.get_machining_setup(op, **c.guard())["parameters"], kind="v_bit")
        ticket = c.preview_machining_setup(op, setup, **c.guard())["confirmation_token"]
        c.commit_machining_setup(op, setup, ticket, **c.guard())
        file = self.root / "setup.cad.json"
        c.save_project_as(file, **c.guard())
        data = json.loads(file.read_bytes())
        self.assertEqual((data["schema_version"], data["design_schema_version"]), (22, 9))
        path.unlink()
        c.open_project(file, **c.guard())
        index = c.inspect_r12_source_index(**c.guard())
        def source_state():
            return c.inspect_r12_source_index(**c.guard(), source_id=index["source_id"],
                source_sha256=index["source_sha256"], ordinals=[1])["rows"][0]["status"]
        self.assertEqual(source_state(), "unchanged")
        self.assertEqual(c.document.drawing.contour_roles, ((key, "on_line"),))
        self.assertEqual(c.get_machining_setup(op, **c.guard())["setup"], setup)
        c.scale_entities([key], [-6, 9], 1.25, **c.guard())
        state = c.get_machining_setup(op, **c.guard())
        self.assertEqual((source_state(), state["status"], state["setup"]["tool"]),
                         ("modified", "stale", setup["tool"]))
        c.undo(**c.guard())
        self.assertEqual(c.get_machining_setup(op, **c.guard())["status"], "declared")
        self.assertEqual(source_state(), "unchanged")

    def test_far_frame_loses_independent_island_despite_representable_outer_and_corners(self):
        c = self.c
        border = c.create_circle((30, 20), 14, **c.guard())["entity_id"]
        island = c.create_circle((34.1, 23), 3, **c.guard())["entity_id"]
        x = 2**40
        params = cam.parameters(SPEC | {"mode": "eccentric_pocket", "stepover_mm": 1.5,
                                        "work_origin_mm": [-x, -5], "stock_bounds_mm": [x, 0, x + 60, 50]})
        # Independently construct an old-format entry to exercise S13 without relying on CAM path creation.
        doc = c.document
        source = cam.geometry_fingerprint(list(doc.drawing.entities))
        old = CamOperation("legacy-precision", "synthetic-record", "f" * 64, source, (border, island),
                           json.dumps(params, sort_keys=True))
        doc.edit(replace(doc.drawing, cam_operations=(old,)))
        failure = self.assert_atomic_reject(
            "SETUP_PRECISION", lambda: c.preview_machining_setup(old.id, declare(params), **c.guard()))
        self.assertIn(island, str(failure))
        self.assertIn("圆心", str(failure))
        self.assertNotIn(border, str(failure))

    def test_circle_true_extent_rejects_even_when_float_box_touches_wall(self):
        c = self.c
        x = 2**53
        circle = "full-arc-reference"
        doc = c.document
        doc.edit(replace(doc.drawing, entities=(Entity(circle, Arc((x, 10), 4, 90, 450)),)))
        params = cam.parameters(SPEC | {"mode": "round_pocket", "stepover_mm": 2,
                                        "work_origin_mm": [x, 0],
                                        "stock_bounds_mm": [-4, 0, 4 - 2e-12, 20]})
        doc = c.document
        old = CamOperation("legacy-circle", "synthetic-record", "f" * 64,
                           cam.geometry_fingerprint(list(doc.drawing.entities)), (circle,),
                           json.dumps(params, sort_keys=True))
        doc.edit(replace(doc.drawing, cam_operations=(old,)))
        failure = self.assert_atomic_reject("SETUP_OUT_OF_STOCK",
                                           lambda: c.preview_machining_setup(old.id, declare(params), **c.guard()))
        self.assertIn("0°", str(failure))

    def test_refresh_retains_setup_but_refuses_new_geometry_outside_stock(self):
        c = self.c
        ids, op, params = self.sample()
        spec = declare(params)
        token = c.preview_machining_setup(op, spec, **c.guard())["confirmation_token"]
        c.commit_machining_setup(op, spec, token, **c.guard())
        c.move_entities(ids, (1.5, 2), **c.guard())
        stale = c.get_machining_setup(op, **c.guard())
        self.assertEqual((stale["status"], stale["setup"]), ("stale", spec))
        self.assert_atomic_reject("STALE_OPERATION", lambda: c.preview_machining_setup(op, spec, **c.guard()))
        refresh = c.cam_refresh_preview(op, **c.guard())
        c.cam_refresh_commit(op, **c.guard(), refresh_hash=refresh["refresh_hash"])
        self.assertEqual(c.get_machining_setup(op, **c.guard())["status"], "declared")
        self.assertEqual(c.get_machining_setup(op, **c.guard())["setup"], spec)
        c.move_entities(ids, (100, 0), **c.guard())
        self.assert_atomic_reject("SETUP_OUT_OF_STOCK", lambda: c.cam_refresh_preview(op, **c.guard()))

    def test_v8_can_hold_previous_roles_and_grids_and_reject_tampered_setup(self):
        from test_relief import png
        c = self.c
        ids, op, params = self.sample()
        raster = self.root / "map.png"
        raster.write_bytes(png(((12, 22), (4, 8))))
        c.import_gray_height_grid(raster, width_mm=4, height_mm=2, z_min_mm=0, z_max_mm=5, origin_xy_mm=(2, 3), **c.guard())
        c.set_contour_roles([dict(entity_id=ids[0], role="on_line")], **c.guard())
        spec = declare(params)
        token = c.preview_machining_setup(op, spec, **c.guard())["confirmation_token"]
        c.commit_machining_setup(op, spec, token, **c.guard())
        good = self.root / "combined.cad.json"
        c.save_project_as(good, **c.guard())
        self.assertEqual(storage.read_project(good), c.document.drawing)
        raw = json.loads(good.read_text())
        raw["cam_operations"][0]["machining_setup"]["tool"]["diameter_mm"] = 4
        bad = self.root / "wrong.cad.json"
        bad.write_text(json.dumps(raw))
        self.assert_atomic_reject("INVALID_FILE", lambda: c.open_project(bad, **c.guard()))

    def test_reopen_checks_current_geometry_but_keeps_stale_setup_for_review(self):
        c = self.c
        ids, op, params = self.sample()
        spec = declare(params, kind="v_bit")
        preview = c.preview_machining_setup(op, spec, **c.guard())
        c.commit_machining_setup(op, spec, preview["confirmation_token"], **c.guard())
        good = self.root / "in-stock.cad.json"
        c.save_project_as(good, **c.guard())
        data = json.loads(good.read_bytes())
        row = data["cam_operations"][0]
        row["parameters"]["stock_bounds_mm"] = [0, 0, 1, 1]
        row["machining_setup"]["stock"]["bounds_work_mm"] = [0, 0, 1, 1]
        bad = self.root / "shrunk.cad.json"
        bad.write_text(json.dumps(data))
        self.assert_atomic_reject("INVALID_FILE", lambda: c.open_project(bad, **c.guard()))
        c.move_entities(ids, (80, 1), **c.guard())
        stale = self.root / "stale.cad.json"
        c.save_project_as(stale, **c.guard())
        c.open_project(stale, **c.guard())
        self.assertEqual(c.get_machining_setup(op, **c.guard())["status"], "stale")

    def test_v8_refuses_nonrepresentable_tip_diameter(self):
        c = self.c
        _, op, params = self.sample()
        spec = declare(params, kind="v_bit")
        preview = c.preview_machining_setup(op, spec, **c.guard())
        c.commit_machining_setup(op, spec, preview["confirmation_token"], **c.guard())
        good = self.root / "v-bit.cad.json"
        c.save_project_as(good, **c.guard())
        original = good.read_text(encoding="utf8")
        self.assertIn('"tip_diameter_mm": 0.2', original)
        bad = self.root / "underflow.cad.json"
        bad.write_text(original.replace('"tip_diameter_mm": 0.2', '"tip_diameter_mm": -1e-900'), encoding="utf8")
        self.assert_atomic_reject("INVALID_FILE", lambda: c.open_project(bad, **c.guard()))

    def test_strict_mcp_uses_same_setup_confirmation(self):
        from engraving.mcp_bridge import make_server
        c = self.c
        _, op, params = self.sample()
        spec = declare(params)
        async def run():
            def request(ws, name, args):
                return {"ok": True, "result": c.call_local(name, args, ws)}
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                server = make_server(self.root)

                async def call(name, **args):
                    return (await server.call_tool(name, {"operation_id": op, **c.guard(), **args})).structured_content["result"]
                self.assertEqual((await call("get_machining_setup"))["status"], "unknown")
                draft = await call("preview_machining_setup", spec=spec)
                result = await call("commit_machining_setup", spec=spec, confirmation_token=draft["confirmation_token"])
                self.assertEqual(result["setup"], spec)
        asyncio.run(run())

    def test_desktop_requires_preview_and_discards_confirmation_when_hidden_or_editing_sources(self):
        from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.machining_setup_panel import MENU_TITLE
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        w.show()
        try:
            c = w.commands
            key = add_line(c, ((-6, 9), (8, 13)))
            op = attach_existing(c, [key], SPEC | {"tool_diameter_mm": 1.23456789, "depth_mm": 3.28})
            next(a for a in w.actions() if a.text() == MENU_TITLE).trigger()
            dlg = w._operation_form
            dlg.findChild(QComboBox, "machiningOperation").setCurrentIndex(1)
            for name, text in (("setupStockId", "plank"), ("setupThickness", "12"), ("setupToolId", "T-7"),
                               ("setupFrameId", "zero-left")):
                dlg.findChild(QLineEdit, name).setText(text)
            dlg.findChild(QComboBox, "setupToolKind").setCurrentIndex(1)
            dlg.findChild(QCheckBox, "setupAxes").setChecked(True)
            dlg.findChild(QComboBox, "setupAllSources").setCurrentIndex(1)
            ok = dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
            preview = dlg.findChild(QPushButton, "commandPreview")
            guard = c.guard()
            self.assertFalse(ok.isEnabled())
            preview.click()
            self.assertTrue(ok.isEnabled())
            from PySide6.QtWidgets import QPlainTextEdit
            report = dlg.findChild(QPlainTextEdit, "machiningSetupReview").toPlainText()
            for value in ("1.23456789 mm", "3.28 mm", "层深上限", "虚拟安全高度"):
                self.assertIn(value, report)
            self.assertIn("1 个对象", w.status.text())
            source = dlg.findChild(QComboBox, "setupSource_depth_mm")
            self.assertIn("3.28 mm", source.parentWidget().layout().labelForField(source).text())
            self.assertEqual(c.guard(), guard)
            dlg.hide()
            self.assertFalse(ok.isEnabled())
            dlg.show()
            preview.click()
            self.assertTrue(ok.isEnabled())
            dlg.findChild(QComboBox, "setupSource_tool").setCurrentIndex(3)
            self.assertFalse(ok.isEnabled())
            preview.click()
            ok.click()
            self.assertEqual(c.get_machining_setup(op, **c.guard())["setup"]["sources"]["tool"],
                             "approved_process_sheet")
        finally:
            w.hide()
            w.deleteLater()
            app.processEvents()
