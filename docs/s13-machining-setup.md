# S13 · 逐工序记录毛坯、刀具及工件坐标

先保存一道现有离线预览工序，再用「加工 → 工序毛坯、刀具与坐标…」选完整工序 ID。输入毛坯标识与厚度、刀具标识与刀形、坐标系标识，并明确确认图纸与工件 XY 同向、毛坯上表面为工件 Z=0。核对界面显示的 XY 工件边界、图纸上的工件原点及标称刀径。为这道工序的每项参数指定来源，可统一填入后再逐项修改。按「预览」检查两坐标系的关系，再点「确定」，使用「保存」或「另存工程」持久化。参数变动、换工程或关闭/隐藏表单后要重新预览。

这项只声明并核查已有工序实际用的值，不会改原工序的预览参数、ID 或顺序，也不推断工件原点。换毛坯边界、刀径或原点时，按新值另建工序。支持声明平底、球头、V 形刀；V 形必须给夹角和尖端直径。旧二维预览不模拟球头和 V 形刀的接触面。同一个刀具或坐标系 ID 不可同时指不同定义。毛坯 ID 是当前工序记录的标识，厚度与边界按这道工序显式核对。

## MCP

1. `get_machining_setup(operation_id, document_id, expected_revision)` 返回原工序参数与需要声明来源的字段。旧工序若无完整声明，状态为 `unknown`，不会从旧默认值补出刀具、料厚、来源或基准。已声明但引用几何变化时状态为 `stale`，值只供查看。
2. `preview_machining_setup(..., spec)` 的 `spec` 需含 `units: "mm"`；`stock` 内有 `stock_id`、`bounds_work_mm`、`thickness_mm`；`tool` 内有 `tool_id`、`kind`（`flat_end`、`ball_end` 或 `v_bit`）、`diameter_mm`，V 形另给 `included_angle_deg`、`tip_diameter_mm`；`frame` 内有 `frame_id`、`origin_drawing_xy_mm`、`xy_axes: "drawing_xy_aligned"` 和 `z_zero: "stock_top"`。不接受旋转、反射或设备 Z。
3. `sources` 按第一步的 `required_source_fields` 完整给出，逐项从 `operator_confirmed`、`drawing_reviewed`、`approved_process_sheet` 中声明一类。不读取或推断工艺单内容。显式预览后将同一 `spec`、工程版本、工序 ID 和返回的 `confirmation_token` 交给 `commit_machining_setup`。更少字段、旧确认和配置冲突都不写工程。

图纸→工件仅减去各道自己的原点；反向加回。用实际二进制坐标双向校验毛坯角、每条线的端点、各独立圆心和扫弧中的极值，而不是只看图形外框。超过 1e-8 mm 的表达误差、折叠、所选几何超出毛坯或不支持的形状都明确拒绝。原位重算先用同一声明再核几何，保留历史创建信息。

S13 配置沿用 v8 结构。已有 [S21 工序状态或依赖](s21-cam-operation-state.md)的工程写 v9；既有工程仍可读；角色、浮雕及工程来源保持，另存重开不重复变换。见[顺序测试台账](jdpaint-test-ledger.md)。确认只是保存声明，不验证实际材料、刀具、夹具、切入或机器坐标，不生成新刀路或 ENG，不连接设备。
