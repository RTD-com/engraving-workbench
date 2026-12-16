"""The current saved v20-only adapter for the common independent point table."""

from . import relief_job, relief_rough_ball_playback
from .rectangular_island_probe_panel import _STATES
from .relief_two_tool_probe_panel import TwoToolProbePanel


class RoughBallProbePanel(TwoToolProbePanel):
    prefix = "reliefRoughBallProbe"
    phase_labels = {"rough": "平底粗相", "finish": "球头精相"}
    max_points = relief_rough_ball_playback.MAX_POINTS
    page_size = 16
    frame_steps = True
    header = ("工件 XY (mm)", "平底粗相 · 状态 / 名义 Z 上界 (mm)", "粗相 · 首触 / 末降",
              "球头精相 · 状态 / 名义 Z 范围 (mm)", "精相 · 首触 / 末降")
    prompt = "复核两相共用的已填样点"
    empty_source = "先完整读取当前已存的平底粗与球头精两相。试算和待确认重算不能作为样点来源。"

    def _accepted_source(self, saved):
        return (type(saved) is relief_job.SavedRoughBallReliefSnapshot
                and saved.scope == relief_job.ROUGH_BALL_SAVED_SCOPE)

    def _frame_source(self, saved):
        return saved.preview.operands[0].source

    def _source_note(self):
        return ("分别从原料顶计算，不累计。平底只给名义上界；球面给名义上下界。"
                "虚拟横移和抬刀不计，不代表真实材料、连续覆盖或设备验证。")

    def _compute_snapshot(self, saved, points):
        return self._commands._relief_playback_rough_ball_snapshot(
            saved.operation_id, {"points_work_mm": points}, saved.plan_hash, reviewed=saved, **self._guard)

    def _bound_snapshot(self, snapshot, saved, points):
        return (type(snapshot) is relief_rough_ball_playback.RoughBallPlaybackSnapshot
                and snapshot.source is saved and snapshot.points_work_mm == tuple(map(tuple, points)))

    def _point_text(self, point):
        status = _STATES[point["status"]]
        lower, upper = point["nominal_z_lower_mm"], point["nominal_z_upper_mm"]
        return f"{status} / 上界 {upper}" if lower is None else f"{status} / [{lower}, {upper}]"
