"""Compose independent width-span inspections against one current document."""

from collections.abc import Callable

from .document import WorkbenchError
from .line_depth_profile import MAX_DEPTH_ANCHORS, _xy
from .mixed_v_groove_width import cone_parameters
from .mixed_v_groove_width_span import width_span
from .part_measurements import MAX_ENTITY_ID_LENGTH

MAX_WIDTH_BATCH_CASES = 8


def width_cases(cases: list[dict], work_origin_mm, cone: dict) -> list[dict]:
    _xy(work_origin_mm, "共用工件原点")
    cone_parameters(cone)
    if type(cases) is not list or not 1 <= len(cases) <= MAX_WIDTH_BATCH_CASES:
        raise WorkbenchError("INVALID_V_GROOVE_WIDTH_BATCH", f"请提供 1 至 {MAX_WIDTH_BATCH_CASES} 条独立线稿。")
    seen = set()
    clean = []
    for index, case in enumerate(cases, 1):
        try:
            if type(case) is not dict or case.keys() != {"entity_id", "anchors", "span"}:
                raise WorkbenchError("INVALID_V_GROOVE_WIDTH_BATCH", "每条线稿只接受对象 ID、深度锚点和一个区间。")
            entity_id = case["entity_id"]
            if type(entity_id) is not str or not 1 <= len(entity_id) <= MAX_ENTITY_ID_LENGTH:
                raise WorkbenchError("INVALID_ARGUMENT", "需要有效长度的稳定对象 ID。")
            if entity_id in seen:
                raise WorkbenchError("DUPLICATE_V_GROOVE_WIDTH_ENTITY", "同一批内每个对象只可出现一次。")
            anchors = case["anchors"]
            if type(anchors) is not list or not 2 <= len(anchors) <= MAX_DEPTH_ANCHORS:
                raise WorkbenchError("INVALID_DEPTH_PROFILE", f"请提供 2 至 {MAX_DEPTH_ANCHORS} 个深度锚点。")
            span = width_span(case["span"], cone)
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"第 {index} 条线稿：{error}") from error
        seen.add(entity_id)
        clean.append({"entity_id": entity_id, "anchors": anchors, "span": span})
    return clean


def check_batch(cases: list[dict], evaluate: Callable[[dict], dict]) -> dict:
    results = []
    counts = {"within": 0, "outside": 0, "numeric_boundary": 0}
    for index, case in enumerate(cases, 1):
        try:
            report = evaluate(case)
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"第 {index} 条线稿：{error}") from error
        counts[report["decision"]] += 1
        results.append({"case_index": index, "entity_id": case["entity_id"], "report": report})
    first = results[0]["report"]
    return {
        "scope": "offline_independent_mixed_trace_ideal_v_groove_width_batch_only",
        "document_id": first["document_id"], "revision": first["revision"], "units": first["units"],
        "work_origin_mm": first["work_origin_mm"], "cone": first["cone"], "machine_acceptance": "not_assessed",
        "cross_trace_interactions": "not_assessed",
        "decision": "outside" if counts["outside"] else "numeric_boundary" if counts["numeric_boundary"] else "within",
        "case_counts": counts, "cases": results,
    }
