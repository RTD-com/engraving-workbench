"""Public synthetic pixel fixtures; these do not establish machine or vendor compatibility."""
import asyncio
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_relief import png


def bmp(top_down=False):
    # Width 3 forces 3 padding bytes per row. File BGR; in-memory RGB is different.
    top = bytes((0,0,255, 0,255,0, 255,0,0, 0,0,0))
    bottom = bytes((0,0,0, 255,255,255, 23,23,23, 0,0,0))
    body = top+bottom if top_down else bottom+top
    return (b"BM" + pack("<IHHI",54+len(body),0,0,54)
            + pack("<IiiHHIIiiII",40,3,-2 if top_down else 2,1,24,0,len(body),0,0,0,0) + body)


class ImageHeightTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "original.png"
        self.path.write_bytes(png(((0,127,255),(8,85,33))))
        self.c = Commands()
        self.args = dict(path=self.path.name, anchor="top_right", anchor_xy_mm=[-7,11],
                         pitch_xy_mm=[2,3], black_z_mm=255, white_z_mm=0, name="不对称")

    def preview(self, **changes):
        return self.c.call_local("preview_image_height", self.args | self.c.guard() | changes, self.root)

    def current(self):
        return self.c.document.drawing.height_grids

    def test_inverse_mapping_immutable_candidate_cancel_commit_and_undo(self):
        before = self.c.document.drawing
        p = self.preview()
        self.assertIs(before, self.c.document.drawing)
        self.assertEqual(p["height_grid"]["origin_xy_mm"],[-11,8])
        self.assertEqual(p["height_grid"]["last_xy_mm"],[-7,11])
        self.assertIsNone(p["height_grid"]["z_datum_mm"])
        corners = [(q["image_row"],q["image_column"],q["xy_mm"],q["design_height_mm"]) for q in p["corners"]]
        self.assertEqual(corners, [(1,0,[-11,8],247),(1,2,[-7,8],222),(0,0,[-11,11],255),(0,2,[-7,11],0)])
        # An old cancelled IPC result cannot withdraw the replacement proposal.
        t = p["image_height_preview_id"]
        p2 = self.preview(black_z_mm=0, white_z_mm=255, z_datum_mm=0)
        self.c._drop_image_height(t)
        with self.assertRaises(WorkbenchError):
            self.c._commit_image_height(t)
        self.path.unlink()  # Confirm the exact reviewed buffer, independent of further file activity.
        self.c._commit_image_height(p2["image_height_preview_id"])
        g, = self.current()
        self.assertEqual([q["z_mm"] for q in g.page(0,6)["samples"]],[8,85,33,0,127,255])
        self.assertEqual(g.z_datum_mm,0)
        self.assertEqual(g.image_mapping.pixels, bytes((0,127,255,8,85,33)))
        self.assertFalse(self.c.document.drawing.cam_operations)
        self.c.undo(**self.c.guard())
        self.assertEqual(before,self.c.document.drawing)
        self.c.redo(**self.c.guard())
        self.assertEqual(self.current(),(g,))

    def test_bmp_color_padding_both_storage_orientations_and_native_reopen(self):
        for sign in (False,True):
            f = self.root / "colors.bmp"
            f.write_bytes(bmp(sign))
            p = self.preview(path=f.name, black_z_mm=0, white_z_mm=255)
            self.c._commit_image_height(p["image_height_preview_id"])
        a,b = self.current()
        self.assertEqual(a.elevations,b.elevations)
        self.assertEqual(a.image_mapping,b.image_mapping)
        self.assertEqual(a.page(3,1)["samples"][0]["source_pixel"],
                         {"row":0,"column":0,"gray8":76,"rgb":[255,0,0]})
        self.assertEqual(a.image_mapping.pixels[:9],bytes((255,0,0,0,255,0,0,0,255)))
        self.assertEqual([q["z_mm"] for q in a.page(0,6)["samples"]],[0,255,23,76,150,29])
        project = self.root/"save.cad.json"
        self.c.save_project_as(project,**self.c.guard())
        self.assertEqual(json.loads(project.read_text("utf-8"))["schema_version"],33)
        f.unlink()
        self.c.open_project(project,**self.c.guard())
        self.assertEqual(self.current(),(a,b))

    def test_anchors_are_positions_not_image_flips(self):
        expected = {"top_left":[-7,8],"bottom_right":[-11,11],"bottom_left":[-7,11],"top_right":[-11,8]}
        for anchor, origin in expected.items():
            r = self.preview(anchor=anchor)
            self.assertEqual(r["height_grid"]["origin_xy_mm"],origin)
            self.assertEqual([c["design_height_mm"] for c in r["corners"]],[247,222,255,0])

    def test_invalid_input_and_unpublished_writer(self):
        for kw in ({"anchor":"center"},{"pitch_xy_mm":[0,2]},{"white_z_mm":255},
                   {"z_datum_mm":True},{"path":"../outside.png"}):
            with self.subTest(kw=kw), self.assertRaises(WorkbenchError):
                self.preview(**kw)
        self.assertEqual(self.current(),())
        for tool in ("_commit_image_height","confirm_image_height"):
            self.assertNotIn(tool,PUBLIC_TOOLS)
            with self.assertRaises(WorkbenchError):
                self.c.call_local(tool,{},self.root)
        b = self.root/"broken.bmp"
        b.write_bytes(bmp()[:-1])
        with self.assertRaises(WorkbenchError):
            self.preview(path=b.name)
        p = self.preview()
        with patch("engraving.image_height.monotonic", return_value=float("inf")), self.assertRaises(WorkbenchError):
            self.c._commit_image_height(p["image_height_preview_id"])
        self.assertFalse(self.current())

    def test_edit_keeps_source_and_mismatched_native_metadata_rejects(self):
        p = self.preview()
        self.c._commit_image_height(p["image_height_preview_id"])
        original, = self.current()
        args = dict(grid_id=original.id,region=[0,0,1,1],operation="add",amount_mm=2,**self.c.guard())
        trial = self.c.edit_height_grid(**args)
        self.c.edit_height_grid(**args,preview=False,plan_hash=trial["plan_hash"])
        edited, = self.current()
        self.assertNotEqual(original.elevations,edited.elevations)
        self.assertEqual(original.image_mapping,edited.image_mapping)
        file = self.root/"edit.cad.json"
        self.c.save_project_as(file,**self.c.guard())
        self.path.unlink()
        self.c.open_project(file,**self.c.guard())
        self.assertEqual(self.current(),(edited,))
        data = json.loads(file.read_text("utf-8"))
        data["image_height_sources"][original.id]["anchor_xy_mm"]=[123,456]
        file.write_text(json.dumps(data),encoding="utf-8")
        with self.assertRaises(WorkbenchError):
            self.c.open_project(file,**self.c.guard())
        self.assertEqual(self.current(),(edited,))

    def test_mcp_preview_desktop_confirm_and_manual_cancel(self):
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        c = w.commands
        async def schema_preview():
            server = make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws,n,data:
                       {"ok":True,"result":c.call_local(n,data,ws)}):
                return (await server.call_tool("preview_image_height", self.args | c.guard())).structured_content["result"]
        trial = asyncio.run(schema_preview())
        self.assertFalse(c.document.drawing.height_grids)
        next(a for a in w.actions() if a.text()=="复核图像高度候选…").trigger()
        form = w._operation_form
        buttons = {b.text():b for b in form.findChildren(QPushButton)}
        self.assertFalse(buttons["确定"].isEnabled())
        buttons["预览"].click()
        self.assertTrue(any("图像行 1" in label.text() for label in form.findChildren(QLabel)))
        buttons["确定"].click()
        self.assertEqual(c.document.drawing.height_grids[0].id, trial["height_grid"]["id"])
        c.undo(**c.guard())
        with patch.object(QFileDialog,"getOpenFileName",return_value=(str(self.path),"PNG")):
            next(a for a in w.actions() if a.text()=="图像转设计高度…").trigger()
        form = w._operation_form
        for field,value in zip(form.findChildren(QLineEdit),("manual","0","0","2","3","0","255",""),strict=True):
            field.setText(value)
        buttons = {b.text():b for b in form.findChildren(QPushButton)}
        buttons["预览"].click()
        self.assertTrue(buttons["确定"].isEnabled())
        buttons["取消"].click()
        self.assertFalse(c.document.drawing.height_grids)
        with self.assertRaises(WorkbenchError):
            c._review_image_height()
