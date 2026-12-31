"""Synthetic geometric oracles. Nothing here certifies a 5.21 job or machine."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication,QComboBox,QLineEdit,QListWidget,QPushButton
from engraving.basic_surface import evaluate,read_surfaces
from engraving.free_surface import FreeSurface
from engraving.commands import Commands,PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import Document,Drawing,WorkbenchError
from engraving.mcp_bridge import make_server
from engraving.spatial_design import Origin,SpatialObject

A=(0,0,0);B=(4,0,0);C=(5,3,2);D=(1,3,1)
SECTIONS=((A,B),((0,2,4),(4,2,4)),((0,4,0),(4,4,0)))
PIPE=((3,2,1),(3,5,5))
def make(mode,rows,**kw):
    return FreeSurface("out",mode,tuple("s"+str(i) for i in range(len(rows))),rows,**kw)

class Geometry(unittest.TestCase):
    def test_skin_interpolates_with_explicit_flip_and_preserves_source(self):
        rows=(SECTIONS[0],SECTIONS[1][::-1],SECTIONS[2])
        kw=dict(vector=(0,1,0),segments=4)
        with self.assertRaises(ValueError): make("skin",rows,**kw)
        r=make("skin",rows,reverse_ids=["s1"],**kw)
        self.assertEqual(r.source_xyz_mm[1],rows[1])
        for i,(a,b) in enumerate(SECTIONS):
            self.assertEqual(evaluate(r,0,i/2),a)
            self.assertEqual(evaluate(r,1,i/2),b)
        self.assertEqual(evaluate(r,.25,.25),(1,1,2.5))  # not a ruled strip
        self.assertEqual(evaluate(r,.25,.75),(1,3,2.5))
        self.assertEqual((len(r.geometry.vertices),len(r.geometry.faces)),(18,16))
        with self.assertRaises(ValueError): evaluate(r,-.1,.2)

    def test_fold_unequal_stations_and_between_section_collapse_are_rejected(self):
        kw=dict(vector=(0,1,0),segments=4)
        for rows in ((SECTIONS[0],SECTIONS[2],SECTIONS[1]),
                     (SECTIONS[0],SECTIONS[1],((0,9,0),(4,9,0))),
                     (SECTIONS[0],SECTIONS[1],((0,4,0),(4,4,2))),
                     tuple(((0,y,0),(w,y,0)) for y,w in enumerate((100,1,1,100)))):
            with self.subTest(rows=rows),self.assertRaises(ValueError): make("skin",rows,**kw)

    def test_network_dual_rail_contacts_and_direction(self):
        network=((A,B),(D,C),(A,D),(B,C))
        dual=((A,B),(A,D),(B,C))
        for r in (make("network",network),make("dual_rail",dual)):
            self.assertEqual(r.geometry.vertices,(A,B,C,D))
            self.assertEqual(evaluate(r,.25,.5),(1.5,1.5,.625))
        with self.assertRaises(ValueError): make("dual_rail",(dual[0],dual[1],dual[2][::-1]))
        with self.assertRaises(ValueError): make("network",(*network[:3],(B,(5,3,3))))
        with self.assertRaises(ValueError): make("dual_rail",((A,B),(A,C),(B,D)))
        r=make("single_rail",((A,B),(A,D)))
        self.assertEqual(evaluate(r,1,1),(5,3,1))
        with self.assertRaises(ValueError): make("single_rail",((A,B),(B,C)))
        with self.assertRaises(ValueError): make("single_rail",((A,B),(A,(9,0,0))))

    def test_open_pipe_seam_and_normal_plane_not_axial_box(self):
        r=make("pipe",(PIPE,),vector=(1,0,0),distance_mm=5,segments=8)
        self.assertEqual(evaluate(r,0,0),(8,2,1))
        self.assertEqual(evaluate(r,1,.5),evaluate(r,0,.5))
        self.assertEqual(evaluate(r,.25,.5),(3,7.5,0))
        self.assertEqual(evaluate(r,.5,1),(-2,5,5))
        self.assertEqual((len(r.geometry.vertices),len(r.geometry.faces)),(16,16))
        self.assertIn((7,0,8),r.geometry.faces)  # welded seam; no face caps
        for kw in (dict(vector=(0,0,1)),dict(distance_mm=-5),dict(segments=2),dict(segments=True)):
            with self.subTest(kw=kw),self.assertRaises(ValueError):
                make("pipe",(PIPE,),**(dict(vector=(1,0,0),distance_mm=5,segments=8)|kw))

    def test_oblique_offsets_preserve_winding_and_bilinearly_interpolate_distances(self):
        pts=(A,(2,0,0),(2,3,4),(0,3,4)) # oriented unit normal (0,-4/5,3/5)
        r=make("offset",(pts,),distance_mm=-5)
        self.assertEqual(r.geometry.vertices[3],(0,7,1))
        w=make("corner_offset",(pts,),offsets_mm=(0,5,10,5))
        self.assertEqual(w.geometry.vertices,((0,0,0),(2,-4,3),(2,-5,10),(0,-1,7)))
        self.assertEqual(evaluate(w,.5,.5),(1,-2.5,5))
        with self.assertRaises(ValueError): make("offset",((A,B,C,D),),distance_mm=1)
        with self.assertRaises(ValueError): make("corner_offset",(pts,),offsets_mm=[0,0,0,0])
        with self.assertRaises(ValueError): make("offset",(pts,),distance_mm=1,reverse_ids=["s0"])
        with self.assertRaises(ValueError): make("offset",(pts,),distance_mm=0)
        with self.assertRaises(ValueError): make("rotational_sweep",(PIPE,),distance_mm=5)

class Workflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.c=Commands()
        self.source=SpatialObject("center","line",Origin("authored"),PIPE)
        self.old=Drawing(spatial_objects=(self.source,))
        self.c.document=Document(self.old)
        self.kw=dict(mode="pipe",source_ids=["center"],distance_mm=5,segments=8,vector=[1,0,0])

    def test_v38_roundtrip_detachment_metadata_only_edit_and_downgrade_fail_closed(self):
        c=self.c
        report=c.preview_basic_surface(**self.kw,**c.guard())
        self.assertIs(c.document.drawing,self.old)
        c._commit_surface(report["surface_preview_id"])
        drawing=c.document.drawing
        c.undo(**c.guard()); self.assertEqual(c.document.drawing,self.old)
        c.redo(**c.guard()); self.assertEqual(c.document.drawing,drawing)
        r=drawing.surface_recipes[0]
        before=c.document.drawing
        with self.assertRaises(WorkbenchError):
            c.document.edit(replace(before,surface_recipes=(replace(r,distance_mm=9),)))
        self.assertIs(c.document.drawing,before)
        changed=replace(self.source,vertices=(PIPE[0],(3,5,6)))
        self.assertEqual(r.dependencies((changed,)),{"center":"changed"})
        c.document.edit(replace(drawing,spatial_objects=(r.geometry,)))
        path=self.root/"design.cad.json"
        c.save_project_as(path,**c.guard()); c.open_project(path,**c.guard())
        self.assertEqual(c.document.drawing.surface_recipes[0],r)
        self.assertEqual(c.inspect_basic_surface(r.result_id,c.document.id,u=.5,v=1)["direct_dependencies"],
                         {"center":"missing"})
        raw=json.loads(path.read_text("utf-8"))
        self.assertEqual(raw["schema_version"],38)
        raw["schema_version"]=37
        path.write_text(json.dumps(raw),encoding="utf-8")
        with self.assertRaises(WorkbenchError): c.open_project(path,**c.guard())
        raw["schema_version"]=38
        raw["basic_surface_history"][0]["distance_mm"]=6
        path.write_text(json.dumps(raw),encoding="utf-8")
        with self.assertRaises(WorkbenchError): c.open_project(path,**c.guard())
        row=r.wire()|{"source_ids":["center"],"segments":999999}
        with self.assertRaises(ValueError): read_surfaces([row],advanced=True)

    def test_remote_candidate_never_confirms_and_manual_reversal_retires_review(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.root); self.addCleanup(app.processEvents); self.addCleanup(w.deleteLater)
        c=w.commands; c.document=Document(self.old)
        def action(label): next(a for a in w.actions() if a.text()==label).trigger()
        def buttons(d): return {b.text():b for b in d.findChildren(QPushButton)}
        action("构造基础曲面…"); d=w._operation_form
        methods=next(cb for cb in d.findChildren(QComboBox) if cb.findData("pipe")>=0)
        methods.setCurrentIndex(methods.findData("pipe")); buttons(d)["加入末尾"].click()
        for key,value in (("vector","1,0,0"),("distance_mm","5"),("segments","8")):
            d.findChild(QLineEdit,"a308_"+key).setText(value)
        buttons(d)["预览"].click();self.assertTrue(buttons(d)["确定"].isEnabled())
        d.findChild(QListWidget).setCurrentRow(0);buttons(d)["翻转所选来源方向"].click()
        self.assertFalse(buttons(d)["确定"].isEnabled());buttons(d)["取消"].click()
        self.assertIs(c.document.drawing,self.old)
        async def external():
            with patch("engraving.mcp_bridge.request_tool",side_effect=lambda ws,n,data:
                       {"ok":True,"result":c.call_local(n,data,ws)}):
                answer=await make_server(self.root).call_tool("preview_basic_surface",self.kw|c.guard())
                return answer.structured_content["result"]
        report=asyncio.run(external())
        self.assertIs(c.document.drawing,self.old)
        self.assertNotIn("_commit_surface",PUBLIC_TOOLS)
        action("复核基础曲面候选…");d=w._operation_form;buttons(d)["预览"].click();buttons(d)["确定"].click()
        self.assertEqual(c.document.drawing.spatial_objects[-1].id,report["recipe"]["result_id"])
