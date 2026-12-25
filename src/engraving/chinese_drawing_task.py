"""Restricted Chinese authoring syntax over the independent memory-only batch workflow."""

from fractions import Fraction
from re import compile

from . import drawing_batch, edit_transaction, selection_candidates
from .document import WorkbenchError

SCOPE = "memory_only_chinese_drawing_task_v1"
MAX_TASK_CHARS = 3072
_LAYER = r"图层「(?P<layer>[^「」；。]+)」"
_DECIMAL = r"[+-]?(?:[0-9]{1,13}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})"


def _point(prefix):
    return (rf" *X *(?P<{prefix}x>{_DECIMAL}) *毫米 *，"
            rf" *Y *(?P<{prefix}y>{_DECIMAL}) *毫米")


_LINE = compile(rf"在{_LAYER}画直线， *起点{_point('s')}， *终点{_point('e')}")
_CIRCLE = compile(rf"在{_LAYER}画圆， *圆心{_point('c')}， *半径 *(?P<radius>{_DECIMAL}) *毫米")


def _error(index, text):
    return WorkbenchError("INVALID_CHINESE_DRAWING_TASK", f"第 {index + 1} 项：{text}")


def _matches_requested(actual, intended):
    if not intended:
        return not actual
    if not actual or (actual > 0) != (intended > 0):
        return False
    return abs(actual - intended) <= min(Fraction(1, 10**9), abs(intended) / 10**6)


def _number(text, index):
    exact = Fraction(text)
    if abs(exact) > edit_transaction.MAX_XY_MM:
        raise _error(index, "毫米值越过批绘制范围。")
    value = float(exact)
    if not _matches_requested(Fraction(value), exact):
        raise _error(index, "毫米值转换后失精，不能按原请求绘制。")
    return exact, value if value != 0 else 0.0


def parse(task):
    if type(task) is not str or not 1 <= len(task) <= MAX_TASK_CHARS or not task.isprintable():
        raise WorkbenchError("INVALID_CHINESE_DRAWING_TASK", "请输入有限长度的单行绘制任务，不含控制字符。")
    clauses = task.strip(" ").removesuffix("。").split("；")
    if not 1 <= len(clauses) <= drawing_batch.MAX_ITEMS:
        raise WorkbenchError("INVALID_CHINESE_DRAWING_TASK", "请用中文分号分隔 1 至 12 个完整绘制步骤。")
    items = []
    for i, clause in enumerate(clauses):
        text = clause.strip(" ")
        line = _LINE.fullmatch(text)
        match = line or _CIRCLE.fullmatch(text)
        if match is None:
            raise _error(i, "只接受明确图层与毫米参数的画直线或画圆句式；不能夹带已有对象编辑。")
        layer = match["layer"]
        if not layer.strip() or len(layer) > selection_candidates.MAX_LAYER_CHARS:
            raise _error(i, "须写明有效的现有图层名称。")

        def xy(prefix):
            a, b = (_number(match[prefix + ch], i) for ch in "xy")
            return (a[0], b[0]), [a[1], b[1]]

        if line:
            exact_start, start = xy("s")
            exact_end, end = xy("e")
            for a, b, xa, xb in zip(start, end, exact_start, exact_end, strict=True):
                if not _matches_requested(Fraction(b) - Fraction(a), xb - xa):
                    raise _error(i, "直线的实际轴向差值失精、消失或变向。")
            items.append({"kind": "line", "layer": layer, "start_mm": start, "end_mm": end})
        else:
            _, center = xy("c")
            radius, value = _number(match["radius"], i)
            if radius <= 0:
                raise _error(i, "圆半径必须为正。")
            items.append({"kind": "circle", "layer": layer, "center_mm": center, "radius_mm": value})
    return items


class Workflow:
    def __init__(self):
        # Separate ownership and digest domain: ordinary drawing, Chinese editing
        # and Chinese drawing cannot accept or read each other's tickets/results.
        self._batch = drawing_batch.Workflow(scope=SCOPE)

    def invalidate(self, document):
        self._batch.invalidate(document)

    def preview_current(self, document, snapshot):
        return self._batch.preview_current(document, snapshot["preview_id"], snapshot["plan_hash"])

    def dismiss(self, snapshot):
        self._batch.dismiss(snapshot["preview_id"], snapshot["plan_hash"])

    def preview(self, commands, task, document_id, expected_revision):
        doc = commands._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        epoch = doc.selection_epoch
        self._batch.discard_preview()
        items = parse(task)
        if drawing.entities or drawing.height_grids:
            raise WorkbenchError("CHINESE_DRAWING_NEEDS_BLANK_DOCUMENT", "此入口只从空白图纸绘制，不会替换或覆盖现有设计。")
        if (commands._candidate_context(document_id, expected_revision, epoch) is not doc
                or doc.drawing is not drawing):
            raise WorkbenchError("STALE_DRAWING_BATCH", "开始试算前原空白图纸或选区已变化。")
        return self._batch.preview(commands, items, document_id, expected_revision, source_task=task)

    def confirm(self, commands, preview_id, plan_hash, document_id, expected_revision, expected_selection_epoch, confirmed):
        return self._batch.confirm(commands, preview_id, plan_hash, document_id, expected_revision,
                                   expected_selection_epoch, confirmed)

    def read(self, commands, result_id, result_hash, document_id, expected_revision, expected_selection_epoch):
        return self._batch.read(commands, result_id, result_hash, document_id, expected_revision, expected_selection_epoch)
