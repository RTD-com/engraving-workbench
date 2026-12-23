"""Actual S11 desktop menu and registered MCP agree on synthetic read-only role reviews."""

import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialogButtonBox, QFileDialog, QInputDialog, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
)

from engraving.desktop import WorkbenchWindow
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.r12_role_review_panel import MENU_TITLE
from engraving.r12_source_panel import LOOKUP_TITLE
from test_s10_r12_source_index import write_drawing


class DesktopR12RoleReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = write_drawing(self.root / "external-annotations.dxf", 728219.375)
        self.sha = sha256(self.path.read_bytes()).hexdigest()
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

    def action(self, name):
        menu = next(a.menu() for a in self.window.menuBar().actions() if a.text() == "文件")
        return next(a for a in menu.actions() if a.text() == name)

    def load(self):
        self.c.import_dxf(self.path, source_unit="mm", preserve_layer_state=True,
                          track_r12_source_ordinals=True, **self.c.guard())
        return [e.id for e in self.c.document.drawing.entities]

    def snapshot(self):
        c, d = self.c, self.c.document
        return (d, c.guard(), id(d.drawing), tuple(map(id, d._history)), d._index, d.selection, d.selection_epoch,
                d.drawing.contour_roles, d.drawing.cam_operations, id(getattr(c, "_edit_transaction_ticket", None)),
                getattr(c, "_edit_transaction_generation", None), {p.name: p.read_bytes() for p in self.root.iterdir()})

    def form(self):
        self.action(MENU_TITLE).trigger()
        d = self.window._operation_form
        self.assertEqual(d.objectName(), "r12RoleReviewDialog")
        self.assertTrue(d.isVisible())
        widget_types = dict(instance=QComboBox, sha=QLineEdit, proposals=QPlainTextEdit,
                            query=QPushButton, report=QPlainTextEdit, status=QLabel)
        components = {name: d.findChild(cls, "r12RoleReview" + name.capitalize()) for name, cls in widget_types.items()}
        state = SimpleNamespace(dialog=d, **components)
        self.assertTrue(state.report.isReadOnly())
        self.assertIsNone(state.instance.currentData())
        self.assertEqual((state.sha.text(), state.proposals.toPlainText()), ("", ""))
        self.assertFalse(state.query.isEnabled())
        buttons = d.findChild(QDialogButtonBox).buttons()
        self.assertEqual({button.text() for button in buttons}, {"关闭", "核对提议（只读）"})
        return state

    def fill(self, p, data, digest=None):
        p.instance.setCurrentIndex(1)
        p.sha.setText(self.sha.upper() if digest is None else digest)
        p.proposals.setPlainText(data)
        self.assertTrue(p.query.isEnabled())

    def review_mcp(self, proposals):
        c = self.c
        h = c.inspect_r12_source_index(**c.guard())

        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def run():
            server = make_server(self.root)
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                echo = await server.call_tool("review_r12_contour_roles",
                                              dict(**c.guard(), source_id=h["source_id"],
                                                   source_sha256=self.sha, proposals=proposals))
                return echo.structured_content["result"]

        return asyncio.run(run())

    def test_real_menu_and_registered_mcp_match_mixed_overlap_blockers_and_no_mutations(self):
        c = self.c
        ids = self.load()
        c.set_contour_roles([{"entity_id": ids[0], "role": "region"}, {"entity_id": ids[1], "role": "region"},
                             {"entity_id": ids[2], "role": "ignore"}], **c.guard())
        repair = dict(operation="join", entity_ids=ids[:2])
        plan = c.preview_contour_repair(repair, **c.guard())
        c.confirm_contour_repair(repair, plan["confirmation_token"], **c.guard())
        self.assertEqual(c.document.drawing.entities[2].id, ids[3])  # Current row 3 must not replace original 3.
        for n, layer, flags in ((5, "Frosted", {"frozen": True, "locked": True}),
                                 (6, "Locked", {"locked": True})):
            c.create_layer(layer, **c.guard())
            c.set_entity_style([ids[n - 1]], layer=layer, **c.guard())
            c.update_layer(layer, **flags, **c.guard())
        c.select_entities([ids[3]])
        if hasattr(c, "preview_edit_transaction"):  # S29
            c.preview_edit_transaction([dict(operation="move_entities", entity_ids=[ids[3]], delta_mm=[1., 0.])],
                                       **c.guard())
        before = self.snapshot()
        p = self.form()
        wanted = [(4, "outline"), (3, None), (2, "ignore"), (1, "region"), (5, "on_line"), (6, "region"), (7, None)]
        raw = "\n".join(f"{n} {role or 'null'}" for n, role in wanted)
        self.fill(p, raw)
        with (patch.object(c, "set_contour_roles", side_effect=AssertionError("must not apply")),
              patch.object(c, "preview_edit_transaction", create=True, side_effect=AssertionError("must not open a ticket")),
              patch.object(c, "cam_preview", side_effect=AssertionError("must not generate paths")),
              patch.object(c, "save_current_project", side_effect=AssertionError("must not save")),
              patch.object(c, "select_entities", side_effect=AssertionError("must not select")),
              patch.object(c, "review_r12_contour_roles", wraps=c.review_r12_contour_roles) as calls):
            p.query.click()
        expected_proposals = [{"ordinal": n, "role": role} for n, role in wanted]
        calls.assert_called_once_with(**c.guard(), source_id=p.instance.currentData(), source_sha256=self.sha,
                                      proposals=expected_proposals)
        parity = self.review_mcp(expected_proposals)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(parity["status"], "blocked")
        self.assertFalse(parity["all_reviewable"])
        self.assertFalse(parity["can_apply"])
        self.assertIn("本批 7 条 · 2 条可复核 · 5 条待处理", p.status.text())
        self.assertIn("整批尚不可复核", p.status.text())
        blocks = p.report.toPlainText().strip().split("\n\n")
        self.assertEqual(len(blocks), 7)
        translations = {"unchanged": "几何未变", "modified": "几何已改", "missing": "原对象已移除"}
        for block, row in zip(blocks, parity["rows"], strict=True):
            self.assertTrue(block.startswith(f"#{row['ordinal']} "))
            self.assertIn(translations[row["geometry_status"]], block)
            self.assertIn(f"原对象 ID：{row['original_id']}；当前 ID：{row['current_id'] or '无'}", block)
            self.assertIn("可复核" if row["reviewable"] else "待处理", block)
        self.assertIn("当前角色：忽略（ignore）；提议：清除（null）", blocks[1])
        self.assertIn("已有角色冲突", blocks[1])
        self.assertIn("当前角色：未知（原对象已移除）", blocks[2])
        self.assertIn("图层隐藏或冻结、图层已锁定", blocks[4])
        self.assertIn("图层已锁定", blocks[5])
        self.assertNotIn("图层隐藏", blocks[5])
        self.assertIn("当前角色：未指定；提议：清除（null）", blocks[6])

    def test_no_default_or_silent_role_and_literal_digest_is_required(self):
        self.load()
        before = self.snapshot()
        p = self.form()
        self.assertFalse(p.sha.isEnabled())
        self.assertFalse(p.proposals.isEnabled())
        p.instance.setCurrentIndex(1)
        p.proposals.setPlainText("3 outline")
        self.assertFalse(p.query.isEnabled())
        p.sha.setText(self.sha)
        p.query.click()
        self.assertIn("本批 1 条 · 1 条可复核 · 0 条待处理", p.status.text())
        self.assertIn("当前角色：未指定", p.report.toPlainText())

        good = self.sha
        different = sha256(b"comment, even if geometry is the same").hexdigest()
        for digest, code in ((different, "R12_SOURCE_MISMATCH"), (good + "0", "INVALID_ARGUMENT"),
                             (good + " ", "INVALID_ARGUMENT"), (good[:63], "INVALID_ARGUMENT"),
                             ("G" * 64, "INVALID_ARGUMENT")):
            with self.subTest(digest=digest):
                p.sha.setText(digest)
                self.assertEqual(p.report.toPlainText(), "")
                p.query.click()
                self.assertIn(code, p.status.text())
                self.assertEqual(p.report.toPlainText(), "")

        p.sha.setText(good)
        p.query.click()
        self.assertIn("#3", p.report.toPlainText())
        for bad in ("3", "3 clear", "3 unassigned", "3 ignore other", "#3 ignore", "3,outline", "0 null",
                    "1-3 ignore", "1 ignore\n\n2 outline", "3 ignore\n3 outline",
                    "\n".join(f"{i} ignore" for i in range(1, 14)), "20 ignore"):
            with self.subTest(bad=bad):
                p.proposals.setPlainText(bad)
                self.assertEqual(p.report.toPlainText(), "")
                p.query.click()
                self.assertIn("INVALID_ARGUMENT", p.status.text())
                self.assertEqual(p.report.toPlainText(), "")
        self.assertEqual(self.snapshot(), before)

    def test_twelve_complete_rows_in_request_order_but_no_partial_thirteenth(self):
        dxf = ezdxf.new("R12")
        for n in range(21):
            dxf.modelspace().add_line((n * 5, 1), (n * 5 + 2, 3))
        dxf.saveas(self.path)
        self.sha = sha256(self.path.read_bytes()).hexdigest()
        ids = self.load()
        p = self.form()
        order = list(range(18, 6, -1))
        self.fill(p, "\n".join(f"{i} null" for i in order))
        p.query.click()
        self.assertIn("本批 12 条 · 12 条可复核 · 0 条待处理", p.status.text())
        seen = [int(line.split()[0][1:]) for line in p.report.toPlainText().splitlines() if line.startswith("#")]
        self.assertEqual(seen, order)
        for i in order:
            self.assertIn(ids[i - 1], p.report.toPlainText())
        p.proposals.appendPlainText("6 outline")
        self.assertEqual(p.report.toPlainText(), "")
        p.query.click()
        self.assertIn("INVALID_ARGUMENT", p.status.text())
        self.assertEqual(p.report.toPlainText(), "")

    def test_legacy_ordinary_import_stays_unknown_and_plain_s10_stays_separate(self):
        with (patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "DXF")),
              patch.object(QInputDialog, "getItem", return_value=("毫米 (mm)", True)) as units):
            self.action("导入 DXF").trigger()
        units.assert_called_once()
        baseline = self.snapshot()
        p = self.form()
        self.assertIn("来源未知", p.status.text())
        self.assertEqual(p.instance.count(), 1)
        self.assertFalse(any(widget.isEnabled() for widget in (p.instance, p.proposals, p.sha, p.query)))
        self.assertEqual(p.report.toPlainText(), "")
        self.assertEqual(self.snapshot(), baseline)

        ids = self.load()
        self.action(LOOKUP_TITLE).trigger()
        plain = self.window._operation_form
        self.assertEqual(plain.objectName(), "r12SourceLookupDialog")
        plain.findChild(QComboBox, "r12SourceLookupInstance").setCurrentIndex(1)
        plain.findChild(QLineEdit, "r12SourceLookupSha").setText(self.sha)
        plain.findChild(QLineEdit, "r12SourceLookupOrdinals").setText("4,3")
        with patch.object(self.c, "review_r12_contour_roles", side_effect=AssertionError("the plain tool is S10")):
            plain.findChild(QPushButton, "r12SourceLookupQuery").click()
        report = plain.findChild(QPlainTextEdit, "r12SourceLookupReport").toPlainText()
        self.assertIn(ids[3], report)
        self.assertIn(ids[2], report)
        self.assertNotIn("提议", report)

    def test_field_aba_and_hide_retire_old_results_and_reenable_only_fresh_read(self):
        c = self.c
        self.load()
        p = self.form()
        self.fill(p, "3 outline")
        p.query.click()
        self.assertIn("#3", p.report.toPlainText())
        p.instance.setCurrentIndex(0)
        self.assertEqual(p.report.toPlainText(), "")
        self.assertFalse(p.query.isEnabled())
        p.instance.setCurrentIndex(1)
        self.assertTrue(p.query.isEnabled())

        actual = c.review_r12_contour_roles

        def late(**arguments):
            data = actual(**arguments)
            p.proposals.setPlainText("7 ignore")
            p.proposals.setPlainText("3 outline")  # ABA must still retire the in-flight result.
            return data

        with patch.object(c, "review_r12_contour_roles", side_effect=late):
            p.query.click()
        self.assertEqual(p.report.toPlainText(), "")
        self.assertNotIn("本批", p.status.text())
        p.query.click()
        self.assertIn("#3", p.report.toPlainText())
        p.dialog.hide()
        self.assertEqual(p.report.toPlainText(), "")
        p.dialog.show()
        self.assertTrue(p.query.isEnabled())
        self.assertEqual(p.report.toPlainText(), "")
        p.query.click()
        self.assertIn("#3", p.report.toPlainText())

    def test_selection_document_and_switch_revoke_old_or_late_results(self):
        c = self.c
        ids = self.load()
        p = self.form()
        self.fill(p, "3 ignore")
        p.query.click()
        self.assertIn("#3", p.report.toPlainText())
        before = c.guard()
        c.select_entities([ids[2]])
        c.select_entities([])
        self.assertEqual(c.guard(), before)
        self.assertEqual(p.report.toPlainText(), "")
        self.assertFalse(p.query.isEnabled())
        self.assertIn("选区已变化", p.status.text())

        old = self.form()
        self.fill(old, "3 ignore")
        old.query.click()
        instance_1 = old.instance.currentData()
        self.load()  # Same bytes but a fresh import/document instance.
        self.assertEqual(old.report.toPlainText(), "")
        self.assertFalse(old.query.isEnabled())
        p = self.form()
        self.fill(p, "3 ignore")
        self.assertNotEqual(instance_1, p.instance.currentData())
        actual = c.review_r12_contour_roles

        def switch(**arguments):
            outcome = actual(**arguments)
            self.action(LOOKUP_TITLE).trigger()
            return outcome

        with patch.object(c, "review_r12_contour_roles", side_effect=switch):
            p.query.click()
        self.assertEqual(self.window._operation_form.objectName(), "r12SourceLookupDialog")
        self.assertTrue(p.dialog.isHidden())
        self.assertEqual(p.report.toPlainText(), "")

    def test_wrong_response_binding_does_not_display_rows_as_current(self):
        c = self.c
        self.load()
        p = self.form()
        self.fill(p, "3 ignore")
        actual = c.review_r12_contour_roles

        def swap_proposal(**arguments):
            response = actual(**arguments)
            response["rows"][0]["proposed_role"] = "outline"
            return response

        with patch.object(c, "review_r12_contour_roles", side_effect=swap_proposal):
            p.query.click()
        self.assertEqual(p.report.toPlainText(), "")
        self.assertIn("PREVIEW_MISMATCH", p.status.text())


if __name__ == "__main__":
    unittest.main()
