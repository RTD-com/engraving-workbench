"""Independent open cubic geometry and strict import regressions, entirely synthetic."""

import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtGui import QPainterPath
from PySide6.QtWidgets import QApplication, QFileDialog

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import BezierPath, bounds_of
from engraving.jdp import inspect_jdp_curve_record, preflight_jdp, read_jdp
from engraving.storage import read_project
from test_jdp_preflight import drawing, line_record


# Two spans, one shared anchor. Analytic extrema at t = 1/2 are 6 and -7.5.
POINTS = ((-9, -3), (-5, 9), (-1, 9), (3, -3), (7, -9), (11, -9), (15, -3))


def payload(points=POINTS, *, flags=(0, 2, 2, 2, 2, 2, 0)):
    return pack("<HH", 3, len(points)) + b"".join(
        pack("<ffH", x, y, flag) for (x, y), flag in zip(points, flags, strict=True))


def write_drawing(path, records, *, closed=False, legacy=False):
    body = pack("<II", int(closed), len(records)) + b"".join(records)
    objects = [(1, body)]
    if legacy:
        objects.append((1, line_record(40)))
    raw, offsets = drawing([("Design", objects)])
    path.write_bytes(raw)
    return raw, offsets


class OpenBezierTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "new-curve.jdp"

    def test_open_cubics_keep_exact_anchors_controls_order_and_extrema(self):
        cases = ((POINTS, (0, 2, 2, 2, 2, 2, 0)),
                 (POINTS[::-1], (1, 0, 0, 2, 0, 0, 0)))
        for points, flags in cases:
            with self.subTest(flags=flags):
                source, _ = write_drawing(self.path, [payload(points, flags=flags)], legacy=True)
                self.assertTrue(preflight_jdp(self.path)["importable"])
                report = inspect_jdp_curve_record(self.path, "Design", 0)
                self.assertTrue(report["importable"])
                self.assertEqual(report["curve_semantics"], "cubic_bezier")
                self.assertFalse(report["closed"])
                row, = report["segments"]
                spans = (points[:4], points[3:])
                self.assertEqual(row["cubic_spans_mm"], [[list(p) for p in span] for span in spans])
                self.assertEqual([p["flag_raw"] for p in row["points"]], list(flags))
                curve, line = read_jdp(self.path).entities
                self.assertIsInstance(curve.geometry, BezierPath)
                self.assertEqual(tuple(curve.geometry.spans()), spans)
                self.assertEqual(line.geometry.vertices[0].xy, (40, 0))
                bounds = bounds_of(curve.geometry)
                self.assertEqual((bounds.min_x, bounds.max_x, bounds.min_y, bounds.max_y), (-9, 15, -7.5, 6))
                self.assertEqual(self.path.read_bytes(), source)

    def test_one_span_and_one_moved_control_do_not_change_anchors_or_open_state(self):
        first = ((101, -17), (109, -9), (123, -33), (133, -17))
        second = (first[0], (109, -1), *first[2:])
        paths = []
        for points, flags in ((first, (0, 2, 2, 0)), (second, (1, 0, 0, 0))):
            write_drawing(self.path, [payload(points, flags=flags)])
            curve, = read_jdp(self.path).entities
            paths.append(curve.as_dict())
            self.assertFalse(curve.as_dict()["closed"])
        self.assertEqual(paths[0]["points"][0], paths[1]["points"][0])
        self.assertEqual(paths[0]["points"][2:], paths[1]["points"][2:])
        self.assertNotEqual(paths[0]["points"][1], paths[1]["points"][1])

    def test_mixed_and_closed_read_only_and_bad_flags_are_not_guessed(self):
        # Same tag and number of points are insufficient to establish a layout.
        invalid = (
            ([payload(flags=(0, 2, 2, 0, 2, 2, 0))], False, 12 + 30),
            ([payload(flags=(1, 0, 0, 2, 2, 0, 0))], False, 12 + 40),
            ([payload(POINTS[:-1], flags=(0, 2, 2, 2, 2, 0))], False, 2),
            ([payload(POINTS[:3] + (POINTS[0],) + POINTS[4:])], False, 4 + 30),
            ([payload()], True, 0),
            ([line_record()[8:], payload()], False, 24),
        )
        for records, closed, rel in invalid:
            with self.subTest(closed=closed, rel=rel):
                original, (parent,) = write_drawing(self.path, records, closed=closed)
                report = inspect_jdp_curve_record(self.path, "Design", 0)
                self.assertFalse(report["importable"])
                diagnostics = preflight_jdp(self.path)
                self.assertFalse(diagnostics["importable"])
                issue, = diagnostics["issues"]
                self.assertEqual((issue["offset"], issue["segment_type"]), (parent + 44 + rel, 3))
                with self.assertRaisesRegex(WorkbenchError, f"0x{parent + 44 + rel:X}"):
                    read_jdp(self.path)
                self.assertEqual(self.path.read_bytes(), original)
                if len(records) == 2:
                    self.assertEqual([s["segment_type"] for s in report["segments"]], [1, 3])
                    self.assertEqual(len(report["segments"][1]["cubic_spans_mm"]), 2)

    def test_native_file_roundtrip_revision_guard_undo_and_true_point_transforms(self):
        raw, _ = write_drawing(self.path, [payload()])
        commands = Commands()
        commands.call_local("import_jdp", {"path": self.path.name, **commands.guard()}, self.root)
        curve, = commands.document.drawing.entities
        old_guard = commands.guard()
        commands.move_entities([curve.id], [10, -5], **old_guard)
        moved = commands.get_entity(commands.document.id, curve.id)
        self.assertEqual(moved["points"], [[x + 10, y - 5] for x, y in POINTS])
        with self.assertRaises(WorkbenchError):
            commands.move_entities([curve.id], [10, -5], **old_guard)
        commands.undo(**commands.guard())
        self.assertEqual(commands.document.drawing.entities, (curve,))
        native = self.root / "exact.cad.json"
        commands.save_project_as(native, **commands.guard())
        data = json.loads(native.read_bytes())
        self.assertEqual(data["schema_version"], 5)
        self.assertEqual(data["entities"][0]["type"], "BEZIERPATH")
        reopened = Commands()
        reopened.open_project(native, **reopened.guard())
        self.assertEqual(reopened.document.drawing.entities, (curve,))
        self.assertEqual(commands.document.drawing.sources, reopened.document.drawing.sources)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(set(self.root.iterdir()), {self.path, native})

    def test_strict_import_never_replaces_a_project_changed_while_the_source_is_read(self):
        raw, _ = write_drawing(self.path, [payload()], legacy=True)
        for undo in (False, True):
            with self.subTest(undo=undo):
                commands = Commands()
                key = commands.create_line((1., 2.), (4., 8.), **commands.guard())["entity_id"]
                native = self.root / f"prior-{undo}.cad.json"
                commands.save_project_as(native, **commands.guard())
                saved = native.read_bytes()
                commands.select_entities([key])
                initial_guard = commands.guard()
                initial_drawing = commands.document.drawing
                refreshes = []
                after_edit = []
                commands.on_change = lambda: refreshes.append(commands.guard())

                def captured_state():
                    doc = commands.document
                    return (doc, doc.drawing, commands.get_document(), doc.selection, doc.selection_epoch,
                            tuple(doc._history), doc._index)

                def read_then_edit(path, source_unit=None):
                    drawing = read_jdp(path, source_unit)
                    commands.move_entities([key], [2., -3.], **commands.guard())
                    if undo:
                        commands.undo(**commands.guard())
                        self.assertIs(commands.document.drawing, initial_drawing)
                        self.assertTrue(commands.document.can_redo)
                        self.assertFalse(commands.document.dirty)
                    else:
                        self.assertTrue(commands.document.dirty)
                    self.assertEqual(commands.document.selection, (key,))
                    after_edit.append(captured_state())
                    return drawing

                with (patch("engraving.jdp.read_jdp", side_effect=read_then_edit) as decode,
                      self.assertRaises(WorkbenchError) as error):
                    commands.call_local("import_jdp", {"path": self.path.name, **initial_guard}, self.root)
                self.assertEqual(error.exception.code, "STALE_DOCUMENT")
                decode.assert_called_once_with(self.path.resolve(), None)
                self.assertEqual(captured_state(), after_edit[0])
                self.assertEqual(len(refreshes), 2 if undo else 1)
                self.assertEqual(refreshes[-1], commands.guard())
                self.assertEqual(native.read_bytes(), saved)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_fresh_strict_import_publishes_only_one_complete_open_curve_drawing(self):
        points = POINTS[::-1]
        raw, _ = write_drawing(self.path, [payload(points, flags=(1, 0, 0, 2, 0, 0, 0))], legacy=True)
        commands = Commands()
        old = commands.document
        refreshes = []
        commands.on_change = lambda: refreshes.append(commands.get_document())
        result = commands.call_local("import_jdp", {"path": self.path.name, **commands.guard()}, self.root)
        self.assertIsNot(commands.document, old)
        self.assertEqual(refreshes, [result])
        self.assertEqual(result["entity_counts"], {"BEZIERPATH": 1, "POLYLINE": 1})
        curve, line = commands.document.drawing.entities
        self.assertEqual(curve.geometry.points, points)
        self.assertEqual(commands.document.drawing.sources[0].entity_ids, (curve.id, line.id))
        self.assertEqual(commands.document.selection, ())
        self.assertFalse(commands.document.can_undo or commands.document.dirty)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(set(self.root.iterdir()), {self.path})

    def test_native_rejects_version_downgrade_and_unknown_geometry_fields(self):
        write_drawing(self.path, [payload()])
        commands = Commands()
        commands.import_jdp(self.path, **commands.guard())
        native = self.root / "exact.cad.json"
        commands.save_project_as(native, **commands.guard())
        original = json.loads(native.read_bytes())
        bad = self.root / "bad.cad.json"
        for change in (lambda d: d.update(schema_version=4),
                       lambda d: d["entities"][0].update(closed=True),
                       lambda d: d["entities"][0].update(points=[[0, 0]] * 4),
                       lambda d: d["entities"][0].update(unexpected="opaque"),
                       lambda d: d["entities"][0].update(points=[[0, 0], [1, float("inf")], [2, 3], [4, 5]])):
            data = json.loads(json.dumps(original))
            change(data)
            bad.write_text(json.dumps(data), encoding="utf8")
            with self.assertRaises(WorkbenchError):
                read_project(bad)

    def test_bezier_is_never_used_as_a_line_or_silently_dropped_on_export(self):
        write_drawing(self.path, [payload()], legacy=True)
        commands = Commands()
        commands.import_jdp(self.path, **commands.guard())
        curve, ordinary = commands.document.drawing.entities
        bounds = commands.measure_bounds(commands.document.id, [curve.id])["bounds"]
        self.assertEqual(bounds["height"], 13.5)
        self.assertEqual(commands.snap_point(commands.document.id, [3, -3], .05)["hit"]["entity_id"], curve.id)
        self.assertIsNone(commands.snap_point(commands.document.id, [-5, 9], .05, ["intersection"])["hit"])
        self.assertIsNone(commands.snap_point(commands.document.id, [-5, 9], .05)["hit"])
        out = self.root / "bad.dxf"
        before = commands.get_document()
        for operation in (
            lambda: commands.export_dxf(out, **commands.guard()),
            lambda: commands.cam_inspect([ordinary.id, curve.id], mode="on_line", **commands.guard()),
            lambda: commands.cam_preview([ordinary.id, curve.id], dict(mode="on_line", tool_diameter_mm=1,
                depth_mm=1, max_stepdown_mm=1, safety_z_mm=2, stock_bounds_mm=[-100, -100, 100, 100]),
                **commands.guard()),
            lambda: commands.measure_geometry(commands.document.id, [ordinary.id, curve.id]),
            lambda: commands.inspect_contours(commands.document.id, [ordinary.id, curve.id]),
        ):
            with self.assertRaisesRegex(WorkbenchError, "Bézier") as error:
                operation()
            self.assertEqual(error.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertFalse(out.exists())
        self.assertEqual(commands.get_document(), before)

    def test_qt_import_displays_native_cubic_commands_not_polygon_chords(self):
        write_drawing(self.path, [payload()])
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "JDP")):
            action = next(a for a in window.actions() if "导入 JDP 5.21" in a.text())
            action.trigger()
        curve, = window.commands.document.drawing.entities
        p = window.canvas.items_by_id[curve.id].path()
        self.assertEqual(p.elementCount(), 7)
        self.assertEqual([p.elementAt(i).type for i in (1, 4)],
                         [QPainterPath.ElementType.CurveToElement] * 2)
        self.assertEqual([(p.elementAt(i).x, p.elementAt(i).y) for i in range(p.elementCount())],
                         [(x, -y) for x, y in POINTS])
        self.assertIn("Bézier", window.type_label.text())
        window.commands.select_entities([curve.id])
        self.assertIn("Bézier", window.selection_details.text())
        edit = next(a for a in window.actions() if a.text() == "数值编辑对象…")
        edit.trigger()
        self.assertIn("暂不支持 Bézier", window.status.text())
