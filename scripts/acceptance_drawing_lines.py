"""Replay the measured 5.21 LINE cases and draw bamboo contour 117E by stages."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import atan, degrees, dist
from pathlib import Path
from struct import calcsize, unpack_from

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QPushButton,
)

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import Drawing, Entity
from engraving.drawing_curves import SPLINE_CHORD_TOLERANCE_MM, _open_beziers
from engraving.geometry import Line, Polyline, Vertex, bounds_of, bulge_span, combined_bounds, translate
from engraving.jdp import read_jdp
from engraving.segments import is_closed, segments_of
from engraving.storage import export_dxf, read_dxf, read_project


ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "work" / "jdpaint-5.21-drawing-lines" / "evidence" / "native"
TOLERANCE = 0.01


def write_report(destination, name, report):
    file = destination / name
    with file.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def save_pair(commands, destination, title):
    project = destination / f"{title}.cad.json"
    dxf = destination / f"{title}.dxf"
    initial = commands.document.drawing
    commands.save_project_as(project, **commands.guard())
    assert read_project(project) == initial
    commands.export_dxf(dxf, **commands.guard())
    exported = read_dxf(dxf, "mm")
    assert [(e.geometry, e.layer, e.color) for e in initial.entities] == [
        (e.geometry, e.layer, e.color) for e in exported.entities
    ]


def compare_lines(destination):
    seed_path = NATIVE / "line-references-r12.dxf"
    expected = read_dxf(NATIVE / "jdpaint-seven-lines-r12.dxf", "mm")
    commands = Commands()
    commands.import_dxf(seed_path, source_unit="mm", **commands.guard())
    seed = commands.document.drawing
    assert len(seed.entities) == 9 and len(expected.entities) == 16

    def ref(index, picked=None):
        result = {"entity_id": seed.entities[index].id}
        if picked is not None:
            result["pick_mm"] = picked
        return result

    cases = (
        {"mode": "parallel_distance", "line": ref(0), "distance_mm": 5},
        {"mode": "angle", "start_mm": [1, 2], "angle_deg": 30, "length_mm": 10},
        {"mode": "parallel_point", "line": ref(0), "point_mm": [10, 19]},
        {"mode": "bisector", "first": ref(1, [22, 4]), "second": ref(2, [16, 12]), "length_mm": 10},
        {"mode": "arc_perpendicular", "curve": ref(6, [46, 14]), "line": ref(3)},
        {"mode": "parallel_arc", "line": ref(3), "curve": ref(8, [59.776455, 7.897778])},
        {"mode": "common_tangent", "first": ref(6, [42, 18]), "second": ref(7, [57, 20])},
    )
    results = []
    for native_index, (spec, target) in enumerate(zip(cases, expected.entities[:7], strict=True), 1):
        guard = commands.guard()
        preview = commands.construct_line(spec, preview=True, **guard)
        assert commands.guard() == guard
        created = commands.construct_line({**spec, "solution": 0}, **guard)
        item = commands.document.drawing.entities[-1]
        source, = segments_of(target.geometry)
        assert source.arc is None and isinstance(item.geometry, Line)
        error = max(dist(item.geometry.start, source.start), dist(item.geometry.end, source.end))
        assert error <= TOLERANCE, (spec["mode"], error)
        assert item.layer == target.layer and item.color == target.color
        results.append({"mode": spec["mode"], "native_index": native_index, "object_id": created["entity_id"],
                        "candidate_count": preview["candidate_count"], "endpoint_error_mm": error,
                        "start_mm": item.geometry.start, "end_mm": item.geometry.end})
    assert commands.document.drawing.entities[:9] == seed.entities
    save_pair(commands, destination, "约束直线-七模式")
    return results


def compare_contours(first, second) -> float:
    assert is_closed(first) == is_closed(second)
    first_parts, second_parts = segments_of(first), segments_of(second)
    assert len(first_parts) == len(second_parts)
    errors = []
    for a, b in zip(first_parts, second_parts, strict=True):
        assert (a.arc is None) == (b.arc is None)
        if a.arc is not None:
            assert a.arc.sweep * b.arc.sweep > 0
        errors.extend(dist(a.at(fraction), b.at(fraction)) for fraction in (0, 0.25, 0.5, 0.75, 1))
    return max(errors)


def segment_specs(source: Polyline):
    rows = []
    for index, (first, last) in enumerate(source.segments()):
        span = bulge_span(first, last)
        if span is None:
            rows.append({"mode": "line", "end_mm": last.xy})
        elif index == 1:
            rows.append({"mode": "three_point", "through_mm": span.at(span.start + span.sweep / 2),
                         "end_mm": last.xy})
        elif index == 2:
            rows.append({"mode": "center_sweep", "center_mm": span.center, "sweep_deg": span.sweep})
        elif index == 4:
            rows.append({"mode": "chord_radius", "end_mm": last.xy, "radius_mm": span.radius,
                         "direction": "clockwise" if span.sweep < 0 else "counterclockwise",
                         "major": abs(span.sweep) > 180})
        else:
            rows.append({"mode": "chord_sweep", "end_mm": last.xy,
                         "sweep_deg": degrees(4 * atan(first.bulge))})
    return rows


def draw_bamboo_segment(destination):
    app = QApplication([])
    if app.platformName() == "offscreen":
        font_path = Path("C:/Windows/Fonts/msyh.ttc")
        font = QFontDatabase.addApplicationFont(str(font_path))
        names = QFontDatabase.applicationFontFamilies(font)
        if names:
            app.setFont(QFont(names[0], 10))
    window = WorkbenchWindow(destination)
    window.resize(1040, 820)
    window.show()
    measurements = ROOT / "work" / "bamboo-left-1to1" / "evidence" / "measurements.json"
    item = next(row for row in json.loads(measurements.read_text(encoding="utf-8"))["drawing_order"]
                if row["source_handle"] == "117E")
    source = Polyline(tuple(Vertex(*vertex) for vertex in item["vertices"]), item["closed"])
    records = [{"action": "blank", "entity_count": 0}]
    next(action for action in window.actions() if action.text() == "逐段多义线").trigger()
    app.processEvents()
    dialog = next(child for child in window.findChildren(QDialog) if child.isVisible())
    modes = dialog.findChild(QComboBox, "constructionMode")
    dialog.findChild(QLineEdit, "origin_mm").setText(", ".join(map(repr, source.vertices[0].xy)))
    append = dialog.findChild(QPushButton, "appendSegment")
    undo = dialog.findChild(QPushButton, "undoSegment")
    for index, spec in enumerate(segment_specs(source), 1):
        mode = spec["mode"]
        modes.setCurrentIndex(modes.findData(mode))
        for key, value in spec.items():
            if key == "mode":
                continue
            control_name = f"{mode}_{key}"
            if key == "direction":
                selector = dialog.findChild(QComboBox, control_name)
                selector.setCurrentIndex(selector.findData(value))
            elif key == "major":
                dialog.findChild(QCheckBox, control_name).setChecked(value)
            else:
                text = ", ".join(map(repr, value)) if isinstance(value, tuple) else repr(value)
                dialog.findChild(QLineEdit, control_name).setText(text)
        append.click()
        assert not dialog.findChild(QLabel, "error").text()
        assert window.commands.document.revision == 0 and window.canvas._preview
        records.append({"action": "append", "index": index, "spec": spec})
        if index == 3:
            undo.click()
            assert window.commands.document.revision == 0
            records.append({"action": "undo-draft", "index": index})
            append.click()
            assert not dialog.findChild(QLabel, "error").text()
            records.append({"action": "append", "index": index, "spec": spec})
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
    app.processEvents()
    document = window.commands.document
    assert document.revision == 1
    drawn, = document.drawing.entities
    error = compare_contours(source, drawn.geometry)
    assert error <= TOLERANCE
    records.append({"action": "commit", "entity_id": drawn.id, "revision": document.revision})
    window.commands.undo(**window.commands.guard())
    assert not document.drawing.entities
    window.commands.redo(**window.commands.guard())
    assert document.drawing.entities == (drawn,)
    window.canvas.fit_all()
    app.processEvents()
    assert window.grab().save(str(destination / "117E逐段绘制.png"))
    save_pair(window.commands, destination, "117E逐段绘制")
    return {"source_handle": "117E", "stage_count": len(segments_of(source)), "sampled_error_mm": error,
            "undo_redo": True, "trace": records}


def curve_samples(destination):
    commands = Commands()

    def base(a, b):
        return {"entity_id": commands.create_line(a, b, **commands.guard())["entity_id"]}

    first = base([0, 0], [30, 0])
    second = base([0, 0], [0, 30])
    third = base([30, 0], [0, 30])
    modes = (
        {"mode": "two_point", "start_mm": [50, 0], "end_mm": [60, 0], "radius_mm": 8},
        {"mode": "center_angles", "center_mm": [80, 12], "radius_mm": 7, "start_deg": -30, "end_deg": 60},
        {"mode": "center_length", "center_mm": [105, 12], "radius_mm": 10, "start_deg": 0, "length_mm": 15},
        {"mode": "tangent_one", "first": first, "point_mm": [12, 0], "radius_mm": 4},
        {"mode": "tangent_two", "first": first, "second": second, "radius_mm": 6},
        {"mode": "tangent_three", "first": first, "second": second, "third": third, "circle": True},
        {"mode": "two_lines", "first": first, "second": second, "radius_mm": 3},
    )
    records = []
    for spec in modes:
        start = commands.guard()
        candidates = commands.construct_arc(spec, preview=True, **start)["preview"]
        assert candidates and commands.guard() == start
        drawn = commands.construct_arc({**spec, "solution": 0}, **start)
        shape = commands.get_entity(drawn["document_id"], drawn["entity_id"])
        records.append({"mode": spec["mode"], "candidates": len(candidates), "type": shape["type"]})

    commands.create_spline([[48, 38], [58, 48], [70, 44], [76, 52]], **commands.guard())
    commands.create_spline([[96, 40], [110, 42], [112, 56], [96, 54]], closed=True, **commands.guard())
    rails = commands.create_double_line([[0, 46], [20, 46], [26, 54]], 6, **commands.guard())
    assert len(rails["entity_ids"]) == 2
    box = commands.measure_bounds(commands.document.id, rails["entity_ids"])["bounds"]
    assert abs(box["width"] - 28.40) < 1e-8 and abs(box["height"] - 12.80) < 1e-8
    save_pair(commands, destination, "圆弧样条与双线样件")
    return {"arc_modes": records, "double_line_bounds": box, "dxf_entities": len(commands.document.drawing.entities)}


def compare_native_examples():
    mixed, = read_dxf(NATIVE / "jdpaint-mixed-opposite-arcs-r12.dxf", "mm").entities
    commands = Commands()
    segments = (
        {"mode": "line", "end_mm": [20, 0]},
        {"mode": "chord_sweep", "end_mm": [30, 10], "sweep_deg": 90},
        {"mode": "chord_sweep", "end_mm": [40, 20], "sweep_deg": -90},
    )
    commands.create_polyline_from_segments([0, 0], segments, **commands.guard())
    mixed_error = compare_contours(mixed.geometry, commands.document.drawing.entities[-1].geometry)

    native = read_dxf(NATIVE / "jdpaint-double-line-and-arc-r12.dxf", "mm")
    commands.create_double_line([[0, 0], [20, 0], [26, 8]], 6, **commands.guard())
    double_error = max(compare_contours(first.geometry, second.geometry)
                       for first, second in zip(native.entities[:2], commands.document.drawing.entities[-2:], strict=True))
    commands.construct_arc({"mode": "center_length", "center_mm": [60, 10], "radius_mm": 10,
                            "length_mm": 15.707963267948966, "start_mm": [70, 10], "direction_point_mm": [62, 19]},
                            **commands.guard())
    arc_error = compare_contours(native.entities[2].geometry, commands.document.drawing.entities[-1].geometry)
    assert max(mixed_error, double_error, arc_error) <= TOLERANCE
    return {"ordered_mixed_polyline_error_mm": mixed_error, "double_line_error_mm": double_error,
            "center_radius_length_arc_error_mm": arc_error}


def sampled_distance(first, second):
    a, b = segments_of(first), segments_of(second)
    error = 0.0
    for source, target in ((a, b), (b, a)):
        for edge in source:
            for sample in range(9):
                at = edge.at(sample / 8)
                error = max(error, min(dist(at, piece.at(piece.closest_parameter(at))) for piece in target))
    return error


def reference_spline_error(native_file, destination):
    # Locate and inspect the only type-3 subsegment in this specific original fixture.
    original, = read_dxf(native_file, "mm").entities
    project = native_file.with_name("jdpaint-four-point-spline.jdp")
    raw = project.read_bytes()
    assert raw[:8] == b"JDPAINT\0" and unpack_from("<I", raw, 0x14) == (0x5021,)
    layer, = unpack_from("<I", raw, 0xE8)
    position = layer + 4 + calcsize("<H6IHI32sI")
    kind, end = unpack_from("<II", raw, position)
    offset = position + calcsize("<9I")
    assert kind == 1 and unpack_from("<IIHH", raw, offset) == (0, 1, 3, 10)
    start = offset + calcsize("<IIHH")
    assert end - start == 10 * calcsize("<ffH")
    native = [unpack_from("<ffH", raw, start + index * calcsize("<ffH")) for index in range(10)]
    assert [flags for _, _, flags in native] == [0] + [2] * 8 + [0]
    anchors = [(48, 38), (58, 48), (70, 44), (76, 52)]
    assert [control[:2] for control in native[::3]] == anchors
    spans = list(_open_beziers(anchors, None, None))
    assert len(spans) == 3
    controls = [spans[0][0]] + [control for span in spans for control in span[1:]]
    control_error = max(dist(reference[:2], (actual.x, actual.y))
                        for reference, actual in zip(native, controls, strict=True))
    # A cubic stays within the maximum control-point displacement for corresponding parameters.
    export_bound = control_error + SPLINE_CHORD_TOLERANCE_MM
    assert export_bound <= TOLERANCE

    commands = Commands()
    commands.create_spline(anchors, **commands.guard())
    result, = commands.document.drawing.entities
    error = sampled_distance(original.geometry, result.geometry)
    save_pair(commands, destination, "四点样条")
    return {"native_jdp_sha256": sha256(raw).hexdigest(), "native_control_offset_hex": hex(start),
            "native_controls": native, "bezier_spans": len(spans), "max_control_error_mm": control_error,
            "workbench_export_bound_against_native_jdp_mm": export_bound,
            "native_r12_sampled_distance_mm": error,
            "native_r12_segment_count": len(segments_of(original.geometry)),
            "workbench_segment_count": len(segments_of(result.geometry)),
            "native_r12_within_0_01_mm": error <= TOLERANCE}


def make_readback_pack(destination):
    members = (("约束直线-七模式", (0, 0)), ("圆弧样条与双线样件", (95, 0)), ("117E逐段绘制", (0, 0)))
    objects = []
    for title, offset in members:
        parsed = read_dxf(destination / f"{title}.dxf", "mm")
        start = len(objects)
        objects.extend(Entity(f"sample-{start + index}", translate(item.geometry, offset),
                              item.layer, item.color) for index, item in enumerate(parsed.entities))
    filename = destination / "全部画线功能-精雕回读.dxf"
    export_dxf(Drawing(entities=tuple(objects)), filename)
    restored = read_dxf(filename, "mm")
    assert [(item.geometry, item.layer, item.color) for item in restored.entities] == [
        (item.geometry, item.layer, item.color) for item in objects
    ]
    return len(objects)


def compare_readback(dxf_file, jdp_file, destination):
    expected = read_dxf(dxf_file, "mm")
    actual = read_jdp(jdp_file)
    assert len(expected.entities) == len(actual.entities), (len(expected.entities), len(actual.entities))
    remaining = {index: entity for index, entity in enumerate(actual.entities, 1)}
    rows = []
    for index, entity in enumerate(expected.entities, 1):
        shape = entity.geometry
        box = bounds_of(shape).as_dict()
        matches = []
        for candidate, restored in remaining.items():
            other = restored.geometry
            if is_closed(shape) != is_closed(other):
                continue
            other_box = bounds_of(other).as_dict()
            if any(abs(box[key] - other_box[key]) > 2 * TOLERANCE for key in box):
                continue
            matches.append((sampled_distance(shape, other), candidate))
        assert matches, (index, box)
        error, match = min(matches)
        assert error <= TOLERANCE, (index, match, error)
        restored = remaining.pop(match)
        rows.append({"source_index": index, "restored_index": match, "sampled_error_mm": error,
                     "closed": is_closed(shape), "source_layer": entity.layer,
                     "restored_layer": restored.layer, "source_aci": entity.color, "restored_aci": restored.color})
    result = {"source_dxf_sha256": sha256(dxf_file.read_bytes()).hexdigest(),
              "native_jdp_sha256": sha256(jdp_file.read_bytes()).hexdigest(),
              "matched_entities": len(rows), "closed_entities": sum(row["closed"] for row in rows),
              "max_sampled_error_mm": max(row["sampled_error_mm"] for row in rows),
              "native_bounds_mm": combined_bounds(e.geometry for e in actual.entities).as_dict(),
              "rows": rows}
    write_report(destination, "原版回读.json", result)
    print(json.dumps({key: value for key, value in result.items() if key != "rows"}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--native-spline", type=Path)
    checks.add_argument("--verify-readback", nargs=2, metavar=("DXF", "JDP"), type=Path)
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=False)
    if args.verify_readback:
        compare_readback(*args.verify_readback, output)
        return
    lines = compare_lines(output)
    bamboo = draw_bamboo_segment(output)
    curves = curve_samples(output)
    result = {"lines": lines, "117E": bamboo, "curve_samples": curves,
              "line_cases": len(lines), "max_line_error_mm": max(row["endpoint_error_mm"] for row in lines)}
    result["native_extra_examples"] = compare_native_examples()
    result["readback_entities"] = make_readback_pack(output)
    if args.native_spline is not None:
        result["native_spline"] = reference_spline_error(args.native_spline, output)
    write_report(output, "数值对照.json", result)
    print(json.dumps({"line_cases": len(lines), "max_line_error_mm": result["max_line_error_mm"],
                      "117E_segment_kinds": dict(Counter(row["spec"]["mode"] for row in bamboo["trace"]
                                                        if row["action"] == "append")),
                      "117E_error_mm": bamboo["sampled_error_mm"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
