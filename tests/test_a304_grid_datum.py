"""Synthetic (no vendor software or private fixtures) A304 evidence and confirmation contracts."""
from base64 import b64encode
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtWidgets import QPushButton

from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
from test_a303_image_height import bmp
import test_s08_jdp_height_grid_datum_desktop as desktop


def image_grid(c, root, raw):
    path = root / "same.bmp"
    path.write_bytes(raw)
    preview = c.call_local("preview_image_height", c.guard() | {
        "path":path.name, "anchor":"top_right", "anchor_xy_mm":[-7,11],
        "pitch_xy_mm":[2,3], "black_z_mm":0, "white_z_mm":255, "name":"同名"}, root)
    return c._commit_image_height(preview["image_height_preview_id"])["height_grid"]["id"]


def token(p):
    return {k:p[k] for k in ("grid_id","preview_id","plan_hash")}


def proposal(c, root, grid_id, **overrides):
    return c.call_local("preview_height_grid_design_datum", c.guard() | dict(
        grid_id=grid_id,z_datum_mm=0,basis="drawing_reviewed",submit_to_desktop=True) | overrides, root)


class GridDatumEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_same_name_same_samples_different_original_color_only_one_datum_changes(self):
        c, r = self.c, self.root
        original = bmp()
        # In the bottom row, B=1 and B=0 both round to gray 0.
        recolored = bytearray(original)
        recolored[54] = 1
        a, b = image_grid(c,r,original), image_grid(c,r,bytes(recolored))
        old_a, old_b = c.document.drawing.height_grids
        self.assertEqual(old_a.elevations, old_b.elevations)
        self.assertNotEqual(old_a.image_mapping.pixels, old_b.image_mapping.pixels)
        self.assertNotEqual(old_a.design_origin, old_b.design_origin)
        self.assertEqual((old_a.name,old_a.nx,old_a.ny),(old_b.name,old_b.nx,old_b.ny))
        rows = c.list_height_grids(c.document.id)["height_grids"]
        self.assertEqual([s["design_origin"]["import_id"] for s in rows],
                         [old_a.image_mapping.pixel_id,old_b.image_mapping.pixel_id])
        before = c.document.drawing
        p = proposal(c,r,b)
        self.assertEqual(p["source_record"]["pixel_mapping"]["source_pixel_id"],old_b.image_mapping.pixel_id)
        self.assertIsNone(p["design_datum_before"]["z_datum_mm"])
        self.assertEqual(p["design_datum_after"],{"z_basis":DESIGN_Z,"z_datum_mm":0})
        (r/"same.bmp").write_bytes(b"this source is no longer an image")
        self.assertEqual(c._review_height_grid_datum_on_desktop(),p)
        self.assertIs(before,c.document.drawing)
        confirm = c.guard() | token(p) | {"confirmed":True}
        for extra,code in (({},"DESKTOP_CONFIRMATION_REQUIRED"),({"remote":False},"INVALID_ARGUMENT")):
            with self.subTest(extra=extra), self.assertRaises(WorkbenchError) as caught:
                c.call_local("confirm_height_grid_design_datum",confirm|extra,r)
            self.assertEqual(caught.exception.code,code)
            self.assertIs(before,c.document.drawing)
        c.confirm_height_grid_design_datum(**confirm)
        new_a,new_b = c.document.drawing.height_grids
        self.assertIs(new_a,old_a)
        self.assertEqual(new_b,replace(old_b,z_basis=DESIGN_Z,z_datum_mm=0))
        self.assertIs(new_b.image_mapping,old_b.image_mapping)
        project = r/"separate.cad.json"
        c.save_project_as(project,**c.guard())
        wire = json.loads(project.read_text("utf-8"))
        self.assertEqual(wire["image_height_sources"][b]["pixels"],b64encode(old_b.image_mapping.pixels).decode("ascii"))
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing,before)
        self.assertEqual(c.document.drawing.height_grids[1].z_basis,SOURCE_Z)
        (r/"same.bmp").unlink()
        with self.assertRaises(WorkbenchError) as dirty:
            c.open_project(project,**c.guard())
        self.assertEqual(dirty.exception.code,"UNSAVED_CHANGES")
        reopened = Commands()
        reopened.open_project(project,**reopened.guard())
        self.assertEqual(reopened.document.drawing.height_grids,(old_a,new_b))
        self.assertFalse(reopened.document.drawing.cam_operations)
        self.assertNotIn("_review_height_grid_datum_on_desktop",PUBLIC_TOOLS)

    def test_origin_grid_cannot_opt_out_stale_cancel_does_not_cancel_new_proposal(self):
        c,r = self.c,self.root
        a,b = image_grid(c,r,bmp()),image_grid(c,r,bmp())
        p = proposal(c,r,a,submit_to_desktop=False)
        self.assertTrue(p["desktop_confirmation_required"])
        q = proposal(c,r,b)
        with self.assertRaises(WorkbenchError) as invalid:
            c.call_local("confirm_height_grid_design_datum",c.guard() | token(p) | {"confirmed":False},r)
        self.assertEqual(invalid.exception.code,"PREVIEW_MISMATCH")
        self.assertEqual(c._review_height_grid_datum_on_desktop(),q)
        self.assertEqual(c.call_local("confirm_height_grid_design_datum",
                                      c.guard() | token(q) | {"confirmed":False},r)["status"],"cancelled")
        self.assertTrue(all(g.z_datum_mm is None for g in c.document.drawing.height_grids))

    def test_legacy_unknown_stays_unknown_no_implicit_origin_or_desktop_confirmation(self):
        c,r = self.c,self.root
        g = HeightGrid("legacy","同名",1,1,(0,0),(1,1),b"\0"*4,b"\1\2\3",99)
        c.document.edit(replace(c.document.drawing,height_grids=(g,)))
        p = proposal(c,r,g.id)
        self.assertEqual(p["source_record"],{"origin":None,"pixel_mapping":None})
        self.assertTrue(p["desktop_confirmation_required"])
        with self.assertRaises(WorkbenchError) as blocked:
            c.call_local("confirm_height_grid_design_datum",c.guard() | token(p) | {"confirmed":True},r)
        self.assertEqual(blocked.exception.code,"DESKTOP_CONFIRMATION_REQUIRED")
        self.assertEqual(c.document.drawing.height_grids,(g,))
        legacy = proposal(c,r,g.id,submit_to_desktop=False)
        self.assertFalse(legacy["desktop_confirmation_required"])
        c.call_local("confirm_height_grid_design_datum",c.guard() | token(legacy) | {"confirmed":True},r)
        changed, = c.document.drawing.height_grids
        self.assertEqual(changed,replace(g,z_basis=DESIGN_Z,z_datum_mm=0))
        self.assertIsNone(changed.design_origin)


class GridDatumDesktopTests(unittest.TestCase):
    _base = desktop.JDPHeightGridDatumDesktopTests
    setUpClass = classmethod(_base.setUpClass.__func__)
    setUp,action,dialog,click_action,open_form = _base.setUp,_base.action,_base.dialog,_base.click_action,_base.open_form
    press = staticmethod(_base.press)

    def test_receive_is_not_write_and_replaced_ticket_never_commits_wrong_grid(self):
        c,r = self.c,self.root
        a,b = image_grid(c,r,bmp()),image_grid(c,r,bmp())
        # Registered strict MCP, not a hand-constructed desktop ticket.
        p = self._base.call(self,"preview_height_grid_design_datum",c.guard() | dict(
            grid_id=b,z_datum_mm=-1.25,basis="drawing_reviewed",submit_to_desktop=True))
        form = self.open_form()
        before = c.document.drawing
        receive = form.findChild(QPushButton,"heightGridDatumReceive")
        self.press(receive)
        self.assertTrue(self.ui_Confirm.isEnabled(),self.ui_Status.text())
        self.assertEqual(self.ui_Grid.currentData()["id"],b)
        self.assertIn(p["source_record"]["origin"]["import_id"],self.ui_Details.toPlainText())
        self.assertIs(before,c.document.drawing)
        q = proposal(c,r,a)
        self.press(self.ui_Confirm)
        self.assertIs(before,c.document.drawing)
        self.assertEqual(c._review_height_grid_datum_on_desktop(),q)
        self.press(receive)
        self.assertEqual(self.ui_Grid.currentData()["id"],a)
        self.press(self.ui_Confirm)
        self.assertEqual([g.z_datum_mm for g in c.document.drawing.height_grids],[0,None])
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing,before)
