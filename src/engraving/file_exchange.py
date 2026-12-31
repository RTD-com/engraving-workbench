"""Read-only, format-specific exchange contracts; never a postprocessor or evaluator."""
from __future__ import annotations

from collections import Counter
from dataclasses import fields

from .document import Drawing
from .geometry import Arc, BezierPath, Circle, CurveChain, DesignPoint, EditableText, Ellipse, Line, Polyline, geometry_type

# Separate directions: a supported extension is not a claim that every object
# inside it can be represented, much less imported back as a whole project.
_FORMATS = (
    ("cad_project", ".cad.json", "project", "project", "工作台工程",
     "保存可编辑对象、图层及当前模式支持的工程数据。拒绝未知结构；不是 JDP。会话撤销栈不属于交换文件。"),
    ("dxf_2d", ".dxf", "checked_subset", "r12_geometry", "二维 DXF",
     "按实际文件预检模型空间的平面点、线、圆、圆弧与多义线；图块展开及曲线折线近似须显式启用相应选项。写 R12/AC1009，不写 CAD 工序。"),
    ("jdp_design", ".jdp", "checked_subset", "none", "JDP 设计与参考",
     "限已识别的 5.21 记录；可按已核对设计层读取。网格及参考区段走各自入口。不是工程转换器，不能写 JDP。"),
    ("eng_reference", ".eng", "reference_only", "none", "ENG 加工参考",
     "仅核对已有参考结构及已识别动作；不转成可编辑设计，不生成 ENG 或机床指令。"),
    ("bitmap_trace", ".png/.jpg/.jpeg/.bmp", "trace_input", "none", "位图描线输入",
     "输入像素是描线候选，不自动等于毫米曲线；须标定与复核。不是原位图往返。"),
    ("height_png", ".png", "height_input", "derived_crop", "灰度高度场",
     "专用入口按显式尺寸/高度解释；可输出裁剪 PNG，不保留可编辑曲面或加工工序。"),
    ("surface_obj", ".obj", "checked_subset", "derived_mesh", "设计三角网格",
     "有界 v/f 三角 OBJ 明确源单位输入、以毫米输出；高度场另有专用网格输出。非通用 OBJ 场景、实体或刀路。"),
    ("vector_other", ".ai/.eps/.plt/.gbr", "none", "none", "其他二维交换",
     "原手册列举不等于本工作台已支持；.ai 是 Illustrator 文件，不是智能助手。"),
    ("dxf_3d", ".dxf", "none", "none", "三维 DXF",
     "同一后缀不能区分二维与三维；不读写通用三维实体、三角片或曲面。"),
    ("other_bitmap", ".tif/.tiff/.pcx", "none", "none", "其他位图交换",
     "工作台上述位图交换入口未承诺这些格式。"),
    ("surface_other", ".stl/.igs/.iges/.wrl", "none", "none", "其他网格与曲面交换",
     "不支持通用读写；不从缩略图、后缀或当前预览推断兼容。"),
    ("other_process", ".drl/.dat/.3b/.4b", "none", "none", "其他加工格式",
     "没有相应交换契约；不提供转换、下发或加工许可。"),
    ("text", ".txt", "none", "none", "文本文件交换",
     "在工作台输入文字生成轮廓，不等于手册中的 TXT 导入/输出。"),
)

_LABELS = {"none": "不支持", "project": "本工作台工程", "checked_subset": "已实现子集",
           "reference_only": "仅参考", "r12_geometry": "R12 二维几何", "trace_input": "描线输入",
           "height_input": "灰度场输入", "derived_crop": "专用裁剪结果", "derived_mesh": "专用网格结果"}


def capabilities():
    return [dict(id=i, suffix=s, read=r, write=w, read_label=_LABELS[r], write_label=_LABELS[w], name=n, limits=detail)
            for i, s, r, w, n, detail in _FORMATS]


def geometry_blocker(geometry):
    if isinstance(geometry, (DesignPoint, Line, Circle, Arc, Polyline)):
        return None
    if isinstance(geometry, EditableText):
        if geometry_type(geometry) == "PATH_TEXT":
            return "PATH_TEXT", "R12 不能保存沿线文字的母版和关联；只可导出显式生成的独立轮廓副本。"
        return "EDITABLE_TEXT", "R12 写出未实现原生排版；请保留工程，不会自动替换字体或导出字形。"
    if isinstance(geometry, Ellipse):
        return "NATIVE_ELLIPSE", "R12 不能原生保存椭圆；不会自动转成折线。"
    if isinstance(geometry, BezierPath):
        return "BEZIER_CONTROLS", "R12 导出器不写原生 Bézier 控制柄。"
    if isinstance(geometry, CurveChain):
        return "CURVE_CHAIN", "R12 导出器不拆解原生曲线链、接缝和闭合控制。"
    return "UNHANDLED_GEOMETRY", "当前 R12 导出器不识别此类几何。"


_META_LABELS = {
    "scan_history": "扫描网格的单位、操作、依据与快照",
    "cam_operations": "加工工序和设置", "groups": "分组与父子关系", "sources": "导入来源和单位依据",
    "spatial_objects": "空间设计对象", "height_grids": "高度网格", "contour_roles": "轮廓角色", "r12_source_index": "源文件对象序号",
    "recipe_pair_draft": "配方草案", "recipe_pair_plan": "配方方案", "capsule_contour_plan": "胶囊轮廓方案",
    "convex_line_contour_plan": "凸轮廓方案", "split_convex_recipe_pair_plan": "分区方案",
    "rectangle_contour_plan": "矩形方案", "r12_trace_plan": "路径复核方案",
}


def r12_review(original: Drawing, exchange: Drawing, *, scoped: bool) -> dict:
    """Bounded summary of the exact snapshot passed to the writer. No entity coordinates."""
    blockers, losses, types = {}, [], Counter()

    def block(code, note, *, entity=None, layer=None):
        row = blockers.setdefault(code, dict(code=code, count=0, reason=note, examples=[]))
        row["count"] += 1
        if len(row["examples"]) < 8:
            row["examples"].append(dict(layer=layer[:255]) if entity is None else
                                   dict(entity_id=entity.id[:128], layer=entity.layer[:255]))

    def loss(code, count, label):
        if count:
            losses.append(dict(code=code, count=count, label=label))

    for entity in exchange.entities:
        types[geometry_type(entity.geometry)] += 1
        issue = geometry_blocker(entity.geometry)
        if issue:
            block(*issue, entity=entity)
    if exchange.spatial_objects:
        blockers["SPATIAL_DESIGN"] = dict(code="SPATIAL_DESIGN", count=len(exchange.spatial_objects), examples=[],
                                          reason="R12 不保存空间设计对象；整图请使用原生格式。")
    if exchange.height_grids:
        blockers["HEIGHT_GRID"] = dict(code="HEIGHT_GRID", count=len(exchange.height_grids), examples=[],
                                       reason="R12 不保存高度网格：整图含高度网格，须保留工程或明确选二维图层。")
    for layer in exchange.layers:
        try:
            layer.name.encode("gbk")
        except UnicodeEncodeError:
            block("LAYER_ENCODING", "图层名称不能用输出码页 GBK 无损编码。", layer=layer.name)

    loss("object_ids", len(exchange.entities), "工程对象 ID（重新导入分配新 ID）")
    if scoped:
        loss("unselected_objects", len(original.entities) - len(exchange.entities), "范围外对象")
        loss("excluded_layers", len(original.layers) - len(exchange.layers), "未写出的图层表项")
    selected_ids = {e.id for e in exchange.entities} if scoped and (original.design_paints or original.dimensions) else set()
    loss("design_paints", sum(1 for paint in original.design_paints
                              if not scoped or not selected_ids.isdisjoint(paint.ids)),
         "所选范围的设计填充、轮廓覆盖色和不透明度（不是加工刀路）")
    loss("dimensions", sum(1 for dim in original.dimensions
                           if not scoped or not selected_ids.isdisjoint(dim.ids)),
         "关联尺寸标注及样式（仅工程保留，不转成轮廓或加工路径）")
    for field in fields(original):
        if field.name in {"layers", "entities", "design_paints", "dimensions"} or field.name in {"height_grids", "spatial_objects"} and not scoped:
            continue
        value = getattr(original, field.name)
        if value is not None:
            loss(field.name, len(value) if isinstance(value, tuple) else 1,
                 _META_LABELS.get(field.name, "工程专属数据：" + field.name))
    # Stable IDs are necessarily regenerated; the caller already explicitly chose
    # the layer scope. Everything else, including source provenance, deserves an
    # prominent warning for the user reviewing the geometry-only copy.
    structural = any(row["code"] not in {"object_ids", "unselected_objects", "excluded_layers"}
                     for row in losses)
    return dict(format="AC1009", has_project_data_loss=structural, scope="layers" if scoped else "whole_drawing",
                document_entity_count=len(original.entities), entity_count=len(exchange.entities),
                layer_count=len(exchange.layers), geometry_types=dict(sorted(types.items())),
                output_units="mm", file_declares_units=False, required_readback_unit="mm",
                blockers=list(blockers.values()), losses=losses, representable=not blockers,
                write_performed=False, output_requires_new_file=True, writes_toolpath=False,
                readback_verified=False)


def summary(report: dict) -> str:
    lines = [f"R12 选定范围：{report['entity_count']}/{report['document_entity_count']} 个对象，"
             f"{report['layer_count']} 个图层。数值按毫米写出；接收端须明确选毫米。",
             "只能另存为新文件；预检未写出、未读回。"]
    for row in report["blockers"]:
        lines.append(f"不能写出（{row['count']}）：{row['reason']}")
    for row in report["losses"]:
        lines.append(f"不随 DXF 保存（{row['count']}）：{row['label']}")
    return "\n".join(lines)
