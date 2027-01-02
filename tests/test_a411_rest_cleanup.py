"""Public synthetic A411 regression cases. No private files or device output."""
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from unittest import TestCase

from engraving import fixture_setup, process_catalog
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Circle, Polyline, Vertex
from engraving.height_grid import DESIGN_Z, HeightGrid
from engraving.rest_cleanup import classify_span, corner_paths
from engraving.storage import read_project, save_project


class Rest(TestCase):
    def setUp(self):
        self.c=Commands()
        pose=dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
        self.fixture=dict(unit="mm",model_to_work=dict(pose,offset=[0,0,-10]),stock_to_work=pose,
                  work_to_device=pose,stock_bounds=[0,0,-7,12,8,0],device_bounds=[-1,-1,-8,13,9,5],
                  clamps_stock=[],material_ref=None)
        self.cat=process_catalog.read_rows([dict(kind="tool",key=k,version=1,archived=False,
                 value=dict(name=k,group="",unit="mm",fields=dict(shape=shape,diameter=d)))
                 for k,shape,d in (("flat","flat_end",1),("fine","flat_end",.5),("ball","ball_end",.5))])
        rect=Polyline(tuple(Vertex(x,y) for x,y in [(1,1),(11,1),(11,7),(1,7)]),closed=True)
        self.grid=HeightGrid("r","relief",13,9,(0.,0.),(1.,1.),pack("<117f",*([4.]*117)),
                             z_basis=DESIGN_Z,z_datum_mm=0.)
        self.c.document.edit(replace(self.c.document.drawing,entities=(Entity("box",rect),Entity("hole",Circle((4,4),1))),
                 process_catalog=self.cat,height_grids=(self.grid,),fixture_setup_json=fixture_setup.encode(self.fixture,self.cat)))

    def planar(self,islands=None):
        s=dict(mode="declared_region",strategy="raster",tool_id="flat..v1",tool_diameter_mm=1,
               work_origin_mm=[0,0],stock_bounds_mm=[0,0,12,8],depth_mm=2.5,max_stepdown_mm=1,
               safety_z_mm=2,boundary_id="box",island_ids=islands or [],window_ids=[],stepover_mm=1)
        cert=self.c.preview_process_tree(dict(action="create_planar",entity_ids=["box",*s["island_ids"]],
                 parameters=s),**self.c.guard())
        return self.c._commit_tree(cert["tree_preview_id"])["operation_id"]

    def relief(self,keepout=False):
        s=dict(setup=dict(units="mm",bounds_work_mm=[0,0,12,8],stock_thickness_mm=7,
                frame=dict(frame_id="job",origin_drawing_xy_mm=[0,0],xy_axes="drawing_xy_aligned",
                           z_zero="stock_top",design_height_at_stock_top_mm=10),
                tool=dict(tool_id="flat..v1",kind="flat_end",diameter_mm=1),stepover_mm=1,
                max_span_mm=1,safety_z_mm=2),connection="virtual_safe_plane",stages=[
                dict(stage_id="rough",kind="rough",enabled=True,max_stepdown_mm=2,allowance_mm=1)])
        kw=dict(grid_id="r",spec=s,**self.c.guard())
        if keepout:
            kw["keepout_work_mm"]=[3,2,6,5]
            p=self.c.preview_relief_process_rectangular_keepout(**kw);commit=self.c.cam_commit_relief_process_rectangular_keepout
        else:
            p=self.c.preview_relief_process(**kw);commit=self.c.cam_commit_relief_process
        return commit(**kw,plan_hash=p["plan_hash"],request_id="synthetic-rest")["operation_id"]

    def gridpage(self,oid,**replace_args):
        args=dict(operation_id=oid,ball_tool_ref="ball..v1",nx=6,ny=4,stepover_mm=.5,
                  max_span_mm=.5,safety_z_mm=2,**self.c.guard())
        return self.c.read_relief_rest(**(args|replace_args))

    def test_four_true_gain_witnesses_and_remnant_apices(self):
        oid=self.planar();p=self.c.read_corner_rest(oid,"fine..v1",**self.c.guard())
        self.assertEqual(p["levels_work_z_mm"],[-1,-2,-2.5]);self.assertEqual(len(p["items"]),4)
        for row in p["items"]:
            self.assertGreater(F(row["previous_center_distance_lower_squared_mm2"]),F(row["previous_radius_squared_mm2"]))
            self.assertLess(F(row["new_center_distance_squared_mm2"]),F(row["new_radius_squared_mm2"]))
            vx,vy=row["vertex_work_xy_mm"]
            for x,y in row["candidate_centers_work_xy_mm"]:
                self.assertTrue(1.25<=x<=10.75 and 1.25<=y<=6.75 and x!=vx and y!=vy)
            self.assertTrue(row["vertex_still_unreachable"])
        for k in ("coverage_verified","physical_removal_verified","machine_output_allowed","transfers_planned"):
            self.assertFalse(p[k])

    def test_corner_is_orientation_independent_and_nonrectangular_is_unresolved(self):
        v=list(map(lambda p:tuple(map(F,p)),[(1,0),(9,0),(9,8),(1,8)]))
        def keyed(points):
            return {tuple(r["vertex_work_xy_mm"]):r["candidate_centers_work_xy_mm"] for r in corner_paths(points,F(1),F(1,4))}
        self.assertEqual(keyed(v),keyed(v[::-1]))
        self.assertFalse(corner_paths(v[:3],F(1),F(1,4)))
        oid=self.planar(["hole"]);p=self.c.read_corner_rest(oid,"fine..v1",**self.c.guard())
        self.assertFalse(p["items"]);self.assertTrue(p["unresolved"])

    def test_archived_or_same_size_tool_stale_and_disabled_reject(self):
        oid=self.planar()
        for ref in ("flat..v1","ball..v1","fine..v2"):
            with self.subTest(ref=ref),self.assertRaises(WorkbenchError):
                self.c.read_corner_rest(oid,ref,**self.c.guard())
        drawing=self.c.document.drawing
        for changed in [replace(drawing,entities=(drawing.entities[1],)),
                        replace(drawing,cam_operations=(replace(drawing.cam_operations[0],enabled=False),)),
                        replace(drawing,process_catalog=tuple(replace(r,archived=True) if r.key=="fine" else r
                                                             for r in self.cat))]:
            self.c.document.edit(changed)
            with self.assertRaises(WorkbenchError):self.c.read_corner_rest(oid,"fine..v1",**self.c.guard())

    def test_span_classification_requires_evidence_for_each_conclusion(self):
        edges=list(map(F,[0,1,2,3]))
        def run(interval,patch=None,budget=30):
            cells={(i,j):dict(status="partial_or_unproved",top_z_interval_mm=interval) for i in range(3) for j in range(3)}
            if patch:cells[(0,1)]=dict(status="untouched",top_z_interval_mm=patch)
            return classify_span((1,1.5,-2),(2,1.5,-2),F(1,4),edges,edges,cells,[budget])
        self.assertEqual(run([-1,0])["status"],"nominal_rest_candidate")
        self.assertEqual(run([-3,-2])["status"],"nominal_no_gain")
        self.assertEqual(run([-3,0])["status"],"unresolved")
        self.assertEqual(run([-3,-2],[0,0])["status"],"unresolved")  # nearby flank not cleared
        with self.assertRaises(WorkbenchError):run([-1,0],budget=0)

    def test_relief_requires_independent_design_and_bounded_stock_not_old_motion(self):
        oid=self.relief();drawing=self.c.document.drawing
        p=self.gridpage(oid)
        self.assertGreater(p["counts"]["nominal_rest_candidate"],0)
        self.assertNotEqual(p["predecessor_stock_hash"],p["finish_design_hash"])
        self.assertEqual(sum(p["counts"].values()),p["reviewed_count"])
        self.assertTrue(all(not p[k] for k in ("physical_removal_verified","coverage_verified","machine_output_allowed")))
        self.assertIs(self.c.document.drawing,drawing)
        self.assertTrue({"read_corner_rest","read_relief_rest"}<=set(PUBLIC_TOOLS))
        with TemporaryDirectory() as tmp:
            dest=Path(tmp)/"work.json";save_project(drawing,dest)
            self.c=Commands();self.c.document.edit(read_project(dest))
            self.assertEqual(self.gridpage(oid)["items"],p["items"])

    def test_paging_binds_predecessor_grid_finish_and_document(self):
        oid=self.relief();p=self.gridpage(oid,limit=1)
        self.assertEqual(p["next_offset"],1)
        same=self.gridpage(oid,limit=2)
        other=self.gridpage(oid,offset=1,limit=1,model_hash=p["model_hash"])
        self.assertEqual(other["items"],same["items"][1:])
        for kw in (dict(nx=7),dict(max_span_mm=.4),dict(stepover_mm=.4)):
            with self.subTest(kw=kw),self.assertRaises(WorkbenchError):
                self.gridpage(oid,offset=1,model_hash=p["model_hash"],**kw)
        d=self.c.document.drawing
        self.c.document.edit(replace(d,height_grids=(replace(self.grid,elevations=pack("<117f",*([6.]*117))),)))
        with self.assertRaises(WorkbenchError):self.gridpage(oid)

    def test_keepout_excluded_and_wrong_tool_fails(self):
        oid=self.relief(keepout=True);p=self.gridpage(oid)
        self.assertGreater(p["protected_skipped"],0)
        with self.assertRaises(WorkbenchError):self.gridpage(oid,ball_tool_ref="fine..v1")
        for row in p["items"]:
            a,b=row["reviewed_segment_work_mm"];left,right=sorted((a[0],b[0]))
            self.assertGreater(max(0,3-right,left-6)**2+max(0,2-a[1],a[1]-5)**2,.25**2)

    def test_native_mouse_review_uses_same_command_and_does_not_edit(self):
        from PySide6.QtWidgets import QApplication,QPlainTextEdit,QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.rest_cleanup_panel import open_rest_cleanup
        self.planar();app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            w=WorkbenchWindow(Path(tmp));w.commands.document.edit(self.c.document.drawing)
            try:
                dlg=open_rest_cleanup(w);before=w.commands.document.drawing
                dlg.findChild(QPushButton,"rest_read").click()
                self.assertIn("witness_work_xy",dlg.findChild(QPlainTextEdit,"rest_result").toPlainText())
                self.assertIs(w.commands.document.drawing,before);dlg.reject()
            finally:
                w.hide();w.deleteLater();app.processEvents()
