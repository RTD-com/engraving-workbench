"""Synthetic A402 contracts. No user material, manufacturer's software or machine."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPlainTextEdit, QPushButton

from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import CamOperation, Drawing, SavedRecipePairDraft, WorkbenchError
from engraving.mcp_bridge import make_server
from engraving.process_catalog import read_rows
from engraving.process_catalog_panel import open_catalog
from engraving.storage import read_project, save_project


def tool(unit="mm", **fields):
    return dict(name="试验刀", group="synthetic", unit=unit, fields=fields)


def material(unit="mm", **fields):
    return dict(name="试验材", group="", unit=unit, fields=fields)


class Inventory(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def propose(self, kind, key, action, **kwargs):
        return self.c.preview_process_catalog(kind, key, action, **self.c.guard(), **kwargs)

    def commit(self, *args, **kwargs):
        p = self.propose(*args, **kwargs)
        self.c._commit_catalog(p["catalog_preview_id"])
        return p["after"]

    def query(self, **kwargs):
        return self.c.query_process_catalog(**self.c.guard(), **kwargs)

    def test_unknowns_are_not_fabricated(self):
        self.assertEqual(self.query()["entries"], [])
        p = self.commit("tool", "T0", "add", value=tool())
        self.assertIsNone(p["setup_tool"])
        self.assertIsNone(p["dimensions_mm"]["diameter_mm"])
        m = self.commit("material", "M", "add", value=material(lateral_ratio=0.4))
        self.assertIsNone(m["dimensions_mm"]["max_depth_mm"])
        self.assertEqual(m["value"]["fields"]["lateral_ratio"], 0.4)
        self.assertFalse(self.query()["machining_approved"])

    def test_original_inch_and_mm_view_with_independent_angle(self):
        t = self.commit("tool","V","add",value=tool("in",shape="v_bit", diameter=0.25, included_angle_deg=60,tip_diameter=0))
        self.assertEqual(t["value"]["fields"]["diameter"],0.25)
        self.assertEqual(t["setup_tool"], dict(kind="v_bit", diameter_mm=6.35, tip_diameter_mm=0,
                                                included_angle_deg=60, tool_id="V..v1"))
        e = self.commit("tool","partial","add",value=tool(shape="v_bit",diameter=8, included_angle_deg=30))
        self.assertIsNone(e["setup_tool"])
        self.assertEqual(self.commit("material","m","add",value=material("in",max_depth=2))["dimensions_mm"]["max_depth_mm"],50.8)

    def test_invalid_values_and_absent_units(self):
        bad = [tool(""),tool(shape="other"),tool(diameter=True),tool(diameter=float("inf")),
               tool(shape="flat_end",tip_diameter=0),tool(shape="v_bit",diameter=1,tip_diameter=1),
               tool(shape="v_bit",included_angle_deg=180),tool(undeclared_field=1)]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(WorkbenchError):
                self.propose("tool","T","add",value=value)
        self.assertEqual(self.c.document.drawing,Drawing())

    def test_copy_revise_query_page_and_stale_revision(self):
        one = self.commit("tool","T","add",value=tool(shape="flat_end",diameter=3))
        self.commit("tool","T","copy",base_version=1,new_key="U")
        self.commit("tool","T","revise",base_version=1,value=tool(shape="ball_end",diameter=4))
        self.assertEqual(self.query(key="T",include_history=True)["entries"][0],one)
        self.assertEqual(self.query(key="U")["entries"][0]["setup_tool"]["diameter_mm"],3)
        self.assertEqual((self.query(search="SYNTHETIC",limit=1,offset=1)["entries"][0]["key"],
                          self.query()["total"]),("U",2))
        for kw in (dict(base_version=1),dict(base_version=True)):
            with self.assertRaises(WorkbenchError):self.propose("tool","T","archive",**kw)
        with self.assertRaises(WorkbenchError):self.propose("tool","t","add",value=tool())
        two = self.c.document.drawing
        self.c.undo(**self.c.guard());self.c.redo(**self.c.guard())
        self.assertEqual(self.c.document.drawing,two)

    def test_immutable_operation_and_explicit_reference_guard(self):
        self.commit("tool","A","add",value=tool(shape="flat_end",diameter=2))
        self.commit("material","M","add",value=material())
        self.commit("material","stock-only","add",value=material())
        op = CamOperation("op","request","plan","source",(),json.dumps({"parameters":[{"material_id":"M"}]}),
                          json.dumps({"tool":{"tool_id":"A..v1","diameter_mm":2},"stock":{"stock_id":"stock-only"}}),
                          enabled=False)
        self.c.document.edit(replace(self.c.document.drawing,cam_operations=(op,)))
        self.commit("tool","A","revise",base_version=1,value=tool(shape="flat_end",diameter=4))
        self.assertIs(self.c.document.drawing.cam_operations[0],op)
        for kind,key,version in (("tool","A",2),("material","M",1)):
            with self.assertRaises(WorkbenchError):self.propose(kind,key,"archive",base_version=version)
        self.commit("material","stock-only","archive",base_version=1)
        self.assertEqual(self.query(key="stock-only")["total"],0)
        self.assertTrue(self.query(key="stock-only",include_history=True)["entries"][-1]["archived"])
        with self.assertRaises(WorkbenchError):self.propose("material","stock-only","add",value=material())

    def test_explicit_reference_in_a_saved_recipe(self):
        self.commit("material","M","add",value=material())
        d = replace(self.c.document.drawing,recipe_pair_draft=SavedRecipePairDraft("p","example",
                    '{"pair":{"material_id":"M..v1"}}',"digest"))
        from engraving.process_catalog import plan
        with self.assertRaisesRegex(ValueError,"不可归档"):plan(d,"material","M","archive",1,None,None)

    def test_v42_roundtrip_and_no_change_to_legacy_without_catalog(self):
        p=self.root/"old.cad.json";save_project(Drawing(),p)
        self.assertLess(json.loads(p.read_text("utf-8"))["schema_version"],42)
        self.assertEqual(read_project(p).process_catalog,())
        self.commit("material","M","add",value=material(max_depth=3))
        self.commit("material","M","revise",base_version=1,value=material(max_depth=5))
        target=self.root/"new.cad.json";save_project(self.c.document.drawing,target)
        obj=json.loads(target.read_text("utf-8"))
        self.assertEqual(obj["schema_version"],42);self.assertEqual(read_project(target),self.c.document.drawing)
        obj["process_catalog"][0]["version"]=2
        target.write_text(json.dumps(obj),"utf-8")
        with self.assertRaises(WorkbenchError):read_project(target)

    def test_malformed_history_does_not_resurrect_archived_item(self):
        e = self.commit("tool","T","add",value=tool())
        self.commit("tool","T","archive",base_version=1)
        rows=[row.wire() for row in self.c.document.drawing.process_catalog]
        with self.assertRaises(ValueError):read_rows(rows+[dict(rows[0],version=3)])
        with self.assertRaises(ValueError):read_rows([dict(rows[0],archived=True)])
        altered=dict(rows[-1],value=tool(diameter=2))
        with self.assertRaises(ValueError):read_rows([rows[0],altered])
        self.assertEqual(e["reference_id"],"T..v1")

    def test_keyed_cancel_expiry_and_guard(self):
        a=self.propose("tool","T","add",value=tool())["catalog_preview_id"]
        b=self.propose("tool","U","add",value=tool())["catalog_preview_id"]
        self.c._drop_catalog(a)
        with self.assertRaises(WorkbenchError):self.c._commit_catalog(a)
        self.assertEqual(self.c._review_catalog(b)["after"]["key"],"U")
        with patch("engraving.process_catalog.monotonic",return_value=float("inf")), self.assertRaises(WorkbenchError):
            self.c._commit_catalog(b)
        self.c.create_line([0,0],[2,1],**self.c.guard())
        with self.assertRaises(WorkbenchError):self.c._commit_catalog(b)
        self.assertEqual(self.query()["entries"],[])

    def test_mcp_proposes_desktop_confirms_and_cancels(self):
        app=QApplication.instance() or QApplication([]);w=WorkbenchWindow(self.root);self.c=w.commands
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        async def ask():
            def route(ws,n,a):return {"ok":True,"result":self.c.call_local(n,a,ws)}
            with patch("engraving.mcp_bridge.request_tool",side_effect=route):
                ret=await make_server(self.root).call_tool("preview_process_catalog",
                       dict(self.c.guard(), kind="material",key="wood",action="add",value=material()))
                return ret.structured_content["result"]
        for cancel in (True,False):
            result=asyncio.run(ask());dlg=open_catalog(w,review=True)
            buttons={b.text():b for b in dlg.findChildren(QPushButton)}
            self.assertFalse(buttons["确定"].isEnabled())
            buttons["预览"].click()
            self.assertIn(result["after"]["reference_id"],dlg.findChild(QPlainTextEdit).toPlainText())
            self.assertEqual(self.query()["total"],0)
            buttons["取消" if cancel else "确定"].click()
            self.assertIsNone(self.c._catalog_ticket)
        self.assertEqual(self.query()["total"],1)
        self.assertNotIn("_commit_catalog",PUBLIC_TOOLS)
        with self.assertRaises(WorkbenchError):self.c.call_local("_commit_catalog",{},self.root)

    def test_direct_mouse_form_rejects_confirmation_after_field_change(self):
        app=QApplication.instance() or QApplication([]);w=WorkbenchWindow(self.root);self.c=w.commands
        self.addCleanup(app.processEvents);self.addCleanup(w.deleteLater)
        dlg=open_catalog(w)
        def field(cls,n):return dlg.findChild(cls,"processCatalog_"+n)
        field(QLineEdit,"key").setText("new")
        field(QLineEdit,"name").setText("Declared only")
        unit=field(QComboBox,"unit");unit.setCurrentIndex(unit.findData("mm"))
        buttons={b.text():b for b in dlg.findChildren(QPushButton)}
        buttons["预览"].click()
        self.assertTrue(buttons["确定"].isEnabled())
        field(QLineEdit,"name").setText("Updated")
        self.assertFalse(buttons["确定"].isEnabled());self.assertIsNone(self.c._catalog_ticket)
        buttons["预览"].click();buttons["确定"].click()
        self.assertEqual(self.query()["entries"][0]["value"]["name"],"Updated")
        self.assertIsNone(self.query()["entries"][0]["setup_tool"])
