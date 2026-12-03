"""Verify a desktop selection, stdio copy, undo history and drawing round trips."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
import sys

from mcp import Client, StdioServerParameters
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from engraving.desktop import WorkbenchWindow
from engraving.local_ipc import LocalCommandServer
from engraving.storage import read_dxf, read_project


def guard(state):
    return {"document_id": state["document_id"], "expected_revision": state["revision"]}


async def check(output: Path, source: Path, source_hash: str) -> dict:
    launcher = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-X", "utf8", "-m", "engraving.mcp_bridge", "--workspace", str(output)],
        cwd=str(output),
    )
    async with Client(launcher, mode="legacy", read_timeout_seconds=30) as client:
        async def call(name, **arguments):
            answer = await client.call_tool(name, arguments)
            data = answer.structured_content
            if data is None or not data["ok"]:
                raise RuntimeError(f"{name}: {data or answer.content}")
            return data["result"]

        tools = sorted(tool.name for tool in (await client.list_tools()).tools)
        assert {"copy_entities", "rotate_entities", "mirror_entities", "scale_entities"}.issubset(tools)
        state = await call("get_document")
        assert state["entity_counts"] == {"POLYLINE": 717, "CIRCLE": 2}
        selected = await call("get_selection", document_id=state["document_id"])
        assert selected["count"] == 719
        ids = [entity["id"] for entity in selected["entities"]]
        copied = await call("copy_entities", entity_ids=ids, delta_mm=[320, 0], **guard(state))
        copy_ids = copied["entity_ids"]
        assert len(copy_ids) == len(set(copy_ids)) == len(ids)
        assert not set(copy_ids).intersection(ids)

        duplicate = await client.call_tool("copy_entities", {
            "entity_ids": ids, "delta_mm": [320, 0], **guard(state),
        })
        assert duplicate.structured_content["error"]["code"] == "STALE_DOCUMENT"
        undone = await call("undo", **guard(copied))
        redone = await call("redo", **guard(undone))
        counts = [state["entity_count"], copied["entity_count"], undone["entity_count"], redone["entity_count"]]
        assert counts == [719, 1438, 719, 1438]
        bounds = await call("measure_bounds", document_id=state["document_id"])
        assert isclose(bounds["bounds"]["width"], 599.436271, abs_tol=1e-6)
        assert isclose(bounds["bounds"]["height"], 225, abs_tol=1e-6)

        project = output / "竹-定距复制.cad.json"
        await call("save_project_as", path=str(project), **guard(redone))
        reopened = await call("open_project", path=str(project), **guard(redone))
        assert reopened["document_id"] != state["document_id"]
        assert reopened["entity_count"] == 1438
        saved = read_project(project)
        assert {item.id for item in saved.entities} == set(ids + copy_ids)
        unchanged_geometry = await call("measure_bounds", document_id=reopened["document_id"])
        assert unchanged_geometry["bounds"] == bounds["bounds"]

        dxf = output / "竹-定距复制.dxf"
        await call("export_dxf", path=str(dxf), **guard(reopened))
        drawing = read_dxf(dxf, "mm")
        assert [item.geometry for item in drawing.entities] == [item.geometry for item in saved.entities]
        assert [(item.layer, item.color) for item in drawing.entities] == [
            (item.layer, item.color) for item in saved.entities
        ]
        raw = dxf.read_bytes()
        assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
        imported = await call("import_dxf", path=str(dxf), source_unit="mm", **guard(reopened))
        assert imported["entity_counts"] == {"POLYLINE": 1434, "CIRCLE": 4}
        rerendered = await call("measure_bounds", document_id=imported["document_id"])
        assert rerendered["bounds"] == bounds["bounds"]

    assert sha256(source.read_bytes()).hexdigest() == source_hash
    return {"source_sha256": source_hash, "selection_by_box": selected["count"],
            "copy_undo_redo": counts, "bounds_mm": bounds["bounds"], "mcp_tools": tools,
            "reopened_count": reopened["entity_count"], "dxf_reopened_count": imported["entity_count"],
            "artifacts": {path.name: sha256(path.read_bytes()).hexdigest() for path in (project, dxf)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    workspace, output = args.workspace.resolve(), args.out.resolve()
    if not output.is_relative_to(workspace) or output == workspace:
        parser.error("output must be a subdirectory of the workspace")
    source = workspace / "竹.dxf"
    source_hash = sha256(source.read_bytes()).hexdigest()
    output.mkdir(parents=True, exist_ok=False)
    app = QApplication([])
    window = WorkbenchWindow(output)
    bridge = LocalCommandServer(window.commands, output, parent=window)
    try:
        window.show()
        window.load_dxf(source, window.commands.guard(), "mm")
        app.processEvents()
        view = window.canvas
        rect = view.mapFromScene(view.scene().itemsBoundingRect()).boundingRect().adjusted(-6, -6, 6, 6)
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=rect.topLeft())
        QTest.mouseMove(view.viewport(), rect.bottomRight())
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=rect.bottomRight())
        assert len(window.commands.document.selection) == 719, "Canvas box selection must precede MCP copy"
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(lambda: asyncio.run(check(output, source, source_hash)))
            timer = QTimer()
            timer.timeout.connect(lambda: app.quit() if future.done() else None)
            timer.start(20)
            app.exec()
            timer.stop()
            result = future.result()
    finally:
        bridge.close()
    report = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    (output / "结果.json").write_text(report, encoding="utf-8")
    print(report, end="")


if __name__ == "__main__":
    main()
