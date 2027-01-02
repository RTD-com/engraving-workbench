"""A408 public synthetic schedules; no original files, device or acceptance runner."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving import fixture_setup, process_catalog
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Circle, DesignPoint, Line
from engraving.storage import read_project, save_project


class Sequence(unittest.TestCase):
    def setup_jobs(self, clamps=()):
        c=self.c=Commands()
        catalog=process_catalog.read_rows([
            dict(kind="tool",key=k,version=1,archived=False,value=dict(
                name=k,group="",unit="mm",fields=dict(shape=s,diameter=2)))
            for k,s in (("drill","drill"),("mill","flat_end"))])
        pose=dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
        fixture=dict(unit="mm",model_to_work=dict(pose,offset=[-10,-20,0]),stock_to_work=pose,
                     work_to_device=pose,stock_bounds=[0,0,-8,40,40,0],
                     device_bounds=[-2,-2,-10,42,42,12],clamps_stock=list(clamps),material_ref=None)
        shape=(Entity("hole",DesignPoint((14,24))),Entity("line",Line((34,24),(38,24))),
               Entity("panel",Circle((40,50),4)))
        c.document.edit(replace(c.document.drawing,entities=shape,process_catalog=catalog,
                                fixture_setup_json=fixture_setup.encode(fixture,catalog)))
        base=dict(depth_mm=2.5,max_stepdown_mm=1,safety_z_mm=3,tool_diameter_mm=2,
                  work_origin_mm=[10,20],stock_bounds_mm=[0,0,40,40])
        rows=[
            ("hole",dict(base,mode="declared_drill",tool_id="drill..v1",
                        targets=[dict(entity_id="hole",feature="design_point",diameter_mm=2)])),
            ("line",dict(base,mode="declared_contour",tool_id="mill..v1",intent="trace",direction="from_start",
                        compensation="none",safety_z_mm=4)),
            ("panel",dict(base,mode="declared_region",tool_id="mill..v1",boundary_id="panel",island_ids=[],
                         window_ids=[],strategy="edge",edge_passes=1,edge_allowance_mm=0))]
        self.ids=[]; self.links=[]
        for k,p in rows:
            proposed=c.preview_process_tree(dict(action="create_planar",entity_ids=[k],parameters=p),**c.guard())
            self.ids.append(c._commit_tree(proposed["tree_preview_id"])["operation_id"])
        for i in (0,1):
            ta=rows[i][1]["tool_id"]; tb=rows[i+1][1]["tool_id"]
            self.links.append(dict(from_id=self.ids[i],to_id=self.ids[i+1],from_tool=ta,to_tool=tb,
                                   change_tool=ta!=tb,clearance_z_mm=6))

    def read(self, **kw):
        return self.c.read_process_sequence(self.ids,self.links,**self.c.guard(),**kw)

    def test_three_jobs_have_ordered_exact_endpoints_arc_depths_and_one_version_change(self):
        self.setup_jobs()
        drawing=self.c.document.drawing; rev=self.c.document.revision
        page=self.read(limit=100); rows=page["steps"]
        self.assertIsNone(page["next_offset"])
        self.assertEqual([o["operation_id"] for o in page["operations"]],self.ids)
        self.assertEqual(page["operations"][0]["layers_work_z_mm"],[-1,-2,-2.5])
        hole=[r for r in rows if r.get("operation_id")==self.ids[0]]
        self.assertEqual([r["motion"] for r in hole],["drill","retract"]*3)
        self.assertEqual(hole[0]["start_mm"],[4,4,3]); self.assertFalse(hole[0]["path_closed"])
        self.assertTrue(any(r["type"]=="arc" and r["sweep_deg"]!=0 for r in rows))
        transitions=[r for r in rows if r.get("scope")=="declared_boundary"]
        self.assertEqual([r.get("motion",r.get("event")) for r in transitions],[
            "boundary_lift","tool_change","boundary_travel","boundary_lower_to_entry",
            "boundary_lift","boundary_travel","boundary_lower_to_entry"])
        change=transitions[1]
        self.assertEqual((change["previous_tool_id"],change["tool_id"],change["at_mm"]),
                         ("drill..v1","mill..v1",[4,4,6]))
        for a,b in zip(rows,rows[1:]):
            self.assertEqual(a.get("end_mm",a.get("at_mm")),b.get("start_mm",b.get("at_mm")))
        self.assertFalse(page["machine_output_allowed"]); self.assertFalse(page["holder_clearance_verified"])
        self.assertIs(self.c.document.drawing,drawing);self.assertEqual(self.c.document.revision,rev)

    def test_binding_page_and_roundtrip(self):
        self.setup_jobs()
        first=self.read(limit=4)
        next_page=self.read(offset=4,limit=4,sequence_hash=first["sequence_hash"])
        self.assertEqual(next_page["steps"][0]["index"],4)
        with self.assertRaises(WorkbenchError): self.read(offset=4)
        self.links[0]["clearance_z_mm"]=7
        with self.assertRaisesRegex(WorkbenchError,"摘要|变化"): self.read(offset=4,sequence_hash=first["sequence_hash"])
        with TemporaryDirectory() as t:
            p=Path(t)/"sequence.json"; save_project(self.c.document.drawing,p)
            full=self.read(limit=100)
            self.c=Commands();self.c.document.edit(read_project(p))
            self.assertEqual(self.read(limit=100)["steps"],full["steps"])

    def test_no_implicit_links_tool_or_reordering(self):
        self.setup_jobs()
        for links in ([],self.links[::-1],[dict(self.links[0],change_tool=False),self.links[1]],
                      [self.links[0],dict(self.links[1],from_tool="drill..v1")],
                      [self.links[0],dict(self.links[1],clearance_z_mm=2)]):
            with self.subTest(links=links),self.assertRaises(WorkbenchError):
                self.c.read_process_sequence(self.ids,links,**self.c.guard())
        with self.assertRaises(WorkbenchError):
            self.c.read_process_sequence(self.ids[::2],self.links[:1],**self.c.guard())
        with self.assertRaises(WorkbenchError):
            self.c.read_process_sequence(self.ids[::-1],self.links[::-1],**self.c.guard())

    def test_clamp_in_free_space_between_jobs_rejects_whole_sequence(self):
        self.setup_jobs(clamps=[[13,3,5,15,5,7]])
        for key in self.ids:
            self.assertTrue(self.c.read_process_sequence([key],[],**self.c.guard())["step_count"])
        with self.assertRaisesRegex(WorkbenchError,"夹具"):
            self.read(limit=1)

    def test_disabled_or_stale_operation_not_replaced_by_old_result(self):
        self.setup_jobs()
        c=self.c
        ticket=c.preview_process_tree(dict(action="enable",ids=[self.ids[1]],enabled=False),**c.guard())
        c._commit_tree(ticket["tree_preview_id"])
        with self.assertRaises(WorkbenchError):self.read()
        c.undo(**c.guard());self.read()
        c.move_entities(["line"],(0,1),**c.guard())
        with self.assertRaises(WorkbenchError):self.read()

    def test_broken_order_or_depth_no_partial_first_page(self):
        self.setup_jobs(); original=self.c.cam_preview
        def corrupt(*args,**kw):
            r=original(*args,**kw)
            if r["parameters"]["mode"]=="declared_region":
                if damage=="layer":r["levels"][-1]["z_mm"]=-999
                else:r["levels"][0]["paths"][0]["motions"].pop()
            return r
        for damage in ("layer","retract"):
            with self.subTest(damage=damage),patch.object(self.c,"cam_preview",side_effect=corrupt):
                with self.assertRaises(WorkbenchError):self.read(limit=1)

    def test_future_model_not_assumed_at_external_boundary(self):
        self.setup_jobs()
        page=self.c.read_process_sequence([self.ids[1]],[],**self.c.guard())
        self.assertFalse(page["initial_position_known"]);self.assertFalse(page["final_park_known"])
        self.assertFalse(any(s.get("event")=="tool_change" for s in page["steps"]))
        self.assertIn("read_process_sequence",PUBLIC_TOOLS)

    def test_mouse_pair_declaration_uses_same_command_and_invalidation(self):
        from PySide6.QtWidgets import QApplication,QCheckBox,QComboBox,QLineEdit,QPlainTextEdit,QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.process_sequence_panel import open_process_sequence
        self.setup_jobs()
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as t:
            w=WorkbenchWindow(Path(t));w.commands.document.edit(self.c.document.drawing)
            try:
                dlg=open_process_sequence(w)
                dlg.findChild(QComboBox,"sequence_last").setCurrentIndex(1)
                dlg.findChild(QCheckBox,"sequence_change_0").setChecked(True)
                cell=dlg.findChild(QLineEdit,"sequence_z_0");cell.setText("6")
                dlg.findChild(QPushButton,"sequence_read").click()
                field=dlg.findChild(QPlainTextEdit,"sequence_page")
                self.assertIn("tool_change",field.toPlainText())
                cell.setText("7");self.assertFalse(field.toPlainText())
                dlg.reject()
            finally:
                w.hide();w.deleteLater();app.processEvents()
