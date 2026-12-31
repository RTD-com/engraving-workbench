"""Desktop confirmation for an already loaded grid's design reference, not work zero."""

from decimal import Decimal

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton
from shiboken6 import isValid

from .cam import canonical_digest
from .document import WorkbenchError
from .engraving_recipe_pair_preset import valid_draft_id, valid_record_hash
from .height_design_panel import _grid_form
from .height_grid import DESIGN_Z
from .height_grid_datum import SCOPE, source_record
from .relief_finishing_panel import _FormVisibility, _strict_mm, _text

MENU_TITLE = "声明浮雕网格设计 Z 基准…"
DIALOG_TITLE = "已载入浮雕网格的设计 Z 基准"
_PREFIX = "heightGridDatum"
_BASES = {"operator_confirmed": "操作者确认", "drawing_reviewed": "已核对设计图"}
_ADVISORY_FIELDS = {"plan_hash", "expires_in_seconds", "sample_values_changed", "work_zero_changed",
                    "motion_generated", "writes_files", "basis_recorded_in_project", "meaning"}


def _coordinate_text(values):
    return ", ".join(map(str, values))


def _mm(text):
    value = _strict_mm(text, "设计 Z 基准")
    exact = Decimal(text)
    if exact == exact.to_integral_value() and Decimal(value) != exact:
        raise ValueError("设计 Z 基准的整数值不能在当前坐标表示中丢失精度。")
    return value


def _preview_view(report, grid, guard, value, basis):
    before = {key: grid[key] for key in ("z_basis", "z_datum_mm")}
    after = {"z_basis": DESIGN_Z, "z_datum_mm": value}
    try:
        sampling = report["unchanged_sampling"]
        limits = sampling["before"]
        operations = report["dependent_relief_operation_ids"]
        if (report["scope"] != SCOPE or report["document_id"] != guard["document_id"]
                or report["revision"] != guard["expected_revision"] or report["grid_id"] != grid["id"]
                or report["grid_name"] != grid["name"] or report["basis"] != basis
                or report["desktop_confirmation_required"] is not True or report["source_record"] != source_record(grid)
                or report["design_datum_before"] != before or report["design_datum_after"] != after
                or report["would_change"] is not (before != after) or limits != sampling["after"]
                or any(limits[key] != grid[key] for key in ("nx", "ny", "sample_count", "origin_xy_mm", "pitch_xy_mm",
                                                          "last_xy_mm", "z_range_mm", "color_layout", "color_marker_raw"))
                or type(operations) is not list or any(type(key) is not str or not key for key in operations)
                or not valid_draft_id(report["preview_id"]) or not valid_record_hash(report["plan_hash"])
                or canonical_digest({key: value for key, value in report.items() if key not in _ADVISORY_FIELDS})
                    != report["plan_hash"]
                or not valid_record_hash(sampling["elevations_sha256"])
                or (sampling["color_triplets_sha256"] is not None
                    and not valid_record_hash(sampling["color_triplets_sha256"]))
                or any(report.get(key) is not False for key in ("sample_values_changed", "work_zero_changed",
                                                                "writes_files", "motion_generated"))):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise WorkbenchError("PREVIEW_MISMATCH", "设计基准预览不属于当前网格与明确输入。") from error
    original = "未声明" if before["z_datum_mm"] is None else f"{before['z_datum_mm']} mm"
    text = (f"{grid['name']} · 网格 ID {grid['id']}（不变）\n"
            f"设计 Z 基准：{original} → {after['z_datum_mm']} mm · 依据：{_BASES[basis]}\n"
            f"原图纸 XY ({_coordinate_text(limits['origin_xy_mm'])}) 至 "
            f"({_coordinate_text(limits['last_xy_mm'])}) mm；"
            f"间距 ({_coordinate_text(limits['pitch_xy_mm'])}) mm（不变）\n"
            f"原采样高程 {_coordinate_text(limits['z_range_mm'])} mm；"
            f"共 {limits['sample_count']} 点，高程与色样不变。\n"
            f"引用此网格的已存工序：{len(operations)} 道。"
            + ("改值会使旧绑定过期；同值不新增修改。" if report["would_change"] else "数值已相同，不新增修改。"))
    origin = (report["source_record"]["origin"] or {})
    source = origin.get("import_id") or ("工程内创作" if origin.get("kind") == "authored" else "未记录")
    text += f"\n工程内来源身份：{source}；未读取外部文件。"
    if mapping := report["source_record"]["pixel_mapping"]:
        text += (f"\n原图像：{mapping['source_mode']}，从上到下；网格从下到上。"
                 f" 黑/白设计高度 {mapping['black_z_mm']} / {mapping['white_z_mm']} mm（不变）。")
    if operations:
        text += "\n" + "\n".join(operations)
    return ({key: report[key] for key in ("grid_id", "preview_id", "plan_hash")}, text)


def open_height_grid_datum(window):
    view = _grid_form(window, DIALOG_TITLE, explicit_picker_name=_PREFIX + "Grid")
    if view is None:
        return
    guard, dialog, layout, form, picker = view
    commands = window.commands
    document, context = commands.document, window._operation_context
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(660, 420)
    value = QLineEdit(objectName=_PREFIX + "Value")
    value.setMaxLength(80)
    value.setPlaceholderText("填写明确毫米值；零也请手填")
    basis = QComboBox(objectName=_PREFIX + "Basis")
    basis.setPlaceholderText("请明确选择设计基准依据")
    for key, label in _BASES.items():
        basis.addItem(label, key)
    basis.setCurrentIndex(-1)
    form.addRow("设计 Z 基准 (mm)", value)
    form.addRow("声明依据", basis)
    layout.addWidget(_text(_PREFIX + "Scope", "只声明设计参考，不改变样点。工件 Z=0 仍须在加工设置中另行声明料顶。"
                                             "确认只改工程内存，可撤销；须另用正常保存。"))
    details = QPlainTextEdit(objectName=_PREFIX + "Details", readOnly=True)
    details.setAccessibleName("新旧设计基准、原图纸坐标及受影响工序")
    details.setPlaceholderText("预览后可查看原高程、原 XY、网格 ID 及引用工序。")
    details.setMinimumHeight(90)
    layout.addWidget(details, 1)
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    buttons = QHBoxLayout()
    preview, confirm, cancel, close = (
        QPushButton(label, objectName=_PREFIX + name) for name, label in
        (("Preview", "预览声明"), ("Confirm", "确认设计基准"), ("Cancel", "取消预览"), ("Close", "关闭"))
    )
    receive = QPushButton("接收提案", objectName=_PREFIX + "Receive")
    receive.setToolTip("读取待核的设计基准提案，不修改工程")
    for button in (receive, preview, confirm, cancel, close):
        button.setAutoDefault(False)
        button.setDefault(False)
        buttons.addWidget(button)
    layout.addLayout(buttons)

    generation, pending, accepting = 0, None, None
    running = False
    widgets = (window, dialog, picker, value, basis, details, status, receive, preview, confirm, cancel, close)

    def active():
        return (all(isValid(widget) for widget in widgets) and window._form_is_current(dialog)
                and commands.document is document and commands.guard() == guard
                and dialog.isVisible() and window.isVisible() and not dialog.isMinimized() and not window.isMinimized())

    def owns_context():
        return (window._operation_form is dialog and window._operation_context == context
                and commands.document is document and commands.guard() == guard)

    def cancel_exact(token):
        if token is not None and commands.document is document and commands.guard() == guard:
            try:
                commands.confirm_height_grid_design_datum(**token, **guard, confirmed=False)
            except WorkbenchError:
                # A different client may already have its own newer preview.
                # Never clear an unrelated ticket or refresh a stale revision.
                pass

    def retire(*_):
        nonlocal generation, pending, accepting
        generation += 1
        ticket = pending if pending is not None else accepting
        pending = accepting = None
        cancel_exact(ticket)
        if all(isValid(widget) for widget in widgets):
            details.clear()
            status.clear()
            confirm.setEnabled(False)
            cancel.setEnabled(False)
            if window._operation_form is dialog and not owns_context():
                preview.setEnabled(False)
                status.setText("工程、版本或选区已变化，请关闭并重新打开此命令。")

    def sync():
        if all(isValid(widget) for widget in widgets):
            has_form = owns_context()
            receive.setEnabled(has_form and not running and pending is None)
            preview.setEnabled(has_form and not running and picker.currentData() is not None
                               and basis.currentData() in _BASES and bool(value.text().strip()))
            confirm.setEnabled(has_form and not running and pending is not None)
            cancel.setEnabled(has_form and not running and pending is not None)

    def changed_input(*_):
        retire()
        sync()

    def prepare():
        nonlocal pending, running
        if running or not preview.isEnabled() or not active():
            return
        retire()
        ticket = generation
        row, source = picker.currentData(), basis.currentData()
        running = True
        sync()
        try:
            datum = _mm(value.text().strip())
            report = commands.preview_height_grid_design_datum(row["id"], datum, source, submit_to_desktop=True, **guard)
            binding, text = _preview_view(report, row, guard, datum, source)
            if generation != ticket or not active():
                cancel_exact(binding)
                return
            pending = binding
            details.setPlainText(text)
            status.setText("请核对声明与工序影响，再另行确认或取消。")
        except (WorkbenchError, ValueError) as error:
            if generation == ticket and active():
                status.setText(f"{error.code}：{error}" if isinstance(error, WorkbenchError) else str(error))
        finally:
            running = False
            sync()

    def receive_proposal():
        nonlocal pending, running
        if running or pending is not None or not active():
            return
        running = True
        sync()
        try:
            report = commands._review_height_grid_datum_on_desktop()
            # Select the exact identity, never by label, filename, size or similar heights.
            index = next((i for i in range(picker.count()) if
                          (picker.itemData(i) or {}).get("id") == report["grid_id"]), -1)
            if index < 0:
                raise WorkbenchError("PREVIEW_MISMATCH", "本次没有同一工程网格，请重新打开。")
            datum, source = report["design_datum_after"]["z_datum_mm"], report["basis"]
            picker.setCurrentIndex(index)
            value.setText(str(datum))
            basis.setCurrentIndex(basis.findData(source))
            binding, text = _preview_view(report, picker.currentData(), guard, datum, source)
            if (not active() or picker.currentIndex() != index or value.text() != str(datum)
                    or basis.currentData() != source):
                cancel_exact(binding)
                return
            pending = binding
            details.setPlainText(text)
            status.setText("已接收。请核对网格、原始来源与新基准；未确认不会写入工程。")
        except (WorkbenchError, ValueError) as error:
            if active():
                status.setText(f"{error.code}：{error}" if isinstance(error, WorkbenchError) else str(error))
        finally:
            running = False
            sync()

    def apply():
        nonlocal pending, accepting, running
        if running or pending is None or not confirm.isEnabled() or not active():
            return
        binding = pending
        pending, accepting = None, binding
        running = True
        sync()
        try:
            result = commands.confirm_height_grid_design_datum(**binding, **guard, confirmed=True)
            if (type(result) is not dict or result.get("scope") != SCOPE or result.get("confirmed") is not True
                    or any(result.get(key) != value for key, value in binding.items())
                    or type(result.get("changed")) is not bool or result.get("document_id") != guard["document_id"]
                    or result.get("revision") != guard["expected_revision"] + int(result["changed"])):
                raise WorkbenchError("PREVIEW_MISMATCH", "未能核对本次确认结果，请重新查看当前工程。")
            if accepting is binding:
                accepting = None
            if (isValid(window) and isValid(dialog) and window._operation_form is dialog
                    and dialog.isVisible() and window.isVisible() and not dialog.isMinimized() and not window.isMinimized()
                    and commands.document is document
                    and commands.guard() == {"document_id": result["document_id"], "expected_revision": result["revision"]}):
                window.status.setText("已在工程内存声明设计 Z 基准，可撤销；请另行保存工程。" if result["changed"]
                                      else "设计 Z 基准没有变化，工程未修改。")
                dialog.accept()
        except WorkbenchError as error:
            if accepting is binding and active():
                retire()
                status.setText(f"{error.code}：{error}")
        finally:
            if accepting is binding:
                retire()
            running = False
            sync()

    dialog._repair_reset = retire
    visibility = _FormVisibility(dialog, window, retire)

    def detach(_):
        if isValid(window):
            window.removeEventFilter(visibility)
        if isValid(dialog):
            dialog.removeEventFilter(visibility)

    dialog.finished.connect(detach)
    dialog.preview_hidden.connect(retire)
    picker.currentIndexChanged.connect(changed_input)
    basis.currentIndexChanged.connect(changed_input)
    value.textChanged.connect(changed_input)
    receive.clicked.connect(receive_proposal)
    preview.clicked.connect(prepare)
    confirm.clicked.connect(apply)
    cancel.clicked.connect(changed_input)
    close.clicked.connect(dialog.reject)
    sync()
    dialog.open()
