"""Shared explicit lane bindings and original cut actions for paired S22 nominal probes."""

from . import engraving_intent, engraving_recipe_pair_preset, planar_playback, toolpath_model
from .document import WorkbenchError

MAX_POINTS_PER_LANE = 16
MAX_REPORT_BYTES = 256 * 1024
LANE_IDENTITY_FIELDS = ("operation_index", "operation_id", "model_hash", "entity_ids", "frame")
_LANE_FIELDS = {*LANE_IDENTITY_FIELDS, "points_work_xy_mm"}
_FRAME_FIELDS = {"frame_id", "origin_drawing_xy_mm", "xy_axes", "z_zero"}
_INDEX_FIELDS = ("first_contact_action_index", "last_lowering_action_index")


def _invalid(message):
    return WorkbenchError("INVALID_ARGUMENT", message)


def _mismatch(message):
    return WorkbenchError("PREVIEW_MISMATCH", message)


def _id(value):
    return type(value) is str and 1 <= len(value) <= 128


def requests(lanes):
    """Detach two strictly ordered, explicit point lists from the caller."""
    if type(lanes) is not list or len(lanes) != 2:
        raise _invalid("须明确按已核原顺序提供两道各自的工件样点。")
    result = []
    for index, row in enumerate(lanes):
        if (type(row) is not dict or row.keys() != _LANE_FIELDS or type(row["operation_index"]) is not int
                or row["operation_index"] != index or not _id(row["operation_id"])
                or not engraving_recipe_pair_preset.valid_record_hash(row["model_hash"])):
            raise _invalid("两道样点须按零起原顺序、原实际工序 ID 和完整模型摘要分别给定。")
        ids, frame = row["entity_ids"], row["frame"]
        if (type(ids) is not list or not 1 <= len(ids) <= engraving_intent.MAX_ASSIGNMENTS or not all(map(_id, ids))
                or len(set(ids)) != len(ids)):
            raise _invalid(f"第 {index+1} 道须明确给出按原顺序的不同原对象 ID。")
        if (type(frame) is not dict or frame.keys() != _FRAME_FIELDS or not _id(frame["frame_id"])
                or frame["xy_axes"] != "drawing_xy_aligned" or frame["z_zero"] != "stock_top"):
            raise _invalid(f"第 {index+1} 道须明确提供原工件系、图纸毫米原点、同向 XY 与料顶 Z=0。")
        try:
            origin, = planar_playback.probe_coordinates([frame["origin_drawing_xy_mm"]], max_count=1, exact=True)
            points = planar_playback.probe_coordinates(row["points_work_xy_mm"], max_count=MAX_POINTS_PER_LANE, exact=True)
        except WorkbenchError as error:
            raise _invalid(f"第 {index+1} 道的工件系或样点无效：{error}") from error
        result.append(row | {"entity_ids": list(ids), "frame": frame | {"origin_drawing_xy_mm": list(origin)},
                             "points_work_xy_mm": points})
    return tuple(result)


def witness_actions(operation, frames, entities, *, motions=("cut",)):
    indices = {sample[key] for frame in frames for sample in frame["samples"]
               for key in _INDEX_FIELDS if sample[key] is not None}
    actions = []
    original = set(entities)
    for index in sorted(indices):
        if not 0 <= index < len(operation.steps):
            raise _mismatch("样点见证动作超出本道真实范围。")
        step = operation.steps[index]
        if not isinstance(step, toolpath_model.Motion) or step.motion not in motions or step.entity_id not in original:
            raise _mismatch("样点证据不能引用虚拟动作或其它道的原对象。")
        actions.append({"index": index, **step.as_dict()})
    return actions
