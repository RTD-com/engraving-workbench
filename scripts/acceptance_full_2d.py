"""Run the two complete drawing workflows and capture Windows Qt evidence."""

import argparse
from hashlib import sha256
import json
from math import isclose, pi
import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from engraving.desktop import WorkbenchWindow
from engraving.storage import read_dxf


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def save_pair(commands, directory, stem):
    project = directory / f"{stem}.cad.json"
    dxf = directory / f"{stem}.dxf"
    expected = commands.document.drawing
    commands.save_project_as(project, **commands.guard())
    commands.open_project(project, **commands.guard())
    assert commands.document.drawing == expected
    editable_layers = {layer.name.casefold() for layer in expected.layers if layer.visible and not layer.locked}
    editable = next(item for item in expected.entities if item.layer.casefold() in editable_layers)
    commands.move_entities([editable.id], (1, 0), **commands.guard())
    assert commands.document.dirty
    commands.undo(**commands.guard())
    assert commands.document.drawing == expected and not commands.document.dirty
    commands.export_dxf(dxf, **commands.guard())
    reread = read_dxf(dxf, "mm", preserve_layer_state=True)
    assert [(e.geometry, e.layer, e.color) for e in reread.entities] == [
        (e.geometry, e.layer, e.color) for e in expected.entities
    ]
    return {
        "project": project.name, "project_sha256": digest(project),
        "dxf": dxf.name, "dxf_sha256": digest(dxf), "entity_count": len(reread.entities),
        "edit_after_reopen": True,
    }


def migrated_bamboo(window, workspace, destination):
    source = workspace / "work" / "jdpaint-native-pilot" / "竹-导入验证.jdp"
    original_hash = digest(source)
    commands = window.commands
    imported = commands.import_jdp(source, **commands.guard())
    assert imported["entity_counts"] == {"POLYLINE": 717, "CIRCLE": 2}
    bounds = commands.measure_bounds(imported["document_id"])["bounds"]
    assert isclose(bounds["width"], 279.436271, abs_tol=0.01)
    assert isclose(bounds["height"], 225.0, abs_tol=0.01)
    exported = save_pair(commands, destination, "竹-已迁移")

    window.canvas.select_all()
    ids = list(commands.document.selection)
    counts = [len(ids)]
    counts.append(commands.array_rectangular(ids, 2, 2, 320, 250, **commands.guard())["entity_count"])
    counts.append(commands.undo(**commands.guard())["entity_count"])
    counts.append(commands.redo(**commands.guard())["entity_count"])
    assert counts == [719, 2876, 719, 2876]
    recheck = commands.measure_bounds(commands.document.id)["bounds"]
    assert isclose(recheck["width"], 599.436271, abs_tol=0.01) and isclose(recheck["height"], 475, abs_tol=0.01)
    laid_out = save_pair(commands, destination, "竹-矩形阵列")
    assert digest(source) == original_hash
    return {"source_sha256": original_hash, "migration": exported, "array": laid_out,
            "bounds_mm": bounds, "array_bounds_mm": recheck, "counts": counts}


def editable_outline(window, destination, font):
    commands = window.commands
    commands.create_layer("成品", 3, **commands.guard())
    commands.create_layer("文字", 5, **commands.guard())
    commands.create_layer("辅助", 1, **commands.guard())
    points = [(0, 0), (40, 0), (40, 30), (0, 30)]
    outline_ids = [
        commands.create_line(start, end, layer="成品", **commands.guard())["entity_id"]
        for start, end in zip(points, [*points[1:], points[0]])
    ]
    joined = commands.join_contours(outline_ids, **commands.guard())["entity_ids"][0]
    commands.edit_corner(joined, joined, (40, 30), radius_mm=2, **commands.guard())
    hole = commands.create_circle((20, 15), 4, layer="成品", **commands.guard())["entity_id"]
    region = commands.boolean_contours([joined], [hole], "difference",
                                       keep_original=False, **commands.guard())["entity_ids"]
    size = commands.measure_geometry(commands.document.id, region)
    expected_area = 1200 - (4 - pi) - 16 * pi
    assert isclose(size["area_mm2"], expected_area, abs_tol=1e-7)
    assert len(region) == 2
    perimeter = max(region, key=lambda key: commands.measure_bounds(commands.document.id, [key])["bounds"]["width"])
    commands.offset_contours([perimeter], 2, "outside", join="round", **commands.guard())

    starter = commands.create_line((45, 15), (65, 15), layer="辅助", **commands.guard())["entity_id"]
    boundary = commands.create_line((55, 10), (55, 20), layer="辅助", **commands.guard())["entity_id"]
    extension = commands.create_line((58, 10), (58, 20), layer="辅助", **commands.guard())["entity_id"]
    commands.trim_contour(starter, [boundary], (61, 15), **commands.guard())
    assert commands.get_entity(commands.document.id, starter)["end"] == [55, 15]
    commands.extend_contour(starter, [boundary, extension], "end", **commands.guard())
    assert commands.get_entity(commands.document.id, starter)["end"] == [58, 15]
    commands.update_layer("辅助", off=True, locked=True, **commands.guard())
    letters = commands.create_text_outlines("二维 O8", font, 8, (4, 38), layer="文字", **commands.guard())
    assert len(letters["entity_ids"]) > 4
    selected = list(window.canvas.items_by_id)
    commands.array_rectangular(selected, 2, 2, 12, 10, spacing_mode="gap", **commands.guard())
    frame = ((-5, -5), (120, 120))
    layout = commands.check_layout_frame(commands.document.id, list(window.canvas.items_by_id), *frame)
    assert layout["within_frame"]
    window.canvas.set_layout_frame(*frame)
    result = save_pair(commands, destination, "复杂轮廓-二维验收")
    window.canvas.set_layout_frame(*frame)
    return {"roundtrip": result, "net_area_mm2_before_offset": size["area_mm2"],
            "letter_outlines": len(letters["entity_ids"]), "layout": layout}


def capture(app, window, directory):
    window.resize(1260, 790)
    window.show()
    app.processEvents()
    window.canvas.fit_all()
    app.processEvents()
    main = window.grab()
    assert main.save(str(directory / "工作台.png"))
    scale = main.devicePixelRatio()
    window.resize(820, 460)
    app.processEvents()
    assert not window.inspector.isVisible()
    assert window.canvas.width() > 600
    window.canvas.fit_all()
    app.processEvents()
    assert window.grab().save(str(directory / "小窗口.png"))
    window.canvas.setFocus(Qt.FocusReason.OtherFocusReason)
    return {"device_pixel_ratio": scale, "small_canvas_logical_width": window.canvas.width()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    destination = args.out.resolve()
    destination.mkdir(parents=True, exist_ok=False)
    app = QApplication([])
    app.setFont(QFont("Microsoft YaHei UI", 10))
    preferred_font = "Microsoft YaHei"
    if preferred_font not in QFontDatabase.families():
        identifier = QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / "msyh.ttc"))
        preferred_font = QFontDatabase.applicationFontFamilies(identifier)[0]
        app.setFont(QFont(preferred_font, 10))
    workspace = args.workspace.resolve()
    bamboo = migrated_bamboo(WorkbenchWindow(workspace), workspace, destination)
    window = WorkbenchWindow(workspace)
    drawn = editable_outline(window, destination, preferred_font)
    rendered = capture(app, window, destination)
    report = {"bamboo": bamboo, "edited_workflow": drawn, "windows_qt_layout": rendered}
    (destination / "复核数据.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
