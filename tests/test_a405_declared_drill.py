"""Public synthetic contracts for A405, not reference software or physical acceptance."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import fixture_setup, process_catalog
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Circle, DesignPoint, Line
from engraving.storage import read_project, save_project


def catalog():
    return process_catalog.read_rows([dict(kind="tool",key="test-bit", version=1,archived=False,
        value=dict(name="Test drill",group="",unit="mm",fields=dict(shape="drill",diameter=2)))])


def basis(**changes):
    pose=dict(offset=[0,0,0],turn=0,flip_x=False,flip_confirmed=False)
    return {"unit":"mm","model_to_work":dict(pose,offset=[-10,-20,0]),"stock_to_work":pose,
            "work_to_device":pose,"stock_bounds":[0,0,-6,20,20,0],
            "device_bounds":[-5,-5,-20,25,25,20],"clamps_stock":[],"material_ref":None,**changes}


class PointJobs(unittest.TestCase):
    def setUp(self):
        self.c=Commands()
        entities=(Entity("p",DesignPoint((14,24))),Entity("r",Circle((22,32),1)),
                  Entity("other",Circle((15,22),1)),Entity("l",Line((13,23),(17,29))))
        self.c.document.edit(replace(self.c.document.drawing,entities=entities,process_catalog=catalog(),
                                    fixture_setup_json=fixture_setup.encode(basis(),catalog())))
        self.spec=dict(mode="declared_drill",tool_diameter_mm=2,depth_mm=2.5,max_stepdown_mm=1,
            safety_z_mm=3,stock_bounds_mm=[0,0,20,20],work_origin_mm=[10,20],tool_id="test-bit..v1",
            targets=[dict(entity_id="r",feature="circle_center",diameter_mm=2),
                     dict(entity_id="p",feature="design_point",diameter_mm=2)])
        self.ids=["p","r"]
    def trial(self, spec=None):
        return self.c.cam_preview(self.ids,self.spec if spec is None else spec,**self.c.guard())
    def propose(self):
        return self.c.preview_process_tree(dict(action="create_planar",entity_ids=self.ids,
                                                parameters=self.spec),**self.c.guard())
    def commit(self):
        return self.c._commit_tree(self.propose()["tree_preview_id"])["operation_id"]
    def fixture(self, **kwargs):
        d=self.c.document.drawing
        self.c.document.edit(replace(d, fixture_setup_json=fixture_setup.encode(basis(**kwargs),d.process_catalog)))
    def test_declared_start_order_levels_and_xy(self):
        p=self.trial()
        self.assertEqual([l["z_mm"] for l in p["levels"]],[-1,-2,-2.5])
        for level in p["levels"]:
            self.assertEqual([r["entity_id"] for r in level["paths"]],["r","p"])
            self.assertEqual([r["drill_xy_mm"] for r in level["paths"]],[[12,12],[4,4]])
            self.assertFalse(any("centerline" in r for r in level["paths"]))
        self.assertEqual(p["levels"][1]["paths"][0]["motions"][0]["from_mm"],[4,4,3])
        self.assertIsNone(p["point_job_review"]["feed_mm_min"])
        self.assertFalse(p["point_job_review"]["machine_output_allowed"])
        self.assertEqual(self.propose()["point_job_review"],p["point_job_review"])
        b=deepcopy(self.spec);b["targets"].reverse()
        self.assertEqual(self.trial(b)["levels"][0]["paths"][0]["entity_id"],"p")
    def test_missing_duplicate_type_and_diameter_identify_source(self):
        for ids,feature,size,expected in [(["p"],"design_point",2,"POINT_JOB_SELECTION"),
                (["p","r","other"],"design_point",2,"POINT_JOB_SELECTION"),
                (["p","r"],"circle_center",2,"POINT_JOB_FEATURE"),
                (["p","r"],"design_point",4,"POINT_JOB_DIAMETER")]:
            with self.subTest(expected=expected,ids=ids):
                self.ids=ids
                b=deepcopy(self.spec);b["targets"][1].update(feature=feature,diameter_mm=size)
                with self.assertRaises(WorkbenchError) as e:self.trial(b)
                self.assertEqual(e.exception.code,expected)
        self.ids=["p","r"]
        d=self.c.document.drawing
        self.c.document.edit(replace(d,entities=(replace(d.entities[0],geometry=DesignPoint((22,32))),*d.entities[1:])))
        with self.assertRaises(WorkbenchError) as e:self.trial()
        self.assertEqual(e.exception.code,"POINT_JOB_DUPLICATE")
        self.assertIn("r",str(e.exception));self.assertIn("p",str(e.exception))
        b=deepcopy(self.spec);b["targets"].append(b["targets"][0].copy())
        with self.assertRaises(WorkbenchError) as e:self.trial(b)
        self.assertEqual(e.exception.code,"POINT_JOB_REPEATED_ID")
    def test_fixture_stock_radius_depth_unknown_and_travel(self):
        for changes in [dict(clamps_stock=None), dict(clamps_stock=[[7,7,2,9,9,4]]),
                dict(clamps_stock=[[12.8,12.8,-2,13,13,1]]),
                dict(device_bounds=[-5,-5,-5,25,25,2]),dict(stock_bounds=[0,0,-2,20,20,0])]:
            with self.subTest(changes=changes):
                self.fixture(**changes)
                with self.assertRaises(WorkbenchError):self.trial()
        self.fixture()
        for field,value in [("tool_id","test-bit..v2"),("tool_diameter_mm",3),("work_origin_mm",[0,0]),
                            ("depth_mm",None),("safety_z_mm",0)]:
            with self.subTest(field=field):
                with self.assertRaises(WorkbenchError):self.trial(dict(self.spec,**{field:value}))
        self.assertFalse(self.c.document.drawing.cam_operations)
    def test_no_remote_commit_old_token_or_implicit_point_conversion(self):
        first=self.propose()["tree_preview_id"];second=self.propose()["tree_preview_id"]
        with self.assertRaises(WorkbenchError):self.c._commit_tree(first)
        self.c._drop_tree(first);self.assertTrue(self.c._review_tree(second)["desktop_confirmation_required"])
        before=self.c.document.drawing
        with self.assertRaises(WorkbenchError) as e:
            self.c.cam_commit(self.ids,self.spec,plan_hash=self.trial()["plan_hash"],request_id="test",**self.c.guard())
        self.assertEqual(e.exception.code,"DESKTOP_CONFIRMATION_REQUIRED");self.assertIs(before,self.c.document.drawing)
        self.assertNotIn("_store_planar_preview",PUBLIC_TOOLS)
        b={k:v for k,v in self.spec.items() if k not in ("targets","tool_id")};b["mode"]="drill_points"
        with self.assertRaises(WorkbenchError):self.trial(b)
    def test_native_save_reopen_undo_and_precise_stale_gate(self):
        oid=self.commit()
        read=lambda:self.c.cam_get(self.c.document.id,oid)
        original=read()["preview"]["levels"]
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"points.cad.json"
            save_project(self.c.document.drawing,path)
            rebuilt=Commands();rebuilt.document.edit(read_project(path))
            self.assertEqual(rebuilt.cam_get(rebuilt.document.id,oid)["preview"]["levels"],original)
        self.c.move_entities(["other"],(1,0),**self.c.guard());self.assertFalse(read()["stale"])
        self.c.move_entities(["p"],(2,0),**self.c.guard());self.assertIsNone(read()["preview"])
        review=self.c.preview_process_tree(dict(action="refresh",operation_id=oid),**self.c.guard())
        self.assertEqual(review["point_job_review"]["targets"][1]["work_xy_mm"],[6,4])
        self.c._commit_tree(review["tree_preview_id"]);self.assertFalse(read()["stale"])
        self.c.undo(**self.c.guard());self.assertTrue(read()["stale"])
        self.fixture(device_bounds=[-5,-5,-20,25,25,2])
        with self.assertRaises(WorkbenchError):
            self.c.preview_process_tree(dict(action="refresh",operation_id=oid),**self.c.guard())
        self.assertIn(oid, process_catalog.references(self.c.document.drawing,"tool","test-bit",catalog()))
    def test_ui_select_reorder_and_preview_matches_internal_proposal(self):
        from PySide6.QtWidgets import QApplication,QComboBox,QLineEdit,QPushButton,QTableWidget
        from engraving.desktop import WorkbenchWindow
        from engraving.declared_drill_panel import open_point_job
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            w=WorkbenchWindow(Path(tmp))
            try:
                w.commands.document.edit(self.c.document.drawing);w.commands.select_entities(["p","r"])
                w.show()
                dlg=open_point_job(w);app.processEvents()
                t=dlg.findChild(QTableWidget,"point_job_targets");t.item(0,2).setText("2")
                t.selectRow(1)
                next(b for b in dlg.findChildren(QPushButton) if b.text()=="上移").click()
                tool=dlg.findChild(QComboBox,"point_job_tool");tool.setCurrentIndex(tool.findData("test-bit..v1"))
                for k in ("depth_mm","safety_z_mm","max_stepdown_mm"):
                    dlg.findChild(QLineEdit,"point_job_"+k).setText(str(self.spec[k]))
                dlg.findChild(QPushButton,"commandPreview").click()
                saved=w.commands._tree_ticket
                self.assertIsNotNone(saved)
                result=w.commands._review_tree(saved[3])
                self.assertEqual(result["point_job_review"],self.trial()["point_job_review"])
                t.item(0,2).setText("3");self.assertIsNone(w.commands._tree_ticket)
            finally:
                w.hide();w.deleteLater();app.processEvents()
