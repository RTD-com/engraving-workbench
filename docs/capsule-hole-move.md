# 116 先核对再移孔

`move_capsule_mounting_holes` 是内部 MCP 绘图命令。它根据 [115](capsule-hole-clearance.md) 核对**计划中的两个孔**，而不是先移孔再检查。移动不改半径、图层、颜色、对象 ID 或外轮廓；两个目标一次检查，一次编辑或一起拒绝。

给出当前 `document_id` 和 `expected_revision`、一个 `outline_entity_id`、两个不同的 `hole_entity_ids`、按相同顺序排列的两个 `target_centers_mm`，以及独立指定的正数 `minimum_wall_mm`。中心是图纸上的**绝对毫米坐标**，不是位移；只移一个孔时，另一孔填它当前的绝对坐标。外轮廓和孔的几何、数值范围同 115；任一孔所在图层不可编辑、ID 重复或版本已旧，返回错误。已不满足壁厚的旧位置仍可改正，只要新位置合格。

- `preview` 默认 `true`。`status: "preview_only"` 返回原/目标位置与逐孔证据，不改变选择、工程、工序、文件或工程版本。
- 壁厚不足时，预览和提交都返回 `status: "insufficient_wall"`、`fits: false`、`applied: false`。保留哪一孔外壁或孔间不足的判定，任一孔都不改变。
- 明确传 `preview: false` 且通过才返回 `status: "applied"` 和新修订；`moved_entity_ids` 列出真正改变的孔。目标与当前相同且通过时返回 `status: "unchanged"`，不加撤销记录。应用时只编辑图纸，不重算或覆盖已保存的 CAM；既有引用了已移动孔的工序会按原规则标为过期。

## 最小复现（合成 60×20 长圆木牌）

1. 取 [114](capsule-mounting-plate.md) 的原图与两个 Ø8 mm 孔：`(20,5)`、`(60,5)`。设计留料设 5 mm，先预览 `[[20,6],[60,5]]`：左孔最薄处恰为 5 mm，可通过；预览后孔心仍在旧位置。
2. 尝试提交 `[[20,6.25],[60,4.5]]`：左孔最薄 4.75 mm，虽然右孔目标合格，两个孔都不动。改为 `[[35,5],[45,5]]`，两个外边够，但孔间仅 2 mm，同样不应用。把左孔推至 `(18.75,5)` 时，应识别端弧壁薄。
3. 用第一步目标明确提交，再把两个孔合法地移至 `[[20,5.5],[60,4.5]]`。一次撤销同时还原两个孔，一次重做同时恢复；保存及重开后按原稳定 ID 核对位置。让预览持续使用当前工程版本，不复用旧修订。
4. 这是指定三个图元间的二维设计校核，不检测其他零件干涉，不保证材料强度、刀具/夹具、机床或实际加工安全。不出设备文件。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_capsule_hole_move.CapsuleHoleMoveTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_capsule_hole_move_through_desktop_stdio
```
