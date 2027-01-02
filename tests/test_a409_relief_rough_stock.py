"""Synthetic only: analytic asymmetric stock, closed protected region and finite flat disk."""
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest

from engraving import fixture_setup, process_catalog
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import WorkbenchError
from engraving.height_grid import DESIGN_Z, HeightGrid
from engraving.relief_rough_stock import map_cells
from engraving.storage import read_project, save_project


class RoughStock(unittest.TestCase):
    def build(self, *, protected=False, extra_stage=False, allowance=0.5, upper_on_left=False):
        c=self.c=Commands()
        # Steeper feature only on the right (reversible to test orientation).
        heights=[8.0 if ((x<4) if upper_on_left else (x>8)) else 4.0 for y in range(9) for x in range(13)]
        self.grid=HeightGrid("grid","Synthetic ledge",13,9,(0.,0.),(1.,1.),pack("<117f",*heights),
                             z_basis=DESIGN_Z,z_datum_mm=0.)
        cat=process_catalog.read_rows([dict(kind="tool",key="flat",version=1,archived=False,
                 value=dict(name="flat",group="",unit="mm",fields=dict(shape="flat_end",diameter=1)))])
        pose=dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
        self.fixture=dict(unit="mm",model_to_work=dict(pose,offset=[0,0,-10]),stock_to_work=pose,
                 work_to_device=pose,stock_bounds=[0,0,-7,12,8,0],device_bounds=[-1,-1,-8,13,9,5],
                 clamps_stock=[],material_ref=None)
        self.cat=cat
        c.document.edit(replace(c.document.drawing,height_grids=(self.grid,),process_catalog=cat,
                                fixture_setup_json=fixture_setup.encode(self.fixture,cat)))
        spec=dict(setup=dict(units="mm",bounds_work_mm=[0,0,12,8],stock_thickness_mm=7,
                  frame=dict(frame_id="job",origin_drawing_xy_mm=[0,0],xy_axes="drawing_xy_aligned",
                             z_zero="stock_top",design_height_at_stock_top_mm=10),
                  tool=dict(tool_id="flat..v1",kind="flat_end",diameter_mm=1),
                  stepover_mm=1,max_span_mm=1,safety_z_mm=2),
                  connection="virtual_safe_plane",stages=[dict(stage_id="rough",kind="rough",enabled=True,
                  max_stepdown_mm=2,allowance_mm=allowance)])
        if extra_stage:
            spec["stages"].append(dict(stage_id="finish",kind="finish",enabled=True,max_stepdown_mm=7))
        kw=dict(grid_id="grid",spec=spec,**c.guard())
        if protected:
            kw["keepout_work_mm"]=[3,2,6,5]
            page=c.preview_relief_process_rectangular_keepout(**kw)
            commit=c.cam_commit_relief_process_rectangular_keepout
        else:
            page=c.preview_relief_process(**kw)
            commit=c.cam_commit_relief_process
        self.op=commit(**kw,plan_hash=page["plan_hash"],request_id="public-exercise")["operation_id"]

    def read(self,view="cells",nx=6,ny=4,**kw):
        return self.c.read_relief_rough_stock(self.op,nx,ny,view,**self.c.guard(),**kw)

    def rows(self,view="moves",**kw):
        p=self.read(view,limit=100,**kw); out=list(p["items"])
        while p["next_offset"] is not None:
            p=self.read(view,limit=100,offset=p["next_offset"],model_hash=p["model_hash"],**kw)
            out.extend(p["items"])
        return out

    def test_fixed_floors_orientation_and_return_to_upper_plane(self):
        self.build()
        a=self.rows()
        self.assertTrue(all(a[i]["end_mm"]==a[i+1]["start_mm"] for i in range(len(a)-1)))
        cut=[r for r in a if r["motion"]=="cut"]
        self.assertTrue(all(r["start_mm"][2]==r["end_mm"][2] for r in cut))
        self.assertTrue(all(r["start_mm"][2]==r["end_mm"][2]==2 for r in a if r["motion"]=="virtual_travel"))
        deepest=min(r["end_mm"][2] for r in cut)
        self.assertGreaterEqual(deepest,-5.5);self.assertLess(deepest,-2)
        self.assertTrue(all(max(r["start_mm"][0],r["end_mm"][0])<9 for r in cut if r["end_mm"][2]==deepest))
        self.assertTrue(any(l["skipped_segments"] for l in self.read()["layers"]))
        self.build(upper_on_left=True)
        deep=[r for r in self.rows() if r["motion"]=="cut" and r["end_mm"][2]==deepest]
        self.assertTrue(deep);self.assertTrue(all(min(r["start_mm"][0],r["end_mm"][0])>3 for r in deep))

    def test_vertical_stock_and_allowance_respond_to_explicit_input(self):
        self.build(allowance=.25)
        z=min(v["top_z_interval_mm"][0] for v in self.rows("cells"))
        self.build(allowance=1)
        z2=min(v["top_z_interval_mm"][0] for v in self.rows("cells"))
        self.assertEqual((z,z2),(-5.75,-5.0))
        p=self.read()
        self.assertGreaterEqual(z,p["stock_bottom_z_mm"])
        lo,hi=p["nominal_stock_volume_interval_mm3"]
        self.assertTrue(0<lo<=hi<=12*8*7)

    def test_closed_keepout_and_positive_finite_tool_separation(self):
        self.build(protected=True)
        p=self.read(nx=12,ny=8)
        self.assertTrue(p["protected_cut_disk_separation_verified"])
        self.assertGreater(F(p["min_distance_squared_minus_radius_squared_mm2"]),0)
        cells=self.rows("cells",nx=12,ny=8)
        inside=[v for v in cells if v["status"]=="protected"]
        self.assertEqual(len(inside),9);self.assertTrue(all(v["top_z_interval_mm"]==[0,0] for v in inside))
        self.assertTrue(any(v["top_z_interval_mm"][0]<0 for v in cells))
        self.assertFalse(p["physical_removal_verified"]);self.assertFalse(p["coverage_verified"])

    def test_whole_cell_proof_not_center_sample_or_infinite_line(self):
        # Square meets the cutter but its far corners lie outside; no known full-cell removal.
        cuts={(F(0),F(2),F(0)):-3.0}
        cells=map_cells(cuts,F(1),[0,1,2,3,4],[0,.5,1.1],None)
        self.assertEqual(cells[0]["top_z_interval_mm"],[-3,-3])
        self.assertEqual(cells[4]["top_z_interval_mm"],[-3,0])
        self.assertEqual(cells[7]["top_z_interval_mm"],[0,0])
        self.assertEqual(cells[6]["status"],"partial_or_unproved")

    def test_incomplete_or_changed_fixture_and_clamp_fail_closed(self):
        self.build()
        for changes in [dict(stock_bounds=[0,0,-8,12,8,0]),dict(clamps_stock=None),
                        dict(clamps_stock=[[0,0,-7,12,8,0]])]:
            with self.subTest(changes=changes):
                self.c.document.edit(replace(self.c.document.drawing,
                        fixture_setup_json=fixture_setup.encode(dict(self.fixture,**changes),self.cat)))
                with self.assertRaises(WorkbenchError):self.read()

    def test_stale_design_and_disabled_recipe_refuse_cached_result(self):
        self.build()
        d=self.c.document.drawing
        new=replace(self.grid,elevations=pack("<117f",*([5.0]*117)))
        self.c.document.edit(replace(d,height_grids=(new,)))
        with self.assertRaises(WorkbenchError):self.read()
        self.c.document.edit(replace(d,cam_operations=(replace(d.cam_operations[0],enabled=False),)))
        with self.assertRaises(WorkbenchError):self.read()

    def test_refuse_both_stages_and_mixed_page_sizes(self):
        self.build(extra_stage=True)
        with self.assertRaises(WorkbenchError):self.read()
        self.build()
        p=self.read(limit=1)
        with self.assertRaises(WorkbenchError):self.read(offset=1)
        with self.assertRaises(WorkbenchError):self.read(nx=5,offset=1,model_hash=p["model_hash"])
        with self.assertRaises(WorkbenchError):self.read(nx=True)
        with self.assertRaises(WorkbenchError):self.read(nx=64,ny=64)

    def test_shared_read_only_and_reopen_without_path_storage(self):
        self.build();d=self.c.document.drawing
        p=self.read()
        self.assertIn("read_relief_rough_stock",PUBLIC_TOOLS)
        self.assertIs(self.c.document.drawing,d)
        self.assertFalse(p["machine_output_allowed"])
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"stock.json"
            save_project(d,path)
            other=Commands();other.document.edit(read_project(path));self.c=other
            self.assertEqual(p["items"],self.read()["items"])

    def test_mouse_entry_computes_and_changing_grid_count_clears_old_cells(self):
        from PySide6.QtWidgets import QApplication,QSpinBox,QPushButton,QPlainTextEdit
        from engraving.desktop import WorkbenchWindow
        from engraving.relief_rough_stock_panel import open_rough_stock
        self.build()
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as t:
            w=WorkbenchWindow(Path(t));w.commands.document.edit(self.c.document.drawing)
            try:
                dlg=open_rough_stock(w)
                dlg.findChild(QPushButton,"rough_stock_read").click()
                field=dlg.findChild(QPlainTextEdit,"rough_stock_page")
                self.assertIn("→ Z",field.toPlainText())
                dlg.findChild(QSpinBox,"rough_stock_nx").setValue(5)
                self.assertFalse(field.toPlainText());dlg.reject()
            finally:
                w.hide();w.deleteLater();app.processEvents()
