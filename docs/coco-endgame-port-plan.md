# coco-ww v2.0.0 自动打本移植方案（评估稿，未实施）

> 目标：把 wk321425/coco-ww v2.0.0 的**逆境深塔 / 终焉矩阵 / 冥歌海墟**自动打本，
> 评估移植到本仓库当前基线（官方 ok-ww **v3.8.24** + 云游戏/手机投屏定制，HEAD `4fb4106`）。
> 本文件只包含**调查结论与决策依据**，没有改动任何生产代码、没有 restore、没有发布。

---

## 0. 先给结论

你原来的判断是对的，而且实测比"8354 行"更大：

| 口径 | 行数 | 说明 |
|---|---:|---|
| 你给的数字 | 8,354 | endgame 15 文件 + 3 个 Task |
| **实际依赖闭包（静态 import 递归）** | **约 31,300 行 Python** | 再把 63 个角色文件、战斗底座、GUI、数据资源算进来 |
| 涉及的文件数 | **约 88 个新增 + 13 个需融合 = 约 100 个 Python 文件**，另加 3 类资源目录 | 详见第 2 节 |

**核心障碍不是 15 个 endgame 文件本身，而是它们站在 coco 自己裁剪过的整套底座上：**

1. `src/endgame/team_code.py` 直接引用 `CustomCharLoader.TEAM_CODE_OVERRIDE_BUILTIN` —— 我们没有这个符号（也没有 `TeamVariants`、`Workshop`）；
2. coco 的工坊仓库是 `wk321425/coco-ww-char-code`（11 MB 队伍数据），我们是 `yamadafz` + `gangtaiyouxi-alt` 的 57 队/94 配置快照 —— **数据源完全不同**；
3. `BaseCombatTask` 差 996 行（含 `TeamChangedException`）、`BaseChar` 差 351 行（含 3 个精确等待符号）、`BaseWWTask` 差 2,189 行、`CombatCheck` 差 580 行 —— 都是**双方各自大改过的同一批文件**，不能整文件覆盖；
4. 三个 Task **没有任何 browser / phone_mirror / adb 判断**，全是 2560×1440 PC 客户端相对坐标 + `click_relative`。这套东西直接放进我们的云游戏/投屏环境，就是下一次"OCR 正常但点击偏移"的来源；
5. 入口不在任务页，而在 coco 新增的「自动打本」GUI 页（EndgameTab 2,549 行 + HomeTab 1,535 + DashboardTab 679）。

**推荐路线：先走方案 C（只落算法/规划层 + 手动配队，PC 端先验证）**，
效果确认后再决定是否升级到方案 B（补符号桥 + 引入 coco 工坊轴）。**不建议方案 A 全量镜像。**

---

## 1. 证据来源

- coco 源码：`_coco_study/coco`，git HEAD `ee01fa1 v2.0.0`，`LICENSE.txt` = AGPL-3.0 原文。
- 我们的基线：`%LOCALAPPDATA%/ok-ww/data/apps/ok-ww/working`（v3.8.24 + 已 restore 的定制）与 `ok-ww-cloud/`。
- 静态分析脚本（只读）：`_coco_study/analyze_deps.py`、`analyze_diff.py`；原始输出 `deps.txt`、`diffs.txt`。
- 行数/diff 均为脚本实测（unified diff 的 `+/-` 行计数），不是估算。

---

## 2. 到底要搬多少东西

### 2.1 依赖闭包统计（从 15 个 endgame + 3 个 Task 递归 import）

| 分组 | 文件数 | 行数 | 我们有没有 | 处理 |
|---|---:|---:|---|---|
| `src/endgame/` | 15 | 5,478 | **全无** | 新增 |
| `src/task/`（Tower/Matrix/Wastes） | 3 | 2,893 | **全无** | 新增 |
| `src/task/`（其余底座：BaseCombatTask/BaseWWTask/AutoCombatTask/BossBook/con_ring 等） | 9 | 4,206 | 有 6 个，但全部被改过 | 逐方法融合 |
| `src/char/`（BaseChar/CharFactory/CustomCharLoader + 60 个角色文件） | 63 | 10,180 | 定制层只有 4 个同名覆盖（另有 1 个我们自己的 helper） | 底座融合 + 按需补角色 |
| `src/combat/`（CombatCheck / FKeyStart） | 2 | 729 | CombatCheck 有（差 580 行），FKeyStart 无 | 融合 + 新增 |
| `src/` 其他（Labels/foreground_input/game_launcher/net_ssl/WWScene） | 5 | 1,127 | 全无 | 按需新增 |
| `src/gui/`（EndgameTab/HomeTab/DashboardTab/CharacterCodeTab） | 4 | 6,725 | 3 个全无，CharacterCodeTab 有（差 662 行） | GUI 入口必做 |
| `config.py` / `src/globals.py` | 2 | — | 都有（分别差 480 / 230 行） | 注册任务与 tab |
| `ok-script` 框架 | 13 | 2,755 | 都有 | 不动 |

**资源（不在 import 图里，但运行必需）：**

| 资源 | 体积 | 用途 | 我们现状 |
|---|---:|---|---|
| `assets/char_heads/` | 2.9 MB / 60 张 + variants | 编队页头像识别模板（`REF_WIDTH=2560`） | 无 |
| `configs/custom_teams/` | 11 MB | coco 工坊队伍代码 | 无；我们的 `workshop_cache/` 是另一套结构 |
| `assets/templates/` | 2.9 MB | 页面/按钮模板 | 有同名目录，内容需核对 |
| `assets/echo_model/` | 37 MB | 声骸识别 | 已有同名目录 |

### 2.2 endgame 15 文件逐个依赖

| 文件 | 行 | 作用 | 关键依赖 | 冲突 |
|---|---:|---|---|---|
| `__init__.py` | 5 | 包标记 + `wastes_tokens` 再导出 | — | 无 |
| `axis_catalog.py` | 616 | 轴目录：从工坊队伍代码里读类别/号位/命座/形态；`MODE_TOWER/MATRIX/WASTES` | `BaseChar.Elements`、`CharFactory.char_dict`、`CustomCharLoader` 6 个符号、`TeamVariants.VARIANT_FOLDER`、`Workshop.fetch_all_workshop_teams` | **高**：缺 `TeamVariants`/`Workshop` |
| `characters.py` | 210 | 角色显示名→类、双模态、漂泊者形态 | `BaseChar`、`CharFactory`、`CustomCharLoader.get_english_char_name` | 中 |
| `formation.py` | 1,078 | 编队页识别：滚列表、认头像、读疲劳；`REF_WIDTH=2560` | `BaseChar.Elements`、`assets/char_heads` | **高**：识别模板与坐标 |
| `last_runs.py` | 62 | 上期成绩持久化 | 无内部依赖 | 低，可直接搬 |
| `matrix_buffs.py` | 167 | 矩阵增益标题 OCR/选择记录 | `characters.ROVER` | 低 |
| `matrix_run.py` | 373 | 矩阵流程状态机与页面判定 | `axis_catalog`、`characters`、`planner`、`tower_run` | 中 |
| `planner.py` | 1,325 | **核心**：配队规划、评分、疲劳/链数约束、三玩法分配 | `BaseChar`、`CharFactory`、`CustomCharLoader.normalize_team`、`axis_catalog`、`characters` | **高**：依赖轴目录输出 |
| `roster.py` | 267 | 角色/链数名册读写 | `Config`、`BaseChar`、`characters` | 低 |
| `settings.py` | 187 | 玩法选项（队数/层/是否打稳态等） | `axis_catalog`、`planner`、`wastes_run/tokens` | 低 |
| `team_code.py` | 119 | 任务期间切换队伍代码；`TEAM_CODE_OVERRIDE_BUILTIN` | `CustomCharLoader` 3 个符号、`TeamVariants` 3 个符号、`Workshop.download_workshop_archive` | **最高**：4 个符号我们都没有 |
| `tower_run.py` | 122 | 深塔页面判定/层任务生成 | `axis_catalog`、`characters`、`planner` | 低 |
| `wastes_run.py` | 723 | 海墟页面、令牌/抗性识别 | `BaseChar`、`axis_catalog`、`characters`、`planner`、`wastes_tokens` | 中 |
| `wastes_tokens.py` | 224 | 海墟增益令牌图鉴 | `BaseChar.Elements`、`characters` | 低 |

### 2.3 三个 Task 逐个依赖

| 文件 | 行 | 作用 | 关键依赖 | 冲突 |
|---|---:|---|---|---|
| `TowerTask.py` | 1,004 | 深塔全流程：进塔/看层/编队/打/结算 | `BaseCombatTask`（含 `TeamChangedException`）、`TowerTask` 自身被 WastesTask 复用、`win32gui/api/con`、`formation` 常量 | **高**：PC 坐标 + 异常类缺失 |
| `MatrixTask.py` | 1,097 | 矩阵全流程（稳态/奇点、增益选择） | `BaseCombatTask`、`TowerTask`、`matrix_buffs/run/planner` | **高** |
| `WastesTask.py` | 792 | 海墟全流程（上下半、令牌） | `BaseCombatTask`、`TowerTask`、`wastes_run/tokens` | **高** |

三者共同点：**从「自动打本」页启动，不在任务页注册**（coco `config.py` 注释明确），
所以只改 Task 不改 GUI = 用户没有入口。

---

## 3. 冲突点详解

### 3.1 角色库底座（最硬的骨头）

`_coco_study/diffs.txt` 实测：

| 文件 | coco 行 | 与我们的 diff | coco 独有符号 |
|---|---:|---:|---|
| `src/char/CustomCharLoader.py` | 1,010 | 269 | `TEAM_CODE_OVERRIDE_BUILTIN`、`SHARED_TEAM_MODULES`、`collapse_shared_modules`、`inline_shared_modules`、`make_work_folder`、`team_runs_custom_code`、`_top_level_bindings` 等 17 个 |
| `src/char/CharFactory.py` | 277 | 169 | 我们反而多 4 个（`build_char_by_canonical`、`resolve_char_alias` 等）；`apply_team_char_classes` 差 64 行 |
| `src/char/BaseChar.py` | 1,284 | 351 | `CharPerformTimeout`、`PreciseWaitPaused`、`precise_wait_blocked`、`PRECISE_WAIT_SLICE`；`BaseChar` 类体差 313 行 |
| `src/char/TeamVariants.py` | 276 | **新增** | 同队多份轴存档（工坊换轴不丢代码） |
| `src/char/Workshop.py` | 159 | **新增** | 工坊联网下载，仓库写死 `wk321425/coco-ww-char-code` |

其余 59 个角色文件里：**17 个与官方 v3.8.24 完全一致，44 个被 coco 改过**（其中 4 个我们已有定制覆盖），
**2 个是 coco 新增**（`TeamVariants`、`Workshop`）。改过的多数 diff 10~60 行，个别如 `Lucilla` 214 行、
`Encore` 106 行、`Lily` 123 行。这些差异是 coco 的轴在实机里"打得像样"的关键，不能只看行数忽略。

**这意味着**：哪怕只搬 3 个 Task，运行时也会在 `TeamChangedException` / `TEAM_CODE_OVERRIDE_BUILTIN` 处直接 ImportError；
再往下走，角色轴的等待节奏与异常退出机制也和我们的定制版本不同。

### 3.2 战斗底座（双方都大改过）

| 文件 | diff | 冲突性质 |
|---|---:|---|
| `src/task/BaseCombatTask.py` | 996 | coco 多 `TeamChangedException`（换队时中断整段战斗并重试）；我们多 `cloud_con_tolerance()` / `_is_phone_mirror()` / `widen_color_range()` 等云游戏/投屏适配。类体差 855 行 |
| `src/task/BaseWWTask.py` | 2,189 | 双方各自大改；我们多 `phone_mirror_combat_no_move`。**这是全仓库最贵的合并点** |
| `src/combat/CombatCheck.py` | 580 | coco 多 4 个 BOSS 血量条/确认秒数常量；我们有大量投屏阈值放宽 |
| `src/task/AutoCombatTask.py` | 226 | 换队异常处理接入点 |
| `src/task/MouseResetTask.py` | 5 | 可忽略 |

**结论：这几个文件只能"挑方法合并"，不能整文件覆盖**，否则会抹掉云游戏兼容模式、协奏环放宽、投屏禁移动等已上线功能。

### 3.3 GUI 入口

- `EndgameTab.py`（2,549 行，新增）：选玩法/层/队、手动配队、推荐配队、下载轮椅轴、启动打本按钮。
- `HomeTab.py`（1,535 行，我们无）：Coco 的裁剪版首页，含打本按钮。**我们不能直接替换**（我们是完整 ok-ww 首页 + 多账号）。
- `DashboardTab.py`（679 行，新增）、`CharacterCodeTab.py`（我们 1,828 行，差 662 行）：工坊/角色代码页。
- `config.py` 差 480 行：coco 注册 3 个 Task + `EndgameTab` + tab 列表；我们要在保留现有全部配置的前提下插入。

实际做法是**把 EndgameTab 的启动按钮接到我们自己的首页**，不引入 coco 的 HomeTab/DashboardTab。

### 3.4 设备/模式不兼容（对本项目尤其重要）

三个 Task 的页面判定全是 2560×1440 实机量出的相对坐标 + `click_relative`，
代码里 `grep is_browser / is_adb / is_phone_mirror` **零命中**：

- 云游戏：浏览器窗口画布 1600×900 黑边、WebRTC 缩放与坐标契约不同（刚修过"识别框偏移"）；
- 手机投屏：低清 + 触点映射 + 战斗禁移动，头像识别模板尺寸和 PC 完全不同；
- 因此**这三个 Task 只能保证 PC 客户端路径**，云游戏/投屏需另做一层坐标与交互适配（不是配置开关能解决的）。

### 3.5 基线与数据

- coco 基于 v3.8.0，我们是 v3.8.24（含 4 个官方版本的功能与修复），官方中间改动会与 coco 的裁剪版冲突。
- 工坊数据源不同：coco 仓库 `wk321425/coco-ww-char-code` vs 我们的 `yamadafz`/`gangtaiyouxi-alt` 快照。
  队列结构也不同（`configs/custom_teams/<A__B__C>/` vs 我们的 `workshop_cache/teams/*.json`）。
- `requirements.txt`：coco 用 `onnxocr-ppocrv5`，我们用 v6；我们另有 `playwright/greenlet/opencc`。不能整份替换。

---

## 4. 三档实施方案与工作量

> 人日 = 1 人 8 小时纯开发；**不含你实机验收时间**（按项目约定，我不做实机验证）。
> 估算基于"逐方法融合、不整文件覆盖"的保守做法。

### 方案 A：全量镜像 coco 打本栈（不推荐）

| 阶段 | 内容 | 人日 | 风险 |
|---|---|---:|---|
| A1 | 63 个角色文件 + 底座 5 文件整体覆盖 | 8–12 | 抹掉云游戏/投屏定制，回归风险极高 |
| A2 | endgame 15 + Task 3 + combat/src 其他 | 8–12 | 与 v3.8.24 冲突逐处手工解 |
| A3 | GUI 4 文件 + config/globals | 6–10 | 首页/多账号被裁剪 |
| A4 | 工坊数据 11 MB + 头像 2.9 MB + 轴目录 | 3–5 | 两套工坊数据并存/混用 |
| A5 | 全量回归（761 + 236 项）+ 打包 + 发布 | 3–5 | — |
| **合计** | | **28–44 人日** | 高，且交付物很可能不再是"我们的定制版" |

### 方案 B：符号桥 + endgame/Task 导入，复用现有底座（推荐二选一）

> A 与 B 人日接近的原因：A 靠"整文件覆盖"省了融合时间但会抹掉定制；B 必须逐方法挑拣，慢在精细融合、省在不用重做回归。

| 阶段 | 内容 | 人日 | 验收 |
|---|---|---:|---|
| B1 | 隔离分支 + 只读 smoke：把 coco 的 18 个文件放进 `_coco_study` 沙箱跑 import，列全缺失符号 | 1–2 | import 不报错清单 |
| B2 | 补符号桥：`TeamChangedException` 接入我们 `BaseCombatTask`；`TEAM_CODE_OVERRIDE_BUILTIN` 等映射到我们工坊；`TeamVariants`/`Workshop` 做最小可用版或改为读我们 `workshop_cache` | 5–8 | 单元测试覆盖桥接 |
| B3 | 融合 `planner/axis_catalog/roster/settings/characters` 五个纯算法文件（约 2,500 行） | 4–6 | 用我们的 57/94 工坊快照产出配队 |
| B4 | 搬 `tower_run/matrix_run/wastes_run/wastes_tokens/matrix_buffs/last_runs/formation` 并做模板/坐标适配 | 6–10 | PC 端页面判定单测通过 |
| B5 | 三个 Task + EndgameTab 启动按钮（不引入 coco 首页） | 6–10 | 任务能启动、异常能恢复 |
| B6 | 全量回归 + 打包 + 发布说明（标明未实机验证） | 3–4 | 761 + 236 全绿 |
| **合计** | | **25–40 人日** | 中高；云游戏/投屏仍不覆盖 |

### 方案 C：先落规划层 + 手动配队（推荐起步）

| 阶段 | 内容 | 人日 | 验收 |
|---|---|---:|---|
| C1 | 沙箱验证 + 只搬 `planner.py`、`roster.py`、`settings.py`、`characters.py`、`last_runs.py`（约 2,100 行） | 2–4 | 单测：给定角色池/链数/疲劳，输出三玩法配队 |
| C2 | 写一个我们自己的轻量 GUI/配置页（复用现有设置页风格），手动选队，不依赖 coco 工坊轴 | 3–5 | 能保存/读取配队 |
| C3 | 接 PC 端 `TowerTask`（先只做深塔），保留现有 `BaseCombatTask` 与角色库 | 5–8 | PC 端单测 + 你实机确认 |
| C4 | 矩阵/海墟按同一模式扩展 | 5–8 | 同上 |
| C5 | 回归 + 发布 | 2–3 | 761 + 236 全绿 |
| **合计** | | **17–28 人日** | 中；功能从"自动识别+自动配队"退化为"手动配队+自动打" |

### 方案 D：暂不移植

0 人日。保持 v1.9.x 现状，继续观察 coco 是否跟上官方 v3.8.24；
若官方后续原生合并，我们再按增量合入（风险最低）。

### 我的建议

**C → B 渐进**：C 的核心价值是 `planner.py`（配队评分/疲劳/链数约束），这部分是纯逻辑、
与角色库耦合可控，且能直接用我们已有的 57/94 工坊快照；先让你在 PC 端确认"打得动"，
再决定要不要为"自动换轴/自动识别"付 B 的成本。A 直接排除。

---

## 5. 分阶段落地细节（若选 B/C）

### 5.1 隔离原则

- 在 `_coco_study/` 里做，**不进 `restore.RELATIVE_FILES`**，直到单测全绿；
- 新增文件先在 `ok-ww-cloud/src/` 下用不同包名（如 `src/endgame/`）落地，
  由 `restore.py` 统一部署（当前 60 个文件 → 预计 +18~25）；
- 所有合并采用"逐方法移植 + 定制方法保留"，禁止整文件覆盖 `BaseWWTask/BaseCombatTask/BaseChar/CombatCheck`。

### 5.2 必须保留的定制（红线清单）

合并时以下能力不能被 coco 版本覆盖：

1. 云游戏兼容模式 / 分辨率下拉 / ESC 刹车（`src/cloud_compat.py`）；
2. 投屏触点校准、`is_phone_mirror_input`、投屏禁移动、`send_key('y')` 锁敌；
3. 协奏环 `PHONE_MIRROR_CON_TOLERANCE`、低清白像素阈值、队伍栏头像识别；
4. 多账号 profile 隔离、stealth_lite 默认关闭开关；
5. 工坊离线快照与署名（`workshop_cache/WORKSHOP-NOTICES.md`）；
6. `restore.py` 的用户数据保护（不碰 `configs/`、`cloud_profiles/`）。

### 5.3 测试策略

- 现有 761 项定制单测 + 236 项框架单测必须全绿；
- 新增测试：`TestEndgamePlanner`（配队约束）、`TestTeamCodeBridge`（符号桥）、
  `TestTaskImportSmoke`（三个 Task 能 import 且未被 mock 掩盖）；
- `TestGlobalConfigRefs.py`：新增 `*_CONFIG_NAME` 必须注册，`ConfigOption` 名字写字面量；
- 不做实机验证（你的既定要求），发布说明明确写出"PC/云游戏/投屏未实机验证"。

---

## 6. AGPL 署名与发布义务

### 6.1 授权关系

- coco-ww v2.0.0 与本仓库均为 **AGPL-3.0**（`LICENSE.txt` 文本一致），授权兼容，可以合并与再分发；
- `ok/` 目录仍按上游 **Apache-2.0 + Commons Clause** 及其附加条款处理，**不要因为合并改动 `ok/` 的许可证**；
- 头像/游戏素材版权归库洛游戏；工坊数据按各自作者许可处理。

### 6.2 必须做的事（按你"必要时才注明"的偏好，这里属于"必要"）

| 义务 | 依据 | 具体做法 |
|---|---|---|
| **修改标注** | AGPL §5(a)：修改作品须带显著声明与相关日期 | 每个从 coco 复制/改写的 `.py` 文件头加一行注释：`# 来源: wk321425/coco-ww v2.0.0 (AGPL-3.0); 修改: ok-ww-cloud, 2026-MM-DD`。**只在实际复用的文件加**，不要给仅参考思路的文件加 |
| **许可证传递** | §5(b)/(c) | 成品包继续随附 `LICENSE.txt`（已有）；README 的协议说明补一句"自动打本相关代码来自 coco-ww v2.0.0，按 AGPL-3.0 授权" |
| **署名表** | §5(b) "keep intact all notices" + 你的版权偏好 | README 现有"上游与致谢"表**新增一行**：`coco-ww v2.0.0 | https://github.com/wk321425/coco-ww | 自动打本(深塔/矩阵/海墟)与配队规划代码来源，AGPL-3.0`；不要堆砌它 README 里的整份致谢 |
| **保留上游声明** | coco README §协议与致谢 | 保留其后 `ok-ww v3.8.0 派生` 的事实描述（一行即可）；`ok-script` 那行我们已经有，不重复 |
| **对应源码** | §6 / §13 | 我们发布的是 `*-full.7z`（含完整 Python 源码），满足；如果将来把本程序放到网络服务上供远程使用，需在界面显著位置提供源码获取链接 |
| **工坊数据署名** | 数据自身许可 | 若引入 coco 工坊仓库，新增 `workshop_cache/COCO-WORKSHOP-NOTICES.md` 记录来源与许可；现有 `WORKSHOP-NOTICES.md` 不动 |
| **不做的事** | — | 不把 AGPL 误当成"公有领域"；不在只参考公开元数据/思路的文件里加署名；不删除任何已有的许可证文本 |

### 6.3 发布说明模板要点（候选）

```
本次新增自动打本（逆境深塔/终焉矩阵/冥歌海墟），配队规划与部分流程代码来自
wk321425/coco-ww v2.0.0（AGPL-3.0，基于 ok-oldking/ok-wuthering-waves v3.8.0），
已按 AGPL §5(a) 在各文件头标注修改日期，许可证与致谢见 README / LICENSE.txt。
未做实机验证：PC 客户端、云游戏、手机投屏三种模式的页面识别与点击均需用户自行确认。
```

---

## 7. 需要你拍板的问题

1. **路线**：走 C（手动配队先验证，17–28 人日）、B（含自动工坊轴，25–40 人日），还是 D（暂缓）？
2. **目标设备**：自动打本只要求 **PC 客户端**，还是必须同时支持云游戏/投屏？后者需要额外 8–15 人日且成功率不确定。
3. **工坊数据**：允许引入 `wk321425/coco-ww-char-code` 的 11 MB 队伍数据（与现有 57/94 快照并存），还是只复用现有快照？
4. **角色库**：允许把 42 个被 coco 改过/新增的角色文件按需替换进来（含 2.9 MB 头像），还是先只支持现有角色库？
5. **验收方式**：沿用"不做实机验证、由你确认"的约定可以吗？

---

*生成时间：2026-12-10；依据 coco-ww `ee01fa1 v2.0.0` 与本地 HEAD `4fb4106`。本方案未修改任何生产代码。*
