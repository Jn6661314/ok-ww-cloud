# 对接文档：手机投屏（NectarLink）刷 4C 声骸全链路 —— 交给 workbuddy 打包 v1.10.0

> 写给打包发布的人（workbuddy）。本文说明**这一轮到底改了什么、为什么值得单独发一版、打包时要注意什么、发出去之后怎么验收**。
> 代码已在 `main` 分支，`docs/HANDOFF_2026-12-15.md` 是给"下一个接手的 AI"看的现场笔记（路径、坑、调试脚本），本文只面向发布。

---

## 0. 一句话结论

手机投屏模式以前**只能进到队伍界面就开始摆烂**：不认书页上的「直接挑战」、进了详情页不会选等级/单人挑战、开打十几秒被判脱战、整局不放大招、吸收不掉落、队伍栏把爱弥斯认成漂泊者。这一轮把这条链路从头到尾接通了：

> F2 书页 →（OCR）点分类/直接挑战 → 详情页（OCR）选等级 → 点「单人挑战」→ 队伍界面点「开启挑战」→ 自动索敌 + 自动战斗（含大招盲点）→ 点屏幕「吸收」→ 多轮循环

**PC 版与云鸣潮路径一行没动**，所有新逻辑都在 `is_phone_mirror()` / `is_adb()` / `is_touch()` 分支里（见 §4）。

---

## 1. 验证覆盖度（发布说明里必须如实写）

| 环节 | 状态 |
| --- | --- |
| 书页 OCR 定位（分类页签 / 直接挑战按 OCR 文本点，不用比例坐标） | **实机验证**（22:08 日志：`found gray_book_boss` → `OCR 点击分类 qiangdi` → `OCR 点第 1 个直接挑战`） |
| 队伍界面「开启挑战」 | **实机验证**（`投屏：已进入队伍界面` → `OCR 点击开启挑战` → `left_click`） |
| 自动战斗持续普攻并造成伤害 | **实机验证**（`left_click (2063.6,1109.5)` 每 0.15~0.2s，抓帧有伤害数字） |
| 队伍栏识别当前角色 / 纠正脚本下标 | **实机验证**（从"认错人"变为 `队伍栏显示当前角色是 char_aemeath, 纠正脚本下标 1 -> 0`） |
| 详情页选等级 + 单人挑战 / 大招盲点 / 吸收按钮 / 多轮循环 / 脱战容错 | **仅代码级 + 单测**（用户把手机收走了，未能复跑实机）；OCR 坐标来自实机截图实测（等级 40~90 在 x≈0.121、y≈0.158~0.549，单人挑战 x=0.781 / y=0.881） |
| 投屏画面区定位修复（触点全偏） | **单测复现 + 修复**，全量 1137 项连跑 3 次通过 |

所以发布说明的措辞沿用项目惯例：**"部分实机验证，其余等待实机确认"**，不要把代码级改动写成已验证。

---

## 2. 为什么这版必须重打包（不是可有可无的小修）

v1.9.9 已经发出去了，但里面有一个**会让手机端"点哪都飞"的定位 bug**，正好卡在刷本链路最底层：

`ok/device/capture_methods/phone_mirror_socket.py` 的 `adapt_frame()` 把"认不出画面区"当成一次性结果缓存了。投屏窗口刚打开、手机还没投出画面时首帧全黑，定位必然失败；失败后 `rect_key` 已经按帧尺寸记下，函数永不重试，`picture_rect` 永久停在 `None`，此后所有坐标都按"整幅"换算 → 触点在手机上被夹到屏幕边角。单测里那个"触点比例恒为 1.0"的偶发失败就是这个 bug，**只在真机上才会表现为"点了一下莫名其妙的位置 / 直接挑战点不到"**。

修复：新增 `_rect_is_valid()`（矩形必须在整幅内，越界先退 `detect_picture_rect_legacy()`），仍认不出就清空 `rect_key`/`picture_rect` 并按 0.5s 限频重试，绝不留"半成功"状态。回归：`tests/TestPhoneMirrorRectRetry.py`（2 项）。

---

## 3. 改动明细（按行为，不按文件）

### 3.1 书页：全 OCR，不再用比例坐标

- `BaseWWTask` 新增：`find_book_text()`、`ocr_contains()`、`find_book_proceed_texts()`、`swipe_relative()`、`click_book_target_by_ocr()`、`book_level_boxes()`、`select_book_challenge_level()`。
- 页签与「直接挑战」**一律按 OCR 文本命中位置点击**（用户明确要求：不许按固定比例/固定坐标；列表还能上下滑动，所以带 `swipe_relative()` 翻找）。
- 详情页：`book_level_boxes()` 用正则 `等级\s*(\d+)` 收集推荐等级并按升序排列，`select_book_challenge_level()` 点最高等级 → 点「单人挑战」/「开始挑战」/「挑战」；没有详情页的模式（直接进队伍）自动跳过、返回 `False`，不影响原流程。

### 3.2 编队识别：只在本局编队里挑，认不准就返回 None

之前认成"漂泊者 / yuanwu / 忌炎"是**两个错叠加**：

1. 全局模板库几百张脸一起排名，手游 1080p 小头像极易误匹配；
2. 更要命的是配置里的编队还是上游默认值 `Rover,Yuanwu,Jiyan`，识别结果照着**错的编队**去比对。

现在：`android_team_avatars` 新增 `norm_char_name()`（去扩展名/`Labels.` 前缀/`char_`、小写、只留字母数字与中文）与 `identify_slot_in()`（**只在本局编队内挑**，阈值 0.52、编队内 margin 0.02，认不准返回 `None`）；`read_team(..., allowed=None)` 默认 `None` 保持旧行为；`BaseWWTask.android_current_char_from_team_bar()` 要求"可见两人互不重复且恰好缺一人"才下结论，认对后调 `android_maybe_learn_team_bar()`（120s 限频、min_score 0.85）把这两个头像按编队标签学成模板。

> 打包注意：**不要把用户本机编队写进默认配置**。仓库里编队默认为空，用户首次使用需在设置里选三个下拉（或点"识别当前编队"）。这一轮用户的 `Aemeath / Chisa / Shorekeeper` 只写在他本机 `working/configs/`，不进包。

### 3.3 战斗：索敌与脱战判定加投屏分支

- `CombatCheck.target_visible()`：投屏下 `has_target()` 或 `check_health_bar()` 均可视为有目标（手游没有 PC 的锁定标志，只有敌人头顶血条）。
- 重锁失败路径：投屏多等 2s 再确认一次血条/目标，避免十几秒被判脱战。
- `has_health_bar()` 的 boss 分支按 `is_adb()` 放宽（阈值 0.68、取样 `(0,0,1,0.16)`、多条取最宽）。
- `tap_target()` 投屏分支：没有 `y`（锁敌）键就补一次普攻，靠普攻自动索敌。

### 3.4 大招：不猜能量，盲点 `r` + 等解放动画

投屏画面里 PC 的 `box_liberation()`（能量白点）和冷却框落在空地上，白点占比恒 0、`has_cd('liberation')` 读同一块空框 → 角色脚本里"能不能放"永远失真，一局一次解放都不放。

现在 `BaseChar.phone_mirror_click_liberation(send_click, wait=1.8, retry_gap=1.2)`：点一次 `r`（键位表校准触点）→ 看是否进入解放动画，1.8s 内没动画就安静返回 `False`（不报警、不判脱战）。`BaseCombatTask.phone_mirror_try_liberation(interval=3.5)` 在 `combat_once()` 循环里每 3.5s 兜底盲点一次 —— 能量没满时游戏自己忽略这一下，满了就当场放。`current_liberation()` 投屏改按 `keymap.lookup('r')` 画小框（`base_char_color_helper.liberation_box(task, half=0.030)`）。

### 3.5 吸收与循环

- `FarmEchoTask.pick_echo_phone_mirror()`：投屏走"点屏幕上的「吸收」按钮"（用户明确：手机端刷声骸吸收靠触屏，不是按键），`find_f_with_text('吸收')` 做兜底文本定位。
- 自动找声骸沿用原脚本逻辑（`_find_phone_boss_icons()` 白色菱形轮廓 + 逐级缩小地图重试；禁止 PC 绿色对勾模板兜底 —— 实机曾以 0.73 置信度误点"自定义标记"）。
- `do_run()` 投屏跳过小地图传送；`revive_action()` 投屏用 OCR 点"确认"复活再走传送链；`Repeat Farm Count` 循环不变（用户设 10000）。

### 3.6 键位表

- 删除 `y`（锁敌）：手游靠普攻自动索敌。`phone_mirror_keymap` 校准项 18 → 17，两份 JSON 同步 pop。

### 3.7 画面区定位修复

见 §2。附：`detect_picture_rect()` 本轮之前已改为"内容定位优先 + 旧规则兜底"，所以现在还活着的两套逻辑都要保留。

---

## 4. 为什么不会影响云鸣潮 / 本地 PC

- 所有分支入口是 `is_phone_mirror(self)` / `is_touch()` / `is_adb()`，PC 与云游戏走原来那条路径；逐文件过了 diff：
  `click_liberation`、`current_liberation`、`combat_once`、`target_visible`、`has_health_bar`、retarget、`find_f_with_text`、`pick_echo`、`click_team_challenge`、`wait_book`、`click_on_book_target`、`FarmEchoTask.revive_action`、`teleport_to_nearest_boss`、`do_run`、`pick_echo_phone_mirror`。
- 两处"看起来改了默认值"的地方其实无行为变化：`wait_click_travel(time_out=10, raise_if_not_found=True)` 只是把原常量提成默认参数；`read_team(allowed=None)` 默认 `None` 时完全走旧逻辑。
- `is_adb()` 本身把手机投屏算作安卓端（`BaseWWTask.py:274` 有注释），所以 `is_adb()` 为真时走的仍是既有手游分支，不是新开一条。

---

## 5. 文件清单（打包/restore 用）

| 文件 | 本轮改动 | 影响面 |
| --- | --- | --- |
| `ok/device/capture_methods/phone_mirror_socket.py` | `adapt_frame()` 定位结果校验 + 失败不缓存 + 0.5s 限频重试；新增 `_rect_is_valid()`；补 `detect_picture_rect_legacy` 导入 | 仅投屏 |
| `src/task/BaseWWTask.py` | 书页全 OCR 常量与函数、`click_team_challenge` OCR 分支、`wait_book`、`find_f_with_text` 吸收兜底、`in_team_android` 画面反查、`android_current_char_from_team_bar`、`android_maybe_learn_team_bar` | 仅投屏/安卓 |
| `src/android_team_avatars.py` | `norm_char_name()`、`identify_slot_in()`、`read_team(allowed=)` | 仅安卓 |
| `src/task/FarmEchoTask.py` | `pick_echo_phone_mirror`、`do_run` 跳过小地图、`_phone_teleport_to_boss`/`_find_phone_boss_icons`/`_phone_player_arrow`/`_phone_close_map_panel`、`revive_action` 投屏分支 | 仅投屏 |
| `src/combat/CombatCheck.py` | `target_visible` / retarget / `has_health_bar` boss 阈值 / `tap_target` 投屏分支 | 投屏；PC 路径未动 |
| `src/task/BaseCombatTask.py` | `phone_mirror_try_liberation()` + `combat_once` 调用 | 仅投屏 |
| `src/char/BaseChar.py` | `phone_mirror_click_liberation()`、`current_liberation()` 投屏取样 | 仅投屏 |
| `src/char/base_char_color_helper.py` | 新增 `liberation_box(task, half=0.030)` | 新增函数，无旧调用受影响 |
| `src/phone_mirror.py`、`src/phone_mirror_keymap.py`、`ok/device/interaction_methods/phone_mirror_desktop.py` | 定位/键位/桌面投屏交互 | 仅投屏 |
| `tests/TestPhoneMirrorRectRetry.py`（新）、`tests/TestPhoneMirrorTeamIdentify.py`（新）、`tests/TestPhoneMirrorPictureBars.py`、`TestFarmEchoPhoneMirror.py`、`TestPhoneMirrorBookSubTab.py`、`TestPhoneMirrorKeymap.py`、`TestPhoneTravelButton.py` | 回归测试 | 测试 |
| `CHANGES.md`、`releases/v1.10.0.md` | 更新日志 / 发布说明草稿 | 文档 |

`restore.py` 的部署清单已经覆盖上面所有源码文件（第 165~236 行的 manifest），不需要再手工加文件。
仓库里还有一个未跟踪的 `assets/phone_ui/pm_boss_marker.png`——**现在没有任何代码引用它**（首领识别已改成 HSV 白色菱形），打包前可以直接删掉，别塞进包。

---

## 6. 打包与发布步骤

1. **确认代码状态**：`main` 上本轮 3 个提交（`f514e98`、`ce8df00`、以及本轮末尾的定位修复提交）。
2. **部署到绿色包**（先关掉 ok-ww，`pythonw` 全杀）：
   ```powershell
   $PY = "C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/python/python.exe"
   cd "F:/WorkBuddy/2026-11-22-11-14-04/ok-ww-cloud-custom"
   & $PY restore.py "F:/WorkBuddy/2026-11-22-11-14-04/_pkg/ok-ww-custom-v1.10.0/data/apps/ok-ww/working" `
       --repo "F:/WorkBuddy/2026-11-22-11-14-04/_pkg/ok-ww-custom-v1.10.0/data/apps/ok-ww/repo" --no-backup
   ```
   （`restore.py` 会按 `config.py` 的 `version = "v3.8.24"` 同步 `app.json` 的 `current_version`，**不要手改 `config.py` 里的版本号**，那是框架版本，不是我们的发布号。）
3. **一致性校验**：跑一次"打造纸面一致性"检查（94 个定制文件五处 md5 相同）与全量单测：
   ```powershell
   & $PY -m unittest discover -s tests -p "Test*.py"      # 期望：1137 项，OK（6 项配对二维码因 OpenCV 无编码器 skip）
   ```
   注意：单测从 `working/` 导入 `ok` 包，**必须先 restore 再跑**，否则测的是旧部署副本。本轮就踩过这个坑（仓库改完、部署副本没同步，测试报的是旧代码的行为）。
4. **出包**：打 `ok-ww-custom-v1.10.0-full.7z`，算 SHA-256，填进 `releases/v1.10.0.md` 的 Integrity 段（现在是占位）。
5. **发布**：GitHub Release（正文用 `releases/v1.10.0.md` 已写好的中英双份）、更新 `update-index`、同步夸克/百度网盘（链接见 `releases/v1.9.9.md` 末尾，两处一致）。
6. **版本号确认**：草稿按 `v1.10.0` 写（本轮是行为级功能补齐，不是纯修 bug）。若你更想按补丁号走 `v1.9.10`，改 `releases/` 文件名和 `CHANGES.md` 标题即可，正文不用动。
7. `docs/HANDOFF_2026-12-15.md` 是现场笔记，含本机路径/调试脚本/未完成项，**不必进发布包**，但要一起提交进仓库（下一位接手靠它）。

---

## 7. 插上手机后的验收清单（按顺序看日志）

日志：`_pkg/.../data/apps/ok-ww/working/logs/ok-script.log`，过滤 `手机投屏:|大招|吸收|等级|队伍栏|left_click`。

1. 投屏连上后应出现 `手机投屏画面区: x=.. y=.. WxH (整幅 .., 比例 ..)` —— 若反复出现 `认不出画面区`，说明重试仍在跑（黑屏中）或投屏 UI 又改版了。
2. 点任意任务按钮，触点应落在按钮上（不再"飞边角"）—— 这是 §2 那个 bug 的现场判据。
3. F2 书页：`found gray_book_boss` → `OCR 点击分类 ...` → `OCR 点第 N 个直接挑战`（坐标应随 OCR 命中位置变化，不是固定值）。
4. 详情页：`OCR 识别到推荐等级 ...` → 点最高等级 → `OCR 点击单人挑战` → `投屏：已进入队伍界面` → `OCR 点击开启挑战`。
5. 战斗：`队伍栏显示当前角色是 ... 纠正脚本下标`（应为爱弥斯/千咲/守岸人之一，绝不能是 Rover/Yuanwu/Jiyan）；`left_click` 持续输出；每 3.5s 有一次 `r` 盲点（`手机投屏: 兜底点一次解放` 之类），能量满时应看到解放动画。
6. 掉落：出现 `吸收` 文本定位并点击；随后回到书页开始下一轮（`Repeat Farm Count`）。
7. 十几秒后不应再出现 `reset_to_false` / 脱战日志。

---

## 8. 已知风险与待决项（别在发布说明里承诺）

1. **详情页等级固定取最高**（推荐等级 90）。若想做成配置项，需要再加一个下拉；当前行为对刷 4C 是对的，但低练度号会打不过。
2. **键位表 1 与 3 的坐标几乎重合**（1=(0.8981,0.3808)、3=(0.89,0.389)），切第三位角色可能点到第一位。实机上没暴露，是因为编队识别会先纠正当前角色；要彻底解决得重新校准三个切人键。
3. `FarmEchoTask.json` 里 `Boss='Nameless Explorer'`，而书页 OCR 只按序号点第 1 个「直接挑战」——两者是否同一个首领没跟用户确认过；如果用户换了首领，序号可能要调。
4. 大招盲点每 3.5s 一次 `r`：在需要留大的场合（例如某些机制）会浪费，目前按"刷本只求过"处理。
5. 未实机复跑的项：详情页选等级、单人挑战、吸收按钮、多轮循环、脱战容错、大招盲点的实际释放率。**这版发出去后请让用户插上手机跑一轮再回填**。

---

## 9. 给 workbuddy 的提交信息建议

```
feat(手机投屏): 刷4C全链路打通 —— 书页OCR/详情页等级+单人挑战/编队限定识别/大招盲点/吸收触屏/多轮循环
fix(手机投屏): 画面区定位假成功导致触点全偏（失败不缓存 + 越界校验 + 限频重试）
```

两个提交可以合成一个，但**发布说明里两件事都要提**：新功能一条、定位 bug 一条（这是让用户重新下载的硬理由）。
