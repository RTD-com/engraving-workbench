"""A414 synthetic-only. These cases exercise offline geometry, not machine acceptance."""
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from engraving import fixture_setup, material_frame as mf, process_catalog
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Line


class MaterialFrame(TestCase):
    def setUp(self):
        c=self.c=Commands()
        catalog=process_catalog.read_rows([dict(kind="tool",key="mill",version=1,archived=False,
            value=dict(name="public mill",group="",unit="mm",fields=dict(shape="flat_end",diameter=2)))])
        pose=dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
        self.fixture=dict(unit="mm",model_to_work=pose,stock_to_work=pose,work_to_device=pose,
                     stock_bounds=[0,0,-3,8,6,0],device_bounds=[-2,-2,-6,10,8,9],
                     clamps_stock=[[3.5,5.5,1.5,4.5,6.2,3]],material_ref=None)
        drawing=replace(c.document.drawing,entities=(Entity("span",Line((2,3),(6,3))),),
                        process_catalog=catalog,fixture_setup_json=fixture_setup.encode(self.fixture,catalog))
        c.document.edit(drawing)
        self.tool="mill..v1"
        spec=dict(mode="declared_contour",intent="trace",direction="from_start",compensation="none",
                  tool_id=self.tool,depth_mm=1,max_stepdown_mm=1,safety_z_mm=2,tool_diameter_mm=2,
                  work_origin_mm=[0,0],stock_bounds_mm=[0,0,8,6])
        proposed=c.preview_process_tree(dict(action="create_planar",entity_ids=["span"],parameters=spec),**c.guard())
        self.op=c._commit_tree(proposed["tree_preview_id"])["operation_id"]
        self.src=dict(mode="sequence",operation_ids=[self.op],links=[])
        self.holder={self.tool:dict(bottom_above_tip_mm=1.25,height_mm=2,diameter_mm=6)}

    def read(self,cursor=0,**kw):
        args=dict(source=self.src,nx=8,ny=6,reference_z_mm=-.25,holders={},**self.c.guard())
        args.update(kw)
        return self.c.read_material_frame(cursor=cursor,**args)

    def test_finite_segment_cell_min_max_diagonal_and_closed_corner(self):
        a,b=tuple(map(F,(0,0))),tuple(map(F,(2,2)))
        self.assertEqual(mf.segment_box(a,b,tuple(map(F,(0,1,1,2)))),(0,F(2)))
        self.assertEqual(mf.segment_box(a,b,tuple(map(F,(3,3,4,4)))),(F(2),F(8)))
        # Point passes near, but not inside, the expanded square's corner.
        hit=mf.envelope_hit({},(F(0),F(0),F(0)),(F(0),F(0),F(0)),F(1),F(1),F(1),
                            tuple(map(F,(1,1,1,3,3,2))))
        self.assertIsNone(hit)

    def test_same_time_z_clip_before_xy_not_independent_projection(self):
        box=tuple(map(F,(8,0,1,10,1,2)))
        a=(F(0),F(0),F(0));b=(F(10),F(0),F(10))
        self.assertIsNone(mf.envelope_hit({},a,b,F(1),F(1),F(1),box))
        self.assertEqual(mf.envelope_hit({},a,(F(10),F(0),F(0)),F(1),F(1),F(1),box),
                         "declared_envelope_contact")

    def test_arc_envelope_never_fabricates_chord_cut_or_claims_certain_hit(self):
        row=dict(type="arc",motion="cut",center_mm=[0,0,-2],radius_mm=5,start_angle_deg=0,sweep_deg=90)
        a=tuple(map(F,(5,0,-2)));b=tuple(map(F,(0,5,-2)))
        self.assertIsNone(mf.mill_interval(row,a,b,tuple(map(F,(-1,-1,1,1))),F(1),"flat_end"))
        self.assertIsNone(mf.mill_interval(row,a,b,tuple(map(F,(-6,-1,-5,0))),F(1),"flat_end"))
        self.assertEqual(mf.envelope_hit(row,a,b,F(1),F(1),F(2),tuple(map(F,(0,5,-1,1,6,1)))),
                         "declared_envelope_contact")
        tiny=tuple(map(F,(4.875,0,5.125,.125)))
        self.assertEqual(mf.mill_interval(row,a,b,tiny,F(1),"flat_end"),(-2,-2))
        reverse=dict(row,start_angle_deg=90,sweep_deg=-90)
        self.assertEqual(mf.mill_interval(reverse,b,a,tiny,F(1),"flat_end"),(-2,-2))

    def test_drill_does_not_assume_tip_form_and_ball_is_not_flat(self):
        a=tuple(map(F,(0,0,1)));b=tuple(map(F,(0,0,-2)));rect=tuple(map(F,(0,0,1,1)))
        self.assertEqual(mf.mill_interval(dict(motion="drill"),a,b,rect,F(2),"drill"),(-2,0))
        self.assertEqual(mf.mill_interval(dict(motion="approach"),a,b,rect,F(2),"ball_end"),(-2,-1))
        self.assertIsNone(mf.mill_interval(dict(motion="retract"),b,a,rect,F(2),"ball_end"))

    def test_prefix_material_volume_and_plane_difference_roundtrip_without_recut(self):
        c=self.c;guard=c.guard();drawing=c.document.drawing
        initial=self.read(0);self.assertEqual(initial["remaining_volume_mm3"],[144,144])
        self.assertEqual(initial["removed_volume_mm3"],[0,0]);self.assertEqual(initial["actions"],3)
        cut=self.read(2,model_hash=initial["model_hash"])
        cell=next(v for v in cut["cells"] if (v["ix"],v["iy"])==(3,2))
        self.assertEqual(cell["top_z_mm"],[-1,-1]);self.assertEqual(cell["comparison"],"below_plane")
        self.assertEqual(cell["excess_z_mm"],[-.75,-.75]);self.assertEqual(cell["last_bounds_change_action"],1)
        self.assertEqual(cut["current_action"]["operation_id"],self.op)
        self.assertGreater(cut["removed_volume_mm3"][0],0);self.assertFalse(cut["machine_output_allowed"])
        self.assertEqual(self.read(3)["cells"],cut["cells"]);self.assertEqual(self.read(0)["cells"],initial["cells"])
        self.assertEqual(c.guard(),guard);self.assertIs(c.document.drawing,drawing)

    def test_contact_interior_of_move_and_unnamed_holder_not_a_clearance(self):
        p=self.read(2,holders=self.holder)
        self.assertIn(1,p["flagged_action_indices"])
        self.assertEqual(p["current_holder_hits"],[dict(action_index=1,tool_id=self.tool,clamp_index=0,
                                                       status="declared_envelope_contact")])
        u=self.read(2);self.assertEqual(u["holder_unknown_tools"],[self.tool])
        self.assertFalse(u["physical_removal_verified"])

    def test_source_binding_guard_and_bounds_fail_closed(self):
        p=self.read()
        for kw in (dict(nx=9),dict(holders=self.holder),dict(reference_z_mm=-1)):
            with self.subTest(kw=kw),self.assertRaises(WorkbenchError):
                self.read(1,model_hash=p["model_hash"],**kw)
        for kw in (dict(holders={"unknown":{}}),dict(reference_z_mm=1),dict(source={"moves":[]}),
                   dict(holders={self.tool:{"bottom_above_tip_mm":0}}),dict(nx=True),dict(ny=48,nx=48)):
            with self.subTest(kw=kw),self.assertRaises(WorkbenchError):self.read(**kw)
        render=mf.prepare(self.c,self.src,4,4,-1,{},**self.c.guard())
        with self.assertRaises(WorkbenchError):render(4)
        self.c.move_entities(["span"],(0,.25),**self.c.guard())
        with self.assertRaises(WorkbenchError):render(0)
        with self.assertRaises(WorkbenchError):self.read()

    def test_same_source_event_is_not_removal(self):
        from test_a408_process_sequence import Sequence
        sample=Sequence();sample.setup_jobs()
        src=dict(mode="sequence",operation_ids=sample.ids,links=sample.links)
        render=mf.prepare(sample.c,src,3,2,-1,{},**sample.c.guard())
        sequence=sample.read(limit=100)["steps"]
        at=next(r["index"] for r in sequence if r.get("event")=="tool_change")
        self.assertEqual(render(at)["cells"],render(at+1)["cells"])
        self.assertEqual(render(at+1)["current_action"]["at_mm"],sequence[at]["at_mm"])

    def test_ball_design_is_original_bilinear_field_not_previous_stock(self):
        from test_a410_relief_finish_zones import Finishing
        sample=Finishing();sample.build()
        src=dict(mode="ball_finish",operation_id=sample.op,ball_tool_ref="ball_end..v1",stepover_mm=1,
                 max_span_mm=1,safety_z_mm=2,zone="all",grade_threshold=.1)
        render=mf.prepare(sample.c,src,3,2,-1,{},**sample.c.guard());start=render(0)
        self.assertEqual(start["cells"][0]["design_excess_z_mm"],[6,6])
        end=render(start["actions"])
        self.assertLess(end["remaining_volume_mm3"][0],start["remaining_volume_mm3"][0])
        self.assertFalse(end["coverage_verified"]);self.assertEqual(end["holder_unknown_tools"],["ball_end..v1"])

    def test_material_contact_during_cut_is_potential_not_definite_in_same_cell(self):
        h={self.tool:dict(bottom_above_tip_mm=.5,height_mm=1,diameter_mm=1)}
        p=self.read(2,holders=h)
        self.assertTrue(p["current_stock_hits"])
        self.assertTrue(all(r["status"]=="possible_before_step_material" for r in p["current_stock_hits"]))

    def test_desktop_and_mcp_catalog_and_material_strip(self):
        from PySide6.QtWidgets import QApplication,QLineEdit,QLabel,QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.material_frame_panel import open_frame, StockSection
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            w=WorkbenchWindow(Path(tmp));w.commands.document.edit(self.c.document.drawing)
            try:
                catalog=w.command_catalog()
                definition=catalog["desktop"]["cam.material_frame"]
                self.assertEqual(definition["business"],["read_material_frame"])
                self.assertEqual(definition["mcp"],["read_material_frame"])
                self.assertIn("cam.material_frame",catalog["mcp_tools"]["read_material_frame"]["desktop_entries"])
                self.assertFalse([p for p in catalog["problems"] if "cam.material_frame" in p["detail"]])
                self.assertIn("read_material_frame",PUBLIC_TOOLS)
                d=open_frame(w,w,self.src,[self.tool]);entry=d.findChild(QLineEdit,"frame_target")
                self.assertFalse(entry.text());entry.setText("-.25");d.findChild(QPushButton,"frame_calc").click()
                img=d.findChild(StockSection);self.assertEqual(img.page["cursor"],0)
                d.findChild(QPushButton,"frame_next").click();self.assertEqual(img.page["cursor"],1)
                entry.setText("-1");self.assertIsNone(img.page)
                self.assertFalse(d.findChild(QPushButton,"frame_next").isEnabled());d.reject()
            finally:
                w.hide();w.deleteLater();app.processEvents()
