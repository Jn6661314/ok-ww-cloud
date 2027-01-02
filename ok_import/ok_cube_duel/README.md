<div align="center">
  <a href="https://github.com/Ryshcyn/ok-cube-duel">
    <img src="docs/images/logo.png" width="160" height="160" alt="OK-WW 命运博弈 Logo">
  </a>
</div>

<div align="center">

# ok-cube-duel

_✨ OK-WW「命运博弈」插件 · 方块对决自动对局托管 / 全徽记、收藏品与 42 种场地特殊效果适配 ✨_

<a href="./LICENSE">
  <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="license">
</a>
<a href="https://github.com/Ryshcyn/ok-cube-duel/releases">
  <img src="https://img.shields.io/badge/version-v1.2.5-orange.svg" alt="release">
</a>
<img src="https://img.shields.io/badge/OK--WW-v3.8.4%2B-brightgreen.svg" alt="ok-ww">
<img src="https://img.shields.io/badge/platform-Windows-blue.svg" alt="platform">
<img src="https://img.shields.io/badge/deps-zero%20extra-lightgrey.svg" alt="zero-deps">

</div>

---

## 📖 介绍

面向《鸣潮》活动 **「方块对决·命运博弈」** 的 **OK-WW** 自动对局插件（原生支持本地端与**云·鸣潮**）：点击「开始挑战」进入战斗后自动接管整场对局直至结算。
- **建议云鸣潮使用,挂一晚上都没事。简单凑一套骰子，先去打boss，再回来清剩下小怪会容易很多！！！**
- 实测6徽记通关关底boss，除了深岩其他都是预设通关

> 原生兼容 **OK-WW v3.8.4+**，直接放入 `working\ok_import\ok_cube_duel\` 即可加载，无需安装任何额外依赖。

### ✨ 核心特性

- **无感自动对局（后台监听）**：在大世界、选关与挑战详情页完全静默不抢鼠标；进入战斗后自动切换 `2.0X` 倍速、点掉开局特殊效果与教学弹窗、完成投掷/选骰/重投/结算，并在结算界面自动点击「下一步」与「下一个对手」（找不到时回退「确定」）。
- **开局实锤识别 + `0–9` 专用数字识别 + 29 类 3D 骰子神经网络**：
  - 进局首回合自动点击左下角核心徽记与 1~3 槽收藏品图标，直接 OCR 右侧详情弹窗确认精确中文名与徽记等级（遇到生僻字自动触发单槽图像兜底），并在「信息」面板与日志实时展示。
  - **专用 `0–9` 活动字体数字识别器（`digit_bank.npz`，`10 KB`，`<1ms`）**：基于实机窄体字模做轮廓+梯度双通道识别，彻底消除通用 OCR 将 `3↔5` 误判导致斩杀线算错的问题，并配合理论分与血量跳变双校验防线；相位检测重排瘦身，选骰单帧 OCR 次数压至 `≤10` 次。
  - **29 类 3D 骰子神经网络 `DiceNet`（`44 KB`，`<0.3ms`）+ 重投减法追踪**：支持挑战详情无感缓存 6 骰池、2 帧防抖与回合内 `remaining_dice_pool` 逐掷扣减（已选骰绝不重复误认），精准区分紫色骰子本体与外围减益光环，日志逐掷输出 `[场上骰子]` 与 `[方案对比] Top1 vs Top2` 明细。
- **精确 Bellman DP 决策引擎 + 特殊骰 `face_probs` 精确留骰**：
  - **离线精确 DP 价值表（`dp_tables.npz`，`82 KB`，纯 `numpy` 零重依赖）**：覆盖 7 大核心徽记全等级（L1–L3）与热焰炽炎态，3000 回合标准基准较旧启发式全面提升（聚响 L3 **+15%~18%**、共舞 L3 **+5.7%**、命运 **+3.8%**、深岩 L3 **+3.1%**）。
  - **出牌前按真实 `face_probs` 计算“出哪颗、留哪颗”**：剩 1~3 颗骰时直接精确枚举每颗剩余骰子的真实各面概率与暗金复制、双黑曜 50% 同点、星痕万能、深黄锁点、钻石/桂冠保底机制（`≤216` 态，`<5ms`），同点数自动优先挑普通骰、把高收益特效骰留在重投池，临近斩杀线自动切换斩杀概率目标。
  - **全 7 徽记全等级 + 回合级收藏品 + 42 场地规则**：补齐深岩 L2/L3、灵药角标模板识别与次数上限、热焰灼热能量与炽炎 DP、不夜标记≥3 首投 2 点与 L3 结算伤害；落地 `含虫琥珀`、`愚人之船`、`赤红/黄铜钥匙`、`澈电晶体`、`激励之手`、`珠光贝母`、`偏斜裂隙`、`萃能/棱镜/晶体阵列`、`随身听`、`口袋相机` 等回合级收藏品，以及 `倾覆·Ⅱ/Ⅳ`、`焚燃·Ⅲ/Ⅴ`、`律令·Ⅲ/Ⅶ/Ⅺ`、`衡平·Ⅹ` 等全部 42 种场地词条。
- **中途接管与选骰高亮闭环自愈**：对局中途开关任务自动读取左上角场地特殊效果（非场地弹窗绝不覆盖已识别规则）；每次点选骰子后强制闭环核对每颗骰子实际高亮态并自动补点，若因云端延迟漏选则拦截重投防单骰空掷，防卡死、防重投连点。
- **插件内一键更新**：页面右上角「更新插件」按钮直接检查 GitHub Release、下载并交给主程序暂存，重启 OK-WW 生效，不依赖被隐藏的 Plugins 页。

---

## 🖼️ 效果示例

**插件界面：右上角一键更新 + 实时展示核心徽记、收藏品、场上骰子明细与当前决策**

![命运博弈插件界面](docs/images/ui-preview.png)

**自动对局：开局点击实锤徽记/等级与 1~3 槽收藏品，全要素视觉识别与动态止盈决策**

![自动对局界面](docs/images/battle-preview.jpg)

---

## 💿 安装

> **OK-WW v3.8.4 起「插件」页默认隐藏**
>
> v3.8.4 把 `working/config.py` 里的 `'plugin'` 设为 `False`，左侧不再创建 Plugins 页。已安装的插件仍会加载，只是没有图形入口安装/更新。
> - **v3.8.4 及更新**：按下方「手动安装」解压放入 `working\ok_import\ok_cube_duel\` 即可；安装后可直接用插件内的 **「更新插件」** 按钮在线更新。
> - **v3.8.3 及更早**（或手动恢复 Plugins 页）：可通过 Plugins 页 **Add from GitHub** / **Add from ZIP** 安装。

### 懒人方式：AI Agent 一键安装（Antigravity / Claude Code / Cursor / Codex 等）

如果你正在使用任意桌面/终端 AI Agent，直接把下面这段提示词复制发给它，即可自动找目录、拉取最新 Release 并完成解压校验：

```text
请帮我安装 OK-WW「命运博弈」插件（https://github.com/Ryshcyn/ok-cube-duel）：
1. 查找我电脑上的 OK-WW 安装目录（包含 data\apps\ok-ww\working 的路径），若未找到请先向我确认路径；
2. 检查 OK-WW 是否正在运行，若在运行先提醒我退出（含系统托盘）；
3. 从 https://github.com/Ryshcyn/ok-cube-duel/releases/latest 下载最新的 ok-cube-duel-*.zip；
4. 解压并覆盖安装到 <OK-WW目录>\data\apps\ok-ww\working\ok_import\ok_cube_duel\（目录名必须是下划线 ok_cube_duel，确保 manifest.json 与 CubeDuelBattleTask.py 位于同一层）；
5. 校验 manifest.json 与 data/ 资产完整后，提醒我重新启动 OK-WW 生效。
```

### 推荐方式：手动安装（OK-WW v3.8.4+，无需 Plugins 页）

1. 前往 [Releases](https://github.com/Ryshcyn/ok-cube-duel/releases) 下载 `ok-cube-duel-<版本>.zip`。
2. **完全退出** OK-WW（包括系统托盘）。
3. 将压缩包解压到 `OK-WW 安装目录\data\apps\ok-ww\working\ok_import\ok_cube_duel\`（若没有 `ok_import` 文件夹，直接新建即可）。
4. 确认解压后的目录结构为 `ok_import\ok_cube_duel\manifest.json`，且 `manifest.json` 与 `CubeDuelBattleTask.py` 在同一层。
5. 启动 OK-WW，左侧出现 **「命运博弈」** 页面即安装成功。

> [!WARNING]
> **目录名必须是 `ok_cube_duel`（下划线）**，不能是 `ok-cube-duel`（连字符）。若目录名与 `manifest.json` 里的 `file_name` 不一致，OK-WW 会静默跳过该插件。

<details>
<summary>从 GitHub / ZIP 安装（需 Plugins 页）</summary>

- **从 GitHub**：OK-WW → **Plugins** → **Add from GitHub**，填入 `https://github.com/Ryshcyn/ok-cube-duel`，选择 Release 中的 `ok-cube-duel-<版本>.zip` 安装。
- **从本地 ZIP**：下载 Release ZIP → OK-WW → **Plugins** → **Add from ZIP**。首次安装直接生效，覆盖安装按提示重启 OK-WW。

</details>

<details>
<summary>本地源码一键打包并安装</summary>

```powershell
D:\ok-ww\data\apps\ok-ww\python\python.exe scripts\build_plugin.py --install
```

脚本会自动打包 `dist/ok-cube-duel-<版本>.zip` 并覆盖安装到 `working\ok_import\ok_cube_duel`，重启 OK-WW 生效。

</details>

---

## 🔄 更新与卸载

- **插件内一键更新（推荐，v3.8.4+ 无需 Plugins 页）**：在左侧 **「命运博弈」** 页面右上角点击 **「更新插件」**——插件会自动检查 GitHub Release、下载新版压缩包并交给 OK-WW 主程序暂存，重启 OK-WW 后自动应用生效。
- **有 Plugins 页**：点 **Update to vX.Y.Z** 暂存更新，按提示重启 OK-WW 生效；重启前可点 **Cancel pending change** 取消。
- **手动覆盖更新**：到 [Releases](https://github.com/Ryshcyn/ok-cube-duel/releases) 下载新版 ZIP，完全退出 OK-WW，解压覆盖 `working\ok_import\ok_cube_duel` 后重启。
- **卸载插件**：完全退出 OK-WW，直接删除 `working\ok_import\ok_cube_duel` 文件夹即可。

> 诊断截图保存在 `working\logs\ok_cube_duel\`，更新或卸载不会影响游戏本体与其他任务配置。

---

## 🎉 使用与配置说明

在左侧 **「命运博弈」** 页面开启 **自动对局** 即可常驻待机；你照常配队、选 NPC、选关并点击 **「开始挑战」**，进局后自动托管到结束。

| 选项 | 默认值 | 说明 |
| :--- | :---: | :--- |
| **策略风格** | `均衡` | 控制重投期望系数与止盈门槛，详见下方三种风格介绍 |
| **自动2倍速** | 开启 | 检测到当前为 `1.0X` 时自动切换至 `2.0X` |
| **结算自动继续** | 开启 | 胜负结算自动点击「下一步」与「确定」 |
| **超时保存现场** | 开启 | 单状态停滞超 20 秒自动保存现场截图与状态 JSON 至 `logs/ok_cube_duel/` |

### 🎯 三种策略风格介绍

| 风格 | DP 续投系数 | 止盈机制 | 核心特点与适用场景 |
| :--- | :---: | :---: | :--- |
| **保守** | `0.93x` | DP 动态提前止盈（连击 `≥2400` 止盈） | 降低空掷丢分风险，适合 **空掷扣血（焚燃·Ⅰ/衡平·Ⅷ）**、**重投减半（焚燃·Ⅲ）** 或残血稳吃低保局。 |
| **均衡** | `1.00x` | 精确 Bellman DP 最优止盈 | 严格最大化每回合数学期望（含各徽记 L1–L3、收藏品与特殊骰真实概率），日常挂机与高难关卡综合表现最稳最强。 |
| **激进（推荐）** | `1.06x` | DP 偏搏连击与高爆发 | 更积极追 6 骰全消连击与单回合极限爆发，适合 **聚响/深岩/共舞速杀** 或 **倾覆·Ⅱ（需连击斩杀）** 关卡。 |

> 提示：云·鸣潮玩家强烈建议搭配另一款插件 [**ok-cloud-pointer-lock（云鸣潮视角锁）**](https://github.com/Ryshcyn/ok-cloud-pointer-lock)，大世界 360° 手操找 NPC 与后台挂机一键实时切换，无需重启。
> **推荐以云鸣潮方式运行，实测24小时0封号**。

---

## 🧠 识别与算法说明

| 模块 | 实现方式 |
| :--- | :--- |
| **规则数据** | 内置 `data/fatedice_rules.json`（40 方块含真实 `face_probs`、7 玩家核心徽记全等级、47 收藏品结构化效果、49 计分项、42 场地特殊效果） |
| **视觉与模型资产** | `data/icon_bank.npz`（`310 KB`）+ 29 类 3D 骰子神经网络 `data/dice_net.npz`（`44 KB`，`<0.3ms`）+ 专用 `0–9` 数字识别库 `data/digit_bank.npz`（`10 KB`，`<1ms`，根治 `3↔5` 误识）+ 精确 DP 表 `data/dp_tables.npz`（`82 KB`），全程纯 `numpy` 零重依赖 |
| **战斗识别** | 开局点击左下角实锤徽记/等级与 1~3 槽收藏品 + 灵药点数模板 + 2D 菱形点数模板（1~6 + 选中态）+ 2 帧防抖 + 重投剩余骰池减法追踪 + 外环减益光环检测 |
| **决策引擎** | 精确 Bellman DP 查表 + 剩 1~3 骰按真实 `face_probs` 精确枚举（`≤216` 态）+ 可及斩杀概率目标 + 回合级收藏品/场地精确建模 + 选骰后高亮态与得分双闭环校验 |

---

## ⚠️ 安全提醒

- 请保持游戏客户端为 **简体中文、16:9 分辨率**（以 1920×1080 基准自适应缩放）。
- 本插件仅通过截图识别与模拟点击完成界面操作，不读取游戏内存、不修改游戏文件。
- 使用第三方自动化辅助工具存在一定账号风险，请自行评估并承担使用后果。

---

## 📄 许可证

本插件基于 [OK-WW](https://ok-script.com/ok-ww) 与 [ok-script](https://ok-script.com) 开发，采用 **MIT** 开源许可证。
版权所有：Copyright (c) 2026 Ryshcyn，完整 MIT 许可声明详见 [LICENSE](LICENSE)。

---

## ok-ww-cloud 定制版增量

- 本目录基于上游 **v1.2.5**，额外内置「**失败自动重开**」开关（默认开）：输掉对局时在结算页自动点
  「再次挑战」，回到挑战详情页再自动点「开始挑战」；赢了不点。开关名 `失败自动重开`，可在插件设置里关闭。
- 定制版插件页的「更新插件」按钮不会再用上游整包覆盖（会冲掉失败自动重开增量）；
  上游新版由 ok-ww 本体发版时合入，上游作者更新见 https://github.com/Ryshcyn/ok-cube-duel 。
