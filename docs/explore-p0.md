# 探索地基 P0（离线部分）

这一层只解决「**知道自己在哪、知道该去哪**」两件事里最底层的读数与数据，不含任何游戏
输入、不注册任务、不改现有任务行为。设计上任何一步失败都只是这一步不可用，不会影响
已经能跑的功能。

配套的上游调研结论（IMAO 能不能移植、许可边界）不在本文档，P0 只记录已落地的代码。

---

## 1. 四个模块

| 模块 | 职责 | 依赖 |
| --- | --- | --- |
| `src/explore/hud_layout.py` | 1600×900 参考布局 → 任意客户区像素（统一缩放 + 三向锚定） | 无 |
| `src/explore/coordinate.py` | 左下角坐标：切图、CTC 贪心解码、文本解析 | `numpy`（推理时才要 `onnxruntime`） |
| `src/explore/calibration.py` | 游戏坐标 ↔ 地图像素线性校准与最小二乘求解 | `numpy` |
| `src/explore/kuro_map_data.py` | 库街区公开接口的点位抓取、缓存、归一化 | 标准库 `urllib` |

`from src.explore import ...` 即可拿到全部公共符号；`kuro_map_data` 也能直接当脚本跑。

## 2. HUD 布局为什么是「一个缩放 + 贴边」

鸣潮的 HUD 不是按宽高分别拉伸的，而是在**一个统一缩放**下贴各自那一侧的边。三条依据都是
在实机多分辨率下量出来的：

- 2560×1600 上小地图直径 **246px** = 154 × 2560/1600，而不是 154 × 1600/900 = 274；
  三条弦（y=150/177/200）只有宽度比能同时对上 → 取 `min(W/1600, H/900)`。
- 2560×1440 与 2560×1600 上左上角那簇控件像素位置完全一样 → 贴上边。
- 坐标读数到客户区底边的空隙在两种画幅下都保持 8..33px → 贴下边。

换算后的框一律取整并裁进画面，所以极小客户区也只会得到空框，不会越界。

```python
from src.explore import layout_for
readout, strip = layout_for(2560, 1600).coordinate_boxes()   # (Pixels, Pixels)
frame_crop = strip.crop(frame)                                # frame[y1:y2, x1:x2]
```

CTC 长条宽高比固定 10:1（`ctc_strip_width = 行高 × 10`，下限 16px），超宽就保留左边裁掉右侧。

## 3. 坐标模型：外部契约

模型**不随包分发**（上游模型是 GPL-3.0 资产，本项目是 AGPL-3.0，混发会让整包许可义务
扩散到第三方资产上）。用的时候自己放进来：

```
<working>/assets/models/coordinate-ctc/coord_ctc.onnx
```

契约（`CoordinateReader` 的默认值，换模型必须对得上）：

- 输入 `float32[1, 3, 32, 320]`，**RGB**，取值 `0..1`，从上到下就是那一行坐标；
- 输出逐帧 logits，形状 `(T, 1, C)` 或 `(1, T, C)`；
- `C = 1 + len(charset)`，第 0 类是 CTC blank，默认字符集 `"0123456789-,"`。

缺文件或缺 `onnxruntime` 时：构造不报错，`available()` 为 `False`，`read_strip()` 抛
`RuntimeError` 并写明该放什么文件。这样探索模块可以在没模型的环境里正常 import 和被测试。

## 4. 点位数据：抓取与缓存

数据全部来自库街区**公开**接口，不需要登录、不需要 cookie：

| 用途 | 地址 |
| --- | --- |
| 资源版本号 | `POST https://api.kurobbs.com/map/core/config/getMapResource`（body `{}`） |
| 层级列表 | `GET https://api.kurobbs.com/map/core/position/getMapStateSelection` |
| 区域层级 | `GET https://web-static.kurobbs.com/mcmap/country/<resource>/country.json` |
| 点位 | `GET https://web-static.kurobbs.com/mcmap/position/<state>/position.json` |
| 物品分类 | `GET https://web-static.kurobbs.com/mcmap/catalog/<resource>/<state>/catalog.json` |

抓取命令（默认落 `configs/explore/kuro`，跟着绿色包走、不进仓库）：

```bash
python -m src.explore.kuro_map_data --stats
python -m src.explore.kuro_map_data --out D:/kuro --states 8 --force
```

缓存布局：

```
configs/explore/kuro/meta.json                 # resource / states / 每个文件的 sha256 与字节数
configs/explore/kuro/<resource>/country.json
configs/explore/kuro/<resource>/position-<state>.json
configs/explore/kuro/<resource>/catalog-<state>.json
```

复用规则：`meta.json` 的 `resource` 与接口当前值一致、state 集合一致、登记的文件都在，
就直接用缓存，不再发静态请求；`--force` 强制重下。

2026-12-26 实测（resource `3538E23D9AF44531BB17D2486E8DF487`，9 个层级）：点位合计
**27,213 个、605 种物品**，position 约 6.5MB（state 8 独占 5.2MB）、catalog 约 2.4MB、
country 55KB。各层级点位数：903 → 462、902 → 238、909 → 706、900 → 415、905 → 236、
8 → 22,088、910 → 59、912 → 473、906 → 2,536。

`load_points()` 返回 `Point` 列表（同一物品多处出现就是多条），坐标缺失的条目直接丢掉；
`load_region_names()` 从 `country.json` 反查 `state_id → 区域名`，不写死中文名，库街区改版
时只用换数据。

**注意坐标口径**：点位里的是原始地图坐标，和游戏左下角读出的世界坐标不是同一个数，中间
必须过 `calibration`。不要把两者混用。

## 5. 校准怎么做

关系是 `map = origin + scale × game`，两个方向共用一个 `scale`（地图没有被拉伸）。

1. 在大地图里挑 3~5 个**特征明确、彼此分散**的目标（传送点、地标），记下它们在库街区地图上的像素位置；
2. 走到每个目标旁边，读游戏左下角坐标；
3. 组成 `Sample(game_x, game_y, map_x, map_y)`，`solve()` 解出三个参数；
4. `rms(samples)` 要小于 2px（`is_usable()` 的默认门槛），超了就说明有点点错或者画面缩放变了。

```python
from src.explore import Sample, solve_calibration
cal = solve_calibration([Sample(-120, 340, 8448.3, 1818.5), ...])
cal.map_to_world(9000, 1500)      # 反向：地图像素 -> 该去哪
cal.is_usable(samples)            # 残差门槛
```

两个样本就能定解（3 个未知量、4 个方程），但那时没有冗余，`rms` 恒为 0 —— 至少 3 个才
能真正验证。

## 6. 离线测试

测试不碰游戏、不碰网络、不需要模型文件（推理用假会话顶替），直接测仓内源码：

```bash
python -u tests/TestExploreHudLayout.py     # 14 项
python -u tests/TestExploreCoordinate.py    # 22 项
python -u tests/TestExploreCalibration.py   # 10 项
python -u tests/TestExploreKuroMapData.py   # 13 项
```

合计 59 项，全部通过。覆盖面：

- 布局：16:9 / 16:10 / 极小客户区、三向锚点、10:1 长条收窄、越界裁切；
- 坐标：全角逗号与夹杂文字、日期不误判、长数字尾段不误判、超范围拒绝、CTC 合并重复帧、
  两种 batch 布局、通道 BGR→RGB、缺模型降级、切图路径；
- 校准：已知变换可复原、2 样本可解、噪声样本被门槛挡住、退化样本报错、正反变换往返；
- 数据：目录与 meta 结构、缓存命中不重下、`--force` 必重下、资源版本变化失效、点位归一化
  丢坏数据、去重、按名称/id/层级筛选、区域名解析。

## 7. 还没做 / 待验证

- **P1 导航闭环**还没开始：需要「大地图截图 → 反解视口变换（缩放与平移）→ 点目标 → 走」，
  这一步至少需要两张实机/云游戏大地图截图加对应坐标读数，属于未验证假设。
- 模型只有契约，没有随包模型；云游戏（视频压缩）与本地客户端画质差异大，可能各需要一版。
- 点位数据和游戏当前版本的地图一致性未逐点位核对，目前只核对了层级与数量级。
