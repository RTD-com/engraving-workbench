"""Actual Qt menu for S17 R12 trace previews on deliberately ambiguous synthetic originals."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
)
from shiboken6 import isValid

from menu_test_support import leaf, path_to
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.r12_source_panel import LOOKUP_TITLE
from engraving.r12_trace_panel import MENU_TITLE, _PAGE
import test_s17_r12_trace_toolpath as trace_contract
from test_s17_r12_trace_toolpath import FAR, INTENDED, TOOL, write_panel


class DesktopR12TraceTests(unittest.TestCase):
    load, assign, request = (trace_contract.R12TraceToolpathTests.load, trace_contract.R12TraceToolpathTests.assign,
                             trace_contract.R12TraceToolpathTests.request)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.root / "synthetic.dxf"
        self.app = QApplication.instance() or QApplication([])
        self.window = WorkbenchWindow(self.root)
        self.c = self.window.commands
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        if self.window._operation_form is not None:
            self.window._operation_form.reject()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, menu, name):
        return leaf(self.window, name)

    def by_name(self, dialog, cls, name):
        child = dialog.findChild(cls, "r12Trace" + name)
        self.assertIsNotNone(child, name)
        return child

    def form(self):
        path = path_to(self.window, MENU_TITLE)
        self.assertEqual([a.text() for a in path[:-1]], ["刀具路径", "点与二维路径"])
        order = [a.text() for a in path[-2].menu().actions()]
        self.assertEqual(order[order.index(MENU_TITLE) - 1], "二维刀路预览…")
        self.action("加工", MENU_TITLE).trigger()
        d = self.window._operation_form
        self.assertTrue(d.isVisible())
        self.assertEqual(d.objectName(), "r12TraceDialog")
        fields = "StockId ToolId FrameId Left Bottom Right Top OriginX OriginY Thickness Diameter Depth Stepdown SafeZ"
        p = SimpleNamespace(dialog=d, fields={key: self.by_name(d, QLineEdit, key) for key in fields.split()})
        for name, cls in dict(Instance=QComboBox, Sha=QLineEdit, Ordinals=QLineEdit, Sources=QComboBox, Axes=QCheckBox,
                              Evidence=QPlainTextEdit, Actions=QPlainTextEdit, Status=QLabel, Preview=QPushButton,
                              Prev=QPushButton, Next=QPushButton).items():
            setattr(p, name.lower(), self.by_name(d, cls, name))
        self.assertTrue(p.evidence.isReadOnly() and p.actions.isReadOnly())
        self.assertIsNone(p.instance.currentData())
        self.assertIsNone(p.sources.currentData())
        self.assertEqual((p.sha.text(), p.ordinals.text()), ("", ""))
        self.assertFalse(p.axes.isChecked())
        self.assertTrue(all(w.text() == "" for w in p.fields.values()))
        buttons = d.findChild(QDialogButtonBox).buttons()
        self.assertEqual({b.text() for b in buttons}, {"关闭", "计算只读预览", "上一页", "下一页"})
        self.assertFalse(any(b.isEnabled() for b in (p.preview, p.prev, p.next)))
        return p

    def fill(self, p, ordinals="3， 1, 8", *, digest=None, with_setup=True):
        p.instance.setCurrentIndex(1)
        p.sha.setText(self.source["source_sha256"].upper() if digest is None else digest)
        p.ordinals.setText(ordinals)
        if with_setup:
            spec, setup = self.spec, self.setup
            values = {
                "StockId": setup["stock"]["stock_id"], "ToolId": setup["tool"]["tool_id"],
                "FrameId": setup["frame"]["frame_id"], "Thickness": setup["stock"]["thickness_mm"],
                "Diameter": spec["tool_diameter_mm"], "Depth": spec["depth_mm"],
                "Stepdown": spec["max_stepdown_mm"], "SafeZ": spec["safety_z_mm"],
            }
            values.update(zip(("Left", "Bottom", "Right", "Top"), spec["stock_bounds_mm"], strict=True))
            values.update(zip(("OriginX", "OriginY"), spec["work_origin_mm"], strict=True))
            for key, value in values.items():
                p.fields[key].setText(str(value))
            p.sources.setCurrentIndex(p.sources.findData("operator_confirmed"))
            p.axes.click()
            self.assertTrue(p.preview.isEnabled(), p.status.text())
        return p

    def empty(self, p):
        self.assertEqual(p.evidence.toPlainText(), "")
        self.assertEqual(p.actions.toPlainText(), "")
        self.assertFalse(p.prev.isEnabled())
        self.assertFalse(p.next.isEnabled())
        self.assertEqual((self.window.canvas._preview, self.window.canvas._preview_references), ((), ()))

    def snapshot(self):
        c, d = self.c, self.c.document
        return (d, c.guard(), d.drawing, tuple(map(id, d._history)), d._index, d.selection, d.selection_epoch,
                c._edit_transaction_ticket, c._edit_transaction_generation,
                {p.name: p.read_bytes() for p in self.root.iterdir()})

    def mcp_answers(self, *args):
        def dispatch(workspace, name, kw):
            payload = json.dumps({"tool": name, "arguments": kw}).encode("utf-8")
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), payload)

        async def run():
            server = make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                return [(await server.call_tool(TOOL, opt)).structured_content for opt in args]

        return asyncio.run(run())

    def test_actual_menu_paginates_in_user_order_and_signed_arcs_match_registered_mcp(self):
        for origin in ([11.25, -9.5], FAR):
            with self.subTest(origin=origin):
                self.load(origin)
                self.assign()
                c = self.c
                c.select_entities([self.ids[2], self.ids[4], self.ids[7]])
                ticket = c.preview_edit_transaction(
                    [{"operation": "move_entities", "entity_ids": [self.ids[6]], "delta_mm": [.25, 0]}], **c.guard())
                self.assertEqual(self.originals[1]["geometry_sha256"], self.originals[2]["geometry_sha256"])
                before = self.snapshot()
                calls, actual = [], c.preview_r12_trace_toolpath

                def observe(**kw):
                    result = actual(**kw)
                    calls.append((kw, result))
                    return result

                with patch.object(c, TOOL, side_effect=observe):
                    p = self.fill(self.form())
                    self.empty(p)
                    self.assertFalse(calls)
                    p.preview.click()
                    self.assertTrue(p.next.isEnabled(), p.status.text())
                    self.assertFalse(p.prev.isEnabled())
                    displays = [p.actions.toPlainText()]
                    evidence = p.evidence.toPlainText()
                    old = displays[0]
                    while p.next.isEnabled():
                        p.next.click()
                        self.assertEqual(p.evidence.toPlainText(), evidence)
                        displays.append(p.actions.toPlainText())
                    self.assertTrue(p.prev.isEnabled(), p.status.text())
                    initial_calls = calls[:]
                    for _ in range(len(displays) - 1):
                        p.prev.click()
                    self.assertEqual(p.actions.toPlainText(), old)
                    self.assertFalse(p.prev.isEnabled())
                self.assertEqual(self.snapshot(), before)
                self.assertTrue(c._edit_transaction_preview_is_current(
                    ticket["preview_id"], ticket["plan_hash"], ticket["document_id"], ticket["revision"],
                    ticket["selection_epoch"]))
                self.assertIn(f"图纸原点 {origin} mm", evidence)
                self.assertIn(self.source["source_sha256"], evidence)
                listed = [line for line in evidence.splitlines() if line.startswith("原 #")]
                self.assertEqual([line.split()[1] for line in listed], ["#3", "#1", "#8"])
                self.assertEqual([line.split()[-1] for line in listed], [self.ids[n] for n in INTENDED])
                self.assertNotIn(self.ids[2], evidence)  # Exact overlap is not a match.
                self.assertNotIn(self.ids[7], evidence)  # Other along-line entry is not auto-added.
                replies = self.mcp_answers(*(args for args, _ in calls))
                self.assertEqual([answer["result"] for answer in replies], [page for _, page in calls])
                for (args, page), report in zip(initial_calls, displays, strict=True):
                    self.assertEqual(args, self.request(offset=page["offset"], limit=_PAGE,
                                                       model_hash=None if not page["offset"] else page["model_hash"]))
                    self.assertIn(page["model_hash"], report)
                    sections = [x for x in report.split("\n\n") if " · " in x and x.startswith("动作 ")
                                and not x.startswith("动作 索引")]
                    self.assertEqual(len(sections), len(page["steps"]))
                    for text, row in zip(sections, page["steps"], strict=True):
                        self.assertTrue(text.startswith(f"动作 {row['index']} · "))
                        self.assertIn(f"{tuple(row['start_mm'])} → {tuple(row['end_mm'])}", text)
                        if row["motion"] == "cut":
                            n = next(n for n in INTENDED if self.ids[n] == row["entity_id"])
                            self.assertIn(f"原 #{n}", text)
                            self.assertNotIn("非切削", text)
                        else:
                            self.assertNotIn("原 #", text)
                            self.assertIn("非切削" if row["motion"] == "connect" else "单列", text)
                txt = "\n".join(displays)
                for sign, direction in (("+90.0", "逆时针"), ("-180.0", "顺时针")):
                    self.assertIn(f"真圆弧 {sign}°（{direction}）", txt)
                self.assertIn("圆心 (16.0, 12.0, -0.75) mm", txt)
                self.assertIn("虚拟安全面空移（非切削）", txt)
                self.assertIn("垂直进刀（单列）", txt)
                self.assertIn("垂直退刀（单列）", txt)
                self.assertEqual(self.snapshot(), before)
                self.assertIsNone(self.window._cam_dock)
                self.assertEqual(self.window.canvas._preview, ())
                p.dialog.reject()
                c.undo(**c.guard())  # Return to a clean imported drawing before changing origins.

    def test_unknown_and_missing_setup_cannot_run_even_with_emitted_clicks(self):
        with patch.object(self.c, TOOL, side_effect=AssertionError("no explicit usable input")):
            p = self.form()
            self.assertEqual(p.instance.count(), 1)
            self.assertIn("原序号未知", p.status.text())
            p.preview.clicked.emit()
            self.empty(p)
            write_panel(self.path, FAR)
            self.c.import_dxf(self.path, source_unit="mm", **self.c.guard())  # ordinary import
            q = self.form()
            self.assertEqual(q.instance.count(), 1)
            self.assertIn("原序号未知", q.status.text())
            self.empty(q)
            self.load()
            self.assign()
            before = self.snapshot()
            q = self.fill(self.form(), with_setup=False)
            self.assertEqual(q.instance.count(), 2)
            self.assertFalse(q.preview.isEnabled())
            q.preview.clicked.emit()
            self.empty(q)
            for key in q.fields:
                self.assertEqual(q.fields[key].text(), "")
            self.assertEqual(self.snapshot(), before)

    def test_wrong_sha_wrong_roles_closed_shape_and_bad_input_discard_previous_result(self):
        self.load()
        self.assign()
        p = self.fill(self.form())
        before = self.snapshot()
        p.preview.click()
        self.assertTrue(p.actions.toPlainText(), p.status.text())
        for order, reason in [("3, 2", "#2 ROLE_NOT_ON_LINE (ignore)"),
                              ("3, 4", "#4 ROLE_NOT_ON_LINE (region)"),
                              ("3, 5", "#5 ROLE_NOT_ON_LINE (outline)"),
                              ("3, 6", "#6 ROLE_NOT_ON_LINE (unassigned)"),
                              ("3, 9", "UNSUPPORTED_R12_TRACE_GEOMETRY")]:
            with self.subTest(order=order):
                p.ordinals.setText(order)
                self.empty(p)
                p.preview.click()
                self.empty(p)
                self.assertIn(reason, p.status.text())
        p.ordinals.setText("3, 1")
        p.sha.setText("0" * 64)
        p.preview.click()
        self.empty(p)
        self.assertIn("R12_SOURCE_MISMATCH", p.status.text())

        p.sha.setText(self.source["source_sha256"] + "x" * 10)
        self.assertEqual(len(p.sha.text()), 65)
        with patch.object(self.c, TOOL, side_effect=AssertionError("invalid field reached core")):
            p.preview.click()
            self.assertIn("完整 64", p.status.text())
            p.sha.setText(self.source["source_sha256"])
            for choices in ("1,1", "3-4", ",".join(map(str, range(1, 14)))):
                p.ordinals.setText(choices)
                p.preview.click()
                self.assertIn("INVALID_ARGUMENT", p.status.text())
            p.ordinals.setText("3,1")
            p.fields["OriginX"].setText("NaN")
            p.preview.click()
            self.assertIn("有限、可表示", p.status.text())
            p.fields["OriginX"].clear()
            self.assertFalse(p.preview.isEnabled())
            p.preview.clicked.emit()
            self.empty(p)
        self.assertEqual(self.snapshot(), before)

    def test_stale_page_is_cleared_on_edit_undo_or_selection_not_rebound(self):
        self.load()
        self.assign()

        def show():
            p = self.fill(self.form())
            p.preview.click()
            self.assertTrue(p.next.isEnabled(), p.status.text())
            return p

        p = show()
        self.c.select_entities([self.ids[7]])
        self.empty(p)
        self.assertFalse(p.preview.isEnabled())
        self.assertIn("已变化", p.status.text())
        self.c.select_entities([])
        self.assertFalse(p.preview.isEnabled())
        q = show()
        self.c.move_entities([self.ids[1]], [.25, 0], **self.c.guard())
        self.empty(q)
        self.assertFalse(q.preview.isEnabled())
        with patch.object(self.c, TOOL, side_effect=AssertionError("stale form reached core")):
            q.preview.clicked.emit()
            q.next.clicked.emit()
            self.c.undo(**self.c.guard())
            q.preview.clicked.emit()
            self.empty(q)
        show()

    def test_late_page_after_input_aba_is_not_displayed_and_previous_hash_is_not_reused(self):
        self.load()
        self.assign()
        p = self.fill(self.form())
        p.preview.click()
        self.assertTrue(p.next.isEnabled(), p.status.text())
        actual = self.c.preview_r12_trace_toolpath
        old = p.fields["SafeZ"].text()

        def late(**kw):
            r = actual(**kw)
            p.fields["SafeZ"].setText("3.5")
            p.fields["SafeZ"].setText(old)
            return r

        before = self.snapshot()
        with patch.object(self.c, TOOL, side_effect=late):
            p.next.click()
        self.empty(p)
        self.assertTrue(p.preview.isEnabled())
        self.assertEqual(before, self.snapshot())
        with patch.object(self.c, TOOL, wraps=actual) as fresh:
            p.preview.click()
        self.assertTrue(p.actions.toPlainText(), p.status.text())
        self.assertEqual(fresh.call_args.kwargs["offset"], 0)
        self.assertIsNone(fresh.call_args.kwargs["model_hash"])

    def test_reentrant_input_change_while_turning_discards_request_before_calling(self):
        self.load()
        self.assign()
        p = self.fill(self.form())
        p.preview.click()
        self.assertTrue(p.next.isEnabled(), p.status.text())
        changed = False

        def choose_other_originals():
            nonlocal changed
            if not changed and p.evidence.toPlainText() == "":
                changed = True
                p.ordinals.setText("7, 8")

        p.evidence.textChanged.connect(choose_other_originals)
        with patch.object(self.c, TOOL, side_effect=AssertionError("old input while retiring page")):
            p.next.click()
        self.assertTrue(changed)
        self.empty(p)
        p.preview.click()
        self.assertTrue(p.actions.toPlainText(), p.status.text())
        self.assertIn("原 #7", p.evidence.toPlainText())
        self.assertNotIn("原 #3", p.evidence.toPlainText())

    def test_bad_continuation_wrong_origin_or_model_does_not_show_a_prefix(self):
        self.load()
        self.assign()
        p = self.fill(self.form())
        actual = self.c.preview_r12_trace_toolpath
        for mutation in ("digest", "member", "frame", "offset", "invalid"):
            with self.subTest(mutation=mutation):
                p.preview.click()
                self.assertTrue(p.next.isEnabled(), p.status.text())

                def mismatch(**kw):
                    reply = deepcopy(actual(**kw))
                    if mutation == "digest":
                        reply["model_hash"] = "0" * 64
                    elif mutation == "member":
                        reply["r12_source"]["members"][0]["ordinal"] = 7
                    elif mutation == "frame":
                        reply["frame"]["origin_drawing_xy_mm"] = [0, 0]
                    elif mutation == "offset":
                        reply["offset"] = 0
                    else:
                        raise WorkbenchError("PREVIEW_MISMATCH", "模拟当前分页核对拒绝")
                    return reply

                before = self.snapshot()
                with patch.object(self.c, TOOL, side_effect=mismatch):
                    p.next.click()
                self.empty(p)
                self.assertIn("PREVIEW_MISMATCH", p.status.text())
                self.assertEqual(self.snapshot(), before)

    def test_hiding_minimizing_and_switching_retire_pages_without_touching_other_tools(self):
        self.load()
        self.assign()
        p = self.fill(self.form())
        before = self.snapshot()
        p.preview.click()
        self.assertTrue(p.next.isEnabled(), p.status.text())
        p.dialog.hide()
        self.app.processEvents()
        self.empty(p)
        p.dialog.show()
        p.preview.click()
        self.assertTrue(p.next.isEnabled(), p.status.text())
        self.window.showMinimized()
        self.app.processEvents()
        self.empty(p)
        self.window.showNormal()
        p.dialog.show()
        self.app.processEvents()
        p.preview.click()
        self.assertTrue(p.next.isEnabled(), p.status.text())
        actual = self.c.preview_r12_trace_toolpath

        def late(**kw):
            r = actual(**kw)
            self.action("文件", LOOKUP_TITLE).trigger()
            return r

        with patch.object(self.c, TOOL, side_effect=late):
            p.next.click()
        q = self.window._operation_form
        self.assertEqual(q.objectName(), "r12SourceLookupDialog")
        self.assertEqual(q.findChild(QPlainTextEdit, "r12SourceLookupReport").toPlainText(), "")
        if isValid(p.dialog):
            self.empty(p)
        self.assertEqual(self.snapshot(), before)

    def test_reopen_without_r12_file_uses_recorded_instance_with_new_current_model(self):
        self.load()
        self.assign()
        p = self.fill(self.form())
        p.preview.click()
        first = p.actions.toPlainText()
        self.assertTrue(first)
        out = self.root / "case.cad.json"
        c = self.c
        c.save_project_as(out, **c.guard())
        self.path.unlink()
        c.open_project(out, **c.guard())
        self.empty(p)
        self.assertFalse(p.preview.isEnabled())
        q = self.fill(self.form())
        before = self.snapshot()
        q.preview.click()
        self.assertTrue(q.next.isEnabled(), q.status.text())
        self.assertNotEqual(q.actions.toPlainText(), first)
        self.assertIn(self.source["source_id"], q.evidence.toPlainText())
        self.assertIn(self.ids[3], q.evidence.toPlainText())
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
