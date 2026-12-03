"""One window's image-trace jobs, review state, and guarded CAD publication."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import dist, isfinite
from pathlib import Path
from threading import Event
from uuid import uuid4
import logging

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from .document import WorkbenchError
from .image_trace import TracePath, TraceSettings, fit_paths, reconnect_paths, trace_centerlines
from .raster import build_calibration, load_raster


ROLES = ("body", "annotation", "ignored")
LOG = logging.getLogger(__name__)


@dataclass(slots=True)
class TraceJob:
    id: str
    path: Path
    guard: dict
    settings: TraceSettings
    options: dict
    cancelled: Event = field(default_factory=Event)
    status: str = "processing"
    review_revision: int = 0
    source: object = None
    calibration: object = None
    paths: dict = field(default_factory=dict)
    roles: dict = field(default_factory=dict)
    issues: tuple = ()
    checks: list = field(default_factory=list)
    threshold: int | None = None
    error: WorkbenchError | None = None
    applied: dict | None = None
    maximum_fit_mm: float | None = None
    p95_fit_mm: float | None = None

    def world(self, pixel):
        return self.calibration.to_world(pixel) if self.calibration else (pixel[0], -pixel[1])

    def pixel(self, world):
        return self.calibration.to_pixel(world) if self.calibration else (world[0], -world[1])


class _JobSignals(QObject):
    finished = Signal(str, str, object, object)


class _Worker(QRunnable):
    def __init__(self, job_id, stage, work):
        super().__init__()
        self.job_id = job_id
        self.stage = stage
        self.work = work
        self.signals = _JobSignals()

    @Slot()
    def run(self):
        result = error = None
        try:
            result = self.work()
        except WorkbenchError as exc:
            error = exc
        except Exception as exc:
            LOG.exception("Image trace failed during %s", self.stage)
            error = WorkbenchError("TRACE_FAILED", f"图片描线失败。{exc}")
        self.signals.finished.emit(self.job_id, self.stage, result, error)


def _settings(options):
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise WorkbenchError("INVALID_TRACE", "描线参数应为对象。")
    allowed = {"roi", "threshold", "invert", "calibration", "checks", "tolerance_px"}
    if set(options) - allowed:
        raise WorkbenchError("INVALID_TRACE", "存在未知的描线参数。")
    tolerance = options.get("tolerance_px", 0.85)
    if type(tolerance) not in (int, float) or not isfinite(tolerance) or tolerance <= 0:
        raise WorkbenchError("INVALID_TRACE", "拟合容差需为正的像素数。")
    return options.copy(), TraceSettings(
        roi=options.get("roi"), threshold=options.get("threshold"), invert=options.get("invert", False),
    )


def measure_check(calibration, check, image_size):
    if not isinstance(check, dict) or set(check) - {"label", "p0_px", "p1_px", "length_mm"}:
        raise WorkbenchError("INVALID_CALIBRATION", "独立尺寸需有两点、长度及可选名称。")
    try:
        p0, p1, length = check["p0_px"], check["p1_px"], check["length_mm"]
        build_calibration(p0, p1, length, image_size=image_size)
    except KeyError as error:
        raise WorkbenchError("INVALID_CALIBRATION", "独立尺寸缺少两点或长度。") from error
    measured = dist(calibration.to_world(p0), calibration.to_world(p1))
    return {"label": str(check.get("label", "独立尺寸")), "length_mm": length,
            "measured_mm": measured, "error_mm": abs(measured - length)}


def fit_reviewed_paths(paths, roles, calibration, tolerance_px, cancelled):
    paths = tuple(paths)
    items = []
    max_deviation = 0.0
    p95_deviation = 0.0
    node_roles = defaultdict(set)
    node_pixels = defaultdict(set)
    for path in paths:
        role = roles[path.id]
        if role == "ignored":
            continue
        endpoints = [(path.start_node, path.points_px[0])]
        if not path.closed:
            endpoints.append((path.end_node, path.points_px[-1]))
        for node, pixel in endpoints:
            if node is not None:
                node_roles[node].add(role)
                node_pixels[node].add(pixel)
    shared = {pixel for node, kinds in node_roles.items() if len(kinds) > 1 for pixel in node_pixels[node]}
    for role in ROLES[:2]:
        confirmed = reconnect_paths(tuple(path for path in paths if roles[path.id] == role))
        result = fit_paths(confirmed, calibration, tolerance_px * calibration.mm_per_px,
                           cancelled=cancelled, anchors_px=shared)
        for fitted in result.paths:
            items.extend((role, geometry) for geometry in fitted.geometries)
            max_deviation = max(max_deviation, fitted.max_deviation_mm)
            p95_deviation = max(p95_deviation, fitted.p95_deviation_mm)
    return tuple(items), max_deviation, p95_deviation


class TraceSession(QObject):
    changed = Signal()

    def __init__(self, commands, parent=None):
        super().__init__(parent)
        self.commands = commands
        self.job: TraceJob | None = None
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)

    def _check_guard(self, document_id, expected_revision):
        requested = {"document_id": document_id, "expected_revision": expected_revision}
        if type(expected_revision) is not int or self.commands.guard() != requested:
            raise WorkbenchError("STALE_DOCUMENT", "图纸或版本已变更，请重新运行描线。")
        return requested

    def _lookup(self, job_id):
        if self.job is None or self.job.id != job_id:
            raise WorkbenchError("UNKNOWN_TRACE_JOB", "描线作业不存在或已换图。")
        return self.job

    def _submit(self, job, stage, action):
        worker = _Worker(job.id, stage, action)
        worker.signals.finished.connect(self._finished)
        self.pool.start(worker)

    def start_image_trace(self, path, document_id, expected_revision, settings=None):
        guard = self._check_guard(document_id, expected_revision)
        options, tracing = _settings(settings)
        source_path = Path(path)
        if self.job:
            self.job.cancelled.set()
        self.pool.clear()
        job = self.job = TraceJob(uuid4().hex, source_path, guard, tracing, options)

        def decode():
            source = load_raster(source_path)
            image_size = (source.width, source.height)
            calibration = None
            if options.get("calibration") is not None:
                config = options["calibration"]
                if not isinstance(config, dict):
                    raise WorkbenchError("INVALID_CALIBRATION", "标定参数应为对象。")
                try:
                    calibration = build_calibration(image_size=image_size, **config)
                except TypeError as error:
                    raise WorkbenchError("INVALID_CALIBRATION", "标定点、长度或方向参数不完整。") from error
            checks = options.get("checks", [])
            if not isinstance(checks, list) or (checks and calibration is None):
                raise WorkbenchError("INVALID_CALIBRATION", "核对尺寸前请先标定。")
            measured = [measure_check(calibration, entry, image_size) for entry in checks]
            return source, calibration, measured

        self._submit(job, "load", decode)
        self.changed.emit()
        return self.get_image_trace(job.id)

    def refresh_document(self):
        job = self.job
        if (job and job.status in {"processing", "loaded", "review", "applying"} and
                self.commands.guard() != job.guard):
            job.cancelled.set()
            job.status = "stale"
            self.changed.emit()

    def cancel(self):
        job = self.job
        if job and job.status in {"processing", "loaded", "review", "applying"}:
            job.cancelled.set()
            self.pool.clear()
            job.status = "cancelled"
            self.changed.emit()

    def close(self):
        self.cancel()
        self.pool.waitForDone(2500)

    @Slot(str, str, object, object)
    def _finished(self, job_id, stage, result, error):
        job = self.job
        if job is None or job.id != job_id or job.cancelled.is_set():
            return
        self.refresh_document()
        if job.status == "stale":
            return
        if error is not None:
            job.error = error
            if stage == "load":
                job.status = "failed"
            elif stage == "trace":
                job.status = "loaded"
            else:
                job.status = "review"
        elif stage == "load":
            job.source, job.calibration, job.checks = result
            self._submit(job, "trace", lambda: trace_centerlines(
                job.source, job.settings, cancelled=job.cancelled.is_set,
            ))
        elif stage == "trace":
            job.paths = {path.id: path for path in result.paths}
            job.roles = dict.fromkeys(job.paths, "body")
            job.issues = result.issues
            job.threshold = result.threshold
            job.status = "review"
        else:
            items, job.maximum_fit_mm, job.p95_fit_mm = result
            try:
                # Publication refreshes the window synchronously with a new revision.
                job.status = "applied"
                job.applied = self.commands.commit_image_trace(items, **job.guard)
            except WorkbenchError as exc:
                job.error = exc
                job.status = "review"
        self.changed.emit()

    def _review(self, *, allow_loaded=False):
        job = self.job
        if job is None or (job.status != "review" and not (allow_loaded and job.status == "loaded")):
            raise WorkbenchError("TRACE_NOT_READY", "先生成待复核的描线结果。")
        self._check_guard(**job.guard)
        return job

    def calibrate(self, p0, p1, length_mm, *, origin_mm=(0.0, 0.0), target_angle_deg=None):
        job = self._review(allow_loaded=True)
        config = {"p0_px": p0, "p1_px": p1, "length_mm": length_mm,
                  "origin_mm": origin_mm, "target_angle_deg": target_angle_deg}
        job.calibration = build_calibration(image_size=(job.source.width, job.source.height), **config)
        job.options["calibration"] = config
        job.checks.clear()
        job.options.pop("checks", None)
        job.review_revision += 1
        self.changed.emit()

    def add_check(self, p0, p1, length_mm):
        job = self._review(allow_loaded=True)
        if job.calibration is None:
            raise WorkbenchError("INVALID_CALIBRATION", "核对尺寸前请先标定。")
        check = {"label": f"复核尺寸 {len(job.checks) + 1}", "p0_px": p0, "p1_px": p1, "length_mm": length_mm}
        result = measure_check(job.calibration, check, (job.source.width, job.source.height))
        job.checks.append(result)
        job.options.setdefault("checks", []).append(check)
        job.review_revision += 1
        self.changed.emit()
        return result

    @staticmethod
    def _validate_roles(job, roles):
        if not isinstance(roles, dict) or any(
            path_id not in job.paths or role not in ROLES for path_id, role in roles.items()
        ):
            raise WorkbenchError("INVALID_TRACE_ROLE", "路径或图层角色无效。")

    def change_roles(self, roles):
        job = self._review()
        self._validate_roles(job, roles)
        job.roles.update(roles)
        job.review_revision += 1
        self.changed.emit()

    def split(self, path_id, point_px):
        job = self._review()
        path = job.paths[path_id]
        points = path.points_px
        if path.closed:
            index = min(range(len(points)), key=lambda i: dist(points[i], point_px))
            node = f"review_{uuid4().hex}"
            job.paths[path_id] = replace(path, points_px=points[index:] + points[:index + 1],
                                         closed=False, start_node=node, end_node=node)
        else:
            if len(points) < 3:
                raise WorkbenchError("INVALID_TRACE_EDIT", "这条路径没有可分段的中间点。")
            index = min(range(1, len(points) - 1), key=lambda i: dist(points[i], point_px))
            added = f"review_{uuid4().hex}"
            job.paths[path_id] = replace(path, points_px=points[:index + 1], end_node=added)
            job.paths[added] = TracePath(added, points[index:], False, added, path.end_node)
            job.roles[added] = job.roles[path_id]
        job.review_revision += 1
        self.changed.emit()

    def connect_ends(self, first, second):
        job = self._review()
        path_a, use_start_a = first
        path_b, use_start_b = second
        a, b = job.paths[path_a], job.paths[path_b]
        role = job.roles[a.id]
        if first == second or a.closed or b.closed or role == "ignored" or role != job.roles[b.id]:
            raise WorkbenchError("INVALID_TRACE_EDIT", "请选择同一图层角色的两个不同开放端点。")
        end_a, end_b = a.points_px[0 if use_start_a else -1], b.points_px[0 if use_start_b else -1]
        if end_a == end_b:
            raise WorkbenchError("INVALID_TRACE_EDIT", "这两个端点的坐标相同。")
        node_a = a.start_node if use_start_a else a.end_node
        node_b = b.start_node if use_start_b else b.end_node
        added = f"review_{uuid4().hex}"
        job.paths[added] = TracePath(added, (end_a, end_b), False, node_a, node_b)
        job.roles[added] = role
        job.review_revision += 1
        self.changed.emit()

    def apply_image_trace(self, job_id, document_id, expected_revision, expected_review_revision,
                          *, role_overrides=None, confirm_issues=False):
        job = self._lookup(job_id)
        current = self.commands.guard()
        if (job.status == "applied" and current["document_id"] == document_id == job.guard["document_id"]
                and type(expected_revision) is int
                and expected_revision in (job.guard["expected_revision"], current["expected_revision"])):
            return self.get_image_trace(job_id)
        new_guard = self._check_guard(document_id, expected_revision)
        if job.status == "applying" and job.guard == new_guard:
            return self.get_image_trace(job_id)
        self._review()
        if type(expected_review_revision) is not int or job.review_revision != expected_review_revision:
            raise WorkbenchError("STALE_TRACE", "描线预览已编辑，请读取最新候选后再应用。")
        if job.calibration is None:
            raise WorkbenchError("INVALID_CALIBRATION", "请先输入已知尺寸，再应用毫米线稿。")
        if type(confirm_issues) is not bool or (job.issues and not confirm_issues):
            raise WorkbenchError("TRACE_REVIEW_REQUIRED", "请在叠图上复核描线提示。")
        roles = job.roles.copy()
        if role_overrides is not None:
            self._validate_roles(job, role_overrides)
            roles.update(role_overrides)
        if not any(role != "ignored" for role in roles.values()):
            raise WorkbenchError("EMPTY_TRACE", "请至少保留一条有效路径。")
        if roles != job.roles:
            job.roles = roles.copy()
            job.review_revision += 1
        paths = tuple(job.paths.values())
        calibration = job.calibration
        tolerance_px = job.options.get("tolerance_px", 0.85)
        job.status = "applying"
        job.error = None
        self._submit(job, "fit", lambda: fit_reviewed_paths(
            paths, roles, calibration, tolerance_px, job.cancelled.is_set,
        ))
        self.changed.emit()
        return self.get_image_trace(job_id)

    @staticmethod
    def path_info(path, role):
        xs, ys = zip(*path.points_px)
        return {"id": path.id, "role": role, "closed": path.closed,
                "point_count": len(path.points_px), "bbox_px": [min(xs), min(ys), max(xs), max(ys)]}

    def get_image_trace(self, job_id, *, offset=0, limit=100):
        job = self._lookup(job_id)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise WorkbenchError("INVALID_ARGUMENT", "路径分页需要非负起点和 1 到 500 的数量。")
        paths = tuple(job.paths.values())[offset:offset + limit]
        # A page can be requested while the GUI keeps the original-size overlay.
        return {
            "job_id": job.id, "status": job.status, "review_revision": job.review_revision,
            "document_id": job.guard["document_id"], "source": job.path.name,
            "image_size": [job.source.width, job.source.height] if job.source else None,
            "threshold": job.threshold, "path_count": len(job.paths), "offset": offset,
            "paths": [self.path_info(path, job.roles[path.id]) for path in paths],
            "issue_count": len(job.issues),
            "issues": [{"code": issue.code, "message": issue.message, "path_ids": issue.path_ids,
                        "location_px": issue.location_px} for issue in job.issues[offset:offset + limit]],
            "checks": job.checks.copy(),
            "calibration": ({"mm_per_px": job.calibration.mm_per_px, "independent_checks": len(job.checks)}
                            if job.calibration else None),
            "error": {"code": job.error.code, "message": str(job.error)} if job.error else None,
            "applied": job.applied, "maximum_fit_mm": job.maximum_fit_mm, "p95_fit_mm": job.p95_fit_mm,
        }
