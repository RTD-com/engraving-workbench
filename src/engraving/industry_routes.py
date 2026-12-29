"""Read-only navigation: distinguish reusable drawing commands from industry plug-ins.

This describes *where to go*, not what to run. Selectors are partial descriptions
of modes offered by existing guarded forms. They contain no document, entity,
ticket, default dimensions, path, external code or confirmation authority.
"""

from copy import deepcopy


def _route(key, label, command, review, tool, selector, selection, scope):
    return dict(id=key, label=label, command_id=command, review_command_id=review,
                preview_tool=tool, selector=selector, selection=selection, scope=scope)


def _layout(key, label, selection, scope):
    return _route(key, label, "transform.layout.review", "contour.design.review",
                  "preview_design_repair", {"specification": {"operation": "layout", "mode": key}},
                  selection, scope)


def _transform(key, label, selection, scope):
    # Offer copy, not mutation of the master; never advertise geometry copy as copying paths.
    return _route(key, label, "transform.design.review", "contour.design.review", "preview_design_repair",
                  {"specification": {"operation": "transform", "mode": key, "keep_original": True}},
                  selection, scope)


def _extension(key, label, reason):
    return dict(id=key, label=label, reason=reason, status="reference_only")


_CAPTURE = _route(
    "capture", "收藏自作图样", "file.artwork.capture", "edit.artwork.review", "preview_artwork_library",
    {"action": "capture"}, "选可无损独立复制的设计对象，指定名称和基点；含不支持的关联时先停止。",
    "本机确认只把图样收入会话，不动原图，也不增加工程撤销项。")
_INSERT = _route(
    "insert", "插入自作模板的独立副本", "file.artwork.insert", "edit.artwork.review",
    "preview_artwork_library", {"action": "insert"}, "清空选区，从本会话的自有模板中选名称、指定落点。",
    "确认后新实例有独立 ID，原件与模板不改动；不会载入商业图库或套用专业规格。")
_GROUP = _layout("group", "将图面元素成组", "选需成组的设计对象，给新组命名。",
                 "成组不会把设计曲线变为一条刀路；不合并实体或改写成员 ID。")
_ALIGN = _layout("align", "按参照对齐", "按顺序选择目标和最后的参照；选齐所涉及组的成员。",
                 "选择横纵方向及对齐方式。目标可移位，保持对象身份，参照不动。")
_FILL = _route(
    "equal_circles", "按明确间距排设计圆", "draw.industry.circle_fill", "edit.industry.review",
    "preview_industry_circles", {}, "选一个真圆或轴对齐的矩形轮廓；明确半径、横纵步距、网格锚点和边缘留白（毫米）。",
    "结果是独立二维圆，不会自动避让其他图形。不同于填色、圆心钻孔及自动均匀化，不产生加工数据。")
_BIND = _route(
    "bind_text", "文字沿设计基线排布", "draw.path_text.bind", "edit.path_text.review", "preview_path_text",
    {"action": "bind"}, "按顺序选可编辑单行文字和可用的有向基线，再指定距离、偏置、朝向与对齐。",
    "字形与基线保持可区分；按弧长放置不是识别、生成或认证印章。")
_ALONG = _transform("along", "沿导线重复自作装饰", "选择要复制的图形，最后选可用的有向导线。",
                    "显式指定锚点、起始里程、间距、数量与是否随切向转动；这不是面积填满。")
_MIRROR = _transform("mirror", "沿两点轴复制平面轮廓", "选原始设计几何，明确给出两点轴。",
                     "保留原件并创建镜像副本。轮廓投影不推导曲面、左右脚鞋楦数据或刀具路径。")
_DIMENSION = _route(
    "dimension", "标注设计尺寸", "draw.dimension.create", "edit.dimension.review", "preview_design_dimension",
    {"action": "create"}, "选择设计对象及有序的测量特征，指定放置点与显示方式。",
    "标注引用原对象，只说明图纸尺寸，不给出鞋码、加工精度或产品公差。")


def industry_routes():
    """Return a detached, JSON-safe inventory; listing never touches a project or external plug-in."""
    families = [
        dict(id="decorative_plaque", label="普通装饰铭牌与环形排字", source_refs=["D249–D252", "R017"],
             routes=[_BIND, _GROUP, _ALIGN, _CAPTURE, _INSERT],
             extensions=[
                 _extension("seal_templates", "行业印章模板及专属规范",
                            "本入口只复用普通排字和自作图样。没有授权模板库，也不生成具体公章、证件或认证标志。"),
                 _extension("fingerprint_design", "指纹类专用工具",
                            "不提供生物特征仿制，也不把普通圆或排线称为指纹认证。")]),
        dict(id="circle_pattern", label="封闭域内圆纹排列", source_refs=["D265–D267", "R017"],
             routes=[_FILL],
             extensions=[
                 _extension("balanced_fill", "任意封闭域的均匀化填充",
                            "规则网格按给定参数创建新圆，不推断原版均匀化算法、最优密排或任意孔岛。"),
                 _extension("redistribute_circles", "调整已经放置的圆",
                            "调整既有圆与创建新圆不同；这里不移动旧圆来模拟松弛分布。")]),
        dict(id="hair_ornament", label="发饰及小件装饰排布", source_refs=["D257–D267", "R017"],
             routes=[_ALONG, _FILL, _GROUP, _CAPTURE],
             extensions=[
                 _extension("hair_circle_inventory", "专业选圆、按半径统计与批量修圆",
                            "平面排样不等于专业插件的按组筛选、用刀匹配或批量改半径；这些入口未作等效确认。"),
                 _extension("hair_drilling", "圆心钻孔、匹配刀具与路径排序",
                            "装饰圆仅是设计几何，没有孔深、刀具或工艺数据，不产生钻孔或任何机床作业。")]),
        dict(id="shoe_outline", label="鞋形及其他平面外轮廓", source_refs=["D268–D276", "R017"],
             routes=[_MIRROR, _DIMENSION, _ALIGN],
             extensions=[
                 _extension("shoe_grading", "专用尺码放码及鞋模曲面",
                            "两点镜像仅复制二维几何，不能代替尺码规则、曲面模型或专用插件许可。"),
                 _extension("shoe_stations", "多工位加工、装夹与路径文件",
                            "工位变换、工艺文件及刀路镜像需要专用依据；二维设计不代替装夹、对刀、仿真或设备验收。")]),
    ]
    # Some route records appear in multiple contexts. Copy each independently so
    # one client's display annotation cannot leak to another family or later read.
    for family in families:
        family["routes"] = [deepcopy(route) for route in family["routes"]]
    return {
        "schema_version": 1, "original_validation": "unverified", "read_only": True,
        "scope": "仅列工作台的通用二维设计入口和明确未提供的行业扩展；目录不能执行命令。",
        "local_review": "须本地分别核实 5.21 的菜单、安装组件、授权与交互。历史手册不是实测或许可。",
        "selector_semantics": "selector 只标识已有表单模式，不是完整请求；选择、单位、参数及人工复核由原命令检查。",
        "families": families,
        "related_coverage": [
            {"source_refs": ["D240", "D241–D248"], "scope": "砖墙图案和球面网格是不同问题，不列为圆纹或鞋形支持。"},
            {"source_refs": ["D253–D256"], "scope": "普通设计尺寸沿用工作台关联标注，不声称再现原版的全部标注样式。"},
        ],
    }
