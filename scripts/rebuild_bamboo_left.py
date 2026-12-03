"""Survey, draw and independently verify the left panel of the local bamboo DXF."""

import argparse
import asyncio
from collections import Counter
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4

import ezdxf
from mcp import Client, StdioServerParameters

from engraving.geometry import Polyline, bounds_of, combined_bounds
from engraving.jdp import read_jdp
from engraving.local_ipc import BRIDGE_READY
from engraving.storage import read_dxf, read_project


ROOT = Path(__file__).resolve().parents[2]
SOURCE_HASH = "1031c03cb029be17abe0e81d2a95716ebdbcd595e5178a70fa872ec4fe248d1a"
SPLIT_X = -69.0736275
OBJECT_COUNT = 316
STEM = "竹-左幅-1比1"
PILOT_HANDLES = ("5CE", "117E", "16AE")
TOOL_FOR_TYPE = {"POLYLINE": "create_polyline", "CIRCLE": "create_circle"}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def json_text(value):
    return json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def publish_json(path, value, *, replace=False):
    if not replace:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(json_text(value))
        return
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        stream.write(json_text(value))
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def shape_of(entity):
    row = entity.as_dict()
    del row["id"]
    return row


def is_left(geometry):
    extent = bounds_of(geometry)
    if extent.min_x <= SPLIT_X <= extent.max_x:
        raise ValueError("竹图分界穿过轮廓，请复核源图。")
    return extent.max_x < SPLIT_X


def source_shapes(source):
    if digest(source) != SOURCE_HASH:
        raise ValueError("竹图 SHA-256 与本案基准不一致。")
    document = ezdxf.readfile(source)
    drawing = read_dxf(source, "mm")
    return document, drawing


def measure(source, case):
    document, drawing = source_shapes(source)
    left = [(raw, entity) for raw, entity in zip(document.modelspace(), drawing.entities, strict=True)
            if is_left(entity.geometry)]
    rows = [{"source_handle": raw.dxf.handle, **shape_of(entity)} for raw, entity in left]
    counts = Counter(row["type"] for row in rows)
    if counts != {"POLYLINE": 315, "CIRCLE": 1}:
        raise ValueError(f"左幅对象数与测绘基准有差异 {dict(counts)}。")
    manifest = {"source_sha256": SOURCE_HASH, "units": "mm", "x_split_mm": SPLIT_X,
                "bounds": combined_bounds(entity.geometry for _, entity in left).as_dict(),
                "layers": [layer.as_dict() for layer in drawing.layers], "drawing_order": rows}
    publish_json(case / "evidence" / "measurements.json", manifest)
    print(f"测绘完成，{len(rows)} 个对象。", flush=True)


def load_measurements(case):
    path = case / "evidence" / "measurements.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    rows = manifest["drawing_order"]
    if (manifest["source_sha256"] != SOURCE_HASH or manifest["units"] != "mm" or len(rows) != OBJECT_COUNT
            or len({row["source_handle"] for row in rows}) != OBJECT_COUNT):
        raise ValueError("测绘表范围、哈希或对象数不符合本案基准。")
    return manifest, digest(path)


def trace(case, event):
    with (case / "evidence" / "drawing-log.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")


def check_rows(drawing, rows, layers):
    if [layer.as_dict() for layer in drawing.layers] != layers:
        raise ValueError("工程图层与测绘表不同。")
    if len(drawing.entities) != len(rows):
        raise ValueError(f"工作台工程对象数为 {len(drawing.entities)}，预期 {len(rows)}。")
    for entity, expected in zip(drawing.entities, rows, strict=True):
        if shape_of(entity) != {key: value for key, value in expected.items() if key != "source_handle"}:
            raise ValueError(f"工程对象 {expected['source_handle']} 的参数不同。")


def current_checkpoint(case, manifest, manifest_hash):
    index_file = case / "checkpoints" / "verified.json"
    if not index_file.exists():
        return 0, None
    entry = json.loads(index_file.read_text(encoding="utf-8"))
    path = (case / "checkpoints" / entry["file"]).resolve()
    count = entry["count"]
    if (path.parent != case / "checkpoints" or not 1 <= count <= OBJECT_COUNT
            or entry["measurements_sha256"] != manifest_hash or digest(path) != entry["sha256"]):
        raise ValueError("检查点文件或测绘表哈希不符。")
    check_rows(read_project(path), manifest["drawing_order"][:count], manifest["layers"])
    return count, path


def guarded(state):
    return {"document_id": state["document_id"], "expected_revision": state["revision"]}


async def replay_in_session(case, client, process, manifest, manifest_hash, through, attempt):
    async def call(name, /, **arguments):
        reply = await client.call_tool(name, arguments)
        response = reply.structured_content
        if not response or not response.get("ok"):
            raise RuntimeError(f"{name} 失败。{response or reply.content}")
        return response["result"]

    try:
        ready = await asyncio.wait_for(asyncio.to_thread(process.stdout.readline), timeout=15)
    except TimeoutError as error:
        raise RuntimeError("隔离工作台未报告就绪，请查看桌面日志。") from error
    prefix = BRIDGE_READY.encode()
    if not ready.startswith(prefix) or process.poll() is not None:
        raise RuntimeError("隔离工作台未报告就绪，请查看桌面日志。")
    ready_document = ready[len(prefix):].strip().decode("ascii")
    state = await call("get_document")
    if state["document_id"] != ready_document:
        raise RuntimeError("隔离工作台的就绪工程与 MCP 返回的工程不一致。")
    if (state["entity_count"], state["revision"], state["path"]) != (0, 0, None):
        raise RuntimeError("本次绘制需要隔离的空白工作台。")
    trace(case, {"event": "blank", "attempt": attempt, **state})
    offset, checkpoint = current_checkpoint(case, manifest, manifest_hash)
    rows = manifest["drawing_order"]
    if through < offset:
        raise ValueError("目标对象数小于已核对的检查点。")
    if checkpoint is not None:
        state = await call("open_project", path=str(checkpoint), **guarded(state))
        trace(case, {"event": "resume", "attempt": attempt, "count": offset, **state})
    else:
        layers = (await call("list_layers", document_id=state["document_id"]))["layers"]
        for layer in manifest["layers"]:
            if layer in layers:
                continue
            if layer["off"] or layer["locked"] or layer["frozen"]:
                raise ValueError(f"测绘表含需另行验证的图层状态 {layer['name']}。")
            updated = await call("create_layer", name=layer["name"], color=layer["color"], **guarded(state))
            state = {**state, "revision": updated["revision"]}
            trace(case, {"event": "layer", "attempt": attempt, "name": layer["name"], "revision": state["revision"]})

    for index in range(offset, through):
        item = rows[index]
        tool = TOOL_FOR_TYPE[item["type"]]
        arguments = ({"vertices_mm": item["vertices"], "closed": item["closed"]} if tool == "create_polyline"
                     else {"center_mm": item["center"], "radius_mm": item["radius"]})
        try:
            outcome = await call(tool, layer=item["layer"], **guarded(state), **arguments)
            shape = await call("get_entity", document_id=outcome["document_id"], entity_id=outcome["entity_id"])
            expected = {key: value for key, value in item.items() if key != "source_handle"}
            if shape != {"id": outcome["entity_id"], **expected} or outcome["revision"] != state["revision"] + 1:
                raise RuntimeError("已创建对象的参数或修订号未通过核对。")
        except Exception as error:
            trace(case, {"event": "failure", "attempt": attempt, "ordinal": index + 1,
                         "source_handle": item["source_handle"], "error": str(error)})
            try:
                observed = await call("get_document")
                trace(case, {"event": "failure_state", "attempt": attempt, **observed})
            except Exception:
                # The verified checkpoint is the recovery source if the window is unreachable.
                pass
            raise RuntimeError(f"源对象 {item['source_handle']} 绘制未核验。") from error
        state = {**state, **outcome}
        trace(case, {"event": "draw", "attempt": attempt, "ordinal": index + 1,
                     "source_handle": item["source_handle"], "tool": tool, "entity_id": outcome["entity_id"],
                     "revision": outcome["revision"], "readback": "match"})
        done = index + 1
        if done % 64 == 0 or done == through:
            path = case / "checkpoints" / f"{done:03d}-{attempt}.cad.json"
            await call("save_project_as", path=str(path), **guarded(state))
            check_rows(read_project(path), rows[:done], manifest["layers"])
            checksum = digest(path)
            publish_json(case / "checkpoints" / "verified.json",
                         {"measurements_sha256": manifest_hash, "file": path.name, "count": done, "sha256": checksum},
                         replace=True)
            trace(case, {"event": "checkpoint", "attempt": attempt, "count": done, "file": path.name,
                         "sha256": checksum})
            print(f"已绘制并核对 {done}/{OBJECT_COUNT} 个对象。", flush=True)

    if through == OBJECT_COUNT:
        await finish_drawing(case, call, state, manifest, attempt)


async def finish_drawing(case, call, state, manifest, attempt):
    project = case / f"{STEM}.cad.json"
    dxf = case / f"{STEM}.dxf"
    count, verified_path = current_checkpoint(case, manifest, digest(case / "evidence" / "measurements.json"))
    if count != OBJECT_COUNT or verified_path is None:
        raise RuntimeError("缺少 316 个对象的有效检查点。")
    verified_drawing = read_project(verified_path)
    if not project.exists():
        await call("save_project_as", path=str(project), **guarded(state))
    drawing = read_project(project)
    if drawing != verified_drawing:
        raise RuntimeError("成品工程的对象 ID 或参数与已核验检查点不同。")
    if not dxf.exists():
        await call("export_dxf", path=str(dxf), **guarded(state))
    check_rows(read_dxf(dxf, "mm", preserve_layer_state=True), manifest["drawing_order"], manifest["layers"])

    reopened = await call("open_project", path=str(project), **guarded(state))
    editable = drawing.entities[0].id
    original = await call("get_entity", document_id=reopened["document_id"], entity_id=editable)
    moved = await call("move_entities", entity_ids=[editable], delta_mm=[1, 0], **guarded(reopened))
    changed = await call("get_entity", document_id=moved["document_id"], entity_id=editable)
    undone = await call("undo", **guarded(moved))
    restored = await call("get_entity", document_id=undone["document_id"], entity_id=editable)
    if not moved["dirty"] or changed == original or undone["dirty"] or restored != original:
        raise RuntimeError("重开后的编辑与撤销核对失败。")
    trace(case, {"event": "finish", "attempt": attempt, "count": OBJECT_COUNT,
                 "project_sha256": digest(project), "dxf_sha256": digest(dxf), "edit_after_reopen": True})


async def replay(case, through):
    manifest, manifest_hash = load_measurements(case)
    attempt = uuid4().hex[:12]
    options = StdioServerParameters(command=sys.executable, cwd=str(case),
        args=["-B", "-X", "utf8", "-m", "engraving.mcp_bridge", "--workspace", str(case)])
    async with Client(options, mode="legacy", read_timeout_seconds=30) as client:
        arguments = [sys.executable, "-B", "-X", "utf8", "-m", "engraving.desktop",
                     "--workspace", str(case), "--announce-ready"]
        with ((case / "evidence" / "workbench.log").open("ab") as stderr,
              subprocess.Popen(arguments, cwd=case, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                               stdout=subprocess.PIPE, stderr=stderr) as process):
            try:
                await replay_in_session(case, client, process, manifest, manifest_hash, through, attempt)
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)


def raw_shape(entity):
    kind = entity.dxftype()
    row = {"type": kind, "layer": entity.dxf.layer, "color": entity.dxf.color}
    if kind == "POLYLINE":
        row.update(closed=entity.is_closed, vertices=[
            [vertex.dxf.location.x, vertex.dxf.location.y, vertex.dxf.bulge] for vertex in entity.vertices
        ])
    elif kind == "CIRCLE":
        row.update(center=[entity.dxf.center.x, entity.dxf.center.y], radius=entity.dxf.radius)
    return row


def field_differences(expected, actual):
    if actual is None:
        return ["missing"]
    fields = [key for key in expected if expected[key] != actual.get(key) and key != "vertices"]
    if expected.get("vertices") != actual.get("vertices"):
        left, right = expected.get("vertices", []), actual.get("vertices", [])
        fields.extend(f"vertices[{index}]" for index, (a, b) in enumerate(zip(left, right)) if a != b)
        if len(left) != len(right):
            fields.append("vertex_count")
    return fields


def verify(source, case):
    document, reference = source_shapes(source)
    expected = [(raw.dxf.handle, raw_shape(raw)) for raw, item in zip(document.modelspace(), reference.entities,
                 strict=True) if is_left(item.geometry)]
    project = read_project(case / f"{STEM}.cad.json")
    out = case / f"{STEM}.dxf"
    dxf = ezdxf.readfile(out)
    payload = out.read_bytes()
    windows_line_endings = payload.count(b"\r\n") == payload.count(b"\n")
    actual_project = [shape_of(e) for e in project.entities]
    actual_dxf = [raw_shape(e) for e in dxf.modelspace()]
    differences = {}
    for name, shapes in (("project", actual_project), ("dxf", actual_dxf)):
        rows = [{"source_handle": handle, "fields": fields}
                for index, (handle, wanted) in enumerate(expected)
                if (fields := field_differences(wanted, shapes[index] if index < len(shapes) else None))]
        differences[name] = {"mismatches": rows, "extra": max(0, len(shapes) - len(expected))}
    target = read_dxf(out, "mm", preserve_layer_state=True)
    limits = combined_bounds(e.geometry for e in target.entities).as_dict()
    vertex_total = sum(len(row["vertices"]) for _, row in expected if row["type"] == "POLYLINE")
    spans = Counter("positive_arc" if a.bulge > 0 else "negative_arc" if a.bulge < 0 else "line"
                    for item in target.entities if isinstance(item.geometry, Polyline)
                    for a, _ in item.geometry.segments())
    report = {"source_sha256": digest(source), "dxf_sha256": digest(out),
              "project_sha256": digest(case / f"{STEM}.cad.json"), "entities": len(actual_dxf),
              "dxf_version": dxf.dxfversion, "dxf_crlf": windows_line_endings,
              "vertices": vertex_total, "segments": dict(spans), "bounds": limits,
              "layers_equal": project.layers == target.layers == reference.layers,
              "same_start_end_open": sum(isinstance(e.geometry, Polyline) and not e.geometry.closed
                                         and e.geometry.vertices[0].xy == e.geometry.vertices[-1].xy
                                         for e in target.entities),
              "inactive_last_bulges": sum(isinstance(e.geometry, Polyline) and not e.geometry.closed
                                           and e.geometry.vertices[-1].bulge != 0 for e in target.entities),
              "one_to_one": differences}
    report["exact"] = (len(actual_dxf) == OBJECT_COUNT and report["layers_equal"]
                       and dxf.dxfversion == "AC1009" and windows_line_endings
                       and all(not group["mismatches"] and group["extra"] == 0 for group in differences.values()))
    publish_json(case / "evidence" / "exact-comparison.json", report, replace=True)
    if not report["exact"]:
        raise RuntimeError("逐对象比较失败，请查看 exact-comparison.json。")
    print(f"工作台工程和 R12 导出均精确匹配 {OBJECT_COUNT} 个对象。", flush=True)


def verify_native(case):
    evidence = case / "evidence"
    source_path = evidence / "native-source.jdp"
    rebuilt_path = evidence / "native-rebuilt.jdp"
    source = read_jdp(source_path)
    rebuilt = read_jdp(rebuilt_path)
    reference_shapes = [entity for entity in source.entities if is_left(entity.geometry)]
    source_payloads = [shape_of(entity) for entity in reference_shapes]
    rebuilt_payloads = [shape_of(entity) for entity in rebuilt.entities]
    source_layers = {layer.name: layer for layer in source.layers}
    rebuilt_layers = {layer.name: layer for layer in rebuilt.layers}
    used_layers = {entity.layer for entity in reference_shapes}
    extra_layers = sorted(rebuilt_layers.keys() - source_layers.keys())
    report = {"source_jdp_sha256": digest(source_path), "rebuilt_jdp_sha256": digest(rebuilt_path),
              "source_dxf_sha256": digest(evidence / "source-bamboo.dxf"),
              "rebuilt_dxf_sha256": digest(case / f"{STEM}.dxf"),
              "source_left_count": len(source_payloads), "rebuilt_count": len(rebuilt_payloads),
              "source_bounds": combined_bounds(e.geometry for e in reference_shapes).as_dict(),
              "rebuilt_bounds": combined_bounds(e.geometry for e in rebuilt.entities).as_dict(),
              "same_used_layers": all(source_layers[name] == rebuilt_layers.get(name) for name in used_layers),
              "same_ordered_geometry_and_style": source_payloads == rebuilt_payloads,
              "extra_empty_layers": [name for name in extra_layers if name not in used_layers],
              "closed_polylines": sum(isinstance(e.geometry, Polyline) and e.geometry.closed for e in rebuilt.entities)}
    report["exact"] = (len(source_payloads) == len(rebuilt_payloads) == OBJECT_COUNT
                       and report["source_dxf_sha256"] == SOURCE_HASH
                       and report["same_used_layers"] and report["same_ordered_geometry_and_style"])
    publish_json(evidence / "native-comparison.json", report, replace=True)
    if not report["exact"]:
        raise RuntimeError("精雕原版保存件的逐对象比对失败，请查看 native-comparison.json。")
    print("精雕原图左幅与成品的 316 个读回对象完全匹配。", flush=True)


def desktop_pilot(case):
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit, QPlainTextEdit, QPushButton
    from engraving.desktop import WorkbenchWindow

    app = QApplication([])
    if app.platformName() == "offscreen":
        font = Path(os.environ["WINDIR"]) / "Fonts" / "msyh.ttc"
        added = QFontDatabase.addApplicationFont(str(font))
        families = QFontDatabase.applicationFontFamilies(added)
        if families:
            app.setFont(QFont(families[0], 10))
    window = WorkbenchWindow(case)
    window.resize(1100, 850)
    window.show()
    manifest, _ = load_measurements(case)
    points = {row["source_handle"]: row for row in manifest["drawing_order"]}
    evidence = case / "evidence"
    printed = []
    for handle in PILOT_HANDLES:
        item = points[handle]
        preview_visible = None
        previous = window.commands.document.revision
        action = "圆" if item["type"] == "CIRCLE" else "精确多段线"
        next(task for task in window.actions() if task.text() == action).trigger()
        app.processEvents()
        dialog = next(child for child in window.findChildren(QDialog) if child.isVisible())
        if item["type"] == "CIRCLE":
            for widget, value in zip(dialog.findChildren(QLineEdit), [*item["center"], item["radius"] * 2], strict=True):
                widget.setText(repr(value))
        else:
            dialog.findChild(QPlainTextEdit, "polylineVertices").setPlainText(
                "\n".join(", ".join(map(repr, vertex)) for vertex in item["vertices"]))
            next(button for button in dialog.findChildren(QPushButton) if button.text() == "预览").click()
            app.processEvents()
            paths = window.canvas._preview
            preview_visible = len(paths) == 1 and window.canvas.viewport().rect().contains(
                window.canvas.mapFromScene(paths[0].boundingRect()).boundingRect()
            )
            if window.commands.document.revision != previous or not preview_visible:
                raise RuntimeError(f"小样 {handle} 的预览未通过。")
            if handle == "117E":
                if not dialog.grab().save(str(evidence / "精确线弧多段线.png")):
                    raise RuntimeError("线弧多段线输入预览未保存。")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        app.processEvents()
        doc = window.commands.document
        entity = doc.drawing.entities[-1]
        if doc.revision != previous + 1 or shape_of(entity) != {
                key: value for key, value in item.items() if key != "source_handle"}:
            raise RuntimeError(f"桌面小样 {handle} 的参数不一致。")
        printed.append({"source_handle": handle, "desktop_action": action, "entity_id": entity.id,
                        "revision": doc.revision, "readback": "match", "preview_visible": preview_visible})
    window.canvas.fit_all()
    app.processEvents()
    if not window.grab().save(str(evidence / "三件桌面小样.png")):
        raise RuntimeError("桌面小样预览未保存。")
    window.commands.save_project_as(evidence / "三件桌面小样.cad.json", **window.commands.guard())
    window.commands.export_dxf(evidence / "三件桌面小样.dxf", **window.commands.guard())
    proof = read_dxf(evidence / "三件桌面小样.dxf", "mm")
    if [shape_of(e) for e in proof.entities] != [shape_of(e) for e in window.commands.document.drawing.entities]:
        raise RuntimeError("桌面小样 DXF 回读不一致。")
    publish_json(evidence / "desktop-pilot.json", {"objects": printed, "dxf_roundtrip": "match"})
    print("桌面三件小样通过。", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("measure", "pilot", "replay", "verify", "native-verify"))
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=ROOT / "竹.dxf")
    parser.add_argument("--through", type=int, default=OBJECT_COUNT)
    args = parser.parse_args()
    case = args.case.resolve()
    if not 1 <= args.through <= OBJECT_COUNT:
        parser.error("--through 需要在 1 到 316 之间")
    if args.step == "measure":
        (case / "evidence").mkdir(parents=True, exist_ok=True)
        (case / "checkpoints").mkdir(exist_ok=True)
        measure(args.source, case)
    elif args.step == "pilot":
        desktop_pilot(case)
    elif args.step == "replay":
        asyncio.run(replay(case, args.through))
    elif args.step == "verify":
        verify(args.source, case)
    else:
        verify_native(case)


if __name__ == "__main__":
    main()
