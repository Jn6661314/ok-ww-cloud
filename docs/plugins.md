# 随包第三方插件

定制版把第三方 OK-WW 插件放在 `ok_import/` 随包分发，走主程序的插件体系：
任务与页签由插件自己的 `manifest.json` 注册，启停状态记在用户数据区
`configs/plugin_switches.json`（不随包覆盖），不开插件就等于没装。

| 插件 | 目录 | 任务名 | 上游 | 收录方式 |
|---|---|---|---|---|
| 命运博弈（方块对决自动对局） | `ok_import/ok_cube_duel/` | CubeDuelBattleTask | [Ryshcyn/ok-cube-duel](https://github.com/Ryshcyn/ok-cube-duel) | 原样收录（MIT） |
| 云鸣潮视角锁 | `ok_import/ok_cloud_pointer_lock/` | 云鸣潮真实鼠标锁 | [Ryshcyn/ok-cloud-pointer-lock](https://github.com/Ryshcyn/ok-cloud-pointer-lock) | 适配版（见下） |

## 命运博弈

进战斗后自动接管：2.0X 倍速、点掉开局效果/教学弹窗、开局图标实锤（徽记 + 收藏品 OCR）、
投掷/选骰/重投/结算。决策是离线精确 DP（`data/dp_tables.npz`），骰子识别是 29 类小网络
（`data/dice_net.npz`），活动字体数字单独一套 `data/digit_bank.npz`，覆盖全 7 徽记 × 42 场地规则。
零额外依赖（只要 numpy），不联网，插件页右上角自带「更新插件」（指向作者 Release）。

注意：它的「更新插件」会把工作副本换成上游最新版；随包版本只在 OK-WW 本体升级时回填。

### 失败自动重开（定制版增量）

上游 v1.2.1 的失败结算只点「确定」，输完就停在结算页等人。作者新版界面里的
「失败自动重开」开关（输了自动点「再次挑战」+「开始挑战」，赢了不点）在收录时还没有 Release，
所以定制版自己补在 `ok_import/ok_cube_duel/CubeDuelBattleTask.py` 与 `vision/regions.py` 两个文件里：

- 失败结算（`BattlePhase.DEFEAT`）时按**文案 OCR**在结算页找「再次挑战」并点它，不写死坐标，
  换分辨率或 UI 微调都能点中；找不到就退回原来的「确定」，两种情况下都会置一个待办标记；
- 下一次停在挑战详情页时，按文案找到「开始挑战」并点掉，重新开局；置位后 25 秒还没点到就
  放弃并把控制权交还玩家（不会在那儿空转）；
- 只有输了才走这条路，赢了完全走原逻辑；
- 开关名 `失败自动重开`，默认开，可在插件设置页关掉。

上游把这条功能发版后，点插件页「更新插件」会用上游实现覆盖本地增量（届时以作者实现为准）。

## 云鸣潮视角锁（适配版）

上游版本的做法是替换 `ok.device.capture_methods.browser.FAKE_POINTER_LOCK_JS`，只支持
**真实锁定 / 伪锁定** 两档。定制版这边已经是 **三档（真实锁定 / 绝对坐标 / 伪锁定）** 并且自带
可逆桥接 `LIVE_POINTER_LOCK_BRIDGE_JS`，两套 JS 会互相覆盖：伪锁定的 prototype 被上游刷新
之后，「绝对坐标」档就回不去，而且必须重启才生效。

所以随包这份：

- **不注入任何 JS**，只把插件开关映射到 `BrowserCaptureMethod.set_pointer_lock_mode()`
  和 `apply_hide_cursor()`；
- **删掉了 `plugin_updater.py`**（它会把上游两档版本拉回来覆盖适配层）；
- 语义：**开启 = 真实锁定**（大世界 360° 手动转视角），**关闭 = 绝对坐标**（后台挂机）。
  伪锁定档只保留在「云游戏 → 锁定鼠标模式」配置里做问题复现。

启用后切档是即时的，不重载页面——云游戏重载等于重连加丢进度。

## 鸣谢 / Credits

- **Ryshcyn** —— 两个插件的作者，《命运博弈》的对局决策（离线精确 DP）、29 类骰子网络、活动字体数字识别、42 种场地规则，以及《云鸣潮视角锁》的可逆指针锁桥接思路，都是他做的。本仓库只做接线与适配，插件本身按 MIT 原样分发。
  - https://github.com/Ryshcyn/ok-cube-duel
  - https://github.com/Ryshcyn/ok-cloud-pointer-lock
- **ok-ww / ok-script 上游（ok-oldking）** —— 插件体系（`ok_import` + `manifest.json` + 插件启停）本身就是上游提供的，没有它这两个插件装不进来。

## 与本体更新的关系

插件目录整体由 `restore.py` 同步（`ok_import/ok_cube_duel/`、`ok_import/ok_cloud_pointer_lock/`
与既有的 `ok_import/ok_coco_battle/` 同一条路径）。所以升级 OK-WW 本体时会以随包版本为准，
用户自己从插件页升级过的版本会被覆盖回随包版本——这是当前的已知行为。
