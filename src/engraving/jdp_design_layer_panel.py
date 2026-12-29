"""Mouse-accessible review of one named original layer; never an import-by-default."""

import json
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QInputDialog

from .document import WorkbenchError

_PAGE = 32
_NAMES = {"group": "分组", "composite": "组合曲线", "round": "圆或弧",
          "relief_reference": "浮雕参考", "stored_path_reference": "已存路径参考"}


def _pick(window, title, prompt, read, label, digest=None):
    offset = 0
    while True:
        result = read(offset, digest)
        digest = result["source_sha256"]
        # Prefix ordinal separately; layer names may contain navigation labels.
        choices = {f"{offset + n}.  {label(row)}": row for n, row in enumerate(result["rows"])}
        if not choices and not offset:
            return None, digest
        options = list(choices)
        if offset:
            options.append("上一页")
        if result["next_offset"] is not None:
            options.append("下一页")
        chosen, ok = QInputDialog.getItem(window, title, prompt, options, 0, False)
        if not ok:
            return None, digest
        if chosen in choices:
            return choices[chosen], digest
        offset = offset - _PAGE if chosen == "上一页" else result["next_offset"]


def _layer(window, source):
    return _pick(window, "JDP 来源图层", "选择原工程图层（取消不改变工程）",
                 lambda o, h: window.commands.inspect_jdp_sections(
                     source, review_layers=True, offset=o, limit=_PAGE, source_sha256=h),
                 lambda row: f"{row['layer']} · 顶层 {row['top_level_objects']}"
                             + (" · 隐藏" if not row['visible'] else "")
                             + (" · 锁定" if row['locked'] else ""))


def import_design_layer(window):
    selected = window._choose_replacement("只导入一个 JDP 设计层", "JDP (*.jdp)")
    if not selected:
        return
    source, guard = selected
    before = window._file_context()
    try:
        row, digest = _layer(window, source)
        if row is None:
            return
        window._check_file_context(before)
        info = window._apply_file_read(window.commands.import_jdp_design_only, source, guard,
                                       layer=row["layer"], source_sha256=digest)["jdp_import"]
        window.status.setText(f"仅导入图层 {info['selected_layer']}：{info['imported_planar_count']} 个二维对象；"
                              f"其他层 {info['omitted_other_planar_count']} 个二维记录未导入，未核验其几何。")
    except WorkbenchError as error:
        window.show_error(error)


def browse_design_layers(window):
    filename, _ = QFileDialog.getOpenFileName(window, "按层核对 JDP 原始对象", str(window.workspace), "JDP (*.jdp)")
    if not filename:
        return
    source = Path(filename)
    try:
        layer, digest = _layer(window, source)
        if layer is None:
            return
        address = []
        def read(offset, identity):
            return window.commands.inspect_jdp_sections(source, review_layers=True, layer=layer["layer"],
                index_path=address, offset=offset, limit=_PAGE, source_sha256=identity)

        while True:
            where = "/".join(map(str, address)) or "顶层"
            row, _ = _pick(window, "JDP 逐层核对", f"{layer['layer']} [{where}]，取消返回上一级",
                           read, lambda r: f"{_NAMES[r['role']]} · 0x{r['object_offset']:X}", digest)
            if row is None:
                if not address:
                    return
                address.pop()
                continue
            address = row["index_path"]
            if row["role"] == "group":
                continue
            # The curve evidence reader accepts at most 512 segments. Capture the
            # selected frame once and paginate the frozen rows, not a reopened file.
            report = window.commands.inspect_jdp_sections(source, review_layers=True, layer=layer["layer"],
                index_path=address, offset=0, limit=512, source_sha256=digest)
            rows = report.pop("rows", None)
            if rows is None:
                pages = [report]
            else:
                pages = [{**report, "offset": i, "next_offset": i + _PAGE if i + _PAGE < len(rows) else None,
                          "rows": rows[i:i + _PAGE]} for i in range(0, len(rows), _PAGE)] or [report]

            def render(page):
                return ("只读原记录；局部可读不表示父对象、整图或加工可用。\n" +
                        json.dumps(pages[page], ensure_ascii=False, indent=2))
            window._jdp_read_only_report(source, "JDP 原始对象", render(0), prefix="jdpDesignRecord",
                                          page_count=len(pages), render_page=render)
            return
    except WorkbenchError as error:
        window.show_error(error)
