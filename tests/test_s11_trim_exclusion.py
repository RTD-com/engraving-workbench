"""A true source arc's retained trim pieces are not new machining candidates."""

import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
import test_s11_join_role_handoff as shared


class TrimExclusionTests(unittest.TestCase):
    helper = shared.S11JoinRoleHandoffTests
    setUp, tool, state = helper.setUp, helper.tool, helper.state
    assign, save_open = helper.assign, helper.save_open

    def fixture(self, far=False, role="ignore"):
        origin = (504_003.125, -435_110.375) if far else (7.125, -5.25)
        x, y = origin
        file = self.workspace / f"原弧待修剪-{far}.dxf"
        r12 = ezdxf.new("R12")
        ms = r12.modelspace()
        r12.layers.new("原笔画")
        r12.layers.new("边界")
        ms.add_arc((x+11., y+3.), 6., 0., 180., dxfattribs={"layer": "原笔画"})
        for offset in (8., 14.):
            ms.add_line((x+offset, y+2.), (x+offset, y+12.), dxfattribs={"layer": "边界"})
        r12.saveas(file)
        self.assertEqual(self.tool("preflight_dxf", {"path": file.name})["units"]["error"]["code"], "UNIT_REQUIRED")
        self.tool("import_dxf", {"path": file.name, "source_unit": "mm", **self.c.guard()})
        target, a, b = [item.id for item in self.c.document.drawing.entities]
        self.assign({target: role, a: "outline"})
        self.save_open(f"待裁工程-{far}.cad.json")
        spec = {"entity_id": target, "boundary_ids": [a, b], "point_mm": [x+11., y+9.]}
        return spec, origin

    def preview(self, spec):
        return self.tool("preview_contour_repair", {"spec": {"operation": "trim", **spec}, **self.c.guard()})

    def approval(self, spec, preview):
        return {"spec": {"operation": "trim", **spec}, "confirmation_token": preview["confirmation_token"], **self.c.guard()}

    def review(self, entity, origin):
        from test_engraving_intent import mark
        from test_engraving_recipe import FIELDS, TRIAL
        assignments = [mark(entity, "on_line")]
        intent = self.tool("preview_engraving_intent", {"assignments": assignments, **self.c.guard()})
        recipe = {"entity_ids": [entity], "mode": "on_line", "compensation": "none", "units": "mm",
                  "depth_mm": 1.375, "max_stepdown_mm": .75, "safety_z_mm": 3.125,
                  "stock": {"stock_id": "trim-stock", "bounds_work_mm": [-16., -6., 40., 29.], "thickness_mm": 4.5},
                  "tool": {"tool_id": "trim-flat", "kind": "flat_end", "diameter_mm": 1.125},
                  "frame": {"frame_id": "trim-origin", "origin_drawing_xy_mm": list(origin),
                            "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
                  "sources": dict.fromkeys(FIELDS, TRIAL)}
        return intent["rows"][0]["stored_contour_role"], dict(assignments=assignments, recipe=recipe,
                                                               draft_hash=intent["draft_hash"], **self.c.guard())

    def blocked(self, entity, origin):
        role, args = self.review(entity, origin)
        self.assertEqual(role, "ignore")
        before = self.state()
        result = self.tool("inspect_engraving_recipe", args, error=True)
        self.assertEqual(result["code"], "ENGRAVING_RECIPE_TARGET", result)
        self.assertNotIn("recipe_hash", result)
        self.assertEqual(self.state(), before)

    def test_open_arc_after_middle_trim_keeps_both_original_fragments_excluded_across_reopen(self):
        self._check_trim(recipe=False)

    def test_recipe_excludes_retained_arcs_until_explicit_clear(self):
        if not hasattr(self.c, "preview_engraving_recipe_toolpath"):
            self.skipTest("Requires engraving recipe toolpath")
        self._check_trim(recipe=True)

    def _check_trim(self, *, recipe):
        for far in (False, True):
            with self.subTest(far=far):
                if far:
                    self.setUp()
                spec, origin = self.fixture(far)
                before = self.state()
                original = spec["entity_id"]
                a, b = spec["boundary_ids"]
                preview = self.preview(spec)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.tool("trim_contour", spec | {"preview": True, **self.c.guard()})["preview"],
                                 preview["preview"])
                self.assertEqual(len(preview["preview"]), 2)
                for row, angles in zip(preview["preview"], ((0., 60.), (120., 180.)), strict=True):
                    self.assertEqual((row["type"], row["radius"], row["center"]),
                                     ("ARC", 6., [origin[0]+11., origin[1]+3.]))
                    self.assertAlmostEqual(row["start_angle"], angles[0], places=8)
                    self.assertAlmostEqual(row["end_angle"], angles[1], places=8)
                args = self.approval(spec, preview)
                self.assertEqual(self.tool("confirm_contour_repair", args | {"confirmation_token": "f"*64},
                                           error=True)["code"], "PREVIEW_MISMATCH")
                self.assertEqual(self.state(), before)
                with patch.object(self.c.document, "edit", wraps=self.c.document.edit) as edits:
                    result = self.tool("confirm_contour_repair", args)
                    edits.assert_called_once()
                first, second = result["entity_ids"]
                self.assertEqual(first, original)
                self.assertNotEqual(second, original)
                self.assertEqual(self.c.document.drawing.contour_roles, ((first, "ignore"), (second, "ignore"), (a, "outline")))
                self.assertEqual(self.c.document.drawing.entities[-2:], before[1].entities[-2:])
                expected = self.c.document.drawing
                self.assertEqual(self.state()[-1], before[-1])
                self.tool("undo", self.c.guard())
                self.assertIs(self.c.document.drawing, before[1])
                self.tool("redo", self.c.guard())
                self.assertIs(self.c.document.drawing, expected)
                data = self.save_open(f"保留两片-{far}.cad.json")
                self.assertEqual(data["schema_version"], 7)
                self.assertEqual(self.c.document.drawing, expected)
                if not recipe:
                    continue
                self.blocked(first, origin)
                self.blocked(second, origin)

                self.assign({second: None})
                _, req = self.review(second, origin)
                approval = self.tool("inspect_engraving_recipe", req)
                made = self.tool("preview_engraving_recipe_toolpath", req | {"recipe_hash": approval["recipe_hash"]})
                cuts = [row for row in made["steps"] if row["motion"] == "cut"]
                self.assertEqual([row["type"] for row in cuts], ["arc", "arc"])
                for row, z in zip(cuts, (-.75, -1.375), strict=True):
                    self.assertAlmostEqual(row["sweep_deg"], 60., places=8)
                    self.assertEqual(row["center_mm"], [11., 3., z])
                self.blocked(first, origin)

    def test_capacity_rejects_before_preview_and_apply_no_offset_copy_inheritance(self):
        spec, _ = self.fixture()
        previous = self.state()
        preview = self.preview(spec)
        with patch("engraving.commands.MAX_PROJECT_METADATA_ROWS", 2):
            # Exercise the live ticket first: starting another preview revokes it.
            for method, args in (("confirm_contour_repair", self.approval(spec, preview)),
                                 ("preview_contour_repair", self.approval(spec, preview)),
                                 ("trim_contour", spec | self.c.guard())):
                if method == "preview_contour_repair":
                    del args["confirmation_token"]
                denied = self.tool(method, args, error=True)
                self.assertEqual(denied["code"], "TOO_COMPLEX", denied)
                self.assertNotIn("preview", denied)
                self.assertEqual(self.state(), previous)
        a = spec["entity_id"]
        offset = self.tool("offset_contours", {"entity_ids": [a], "distance_mm": 1., "side": "right",
                                               "keep_original": True, **self.c.guard()})
        copied, = offset["entity_ids"]
        self.assertNotEqual(copied, a)
        self.assertEqual(self.c.document.drawing.contour_roles, previous[1].contour_roles)

        # Do not implicitly introduce a positive processing intent on a new fragment.
        self.assign({a: "on_line"})
        result = self.tool("trim_contour", spec | self.c.guard())
        self.assertEqual(result["entity_ids"][0], a)
        self.assertEqual(dict(self.c.document.drawing.contour_roles), {a: "on_line", spec["boundary_ids"][0]: "outline"})

    def test_actual_desktop_trim_commit_updates_both_roles_where_mcp_can_see_them(self):
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.workspace)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        self.c = window.commands
        window.show()
        spec, origin = self.fixture()
        target, a, b = spec["entity_id"], *spec["boundary_ids"]
        self.c.select_entities([target, a, b])
        next(action for action in window.actions() if action.text() == "修剪").trigger()
        app.processEvents()
        dialog = window._operation_form
        chooser = dialog.findChild(QComboBox)
        chooser.setCurrentIndex(chooser.findData(target))
        entries = {item.accessibleName(): item for item in dialog.findChildren(QLineEdit)}
        for axis, value in zip(("X", "Y"), spec["point_mm"], strict=True):
            entries[f"移除段内一点 {axis} (mm)"].setText(str(value))
        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        before = self.state()
        self.assertFalse(ok.isEnabled())
        dialog.findChild(QPushButton, "commandPreview").click()
        self.assertEqual(self.state(), before)
        self.assertTrue(ok.isEnabled())
        self.assertTrue(window.canvas._preview)
        ok.click()
        first, second = self.c.document.selection
        self.assertEqual(first, target)
        rows = self.tool("list_contour_roles", self.c.guard())["roles"]
        self.assertEqual({r["entity_id"] for r in rows if r["role"] == "ignore"}, {first, second})
        if hasattr(self.c, "preview_engraving_recipe_toolpath"):
            self.blocked(first, origin)
            self.blocked(second, origin)
        self.assertFalse(self.c.document.drawing.cam_operations)
