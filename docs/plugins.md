# 随包第三方插件

定制版把第三方 OK-WW 插件放在 `ok_import/` 随包分发，走主程序的插件体系：
任务与页签由插件自己的 `manifest.json` 注册，启停状态记在用户数据区
`configs/plugin_switches.json`（不随包覆盖），不开插件就等于没装。

| 插件 | 目录 | 任务名 | 上游 | 收录方式 |
|---|---|---|---|---|
| 命运博弈（方块对决自动对局） | `ok_import/ok_cube_duel/` | CubeDuelBattleTask | [Ryshcyn/ok-cube-duel](https://github.com/Ryshcyn/ok-cube-duel) | 基于 v1.2.5 + 定制增量（见下，MIT） |
| 云鸣潮视角锁 | `ok_import/ok_cloud_pointer_lock/` | 云鸣潮真实鼠标锁 | [Ryshcyn/ok-cloud-pointer-lock](https://github.com/Ryshcyn/ok-cloud-pointer-lock) | 适配版（见下） |
| 独立空间 | `ok_import/okww_vault/` | `VaultTab`（设置页「独立空间」） | 定制版自研 | 可选安装组件，支持 OS 级隔离容器 / 虚拟机模式，可在插件管理页启用/停用 |

## 命运博弈

进战斗后自动接管：2.0X 倍速、点掉开局效果/教学弹窗、开局图标实锤（徽记 + 收藏品 OCR）、
投掷/选骰/重投/结算。决策是离线精确 DP（`data/dp_tables.npz`），骰子识别是 29 类小网络
（`data/dice_net.npz`），活动字体数字单独一套 `data/digit_bank.npz`，覆盖全 7 徽记 × 42 场地规则。
随包版本基于上游 **v1.2.5** 源码（含上游 1.2.2–1.2.5 的选骰卡住修复等），在它之上重打了定制增量。
零额外依赖（只要 numpy），不联网。**定制版插件页的「更新插件」不会再用上游整包覆盖**
（点了只提示「这是 ok-ww 定制版内置插件，请随 ok-ww 版本更新」），防止把下面的失败自动重开增量冲掉；
上游新版由 OK-WW 本体发版时合入，`restore.py` 也会在本体升级时以随包版本回填。

### 失败自动重开（定制版增量）

上游 v1.2.1～v1.2.5 的失败结算都只点「确定」，输完就停在结算页等人。定制版在
`ok_import/ok_cube_duel/CubeDuelBattleTask.py`、`vision/regions.py`、`vision/battle_recognizer.py`
里补了这条开关（默认开，可在插件设置页关掉），并做了加固：

- 失败结算（`BattlePhase.DEFEAT`）时按**文案 OCR**在整条底栏（`RESULT_RETRY_SEARCH: (0.18, 0.74, 0.97, 0.99)`）
  找「再次挑战 / 重新挑战」并点它，不写死坐标；精确 `match=` 没命中时会把整块区域 OCR 一遍按包含匹配
  （「再次 / 重新 / 重来 / 再战 / 重试」）找按钮，只点命中的盒子，不盲点；找不到就退回原来的「确定」；
- 结算页标题/确定读丢时，`detect_phase` 只要在底栏 OCR 到「再次挑战 / 重新挑战」也判为 `DEFEAT`，
  不会因为漏字落到 `OUT_OF_BATTLE` 而完全没动作；
- 点过「再次挑战」或「确定」后置待办标记，下一次停在挑战详情页时按文案找到「开始挑战」并点掉重新开局，
  3 秒冷却防止重复点击；置位后 25 秒还没进战（超时）就放弃并交还控制权给玩家；真正进战后清掉待办；
- 只有输了才走这条路，赢了完全走原逻辑。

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

## 独立空间（可选组件插件）

目录 `ok_import/okww_vault/`，`manifest.json` 只注册 `custom_tabs: [["VaultTab", "VaultTab"]]`，没有任务；启停与其他插件一样走 `configs/plugin_switches.json` 与插件管理页的「启用插件 / 停用插件」按钮。停用后「独立空间」页签不创建，`vault/` 子包也不会被导入。插件本身默认未安装容器（`vault.json` 中 `enabled: false`），需要在页签内点「安装隔离空间」才生效。

- **OS 级隔离容器（默认 `backend=container`）**：Medium IL 受限令牌、独立窗口站/桌面、Job Object、私有环境块与私有运行时镜像；不依赖 Hyper-V / VMware / Windows Sandbox。
- **虚拟机模式（`backend=vm`）**：`vault/vm_provider.py` 自动探测 VMware Workstation（`vmrun.exe`）、VirtualBox（`VBoxManage.exe`）、Hyper-V（`Get-VM`）、QEMU（`qemu-system-x86_64`），也可填写自定义启动/停止命令；支持 `{name}` / `{path}` / `{host}` / `{port}` / `{token}` 占位符。启动 VM 前宿主桥改为监听 `0.0.0.0:8766`，并把 `configs/dualpc.json` 写为 `http://<宿主机 IP>:8766`，在虚拟机内的 okww 导入该配置即可连桥。
- 命令行入口：`python ok_import/okww_vault/vault/vault_launcher.py doctor|install|start|status|stop|uninstall`；`install --backend vm --vm-provider vmware --vm-path <.vmx> --bridge-host <宿主机 IP>`。
- **边界**：容器模式不引入虚拟机硬件特征，虚拟机模式会引入；两种模式都不承诺绕过 ACE 检测或防封。

## 鸣谢 / Credits

- **Ryshcyn**（Copyright (c) 2026 Ryshcyn）—— 两个插件的唯一作者与版权持有人：
  - [Ryshcyn/ok-cube-duel](https://github.com/Ryshcyn/ok-cube-duel)（MIT）：《命运博弈》的对局决策（离线精确 DP 价值表）、29 类骰子网络、活动字体数字识别、42 种场地规则与 40 方块数据；本仓库基于上游 v1.2.5，另加「失败自动重开」定制增量。
  - [Ryshcyn/ok-cloud-pointer-lock](https://github.com/Ryshcyn/ok-cloud-pointer-lock)（MIT）：《云鸣潮视角锁》的可逆指针锁桥接思路；本仓库为不注入 JS 的三档适配版。
- **ok-ww / ok-script 上游（ok-oldking）** —— 插件体系（`ok_import` + `manifest.json` + 插件启停）本身就是上游提供的，没有它这两个插件装不进来。

### 贡献者署名与许可落点

两个随包插件的源码文件头均保留 `Copyright (c) 2026 Ryshcyn` 与 MIT 许可指向，完整 MIT 许可声明随包存放在：

- `ok_import/ok_cube_duel/LICENSE`
- `ok_import/ok_cloud_pointer_lock/LICENSE`

完整 MIT 许可声明（两插件相同）：

```text
MIT License

Copyright (c) 2026 Ryshcyn

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 与本体更新的关系

插件目录整体由 `restore.py` 同步（`ok_import/ok_cube_duel/`、`ok_import/ok_cloud_pointer_lock/`、
`ok_import/okww_vault/` 与既有的 `ok_import/ok_coco_battle/` 同一条路径）。所以升级 OK-WW 本体时会以随包版本为准，
用户自己从插件页升级过的版本会被覆盖回随包版本——这是当前的已知行为。
