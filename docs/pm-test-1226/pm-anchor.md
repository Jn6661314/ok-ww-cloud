# 投屏锚点求解与 OCR 预算（把 A 线验收结论写进代码）

A 线（189 独立浏览器 + 安卓 UA + RapidOCR）跑完 9 条业务路径，7 条连续 3×3 通过、2 条未通过。
这里只抄**能搬的机制**，不抄那边的屏幕参数：投屏是裁剪 + 等比归一化后的帧，
比例坐标会随黑边和 HUD 缩放在 0.10~0.134 之间漂 32 CSS px。

实现：`src/phone_anchor.py`（求解/复核）、`src/phone_ocr_guard.py`（预算/region 强制）。

## 一、机制：先识别、再点、再识别

```
resolve(key) → 拿到帧内像素中心 → click(x, y) → verify(key) → 才算成功
```

| 位置 | 作用 |
| --- | --- |
| `Anchor` | 一个锚点：`kind`(text/icon)、`value`、`region`、`expect_see/gone`、`scope` |
| `AnchorTable.resolve()` | 文字按 `a\|b` 候选逐个找；图标查模板。认不出抛 `AnchorNotFound` |
| `AnchorTable.verify()` | 点完再识别：看到 `expect_see` / 看不到 `expect_gone` / `state_probe` 才算过 |
| `AnchorTable.run_action()` | 求解→点击→复核一步到位，返回带归因的 `ActionResult` |
| `OkwwRecognizer` | 把 `Task.ocr` 与 `phone_mirror_button_detect.detect_ui_icons` 接上；同帧只跑一次图标匹配 |
| `default_anchors()` | 内置表：区域直接复用 `phone_mirror_button_detect` 的实测常量，不另造坐标 |

关键约束：**识别不到绝不回落到比例坐标**。回落等于把「没认出来」变成「点错位置」，
代价大得多——A 线 3 次 0.60~0.65 的低分候选全是撞到地图缩略图。

## 二、四条禁止项（都写成了断言，不靠自觉）

| 禁止 | 落地 |
| --- | --- |
| 用角色绑定图标当长期锚点 | `scope='character_bound'`；`invalidate('character_bound')` 后 `get()` 直接抛 `STATE_CHANGED`，必须 `refresh()` 重标 |
| 用相似度分数判「技能可用」 | 冷却态模板相似度 0.507 且偏 8 dev px；可用性只认 `expect_see`（按钮框/文本变化），分数只用于定位 |
| 把关卡槽位当角色锚点 | `char1/char2` 记为 `scope='slot'`，切人后同样要重取，不能当「角色 1 的锚点」 |
| 在亮背景上读坐标 | `OkwwRecognizer.read_coords()` 先查 `COORD_REGION` 平均亮度，>90 直接返回 `None`，退回小地图相位相关，不抄上一次坐标 |

## 三、OCR 预算

| 类别 | 预算 | 依据（A 线实测） |
| --- | --- | --- |
| `hud` | 0.10s | HUD 带 ROI 0.55s → 0.075s |
| `panel` | 0.25s | 面板带 ROI 0.93s → 0.21s |
| `coord` | 0.20s | 坐标读数 974ms → 373ms |
| `tap` | 0.60s | tapText 端到端 2038ms → 591ms |
| `full` | 1.40s | 全帧裸搜的下限，只用于调试，不算达标 |

* `require_region()`：`None` 或面积 >85% 直接抛 `OcrBudgetError`——全帧搜索 ≥1.4s，还会把 HUD 文字当面板文字。
* `effective_det_side()`：按 `max/960`。老实现 `min/480` 会把 596×146 的坐标条放大到短边 480，白花三倍算力。
* `Watch`：按名字记 mean/max 与超预算条目，回归时用 `snapshot()` / `slowest()` 看分布。

## 四、怎么用（新任务接入）

```python
from src.phone_anchor import AnchorTable, OkwwRecognizer, default_anchors

table = AnchorTable(default_anchors(), path='assets/phone_anchors.json')
recognizer = OkwwRecognizer(self)          # self 是 BaseWWTask 子类

result = table.run_action('space', self.frame, lambda x, y: self.click(x, y),
                          lambda: self.frame, recognizer)
if not result.ok:
    self.log_warning(f'{result.key} 失败：{result.failure}｜{result.detail}')
```

切角色后：`table.invalidate('character_bound')`。锚点值改动只改 `assets/phone_anchors.json`，
不碰代码。

## 五、还没落地的部分（明确列出来）

1. **锚点值待实机标定**：`attack/e/q/r` 的 `value` 为空（图标随角色变，必须先抓当前角色模板）；
   `minimap` 模板 `assets/phone_ui/minimap.png` 待抓（与 `detect_ui_icons` 的模板目录一致）。没标定前求解会抛 `AnchorNotFound`，
   不会拿旧模板硬点。
2. **业务路径接入**：`src/task/*` 里的固定比例点击还没改走 `run_action`。这一步必须逐条实机过，
   否则等于把没验收的路径换掉。
3. **入口树待补**：A 线任务面板全帧只读到 潮汐任务/潮汐历程/专注模式/追踪/前往，没有「日常/活跃度/纪行」，
   入口到底在 Escape 主菜单还是独立活动页还没定论（已另派子任务探）。
4. **跳跃的可观测量**：坐标 Δ(0,0)、按钮变化 0.013 落噪声带，目前判「不可验证」；
   `verify()` 对没声明 `expect_see/gone` 的锚点直接返回未通过，不用帧差冒充成功。

## 六、回归

```
& <python> -u tests\TestPhoneAnchor.py      # 29 项
& <python> -u tests\TestPhoneOcrGuard.py    # 15 项
```

覆盖：四类失败归因、低分候选拒点、切角色后锚点作废、`run_action` 失败时不点击、锚点表坏条目跳过、
det 只缩不放、超预算记录。
