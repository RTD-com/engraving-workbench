"""Two bounded, independent previews on one revision of the current drawing."""

from collections.abc import Callable

from .capsule_layer_workflow import validated_role_layer_names
from .document import WorkbenchError


CAPSULE_BATCH_COUNT = 2
CAPSULE_BATCH_LABEL_LIMIT = 64
CAPSULE_BATCH_JOB_KEYS = {"label", "role_layers", "work_origin_mm", "stock_bounds_mm", "safety_z_mm", "minimum_wall_mm",
         "minimum_mark_clearance_mm", "minimum_between_marks_mm", "engraving", "profile"}


def preview_capsule_layer_batch(jobs: list[dict], preview: Callable[..., dict]) -> list[dict]:
    if type(jobs) is not list or len(jobs) != CAPSULE_BATCH_COUNT:
        raise WorkbenchError("INVALID_ARGUMENT", "一次须明确提供两块木牌。")
    prepared = []
    labels = {}
    assigned_layers = {}

    def identify(index, label):
        return f"工件 {index}「{label}」"

    # Check both role maps before computing any geometry, including reuse
    # under alternate casing or in a different role on the other plaque.
    for index, job in enumerate(jobs, 1):
        if type(job) is not dict or job.keys() != CAPSULE_BATCH_JOB_KEYS:
            raise WorkbenchError("INVALID_ARGUMENT", f"工件 {index} 须提供标签、四个角色图层及完整预览参数。")
        label = job["label"]
        if (type(label) is not str or not 1 <= len(label) <= CAPSULE_BATCH_LABEL_LIMIT
                or label.strip() != label or not label.isprintable()):
            raise WorkbenchError("INVALID_ARGUMENT", f"工件 {index} 的标签须为 1–64 个可显示字符，首尾不能留空。")
        prefix = identify(index, label)
        normalized = label.casefold()
        if normalized in labels:
            raise WorkbenchError("CAPSULE_BATCH_LABEL_DUPLICATE", f"{prefix}与{labels[normalized]}的标签重复。")
        labels[normalized] = prefix
        try:
            layers = validated_role_layer_names(job["role_layers"])
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"{prefix}：{error}") from error
        for key, role in layers.items():
            if key in assigned_layers:
                previous, previous_role = assigned_layers[key]
                raise WorkbenchError("CAPSULE_BATCH_LAYER_REUSED",
                                     f"{prefix}的{role}图层与{previous}的{previous_role}图层重复。")
            assigned_layers[key] = (prefix, role)
        prepared.append((label, prefix, {k: v for k, v in job.items() if k != "label"}))

    results = []
    for label, prefix, args in prepared:
        try:
            result = preview(**args)
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"{prefix}：{error}") from error
        results.append({"label": label, "preview": result})
    return results
