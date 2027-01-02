"""Synthetic fixtures; operation declarations and stale state, never real machinery."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton

from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import Line
from engraving.mcp_bridge import make_server
from engraving.process_tree_panel import move_step, open_process_tree
from engraving.storage import read_project, save_project


class ProcessTreeTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.path = Path(self.enterContext(TemporaryDirectory()))/"tree.cad.json"

    def seed(self, x, diameter=1, layer='0'):
        self.c.create_line([x,2],[x+2,2],layer=layer,**self.c.guard())
        key = self.c.document.drawing.entities[-1].id
        spec = dict(action="create_planar",entity_ids=[key],parameters=dict(mode="on_line",
                    tool_diameter_mm=diameter,depth_mm=1,max_stepdown_mm=.5,safety_z_mm=4,
                    work_origin_mm=[0,0],stock_bounds_mm=[-20,-20,40,40]))
        res = self.propose(spec)
        self.assertTrue(res["pending_new_operation"])
        self.assertFalse(res["machining_approved"])
        return key,self.c._commit_tree(res["tree_preview_id"])["operation_id"]

    def propose(self, spec):
        return self.c.preview_process_tree(spec,**self.c.guard())

    def apply(self, spec):
        return self.c._commit_tree(self.propose(spec)["tree_preview_id"])

    def rows(self):
        return self.c.read_process_tree(**self.c.guard())["operations"]

    def test_existing_and_created_operations_are_one_sequence(self):
        x,a = self.seed(1)
        self.c.create_line([12,2],[15,2],**self.c.guard())
        y = self.c.document.drawing.entities[-1].id
        spec = self.rows()[0]["settings"]
        p = self.c.cam_preview([y],spec,**self.c.guard())
        b = self.c.cam_commit([y],spec,**self.c.guard(),plan_hash=p["plan_hash"],request_id="other")["operation_id"]
        self.assertEqual([(r["operation_id"],r["source_ids"]) for r in self.rows()],[(a,[x]),(b,[y])])

    def test_group_order_and_enable_do_not_blend(self):
        _,a = self.seed(1); _,b = self.seed(8,2); _,c = self.seed(16)
        self.apply(dict(action="group",ids=[a,c],group="第一组"))
        self.assertEqual([r["group"] for r in self.rows()],["第一组",None,"第一组"])
        self.assertEqual([r["operation_id"] for r in self.rows()],[a,b,c])
        self.apply(dict(action="order",ids=[b,c,a]))
        self.apply(dict(action="enable",ids=[b,c],enabled=False))
        self.assertEqual([r["state"] for r in self.rows()],["disabled","disabled","current"])
        self.assertIsNone(self.c.cam_get(self.c.document.id,b)["preview"])
        self.c.undo(**self.c.guard());self.assertTrue(all(r["enabled"] for r in self.rows()))
        self.c.undo(**self.c.guard());self.assertEqual([r["operation_id"] for r in self.rows()],[a,b,c])

    def test_dependency_change_refreshes_only_selected_original(self):
        self.c.create_layer("lettering",**self.c.guard())
        geom,a = self.seed(1); _,b = self.seed(12,2,layer="lettering")
        d = self.c.document; before = d.drawing
        other = before.cam_operations[1]
        d.edit(replace(before,entities=tuple(replace(e,geometry=Line((1,3),(3,4))) if e.id==geom else e
                                              for e in before.entities)))
        self.c._changed()
        self.assertEqual([r["state"] for r in self.rows()],["stale","current"])
        self.assertIsNone(self.c.cam_get(d.id,a)["preview"])
        p = self.propose(dict(action="refresh",operation_id=a))
        self.assertIn("OPERATION_GEOMETRY_CHANGED",p["previous_reasons"])
        self.assertNotEqual(p["old_source"],p["new_source"])
        self.assertEqual(self.rows()[0]["state"],"stale")
        self.c._commit_tree(p["tree_preview_id"])
        self.assertEqual([r["state"] for r in self.rows()],["current","current"])
        self.assertIs(d.drawing.cam_operations[1],other)
        self.c.undo(**self.c.guard());self.assertEqual(self.rows()[0]["state"],"stale")

    def test_mixed_tree_relief_reuses_bound_grid_not_planar_or_stored_motion(self):
        from test_s20_relief_process import grid_at, specification
        from test_s21_saved_relief import bumped
        _,planar=self.seed(2)
        grid=grid_at(); d=self.c.document
        d.edit(replace(d.drawing,height_grids=(grid,)))
        recipe=specification(); preview=self.c.preview_relief_process(grid.id,recipe,**self.c.guard(),limit=3)
        op=self.c.cam_commit_relief_process(grid.id,recipe,**self.c.guard(),plan_hash=preview["plan_hash"],
                                            request_id="relief-fixture")["operation_id"]
        self.apply(dict(action="group",ids=[planar,op],group="部件"))
        d.edit(replace(d.drawing,height_grids=(bumped(grid),)))
        self.assertEqual([r["state"] for r in self.rows()],["current","stale"])
        with self.assertRaises(WorkbenchError):self.c.cam_read_relief_process(op,**self.c.guard())
        r=self.propose(dict(action="refresh",operation_id=op))
        self.assertEqual(r["source_ids"],[grid.id])
        self.assertIn("OPERATION_GRID_CHANGED",r["previous_reasons"])
        self.c._commit_tree(r["tree_preview_id"])
        self.assertEqual([(r["group"],r["state"]) for r in self.rows()],[("部件","current")]*2)
        self.assertTrue(self.c.cam_read_relief_process(op,**self.c.guard(),limit=1)["steps"])

    def test_disabled_missing_and_unknown_never_offer_old_result(self):
        key,a = self.seed(1);d=self.c.document
        self.apply(dict(action="enable",ids=[a],enabled=False))
        with self.assertRaises(WorkbenchError):self.propose(dict(action="refresh",operation_id=a))
        self.c.undo(**self.c.guard())
        old=d.drawing.cam_operations[0]
        d.edit(replace(d.drawing,cam_operations=(replace(old,dependency_hash=None),)))
        self.assertEqual(self.rows()[0]["state"],"unknown")
        self.assertIsNone(self.c.cam_get(d.id,a)["preview"])
        d.edit(replace(d.drawing,entities=()))
        with self.assertRaises(WorkbenchError):self.propose(dict(action="refresh",operation_id=a))
        self.assertIn("MISSING_OPERATION_GEOMETRY",self.rows()[0]["reasons"])

    def test_storage_old_and_grouped_overlays_strict(self):
        _,a = self.seed(1); _,b=self.seed(12)
        save_project(self.c.document.drawing,self.path)
        self.assertLess(json.loads(self.path.read_text("utf-8"))["schema_version"],44)
        self.apply(dict(action="group",ids=[b],group="复核"))
        saved=self.c.document.drawing
        save_project(saved,self.path,overwrite=True)
        wire=json.loads(self.path.read_text("utf-8"))
        self.assertEqual(wire["operation_groups"],{b:"复核"})
        self.assertEqual(read_project(self.path),saved)
        wire["operation_groups"]["missing"]="复核"
        self.path.write_text(json.dumps(wire),"utf-8")
        with self.assertRaises(WorkbenchError):read_project(self.path)
        self.c.cam_delete(b,**self.c.guard())
        self.assertEqual([r["operation_id"] for r in self.rows()],[a])

    def test_bad_ids_groups_and_missing_datum(self):
        geom,a=self.seed(1)
        for spec in (dict(action="order",ids=[a,a]),dict(action="enable",ids=["missing"],enabled=False),
                     dict(action="enable",ids=[a],enabled=1),dict(action="group",ids=[a],group=" bad "),
                     dict(action="group",ids=[a],group="a\nb"),dict(action="refresh",operation_id=a,force=True)):
            with self.subTest(spec=spec), self.assertRaises(WorkbenchError):self.propose(spec)
        params=self.rows()[0]["settings"];del params["work_origin_mm"]
        with self.assertRaises(WorkbenchError):self.propose(dict(action="create_planar",entity_ids=[geom],parameters=params))

    def test_keyed_cancel_ttl_and_revision_aba(self):
        _,a=self.seed(1)
        req=dict(action="group",ids=[a],group="复核")
        first=self.propose(req)["tree_preview_id"];second=self.propose(req)["tree_preview_id"]
        self.c._drop_tree(first)
        self.assertEqual(self.c._review_tree(second)["request"],req)
        with patch("engraving.process_tree.monotonic",return_value=float("inf")), self.assertRaises(WorkbenchError):
            self.c._review_tree(second)
        self.apply(dict(action="enable",ids=[a],enabled=False));self.c.undo(**self.c.guard())
        with self.assertRaises(WorkbenchError):self.c._commit_tree(second)

    def test_disabled_grouped_operation_keeps_pinned_catalog_reference(self):
        from test_a402_process_catalog import tool
        c=self.c
        def catalog(action,**kwargs):
            got=c.preview_process_catalog("tool","flat",action,**c.guard(),**kwargs)
            c._commit_catalog(got["catalog_preview_id"])
        catalog("add",value=tool(shape="flat_end",diameter=1))
        _,op=self.seed(2)
        d=c.document
        native=d.drawing.cam_operations[0]
        # Only exercise inventory membership; this synthetic declaration is not a solved setup.
        raw=json.dumps({"tool":{"tool_id":"flat..v1"}})
        d.edit(replace(d.drawing,cam_operations=(replace(native,machining_setup_json=raw),)))
        self.apply(dict(action="group",ids=[op],group="待复核"))
        self.apply(dict(action="enable",ids=[op],enabled=False))
        catalog("revise",base_version=1,value=tool(shape="flat_end",diameter=2))
        self.assertEqual(d.drawing.cam_operations[0].machining_setup_json,raw)
        with self.assertRaises(WorkbenchError):catalog("archive",base_version=2)

    def test_new_fixture_declarations_never_transfer_an_old_probe_pass(self):
        from test_a403_fixture_setup import config, pose
        _,op=self.seed(3)
        declaration=config()
        for cfg,passes in ((declaration,True),(config(clamps_stock=None),False),
                           (config(model_to_work=pose(flip=True,confirmed=False)),False)):
            trial=self.c.preview_fixture_setup(cfg,**self.c.guard(),points_model_mm=[[2,3,1]])
            self.assertIs(trial["offline_probe_passed"],passes)
            self.c._commit_fixture(trial["fixture_preview_id"])
            tree=self.c.read_process_tree(**self.c.guard())
            self.assertEqual(tree["operations"][0]["state"],"current")
            self.assertFalse(tree["fixture_probe_inherited"]);self.assertFalse(tree["machining_approved"])

    def test_moving_multiple_runs_preserves_selected_internal_order(self):
        self.assertEqual(move_step(list("abcdef"),set("bce"),True),list("bcaedf"))
        self.assertEqual(move_step(list("abcdef"),set("bce"),False),list("adbcfe"))

    def test_remote_proposal_accept_or_cancel_only_at_desktop(self):
        app=QApplication.instance() or QApplication([])
        w=WorkbenchWindow(self.path.parent);self.c=w.commands
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        _,op = self.seed(4)
        async def remote():
            def run(ws,n,args):return {"ok":True,"result":self.c.call_local(n,args,ws)}
            with patch("engraving.mcp_bridge.request_tool",side_effect=run):
                result=await make_server(self.path.parent).call_tool("preview_process_tree",
                    dict(self.c.guard(),specification=dict(action="group",ids=[op],group="复核组")))
                return result.structured_content["result"]
        for cancel in (True,False):
            req=asyncio.run(remote());self.assertTrue(req["desktop_confirmation_required"])
            dlg=open_process_tree(w,review=True)
            buttons={b.text():b for b in dlg.findChildren(QPushButton)}
            self.assertFalse(buttons["确定"].isEnabled()); buttons["预览"].click()
            self.assertIn(op,dlg.findChild(QPlainTextEdit,"tree_change").toPlainText())
            buttons["取消" if cancel else "确定"].click()
            self.assertEqual(self.rows()[0]["group"],None if cancel else "复核组")
        self.assertNotIn("_commit_tree",PUBLIC_TOOLS)
