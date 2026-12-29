"""Public support exercises and passive-help checks for local AGY.

No private drawing or actual model account. These tests do not substitute
for native setup, real external Codex, or independent new-user acceptance.
"""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QDialog, QListWidget, QPlainTextEdit
from PySide6.QtCore import Qt

from engraving import storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Circle, Polyline
from engraving.help_topics import TOPICS

import test_a1_feedback as a117


ROOT = Path(__file__).resolve().parents[1]
# Independent reference values used by the user instructions, not inferred
# by the reader from the DXF itself.
CASES = (
    ("a", "panel", "holes", ((0,0),(64,0),(64,38),(0,38)),
     (((14,11),3), ((45,26),4)), (0,0,64,38)),
    ("b", "variant-frame", "variant-holes", ((-12,3),(42,3),(47,21),(18,36),(-8,30)),
     (((3,11),2.5), ((24,12),3), ((30,25),2)), (-12,3,47,36)),
)


class PublicPracticeTests(unittest.TestCase):
    def _case(self, scene):
        label, frame, hole_layer, vertices, holes, bbox = scene
        source = ROOT / "examples" / f"a513-practice-{label}.dxf"
        raw = source.read_bytes()
        self.assertTrue(raw.startswith(b"0\nSECTION\n2\nHEADER\n"))
        self.assertIn(b"AC1009", raw)
        self.assertNotIn(b"$INSUNITS", raw)
        self.assertTrue(raw.endswith(b"0\nEOF\n"))
        return source, frame, hole_layer, vertices, holes, bbox

    def _assert_geometry(self, drawing, frame, hole_layer, vertices, holes):
        self.assertEqual(len(drawing.entities), 1 + len(holes))
        self.assertEqual(set(e.layer for e in drawing.entities), {frame, hole_layer})
        frame_items = [e.geometry for e in drawing.entities if e.layer == frame]
        self.assertEqual(len(frame_items), 1)
        outline = frame_items[0]
        self.assertIsInstance(outline, Polyline)
        self.assertTrue(outline.closed)
        self.assertEqual(tuple(v.xy for v in outline.vertices), vertices)
        self.assertTrue(all(v.bulge == 0 for v in outline.vertices))
        circles = [e.geometry for e in drawing.entities if e.layer == hole_layer]
        self.assertTrue(all(isinstance(c, Circle) for c in circles))
        self.assertEqual(tuple((c.center, c.radius) for c in circles), holes)

    def test_public_r12_files_have_explicit_mm_and_independent_expected_geometry(self):
        for scene in CASES:
            with self.subTest(scene=scene[0]):
                source, frame, hole_layer, vertices, holes, _ = self._case(scene)
                before = sha256(source.read_bytes()).hexdigest()
                # Native R12 files have no units: do not silently choose mm.
                with self.assertRaises(WorkbenchError) as ctx:
                    storage.read_dxf(source)
                self.assertEqual(ctx.exception.code, "UNIT_REQUIRED")
                drawing = storage.read_dxf(source, source_unit="mm", preserve_layer_state=True)
                self._assert_geometry(drawing, frame, hole_layer, vertices, holes)
                self.assertEqual(sha256(source.read_bytes()).hexdigest(), before)

    def test_public_each_file_move_one_circle_undo_redo_and_save_reopen(self):
        for scene in CASES:
            with self.subTest(scene=scene[0]), TemporaryDirectory() as folder:
                source, frame, hole_layer, vertices, holes, bbox = self._case(scene)
                original = source.read_bytes()
                work = Path(folder).resolve()
                copied = work / source.name
                copied.write_bytes(original)
                commands = Commands()
                commands.import_dxf(copied, source_unit="mm", preserve_layer_state=True, **commands.guard())
                self._assert_geometry(commands.document.drawing, frame, hole_layer, vertices, holes)
                ids = {e.id: e for e in commands.document.drawing.entities}
                target, = (e for e in ids.values() if e.layer == hole_layer and
                           isinstance(e.geometry, Circle) and e.geometry.center == holes[0][0])
                bounds = commands.measure_bounds(commands.document.id)["bounds"]
                self.assertEqual((bounds["min_x"], bounds["min_y"], bounds["max_x"], bounds["max_y"]), bbox)
                commands.select_entities([target.id])
                before_history = len(commands.document._history)
                commands.move_entities([target.id], [2,0], **commands.guard())
                expected = ((holes[0][0][0]+2, holes[0][0][1]), holes[0][1])
                self._assert_geometry(commands.document.drawing, frame, hole_layer, vertices,
                                      (expected, *holes[1:]))
                after = {e.id: e for e in commands.document.drawing.entities}
                self.assertEqual(set(ids), set(after))
                self.assertEqual({k:v for k,v in after.items() if k != target.id},
                                 {k:v for k,v in ids.items() if k != target.id})
                self.assertEqual(len(commands.document._history), before_history+1)
                commands.undo(**commands.guard())
                self._assert_geometry(commands.document.drawing, frame, hole_layer, vertices, holes)
                commands.redo(**commands.guard())
                self._assert_geometry(commands.document.drawing, frame, hole_layer, vertices,
                                      (expected, *holes[1:]))
                project = work / "new-public-exercise.cad.json"
                commands.save_project_as(project, **commands.guard())
                old_id = commands.document.id
                commands.open_project(project, **commands.guard())
                self.assertNotEqual(commands.document.id, old_id)
                self._assert_geometry(commands.document.drawing, frame, hole_layer, vertices,
                                      (expected, *holes[1:]))
                self.assertEqual(copied.read_bytes(), original)
                self.assertEqual(source.read_bytes(), original)


class GuideHelpTests(unittest.TestCase):
    setUpClass = classmethod(a117.FeedbackDesktopTests.setUpClass.__func__)
    setUp = a117.FeedbackDesktopTests.setUp
    dispose = a117.FeedbackDesktopTests.dispose
    action = a117.FeedbackDesktopTests.action
    state = a117.FeedbackDesktopTests.state

    def test_new_topics_use_real_readonly_help_and_keep_active_command(self):
        data = self.w.command_catalog()
        self.assertFalse(data["problems"])
        self.assertEqual(data["desktop"]["view.help"]["effect"], "read")
        self.assertFalse(data["desktop"]["view.help"]["mcp"])
        self.action("draw.line.mouse").trigger()
        self.app.processEvents()
        self.assertTrue(self.w.canvas.picking)
        before = self.state()
        viewport = self.w.canvas.viewport().size()
        with patch.object(self.c, "call_local", side_effect=AssertionError("unexpected bridge call")), \
                patch.object(self.c, "create_circle", side_effect=AssertionError("unexpected edit")), \
                patch.object(self.c, "move_entities", side_effect=AssertionError("unexpected edit")), \
                patch.object(self.c, "save_project_as", side_effect=AssertionError("unexpected save")):
            self.action("view.help").trigger()
            self.app.processEvents()
            dialog = self.w.findChild(QDialog, "workbenchHelpDialog")
            topics = dialog.findChild(QListWidget, "helpTopics")
            details = dialog.findChild(QPlainTextEdit, "helpDetails")
            entries = dialog.findChild(QListWidget, "helpEntries")
            self.assertTrue(details.isReadOnly())
            for key in ("quick_start", "practice_a", "practice_b", "support", "builtin_practice"):
                with self.subTest(topic=key):
                    self.assertTrue(set(TOPICS[key].entries) <= set(data["desktop"]))
                    topics.setCurrentRow(list(TOPICS).index(key))
                    self.app.processEvents()
                    self.assertEqual(details.toPlainText(), TOPICS[key].advice)
                    self.assertEqual([entries.item(i).data(Qt.ItemDataRole.UserRole)
                                      for i in range(entries.count())], list(TOPICS[key].entries))
                    self.assertNotIn(str(self.workspace), details.toPlainText())
                    self.assertNotIn(self.c.document.id, details.toPlainText())
                    self.assertEqual(self.state(), before)
            dialog.close()
            self.app.processEvents()
        self.assertEqual(self.w.canvas.viewport().size(), viewport)
        self.assertEqual(self.state(), before)

    def test_scope_and_public_support_keep_confirmation_and_privacy_explicit(self):
        quick, a, b, support = (TOPICS[key].advice for key in
                               ("quick_start", "practice_a", "practice_b", "support"))
        self.assertIn("视图 → 内置助手", quick)
        self.assertIn("半径3、直径6", a)
        self.assertIn("圆心应为 (16,11)", a)
        self.assertIn("远程 true 不能代替本机确认", b)
        self.assertIn("内置助手", b)
        self.assertIn("外发许可不是改图确认", TOPICS["builtin_practice"].advice)
        self.assertIn("不自动恢复预览或外部请求", support)
        self.assertIn("模型 key", support)
        self.assertIn("Win10/7 不在当前包支持范围", support)
        # Documentation describes the actual front door, not an acceptance result.
        guide = (ROOT / "docs/a513-user-guide.md").read_text(encoding="utf-8")
        report = (ROOT / "docs/a513-support.md").read_text(encoding="utf-8")
        for text in (guide, report):
            self.assertIn("A219", text.replace("A-219","A219"))
            self.assertIn("本地", text)
        self.assertIn("a513-assistant-practice.md", guide)
        self.assertIn("新手独立演练与 A220 二维本地交付仍须真实回传", report)
        self.assertIn("release_authorized:false", report)
