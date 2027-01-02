"""A413 public, synthetic only. A saved edit is NOT an executable path."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from engraving import fixture_setup, process_catalog
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Circle, Polyline, Vertex
from engraving.path_edit import split_row
from engraving.storage import read_project, save_project


class PathEdits(TestCase):
    def setUp(self):
        self.c=c=Commands()
        cat=process_catalog.read_rows([dict(kind="tool",key=k,version=1,archived=False,
            value=dict(name=k,group="",unit="mm",fields=dict(shape="flat_end",diameter=d)))
            for k,d in (("mill",1),("fine",.5))])
        pose=dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
        fixture=dict(unit="mm",model_to_work=pose,stock_to_work=pose,work_to_device=pose,
                     stock_bounds=[0,0,-8,32,22,0],device_bounds=[-1,-1,-9,33,23,9],
                     clamps_stock=[],material_ref=None)
        rect=Polyline(tuple(Vertex(x,y) for x,y in [(2,3),(17,3),(17,13),(2,13)]),closed=True)
        c.document.edit(replace(c.document.drawing,process_catalog=cat,
            entities=(Entity("outline",rect),Entity("round",Circle((22,10),4))),
            fixture_setup_json=fixture_setup.encode(fixture,cat)))
        base=dict(mode="declared_region",tool_id="mill..v1",tool_diameter_mm=1,depth_mm=2,
                  max_stepdown_mm=1,work_origin_mm=[0,0],stock_bounds_mm=[0,0,32,22],
                  safety_z_mm=2,island_ids=[],window_ids=[])
        self.jobs=[]
        for target,params in (("outline",dict(strategy="raster",stepover_mm=1)),
                              ("round",dict(strategy="edge",edge_passes=1,edge_allowance_mm=0))):
            t=c.preview_process_tree(dict(action="create_planar",entity_ids=[target],
                         parameters=dict(base,boundary_id=target,**params)),**c.guard())
            self.jobs.append(c._commit_tree(t["tree_preview_id"])["operation_id"])

    def propose(self,s):
        return self.c.preview_path_edit(s,**self.c.guard())

    def commit(self,s):
        self.c._commit_path_edit(self.propose(s)["path_edit_preview_id"])

    def read(self,i=0,rest=None,**kw):
        return self.c.read_path_edit(self.jobs[i],**self.c.guard(),rest_tool=rest,**kw)

    def spec(self,i=0,rest=None,**patch):
        r=self.read(i,rest)
        return dict(action="apply",operation=self.jobs[i],rest_tool=rest,template=None,fields={},
                    order=[],previous_edit=r["edit_hash"],current_base=r["current_base"])|patch

    def test_template_parent_and_local_override_recalculate_other_design(self):
        self.commit(dict(action="template",name="轮廓基础",parent=None,fields={"pieces":2,"depth_mm":1.5}))
        self.commit(dict(action="template",name="细分",parent="轮廓基础",fields={"pieces":3}))
        self.commit(self.spec(i=1,template="细分",fields={"pieces":4}))
        r=self.read(1,limit=100)
        self.assertFalse(r["includes_link_moves"]);self.assertFalse(r["machine_output_allowed"])
        self.assertEqual({p["parts"] for p in r["rows"]},{4})
        self.assertEqual({p["end_mm"][2] for p in r["rows"]},{-1,-1.5})
        self.assertTrue(all(p["type"]=="arc" for p in r["rows"]))
        self.assertEqual(json.loads(self.c.document.drawing.cam_operations[1].settings_json)["depth_mm"],2)

    def test_signed_arc_and_line_splits_preserve_endpoints(self):
        for sweep in (90,-90):
            row=dict(type="arc",start_mm=[6,2,-1],end_mm=[4,2+(2 if sweep>0 else -2),-1],
                     center_mm=[4,2,-1],radius_mm=2,start_angle_deg=0,sweep_deg=sweep)
            out=list(split_row(row,3))
            self.assertEqual(out[0]["start_mm"],row["start_mm"]);self.assertEqual(out[-1]["end_mm"],row["end_mm"])
            self.assertEqual(sum(p["sweep_deg"] for p in out),sweep)
            self.assertEqual(out[0]["end_mm"],out[1]["start_mm"])
        line=list(split_row(dict(type="line",start_mm=[3,9,-1],end_mm=[7,5,-1]),2))
        self.assertEqual(line[0]["end_mm"],[5,7,-1]); self.assertEqual(line[1]["start_mm"],line[0]["end_mm"])

    def test_a411_four_independent_corner_paths_custom_order_per_level(self):
        r=self.read(0,"fine..v1");self.assertEqual(r["layers"][0]["source_paths"],[0,1,2,3])
        self.commit(self.spec(rest="fine..v1",order=[2,0,3,1],fields={"pieces":2}))
        result=self.read(0,"fine..v1",limit=100)
        for layer in result["layers"]:self.assertEqual(layer["edited_order"],[2,0,3,1])
        self.assertEqual([row["path_ref"] for row in result["rows"][:4]],[[0,2]]*4)
        self.assertTrue(all(row["motion"]=="cut" for row in result["rows"]))
        with self.assertRaises(WorkbenchError):
            self.propose(self.spec(rest="fine..v1",fields={"depth_mm":1}))

    def test_source_change_preserves_manual_record_rebind_requires_two_hashes(self):
        self.commit(self.spec(i=1,fields={"pieces":2})); before=self.read(1)
        saved=before["saved_edit"]
        self.c.move_entities(["round"],(1,0),**self.c.guard())
        with self.assertRaises(WorkbenchError):self.read(1)
        c=self.c
        x=c.preview_process_tree(dict(action="refresh",operation_id=self.jobs[1]),**c.guard())
        c._commit_tree(x["tree_preview_id"])
        new=self.read(1);self.assertTrue(new["conflict"]);self.assertEqual(new["saved_edit"],saved)
        self.assertNotEqual(new["current_base"],before["current_base"])
        with self.assertRaises(WorkbenchError):self.propose(self.spec(i=1,fields={"pieces":2}))
        with self.assertRaises(WorkbenchError):self.propose(self.spec(i=1,action="rebind",previous_edit=None))
        self.commit(self.spec(i=1,action="rebind",fields={"pieces":3}))
        self.assertFalse(self.read(1)["conflict"])
        c.undo(**c.guard());self.assertTrue(self.read(1)["conflict"])
        self.assertEqual(self.read(1)["saved_edit"],saved)

    def test_record_contains_no_motion_and_roundtrip_recomputes(self):
        self.commit(self.spec(i=1,fields={"pieces":2})); old=self.read(1,limit=100)
        with TemporaryDirectory() as root:
            p=Path(root)/"public.json";save_project(self.c.document.drawing,p)
            payload=json.loads(p.read_text("utf-8"))
            self.assertEqual(payload["schema_version"],45)
            for key in ("start_mm","end_mm","radius_mm","rows"):
                self.assertNotIn(key,json.dumps(payload["path_edit_intentions"]))
            c=Commands();c.document.edit(read_project(p)); self.c=c
            new=self.read(1,limit=100);self.assertEqual(old["rows"],new["rows"]);self.assertFalse(new["conflict"])
            payload["path_edit_intentions"]["edits"][0]["rows"]=[]
            p.write_text(json.dumps(payload),"utf-8")
            with self.assertRaises(WorkbenchError):read_project(p)

    def test_fail_closed_limits_template_cycles_and_incomplete_permutation(self):
        for spec in (self.spec(rest="fine..v1",order=[3,0]),self.spec(rest="fine..v1",order=[3,0,1,1]),
                     self.spec(i=1,fields={"pieces":True}),self.spec(i=1,fields={"points":[1,2]}),
                     dict(action="template",name="loop",parent="loop",fields={})):
            with self.subTest(spec=spec),self.assertRaises(WorkbenchError):self.propose(spec)

    def test_desktop_only_ticket_and_explicit_removal(self):
        c=self.c;s=self.spec(i=1,fields={"pieces":3})
        a=self.propose(s)["path_edit_preview_id"];b=self.propose(s)["path_edit_preview_id"]
        c._drop_path_edit(a)
        with self.assertRaises(WorkbenchError):c._commit_path_edit(a)
        self.assertIsNone(c.document.drawing.path_edits_json)
        c._commit_path_edit(b);e=self.read(1)
        self.commit(dict(action="discard",operation=self.jobs[1],rest_tool=None,previous_edit=e["edit_hash"]))
        self.assertIsNone(c.document.drawing.path_edits_json);c.undo(**c.guard())
        self.assertEqual(self.read(1)["saved_edit"],e["saved_edit"])
        self.assertTrue({"preview_path_edit","read_path_edit","path_edit_catalog"}<=set(PUBLIC_TOOLS))
        self.assertNotIn("_commit_path_edit",PUBLIC_TOOLS)

    def test_desktop_preview_cancel_does_not_mutate_and_external_review_confirms_once(self):
        from PySide6.QtWidgets import QApplication,QPushButton,QDialogButtonBox
        from engraving.desktop import WorkbenchWindow
        from engraving.path_edit_panel import open_path_edit
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as root:
            w=WorkbenchWindow(Path(root));w.commands.document.edit(self.c.document.drawing)
            try:
                self.c=w.commands;s=self.spec(i=1,fields={"pieces":2})
                for apply in (False,True):
                    self.propose(s)
                    d=open_path_edit(w,review=True);app.processEvents()
                    d.findChild(QPushButton,"commandPreview").click()
                    box=d.findChild(QDialogButtonBox)
                    ok=box.button(QDialogButtonBox.StandardButton.Ok)
                    self.assertTrue(ok.isEnabled())
                    if apply:ok.click()
                    else:d.reject()
                    app.processEvents()
                    self.assertEqual(self.c.document.drawing.path_edits_json is not None,apply)
            finally:
                w.hide();w.deleteLater();app.processEvents()

    def test_catalog_describes_editor_and_desktop_confirmation_separately(self):
        from PySide6.QtWidgets import QApplication
        from engraving.desktop import WorkbenchWindow
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as root:
            w=WorkbenchWindow(Path(root))
            try:
                catalog=w.command_catalog()
                editor=catalog["desktop"]["cam.path_edit"]
                review=catalog["desktop"]["cam.path_edit.review"]
                tools={"path_edit_catalog","read_path_edit","preview_path_edit"}
                self.assertEqual(set(editor["business"]),tools)
                self.assertEqual(set(editor["mcp"]),tools)
                self.assertEqual(review["mcp"],[])
                self.assertEqual(review["mcp_reason"],"COMPOSITE_WORKFLOW")
                for key in tools:
                    self.assertIn("cam.path_edit",catalog["mcp_tools"][key]["desktop_entries"])
                self.assertNotIn("_commit_path_edit",catalog["mcp_tools"])
                self.assertFalse([p for p in catalog["problems"] if "cam.path_edit" in p["detail"]])
            finally:
                w.hide();w.deleteLater();app.processEvents()
