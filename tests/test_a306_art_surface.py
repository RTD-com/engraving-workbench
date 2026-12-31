"""Locally executable synthetic checks for A306. No original model/target device."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from struct import pack, unpack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QTableWidget
from engraving.art_surface import build, sample
from engraving.art_surface_recipe import ArtRecipe
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Document, Drawing, WorkbenchError
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
from engraving.mcp_bridge import make_server
from engraving.spatial_design import Origin


def grid(key,rows,xy=(0,0),pitch=(1,1),datum=11):
    return HeightGrid(key,"同名",len(rows[0]),len(rows),xy,pitch,
                      b"".join(pack("<f",v) for row in rows for v in row),
                      z_basis=SOURCE_Z if datum is None else DESIGN_Z,z_datum_mm=datum,
                      design_origin=Origin("authored"))


def field(gs,r):
    return build(Drawing(height_grids=tuple(gs)),r,"结果")


def rows(g):
    return [[sample(g,i,j) for i in range(g.nx)] for j in range(g.ny)]


class Algorithms(unittest.TestCase):
    def test_three_sections_in_reverse_pick_order_keep_real_station_seams(self):
        a=grid("first",[[2,7,3],[90,90,90]],(-2,-1))
        b=grid("bend",[[12,6,2]],(-2,1))
        c=grid("last",[[9,3,-1]],(-2,4))
        r=ArtRecipe("loft_x",["last","bend","first"],[0,0,0],[True,False,False],1)
        g=field([a,b,c],r)
        self.assertEqual(g.origin_xy_mm,(-2,-1))
        self.assertEqual(g.pitch_xy_mm,(1,1))
        self.assertEqual(rows(g)[:3],[[2,7,3],[7,6.5,2.5],[12,6,2]])
        self.assertAlmostEqual(sample(g,0,3),(12*2-1)/3,places=5)
        self.assertEqual(rows(g)[-1],[-1,3,9])
        self.assertEqual(g.art_recipe.grid_ids,("last","bend","first"))
        self.assertEqual(rows(a),[[2,7,3],[90,90,90]])

    def test_same_grid_different_columns_loft_y(self):
        g=grid("scan",[[3,99,7],[4,99,9],[5,99,11]])
        r=ArtRecipe("loft_y",["scan","scan"],[0,2],[False,True],1)
        self.assertEqual(rows(field([g],r)),[[3,7,11],[4,6.5,9],[5,6,7]])

    def test_seam_off_lattice_out_of_order_unknown_and_over_budget(self):
        a=grid("a",[[1,2,3]],xy=(0,-3))
        b=grid("b",[[2,4,6]],xy=(0,1))
        c=grid("c",[[3,1,8]],xy=(0,2))
        for sources,ids,p in (([a,c],["a","c"],2),([a,b,c],["a","c","b"],1),
                               ([a,replace(b,z_basis=SOURCE_Z,z_datum_mm=None)],["a","b"],1),
                               ([a,b],["a","b"],.001)):
            with self.subTest(ids=ids,p=p):
                with self.assertRaises(ValueError): field(sources,ArtRecipe("loft_x",ids,[0]*len(ids),[False]*len(ids),p))

    def test_texture_fit_world_y_flip_interpolation_and_signed_delta(self):
        base=grid("base",[[10]*5]*3,(-4,7),(.5,2),datum=None)
        tex=grid("tex",[[0,4],[8,12]],(100,200),(3,2),datum=None)
        g=field([base,tex],ArtRecipe("texture_fit",["base","tex"],reverse=[True,True],zero_mm=4,gain=-.5))
        self.assertEqual(rows(g),[[6,6.5,7,7.5,8],[8,8.5,9,9.5,10],[10,10.5,11,11.5,12]])
        self.assertEqual((g.z_basis,g.z_datum_mm),(SOURCE_Z,None))
        self.assertEqual(g.last_xy_mm,base.last_xy_mm)
        self.assertEqual(rows(tex),[[0,4],[8,12]])

    def test_tile_does_not_duplicate_seam_or_stretch(self):
        a=grid("a",[[0]*5]*3)
        b=grid("b",[[1,2],[3,4]])
        g=field([a,b],ArtRecipe("texture_tile",["a","b"],reverse=[False,True],zero_mm=0,gain=1))
        self.assertEqual(rows(g),[[3,4,3,4,3],[1,2,1,2,1],[3,4,3,4,3]])
        self.assertEqual(g.z_range_mm,(1,4))

    def test_overlap_only_five_modes_order_and_rejection(self):
        a=grid("a",[[2,4,6],[8,10,12]])
        b=grid("b",[[10,3],[7,-1]],(1,0))
        cases={"sum":[[2,14,9],[8,17,11]],"overlay_minus_base":[[2,6,-3],[8,-3,-13]],
               "higher":[[2,10,6],[8,10,12]],"lower":[[2,4,3],[8,7,-1]],"replace":[[2,10,3],[8,7,-1]]}
        for op,want in cases.items():
            with self.subTest(op=op):
                self.assertEqual(rows(field([a,b],ArtRecipe(op,["a","b"]))),want)
        self.assertEqual(rows(field([a,b],ArtRecipe("overlay_minus_base",["b","a"]))),[[-6,3],[3,13]])
        for bad in (replace(b,origin_xy_mm=(1.5,0)),replace(b,origin_xy_mm=(4,0)),
                    replace(b,z_datum_mm=0),replace(b,pitch_xy_mm=(2,1))):
            with self.assertRaises(ValueError): field([a,bad],ArtRecipe("replace",["a","b"]))
        huge=grid("b",[[3.3e38,2],[3,4]])
        with self.assertRaises(ValueError): field([a,huge],ArtRecipe("texture_tile",["a","b"],reverse=[False,False],zero_mm=0,gain=2))

    def test_strict_fields_and_shapes(self):
        for bad in (dict(reverse=[0,1],zero_mm=0,gain=2),dict(reverse=[False,True],gain=1),
                    dict(reverse=[False,True],zero_mm=0,gain=float("nan"))):
            with self.assertRaises((ValueError,TypeError)): ArtRecipe("texture_tile",["a","b"],**bad)
        with self.assertRaises(ValueError): ArtRecipe("loft_y",["a","a"],[0,0],[False,False],1)
        with self.assertRaises(ValueError): ArtRecipe.read({"mode":"sum","grid_ids":["a","b"]})


class ReviewAndStorage(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.c=Commands()
        self.old=Drawing(height_grids=(grid("a",[[2,4],[6,8]]),grid("b",[[8,6],[4,2]])))
        self.c.document=Document(self.old)
        self.args=dict(mode="overlay_minus_base",grid_ids=["a","b"],name="相减")

    def preview(self):
        return self.c.call_local("preview_art_surface",self.args|self.c.guard(),self.root)["art_surface_preview_id"]

    def test_keyed_cancel_desktop_only_undo_and_reopen(self):
        c=self.c
        a,b=self.preview(),self.preview()
        self.assertIs(c.document.drawing,self.old)
        c._drop_art_surface(a)
        with self.assertRaises(WorkbenchError): c._commit_art_surface(a)
        self.assertNotIn("_commit_art_surface",PUBLIC_TOOLS)
        with self.assertRaises(WorkbenchError): c.call_local("_commit_art_surface",{"key":b},self.root)
        c._commit_art_surface(b)
        with self.assertRaises(WorkbenchError): c._commit_art_surface(b)
        result=c.document.drawing
        self.assertEqual(result.height_grids[:2],self.old.height_grids)
        self.assertEqual(rows(result.height_grids[-1]),[[6,2],[-2,-6]])
        self.assertFalse(result.cam_operations)
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing,self.old)
        c.redo(**c.guard())
        p=self.root/"art.cad.json"
        c.save_project_as(p,**c.guard())
        c.open_project(p,**c.guard())
        self.assertEqual(c.document.drawing.height_grids,result.height_grids)
        raw=json.loads(p.read_text("utf-8"))
        self.assertEqual(raw["schema_version"],35)
        raw["art_surface_history"][result.height_grids[-1].id]["mode"]="invented"
        p.write_text(json.dumps(raw),encoding="utf-8")
        with self.assertRaises(WorkbenchError): c.open_project(p,**c.guard())

    def test_v35_wraps_real_a303_and_a305_creation_records(self):
        from engraving.image_height import from_image
        from engraving.section_relief_recipe import Recipe
        from engraving.section_relief import generate
        from engraving.document import Entity
        from engraving.geometry import Circle
        with patch("engraving.image_height._pixels",return_value=(2,2,"gray8",bytes([7,11,3,5]))):
            tex=from_image("synthetic","bottom_left",[0,0],[1,1],0,255,name="自建明暗")
        design=generate((Entity("circle",Circle((0,0),2)),),
                        Recipe("region","triangle","none",["circle"],[1,1],0,1,2,2),"底面",0)
        c=self.c
        c.document=Document(Drawing(height_grids=(design,tex)))
        t=c.preview_art_surface("texture_tile",[design.id,tex.id],name="有来源的结果",
                                reverse=[False,False],zero_mm=0,gain=1,**c.guard())
        c._commit_art_surface(t["art_surface_preview_id"])
        before=c.document.drawing.height_grids
        self.assertEqual(rows(tex),[[3,5],[7,11]])
        for j in range(5):
            for i in range(5):
                expected = unpack("<f", pack("<f", sample(design,i,j)+sample(tex,i%2,j%2)))[0]
                self.assertEqual(sample(before[-1],i,j),expected)
        p=self.root/"combined.cad.json"
        c.save_project_as(p,**c.guard())
        payload=json.loads(p.read_text("utf-8"))
        self.assertEqual([payload[x] for x in ("schema_version","art_surface_base_schema_version",
                                               "section_relief_base_schema_version","image_height_base_schema_version")],
                         [35,34,33,32])
        c.open_project(p,**c.guard())
        self.assertEqual(c.document.drawing.height_grids,before)
        self.assertEqual(c.document.drawing.height_grids[1].image_mapping.pixels,bytes([7,11,3,5]))

    def test_replaced_document_never_accepts_old_ticket(self):
        k=self.preview()
        self.c.document=Document(self.old)
        with self.assertRaises(WorkbenchError): self.c._commit_art_surface(k)

    def test_mouse_form_can_create_and_dynamic_edits_invalidate_confirmation(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        w.commands.document=Document(self.old)
        next(a for a in w.actions() if a.text()=="艺术曲面与纹理…").trigger()
        dialog=w._operation_form
        method=next(c for c in dialog.findChildren(QComboBox) if c.findData("replace")>=0)
        method.setCurrentIndex(method.findData("replace"))
        table=dialog.findChild(QTableWidget)
        for i,key in enumerate(("a","b")):
            field=table.cellWidget(i,0)
            field.setCurrentIndex(field.findData(key))
        buttons={b.text():b for b in dialog.findChildren(QPushButton)}
        buttons["预览"].click()
        self.assertTrue(buttons["确定"].isEnabled())
        buttons["添加来源"].click()
        self.assertFalse(buttons["确定"].isEnabled())
        table.setCurrentCell(2,0)
        buttons["移除选中行"].click()
        buttons["预览"].click()
        buttons["确定"].click()
        self.assertEqual(rows(w.commands.document.drawing.height_grids[-1]),[[8,6],[4,2]])
        self.assertEqual(w.commands.document.drawing.height_grids[:2],self.old.height_grids)

    def test_mcp_to_real_desktop_confirmation(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        w.commands.document=Document(self.old)
        async def propose():
            server=make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:
                       {"ok":True,"result":w.commands.call_local(n,data,ws)}):
                return (await server.call_tool("preview_art_surface",self.args|w.commands.guard())).structured_content["result"]
        report=asyncio.run(propose())
        self.assertEqual(len(w.commands.document.drawing.height_grids),2)
        next(a for a in w.actions() if a.text()=="复核艺术曲面候选…").trigger()
        dialog=w._operation_form
        buttons={b.text():b for b in dialog.findChildren(QPushButton)}
        self.assertFalse(buttons["确定"].isEnabled())
        buttons["预览"].click()
        self.assertTrue(any("有序来源" in l.text() and "叠放面 − 基面" in l.text() for l in dialog.findChildren(QLabel)))
        buttons["确定"].click()
        self.assertEqual(w.commands.document.drawing.height_grids[-1].id,report["height_grid"]["id"])
