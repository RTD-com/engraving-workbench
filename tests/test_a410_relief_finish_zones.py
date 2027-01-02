"""Authored synthetic regression cases. No external project or process measurements."""
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from engraving import fixture_setup, process_catalog, relief_finishing
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, HeightGrid
from engraving.relief_finish_zones import sample_span, zone_of
from engraving.storage import read_project, save_project


class Finishing(TestCase):
    def build(self,protected=False):
        c=self.c=Commands()
        h=[3+max(0,x-4)*.5 for y in range(9) for x in range(13)]
        self.grid=HeightGrid("ramp","Synthetic shoulder",13,9,(0.,0.),(1.,1.),pack("<117f",*h),
                             z_basis=DESIGN_Z,z_datum_mm=0.)
        cat=process_catalog.read_rows([dict(kind="tool",key=shape,version=1,archived=False,
             value=dict(name=shape,group="",unit="mm",fields=dict(shape=shape,diameter=1)))
             for shape in ["flat_end","ball_end"]])
        self.catalog=cat
        pose=dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
        self.fixture=dict(unit="mm",model_to_work=dict(pose,offset=[0,0,-9]),stock_to_work=pose,
                work_to_device=pose,stock_bounds=[0,0,-8,12,8,0],device_bounds=[-2,-2,-9,14,10,6],
                clamps_stock=[],material_ref=None)
        c.document.edit(replace(c.document.drawing,height_grids=(self.grid,),process_catalog=cat,
                       fixture_setup_json=fixture_setup.encode(self.fixture,cat)))
        spec=dict(setup=dict(units="mm",bounds_work_mm=[0,0,12,8],stock_thickness_mm=8,
                  frame=dict(frame_id="job",origin_drawing_xy_mm=[0,0],xy_axes="drawing_xy_aligned",
                             z_zero="stock_top",design_height_at_stock_top_mm=9),
                  tool=dict(tool_id="flat_end..v1",kind="flat_end",diameter_mm=1),
                  stepover_mm=1,max_span_mm=1,safety_z_mm=2),
                  connection="virtual_safe_plane",stages=[dict(stage_id="rough",kind="rough",enabled=True,
                  max_stepdown_mm=2,allowance_mm=.5)])
        kw=dict(grid_id="ramp",spec=spec,**c.guard())
        if protected:
            kw["keepout_work_mm"]=[3,2,6,5]
            page=c.preview_relief_process_rectangular_keepout(**kw);commit=c.cam_commit_relief_process_rectangular_keepout
        else:
            page=c.preview_relief_process(**kw);commit=c.cam_commit_relief_process
        self.op=commit(**kw,plan_hash=page["plan_hash"],request_id="public-finishing")["operation_id"]

    def read(self,**kw):
        args=dict(operation_id=self.op,ball_tool_ref="ball_end..v1",stepover_mm=1,max_span_mm=1,safety_z_mm=2,
                  zone="all",grade_threshold=.1,**self.c.guard())
        args.update(kw)
        return self.c.read_relief_finish_zones(**args)

    def rows(self,**kw):
        p=self.read(limit=100,**kw);rows=list(p["items"])
        while p["next_offset"] is not None:
            p=self.read(limit=100,offset=p["next_offset"],model_hash=p["model_hash"],**kw);rows.extend(p["items"])
        return rows

    def test_slope_modes_partition_only_the_cut_segments(self):
        self.build()
        def by_key(mode):
            return {(r["source_row"],r["source_span"]) for r in self.rows(zone=mode) if r["motion"]=="cut"}
        g,s=by_key("gentle"),by_key("steep")
        self.assertTrue(g and s);self.assertFalse(g&s);self.assertEqual(g|s,by_key("all"))
        self.assertEqual(zone_of((2,0,0),(0,0,-1),F(1,2)),("gentle",F(1,2)))
        self.assertEqual(self.read(zone="steep",grade_threshold=1000)["move_count"],0)

    def test_centerline_extrema_include_internal_native_knots_even_on_reverse(self):
        values=[0.,2.,0.,0.,2.,0.]
        g=HeightGrid("g","g",3,2,(10.,5.),(1.,1.),pack("<6f",*values),z_basis=DESIGN_Z,z_datum_mm=0.)
        s=relief_finishing._Surface(g,F(3))
        row=sample_span(s,(2,.5,-1),(0,.5,-1),[10,5],[100])
        self.assertEqual(row["centerline_samples_work_z_mm"],[-3.,-1.,-3.])
        self.assertEqual(row["centerline_tip_minus_design_z_interval_mm"],[0.,2.])
        with self.assertRaises(WorkbenchError):sample_span(s,(2,.5,-2),(0,.5,-2),[10,5],[100])

    def test_ball_footprint_protects_region_and_interrupted_runs_retract(self):
        self.build(protected=True)
        p=self.read();self.assertGreater(p["counts"]["protected_skipped"],0)
        rows=self.rows()
        for prev,cur in zip(rows,rows[1:]):
            self.assertEqual(prev["end_mm"],cur["start_mm"])
        self.assertEqual((rows[0]["motion"],rows[-1]["motion"]),("approach","retract"))
        for r in rows:
            a,b=r["start_mm"],r["end_mm"]
            if r["motion"]=="virtual_travel": self.assertEqual((a[2],b[2]),(2,2))
            if r["motion"]!="cut":continue
            left,right=sorted([a[0],b[0]])
            dx=max(0,3-right,left-6);dy=max(0,2-a[1],a[1]-5)
            self.assertGreater(dx*dx+dy*dy,.25)
            self.assertGreaterEqual(min(a[2],b[2]),r["ball_tip_floor_mm"])
            self.assertGreaterEqual(r["centerline_tip_minus_design_z_interval_mm"][0],0)

    def test_native_grid_not_rough_path_as_source_and_reopen(self):
        self.build();d=self.c.document.drawing
        with patch.object(self.c,"_read_saved_relief_snapshot",side_effect=AssertionError("no rough motion")):
            p=self.read()
        self.assertIs(self.c.document.drawing,d);self.assertIn("read_relief_finish_zones",PUBLIC_TOOLS)
        for field in ("rough_stock_assumed_removed","physical_removal_verified","coverage_verified","machine_output_allowed"):
            self.assertFalse(p[field])
        with TemporaryDirectory() as tmp:
            dst=Path(tmp)/"work.json";save_project(d,dst)
            self.c=Commands();self.c.document.edit(read_project(dst))
            self.assertEqual(p["items"],self.read()["items"])

    def test_stale_fixture_tool_wrong_shape_and_disabled_source_refuse(self):
        self.build();d=self.c.document.drawing
        for kw in [dict(ball_tool_ref="flat_end..v1"),dict(ball_tool_ref="ball_end..v8"),dict(stepover_mm=1.1),
                   dict(grade_threshold=True),dict(zone="side")]:
            with self.subTest(kw=kw),self.assertRaises(WorkbenchError):self.read(**kw)
        for delta in [dict(stock_bounds=[0,0,-7,12,8,0]),dict(clamps_stock=None),
                      dict(clamps_stock=[[1,1,-8,11,7,0]])]:
            self.c.document.edit(replace(d,fixture_setup_json=fixture_setup.encode(dict(self.fixture,**delta),self.catalog)))
            with self.assertRaises(WorkbenchError):self.read()
        self.c.document.edit(replace(d,cam_operations=(replace(d.cam_operations[0],enabled=False),)))
        with self.assertRaises(WorkbenchError):self.read()
        changed=replace(self.grid,elevations=pack("<117f",*([4.]*117)))
        self.c.document.edit(replace(d,height_grids=(changed,)))
        with self.assertRaises(WorkbenchError):self.read()

    def test_paging_binds_zone_and_explicit_sampling(self):
        self.build();p=self.read(limit=1)
        for k in [dict(zone="steep"),dict(grade_threshold=.2),dict(stepover_mm=.9),
                  dict(max_span_mm=.9),dict(safety_z_mm=3)]:
            with self.subTest(k=k),self.assertRaises(WorkbenchError):
                self.read(offset=1,model_hash=p["model_hash"],**k)
        self.assertLessEqual(max(abs(r["end_mm"][0]-r["start_mm"][0]) for r in self.rows() if r["motion"]=="cut"),1)

    def test_native_mouse_entry_uses_blank_parameters_and_clears_stale_page(self):
        from PySide6.QtWidgets import QApplication,QLineEdit,QPushButton,QPlainTextEdit
        from engraving.desktop import WorkbenchWindow
        from engraving.relief_finish_zones_panel import open_finish_zones
        self.build();app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            w=WorkbenchWindow(Path(tmp));w.commands.document.edit(self.c.document.drawing)
            try:
                d=open_finish_zones(w)
                for key,val in [("step","1"),("span","1"),("safe","2"),("ratio","0.1")]:
                    box=d.findChild(QLineEdit,"finish_"+key);self.assertFalse(box.text());box.setText(val)
                d.findChild(QPushButton,"finish_read").click()
                out=d.findChild(QPlainTextEdit,"finish_page");self.assertIn("中心线全段",out.toPlainText())
                d.findChild(QLineEdit,"finish_step").setText("0.8");self.assertFalse(out.toPlainText());d.reject()
            finally:
                w.hide();w.deleteLater();app.processEvents()
