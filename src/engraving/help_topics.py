"""Offline A117 help and strictly bounded, self-generated diagnostic text.

No command execution, project read, transport, file read or user data is needed.
"""
from dataclasses import dataclass
from re import match

from . import PRODUCT_NAME
from .document import WorkbenchError


@dataclass(frozen=True)
class Topic:
    title: str
    advice: str
    entries: tuple[str, ...]


TOPICS = {
    "commands": Topic("当前命令与选择",
        "先看底部提示：当前是等待点、等待对象、预览还是选择。用命令清单核对真实入口、键位、参数、前提；定位不会执行。"
        "隐藏或冻结图层不参加常规拾取；可见锁定图层只读。明确选中对象再编辑，不自动解除锁定。",
        ("view.catalog", "selection.candidates", "view.workspace_layers", "view.workspace_properties")),
    "points": Topic("鼠标绘制与精确坐标",
        "工作台使用毫米。鼠标拾取反馈区分端点、中点、圆心、交点、正交及自由落点；"
        "正交仅约束鼠标直线、多段线的下一点。输入坐标按钮接受 X,Y、@dX,dY 或 ~长度,角度（mm/度）；"
        "相对、极坐标须有上一点，显式输入不再捕捉或正交投影。修改错误后手动再次输入或取消，不能替代一次落点。"
        "滚轮以光标为锚点缩放，中键平移属于本工作台行为，不推定原版 5.21 的所有键位。",
        ("draw.line.mouse", "draw.circle.mouse", "draw.rectangle.mouse", "view.fit")),
    "parameters": Topic("数值、单位和图形条件",
        "填写有限数字，使用字段标明的毫米、角度、数量或无量纲单位。"
        "检查对象类型、闭合关系、选区数量和图层可编辑性；预览只用于审阅，不能证实加工可行。"
        "如提示具体字段，先定位并由操作者改值，再独立发起操作。",
        ("draw.circle.form", "edit.geometry", "transform.move", "view.catalog")),
    "chinese": Topic("中文绘制与编辑向导",
        "空白图纸、存在且可编辑的图层才可使用中文绘制。例如：在图层「0」画圆，圆心 X12.5毫米，Y8毫米，半径 2毫米。"
        "编辑例：把对象「实际对象ID」平移 X0毫米，Y2毫米（需换为真实完整 ID），或按确切层名和支持对象类型查找。"
        "以中文分号分隔完整步骤，最多 12 步；必须明确单位/目标，不接受自由描述或隐含角色。"
        "查找候选、人工消歧、预览、明确确认与读回是分开的动作，不能用帮助替代。",
        ("draw.chinese", "edit.chinese", "edit.transaction")),
    "handoff": Topic("AI 交接、预览与本机确认",
        "先 get_document(review_selection=True) 读取同一工作区、工程、版本和有序选区。"
        "validate_edit_intent 使用该上下文、明确毫米量及真实目标；核对不是授权。"
        "外部 managed 试算由本机交接复核窗口审阅原报告，远程 confirmed=true 不能代替本机明确确认。"
        "过期、换图、改选区或被替换后需重新核对；若提交结果不明先读实际工程和历史，不自动重放。",
        ("view.handoff_review", "edit.transaction", "view.workspace_properties")),
    "impact": Topic("工序影响与独立复算",
        "编辑图形不等于重算刀路。工序影响查看真实保存工序的当前状态和依赖；"
        "新过期、原已过期、未知与无关应分别看待，具名方案非活动工序。"
        "需要复算时明确选择工序再独立试算、确认，不自动启停或发布；不能将离线预览当作机床许可。",
        ("view.operation_impact", "view.workspace_operations")),
    "bridge": Topic("连接状态、超时和隐私",
        "本地监听可连接不等于 Codex 已连接或已授权；get_bridge_status 只核对一次真实回应。"
        "错工作区先检查本机窗口与 MCP 配置；超时、回应中断、读回失败先核对当前工程和历史，不重放。"
        "模型建议是另外一次明确审阅及授权；不要把 API key、工程路径、用户任务或业务结果复制进故障诊断。",
        ("view.handoff_review", "view.catalog")),
    "files": Topic("工程文件、保存与恢复",
        "先核对文件类型和单位；普通保存与恢复独立。恢复窗口只有在本机恢复仓启用时可用，"
        "需由操作者选记录、预览，再另存为不同的全新普通工程文件；不覆盖原件，不自动打开。"
        "恢复记录可能落后于内存，未确认草稿不属于恢复内容。已写新副本而读回失败时核对新文件，不覆盖重试。",
        ("file.open", "file.save", "file.save_as", "file.recovery_review")),
    # A513 support stays passive; two independent AI entry points.
    # Fixed public steps, no runtime project data, network, or command dispatch.
    "quick_start": Topic("快速开始：安装与手工绘图",
        "本说明适用于已有的普通二维工作台。Windows 11 x64 是待本地验收目标；"
        "只有从可信渠道取得同版、已批准并核实签名的标准安装程序后才安装。"
        "程序、已有工程、配置和恢复记录使用独立位置。普通用户不另装 Python，也无需 Codex 才能手工画图。\n"
        "先新建空白工程，在图层菜单建可见未锁的绘制层，按实际命令提示依次画图。"
        "底栏坐标用毫米，数值圆的参数是直径；鼠标画圆须点圆心和圆周点。"
        "看对象属性、轮廓闭合及实际位置，先用另存为创建全新工程，之后正常保存。"
        "取消或切换工具不提交未完成草稿。命令清单只导航已有入口，不自动执行。"
        "需要助手可打开“视图 → 内置助手”，无 Codex 也能起草有限编辑。安装、真实客户端及发版仍须本地验收。",
        ("file.new", "layer.create", "view.workspace_layers", "draw.rectangle.mouse",
         "draw.circle.form", "view.workspace_properties", "file.save_as", "view.catalog")),
    "builtin_practice": Topic("内置助手：离线练习与两次不同的许可",
        "先另存练习副本。只选一条可编辑直线，打开“视图 → 内置助手”，点“读取当前选区（仅本机）”。"
        "例如从 (5,5) 到 (8,9) 的线，平移 X=3、Y=-1 毫米；把选区平移带入中文编辑，"
        "查找任务对象，预览后应为 (8,4) 到 (11,8)，长度仍为 5 mm。取消不写；明确确认后才产生编辑，可一次撤销。"
        "手工改选后先重读，不重放。没有 Codex、没有网络或服务限额时也可走离线路线。"
        "可选模型须先预览本次外发内容，再明确同意并发送一次；外发许可不是改图确认。"
        "凭据按次输入，不放任务正文；服务可能留存或计费。模型答复不直接执行，已发送的字节不能撤回。",
        ("view.builtin_assistant", "edit.chinese", "history.undo", "file.save_as")),
    "practice_a": Topic("公开练习 A：矩形木牌（手工）",
        "在新的独立练习工程用图层 panel 作外框、holes 作孔。设 panel 为绘制层，"
        "用矩形左下角 (0,0)，宽64、高38；或鼠标画矩形后依次输入两个对角点 0,0 和 64,38。"
        "切换到 holes 图层。第一个圆心 (14,11)、半径3、直径6；第二个圆心 (45,26)、半径4、直径8。"
        "鼠标画圆也可依次输入圆心和圆周点 (17,11) 或 (49,26)。图纸单位均为 mm。\n"
        "按 F 适合窗口，点第一个圆的边缘，复核图层及位置；移动所选 X 位移2、Y 位移0 后，"
        "只有此圆圆心应为 (16,11)，半径仍3，其他圆和外框不变。"
        "撤销恢复 (14,11)，重做恢复 (16,11)。另存全新工程，重新打开并核对可见几何。"
        "如果选错、锁定或坐标不符，保留工程并纠正，不自动解锁或重复操作。"
        "此练习不是加工图，不设置刀具或生成刀路。",
        ("layer.create", "view.workspace_layers", "draw.rectangle.form", "draw.circle.mouse",
         "draw.circle.form", "transform.move", "history.undo", "history.redo", "file.save_as", "file.open")),
    "practice_b": Topic("公开练习 B：五边木牌与外部 Codex",
        "单独新建练习工程，外框层 variant-frame，闭合五边坐标 (-12,3),(42,3),(47,21),(18,36),(-8,30) mm。"
        "用精确多段线时每行 X,Y 并勾闭合，或连续闭合轮廓依次输入五点后明确闭合，"
        "不要重复末点。孔层 variant-holes 上三个圆：(3,11) 半径2.5、(24,12) 半径3、(30,25) 半径2；"
        "数值圆直径分别为 5、6、4。核查外框59×33 mm。\n"
        "可选同一安装的外部 Codex/MCP：用户在桌面选第一圆，实际同工作区探针回应后读取当前工程和有序选区。"
        "核对明确位移 [2,0] mm 与真实对象，提交托管试算；操作者在 Codex 交接复核中接回真实报告，"
        "明确本机确认后才应用。结果第一圆 (5,11)，其余几何不变，可撤销。"
        "改选、过期或超时先重读现状，不自动重放；远程 true 不能代替本机确认。"
        "没有配置 Codex 可手工移动，或在内置助手以同一目标起草，再由本机确认。",
        ("draw.closed_polyline.mouse", "draw.polyline.form", "draw.circle.form",
         "view.workspace_properties", "view.handoff_review", "edit.transaction", "history.undo", "file.save_as")),
    "support": Topic("故障、恢复与升级支持",
        "先核当前版本、命令状态、来源单位、可见选区和图层。DXF 是交换文件；未知单位先明确单独的来源单位，"
        "不能把历史工程或交换原件覆盖为新文件。保存失败不等于没有写出任何副本；先核当前工程与新文件。\n"
        "在文件菜单查看工程恢复副本，人工选记录并预览，另存为不同的全新工程，再另行打开；"
        "忽略保留副本，不自动恢复预览或外部请求。"
        "同一安装的桌面/MCP 版本不一致就停止，核对构建和工作区；超时或断线先读回，不能重发上一次写入。"
        "升级遇到管理入口、拥有文件或用户路径冲突时，不手工覆盖或删除旧版、图纸、配置、恢复；由本地负责人核查旧版回退。\n"
        "若需反馈，只手动复制本机固定诊断，附程序版本、系统 build/架构、公开合成步骤、预期和实际。"
        "不要提交私人图纸、完整路径、模型 key、任务原句、对象 ID、票据、原报文、含敏感内容的截图或日志。"
        "签名、许可、运行时来源、原生验收与发布必须有独立本地证据；Win10/7 不在当前包支持范围。",
        ("file.recovery_review", "file.save_as", "file.open", "view.handoff_review", "view.catalog")),
}

# Only these exact static codes are eligible for display/copy. The reason is a
# class of failure, not a claim to know the precise root cause of an unknown input.
_ERRORS = {}


def _group(codes, topic, reason, correction):
    for code in codes.split():
        _ERRORS[code] = (topic, reason, correction)


_group("INVALID_ARGUMENT INVALID_EDIT_PLAN INVALID_INTENT_UNITS", "parameters",
       "参数、格式、单位或必要条件不符。", "核对当前字段及明确单位；只修改有问题的输入，再按原入口预览。")
_group("UNREPRESENTABLE_EDIT EDIT_SCOPE_CHANGED INVALID_EDIT_SOURCE", "parameters",
       "几何或编辑范围不能准确表达。", "核对原对象及实际尺寸；不要把小位移自动当作零，也不要降低精度绕过检查。")
_group("NO_SELECTION SINGLE_TARGET_REQUIRED COUNT_REQUIRED UNKNOWN_ENTITY NO_VISIBLE_GEOMETRY", "commands",
       "目标不存在或选择数量不符合条件。", "在当前图中核对真实对象、完整 ID 和允许的数量；重新明确选择。")
_group("LAYER_NOT_EDITABLE LAYER_HIDDEN LAYER_LOCKED NO_ACTIVE_LAYER UNKNOWN_LAYER", "commands",
       "目标图层不存在、隐藏、冻结或锁定，或当前绘制层不可写。",
       "在图层面板核对目标与绘制层，不能自动解锁或换层。")
_group("INCOMPATIBLE_GEOMETRY UNSUPPORTED_GEOMETRY ROLE_CONFLICT", "parameters",
       "对象类型、开闭状态或加工角色不一致。", "审阅对象结构、角色与前提，改用真实支持的入口；不自动移除对象。")
_group("NO_UNDO NO_REDO ACTION_DISABLED PICK_IN_PROGRESS", "commands",
       "当前命令状态不满足操作前提。", "核对提示栏，完成或明确取消正在进行的命令。")
_group("NO_GRID NO_GROUP NO_EMPTY_LAYER ALREADY_GROUPED UNSUPPORTED_RULE", "commands",
       "当前图纸没有所需对象或入口条件不符。", "在命令清单刷新真实前提，不能推断或自动构造缺失对象。")
_group("NO_SAVED_OPERATION NO_SAVED_PLAN NO_PLANAR_OPERATION NO_RELIEF_OPERATION NEED_TWO_OPERATIONS NO_ORDERED_SOURCES NO_R12_SOURCE",
       "impact", "当前工程缺少该操作所需的已保存记录或工序。", "核对真实工序/方案和来源，按适用入口另外创建或复核。")
_group("STALE_DOCUMENT STALE_SELECTION STALE_DRAWING_BATCH", "handoff",
       "工程、版本或选区已变化。", "重新读取当前状态并核对，关闭旧命令后重新打开并审阅；不要重放原操作。")
_group("CLOSE_NOT_APPROVED", "parameters",
       "该拼接会形成闭合轮廓，尚未允许闭合。", "核对预览后如确需闭合，请勾选允许闭合，再重新预览。")
_group("BUILD_MISMATCH", "bridge", "桌面与已安装 MCP 构建不同。", "关闭错误版本后，从同一安装的稳定桌面/MCP 入口另行连接；不自动重放。")
_group("WORKSPACE_MISMATCH INVALID_WORKSPACE", "bridge",
       "无法核对同一工作区。", "检查本机窗口与 MCP 配置，使用同一次正确上下文；不要自动换工作区。")
_group("INTENT_MISMATCH PREVIEW_MISMATCH TASK_PREVIEW_MISMATCH TASK_RESOLUTION_MISMATCH", "handoff",
       "当前输入或上下文与原报告不符。", "重新核对目标、参数、工程与选区，从新快照重新试算，不使用旧票据。")
_group("EDIT_PREVIEW_UNAVAILABLE TASK_PREVIEW_UNAVAILABLE TASK_RESOLUTION_UNAVAILABLE", "handoff",
       "报告已过期、被替换、不可用或已使用。", "先核对当前工程，重新查找并试算；不可确认已使用票据。")
_group("LOCAL_CONFIRMATION_REQUIRED", "handoff", "外部试算只能由本机明确确认。",
       "在 Codex 交接复核中打开当前真实报告并人工审阅；不能由远程布尔值代替。")
_group("CONFIRMATION_REQUIRED", "handoff", "尚缺明确的人工审阅与确认。", "核对本次预览；帮助不会确认或重试。")
_group("INVALID_CHINESE_TASK INVALID_CHINESE_DRAWING_TASK", "chinese",
       "输入不符合当前支持的中文固定句式。", "核对目标、图层、动作、毫米量和每个完整步骤；修正原句后重新查找或预览。")
_group("CHINESE_DRAWING_NEEDS_BLANK_DOCUMENT", "chinese",
       "中文绘制入口只适用于空白图纸。", "另行新建空白工程或选择适合的其他绘制入口，不覆盖现有工程。")
_group("CHINESE_TASK_LIMIT EDIT_PLAN_LIMIT", "chinese",
       "任务或候选数量超出当前入口限制。", "拆成明确、可独立复核的小批任务，不采用不完整前缀。")
_group("INVALID_TASK_CHOICE CHINESE_TASK_BLOCKED NOT_TASK_CANDIDATE TASK_CHOICE_REQUIRED", "chinese",
       "目标候选未明确或不能用于整批任务。", "在实际候选列表中逐步明确取舍，不替操作者选中对象。")
_group("TASK_RESULT_UNAVAILABLE TASK_RESULT_MISMATCH TASK_READBACK_MISMATCH", "handoff",
       "无法核实当前任务的实际定稿。", "先读当前工程和历史，不能由此推断提交失败，不重复提交。")
_group("OPERATION_GEOMETRY_CHANGED OPERATION_DEPENDENCIES_CHANGED MISSING_OPERATION_GEOMETRY OPERATION_SOURCE_IGNORED POCKET_ROLE_CONFLICT OPERATION_GRID_CHANGED",
       "impact", "工序所依赖的几何、网格或参数需要复核。", "检查实际工序状态及来源，另行明确选择工序进行复算，不自动计算或输出。")
_group("APP_OFFLINE PIPE_UNAVAILABLE APP_ALREADY_RUNNING", "bridge",
       "未取得工作台连接或已有同工作区实例。", "核对本机窗口和监听状态，不绕过同工作区锁。")
_group("APP_TIMEOUT CONNECTION_LOST RESPONSE_UNSENT INVALID_RESPONSE RESULT_TOO_LARGE", "bridge",
       "未取得完整或可信的本次回应。", "先读当前工程及历史；不能推断上次编辑失败，不自动重放。")
_group("UNKNOWN_TOOL COMMAND_REJECTED INTERNAL_ERROR", "commands",
       "当前入口不可用或未完成，具体原因未知。", "核对实际版本、命令状态和工程；不要据此自动重试。")
_group("INVALID_FILE FILE_NOT_FOUND IO_ERROR PROJECT_FILE_LIMIT INVALID_PROJECT_METADATA", "files",
       "文件类型、内容、可读写状态或约束不符。", "核对本机文件及目标，保留原件；新写入结果未知时先检查文件。")
_group("UNIT_REQUIRED UNIT_MISMATCH DXF_SOURCE_CHANGED", "files",
       "来源单位缺失、不一致或原文件有变化。", "核对标注、已知长度和原始文件，重新进行预检，不猜单位。")
_group("OUTPUT_EXISTS INVALID_DXF_FILENAME EMPTY_EXPORT PATH_OUTSIDE_WORKSPACE", "files",
       "文件交接的目标或内容不符合条件。", "核对同工作区与允许范围、有效新文件名；不要覆盖原件或扩大权限。")
_group("RECOVERY_CHANGED RECOVERY_INVALID RECOVERY_IO RECOVERY_LIMIT RECOVERY_ORIGINAL RECOVERY_UNSAFE_PATH", "files",
       "恢复记录、原件、目标或本机恢复仓需要核对。", "先正常保存可用工程，保留旧完整记录；明确预览恢复记录后另存新文件，不自动恢复或覆盖。")
_group("RECOVERY_COPY_READBACK", "files", "可能已有新副本写入，但未核实读回。",
       "检查新文件，不再次覆盖或自动打开；原件保持不变。")

_STAGES = {"general": "桌面操作", "form": "当前数值或编辑表单", "point": "精确点输入",
           "edit": "整批编辑试算", "confirm": "确认后的状态复核", "chinese": "中文任务",
           "handoff": "交接复核", "impact": "工序核对", "recovery": "工程恢复"}
_FIELDS = {"number": "数值字段", "point": "精确点输入", "vertices": "多段线顶点",
           "delta_x": "X 轴位移", "delta_y": "Y 轴位移", "ids": "指定对象",
           "role": "角色", "operation": "动作", "task": "中文任务文本", "candidate": "候选列表"}


class FieldProblem(WorkbenchError):
    """Local-only exact field reference. Not a business result or clipboard value."""
    def __init__(self, code, message, widget, field, *, step=None, row=None):
        super().__init__(code, message)
        self.widget, self.field, self.step, self.row = widget, field, step, row


def _number(value, maximum):
    return value if type(value) is int and 1 <= value <= maximum else None


def _position(error, code, stage):
    if isinstance(error, FieldProblem):
        return _number(error.step, 12), _number(error.row, 4096)
    # Existing S29/S30 wrap trusted business errors as "步骤 N：...".
    # Retain only a bounded integer before the delimiter, never source text.
    if (isinstance(error, WorkbenchError) and code in _ERRORS
            and stage in ("edit", "chinese", "confirm")
            and len(error.args) == 1 and type(error.args[0]) is str):
        found = match(r"^(?:步骤 ([1-9][0-9]?)：|第 ([1-9][0-9]?) 项：)", error.args[0][:12])
        if found:
            return _number(int(found.group(1) or found.group(2)), 12), None
    return None, None


@dataclass(frozen=True)
class Feedback:
    code: str
    topic: str
    stage: str
    reason: str
    correction: str
    field: str = ""
    step: int | None = None
    row: int | None = None
    readback_unknown: bool = False

    def text(self):
        position = (f"步骤 {self.step} · " if self.step else "") + (f"第 {self.row} 行 · " if self.row else "")
        field = (self.field + " · ") if self.field else ""
        prefix = "已提交，但当前无法复核；不要重复提交。\n" if self.readback_unknown else ""
        return f"{prefix}{position}{field}{self.code}：{self.reason}\n下一步：{self.correction}"

    def diagnostic(self):
        """A minimal report, built exclusively from static text and bounded ordinal data."""
        return f"{PRODUCT_NAME} · A117 本机诊断 v1\n阶段：{self.stage}\n主题：{TOPICS[self.topic].title}\n{self.text()}"


def feedback(error, stage="general", *, field=None, readback_unknown=False):
    stage = stage if type(stage) is str and stage in _STAGES else "general"
    raw = getattr(error, "code", None) if isinstance(error, WorkbenchError) else None
    code = raw if type(raw) is str and raw in _ERRORS else "INVALID_ARGUMENT" if type(error) in (ValueError, OverflowError) else "UNKNOWN"
    topic, reason, correction = _ERRORS.get(code, ("commands", "操作未完成，具体原因未知。",
        "先核对当前工程和原命令，必要时重新打开；提交结果不明时先读回，不自动重试。"))
    if stage == "point":
        topic = "points"
        if code == "INVALID_ARGUMENT":
            correction = "使用输入坐标按钮，填写 X,Y、@dX,dY 或 ~长度,角度（mm/度）；相对或极坐标需要上一点。"
    elif stage == "chinese" and code == "INVALID_ARGUMENT":
        topic = "chinese"
    elif stage == "handoff" and topic in ("commands", "parameters"):
        topic = "handoff"
    elif stage == "impact" and topic in ("commands", "parameters", "handoff"):
        topic = "impact"
    if isinstance(error, FieldProblem):
        field = error.field
    field = _FIELDS.get(field, "") if type(field) is str else ""
    step, row = _position(error, code, stage)
    if readback_unknown is True:
        correction = "先核对当前工程、历史或实际新文件，不重放、不覆盖。"
    elif stage == "confirm":
        correction = "先核对当前工程、历史和本次确认状态；不重放。 " + correction
    return Feedback(code, topic, _STAGES[stage], reason, correction, field, step, row, readback_unknown is True)
