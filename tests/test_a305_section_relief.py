"""Public synthetic design geometry. No original application or machine claim."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Document, Drawing, Entity, WorkbenchError
from engraving.geometry import Arc, Circle, Line, Polyline, Vertex
from engraving.height_grid import DESIGN_Z, SOURCE_Z
from engraving.mcp_bridge import make_server
from engraving.section_relief import generate
from engraving.section_relief_recipe import Recipe


def polygon(*xy):
    return Polyline(tuple(Vertex(*p) for p in xy),True)


def drawing(entities):
    return Document(Drawing(entities=tuple(entities)))


def make(items, mode="region", profile="triangle", direction="none", w=2., h=4., h1=None,
         base=0., pitch=(1.,1.), datum=None):
    r = Recipe(mode,profile,direction,tuple(e.id for e in items),pitch,base,w,h,h if h1 is None else h1)
    return generate(items,r,"样例",datum)


def sample(g, x, y):
    i,j = (round((v-a)/p) for v,a,p in zip((x,y),g.origin_xy_mm,g.pitch_xy_mm))
    assert 0 <= i < g.nx and 0 <= j < g.ny
    assert (x,y) == (g.origin_xy_mm[0]+i*g.pitch_xy_mm[0],g.origin_xy_mm[1]+j*g.pitch_xy_mm[1])
    return g.page(j*g.nx+i,1)["samples"][0]["z_mm"]


class Profiles(unittest.TestCase):
    def test_nested_hole_island_and_negative_base(self):
        shell = Entity("outer", polygon((-8,-8),(8,-8),(8,8),(-8,8)))
        hole = Entity("hole",Circle((0,0),5))
        island = Entity("island",Circle((0,0),2))
        grid = make((shell,hole,island),base=-1)
        self.assertEqual(grid.z_basis,SOURCE_Z)
        self.assertEqual(sample(grid,0,0),3)
        self.assertEqual(sample(grid,4,0),0)  # hole exterior of authored solid
        self.assertEqual(sample(grid,-8,0),-1)
        self.assertEqual(sample(grid,7,0),1)

    def test_flat_ellipse_and_cubic_are_distinguishable(self):
        a = Entity("r",polygon((0,0),(12,0),(12,12),(0,12)))
        self.assertEqual(sample(make((a,),profile="flat",w=0,h=0,base=3),5,4),3)
        for p, expected in (("triangle",1.),("ellipse",4*(7/16)**.5),("smooth",.625)):
            with self.subTest(p=p):
                self.assertAlmostEqual(sample(make((a,),profile=p,w=4,h=4),1,5),expected,places=6)

    def test_feature_box_not_free_and_edges_not_crests(self):
        a = Entity("diag",Line((-2,-2),(2,2)))
        box = make((a,),mode="feature_box")
        free = make((a,),mode="feature_free")
        self.assertEqual(sample(box,-2,2),0)
        self.assertEqual(sample(free,-2,2),4)
        self.assertEqual(sample(free,0,0),0)
        self.assertAlmostEqual(sample(free,0,1),2**.5,places=6)

    def test_direction_uses_path_length_not_x_axis_and_is_not_a_reordered_grid(self):
        a = Entity("down",Line((2,7),(2,-1)))
        for direction, values in (("forward",(2,4,6)),("reverse",(6,4,2))):
            g=make((a,),mode="directed_ridge",direction=direction,w=2,h=2,h1=6,datum=0)
            self.assertEqual([sample(g,2,y) for y in (7,3,-1)],list(values))
            self.assertEqual(sample(g,3,3),2)
            self.assertEqual(sample(g,4,3),0)
            self.assertEqual(g.z_basis,DESIGN_Z)
            self.assertEqual(g.z_datum_mm,0)

    def test_quarter_arc_direction_and_non_square_sampling(self):
        a=Entity("arc",Arc((0,0),4,0,90))
        g=make((a,),mode="directed_ridge",direction="forward",w=2,h=2,h1=6,pitch=(2,1))
        self.assertEqual(sample(g,4,0),2)
        self.assertEqual(sample(g,0,4),6)
        self.assertEqual(sample(g,0,6),0)
        self.assertEqual(g.pitch_xy_mm,(2,1))

    def test_refuses_contacts_open_area_coarse_hole_invalid_direction_and_budget(self):
        a=Entity("a",Circle((0,0),4))
        b=Entity("b",Circle((8,0),4))
        with self.assertRaises((ValueError,WorkbenchError)): make((a,b))
        with self.assertRaises((ValueError,WorkbenchError)): make((Entity("p",Line((0,0),(4,1))),))
        with self.assertRaises((ValueError,WorkbenchError)): make((a,Entity("small",Circle((.3,.3),.09))))
        with self.assertRaises(ValueError): make((a,),direction="reverse")
        with self.assertRaises(ValueError): make((a,),pitch=(1e-9,1))
        with self.assertRaises(ValueError): make((a,),mode="directed_ridge",direction="forward")
        with self.assertRaises(ValueError): make((a,),profile="invented")


class Workflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.c=Commands()
        self.item=Entity("one",Line((0,0),(4,0)))
        self.c.document=drawing((self.item,))
        self.c.select_entities(["one"])
        self.args=dict(entity_ids=["one"],mode="directed_ridge",profile="triangle",direction="forward",
                       max_pitch_xy_mm=[1,1],base_mm=0,width_mm=2,start_lift_mm=1,end_lift_mm=5,name="有向")

    def propose(self,**changes):
        return self.c.call_local("preview_section_relief",self.args|self.c.guard()|changes,self.root)

    def test_snapshot_aba_cancel_wrong_key_and_one_undo(self):
        c=self.c
        before=c.document.drawing
        t=self.propose()["section_relief_preview_id"]
        self.assertIs(before,c.document.drawing)
        next_preview=self.propose(direction="reverse")
        self.assertEqual([s["z_mm"] for s in next_preview["sampled_center_row"]["columns"]][2:7], [5,4,3,2,1])
        newer=next_preview["section_relief_preview_id"]
        c._drop_section_relief(t)
        with self.assertRaises(WorkbenchError): c._commit_section_relief(t)
        c.document.selection=()
        c.document.selection=("one",)
        with self.assertRaises(WorkbenchError): c._commit_section_relief(newer)
        t=self.propose()["section_relief_preview_id"]
        self.assertNotIn("_commit_section_relief",PUBLIC_TOOLS)
        with self.assertRaises(WorkbenchError):
            c.call_local("_commit_section_relief",{"key":t},self.root)
        c._commit_section_relief(t)
        g,=c.document.drawing.height_grids
        self.assertEqual(sample(g,4,0),5)
        self.assertEqual(c.document.drawing.entities,(self.item,))
        self.assertFalse(c.document.drawing.cam_operations)
        with self.assertRaises(WorkbenchError): c._commit_section_relief(t)
        c.undo(**c.guard())
        self.assertEqual(before,c.document.drawing)
        c.redo(**c.guard())
        self.assertEqual(c.document.drawing.height_grids,(g,))

    def test_native_history_and_malformed_envelope(self):
        c=self.c
        c._commit_section_relief(self.propose()["section_relief_preview_id"])
        g,=c.document.drawing.height_grids
        path=self.root/"grid.cad.json"
        c.save_project_as(path,**c.guard())
        c.open_project(path,**c.guard())
        self.assertEqual(c.document.drawing.height_grids,(g,))
        raw=json.loads(path.read_text("utf-8"))
        self.assertEqual(raw["schema_version"],34)
        raw["section_relief_history"][g.id]["direction"]="unknown"
        path.write_text(json.dumps(raw),encoding="utf-8")
        with self.assertRaises(WorkbenchError): c.open_project(path,**c.guard())

    def test_actual_mcp_tool_to_qt_review(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        w.commands.document=drawing((self.item,))
        w.commands.select_entities(["one"])
        async def propose():
            server=make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws,n,data:
                       {"ok":True,"result":w.commands.call_local(n,data,ws)}):
                return (await server.call_tool("preview_section_relief",
                            self.args|w.commands.guard())).structured_content["result"]
        r=asyncio.run(propose())
        self.assertFalse(w.commands.document.drawing.height_grids)
        next(a for a in w.actions() if a.text()=="复核截面浮雕候选…").trigger()
        dialog=w._operation_form
        buttons={b.text():b for b in dialog.findChildren(QPushButton)}
        self.assertFalse(buttons["确定"].isEnabled())
        buttons["预览"].click()
        self.assertTrue(any("有向" in l.text() and "机床 Z" in l.text() for l in dialog.findChildren(QLabel)))
        buttons["确定"].click()
        self.assertEqual(w.commands.document.drawing.height_grids[0].id,r["height_grid"]["id"])
