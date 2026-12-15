# S21：四件长圆具名离线方案

这一份工程记录对应 [S17 四件原生轴向长圆](s17-design-toolpath.md#四个原件的轴向长圆不先编辑拼接)，保留两条原直线和两段真半圆的稳定 ID、明确顺序及每件是否反向。它不是普通加工工序，也不是两道配方草稿或已核两道离线方案；三个槽可以同存，各自校验。当前新增入口为 Commands／MCP，原桌面加工菜单只提供四件长圆预览。

## 先试算，再明确存入

1. 对当前工程调用 `preview_capsule_contour_toolpath`。明确四个原件的 `edges`、`spec`、`setup` 和 `intent`；核对原件、逐层真实直线和定向圆弧。记录当前的 `document_id`、`expected_revision` 和完整预览 `model_hash`。
2. 另行调用 `confirm_project_capsule_contour_plan`，提供 `name`、相同参数和绑定值；仅在明确确认后给出布尔值 `confirmed: true`。软件从原件重新核对完整试算，吻合才存入工程内存。已有方案不能被静默覆盖；明确换方案时再提供当前 `expected_plan_id` 和 `expected_record_hash`。当前记录完全相同则不增加修订。
3. 要落盘时另用原有工程保存或另存。确认、替换和移除在工程内可撤销／重做，不写文件、不合并原图、不改变当前选区，也不保存刀路、文件名、控制器设置或设备凭证。归档的是原件几何摘要及确切角色、刀具／毛坯／坐标基准等明确离线设置、试算参数和加工意图，不保留预览摘要或动作。该槽存在才使用工程 v14；没有时继续使用原适用格式。当前版本读取 v1–14；旧版程序未承诺能打开新增 v14。

## 重开核对，从原件重新计算

- `inspect_project_capsule_contour_plan(document_id, expected_revision)` 只读元数据与原件状态，不算刀路。返回 `empty`、`ready_to_recalculate` 或 `stale`；原件被移动、角色改变、隐藏、锁定或删除时，报告相关原件 ID 和具体原因。无关编辑、改选区或另存不使记录本身过期。
- `read_project_capsule_contour_plan` 另需核对后取得的 `plan_id`、`name` 与 `record_hash`。按当前完整原件和保存声明重算，逐页返回实际 S17 动作、对应原件和 `current_model_hash`。首屏得到新的 `review_hash`，后续页必须带上该值；绑定当前打开的工程、修订和完整重算结果。旧工程首屏摘要或任一原件不符，均不返回旧页或部分动作。过期记录不自动更新；修正设计后，用真实新试算另行确认替换。
- `remove_project_capsule_contour_plan` 明确提供当前工程版本、`plan_id`、`name`、`record_hash` 和 `confirmed: true`；只从工程内存移除记录，原图与其他工序不变。不要求失效原件仍存在。

这只是单一离线方案，仍受 S17 原来的有界形状、补偿、声明和精度条件限制。记录哈希校验一致性，不是来源签名或兼容证明。它不进入普通 S14 工序输出或 S23 ENG 预检，没有真实去料、机床或格式兼容结论，不支持借此写 ENG／NC。
