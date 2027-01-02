"""Synthetic offline A403 regression cases. No machine / private sample required."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QPushButton

from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import CamOperation, Drawing, WorkbenchError
from engraving.fixture_setup import blank, normalized, probe, require_fixture_probe
from engraving.fixture_setup_panel import open_fixture
from engraving.mcp_bridge import make_server
from engraving.storage import read_project, save_project


def pose(offset=(0,0,0), turn=0, flip=False, confirmed=False):
    return dict(offset=list(offset),turn=turn,flip_x=flip,flip_confirmed=confirmed)


def config(**updates):
    d = dict(unit="mm", model_to_work=pose(), stock_to_work=pose(), work_to_device=pose(),
             stock_bounds=[-100,-100,-100,100,100,100], device_bounds=[-200,-200,-200,200,200,200],
             clamps_stock=[], material_ref=None)
    return dict(d, **updates)


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.c=Commands()
        self.dir=Path(self.enterContext(TemporaryDirectory()))

    def draft(self, d, points=None):
        return self.c.preview_fixture_setup(d, **self.c.guard(), points_model_mm=points)

    def commit(self, d):
        self.c._commit_fixture(self.draft(d)["fixture_preview_id"])

    def test_four_distinct_frames_and_order(self):
        d=config(model_to_work=pose((10,20,30),90,True,True),
                 stock_to_work=pose((6,9,3),270,True,True),work_to_device=pose((-2,5,7),180))
        r=self.draft(d, [[2,3,4]])
        # Model -> X flip -> Z turn -> translation; work -> stock uses the inverse.
        self.assertEqual(r["frames_mm"][0],dict(model=[2,3,4],work=[13,22,26],stock=[-13,-7,-23],device=[-15,-17,33]))
        self.assertTrue(r["offline_probe_passed"]);self.assertFalse(r["machine_output_allowed"])
        self.assertFalse(self.c.read_fixture_setup(**self.c.guard())["saved"])

    def test_unconfirmed_flip_no_bogus_identity(self):
        r=self.draft(config(stock_to_work=pose(flip=True)),[[1,2,3]])
        self.assertIsNone(r["frames_mm"][0]["stock"]);self.assertEqual(r["frames_mm"][0]["device"],[1,2,3])
        self.assertIn({"type":"flip_not_confirmed","field":"stock_to_work"},r["issues"])
        self.assertFalse(r["offline_probe_passed"])
        m=self.draft(config(model_to_work=None),[[1,2,3]])
        self.assertEqual(m["frames_mm"][0],dict(model=[1,2,3],work=None,stock=None,device=None))

    def test_unknown_clamps_distinct_from_declared_empty(self):
        for value, expect in ((None,False),([],True)):
            self.assertIs(self.draft(config(clamps_stock=value),[[0,0,0]])["offline_probe_passed"],expect)
        self.assertFalse(self.draft(config(),[])["offline_probe_passed"])
        self.assertFalse(self.draft(blank(),[[0,0,0]])["offline_probe_passed"])

    def test_clamp_in_stock_frame_mid_chord_and_boundary_contact(self):
        d=config(stock_to_work=pose((10,0,0)),clamps_stock=[[0,0,0,2,2,2]])
        for y in (0,1,2):
            r=self.draft(d,[[8,y,1],[15,y,1]])
            self.assertIn({"type":"clamp_contact","segment":[0,1],"clamps":[0]},r["issues"])
        self.assertTrue(self.draft(d,[[8,3,1],[15,3,1]])["offline_probe_passed"])
        self.assertFalse(self.draft(d,[[10,0,0]])["offline_probe_passed"])

    def test_stock_and_device_bounds_have_separate_frames(self):
        d=config(stock_bounds=[0,0,0,10,10,10],work_to_device=pose((20,0,0)),device_bounds=[20,0,0,25,10,10])
        self.assertTrue(self.draft(d,[[5,0,0]])["offline_probe_passed"])
        r=self.draft(d,[[6,0,0],[-1,0,0]])
        self.assertIn({"type":"outside","frame":"device","point":0},r["issues"])
        self.assertIn({"type":"outside","frame":"stock","point":1},r["issues"])
        self.commit(d)
        self.assertTrue(require_fixture_probe(self.c.document.drawing,[[2,0,0]])["offline_probe_passed"])
        with self.assertRaises(ValueError):require_fixture_probe(self.c.document.drawing,[[6,0,0]])
        with self.assertRaises(ValueError):require_fixture_probe(Drawing(),[[0,0,0]])

    def test_invalid_or_unrepresentable_inputs_reject(self):
        values=[config(unit="in"),config(model_to_work=pose(turn=45)),config(stock_to_work=pose(confirmed=True)),
                config(device_bounds=[0,0,0,1,1,0]),config(clamps_stock=[None]),config(material_ref="unknown..v1")]
        for d in values:
            with self.subTest(d=d), self.assertRaises(WorkbenchError):self.draft(d)
        for pts in ([[True,0,0]],[[float("nan"),0,0]],[[2**60+1,0,0]],[[0,0,0]]*129):
            with self.assertRaises(WorkbenchError):self.draft(config(),pts)
        with self.assertRaises(WorkbenchError):
            self.draft(config(model_to_work=pose((2**60,0,0))),[[1,0,0]])

    def test_roundtrip_preserves_catalog_pin_and_legacy(self):
        p=self.dir/"example.cad.json"
        save_project(Drawing(),p)
        self.assertLess(json.loads(p.read_text("utf-8"))["schema_version"],43)
        add=self.c.preview_process_catalog("material","oak","add",**self.c.guard(),
            value={"name":"Synthetic","group":"","unit":"mm","fields":{}})
        self.c._commit_catalog(add["catalog_preview_id"])
        self.commit(config(material_ref="oak..v1"))
        with self.assertRaises(WorkbenchError):
            self.c.preview_process_catalog("material","oak","archive",**self.c.guard(),base_version=1)
        d=self.c.document.drawing;save_project(d,p,overwrite=True)
        self.assertEqual(read_project(p),d)
        data=json.loads(p.read_text("utf-8"))
        self.assertEqual((data["schema_version"],data["fixture_base_schema_version"]),(43,42))
        data["fixture_setup"]["material_ref"]="oak..v2"
        p.write_text(json.dumps(data),"utf-8")
        with self.assertRaises(WorkbenchError):read_project(p)

    def test_ticket_revision_cancel_and_history(self):
        first=self.draft(config())["fixture_preview_id"]
        second=self.draft(config(clamps_stock=None))["fixture_preview_id"]
        self.c._drop_fixture(first)
        with self.assertRaises(WorkbenchError):self.c._commit_fixture(first)
        with patch("engraving.fixture_setup.monotonic",return_value=float("inf")),self.assertRaises(WorkbenchError):
            self.c._commit_fixture(second)
        self.c._commit_fixture(second)
        self.assertIsNone(self.c._fixture_ticket)
        self.c.undo(**self.c.guard());self.assertFalse(self.c.read_fixture_setup(**self.c.guard())["saved"])
        self.c.redo(**self.c.guard());self.assertTrue(self.c.read_fixture_setup(**self.c.guard())["saved"])
        third=self.draft(config())["fixture_preview_id"]
        self.c.create_line([0,0],[2,1],**self.c.guard())
        with self.assertRaises(WorkbenchError):self.c._commit_fixture(third)

    def test_existing_frozen_operation_not_reframed(self):
        op=CamOperation("op","request","plan","source",(),"{}",'{"frame":{"z_zero":"stock_top"}}',enabled=False)
        self.c.document.edit(replace(self.c.document.drawing,cam_operations=(op,)))
        self.commit(config(model_to_work=pose(turn=270)))
        self.assertIs(self.c.document.drawing.cam_operations[0],op)

    def test_remote_previews_mouse_confirms_and_input_change_invalidates(self):
        app=QApplication.instance() or QApplication([]);w=WorkbenchWindow(self.dir);self.c=w.commands
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        async def request():
            def route(ws,n,a):return {"ok":True,"result":self.c.call_local(n,a,ws)}
            with patch("engraving.mcp_bridge.request_tool",side_effect=route):
                ret=await make_server(self.dir).call_tool("preview_fixture_setup",
                    dict(self.c.guard(),specification=config(),points_model_mm=[[1,2,3]]))
                return ret.structured_content["result"]
        for cancel in (True,False):
            r=asyncio.run(request());self.assertTrue(r["desktop_confirmation_required"])
            dlg=open_fixture(w,review=True)
            buttons={b.text():b for b in dlg.findChildren(QPushButton)}
            self.assertFalse(buttons["确定"].isEnabled());buttons["预览"].click()
            self.assertIn("device",dlg.findChild(QPlainTextEdit,"fixture_report").toPlainText())
            buttons["取消" if cancel else "确定"].click()
            self.assertIs(self.c.read_fixture_setup(**self.c.guard())["saved"],not cancel)
        self.assertNotIn("_commit_fixture",PUBLIC_TOOLS)
        dlg=open_fixture(w);buttons={b.text():b for b in dlg.findChildren(QPushButton)}
        buttons["预览"].click();self.assertTrue(buttons["确定"].isEnabled())
        dlg.findChild(QLineEdit,"fixture_stock_bounds").setText("0,0,0,10,10,10")
        self.assertFalse(buttons["确定"].isEnabled());self.assertIsNone(self.c._fixture_ticket)
        dlg.reject()
