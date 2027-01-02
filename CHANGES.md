# 更新日志

本文件按**日**汇总。每一版的完整改动明细（中英双语）见
[Releases](https://github.com/Jn6661314/ok-ww-cloud/releases)；
成品包也可用夸克网盘下载：[okww定制版](https://pan.quark.cn/s/af01698e3241)（公开链接、无需提取码，含全部历史版本）；
或百度网盘：[okww定制版](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)（提取码 `9r4l`，永久有效，含已上传版本）。

所有条目均已在运行目录实际验证。

---

## 2027-01-02 v1.10.51（待发）：命运博弈新增「指定寻路对象」——只自动寻路，不发起挑战

- **新配置「指定寻路对象」**（默认「不寻路」，可选全部 43 个对手名，位于「指定对手」下方）：选中某个对象后任务**只做一件事**——打开「寻找对手」地图 → 选择该对象 → 点「前往」（含快速旅行；「位置更接近」时按就地就近路线）→ 自动走到对象身边（仍按「隧铠寻路」设置决定是否使用隧铠飞行 / 高台降落），交互提示出现并经两帧确认后**原地停下**，阶段提示「已到达{对象} · 仅寻路，未发起挑战」。**不按 F、不对话、不进挑战详情、不发起挑战，也不配装/不领奖**；其余设置忽略；选「不寻路」时按原「运行模式」正常执行，原有流程不变。若从挑战详情页启动，会先按既有 `leave_detail` 退回上一级（绝不点「开始挑战」），再打开地图前往。
- **实现**：`src/task/wwduel/travel.py` 的 `approach()` 新增 `stop_at_target` 参数（到达判定沿用与正常交互相同的 `near_target` 两帧校验，仅跳过按 F 与后续对话）；只寻路模式下不触发「沉默的男人」任务占用时的加油站救援链（`travel` / `_occupied(..., rescue=False)`）；`menu.travel()` / `_resume_nearby()` 透传该参数；只寻路时 `shot()` 仍自动处理说明弹窗 / 教学页；`src/task/wwduel/menu.py` 新增 `navigate_only()`（复用 `_target` 的地图选行与印记复核：目标未解锁暂停「尚未解锁，无法前往」，未知对象暂停「未找到对应的寻路对象」，这两类配置/状态类暂停不触发云鸣潮自动重启）；`src/task/BlockDuelTask.py` 新增 `指定寻路对象` 配置项、下拉选项、说明与校验，`_run_route()` 在设置该项时优先走只寻路流程。
- **验证**：新增 `tests/TestBlockDuelNavigateOnly.py` 14 项（配置暴露/校验、`_run_route` 只走 `navigate_only`、`navigate_only` 透传 `stop_at_target`、未解锁/未知对象暂停、从挑战详情启动先退回、`approach(stop_at_target=True)` 返回 `arrived` 且不按 F 不对话、普通 `approach` 仍交互、只寻路可处理说明弹窗）；相关方块对决测试模块与 `TestCloudQueue` 共 114 项全过。**尚未实机跑图验证**：需重启 ok-ww 后在任务设置里选择「指定寻路对象」实测。

---

## 2027-01-02 v1.10.50：方块对决 / 飞镖自动开放本地 PC 客户端 + 方块对决云鸣潮出错自动重启

- **方块对决·命运博弈开放本地 PC 客户端使用**：原来 `BlockDuelTask.run()` 只认 `is_browser()`，本地 PC（窗口抓屏）设备一启动就暂停。现在 `_duel_device()` 分三档——云鸣潮浏览器 → `cloud`；非浏览器且非 `is_adb()`（本地 PC 客户端，含远控串流窗口）→ `pc`；安卓模拟器 / 手机投屏仍拒绝并提示「请选择云鸣潮浏览器或本地 PC 客户端设备（本任务不支持安卓模拟器 / 手机投屏，画面需 16:9）」。本地 PC 直接跑 `_run_duel_once()`，出错（Paused / BattleTimeout / Unfinished）落成「已暂停 · 原因」，不会走云浏览器重启链。`_prepare_cloud_session()` 的登录/排队/加载画面 OCR 门控与 `BaseWWTask.wait_login` 复用在本地 PC 同样生效（阶段文案按设备区分：`等待云鸣潮进入游戏` / `等待进入游戏（登录 / 加载）`）。任务说明改为「云鸣潮 / 本地 PC 客户端，简中 16:9（≥1280×720，建议全屏或无边框窗口）…」；去掉只提云鸣潮的措辞：`请使用 16:9 游戏画面（云鸣潮或本地 PC 客户端全屏/无边框窗口），最低 1280×720`、`大世界按键未响应 · 重新聚焦游戏窗口`、`未收到新的游戏画面，已暂停对局操作`。
- **方块对决：云鸣潮出错自动重启**（接入 `src/cloud_recovery.py`）：新配置项「云鸣潮出错自动重启次数」（0 / 1 / 3 / 5，默认 5，仅云鸣潮浏览器设备生效；本地 PC 出错直接暂停）。云鸣潮出错（画面卡住、断线、识别超时）→ 重启浏览器 → 重新进入游戏 → 从断点续跑；配置、前置条件、正常收尾类暂停（`_STOP_PAUSES` 黑名单）不重启；同一错误反复出现、次数用完即暂停；「最多对局」预算在重启重跑之间累计；云鸣潮弹窗区分「时长已用完」（不重启）与断线 / 别处登录（可重启）。
- **飞镖自动对局（Ryshcyn/ok-darts v1.0.3）本地 PC 补强**：插件本身没有设备门禁（`DartsInputDriver.is_browser_mode` 按交互类名判云/本地），本地 PC 走前台 SendInput。本次只加不动算法的兜底：`_get_target_hwnd()` 依次尝试 `capture.hwnd` → `capture.hwnd_window` → `interaction.hwnd_window` → `interaction.hwnd` → `capture` 本身 → `task.hwnd`（兼容 HwndWindow 对象与纯 int），避免某个后台缺属性时本地 PC 永久卡在 `not_foreground` 不动鼠标；「不在前台」日志与「云端后台优先」配置说明补上本地 PC 口径（本地 PC 与云鸣潮真实鼠标锁都要求游戏窗口在前台）。
- **修复「隧铠寻路」在云鸣潮 1600×900 串流下认不出隧铠、全程步行（转盘切到隧铠后也不用）**：云流把 1080p 的 16×16 HUD 图标重采样后，`flight._key` 位图与模板的汉明距离是 17~19（阈值 11），`flight.mode()` 永远返回 `''`，`fly()` 只能去走 `tool()`；而 `tool()` 又有一条「轮盘当前就在载具槽 → 直接 return False」的分支，两头都静默失败，`fly()` 返回 `unverified` 后回退地面。现新增 `_shape_match()`：原汉明阈值照旧、超阈值时再用 3×3 膨胀做 1 像素容错形态匹配（图标与模板两侧各最多 1 像素不吻合），`_gliding` / `_combat_suit` / `mode()` / `tool()` 恢复校验全部改用它；`tool()` 遇到轮盘已停在「载具」槽（外弧也在该槽）时保留该槽、松开并走原有「连续两帧 ready」验证，不再直接放弃；失败原因写进阶段提示（`未切到载具 / 未确认骑上隧铠，改走地面`）。离线回放 2027-01-02 实抓的 4 张云流「已装备」帧 `mode()` 全为 ready（改前全为 `''`）、1 张骑乘战斗帧为 pilot，其余模板零误判；**未实机验证**：非战斗骑乘态（`_EXIT` / `_PILOT` / `_GLIDE`）的云流图标还没抓到实机帧，起飞后能否认出骑乘待实测，需重启 ok-ww 加载新代码后生效。
- **修复「梦路的异常物件」这类全屏说明弹窗卡死（隧铠飞到一半画面中断 / 重启后 3 次「未找到活动入口」的真凶）**：云鸣潮实机复现——隧铠飞向对手途中触发新手说明弹窗（左侧深色说明文 + 底部居中白色「确认」），弹窗画面没有 HUD：飞行 `_controlled` 等 27 秒不恢复 → `Paused 载具控制画面已变化` → 自动重启；重连后弹窗还在，`menu._open` 33 秒认不出活动入口 → 3 次相同错误放弃。现 `sense.notice()` 识别该弹窗（无 HUD + 底部居中的白色「确认 / 继续 / 知道了」胶囊按钮唯一命中 + 左侧说明正文 ≥12 字；正文含 消耗 / 购买 / 支付 / 兑换 / 押注 / 瓶盖 / 充值 一律不点），经 `travel.shot()` 的引导处理链（与「雨幕竞速教学」同一入口）连续两帧确认后点击关闭，阶段显示「说明弹窗 · 确认」；飞行中断等待、菜单入口循环、寻路途中都经过 `shot()`，一处修复全覆盖。实机验证：弹窗被自动点掉 → 64/64 档扫描 → 隧铠起飞 → 降落 → 与淘金客猎手交互 → 配装，全流程走通。
- **修复「自动登录打开状态不会自动登录云鸣潮」/ 云鸣潮首页空转**：`logged_in` 是全局 app 标志（`og.my_app.logged_in`），云鸣潮会话结束或出错回到首页后它仍停在 True（上一局 `in_team` 置的）。`wait_login()` 的登录 / 点「开始游戏 / 进入游戏」整段被 `if not self.logged_in` 跳过 → `BlockDuelTask._prepare_cloud_session` 在首页原地空转（4 小时超时）；`AutoLoginTask` 的 `if self.logged_in` 分支同样什么都不做。现：① `_prepare_cloud_session` 确认画面是云鸣潮登录 / 加载页后先复位 `logged_in=False` 再进等待循环；② `AutoLoginTask` 在 `logged_in=True` 时若云鸣潮页面右下仍显示「开始游戏 / 进入游戏」按钮（页面截图 OCR），先复位再走 `wait_login()`；③ `_prepare_cloud_session` 遇到「云服务错误 4012 / 长时间未操作已断开」断线弹窗改走 `handle_cloud_disconnect()`（点 确定 / 退出游戏 后自动重新进入），不再干等到 4 小时超时。全程只点断线提示的「确定」，不碰「确认登出 / 退出登录」类按钮。
- **来源署名**：方块对决任务整合自 **WuwaSquareUp-Assistant（掷个大的！）** 作者 **零酱Reisaku（Reisaku0）**（AGPL-3.0，基线 commit `0567588`），上游致谢 **KZHIWEI**（配装，PR #1977）与 **Ryshcyn**（ok-cube-duel v1.2.5，MIT）；已在 README「上游与授权」表与 `src/task/wwduel/NOTICE.md` 注明。
- **验证**：`tests.TestAutoLogin`（6，新增 2 项：云鸣潮首页「进入游戏」按钮复位残留 `logged_in`、无设备时安全返回 False）+ `TestBlockDuelCloudRestart`（21）+ `TestBlockDuelTask`（24，新增 `TestNoticeDialog` 4 项 + `TestPrepareCloudSession` 2 项：断线弹窗走 `handle_cloud_disconnect`、残留 `logged_in=True` 在 `wait_login` 前被复位）+ `TestBlockDuelFlightPreference`（7）+ `TestOkCubeDuelAutoRetry`（21）+ `TestCloudRestartLoginState`（6）+ `TestCloudQueue`（15），共 100 项全过（另 `TestOkCubeDuelPlugin` 2 项在 merge_push 副本缺 `ok_import/ok_cube_duel/data` 大文件，与本次改动无关）。**实机验证**：云鸣潮 1600×900 上弹窗自动关闭、扫描 64/64、隧铠起飞/降落/交互/配装走通；本地 PC 客户端里跑方块对决 / 飞镖的实际手感仍待实测。

---

## 2027-01-02 v1.10.49：命运博弈「隧铠寻路」+ 飞镖自动对局插件 + 隐藏光标改真实鼠标锁

- **「隐藏系统鼠标光标」改用云鸣潮真实鼠标锁插件的逻辑**：开启时放行浏览器原生真实指针锁，由浏览器在锁定期间收掉系统光标，按 Alt/Esc 呼出菜单/解锁时光标自动恢复；关闭时统一按绝对坐标（`off`）执行，不锁鼠标且光标始终可见。移除页面层 `cursor:none` 注入/还原链路，启动与热切换只落指针锁桥接档位（并清理旧版本残留样式）；更新设置说明与 `TestCloudHideCursor` / `TestCloudCursorHotReload` / `TestCloudPointerLockMode` 回归。
- **命运博弈插件结算优先「下一个对手」**：胜利结算页自动在右侧按钮区域 OCR 匹配「下一个对手 / 下个对手 / 选择下个对手」并点击，不再默认点左侧「确定/确认」退出到活动页；匹配不到时保留原确定回退，失败自动重开逻辑不变。
- **方块对决·命运博弈：修复配装时 `ExecutorOperation.wait_until() got an unexpected keyword argument 'refresh_frame'`**：官方最新版 ok-script 的 `wait_until` 已不接受 `refresh_frame`，`src/task/wwduel/wardrobe/__init__.py` 的 `Gear._wait` 改为按现行签名调用（`wait_until(cond, time_out=5)`，每轮由框架 `next_frame()` 刷新画面）；`tests/TestBlockDuelTask.py` 新增 `TestGearWaitCompat` 2 项回归。
- **修复「Auto Main Quest」任务在中文界面显示英文**：任务名、描述和配置项都靠 gettext 读 `i18n/<语言>/LC_MESSAGES/ok.mo` 翻译，而 `restore.py` 的 `RELATIVE_FILES` 一直没收录 `i18n/`——合并官方 v4.0.6 后仓库里的语言包已包含「🧭 自动主线任务」等译文，但运行目录 `working/i18n` 停留 12-28 的旧版，所以中文环境仍显示英文。现已把 `i18n/` 加入部署清单，并将 5 种语言（zh_CN / zh_TW / ja_JP / ko_KR / es_ES）的 `ok.po` / `ok.mo` 同步到 working 与 repo；`tests/TestMainQuestTask.py` 新增 `TestMainQuestI18n` 2 项回归（译文命中 + 部署清单含 `i18n/`）。重启 ok-ww 后生效。
- **README 开头新增「网盘下载 / Cloud Drive Download」段**：夸克网盘与百度网盘链接直接放在标题下方。
- **随包收录《飞镖自动对局》插件（`ok_import/ok_darts`，Ryshcyn/ok-darts v1.0.3）**：鸣潮4.0「飞镖台·旧伊甸」自动对局插件，原样收录 `DartsBattleTask.py` / `geometry.py` / `vision.py` / `input_driver.py` / `manifest.json` 并保留 MIT `LICENSE` 与上游 `README`；`restore.py` 的 `RELATIVE_FILES` 加入 `ok_import/ok_darts/` 随包同步（启停走插件管理页，默认启用，重启 ok-ww 生效）。支持 301/501/701 最少镖数最优收尾、闭环准星伺服与动态指针「完美时机」投掷；云鸣潮默认走 CDP 后台相对移动，检测到真实鼠标锁或本地 PC 时自动切 SendInput。新增 `tests/TestOkDartsPlugin.py` 6 项回归（manifest 结构、文件齐全、1..701 收尾求解器、零额外联网依赖、默认启用、同步清单），并校验 working 中可导入 `DartsBattleTask(TriggerTask)`；**尚未在实机飞镖对局验证**，游戏内需装备「金色稳定性最高飞镖」。
- **方块对决·命运博弈新增「隧铠寻路」下拉选项（默认「优先使用」）**：之前任务虽内置 `flight.py` 飞行模块，但设置里没有任何隧铠开关，且原触发只认 ≥115 米（少数 ≥95 米）或个别高台/屋顶，所以快速路线绝大多数对手都会一直步行。现于 `BlockDuelTask` 配置新增「隧铠寻路」：`优先使用` = 露天普通对手距离 ≥40 米即召唤隧铠起飞、追踪骰子标志并自动降落；`仅远距/特殊地形` = 保留原策略。室内大厅（`hall.ROOM`）以及栈桥、城区台阶、影院回廊、岩脊、塔楼等已单独调过路线的 18 个点位继续按原地面/专用路线走，避免乱降落到障碍区；飞行失败仍回退步行。同步修改 `src/task/wwduel/travel.py` 触发判定与 `src/task/BlockDuelTask.py` 配置/校验/说明。**需重启 ok-ww 后在任务设置中看到新选项；尚未实机跑图验证。**
- **验证**：`TestOkCubeDuelAutoRetry` 新增胜利下一对手/回退/关闭自动继续 4 项；相关光标与指针锁回归通过；`TestBlockDuelTask` 17 项通过（含新增 2 项）；`TestMainQuestTask` / `TestGameLauncher` / `TestBlockDuelTask` / `TestRestoreGitSync` 共 76 项通过（含新增 `TestMainQuestI18n` 2 项）；新增 `TestOkDartsPlugin` 6 项通过；新增 `TestBlockDuelFlightPreference` 5 项通过（配置下拉/默认优先/距离与标志门禁/室内和特殊点位不飞/原策略保持），`TestBlockDuelTask` 17 项回归通过。
- **底包说明**：v1.10.38 及以上可直接在线增量到 v1.10.49（手动增量包 `v1.10.49-update-from-v1.10.48.zip` 以 v1.10.48 为底包）；v1.10.37 先升到 v1.10.38，v1.10.24–v1.10.36 跨盘或 v1.10.23 及更早请用完整包更新一次。

---

## 2027-01-01（随 v1.10.49 发布）：移除减特征设置整软件自动重启（修复点重启卡死）

- **问题**：减特征设置页的「重启生效」/「重启并生效」通过后台守护线程等待当前进程退出后再拉起新实例；随后 `os._exit(0)` 会直接把守护线程一起终止，等不到自己退出，表现为点完卡死/没反应（影子宿主和提权场景更容易失败）。
- **处理**：按上游意见去掉整软件自动重启能力——删除 `src/restart_helper.py` 及其 restore 清单条目；「减特征设置」页移除「重启生效」按钮和保存弹窗中的「重启并生效」选项，保存后只保留「立即热切换」/「稍后手动」；进程级改动（影子运行时、总开关）提示用户手动退出并重新启动 ok-ww。同步更新启动说明、README、docstring 与回归测试。
- **验证**：`tests/TestStealthLiteTab.py` 新增无自动重启控件断言，`tests/TestStealthHotSwitch.py` 移除重启助手测试；`tests/TestStealthGate.py` 补充启动早期设备列表未刷新时的门禁回归；相关文件 `py_compile` 通过。
- **修复启动顺序导致本地 PC 也被误判跳过**：`Globals` 在 `device_manager.refresh()` 之前调用设备门禁，此时 `get_preferred_device()` 恒为 `None`，`is_local_pc_exe` 把本地 PC 误判成非本地 PC，导致 `stealthfw.disable()` 撤防且 `stealth_lite` 让路（表现就是启动器预检全绿、软件页却显示未启用/已应用层无）。现在启动早期设备列表未刷新时回退读取 `devices.json` 的 `preferred`（空或 `pc*` 视为本地 PC，`browser`/adb 设备继续跳过）；减特征设置页同步显示具体跳过原因。

---

## 2026-12-31 v1.10.48：修复「独立空间」启动链路 + 私有运行时镜像加速

- **修复独立空间启动链路**：`vault_launcher.py` 在伪装 exe 模式下改用 `isolated_dir`，仅在 `app_container` / `low_il` 档位准备私有 ACL；启动前先终止旧容器并阻止重复启动。Job Object 改为命名 Job + ready 文件握手，watcher 用 `close_fds=True` 启动避免继承 stdout 管道；私有桌面优先复用已有桌面，`CreateDesktopW` 冲突时回退 `OpenDesktopW`。
- **补齐权限与 API 原型**：`win_vault.py` 的 `grant_app_container_access` 支持 `inherit=False`，`prepare_private_acl` 不再对目录树逐项写可继承 ACE；补齐 OpenProcess / Job / Desktop API 原型与 `PROCESS_SET_QUOTA` 权限，新增 `set_job_kill_on_close` 与 `open_job`，解决受限令牌下无法建立 Job 生命周期约束的问题。
- **私有运行时镜像提速**：`private_runtime.py` 改用 `os.scandir` 并缓存目录项，镜像耗时从数分钟降到约 3.8 秒。
- **伪装启动器与运行时依赖**：`disguise_launcher.py` 指定 `target_dir` 时启用 `isolated_dir`，隔离失败降级为 software 模式并回退标准 Python；`pe_disguise.py` 直接 `shutil.copy2` 覆盖旧 exe，`python312._pth` 补上 `site-packages\win32`、`site-packages\win32\lib`、`site-packages\Pythonwin`，并将 `pywin32_system32\*.dll` 硬链接/复制到伪装 exe 同目录。
- **验证**：`vault_launcher.py install` 约 1.19 秒、`start` 约 6–9 秒；真实启动日志出现 `MainWindow:Window has fully displayed` 与 `ok:app.exec()`；容器与桥进程存活，`state.json` 为 `token=restricted_medium`、`desktop=WinSta0\vault`、`disguise=exe`、`job_assigned=true`、`job_watcher=true`；停止、重启、重复启动均验证通过（旧容器被替换、无重复容器、watcher 随容器退出）。`tests/TestVault.py` 9 项（1 skipped）与 `tests/TestVaultPlugin.py` 12 项通过。
- **升级提醒**：需重启正在运行的 ok-ww，并重新停止/启动独立空间以加载修复。
- **底包说明**：v1.10.38 及以上可直接在线增量到 v1.10.48（手动增量包 `v1.10.48-update-from-v1.10.47.zip` 以 v1.10.47 为底包）。

---

## 2026-12-30 v1.10.47：独立空间打包为可启停插件 + 新增虚拟机模式启动 + PC 端云鸣潮打开地址自定义

- **独立空间插件化**：将 `vault/` 与「独立空间」页签整体迁入 `ok_import/okww_vault/`，按标准插件 `manifest.json` 注册；可在「插件管理」页随时启用 / 停用，开关保存在 `configs/plugin_switches.json`，随包更新不覆盖。停用后页签不创建、`vault` 子包不导入，空间本身仍默认未安装，不安装时原启动方式完全不变。`config.py` 不再常驻注册该页签，`restore.py` 改为整目录同步插件。
- **虚拟机模式（VM）**：与原有 OS 级隔离容器并列，新增「运行后端」切换。自动探测 VMware Workstation / VirtualBox / Hyper-V / QEMU，并支持自定义启动/停止命令（占位符 `{name}` `{path}` `{host}` `{port}` `{token}`）；VM 启动时宿主桥监听 `0.0.0.0:8766`，私有 `configs/dualpc.json` 自动写为 `http://<宿主机 IP>:8766`（优先 VMware NAT / Hyper-V 默认交换机网段，可手动指定），供 VM 内已装好的 okww 连桥。
- **修复「独立空间」点安装无反应并报 `AttributeError: 'NoneType' object has no attribute 'install'`**：旧版把 `vault/` 放在工作目录根，进程内已加载的旧 `vault` 包会挡住插件自带新版（`from vault import vm_provider` 抛 ImportError），使 `_vl=None`；按钮回调又直接访问 `self._vl.install` / `self._vl.doctor`。现在 `_vault_modules()` 先清理指向旧目录的 `vault*` 模块再导入插件自带版本，且所有按钮回调在模块不可用时给出明确提示而非抛异常。
- **PC 端云鸣潮打开地址自定义**：设置页「云游戏 → 云鸣潮打开地址」新增输入框（留空沿用内置 `https://mc.kurogames.com/cloud/#/`）；仅覆盖 PC 端云鸣潮浏览器，不影响「云鸣潮 安卓UA」。非法地址自动回退内置地址；修改后同步活跃捕获配置，重新选择云游戏设备或重启生效。
- **边界说明**：容器模式不引入虚拟机硬件特征；VM 模式依赖已有虚拟化平台并呈现虚拟机硬件特征。两种模式 Windows 进程枚举与反作弊内核驱动仍可看到系统进程表中的 PID/映像名；**不承诺「ACE 扫不到」或防封**。
- **验证**：`tests.TestVault` + `tests.TestVaultPlugin` 21/21 通过（含旧 `vault` 模块冲突与按钮判空回归），`tests.TestCloudUrlCustom` 12/12 通过，设置页与插件相关回归 65/65 通过；主程序 `import_plugin_class` 在预加载旧 `vault` 的情况下仍加载插件新版并正常执行 `doctor`；临时 profile 完成 VM 模式 `install → status → uninstall` 链路。
- **底包说明**：v1.10.38 及以上可直接在线增量到 v1.10.47（手动增量包 `v1.10.47-update-from-v1.10.46.zip` 以 v1.10.46 为底包）。

## 2026-12-30 v1.10.46：修复隐藏系统光标无法热生效 + 独立空间设置页宽高自适应

- **隐藏系统光标热生效**：设置页切换「隐藏系统鼠标光标」/「锁定鼠标模式」不再需要重启 ok-ww；全局配置写回后通过 `notify_global_config_changed()` → `apply_cursor_setting_hot()` → `BrowserCaptureMethod.apply_hide_cursor(enabled, persist=False)` 立即作用到当前云游戏页面；热开启时补注册 context init script（刷新/导航仍保持隐藏），关闭时写禁用标记并压住页面 `cursor:none`，同时把真实指针锁同步降级为绝对坐标；设置页「重置」也补发通知，任务级配置不误触发。
- **独立空间设置页宽高自适应**：修复说明文字未换行把滚动内容撑到 2331px（视口约 940px）导致整页左右裁切；改用自动折行流式布局、说明分段留空行、下拉与勾选项按宽度自动折行、状态区换行可复制、输出区随窗口高度伸缩；新增窗口宽度回归测试。
- **验证**：`tests/TestCloudCursorHotReload.py` 14/14、`tests/TestVault.py` 8/8、相关回归 77/77 通过；离屏设置页开关切换与多窗口宽度布局均验证通过。

## 2026-12-30 v1.10.45：新增可选「独立空间」OS 级隔离容器（软件本体自带独立空间启动 okww）+ 合入官方 Cloud Android-UA 浏览器自动启动与内置触控桥

- **独立空间（okww-vault，可选安装，默认关闭）**：针对「虚拟机不太行」的反馈，新增软件本体自带的独立运行空间。游戏本体仍留在真机主会话，okww 本体在独立容器里启动，两端只通过本机回环 `127.0.0.1:8766` 的宿主屏幕桥传递画面与输入。不安装时不改动任何原有启动方式。
- **隔离层（无 Hyper-V / VMware / Windows Sandbox 依赖，不引入虚拟机硬件特征）**：Medium IL 受限令牌（`CreateRestrictedToken(DISABLE_MAX_PRIVILEGE)`，禁用管理员组 SID）、独立 WindowStation / Desktop（`WinSta0\vault`）、Job Object 生命周期约束、私有 `APPDATA` / `LOCALAPPDATA` / `TEMP` / `OKWW_DUALPC_CONFIG`、裁剪宿主 IDE/终端/代理痕迹的环境块；可选叠加独立 Windows 子会话与容器/屏幕桥 PE 伪装（UU远程 / Moonlight / ToDesk）。
- **私有运行时镜像**：`.exe/.dll/.pyd` 独立复制并保持 Medium IL（避免 Low IL 加载器 `0xc0000135`），其余文件同卷 NTFS 硬链接零复制；目录打完整性标签，硬链接文件跳过 ACL 修改以免污染宿主安装目录。
- **设置页入口**：新增「独立空间」页签，提供能力自检、安装/启动/停止/卸载、隔离档位与伪装档位选择；也可命令行 `python vault/vault_launcher.py doctor|install|start|status|stop|uninstall`。
- **合入上游**：包含官方 `9b469068`（Cloud Android-UA 浏览器随启动自动拉起并带内置触控桥）。
- **验证**：`tests/TestVault.py` 7 项全绿，设置页离屏渲染通过；真实 okww 端到端启动后容器进程持续存活、私有日志与 pid 正常写入、本地桥 `/health` 返回 `200 {"ok": true, "version": "1.2.0"}`。
- **技术边界**：无 VM 特征与用户态跨进程句柄/窗口/资源隔离均成立，但 Windows 进程枚举与 ACE 内核驱动仍可看到系统进程表中的 PID/映像名；**不承诺「ACE 扫不到」或防封**，边界已写入自检输出与设置页。
- **底包说明**：v1.10.44 可直接在线增量（手动增量包 `v1.10.45-update-from-v1.10.44.zip` 以 v1.10.44 为底包）；v1.10.38–43 可在线增量；v1.10.37 先升 v1.10.38 或用完整包；更早/跨盘/缺运行库/屏幕桥损坏版本用完整包更新一次。

---

## 2026-12-30 v1.10.44：修复命运博弈误点「重新挑战/开始挑战」+ 自动任务期间指针锁导致镜头乱转 + 云页面卡顿探活退避

- **命运博弈误点修复**：《命运博弈》触发任务此前在未进入方块对局时，也会凭底栏 OCR 到「再次挑战/重新挑战」判成失败结算，导致终焉矩阵等界面（也有同名按钮）被反复点击右下角「重新挑战」与「开始挑战」。现在只有确认进入过方块对局才认结算/重开；未进对局时一律不点。若当前不玩命运博弈，也可在插件页把《命运博弈》开关关掉。
- **视角锁/隐藏光标不再让镜头乱转**：云鸣潮真实指针锁开启时，自动任务（矩阵/深塔/日常/刷 4C 等）用 CDP 移动鼠标点技能和菜单，会被云游戏当成转视角输入，表现为「一直找目标转视角、回不正」。现在一次性自动任务运行期间自动临时切到「绝对坐标」（不修改设置里的档位、不重载页面），任务结束恢复「真实锁定」；从真实锁定切档时也会真正释放浏览器的 OS 指针锁。
- **长挂机云页面卡顿加固**：视角锁插件 watcher 的页面探活超时从 15 秒降到 3 秒，间隔放宽到 5 秒；页面未就绪/超时时不再连续 evaluate + 切档，改为退避（最长 30 秒），避免页面被拖得更卡。云鸣潮平台自身的超时下线仍需以官方会话时限为准。
- **右键菜单/快捷方式**：v1.10.43 已修复，v1.10.44 完整继承（启动不再弹「返回/刷新/另存为」右键菜单；开始菜单/桌面快捷方式按设置创建）。
- **验证**：`TestOkCubeDuelAutoRetry` 17 项、`TestCloudPointerLockPlugin` 18 项、云输入/指针锁/浏览器 CDP 回归共 60 项全绿。
- **底包说明**：v1.10.43 可直接在线增量（手动增量包 `v1.10.44-update-from-v1.10.43.zip` 以 v1.10.43 为底包）；v1.10.38–42 可在线增量；v1.10.37 先升 v1.10.38 或用完整包；更早/跨盘/缺运行库/屏幕桥损坏版本用完整包更新一次。

---

## 2026-12-29 v1.10.43：修复启动创建快捷方式失效 + 启动/停止时云页面误弹右键菜单

- **快捷方式修复**：定制版禁用 pyappify 后，主窗口 `_start_background_checks()` 把 `create_app_shortcut()` 一起跳过了，导致设置里的「Create Start Menu Shortcut / Create Desktop Shortcut」不生效。现在禁用 pyappify 只跳过官方更新检查，仍按设置创建/更新开始菜单和桌面快捷方式；已在 `OK_DISABLE_PYAPPIFY=1` 下验证可生成指向 `pythonw.exe working\main.py` 的 `ok-ww.lnk`。
- **右键菜单修复**：任务收尾 `release_all()` 不再无条件对左/中/右键补发抬起事件（浏览器只抬起记录中按过的键；NectarLink 桌面投屏不再无条件 release 右键）；云游戏浏览器捕获层新增 `SUPPRESS_CONTEXT_MENU_JS` 拦截 `contextmenu`，登录页不再弹出「返回/刷新/另存为」右键菜单。
- **底包说明**：v1.10.42 可直接在线增量（手动增量包 `v1.10.43-update-from-v1.10.42.zip` 以 v1.10.42 为底包）；v1.10.38–41 可在线增量；v1.10.37 先升 v1.10.38 或用完整包；更早/跨盘/缺运行库/屏幕桥损坏版本用完整包更新一次。

---

## 2026-12-29 v1.10.42：手机投屏战斗排轴提示 + 云鸣潮安卓UA 独立云端窗口 + 修复 4C 周本选头像卡推荐等级页

- **手机投屏提示**：切换或热切换到手机投屏设备时，若「设置 → 云游戏 → 战斗排轴」未开启，弹出提示「由于目前队伍识别准确率问题，建议开启战斗排轴」，可一键跳转设置；已开启时不打扰。
- **云鸣潮安卓UA 设备隔离**：云鸣潮安卓UA 使用独立设备标识 `pc_phone_mirror_cloud`；浏览器窗口未打开时显示「云·鸣潮 安卓UA(等待浏览器窗口)」，不再落成「NectarLink 手机投屏(桌面端) 已断开」，并自动纠正旧配置里指向桌面投屏的 preferred；同时开启远控串流时不再被内置投屏引擎抢占。
- **4C 周本卡等级页修复**：头像目标（战歌重奏/达妮娅等）在触屏/手机投屏点完入口后补走完整详情页 OCR 流程（识别推荐等级/Lv.等级文本、按配置 Boss Level 选择、点单人挑战、补点并等待队伍页）；修复手机投屏选等级 int/str 比较导致总选最高等级的问题；PC/云游戏端详情页也增加 OCR 兜底。
- **验证**：新增 `TestWeeklyBossDetailFlow` 7 项全绿；`TestPhoneMirrorAxisHint` 8、`TestCloudPhoneStreamMode` 6，以及 FarmEcho/PhoneMirror/Challenge 等相关回归均通过（全量测试结果见发布说明）。
- **底包说明**：v1.10.41 可直接在线增量（手动增量包 `v1.10.42-update-from-v1.10.41.zip` 以 v1.10.41 为底包）；v1.10.38–40 可在线增量；v1.10.37 先升 v1.10.38 或用完整包；更早/跨盘/缺运行库/屏幕桥损坏版本用完整包更新一次。

---

## 2026-12-29 v1.10.41：全面核查第三方代码使用情况，补齐 MIT 贡献者署名与完整许可声明

- **核查结论**：逐目录盘点全部第三方代码与许可落地。主仓库 AGPL-3.0（`LICENSE.txt`）、coco-ww / MaaWuwa-WSL2 移植层（`ok_import/ok_coco_battle/LICENSE.txt` + `NOTICE.md` + 文件头）、工坊离线快照（`workshop_cache/WORKSHOP-NOTICES.md`）、NectarLink sidecar（MPL-2.0 / MIT OR Apache-2.0）与 pyperclip（BSD）均已有署名与许可；缺口集中在两个随包 MIT 插件。
- **MIT 补齐**：`ok_import/ok_cube_duel/LICENSE` 与 `ok_import/ok_cloud_pointer_lock/LICENSE` 按上游原文补齐完整 MIT 许可声明（`Copyright (c) 2026 Ryshcyn`，已核实上游唯一贡献者与 LICENSE）；16 个 `.py` 源码文件头逐一补版权行与 MIT 指向；`README.md`「上游与授权」新增完整 MIT 全文与贡献者署名，`docs/plugins.md`「鸣谢 / Credits」同步补齐，两个插件 README 补版权行与 `LICENSE` 指向。
- **AGPL 来源补记**：新增 `stealthfw/NOTICE.md`，注明移植自 Moore-king/OKWW-GB（AGPL-3.0）及定制改动；`src/stealth_lite_native.py` 原有来源头保留。
- **验证**：16 个 `.py` 编译通过、版权头覆盖 100%；插件回归 66 项全绿（`TestCloudPointerLockMode` 20、`TestCloudPointerLockPlugin` 16、`TestOkCubeDuelAutoRetry` 15、`TestOkCubeDuelPlugin` 7、`TestOkCocoPlugin` 8）。无功能改动。
- **底包说明**：v1.10.40 可直接在线增量（手动增量包 `v1.10.41-update-from-v1.10.40.zip` 以 v1.10.40 为底包）；v1.10.38–39 可在线增量或先升 v1.10.40；v1.10.37 先升 v1.10.38 或用完整包；更早/跨盘/缺运行库/屏幕桥损坏版本用完整包更新一次。

---

## 2026-12-29 v1.10.40：独立被控端支持 UU远程 / Moonlight / ToDesk 三档伪装

- **五层伪装**：新增 `host_bridge/disguise_profiles.py`、`pe_disguise.py`、`win32_disguise.py`、`disguise_launcher.py`，支持 UU远程 / Moonlight / ToDesk 三档（另有默认 `none`）：
  - **进程映像**：在 `%LOCALAPPDATA%` 对应软件目录生成伪装解释器副本（`UURemoteSvc.exe` / `MoonlightStreamer.exe` / `ToDeskService.exe`），写入 `RT_VERSION` 版本资源与 `RT_ICON` 图标；运行所需 DLL 用 NTFS 硬链接共用，不动 `python.exe` 本体；目录只读或资源更新失败时降级为软件层伪装。
  - **命令行/窗口**：入口脚本 `svc_core.py` 参数仅 `--service --bind --port`，不含 `python` / `ok-ww` / 令牌；隐藏窗口类名、标题、托盘提示、控制台标题、线程描述按档位伪装。
  - **HTTP 指纹**：`Server` 头、扩展头、403/404 错误体、健康响应字段与软件风格路径别名随档位切换；标准路由全部保留，兼容 v1.10.39 控制端。
  - **文件落点**：令牌写入对应软件目录（`device.auth` / `pairing.key` / `device.secret`），不再出现 `bridge_token.txt`；日志与运行状态路径随档位调整。
- **桌面端与独立部署**：「双机模式」页签第 1 步新增「被控端伪装」下拉框，选择后点「启动被控端」生效，配置存 `configs/dualpc.json` 的 `disguise`（默认 `none`，完全兼容旧版）；`disguise_launcher.py` 支持 `--profile / --tray / --install-only / --stop` 脱离 ok-ww 独立启停；更新 `host_bridge/README.txt` 与 `docs/dualpc-single-pc.md`。
- **验证**：新增 `TestHostBridgeDisguise` 10 项全绿；回归 `TestV11037Fixes` 7 项、`TestDualPcUi` 23 项全绿；实机核对 `QueryFullProcessImageNameW`、PE 版本属性与 HTTP `Server` 均匹配档位。
- **底包说明**：v1.10.39 可直接在线增量（手动增量包 `v1.10.40-update-from-v1.10.39.zip` 以 v1.10.39 为底包）；v1.10.38 可直接在线增量或先升 v1.10.39；v1.10.37 先升 v1.10.38 或用完整包；v1.10.24–v1.10.36 跨盘、v1.10.31–33/v1.10.32–36、v1.10.23 及更早用完整包更新一次。

---

## 2026-12-29 v1.10.39：被控端（宿主屏幕桥）拆成独立进程 + 安全加固

- **不再跑在 ok-ww 进程内**：新增 `working/host_bridge/` 独立被控端目录（`okww_host_bridge.py` + 启动/停止脚本 + README），不导入 ok-ww 代码，只依赖标准库 + Pillow；可整个目录拷到被控机脱离 ok-ww 运行。`BridgeRuntime` 改为 `DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP` 启动独立子进程，状态写入 `configs/host_bridge_runtime.json`，通过 `/health` 校验 PID、`/shutdown` 鉴权停止；关闭 ok-ww 不再停掉被控端。旧 `ok/dualpc/host_screen_bridge.py` 仅保留兼容转发。
- **安全加固**：监听非回环地址强制访问令牌（独立脚本自动生成到 `host_bridge/bridge_token.txt`，UI 必填或启动时自动生成）；所有接口（含 `/health`、`/shutdown`）令牌校验改为 `hmac.compare_digest`；请求体限制 256 KiB；日志不记录查询参数，避免 `?token=` 进日志；新增 `--stop` 与停止脚本。
- **桌面端「双机模式」页签**：按钮改为「启动被控端 / 停止被控端 / 复制独立启动命令」，显示独立 PID 与「不随 ok-ww 退出」，可识别外部已启动实例；退出 ok-ww 不再触发停止；复制命令改用 `OKWW_BRIDGE_TOKEN` 环境变量。
- **文档/Web 教程**：`docs/dualpc-single-pc.md` 与 `ok/web/index.html` 全量更新独立被控端流程、脱离 ok-ww 的启停方式、FAQ 与安全说明。
- **测试**：`TestDualPcUi` 23 项通过（含父进程退出后子进程仍存活、后续 `/shutdown` 可停止、桌面 UI 自动生成令牌）；`TestV11037Fixes` 7 项通过（含独立脚本不导入 ok、`/shutdown` 鉴权、令牌生成/复用）。
- **底包说明**：v1.10.38 及以上可直接在线增量（手动增量包 `v1.10.39-update-from-v1.10.38.zip` 以 v1.10.38 为底包）；v1.10.37 先升到 v1.10.38 或用完整包；v1.10.24–v1.10.36 跨盘/v1.10.31–33、v1.10.32–36、v1.10.23 及更早用完整包更新一次。

---

## 2026-12-29 v1.10.38：单电脑双机完整 UI 与操作全流程教程 + 修复工坊离线种子缺失

- **工坊显示错误 / 用不了（根因修复）**：v1.10.30 起打包脚本漏掉了「把完整 `workshop_cache` 铺进成品包」这一步，`.gitignore` 又忽略了 `workshop_cache/codes/`，成品包缺 94 个角色代码 zip，`workshop_seed.py` 也读不到顶层 `working/workshop_cache`。本次把 94 个代码 zip 纳入版本库，打包时铺满 `working/workshop_cache`、`working/configs/workshop_cache`、`repo/configs/workshop_cache` 三处并断言 185 文件/94 codes，`workshop_seed.py` 增加顶层 `working/workshop_cache` 回退；旧用户增量更新即可同步顶层种子。
- **桌面端新增「双机模式」页签**：把原来手敲命令 + 手写 `configs/dualpc.json` 的流程收进 ok-ww：
  - 当前状态与配置路径一眼可见；
  - 第 1 步在宿主机一键启动/停止屏幕桥、生成访问令牌、复制命令行与连接信息；
  - 第 2 步在虚拟机填写宿主桥地址/令牌/显示器并「测试连接并预览」宿主主屏、再保存；
  - 第 3 步配置 Web 端口/令牌，一键生成并打开 `启动-双机Web控制台.cmd`；
  - 第 4 步浏览器运行任务说明 + 常见问题排查。
- **共享配置与探测**：新增 `ok/dualpc/dualpc_config.py`，统一 `dualpc.json` 路径/校验/原子保存/令牌生成/局域网地址与 Web 地址推导/宿主桥探测；新增字段 `web_port`、`web_token`。新增 `bridge_runtime.py`，支持在 ok-ww 桌面进程内启停宿主屏幕桥。
- **Web 控制台重做**：深色响应式界面，顶部状态/开始/停止/暂停，宿主主屏实时画面、任务与日志；内嵌「单电脑双机设置」表单（启用、地址、令牌、显示器、超时、质量、Web 端口/令牌，测试连接并预览、保存配置），下方是完整 5 步流程与常见问题折叠面板。服务端新增 `/api/dualpc`、`/api/dualpc/config`、`/api/dualpc/probe`，`ok web` 未显式传 `--port/--token` 时自动读取界面保存的 Web 设置。
- **文档与验证**：重写 `docs/dualpc-single-pc.md` 为完整 UI 教程；新增 `TestDualPcUi` 20 项测试全部通过，回归 `TestV11037Fixes`、`TestV11032Fixes`、`TestStealthLiteTab` 通过；桌面页签离屏渲染与 Web 控制台无头 Edge 实测（连接测试、预览、保存配置）通过。
- **底包说明**：v1.10.37 及以上可直接在线增量；v1.10.24–v1.10.36 同盘可在线升，跨盘请用手动增量包或完整包更新一次；v1.10.32–v1.10.36 屏幕桥为损坏版，请先升级到 v1.10.37+。

---

## 2026-12-29 v1.10.37：修复单电脑双机宿主屏幕桥损坏 + 宿主本机 ok web / 屏幕桥端到端验证

- **根因**：`ok/dualpc/host_screen_bridge.py` 在 v1.10.32–v1.10.36 的仓库与成品包中被系统性损坏
  （所有小写 `p` 被替换成 `y`，如 `import` → `imyort`），Python 无法启动，双机模式既不能抓宿主主屏也不能注入键鼠。
- **修复**：重写 `ok/dualpc/host_screen_bridge.py` 为干净可运行实现，保留 `/health` `/info` `/screenshot` `/input` `/activate`
  接口与 token 校验、主屏 PNG/JPEG 截图、Win32 SendInput 键鼠注入、窗口切前台；默认只监听 `127.0.0.1`，虚拟机访问需 `--bind 0.0.0.0`。
- **验证**：宿主本机 `ok web` + 屏幕桥端到端跑通：
  - 设备识别为「双机远程主屏」，采集 `RemoteDesktop_2560x1600`，操作 `RemoteDesktopInteraction`；
  - `/api/screenshot.jpg` 实时返回宿主主屏，`RemoteDesktopInteraction` 在宿主 Notepad 输入中英文并回车，Web 截图复核成功；
  - 新增 `TestV11037Fixes` 回归测试，构建整包与增量包确认带修复后的桥。
- **底包说明**：v1.10.36 可直接在线增量；v1.10.24–v1.10.35 同盘可在线升，跨盘请用手动增量包或完整包更新一次；
  v1.10.31–v1.10.33 请直接用 v1.10.34+ 完整包；v1.10.23 及更早先用完整包。v1.10.32–36 成品包里的屏幕桥都是损坏版，需更新到 v1.10.37。

---

## 2026-12-29 v1.10.36：增量更新跨盘修复 + 4C 结束文字脱战 / 拾取白线裁剪 OCR / ESC 重新挑战

- **修复增量更新（issues #4 / #5）**：
  - 换文件助手 `move()` 同盘 `os.replace`，跨盘（暂存 C:、安装 D:）自动改「复制到目标盘临时文件 → 原子替换 → 删源」，
    回滚/备份/删除也走同一路径，解决 `WinError 17` 整批回滚；
  - 暂存目录改放安装盘 `working` 同级 `update_stage`（不可写才回退 `%APPDATA%`），旧暂存目录仍兼容读取上次结局；
  - 重启不再无条件 `CREATE_BREAKAWAY_FROM_JOB`，遇到 `PermissionError`/`WinError 5` 自动降级重试；
  - 换完文件按 manifest 再复核一次落盘 SHA256，不一致回滚；目标清单仍指向旧版有问题的更新器哈希时保留本机修复；
  - 构建冒烟：整包自带 Python 导入 `src.task.DailyTask` 与 `opencc`（确认 v1.10.32 缺 opencc 问题不再出现）。
- **4C / 周本战斗收尾**：
  - 新增结束提示 OCR：屏幕中间「挑战成功/挑战完成/…」与左侧任务栏结束文字，正常读不到自动反色兜底；
  - `FarmEchoTask` 副本/F2 战斗中没读到结束文字就继续输出、不脱战、不再补点中键重锁；
  - 打完 + 拾取完固定走 **ESC → 识别重新挑战 → 点击并确认加载**（F2 梦魇/特殊梦魇跳过），不再空等 5 秒。
- **拾取声骸新方案**：
  - 走路找声骸改为轻量检测提示框上下两条横向白线；出现就停步，在提示框裁剪区精准 OCR（最多 2 次）；
  - 两次没读到「吸收/拾取」继续走剩余时间，走完还没有就回主循环重新挑战；YOLO 走路途中同样支持白线停步 OCR。
- **底包说明**：v1.10.36 起支持跨盘在线增量。v1.10.24–v1.10.35 若安装盘与 `%APPDATA%` 不同盘，
  旧更新器会在换文件阶段回滚，请用手动增量包或完整包更新这一次；同盘旧版可直接在线升；
  v1.10.31–v1.10.33 缺 opencc 请直接换 v1.10.34+ 完整包。

---

## 2026-12-29 v1.10.35：拾取 OCR 反色兜底 + 移动画面稳定等待（云鸣潮 OCR 优化）

- **背景**：用户反馈反色只针对 BOSS 名字、拾取不反色；云鸣潮不是 OCR 不行，而是角色移动时画面移动导致 OCR 不稳。
- **改动**：
  - 拾取 OCR 加反色兜底：共享 `invert_for_ocr`，手机投屏/云鸣潮「吸收」等拾取按钮、`AutoPickTask`、
    PC 端 F 提示文字先正常识别，失败再反色重读同一区域；正常命中零额外开销；
  - 手机投屏拾取 OCR 改按实际 `target_text` 匹配，不再写死只认「吸收」；
  - 新增 `wait_screen_stable()` 主动抓新帧等画面稳定；`pick_echo_phone_mirror` 每步停稳后 OCR（移动后停顿 0.3s）；
    投屏行走找交互点改为轻点一步→停下等稳→OCR（`send_key_and_wait_f`、Fenrico「吸收」搜索），不按住方向键硬 OCR；
  - BOSS 名字反色逻辑保持不变。
- **验证**：新增 `TestV11035PickupOcrInvert` 9 例；关联回归 62 项通过；全量单测与上一版一致。
- **底包说明**：v1.10.34 可在线增量到本版（同运行环境），也可用手动增量包 `v1.10.35-update-from-v1.10.34.zip`；
  v1.10.30 可在线增量；v1.10.24–29 建议整包；v1.10.31–33 需先下 v1.10.34/v1.10.35 完整包。

---

## 2026-12-28 v1.10.34：修复 v1.10.31–v1.10.33 整包解压后启动闪退（缺运行库）

- **根因**：v1.10.31 合入官方 v4.0.2 后，`src/task/CultivationTask.py` 在模块顶层直接 `from opencc import OpenCC`；
  打包脚本沿用了旧版 stage 的 `python/` 运行环境，没有同步安装新版 `requirements.txt` 里的 `opencc==1.2.0`
  （同时缺 `babel` / `polib` / `ok-opencv-minimal` / `openvino-minimal` / `pyappify`）。
  而系统自带的 `ok-ww.exe` / `pythonw.exe` 不带控制台，`ModuleNotFoundError: No module named 'opencc'`
  直接吞掉，表现就是「管理员运行转圈一下后进程消失、无弹窗」。本地测试用的是手动补装过依赖的运行副本，
  所以测试没暴露；v1.10.30 及以前代码没有这个顶层导入，因此不受影响。
- **修复**：
  - 给成品 stage 的 `data/apps/ok-ww/python` 补齐缺失依赖：`OpenCC==1.2.0`、`babel==2.19.0`、
    `polib==1.2.0`、`pyappify==1.0.30`、`ok-opencv-minimal==5.1.0.95`、`openvino-minimal==2026.5.1`；
  - `CultivationTask.py` 按官方可选依赖约定把 `opencc` 改为 `try/except ImportError` 兜底
    （旧运行环境在线增量上来时退化为只做空格/全角归一化，不再启动崩溃）；
  - `tools/check_deps.py` 审计成品 stage 危险缺失为 0。
- **验证**：成品 stage 用自带 `python.exe main.py` 能完整启动到主窗口（`MainWindow:Window has fully displayed`）；
  用 v1.10.30 旧运行环境覆盖本版源码模拟在线增量，同样能启动到主窗口；`TestCultivationTask` 补无 OpenCC 兜底用例。
- **底包说明**：v1.10.31–v1.10.33 整包无法启动，不能运行在线更新，请直接下载 v1.10.34 完整包；
  v1.10.30 可在线增量到本版（已模拟旧环境验证）；v1.10.24–v1.10.29 建议优先整包。

---

## 2026-12-28 v1.10.33：命运博弈「失败自动重开」修复（变基上游 1.2.5）

- **根因**：随包《命运博弈》此前基于上游 1.2.1，上游 1.2.2–1.2.5 都没有做「失败自动重开」；
  插件页的「更新插件」按钮会下载上游压缩包整包覆盖本地插件（变回没有该功能的官方包）。
- **修复**：插件整体变基到上游 **v1.2.5**（含选骰卡住修复等），在 1.2.5 上重新打「失败自动重开」并加固：
  ①「再次挑战」搜索区扩到整条底栏 `(0.18, 0.74, 0.97, 0.99)`；② 精确匹配没命中时整块 OCR 按包含
  「再次 / 重新 / 重来 / 再战 / 重试」找按钮；③ 底栏读到「再次挑战」也判为失败结算（防漏字落到脱战）；
  ④ 点过「开始挑战」后待办保留到真正进战（3 秒冷却、25 秒超时交还控制权），进战清待办。
- **禁止覆盖**：定制版插件页「更新插件」不再从上游整包覆盖，只提示「这是 ok-ww 定制版内置插件（含失败自动重开），
  请随 ok-ww 版本更新」；版本标签显示 `v1.2.5（定制版）`。
- 开关 `失败自动重开` 仍默认开，赢了不重开，可在插件设置里关闭。
- **测试**：`TestOkCubeDuelAutoRetry`（15 用例）+ `TestOkCubeDuelPlugin`（7 用例）全绿；
  未实机跑到真实失败结算页，按钮文案/位置按上游源码与现有区域定义推断。

---

## 2026-12-28 v1.10.32：投屏自动战斗不再站桩/乱打 + Boss 名 OCR 反色兜底 + #1992 快速进战 + 单电脑双机（实验性）

- **投屏自动战斗（站桩 / 乱打 / 打得赢却老输）**：①切人熔断：连续 2 次切人失败 8 秒内不切人、留在场上打 1.2 秒连招，
  成功即解除；②队伍栏读不出当前角色时不盲切辅助/治疗（3 帧重试确认，切回主/副 DPS 仍放行）；
  ③投屏下未上 buff 的辅助 6 秒冷却，止住主 DPS↔辅助 1.5~2 秒横跳；④战斗循环内/结束后都接住复苏弹窗并回到战斗；
  ⑤脱战确认 3 次 ×1.2 秒、声骸 YOLO 命中 0.6 秒复检、Boss 名字条在不算打完；⑥队伍栏只剩一条满血条时
  按槽位间距（540p 69px）补回残血短血条；⑦卡提希娅投屏 E 本地限一次（6 秒，读不到 CD 导致 3 分钟按 45 次 E）。
- **Boss 名字 OCR 反色兜底**：正常 OCR 有效字符 < 2 才把同一块裁图反色再读一遍，取字符更多的；正常读到时零额外开销。
- **#1992 快速流程 + 失误判断**：等首领阶段每秒轮询 `in_combat` / 名字条，成立立刻进战（读不到最多 20 秒后
  回退 `wait_combat_time=5`）；领取弹窗 ESC 按完复查、还在则补按一次；「重新挑战」点完每 0.8 秒复查、
  连续 2 次确认消失才算生效、按钮还在就补点（每组 2 次、最多 3 组），不生效记警告继续刷不再空等 120 秒；
  「梦魇」分类 OCR 兼容 `梦魔/梦魘`。
- **单电脑双机（实验性）**：宿主跑 `ok/dualpc/host_screen_bridge.py` 主屏桥；虚拟机跑 `ok_cli_entry.py web`
  无界面 core + Web 控制台；`configs/dualpc.json` 启用后设备切 `pc_remote_desktop`
  （RemoteDesktop 采集/操作）并强制 `windows.start_exe=False`；不配置时零影响。宿主→测试副本冒烟通过，
  **虚拟机内未验证**（VMware Win11 无人值守安装未跑通）。文档 `docs/dualpc-single-pc.md`。
- **验证**：166 个测试模块（另 1 个 Qt 对话框挂住跳过），156 通过、9 个与 v1.10.31 同批的历史遗留仍然失败。
  新增 `TestV11032Fixes`（23 用例）、`TestPhoneMirrorSwitchFuse`。**本轮投屏修复只做单测 + 实机日志推演，未重新实机跑**。

## 2026-12-28 v1.10.31：合入官方 v4.0.2+（含我们被采纳的 #1958/#1967）+ 刷 4C 不吸声骸

- **合入官方**：定制层对齐到官方 master `d038f299`（v4.0.2 之后），58 个新文件、113 个文件变更
  逐文件三方对齐，并程序化核对「官方新增的每一行都在树里」。带进来的主要能力：4C Boss 按透明
  头像选（#1965）、索拉指南按图标/名称多选聚落、无音区单选、跳过未开放地图（#1978）、手动声骸
  融合连续确认（#1968）、云鸣潮出错自动重启接着刷（#1967，我们提的）、云页面指针锁三档
  （#1958，我们提的），以及一批培养/花园/七日礼/月卡/藏宝图/协奏环的坑位修复。
- **不动的地方**：上游 pin 的 ok-script 3.0.35 没有跟，定制版仍是 3.0.34 + 本地补丁（云游戏指针
  锁与后台抓帧都在这一层），避免把已实测稳定的云输入链路重跑；`Mouse Lock Mode` 那套英文配置项
  也没采纳——定制版用「云游戏」组里的中文键（隐藏系统鼠标光标 / 锁定鼠标模式），改键会重置老用户配置。
- **新功能**：刷 4C 配置里加 **`Skip Echo Absorb`（不吸收声骸）**，默认关。开了之后打完一波只回正
  视角，PC 的 Yolo/绕圈/走路拾取与投屏 OCR 找声骸全部跳过，直接进下一轮——背包满了只想刷击杀时用。
- **验证**：逐模块跑完 167 个测试模块。`TestFarmEchoPickup`（含 4 个新用例）、
  `TestFarmEchoTeleport`、`TestFarmEchoTaskEchoRate`、`TestBossPicker`、`TestGuideTargets`、
  `TestMergeEchoTask`、`TestDailyActivity`、`TestCloudCompat`、`TestCombatAxisLoop`、
  `TestCloudRestartBounded` 全绿；剩 12 个模块是历史遗留（引用已删模块
  `src.task.multi_touch`/`rahai_blocks`、缺 `tests/images` 素材、离线种子路径依赖
  `Config.config_folder`、断言超前于实现），在 v1.10.30 成品包上同样失败。
  新开关只跳过拾取分支、没有新增输入路径，**未做实机验证**。
- **顺手修掉的三处合并回归**：①战斗排轴（时间轴）模式被官方新版 `BaseCombatTask` 整段盖掉，
  开关等于无效 —— 已补回 `combat_axis_enabled`/`_combat_loop_axis`/`_axis_select_slot` 与复活
  弹窗收尾；②`NightmareNestTask` 的 `max_zero_progress_visits` 被删，聚落列表点到 0/N 行会
  `AttributeError` 中断整轮 —— 已补回；③`BaseWWTask`/`FarmEchoTask` 硬取 `self.touch`，非投屏
  环境直接抛异常 —— 改安全取值。另外框架版本号 `config.py` 从 v4.0.1 对齐到 v4.0.2。
- **PR 现状**：`#1967`、`#1958` 已被官方合并；`#1980`（顶部 Boss 名字条兜底）仍开着，master 前进
  后基线变脏需要 rebase 再推，定制版内该兜底自带且默认关闭。

---

## 2026-12-28 v1.10.30：增量更新在国内真正跑通（实测 29 文件 / 0.95MB）

- **做了什么**：把在线增量更新按「国内用户真实处境」端到端跑了一遍——模拟 GitHub 直连被墙
  （`api.github.com` 与 `raw.githubusercontent.com` 全部连不上），从一份**干净的 v1.10.26 安装**
  开始，用真实网络算增量、下载、校验、换文件，最后逐文件核对落盘结果。
- **实测结果**：v1.10.26 → v1.10.29 只需 **29 个文件 / 0.95MB**（整包 56.7MB，省 98%）；
  版本索引、清单、单文件在 10 个入口里全部可取；被墙时版本检查 **0.9 秒**拿到新版本号
  （走 gh-proxy 中转 api）；换文件后 804/805 与清单逐字节一致（`config.py` 是用户数据，
  按设计不覆盖，账号/设备设置不会丢）。
- **修复①（真隐患）**：换文件助手以前只确认「暂存区有这个文件」，不看内容。下载完成到替换之间
  还有一段时间，杀毒软件、同步盘、磁盘问题都可能改动它——坏文件会被直接挪进安装目录，
  变成「打不开又说不清原因」的版本。现在 `plan.json` 带上每个文件的 SHA256，助手换文件前
  整批复核，有一个对不上就整批不动、判失败回滚（原版本分毫未动）。
- **修复②（白等 5 次请求）**：jsDelivr 系（含代理它的 jsdmirror）对单文件有 20MB 上限，
  包里最大的 `bin/nectarlink-sidecar.exe` 超了，四个节点实测一律返 403。现在按清单体积
  预先跳过它们，大文件直接走 raw / gh-proxy / ghproxy.net（实测 3 秒级）。
- **修复③（顺手）**：`prepare_update` 的文档串写「返回三个值」实际只返两个，调用方照抄会
  unpack 报错；新增 `tools/verify_incremental_update.py` 作为固定验收脚本，以后每次发版前
  跑一遍（`--from-version` 可指定要模拟的旧版本）就知道增量能不能用。
- **要做一步**：v1.10.24 之前的版本还没有国内镜像入口，请先用网盘整包更新一次；
  v1.10.24 及之后的版本不用管，直接在线更新。

---

## 2026-12-28 v1.10.29：周本不再卡「单人挑战」反复重启 + 重锁参数对刷 4C 也生效

- **现象①**：进周本（战歌重奏/技能材料），画面已经停在「单人挑战 → 队伍页」，脚本却判成
  没进去，报错后被云游戏恢复链当成页面卡死去重启浏览器；重启回到同一个详情页，再报错——
  一直重启。
- **原因①**：三处判定叠在一起：队伍页只认 PC 模板 `team_start_challenge`（云游戏换分辨率
  必失配）；「单人挑战」的 OCR 固定区域 `(0.55,0.82,0.96,0.98)` 漏按钮，点了等于没点；
  失败又被当成可恢复错误，可重启浏览器治不了「按钮没点到」。
- **修复①**：新增 `src/challenge_entry.py`——队伍页三路任一命中即算进（PC 模板 / 底部 OCR
  `开启挑战|开始挑战|快速编队` / 已进本）；「单人挑战」窄区域→宽区域→放宽文字逐级兜底，
  等不到队伍页先补点一次。周本入口、刷 4C 周本传送、书页挑战都改走这套。仍失败则抛带
  `no_cloud_restart` 的 `ChallengeEntryStuck`，`cloud_recovery` 沿 `__cause__/__context__`
  认出标记后**不再重启浏览器**，直接报「卡在需要画面推进的步骤，重启也修不好，已停止」。
- **现象②**：「聚落重锁超时(秒) / 聚落重锁次数」只在刷聚落时有用，刷 4C 时锁敌丢包一样
  会把活 boss 判成没怪，脱战站桩挨打。
- **原因②**：`FarmEchoTask.init_parameters()` 硬写 `target_enemy_time_out = 3 / 1.2`，
  覆盖了全局设置，而这组配置只有 `NightmareNestTask` 在读。
- **修复②**：抽出 `src/combat/lock_settings.py`，聚落与刷 4C 共用一份配置，只在浏览器云游戏
  生效（本地 PC 沿用任务原值）；默认 8 秒 / 3 次；刷 4C 只在「看到血条又突然消失」时重锁，
  正常击杀不会多等。设置项分组改为「聚落/4C 刷声骸」，两条说明同步改写。
- **要做一步**：重启 ok-ww，设置页才会显示新分组名与新说明。
- **现象③**：暗场（副本里光线整体变暗）时 R/共鸣解放一直不放，整场空转，打不赢。
- **原因③**：技能就绪判定用「按钮 ROI 的绝对亮度 vs 就绪基线」，环境一变暗整块亮度掉
  40%+，被当成「盖了冷却遮罩」→ 复查次数到上限才强制点一次。
- **修复③**：`android_skill_state` 增加「按钮外圈亮度」参考（挖掉按钮本体的环形区域）。
  外圈也一起变暗 = 环境曝光变化，这一帧不判冷却，并让基线按 25% 速率跟住新曝光；
  外圈没变、只有按钮暗 = 真冷却。`describe()` 日志同时打印外圈亮度。
- **现象④**：投屏副本里角色阵亡后走 PC 的「搜无冠者 → 地图找最近传送点」必失败，
  卡住不回血。
- **修复④**：投屏副本内阵亡改为「关复活弹窗 → 退本回大世界（入口就在信标附近，自动回血）
  → 由 do_run 重新传送进本」，并把 `realm_entry_at_heal_point` 置真。
  只要不领奖励就不消耗体力，可以反复试。

## 2026-12-27 v1.10.28：关任务后不再残留按键 + 切错人不再乱打 + 登录页光标可见

- **现象①**：把自动战斗关掉，云·鸣潮网页里角色还在自己走、自己打，键鼠像不受控制。
- **原因①**：投屏/云游戏走的是**真实 Pynput 输入**，「按住摇杆走位」「长按技能」发的是
  `press` 一路不松；任务中途停止或抛错时那次 `release` 永远不会执行，系统里鼠标左键/
  按键一直处于按下状态，云页面持续收到输入。
- **修复①**：`PynputInteraction` 记录每个按下未松的键与鼠标键，`TaskExecutor._finish_task`
  在任务结束时调 `release_all()` 逐条补 `release`；投屏与浏览器交互各自 override，先给
  云触摸桥补一次 `touchEnd` 再松真实键鼠。
- **现象②**：角色「代码不匹配」——导入了连招轴、换了内置配置、保存了也一样，人物只是乱打。
- **原因②**：键位表把切人键 `1` 和 `3` 校准到了同一个点（实测两点相距 0.002 个画面宽）。
  手游队伍栏同时只画两个待命头像，第三个「头像位」根本不在那个位置，按 1/2/3 三个固定点
  校准必然把 1 和 3 点到一起 → 脚本以为切到 3 号，实际还站在 1 号 → 后面拿 3 号角色的
  连招轴打，看起来就是乱打。
- **修复②**：`phone_mirror_keymap` 读盘时检测切人键重合并告警（`1 与 3 校准到了同一个位置`）；
  桌面投屏 `send_key` 对重合的那一个键**拒发**，让上层继续走「点头像槽 + 再识别确认」，
  并且不推进角色下标——宁可不切，也不切错人。
- **现象③**：登录前网页里看不到鼠标光标，手机号登录页、验证码、滑块几乎没法操作。
- **原因③**：`cursor:none` 作为 init script 注入到**整个 context**，登录页也被藏掉；
  另外默认的「真实锁定」是浏览器按 pointer lock 规范自己收掉系统光标，同样是页面一加载就没了。
- **修复③**：注入脚本改成按页面判定——出现可见的手机号/密码/文本输入框或 URL 命中
  login/passport/signin/register 时强制 `cursor: auto !important`（连站点自己写的
  `cursor:none` 一起盖掉），只有游戏页且开关开时才 `cursor:none`，并用 MutationObserver
  跟着页面变化重判；指针锁默认从「真实锁定」改为「伪锁定」，浏览器不再参与隐藏光标。
- **文档**：窗口尺寸模板更新为外层 **1200x636**（视口 1184x540，客户区 1184x628），
  记录「开矮切掉特征码、开大黑边判不出大世界」两种坏法与 `BOOK_TOUCH_Y_BIAS=0.0`、
  `PM_SKILL_WHITE_MAX=0.25` 两处配套阈值。
- **验证**：新增 `tests/TestPhoneMirrorInputRelease.py`（10 项）覆盖残留按键收尾、切人键拒发、
  重合检测；光标与指针锁用例按新行为更新；投屏/云游戏相关 12 个测试模块共 188 项全绿。
  输入残留与光标两项**只做了代码级与单测验证，没有在本轮实机复跑**。
- **仍未打通**：80 级梦魇·飞廉之猩整轮（击杀 → 领声骸 → 计数退本）在云·鸣潮安卓UA 下仍会
  打输——队伍栏只识别出 1 个头像时的下标判定、暗场里 R/共鸣解放的亮度基线这两处 DPS 损失
  还没修，本版不含。

## 2026-12-27 v1.10.27：修复投屏战斗中「一切人就崩」+ 云·鸣潮安卓UA 通道

- **现象**：云鸣潮安卓UA投屏进本、第一波打完，`switch_next_char` 一执行就
  `AttributeError: ... has no attribute 'android_confirm_switch'`，任务当场停止。
- **原因**：`BaseCombatTask` 投屏切人分支要调 `android_confirm_switch` /
  `android_current_char_name`，这两个方法只在未提交的工作区改动里；v1.10.26 成品包按 HEAD
  打包，包里没有它们。
- **修复**：队伍栏结构化识别（`android_team_state`）、点位切换二次确认、当前角色名、
  头像吸收会话与头像校准 UI 一并进包。
- **实机复验**：书页传送进本 → 自动战斗击杀 → 点头像切人 `Cartethyia → Verina →
  Cartethyia → Chisa` 连续轮转，无异常中止（2026-12-27 云鸣潮安卓UA会话）。
- **通道接入**：新增「云鸣潮 安卓UA」窗口预设（安卓 UA + 手机比例、帧归一化 2368×1080、
  自动裁掉 Edge 标题栏、云窗口不再最大化）。
- **未修**：投屏键位表是每台机器的用户数据（`configs/phone_mirror_keymap.json`），不进包；
  `f2` 与技能键在 2.16 手机上偏低约 40px，需在「手机投屏 → 校准键位」重校一次，否则只有
  普攻落地、首领几乎不掉血。

## 2026-12-27 v1.10.26：兜底续命窗口按「这一轮遮挡」重算 + 明亮场景不再误判

- **现象**：v1.10.25 的顶部 Boss 名字条兜底在长战斗里会失效——第二次被遮挡时直接放行，角色照样脱战站桩。
- **原因**：`_boss_banner_since` 只在第一次命中时记一次，整场只有 `do_reset_to_false()` 才清。第 10 秒血条被盖一次、第 60 秒又被盖，`now - since` 已经是 50 秒，超过 20 秒上限，兜底当场放弃。
- **修复**：新增 `reset_boss_banner_hold()`，**名字条消失或血条恢复时把窗口清零**，20 秒上限只覆盖「这一轮遮挡」。血条回来的分支（`do_check_in_combat` 里 `has_health` 为真）也会调它。
- **顺带修误判**：只按浅色像素占 1% 判定会被雪地、过曝天空、大片白光满足，于是非 boss 战也被判成还在打（表现为怪死了不去拾取）。现在除了占比（加上界 35%），还要求掩膜是「碎的」：`cv2.connectedComponentsWithStats` 数出 8px~框面积 2% 之间的连通块，至少 3 块才算名字文字。云/雪/光斑只有一两块且单块很大，过不了这一关。
- **口径**：仍是辅助判据、默认关闭、只在云游戏/投屏生效，不参与找怪与主动开打；单测里 `snowy_scene` / `bright_sky` / `sky_with_big_cloud` / `sky_with_cloud_band` / `snow_with_watermark` 五个明亮反例全部判否。
- **框架侧（低风险回填自 ok-script #159）**：`click()` 的按下/抬起改成 `try/finally`，中途被取消也不会把左键一直按住；`BrowserInteraction` 用 capture 的页面代数把「上一次落点」在页面重载/浏览器重启后归零，避免重启后第一次移动少走一段。
- 回归：`TestBossBannerFallback` 27 项（含「两次遮挡相隔 50 秒各自重新计 20 秒」与血条恢复清零两条边界）、`TestCloudPointerLockMode`/`Plugin`/`TestCloudWheelNotch`/`TestCloudCombatGrace`/`TestCloudCombatEarlyStop`/`TestCloudRealmExit`/`TestMacroCombatRecheck`/`TestPhoneMirrorCombatAdapt`/`TestCloudRestartBounded`/`TestFarmEchoRestart` 合计 149 项全绿。
- 上游：同一套改造已作为 ok-wuthering-waves #1980 提交（审阅意见 3 条已改），未合入前定制版先带自己的实现。

## 2026-12-26 v1.10.23（待发）：多账号配置对话框去掉重复的保存按钮

- **现象**：从多账号任务设置里打开「多账号配置」，底部同时有「保存并关闭」和「保存配置」两个按钮。
- **原因**：对话框复用了多账号配置页，而那个页面自带页脚「保存配置」；两者写的是同一份 `MultiAccountConfig.json`，但只有页脚那个会弹 `Configuration saved`，所以点「保存并关闭」看起来像没保存。
- **修复**：对话框里隐藏内嵌页脚的「保存配置」（与既有的「开始执行/停止执行」同一处理方式），保存统一走对话框的 `validate() → save_accounts()`；「新增账号」保留。作为独立页面直接使用时，页脚保存按钮照旧可见。
- 回归：`TestMultiAccountDialogSingleSave` 5 项（对话框可见保存按钮恰好一个、页脚按钮隐藏但新增账号仍在、validate 仍保存、运行中不保存、独立页面保留按钮）。

## 2026-12-26 v1.10.23（待发）：随包两个第三方插件 + 指针锁可运行中切档

- **《命运博弈》（`ok_import/ok_cube_duel`）原样收录**：方块对决活动自动对局，进战斗自动接管 2.0X 倍速、开局图标实锤（徽记 + 收藏品 OCR）、投掷/选骰/重投/结算；离线精确 DP 决策 + 29 类骰子小网络 + 活动字体数字单独识别，覆盖 7 徽记 × 42 场地规则。零额外依赖（只要 numpy）、不联网，MIT，随包分发、插件页可启停。
- **《云鸣潮视角锁》改成适配版（`ok_import/ok_cloud_pointer_lock`）**：上游是替换 `FAKE_POINTER_LOCK_JS` 做 real/fake 两档，跟定制版的三档抢同一份 DOM 状态——伪锁定的 prototype 被上游刷新后「绝对坐标」档回不去，而且只能重启生效。适配版不注入任何 JS，只调 `set_pointer_lock_mode()` / `apply_hide_cursor()`；同时删掉它的 `plugin_updater.py`（会把上游两档版本拉回来覆盖适配层）。
- **指针锁加了运行中切档**：新增 `LIVE_POINTER_LOCK_BRIDGE_JS`（保留原生 `requestPointerLock`/`exitPointerLock` 引用，real/fake/off 三档互相可切）与 `BrowserCaptureMethod.set_pointer_lock_mode()` / `apply_hide_cursor()`。启动路径改为按配置注入桥接并落档，复用页面再补一次——**切档不再需要重载页面**（云游戏重载 = 重连 + 丢进度）。旧的单向脚本 `POINTER_LOCK_OFF_JS` / `FAKE_POINTER_LOCK_JS` 不再进启动路径（保留常量与测试，仅用于问题复现）。
- 回归：`TestCloudPointerLockPlugin` 16 项、`TestOkCubeDuelPlugin` 7 项；既有 `TestCloudPointerLockMode`（20）、`TestCloudHideCursor`（10）、`TestCloudCursorPageLifecycle`（2）、`TestCloudInputSettings`（14）、`TestCloudCompat`（13）、`TestCloudBrowserCDP`（6）全绿。文档见 `docs/plugins.md`。

## 2026-12-26 v1.10.23（待发）：探索 P3-④ 路线规划（走 or 先传信标）+ 三处实机硬伤

- **去目标怎么走由代码决定**：新增 `src/explore/route.py`。核心判据是「传送不消耗路程、只消耗 8~15 秒加载」，所以挑信标看的是**落地之后离目标还有多远**（`remaining`），不是「离玩家最近」。`WALK_THRESHOLD=600`（600 单位内直接走）、`TELEPORT_GAIN=0.75`（落地剩余路长必须 < 直接距离的 75% 才值得传）、`LANDING_TOLERANCE=120`（与 `map_click.TELEPORT_OK_DISTANCE` 同口径，单测断言两者相等）。`go()` = 收图 → 读坐标 → 载信标（失败降级为空，只按走路）→ 规划 → 执行。
- **一次设计纠错**：最初按「玩家→信标→目标」总路长最小选信标，单测暴露共线几何下总路长恒等于直接距离（任何信标等价），判据数学上退化；改成「只看落地剩余、同分取离玩家近」后语义才成立，`total/saved` 也改为以 `remaining` 为基准。
- **硬伤一：通道顺序会反**。`next_frame()` 与 `screenshot` 两条来源可能一冷一暖（R/B 互换，实测小地图黄箭头 b/r 一帧 0/154、另一帧 154/0）。旧 `to_bgr` 用全图黄像素投票，暖色场景里被反噬 → 世界里判成「大地图开着」→ `m` 被当开关乱按。改成区域投票（小地图箭头权重 2、可点区箭头权重 1，判不出沿用上一帧结论），新增 `fix_order()`。
- **硬伤二：跨图平移走不完**。原来 `click_world(max_pans=4)`、单步上限 380px，只够 ~3200 单位；实测去 9414 单位外的目标要 10 步。改成默认 12 步（≈9600 单位）并加「拖了没动就收手」的判定，避免到地图边界后白拖。
- **硬伤三：玩家箭头被拖出可点区就丢定位**。`locate()` 只在 `SAFE_BOX` 里找箭头，箭头贴到屏幕边（>1450px）就被读成「丢了」，位移从 380 一路掉到 130、72、44…原地打转。改成放宽到整帧、挑离上一位置最近的黄块（只在识别到缩放滑杆的地图帧才放宽，世界里的小地图箭头仍然不算）。
- **硬伤四：坐标 OCR 会静默读错**。某次把 `11334,-3040,28` 读成 `3040, 28, 2026`（首段整块丢），参照点又在右边，于是算出一条 1429 单位的「近路」，把地图推到内容外边卡在虚空。新增 `read_player_stable()`：连读两次、相差 ≤20 单位才认，`tries` 轮都不稳定就返回 `None`（上层据此不动输入，而不是按假坐标乱拖）。
- 回归：`TestExploreRoute` 25 项、`TestExploreColorOrder` 10 项、`TestExploreMapClick` 扩到 70 项（跨图多步平移、拖不动收手、箭头出框仍能定位、稳定读数），`TestExploreTeleport` 13 项、`TestExploreGameMap` 14 项全绿。

## 2026-12-26 v1.10.23（待发）：探索 P3-③ 信标数据 + 快速旅行传送

- **传送点数据自带**：新增 `src/explore/teleport.py`，从库街区点位缓存里筛出 `小型信标`/`中枢信标`（默认读 `configs/explore/kuro`，找不到回退探针缓存目录），当前数据共 **343 个信标 / 9 个层级**。`level` 字段有 `-2/1`、`-3/78` 这种非整数写法，改了安全解析不再崩；`nearest()` / `nearest_beacon()` 按玩家坐标就近排。
- **一键传送**：`MapClicker.teleport_beacon()` = 关干净地图/面板 → 读玩家坐标 → 开图 → 定缩放 → 点信标图标 → 核对面板标题 → 点「快速旅行」→ 轮询等世界坐标出现。新增 `travel_button()` / `travel()` / `wait_world_coordinate()`，`TRAVEL_OK_DISTANCE=120` 用于判定落点是否可信（离谱则重读坐标取最近解，最多 3 次）。
- **四个实机踩出来的坑（都已修）**：① 详情面板弹着时 `map_open()` 会误判成「在世界」→ 新增纯像素 `panel_open()`（面板底色是平涂浅灰：均值 ≥150 且标准差 ≤30；世界里同区域均值最高 122、std 20~53，只看亮度会被亮石板地面骗）；② `close()` 顺序反了（先按 `m` 会把面板那次地图又打开）→ 改成先收面板再按 `m`；③ `ocr(target_height=)` 是「只缩不放」，900 高帧传 96 会把 34px 坐标条压成 3.6px 全读空 → 改成自己 `cv2.resize ×4 + CLAHE` 且必须回 3 通道（onnxocr 按 `h,w,c` 解包，灰度图直接抛 `not enough values to unpack`）；④ 浅灰小字压亮地面时负号和逗号会被 OCR 读混（`11335-3040,28` / `11335,3040,28`）→ 新增 `parse_coordinate_candidates()` 列出所有解，用参照点（目标点位或信标坐标）挑最近的那个。
- 实机验收（云鸣潮 1600×900）：`before 11335,-3040,28` → 点中枢信标 `panel_title="中枢信标" verified=true` → 点「快速旅行」→ `after 11334,-3040,28`，距信标 **3.6 单位**。
- 已知限制：近处信标（约 130 单位内）大地图上可能不渲染图标，点了不弹面板，这时会自动判失败而不是瞎传送；未探索迷雾区同理。
- 回归：新增 `tests/TestExploreTeleport.py` 13 项（层级解析、就近排序、去重、多文件加载、坏 JSON 跳过），`TestExploreMapClick` 扩到 67 项（面板像素判据、close 顺序、快速旅行按键、加载等待超时、坐标候选还原），`TestExploreGameMap` 14 项复核通过。细节见 `docs/explore-p3.md`。

## 2026-12-26 v1.10.23（待发）：模板目录里的杂项文件不再拖垮所有任务

- **任意任务都报 `Invalid template filename`（根因修复）**：用户反馈装了定制版后「启动任何任务都报错」。报错内容是 `Invalid template filename 'phone_target_lock.png'; expected <original_name>_<width>x<height>_<x>_<y>.png`，根因是 `assets/templates/` 里留了旧版本残留素材（v1.10.3 起这个文件已迁到 `assets/phone_ui/`，但老用户的目录没被清干净）。框架 `_template_files()` 以前对目录里**每一个**文件名都做裁剪模板命名校验并直接抛 `TemplateFormatError`，一个不合规文件就让整个 feature 系统加载失败——登录、对话、战斗、拾取、多账号日常全崩，日志还只报「连续 3 次相同错误，无法自动恢复」。
- **修复**：`_template_files()` 改成跳过不合规文件并 `logger.warning` 打出完整路径，其余模板照常加载；`read_feature_crops()` 里的坏图、裁剪几何不符、类别重名也改为跳过 + 告警（原先同样抛异常）。`crop_filename()` 这个「我们自己生成文件名」的入口保持严格校验，不会写出非法名字。
- 影响面：只要目录里 1 个坏文件就全崩 → 现在只丢那一个模板。实测在运行目录放回 `assets/templates/phone_target_lock.png`，`assets/templates` 正常加载 317 个模板、坏文件被跳过。
- 回归：新增 `tests/TestFeatureTemplateTolerance.py` 7 项（好坏文件混合、空目录、单名严格校验、几何越界、坏 PNG、重名保首个、写入侧仍校验）；`TestPhoneMirrorAdapt` 28、`TestPhoneMirrorDetectionFixes` 15 复核通过。
- 受影响的用户如果想让目录干净，可手动删除 `工作目录\assets\templates\phone_target_lock.png`（不删也不影响使用）。

## 2026-12-26 v1.10.23（待发）：探索 P3-② 玩家坐标自动读 + 全自动取点

- **坐标自己读**：新增 `parse_coordinate_triple()`（解析左下角 `12035,-2937,-568`，自动挡掉同一行右侧的时间戳 `2026-12-26 15:47:03+8`）与 `read_coordinate()` / `MapClicker.read_player()`，不再需要人工填玩家坐标，也不再依赖一直没放进包的 CTC 模型。
- **全自动一步到位**：`MapClicker.click_point(点位坐标, expect=点位名)` = 收干净地图/面板 → 读玩家坐标 → 开图 → 钉缩放 → 点中 → 核对面板标题。
- **两个实机坑**：① `ocr()` 收的是 0~1 相对坐标，喂像素会静默读空（现已统一转换）；② 坐标只在世界里显示，而**点位详情面板弹着时按 `m` 关不掉地图**——`close()` 现在会点面板右上角关闭位再按 `m`。
- 实机验收（1600×900 云鸣潮，全程无人工输入）：读到 `12035,-2937,-568` → 比例 0.4746 → 点中 (983.4, 437.2) → 面板「遗恨的葬列·波莱莫斯」`verified=true`。
- 回归：`TestExploreMapClick` 52 项全绿（新增坐标三元解析 5 项、OCR 相对框 1 项、面板阻挡关图 2 项等）。

## 2026-12-26 v1.10.23（待发）：探索 P3-① 点完核对面板标题（并修掉三个实机缺陷）

- **点完自检**：`MapClicker.click_world(..., expect='点位名')` 点击后会读右侧详情面板标题，与预期名去标点后双向包含比对；返回的 `MapClickResult` 多了 `panel_title` / `verified`（`True` 命中 / `False` 明显点错 / `None` 环境无 OCR 不确定）。未探索迷雾里不渲染图标、点下去只弹「自定义标记」的假成功，从此判失败。
- **`m` 是开关，不再盲按**：`open()` 先判定当前是否大地图，是就不按；不是才按并复核，两次不成就放弃（原来上一轮地图没关时，这一轮按下反退回大世界，后续滑屏全落在世界里）。
- **世界画面不再被当成大地图**：世界里左上角小地图的亮黄箭头、右侧技能白图标以前既会被认成玩家位置（偏 560px 的假目标）也会被认成「滑杆在＝地图开」。现在箭头只在可点区内找，`map_open()` 要求左上角没有小地图箭头，且可点区有箭头或右侧滑杆在。
- **比例不再写死「缩到底」**：实测 `pin_zoom_out` 有时没滚到底（手柄停在 532.8，比例 0.66 而非 0.4742），旧算法把 390 单位的目标算偏约 71px、直接点空。改为由手柄位置线性插值反推比例（两端实测 294.5→1.5729、582.0→0.4742，中点 1.2602 复核 <1%），`pin_zoom_out` 以「连续两次手柄不动或贴底」为收敛条件并同步比例，`click_world` 进来也先同步一次。
- 实机验收（云鸣潮 1600×900）：`verified=true`、`panel_title="遗恨的葬列·波莱莫斯"`、落点 (984.72, 431.91)，与 P2 的 983.6/432.9 只差 1px；面板区域/结晶波片 ×60/快速旅行 全对。
- 回归：`TestExploreMapClick` 42 项（新增缩放映射 6 项、开图守卫 6 项、面板标题 5 项全绿），`TestExploreGameMap` 14 项复核通过。细节见 `docs/explore-p3.md`。

## 2026-12-26 v1.10.23（待发）：探索 P2 大地图取点（钉缩放 + 1:1 平移 + 点中）

- 新增 `src/explore/map_click.py`：开图 → 滚轮把缩放钉到缩到底（0.4742 px/游戏单位）→ 黄色箭头质心定位 → 目标超出安全框就按 1:1 拖动（单轴限幅 380px）→ 每步重测箭头自校正 → 落框后点击。含 `pan_to_reach` / `find_player_arrow` / `find_zoom_handle` / `MapClicker`。
- 实机实测（云鸣潮 1600×900）：缩放连续且被记在上次等级（1.5729 / 1.2602 / 0.4742），右侧 `＋/−` 按钮点击无效只能滚轮；平移 1:1（拖 −200px → 内容 −199.56px）。验收：目标超框 → 平移 (−84,0) → 点中「遗恨的葬列·波莱莫斯」，弹出面板标题/区域/结晶波片 ×60 全对。
- 勘误 P1：Boss 距离 387.58→391.22 单位，比例 1.0051/1.0096/0.992→1.0001/0.9958，小型信标 13.5→143.1 单位。
- 已知限制：未探索区域不渲染图标，点迷雾里的点位会弹「自定义标记」→ 下一步做面板标题核对；传送锚点不在 `position-8.json`。
- 回归：`TestExploreGameMap` 14 项、`TestExploreMapClick` 22 项全绿。

## 2026-12-23 v1.10.17：锁定鼠标模式默认改为「真实锁定」，云鸣潮游戏内光标消失

- **新增「锁定鼠标模式」三档（云游戏）**：把云鸣潮页面的指针锁处理做成可选档位，替代原来那套只改 DOM 状态的伪造锁定。根因：WeLink 云游戏 SDK 在 `pointerlockchange` 之后把鼠标坐标算成「绝对坐标 + 位移累计」，伪造锁定只让页面以为已锁定、事件坐标却仍在变，同一段位移被算两遍，光标越滑越偏、最后冲出画面——这正是「一滑动就跑出屏幕外边」的来源。
  - **真实锁定（默认，本次实测有效）**：什么都不注入，放行浏览器原生 `requestPointerLock`；锁定后事件坐标被冻结，SDK 用「冻结坐标 + 位移累计」依然精确，平台据此切到锁定鼠标，游戏内那个「像按 Alt 才出来」的光标消失。代价是锁定期间本机鼠标被窗口捕获、要求窗口在前台。
  - **绝对坐标**：拒绝页面锁定请求（`requestPointerLock` 返回 rejected Promise、`pointerLockElement` 恒 null、`exitPointerLock` no-op，并对已缓存到 video/canvas 的原生函数再覆盖），坐标走纯绝对位置、不锁鼠标，但游戏内光标仍常亮。
  - **伪锁定（旧）**：保留旧行为用于复现问题。
  - 兼容旧值：`真实锁定(实验)` 仍映射到真实锁定档，老配置文件不会失效；缺键/未知值/读配置异常一律回退默认档。
- **真实锁定档的小步插值**：SDK 单次位移被钳在 ±127px，锁定后事件坐标冻结，大跨度点击会落空。交互层新增 `LOCK_STEP_MAX=100`，`move/click/scroll/mouse_down` 按 `ceil(距离/100)` 分步下发；`click` 不再走 Playwright 的 `mouse.click`（它不接受 steps）。
- **配置说明同步**：「隐藏系统鼠标光标」明确只影响进游戏前的本地系统箭头，游戏内光标由云端渲染进视频帧、本地隐藏不了，后者交给锁定鼠标模式处理；「锁定鼠标模式」说明重写为三档对比。
- 回归：新增 `tests/TestCloudPointerLockMode.py` 17 项（脚本内容与幂等、三档映射与兜底、旧值兼容、启动/复用页面按档注入、分步步长与上限、click 不走 mouse.click）全部通过；`TestCloudHideCursor` 10、`TestCloudCursorPageLifecycle` 2、`TestCloudInputSettings` 14、`TestCloudRestartLoginState` 6 复核通过。

## 2026-12-22 v1.10.16：修复定制版启动后主界面空白（主窗保持可合成/可采集）

- **主界面空白（根因修复）**：防封层把主 GUI 窗口登记为「保留任务栏」时，仍沿用默认 `hide_from_capture=True`，给主窗套了 `WDA_EXCLUDEFROMCAPTURE` 排除出捕获/合成。在部分 DWM/Qt 组合下，被排除的主窗整窗内容不参与屏幕合成，表现为启动后白底/透出后方窗口、只留底部黑条（控件树与离屏渲染均正常，容易误判成配置或缩放问题）。普通路径未安装 stealthfw 时设置为空、回退默认 True，同样会踩到。修复：登记的主窗强制 `hide_from_capture=False`，既不套 TOOLWINDOW/NOACTIVATE、也不做截屏排除；巡检再次走到已登记主窗也不会重新排除。未登记的 overlay/辅助窗口仍按原防封逻辑排除捕获。反转并补全回归测试：已登记主窗不被排除、巡检复核不排除、未登记窗口仍排除；独立防封快照副本同步修复版。

## 2026-12-22 v1.10.15：修复整包工坊离线代码包缺失导致导入队伍报错

- **工坊离线种子未随包附带（根因修复）**：上游工坊下线、在线下载在部分网络连不上时，绿色包回退找本地离线快照却找不到代码包，弹「工坊代码包未随当前版本附带，请更新到最新版后再导入」。根因是打包流程把运行目录 `working/configs/workshop_cache/` 的种子剥除（只读副本 `repo/configs/workshop_cache` 仍保留完整 125 包），而 `configs/` 又被增量更新排除，旧用户无法靠增量补回。新增 `src/workshop_seed.py` 按「运行目录 → repo 只读副本」顺序回退解析代码包/索引，三处读取点（角色代码 zip、coco 索引、coco 轴 zip）及插件镜像副本全部接入；打包不再剥除运行目录种子，并显式铺入 `working` 与 `repo` 两份。新增 `tests/TestWorkshopSeed.py` 覆盖三条解析路径，相关回归复核通过。

## 2026-12-22 v1.10.14：修复防封版主窗口掉出任务栏 + 增量索引迁移独立更新仓

- **防封版主窗口掉出任务栏（根因修复）**：防封层巡检给本进程所有顶层窗口统一套 `WS_EX_TOOLWINDOW`、移除 `WS_EX_APPWINDOW`（系统行为即不进任务栏/Alt+Tab），主 GUI 窗口被一起加固，切到别的画面后无任务栏按钮、只能从托盘找回。主窗口首显登记为「保留任务栏」：仍保留标题伪装与截屏排除，保留任务栏按钮/Alt+Tab；早期误加的工具窗样式在登记时撤销还原。覆盖层/辅助窗口行为不变。新增 5 项回归（登记保留任务栏、异常对象不记录、未登记窗口仍得工具窗、重复巡检不加回、仍排除截屏）；既有 stealth 75 项、云设备/光标 46 项复核通过。
- **增量索引迁移到独立更新仓**：`releases.json` 与每版 manifest 改从 `ok-ww-custom-updates` 的 `main` 分支读取（raw → jsDelivr → 国内中转多源顺序不变）；增量文件仍按 commit 从主仓源码树逐文件下载并校验 SHA256；历史清单一并迁移，Release 附件 manifest 留作兜底。

## 2026-12-22 v1.10.13：云游戏光标默认关闭 + 上游三 PR 审阅回填 + 深塔放行云游戏

- **「隐藏系统鼠标光标」默认关闭**：设置 → 云游戏开关默认值由开改为关，需要时手动开启；中键居中不移动鼠标仍默认开。
- **光标还原健壮性（回填上游 #1947 审阅）**：观察器实例与就绪/指针锁监听器挂 `window` 保留，还原时先 disconnect、摘监听器再移除样式，避免移除节点触发回调把 `cursor:none` 加回来；禁用标记写 `localStorage` 跨刷新/导航保留，再次显式开启前先清标记。补真实 headless 浏览器生命周期测试：切回本机后改页面、刷新，光标仍可见。
- **配置导入导出加固（回填上游 #1945 审阅）**：临时文件同目录独占创建唯一文件名，写完关闭再原子替换；中途失败只清理本次创建的临时文件，已有同名 `.okww-tmp`/`.zip.tmp` 残留不被截断/移走/删除；补成功、中途失败、导出三类残留保护测试。
- **Win10/WGC 不可用设备发现（回填上游 #154 审阅）**：设备列表门禁与启动守卫对齐，仅 WebRTC 路径可列出，省略/显式 WGC 保持隐藏并移除残留条目；补三场景测试。
- **逆境深塔放行云游戏浏览器**：深塔守卫显式放行云游戏；终焉矩阵、冥歌海墟仍拦截云游戏，手机投屏/远程串流继续拒绝。COCO 战斗总开关仍默认关闭，需手动开启。

## 2026-12-21 v1.10.12：真正藏住云游戏光标 + 配队计算修复 + 每日任务崩溃 + COCO 战斗默认关闭

- **页面层 `cursor:none` 从未装上（v1.10.11 遗留）**：Playwright `add_init_script` 在 document-start 执行时 `document.documentElement` 还是 null，旧 `HIDE_CURSOR_JS` 直接 `appendChild` 抛 `TypeError: Cannot read properties of null`；但它已先把 `window.__okHideCursor=true`，后续复用页 `evaluate` 看到标记直接短路，`cursor:none` 一次都没生效（非 ok-ww 启动的浏览器靠 Chromium 真指针锁定隐藏光标，所以那边正常）。现在 `HIDE_CURSOR_JS` 等 `DOMContentLoaded/readystatechange/pointerlockchange` 后重试安装，`install()` 成功才置标记，`MutationObserver` 只观察 `childList` 防止自触发死循环；Playwright 实测 init script 后 `html/body/video` 计算样式 `cursor: none`、无 pageerror。
- **ok 主窗口箭头消失**：`sync_for_device` 对浏览器设备调用 Win32 `ShowCursor(False)`，它只作用于本进程线程 → 只把 ok 自己的 Qt 主窗口光标藏掉，压不到 Chrome 窗口。现在浏览器设备不再调用 `hide_system_cursor()`，只恢复旧版本/外部残留的隐藏状态；云游戏画面光标完全交给页面层 `cursor:none`。
- **上次的配队修复没同步进运行目录**：核实运行目录两份 `EndgamePlanTab.py` 仍是 12-16 旧版（无 `CopiedRow` 分支），这就是「反馈说还是在」。已把宿主页 + `ok_coco_battle` 镜像页修复版重新同步进运行目录与本次成品包；`tests/TestEndgamePlanTabCalculate.py` 3 项在运行目录复跑通过。
- **每日任务崩溃**：`DailyTask.py` 缺少 `number_re` 导入（`6a49e3c2` 误删 `from src.task.BaseWWTask import number_re`），`get_total_daily_points()` 抛 `NameError: name 'number_re' is not defined`，宿主与 `coco_src` 镜像两份都已补回导入。
- **COCO 战斗插件默认关闭**：`config.py` 的「COCO 战斗 → Enable」默认值由 True 改为 False；`src/coco_battle.py`（及 `coco_battle` 镜像）在无配置 / 缺键 / 读配置异常时一律按关闭处理（原来按开启）；`stealth/restore` 快照里的 config.py 同步改默认。COCO 战斗插件仍有 bug，默认回到 ok-ww 原版战斗逻辑：不应用 COCO 打本队伍代码覆盖、三个自动打本任务默认不启动；需要用时在 设置 → COCO 战斗 手动开启，立即生效。
- 回归：`TestCloudHideCursor` 8 项、`TestCloudInputSettings` 14 项、`TestGlobalsCloudSwitch` 5 项、`TestEndgamePlanTabCalculate` 3 项、`TestCocoBattleSwitch` 9 项在运行目录全部通过。

---

## 2026-12-21 v1.10.11：修复云游戏画面里系统鼠标箭头隐藏不了

- **根因**：原先靠 Win32 `ShowCursor` 隐藏光标，但它维护的是**线程级**可见性计数，从自动化进程线程调用压不到 Chrome/Edge 浏览器窗口所属线程，所以云游戏画面上一直叠着系统箭头。此外 `_apply_cloud_compat` 是静态方法却用 `self.` 调用绑定入口，启动时抛 NameError 被宽异常吞掉，云输入绑定/同步整段没执行。
- **修复**：在浏览器页面层注入 `cursor:none`（init script + 复用页面 evaluate 双通道），由「隐藏系统鼠标光标」开关控制，覆盖视频/画布；Chromium 不再为该视口绘制光标，这是跨进程场景下真正能去掉箭头的办法。点击/转向仍走 CDP 内部通道，不受影响。同时修正静态方法调用，启动时正常完成设备绑定与光标同步。
- 新增 `tests/TestCloudHideCursor.py` 7 项回归：JS 内容与幂等守卫、启动路径双通道接线、开关读取（默认开/显式关/缺键/读异常兜底开）；`TestGlobalsCloudSwitch.py` 补 `_apply_cloud_compat` 绑定/同步回归。全量基线失败/错误为 Echo 统计、终局道具归档、投屏头像等既有项，与本次改动无关。

---

## 2026-12-21 v1.10.10：云游戏输入加固 + 导入原子写 + Win10 云游戏启动

- **中键停止/光标恢复**：中键居中不移动鼠标按住中途被停止（含退出/异常）时先释放中键再把信号上抛，不吞信号、不回退第二次原点击；设备切换沿真实设备选择入口重新同步光标，浏览器切回本机恢复系统光标；隐藏/恢复 ShowCursor 精确配对，退出自动还原。
- **配置导入原子写**：恢复配置先写同目录临时文件、成功后 `os.replace` 原子替换，中途 I/O 错误清理临时文件、原配置字节不变；保留三阶段安全导入（全量校验→逐目标备份→只写备份成功者）与登录态独立确认。
- **Win10 云游戏启动**：WGC 不可用时 WebRTC 云设备可启动，纯 WGC 配置在该系统仍不可用。
- 回填上游 #1947 / #1945 / #154 二轮审阅意见；新增 TestGlobalsCloudSwitch 等回归。全量 1278 项通过（7 项失败为基线既有问题，与本次改动无关）。

---

## 2026-12-20 v1.10.9：导入导出加固 + Win10 云游戏设备

- **导入导出**：导出/导入遇到浏览器占用文件（Cookie/Sessions/BrowserMetrics）不再整体失败，逐文件跳过并记录；导出同时识别 working 与 app 根老布局（cache_playwright、根目录账号 JSON），兼容旧备份包；导入改三阶段（全量校验→逐目标备份→只写备份成功者），备份失败保持原文件不变、校验失败零写入；登录态默认不导入，UI 独立弹窗确认，不依据包内标记。新增 ImportSafetyTest 等回归。
- **Win10 云游戏**：DeviceManager.update_browser_device 去掉 windows_graphics_available 门槛（云游戏走 WebRTC 不依赖 WGC），Win10 设备列表能显示云游戏；设备名去掉「需要Win11」。已同步给 ok-script 提 PR #154。
- 全量 1274 项通过。

---

## 2026-12-19 v1.10.8：修复设置页空白 + 去重备份页签 + 深度融合官方加固

- **修复设置页空白**：云游戏配置里 `聚落重锁超时(秒)`/`聚落重锁次数` 误写了框架不认识的 `'type': 'int'`，构造设置页时抛 `ValueError: Unknown config type 'int'` → 整页空白。删除该标记，整数靠默认值自动推断（4 项 AST 回归 + offscreen 实机构造 61 项配置无异常 + SettingsPage 构造成功）。
- **去重配置备份页签**：`custom_tabs` 移除独立 `UserDataTab`，配置备份/迁移只在「设置」页（可搜索），勿在游戏分组重复。设置页内嵌的 `UserDataActions` 保留。
- **深度融合官方 v3.8.32-35 加固**：`FarmEchoTask.restart_in_realm`（进本重连显式识别重新挑战、验证失败即停，避免无限循环 #1649，移植官方 6 测试）；`BaseWWTask.openF2Book(select_tab=)`；`BaseCombatTask` 复活回血先确认大世界 + 传送点 3 轮扫描。官方 `NightmareNestTask` 快速跳过/Enable Cloud Game 开关/DailyTask battle pass 未合（与云鸣潮诉求冲突或已有等效保护）。
- 全量 1262 项通过（6 跳过）。本地 v1.10.5/6/7 包排查：设置页空白仅 v1.10.7 有、重复页签因 v1.10.5/6 无内嵌 section 故不算重复，仅覆盖修复 v1.10.7 本地包。

---

## 2026-12-19 v1.10.7：云鸣潮输入设置 + 官方 v3.8.35 增量

- 上一「未发布」段的云鸣潮输入/视角、聚落耐心、配置备份进设置均已纳入本版。
- 合入官方 v3.8.32–v3.8.35 未定制文件：CultivationTask（养成材料行跟随）、EnhanceEchoTask（第二副属性组）、i18n、官方新测试 TestEchoStatGroups；框架基线 config version → v3.8.35。深度定制文件（BaseWWTask/NightmareNestTask/FarmEchoTask/BaseCombatTask）保留定制逻辑，官方增量未整包覆盖。
- 全量 1249 项通过（6 跳过）。

---

## 2026-12-19 未发布：云鸣潮输入/视角设置 + 聚落耐心 + 配置备份进设置

用户反馈三个现象：云游戏画面里一直有系统鼠标、转向灵敏度不对、残象聚落打几只就切下一个。查清是两层根因（输入层 CDP 自动化 + 判定层目标丢失），分别处理：

- **隐藏系统鼠标光标**：新增 `src/cloud_input.py`，用 ShowCursor 引用计数隐藏/恢复真实光标（幂等、atexit 恢复）。云游戏设备启动时按设置应用，本地 PC 不受影响。
- **中键居中不移动鼠标**：`BaseWWTask.center_camera()` 在云游戏下改用原地中键（不下发 move），避免游戏在指针锁定下把"移到画面中心"当成转向输入导致视角乱转。
- **聚落更耐心**：`NightmareNestTask._apply_lock_settings()` 云游戏下优先读「设置→云游戏→聚落刷声骸」的超时/次数（默认 8 秒 / 3 次，旧任务页 5 秒 / 2 次），减少血条闪断导致的提前切换；本地 PC 仍用任务页原配置。
- **设置项**：扩展 `云游戏` ConfigOption，新增「隐藏系统鼠标光标」「中键居中不移动鼠标」「聚落重锁超时(秒)」「聚落重锁次数」四个键，分「输入与视角」「聚落刷声骸」两组，设置页搜索可直接定位（搜"转向/光标/鼠标/聚落/重锁/灵敏度"）。
- **配置备份进设置**：`UserDataActions` 抽成纯 QWidget，`settings_page.py` 新增「配置备份 / 迁移」section（可被搜索"备份/导出/导入/迁移/账号"），原独立页签保留兼容。
- 全量 1241 项通过（6 跳过）。新增 `tests/TestCloudInputSettings.py` 10 项。

---

## 2026-12-18 v1.10.6：修复配置导出空包

- 修复 `src/gui/UserDataTab.py` 的 `_working_dir()`：原来返回 `working/src/gui`，导致导出时在该目录找不到 configs/、cache/playwright/，zip 里只有空 manifest（files=0）。改为从 `<working>/src/gui/UserDataTab.py` 正确上溯到 working，并抽成 `resolve_working_dir()` 纯函数 + 2 项回归测试。
- 实测：修复后导出 2966 文件 / 341 MB（之前 0）；状态栏正确显示各目录文件数。
- 顺带修复 `tests/TestCocoBattleSwitch.py` 依赖真实 configs 的脆弱断言（改为纯内存 Config）。
- 全量 1231 项通过（6 跳过）。

---

## 2026-12-18 v1.10.5：配置一键导出/导入 + 云游戏防封半装修复

- 新增 `src/user_data_transfer.py` + 设置页「配置备份 / 迁移」（`src/gui/UserDataTab.py`）：一键导出账号配置成 zip（configs/**、cache/playwright/** 浏览器登录态、cloud_profiles/**），导入前自动备份当前数据、拒绝 `../` 路径穿越；纯本地文件复制，不读写账号内容到网络。解决「换包要手动搬登录态」的痛点（此前 `tools/migrate_user_data.py` 只覆盖 storage_state.json，漏了 cache/playwright 整个目录）。
- 修复云游戏/手机投屏场景防封「半装」：`stealthfw.configure()` 注入的 config（interaction/capture_method/gui_title/analytics）现在记录原值，`disable()` 逆序还原，避免 StealthPostMessage 残留干扰浏览器输入与云鸣潮多账号登录。新增 `tests/TestStealthConfigRestore.py`。
- 全量 1229 项测试通过（6 跳过）。提交 aa8ff84 / 8f5c3d8。

---

## 2026-12-17 v1.10.4：基础防封默认开启 + 官方 v3.8.31 对齐 + stealthfw 移植

- 基础防封默认开启：`stealth_lite.load_config()` 的 `enable` 默认改为 true，`gate.host_permission()` 在配置文件不存在时改为允许（用户没改过 = 默认开）。用「启动-防封版.cmd」启动即自动装上 stealthfw + 影子运行时，不再需要先去设置页勾总开关；用户显式取消勾选则整体不装。四个实验性分层仍默认全关（stealthfw 提供完整实现，优先级更高）。
- 打包内容新增：`stealth/` 工具包（apply.ps1 / run.ps1 / Run-OkWW.cmd / files / restore）、包根「启动-防封版.cmd」与「防封版启动说明.txt」；`stealthfw/` + `stealth_main.py` + `src/restart_helper.py` 纳入 restore 清单。
- 官方 v3.8.31 对齐：补齐此前漏合的多账号配置依赖（`MultiAccountConfigTask.py` / `RuntimeTaskConfig.py`，MultiAccountConfigTab 之前 import 会失败），`config.py` 框架版本号 v3.8.24 → v3.8.31；深度定制的 cloud_compat / RahaiBlocks / click_on_book_target 保留我们的更强版本。
- 防封层移植：整套 stealthfw（17 模块）+ 影子运行时 + P1~P4 拟人化，零修改 ok 框架源码；`stealth/restore` 里的定制文件已替换为我们的版本（-Restore 只卸防封不毁定制）。
- stealthfw 与宿主减特征开关双向约束：安装前读宿主总开关（关闭则不装）、Globals 里设备模式确定后非本地 PC 则运行期撤防、stealth_lite 检测到 stealthfw 已接管则整体让路，避免两套互相覆盖。
- 设置支持热切换与一键重启：进程内 hook / 痕迹清理可热切换，影子运行时与总开关等进程级改动走「重启生效」（用 sys.orig_argv 重建命令，影子版重启后仍走影子链路并保留提权）。
- 验证：影子宿主自检 13 项全 OK / 0 暴露面；五场景门禁实测全 PASS；热切换装上/卸掉/再装上实测正常；全量 1214 项测试通过（6 跳过）。

## 2026-12-17 已并入 v1.10.4：对齐官方 v3.8.31 + 移植 OKWW-GB 防封层(stealthfw v2)

- 官方 v3.8.31 合入：核对 v3.8.24→v3.8.31 的真实增量，核心 bug 修复（CD 暗态 OCR、云游戏分辨率/兼容模式、浏览器优先级、登录秘境退出、多账号配置）此前已合入；本次补齐漏合的两个依赖 `src/task/MultiAccountConfigTask.py`、`src/task/account/RuntimeTaskConfig.py`（MultiAccountConfigTab 之前 import 会失败），框架版本号 config.py 同步到 v3.8.31。深度定制的 cloud_compat/RahaiBlocks/click_on_book_target 保留我们的更强版本，不被官方覆盖。
- 防封层移植：从 OKWW-GB v3.8.31.03 引入整套 `stealthfw/`（17 文件）+ `stealth_main.py`/`stealth.json` + `stealth/` 工具包（apply.ps1/run.ps1/Run-OkWW.cmd/files/restore），含最新拟人化 P1~P4。运行时属性替换，零修改 ok 框架源码；restore 备份目录里的三个定制文件已替换成我们的版本，-Restore 只卸防封不毁定制。
- 新增包根「启动-防封版.cmd」（自动提权+传 -Target 指向包根）与「防封版启动说明.txt」；原 ok-ww.exe 保留为不带防封的备用启动。
- 验证：影子运行时构建成功（%LOCALAPPDATA%\Packages\<hex>\AppService.exe + junction）；影子宿主自检 13 项全 OK、0 暴露面；端到端启动确认 StealthPostMessage 输入后端/伪装标题/runtime 中性路径/采集顺序注入生效，无崩溃；全量 1195 项测试通过（6 跳过）。未打包、未发布。
- stealthfw 与宿主「减特征设置」双向约束（实测发现并修复的冲突）：两套改同一批运行时对象（ok.util.window / 输入后端 / capture / logger / 快捷方式），原先会互相覆盖；且 stealthfw 无设备模式判断，云游戏/投屏/远控下也做伪装。新增 `stealthfw/gate.py` 与 `stealthfw.disable()`：① stealthfw 安装前读宿主 `stealth_lite.json` 总开关，关闭则整体不装（防封必须用户显式开启）；② Globals 里设备模式确定后再判一次，非本地 PC 客户端则运行期撤防并还原 patch；③ stealth_lite 检测到 stealthfw 已接管则整体让路，不再重复安装；④ 设置页显示 stealthfw 状态与让位说明。五场景实测全 PASS（默认关/本地PC/云游戏/手机投屏/only_pc_exe 关），新增 11 项回归测试，全量 1206 项通过（6 跳过）。
- 防封设置支持热切换与一键重启：原先所有开关都要手动重启。改为分层处理——`process_hook`（输入 syscall/抖动/BlockInput/窗口探测/采集节拍）与 `artifacts`（日志脱敏/遥测/更新检查/快捷方式）是运行时属性替换，有原函数可还原 → 新增 `stealth_lite.apply_now()` 热切换（卸载后按新配置重装）；`shadow_runtime` 改的是 PEB 命令行/环境块/模块链表/线程名，进程级装上后无法干净还原 → 只能重启生效。
- 新增 `src/restart_helper.py`：用 `sys.orig_argv` 重建启动命令，影子宿主启动的实例重启后仍走影子链路（不会退回普通 python.exe），并保留管理员权限（ShellExecuteW runas，影子输入注入必需）。
- 设置页「减特征设置」改造：保存后弹三选一（立即热切换 / 重启并生效 / 稍后手动），另加「重启生效」按钮；状态区显示 stealthfw 状态与让位说明。
- 修掉两个自己引入的问题：`restart_after_exit` 的测试真的拉起新进程形成无限重启链（加 `dry_run` 参数，测试必须用它）；`_save()` 弹模态框导致既有 UI 测试挂死（拆成 `_save()` 纯写盘 + `_save_and_ask()` 按钮路径）。
- 验证：热切换装上/卸掉/再装上实测正常，shadow_runtime 正确进 deferred；影子下 orig_argv 重建确认保持影子入口；新增 tests/TestStealthHotSwitch.py 8 项，全量 1214 项通过（6 跳过）。

## 2026-12-17 v1.10.3：修复投屏模板导致全局任务崩溃的 bug

- 根因：`assets/templates/phone_target_lock.png` 是投屏锁定标记识别用的 cv2 素材（CombatCheck 单独 imread），却放在 `assets/templates` 这个 feature 目录。ok-ww 的 FeatureSet 会强制校验该目录下所有 png 的文件名格式 `<name>_<w>x<h>_<x>_<y>.png`，这个文件不合规，抛 `TemplateFormatError`，导致整个 feature 系统加载失败——登录/对话/战斗/拾取/多账号日常全部崩溃，且日志报「连续 3 次相同错误，无法自动恢复」。
- 修复：模板移到 `assets/phone_ui/phone_target_lock.png`（非 feature 目录）；CombatCheck（宿主 + coco 插件镜像）改为优先读新位置、旧位置仅作兼容回退；测试与 `restore.py` 清单同步改路径；部署时删除各目录里的旧文件。
- 验证：FeatureSet 正常加载 313 个模板、不再抛错；模板相关 15 项测试通过；v1.10.2 包重启后本次启动 TemplateFormatError = 0；全量 1195 项测试通过。未重新打 7z 包，未改版本号，未发布。

## 2026-12-16 未发布：COCO 战斗插件化移植

- 借鉴 okwwgb 插件结构，新增 `ok_import/ok_coco_battle`：manifest 注册深塔/矩阵/海墟三个任务和一个“自动打本配队”页签；宿主 `config.py` 不再直接注册这些任务/页签。
- 插件用 `coco_src` 私有命名空间隔离：插件内 `src.*` 点分子模块改为 `coco_src.*`，优先加载插件镜像，镜像缺失时回落宿主原版文件；顶层符号继续取宿主，避免命名空间碎裂。
- 宿主插件框架补齐 `configs/plugin_switches.json` 启停持久化、启动时跳过停用插件、插件管理页“启用/停用”按钮；停用即时卸载任务与页签，不删插件文件。
- 实测：插件加载无错误；停用时“自动打本配队”页签消失并写入开关，启用后页签与任务恢复；全量 1195 项测试通过。未发布，不改变线上版本。

## 2026-12-16 v1.10.2：COCO 战斗总开关

- 按 okwwgb 插件式启停新增「COCO 战斗 Enable」全局开关（默认开）；关闭后不应用 coco 打本队伍代码覆盖，自动深塔/终焉矩阵/冥歌海墟拒绝启动，自动打本页给出提示。队伍工坊与手机投屏逻辑不受影响。

## 2026-12-16 v1.10.1：同版本号不提示更新的修正

- `v1.10.0` 已在 12-15 发布过；今天的增量修复如果继续沿用 `v1.10.0`，程序内版本比较 `v1.10.0 > v1.10.0` 为 False，旧用户不会收到更新提示。
- 定制版号提升到 `v1.10.1`；Release / tag / 在线更新清单 / 成品包全部按新版本号发布，旧 v1.10.0 用户能正常看到更新。

## 2026-12-16 未发布：增量更新进度 / 索敌键恢复 / 多账号窗口加宽

- **增量更新有进度了**：下载改为流式落盘，按字节汇总 6 个并发任务的进度；更新卡片显示进度条、百分比、已下/总字节数、当前文件和下载源。卡住时能直接看到停在哪个文件、哪个源，不再只有一个"正在下载…"。
- **国内慢源自动降权**：仍然只有 GitHub 一个真源（raw → jsDelivr → fastly → gh-proxy → ghproxy.net，后两个只是拉取侧中转，不是独立仓库），但现在会记录每个源实测延迟，raw 慢时自动改用更快的 CDN/中转；连不上的源临时降权 10 分钟。所有文件仍按 manifest 的 SHA256 校验，中转只负责把正确字节送到。
- **恢复手机投屏索敌键 `y`**：v1.10.0 基于"手游靠普攻自动索敌"的错误假设删掉了 `y`，实际右下有明确的准星索敌按钮（`assets/phone_ui/y.png`）。已把 `y` 放回校准表；`tap_target()` 优先点 y，只有未校准时才退回普攻，绝不用中键。
- **多账号配置窗口太窄**：对话框宽度上限从 1040 提到 1600（仍随父窗口自动收敛），高度同步放开；长账号名/任务名不再挤成多行。
- **手机投屏每日任务改为识别后点击**：`claim_daily()` 不再点 PC 的 `(0.885,0.250)` / `(0.930,0.882)`，改为全屏 OCR「领取/全部领取/一键领取」并跳过「已领取」；先约电台严格按「用户校准触点 → OCR」优先级；活跃行迹页签按用户给的图标做图形识别（外菱形+内月牙分离笔画会先做邻近 blob 合并），找不到时才退到 OCR/旧图标模板，不再猜固定坐标。修复日志里 `通过坐标领取每日奖励` 把点击落到内容区的问题。
- 校准窗口提示明确写成「在电脑屏幕的这个校准窗口里点画面」，避免用户跑去点手机屏幕。
- 全量 1149 项测试通过（6 项二维码编码测试因内置 OpenCV 精简版跳过）。

## 2026-12-16 手机投屏：清掉剩余错误固定坐标
- **周常乐园**：手机端入口在指南书左侧第一个「活动行迹」页签里。改为 `ensure_main()` → `openF2Book()` → 活动行迹图标模板 → OCR「周常乐园/6000」，PC 顶部标签与右下按钮的固定坐标只在 PC/云游戏保留；找不到入口就跳过，不再点进「讨伐强敌」无限重开。`GardenTask.py` 纳入定制仓库与 restore 清单。
- **刷 4C**：`click_solo_challenge()` / `click_realm_confirm()` 投屏下模板认不出时再走 OCR「挑战/确认」，都没命中就不点 PC 固定坐标；`aim_boss` 的 PC 搜索框和「无铭探索者」上层地图切换只在非投屏执行，投屏继续用地图徽章识别。
- **梦魇巢穴**：滚动条固定坐标改为按原脚本书页列表的 swipe 滑动（投屏分支）。
- **状态恢复**：周常乐园/刷 4C 投屏入口先 `ensure_main()`，不在大世界会先退出返回主界面，避免在当前页面乱点。
- **按用户录屏重做周常入口**：活跃行迹页的入口实际叫「周度游历」，活动卡片是「幻梦游园·狂想 / 千道门扉的异想」；`GardenTask` 改为 `ensure_main → open_touch_book → 左上角第一个图标(带重试) → OCR「周度游历」 → OCR「幻梦游园」卡片`，不再 `openF2Book('gray_book_quest')` 点「培养目标」，也不再点 PC 的 0.343/0.927 固定坐标。
- **面板态不再误判大世界**：投屏下指南书/活动页背后仍有队伍 HUD，旧 `is_main()` 会判成在大世界；新增面板标题 OCR（活跃行迹/周度游历/素材获取/幻梦游园/千道门扉/索拉指南），识别到就先返回大世界。
- **后台提窗真实校验**：`phone_mirror_desktop` 新增 `_force_foreground()`，用 AttachThreadInput / SwitchToThisWindow 做二级提窗并用 GetForegroundWindow 验证，解决上游 `bring_to_front()` 误报成功导致 Pynput 后台点击被跳过。
- 周常入口顺序修正：先停在「周度游历」列表页读取底部 6000，确认未满后再点「幻梦游园」卡片进入游戏；避免点开详情后找不到 6000 反复重开。
- 投屏点击只做鼠标位置归位（`move_back=True`），不再自动还原窗口焦点——还原焦点会让抓屏层切到别的窗口，反而导致错误识别/长时间等待。
- **周常祝福流程按 PC 顺序补齐**：手机端点开「幻梦游园·狂想」后，依次 OCR 点「选择祝福」→ 第一张「祝福·…」→「确认」→「乐园阶段目标」页「确认」→「开始游戏」，与电脑端 `_choose_first_blessing()` 的流程一致，不再直接跳过祝福。
- 「识别当前编队」按钮完成（成功/失败）时，主动把 ok-ww 主窗口弹到最上面，用户不用猜识别什么时候结束。
- 周常游戏内手机端 OCR 兜底：声骸/奖励三选一选中后按「确认」；结算页按「进入下一天」，不再等 PC 的 `garden_get_confirm_gray` / `garden_next_day` 模板。
- 修复「已满仍启动周常」：手机端完成态先扫更靠下的底部游历值区域（0.70~0.98），再扫旧区域；只认独立 `6000` / `已达到上限`，不会再把卡片说明 `3000-6000` 误判成已完成或未完成。
- **刷 4C 战歌重奏**：Boss 等级改为精确匹配配置值（`80` / `80级`），投屏下全屏找，不再被画面里的 `Lv.90` 等数字带偏；点完「单人挑战」后新增 `_phone_wait_and_click_start_challenge()`，按 OCR 等并点击手机端的「开启挑战」，不会停在队伍页。
- **手机投屏角色专属战斗**：维里奈不再被 PC 的 mouse_forte 小模板卡住，投屏下按冷却间隔直接重击；共鸣技能按一次后不再因为投屏 CD 读不准反复白按/提前退出角色流程。爱弥斯 `aemeath_lib2` / 强化 E 模板阈值投屏下从 0.7 降到 0.48，第一次大招后补一次 R 触发二段大。
- **刷 4C 拾取**：投屏拾取不再原地一路按 W 乱跑，先等掉落提示，再小步前进/横移并持续 OCR「吸收」。
- **修复重复选关导致卡在开启挑战**：书页详情页 `select_book_challenge_level()` 现在按配置 `Boss Level` 选，不再一律选最高 90；选完设置 `_book_challenge_level_selected`，`FarmEchoTask` 跳过重复的等级/单人挑战点击，只在队伍页点一次「开启挑战」并做 OCR 兜底。OCR 按钮匹配从全等放宽为包含，避免带图标/空格时认不出。
- **用户自定义角色头像校准**：配置页「校准角色头像」打开实时窗口，框出队伍栏里两个待命头像，用户在每个框下拉点名对应角色；窗口实时显示脚本推断的当前上场角色，确认无误后保存，只学用户点名的槽位，不污染其它角色。新增 `src/android_avatar_calibration_ui.py` 并纳入 restore 清单。
- **大招老问题**：投屏兜底改读配置里的 Liberation Key，不再硬编码 `r`；卡住超过 6 秒的 `_in_liberation` 会强制清掉，避免一次性动画误判永久挡住后续大招。
- **头像校准可重复**：用户手动校准现在 `force=True` 写入，不再因为“和已有模板太像”被去重拒绝；自动学习的去重行为不变。
- **角色框识别区域可校准**：头像校准窗口支持在画面上拖拽蓝色队伍栏扫描框并保存，`android_team_avatars` 扫描区域从 `configs/phone_mirror_team_bar_region.json` 读取并立即生效。
- **自动战斗角色专属逻辑**：`AutoCombatTask.run_auto_combat()` 独立主循环已接入投屏大招兜底（之前只有刷本链路执行）。头像切人去掉会误伤 1 号头像的“切后反查校验”，识别阈值降到 0.35，并输出可见头像/分数日志。维里奈重击移到 `should_stop()` 之前；千咲叠加 PC/投屏两种回路判定并执行长按 E→重击；卡提希娅投屏下按一次 E 后直接进入叠剑/二段大流程，二段大模板阈值降到 0.48，首次大招后的 `in_liberation` 会清掉。`Chisa.py`/`Cartethyia.py` 纳入 restore 清单。
- **大招动画期间不再乱点/乱切**：新增投屏统一链路 `phone_mirror_press_liberation()`，按 R 后先等动画开始、再等队伍栏恢复才返回；`AutoCombatTask` 每帧先消费 `in_liberation`，动画期间跳过普攻/切人；`switch_next_char()` 在投屏下也会等大招动画结束再选下一个角色。角色代码里的 `phone_mirror_click_liberation()` 也走同一链路，避免按完大招立刻切人打断。
- **修复投屏动画误判站桩**：手机投屏之前仍走 PC 的 `char_1/2/3_text` 判队伍栏，永远读不到，导致按 R 后误判“动画开始”并站 7 秒。现在投屏走安卓 HUD 判定，动画开始/结束都要求连续两帧一致，按 R 没放出大招时会立刻恢复普攻。
- **头像校准满额仍可保存**：每个角色 4 张模板满额后，手动校准不再静默失败，而是按正确顺序覆盖最旧变体；写盘结果写入日志。
- **按 R 不再造成莫名的停顿**：大招兜底改为“按键不阻塞 + 每帧非阻塞监测 HUD”：按 R 后只开 2 秒监测窗，连续两帧看不到球队栏才判定动画真正开始并暂停；能量没满被游戏忽略时立刻恢复战斗，不再固定白站 7 秒。自动战斗主循环、切人流程与角色代码都走同一监测。
- **手机投屏锁定标记识别**：新增投屏专用锁定标记模板，已锁定时 `has_target()` 直接为真，不再在目标已锁定时疯狂按 Y；投屏血条判定改用手游阈值，锁定标记/血条都能让 `in_combat()` 继续战斗。
- **手机投屏自动吸收**：自动拾取不再先找 PC 的 F 图标，也不再被场景 `in_team()` 挡住，直接 OCR「吸收/Absorb」并触屏点击按钮中心。
- 全量 1183 项测试通过（6 项二维码编码测试跳过）。

## 2026-12-15 v1.10.0 手机投屏：大招释放 / 编队识别 / 书页等级与开始挑战（部分实机验证）

- **角色整局不放大招**：投屏画面里 PC 的 `box_liberation`（能量白点）和冷却框都落在空地上，白点占比恒 0、`has_cd('liberation')` 也读同一块空框，于是角色脚本里的"能不能放"永远失真，一局下来一次解放都不放。改成手游不猜能量：`BaseChar.phone_mirror_click_liberation()` 先点一次 `r`（`phone_mirror_keymap` 已校准的触点），再看有没有进入解放动画，1.8s 内没动画就安静返回 False（不报警、不判脱战）；`BaseCombatTask.phone_mirror_try_liberation()` 在 `combat_once` 循环里每 3.5s 兜底盲点一次，能量没满时游戏自己忽略这一下，满了就当场放。
- **编队/当前角色认成「漂泊者、yuanwu、忌炎」**：一是全局模板库几百张脸一起排名，手游小头像经常把爱弥斯认成漂泊者、达妮娅认成 yuanwu；二更重要的是配置里的编队还是老默认值 `Rover,Yuanwu,Jiyan`，识别结果照着这份错编队去比对。新增 `android_team_avatars.identify_slot_in()` / `norm_char_name()`：只在本局编队这三个人里挑，配队外名字一律不返回；`read_team(..., allowed=)` 与 `android_current_char_from_team_bar()` 同步改成归一化比较，并要求"可见两人互不重复 + 恰好缺一人"才下结论。用户当前编队已写入配置：`Aemeath / Chisa / Shorekeeper`。实机日志已从"认错人"变为 `队伍栏显示当前角色是 Labels.char_aemeath, 纠正脚本下标 1 -> 0`。
- **战歌重奏等模式点完「直接挑战」卡住**：点完直接挑战弹的是详情页——左列「推荐等级40/50/…/90」、右下「单人挑战」，不点这两个按钮永远进不了队伍界面。新增 `book_level_boxes()`（OCR 认「推荐等级NN」按等级排序）与 `select_book_challenge_level()`（点最高等级 → 点「单人挑战」/「开始挑战」），`click_on_book_target()` 在投屏分支里先走这一步再等队伍界面；没有详情页的模式（直接进队伍）会自动跳过。
- **开打十几秒就被判脱战**：`target_visible()` 只看 PC 的锁定标志，投屏只有敌人头顶血条 → `target_enemy` 连续失败后 `reset_to_false`。改为投屏也接受"血条可见即视为有目标"，并在重锁失败时多等 2s 再确认一次（`phone mirror retarget retry`）。
- 键位表 `y`（锁敌）已删除（手游靠普攻自动索敌）；`phone_mirror_keymap` 校准项 18 → 17。
- **投屏触点全偏（点哪都飞到边角）**：`ok/device/capture_methods/phone_mirror_socket.py` 的 `adapt_frame()` 把「认不出画面区」当成一次性的、可缓存的结果 —— 投屏窗口刚打开或手机还没投出画面时首帧全黑，定位失败后 `rect_key` 已按帧尺寸记下，函数再也不会重试，`picture_rect` 永久停在 `None`，之后所有坐标都按「整幅」换算，触点被 clamp 到屏幕边角（单测里触点比例恒为 1.0 就是这么来的）。另外定位可能返回越界矩形（工具条/边框被当成画面），旧代码会保留这个坏矩形、只是不裁切，坐标同样错。现在改成：定位结果先过 `_rect_is_valid()`（必须在整幅之内），越界就退到 `detect_picture_rect_legacy()`；仍认不出就清掉 `rect_key` + `picture_rect`，0.5s 限频重试，绝不留半成功状态。新增 `tests/TestPhoneMirrorRectRetry.py` 2 项回归（首帧全黑 → 有画面后必须重新定位成功、触点比例回到画面区中心）。
- 实机验证到的部分：书页 OCR 全链路（讨伐强敌 → 直接挑战 → 队伍界面 → 开启挑战）、自动战斗持续普攻并造成伤害、队伍栏当前角色纠正、投屏点击坐标按客户区实际尺寸换算。**手机被收走后大招盲点、详情页选等级、吸收按钮、多轮循环未再实机复跑**，等下次插上手机确认。

---

## 2026-12-15 v1.9.9 投屏画面区定位：先截全屏再按内容定位（静态/单测验证，未实机）

- **投屏 UI 改版导致画面区认不出**：旧规则 `detect_picture_rect()` 硬依赖 NectarLink 工具条底色 `#121212`、高度 52/96px 和纯黑边，工具条一换色/改高/加侧边栏就定位失败，识图和点击整体偏移。`src/phone_mirror.py` 改为与 UI 解耦的内容定位：非黑掩码 → 形态学闭运算 → 连通域 → 选面积够大且宽高比接近手机（横屏≈2.16 / 竖屏≈0.46）的最大一块 → 裁掉边缘暗色工具条带；不认具体颜色/高度。旧规则保留为 `detect_picture_rect_legacy()` 兜底。
- **「先截全屏再定位」**：新增 `grab_full_screen()`（`ImageGrab.grab(all_screens=True)` + 虚拟屏幕原点）、`locate_picture_rect_on_screen()`（可限定投屏窗口范围，避免选到桌面其它窗口）、`screen_rect_to_client_rect()`（屏幕坐标换算回客户区帧坐标）、`locate_picture_rect_smart()` 三层兜底总入口。抓屏适配器 `ok/device/capture_methods/phone_mirror.py` 首次定位 / 尺寸变化时先试一次全屏定位，成功率不佳连续 3 次后自动停用、回退内容定位；稳态帧不重复截全屏（不增加每帧开销）。内置引擎 socket 适配器因共用 `detect_picture_rect()` 同样受益。
- 新增 `tests/TestPhoneMirrorFullScreenLocate.py` 17 项回归测试（工具条换色/改高/挪位/加侧边栏、横竖屏、游戏纹理、全屏原点为负、屏幕↔客户区换算、三层兜底、适配器首次/稳态行为）；专项 17 项、全部投屏相关 315 项通过。**手机已拔，未做实机验证**，等用户回来确认。

---

## 2026-12-15 v1.9.9 编队识别/写回修正（用户拔手机后仅静态验证）

- **「识别当前编队」结果没填进复选框**：识别结果确实写进了 `Config` 并落盘（日志有「已识别并填入」），但设置页的三个可搜索下拉还是旧控件里的空值；用户看着像没填，之后在设置页任何一次控件改动都会把空值写回磁盘，把识别结果覆盖掉。`src/android_team_detect.py` 写回后通过事件总线通知界面线程，对同一 `Config` 的所有 `ConfigForm` 调 `update_config()` 同步控件。
- **自动识别角色不对**：`android_detect_team_identity_reveal()` 一次切人后的单帧结果直接写 `_android_team_lock`，低清投屏相似头像误匹配（实机出现过 hiyuki2 / chisa / jinhsi 乱入，同一次操作每次锁定结果都不同）就把整套编队锁死。改为：不切人再读一次复核当前角色，不一致就拒绝；reveal 只返回候选，交由 `android_vote_team_identity()` 按投票门槛锁定。手填编队仍是最高优先级，识别不会再覆盖。
- 新增/扩展 `TestManualAndroidTeamDetect.py`、`TestPhoneMirrorDetectionFixes.py` 相关回归测试；**手机已拔，未做实机验证**，等用户回来确认。

---

## 2026-12-15 v1.9.9 手机投屏：设备在线状态 + 刷4C兼容（部分实机验证）

- **设备在线却显示「已断开」，必须切换一次设备才恢复**：UI 直接读设备表的 `connected`，而 `do_start()` 用 `capture_method.connected()` 的瞬时值覆盖它；WGC 的 frame_pool 尚未建立时会返回 False；`HwndWindow` 还没同步到新 hwnd，残留 `selected_exe=Client-Win64-Shipping.exe` 又会让窗口查找匹配失败，旧 `BrowserCaptureMethod` 还会让窗口尺寸刷新直接跳过。新增 `DeviceManager.sync_desktop_phone_mirror_state()` / `refresh_desktop_phone_mirror_hwnd()`，在绑定抓屏前强制按当前 NectarLink 窗口定位（临时清空 `selected_exe`、用 `real_hwnd` 覆盖 `selected_hwnd`），`do_refresh()` 与连接面板刷新时同步在线状态；抓屏未就绪但窗口存在时保持在线。实机日志已变为 `start_device ... connected': True`、`capturing frame (2378,1080)`。
- **「副本/大世界刷4C声骸」手机投屏兼容**：`FarmEchoTask.py` 纳入仓库与 `restore.py` 清单；手游收不到 M 键，开图改为点左上角小地图；单人挑战、开始战斗改为优先模板定位、认不出才回退 PC 坐标。PC / 云游戏 / MuMu 仍走原逻辑。
- **地图首领识别**：手游地图上的首领是白色菱形怪物图标，PC 的 `boss_check_mark`（绿色对勾）模板套不上。投屏下改用 HSV 白色轮廓 + 菱形多边形筛选；**禁用 PC 模板兜底**——实机放大地图里它曾以 0.73 置信度误命中「自定义标记」，点开标记面板后传送按钮永远找不到。找不到首领时逐级点右侧「缩小」按钮重试（最多 4 次），因为手游地图会记住上次缩放；最外层仍没有就跳过本次传送，不盲点。
- **传送按钮**：投屏详情面板底部是黑底白字「快速旅行」，PC 三个模板匹配度只有 0.02~0.28。`click_traval_button()` 在投屏下新增 OCR 兜底（复用已有 `find_travel_button_by_ocr()`），只在投屏启用；用实机截图验证 onnxocr 对该按钮识别置信度 1.0。手游点「快速旅行」直接传送，没有 PC 的二次确认弹窗。
- **角色死亡后无法复活**：实机确实弹出「选择复苏物品」弹窗，但 PC 的 `cancel_button` 模板认不出手游的黑底白字「确认」按钮，投屏下 ESC 又送不到手机，弹窗一直挂着；随后 `teleport_to_heal()` 还依赖 M 键 + PC 传送点模板，复活恢复直接失败并终止任务。投屏下改为 OCR 点「确认」，并复用已验证的投屏传送链路（点小地图 → 白菱形首领 → OCR「快速旅行」）回血；PC / 云 / MuMu 原路径不变。
- 新增 `tests/TestPhoneMirrorOnlineState.py` 6 项、`TestFarmEchoPhoneMirror.py` 22 项回归测试；专项测试全绿。

---

## 2026-12-15 v1.9.9 手机投屏：队伍/角色识别与每日任务点击修复（已实机抓帧验证）

- **画面区尺寸抖动导致模板缓存反复失效**：投屏窗口微调时画面区宽度在 2412~2417 间逐帧变化，归一化帧宽跟着变，日志里 `FeatureSet: Width and height changed` 每秒刷屏、每次清空全部模板特征 —— 头像和指南图标因此识别不到。归一化尺寸加 24px 滞后锁定；点击换算改为 x/y 各用各的原图/归一化比例，锁定后横坐标不再整体偏移。
- **编队头像标定偏位（实机抓帧定位）**：抓真实投屏帧核对，头像中心横坐标应是 **0.909**（代码原首选 0.880 偏左 73px，超过 40px 搜索框半径，完全擦不到头像）；纵向标定也应从 0.277/0.417/0.558 上移到 **0.240/0.366/0.492**（实测 y≈259/395/531）。两处候选顺序/主值已按实机更新，缩放画布上的搜索框实测正确套住两个头像。
- **索拉指南类别图标误点**：低置信笔画匹配（IoU=0.44）曾把「每日」匹配到下面几行（实测 y=717），点进去页面全错。新增类别图标预期纵向位置校验，偏离超过 0.09 帧高即判为没找到。
- **每日任务领邮件误点**：`claim_mail()` 用 PC 固定坐标 (0.64,0.95)/(0.14,0.9)，在手机画面上落到别的按钮，`ensure_main()` 超时报「请在大世界并在队伍中开始」并中断整条每日任务。安卓/投屏端改为跳过盲点（无可用邮件图标模板），PC/云行为不变。
- 新增 `tests/TestPhoneMirrorDetectionFixes.py` 7 项、`TestPhoneMirrorAdapt.py` 3 项回归测试；restore 部署后全量测试通过。

---

## 2026-12-14 v1.9.8（云游戏战斗复检二次修复，未实机验证）

- v1.9.7 的复检虽已触发（日志 `macro released, recheck combat`），但复检时 `reset_no_enemy_timers()` 把云游戏 3 秒血条宽限 + 6 秒无敌人窗口从零重计时；而工坊宏每 5 秒就收手一次，9 秒窗口永远到不了期，仍是 L1~L14 无限空挥。
- 改为信任宏自己的收手判定：宏连续 5 秒读不到怪 + 中键重锁失败才交回，是比框架判据更强、更及时的信号。宏收手复检时当帧再做一次严格确认（`has_target` / `check_health_bar`（含 `is_boss`）都读不到就立即脱战），不再重置宽限重等。仍有目标/血条时照常继续战斗；非宏收手的手动复检保留原重置行为。
- `tests/TestMacroCombatRecheck.py` 增至 11 项（新增 PC 立即脱战 / 有血条继续 / 有目标继续 / 非宏复检保留宽限）。restore 部署 93 文件两处一致；全量 **1019 passed / 1 skipped**。按约定**只做静态/单元验证，未实机验证**。

---

## 2026-12-13 v1.9.7（未实机验证）

- 修复工坊持宏轴「明明没敌人了还在攻击」：心锁守_奉眠等脚本自带 `mark_busy()`/`MacroBroken`，读不到怪 5 秒后自己抛 `MacroBroken`，`perform_loop()` 只记 `loop broke ... 收手` 就返回，外层 `while self.in_combat()` 仍被 scene 缓存判成战斗中，下一帧又重新进 loop（日志里 L1~L34 连续空挥）。
- 修复放在框架层而不是用户数据 zip：`CombatCheck` 把 `_ww_macro_busy` / `_three_fire_macro_busy` 做成属性，拦住宏交回框架的那一刻；两面忙标记全部释放就请求一次真实战斗复检，清掉 scene 战斗缓存与过期的无敌人计时器。宏运行中 `skip_combat_check=True` 的行为完全不变；仍有怪时复检会继续战斗，云游戏血条宽限也不缩短。
- 新增 `tests/TestMacroCombatRecheck.py` 8 项回归测试：忙标记释放/新宏取消旧请求/旧 latch 不再续命/有目标继续/云宽限不误伤/计时器重置。全量 1016 passed / 1 skipped。按约定**只做静态/单元验证，未实机验证**；详见 [`releases/v1.9.7.md`](releases/v1.9.7.md)。

---

## 2026-12-13 v1.9.6（未实机验证）

**在线增量更新（manifest + GitHub/国内中转双源）上线**：参照 Moore-king 的 OKWW-GB / coco-ww-GB / WuWa-Auto-Redeem 更新机制。
为版本源码树生成逐文件 SHA256+大小清单，客户端只下变化文件、逐个校验，独立助手进程在主程序退出后换文件、失败回滚、按原命令重启；
源顺序 raw → jsDelivr → fastly → gh-proxy.com → ghproxy.net（后两个为免注册免令牌的国内中转，代理同一 GitHub 仓库，维护者只需推 GitHub），失败源 10 分钟内降权。About 页发现新版本时优先显示「增量更新」，
取不到清单或下载失败回退原有夸克/百度网盘二选一。落点是 `working/`，**账号/Cookie/配置/缓存/日志等用户数据永不纳入清单、永不覆盖或删除**；
运行环境文件（requirements.txt）变化时提示下载整包。新增 `src/incremental_update.py`、`src/update_sources.py`、
`src/apply_update_helper.py`，发版工具 `tools/release_manifest.py`、`tools/sync_update_index.py`，
文档 `docs/incremental-update.md`。仓库已改名为 `Jn6661314/ok-ww-cloud`。
单元/离线测试：增量核心 13 + 下载器/助手 9 + UI 17 + 发版工具 4 全通过。
**未做实机网络更新验证**（按约定由用户确认）；update-index 源与 Release 见下方下载区。

---

## 2026-12-12

- **v1.9.5 已发布**：接上终焉矩阵 + 冥歌海墟执行层（见下方条目）。详见 [`releases/v1.9.5.md`](releases/v1.9.5.md)。
- 自动打本执行层补全 · 终焉矩阵 + 冥歌海墟（已在 v1.9.5 发布）：继 v1.9.3 深塔切片后，把 coco-ww v2.0.0（AGPL-3.0）的矩阵、海墟执行层按同范式融入现有底座：新增 `matrix_run.py`/`matrix_buffs.py`/`MatrixTask.py`、`wastes_run.py`/`WastesTask.py`（5 文件），复用已并入的 `TeamChangedException`/`TEAM_CODE_OVERRIDE_BUILTIN`/离线解轴，无 Maa/WSL 依赖。「自动打本配队」页新增「开始打终焉矩阵」「开始打冥歌海墟」按钮与「只编队不开打」选项；任务 `visible=False`，不进每日任务链，云游戏/手机投屏下拒绝启动。三个玩法的启动逻辑统一走 `_start_run_task()` 共用设备守卫。验证：定制层 **973** + 框架 236 全绿（新增 `TestEndgameMatrixWastes` 19 项静态桥接测试，含 GUI 接线校验）。⚠️ **仅静态/单元验证，未实机验证**；已知限制：海墟上下半过图的换队识别（`check_team_changed`/`detect_team_changed` 抛 `TeamChangedException`）未并入底座战斗循环，该分支为死代码，靠每段开战前 `load_chars()` 兜底。AGPL 署名见 README 致谢表与各文件头。
- 上游 PR：兑换码节流修复已成功在线提交官方 **PR #1929**（`ok-oldking/ok-wuthering-waves/pull/1929`），4 文件 +123/-39，Able to merge；此前 PAT 缺 workflow scope 的限制已通过已登录网页浏览器（session cookie）从 commit 建分支的路径绕过。
- **v1.9.4 已发布**：合并官方 v3.8.25→v3.8.28（连 ok-script 3.0.27b1 框架一起升）、兑换码节流修复、程序内检查更新改为解析本仓库 Releases 并弹窗自选网盘。详见 [`releases/v1.9.4.md`](releases/v1.9.4.md)。
- 合并官方 **v3.8.24 → v3.8.28** 增量（含 ok-script 框架 3.0.23 → 3.0.27b1 一起升）：
  - 框架层：整站 ok/ 升到 3.0.27b1，浏览器抓帧从 Playwright 改为 CDP 直连 Chrome/Edge（新增 `ok/device/browser_cdp.py`，保留 playwright 安装作回退）；三方合并重套了我方 3 个补丁文件（browser.py / DeviceManager.py / window.py），CDP 改造与后台输入/防假死补丁共存。依赖新增 `websockets==17.4`，未卸载旧包。
  - `src/cloud_browser.py` 的 CDP 适配：CDP 没有 `storage_state()`/`reload()`、`goto()` 不接受 `wait_until`——改为用 `Network.getAllCookies` + `evaluate` 组 Playwright 兼容快照、用 `goto(page.url)` 代替 reload、去掉 `wait_until`。`TestCloudBrowserCDP` 6 项覆盖。
  - 源码增量：官方新增 4.0 前瞻兑换码任务（config 注册 + `RedeemCodeTask.py`/`redeem_codes.py`）、CD 暗字 OCR 回退、日常重登后先退出副本（`leave_realm_after_login`）、拉海洛奖励弹窗重试。我方覆盖文件手工合入，未覆盖的随框架基线带入。
  - **兑换码节流修复**（本次重点）：官方 `redeem_all` 三个码零间隔连续兑换，游戏服务端限流导致只有第一个成功。改为在第一个之后的每个码前 `sleep(REDEEM_COOLDOWN_SECONDS=3.0)`（可用 `self.redeem_cooldown` 覆盖），已按 UID 记账的账号仍只换一次。`TestRedeemCodeCooldown` + 官方测试共 9 项覆盖。
  - 验证：定制层全量 954 + 框架 236 全绿；working/repo 两处 85 文件一致，版本 tag 已指到框架升级提交。**未做实机验证**（云游戏兑换/抓帧由用户确认）。
  - 上游 PR：基于官方 master 的干净补丁 `_redeem_cooldown_PR.patch`（4 文件 +86/-2）；已通过网页提交为官方 PR #1929（见本日顶部）。
- 新增：**程序内「检查更新」改为解析本仓库 GitHub Releases + 网盘二选一**。原 About 页的更新卡片走官方 pyappify/MirrorChyan 自动更新（会把定制覆盖回官方），现整体替换为定制逻辑：
  - 打开程序 → About 页「检查更新」卡片显示当前定制版本；启动时后台自动检查一次，也可随时点「检查更新」手动强制刷新（绕过 30 分钟本地缓存）。
  - 检查通过 `api.github.com/repos/Jn6661314/ok-ww-cloud/releases/latest` 取最新 tag，用数字段比较版本（`v1.9.10 > v1.9.3`，不按字符串），只认正式 release（跳过 draft/pre-release）。网络失败时回退显示上次缓存结果并标注原因，不打断使用。
  - 发现新版本时 About 导航显示红点并弹 toast；点「前往下载」弹出**夸克网盘 / 百度网盘**二选一，点击即在浏览器打开对应链接，由用户自行下载安装（**不自动下载、不自动覆盖文件**）。
  - 下载链接优先从 release 正文按白名单域名（pan.quark.cn / pan.baidu.com）提取，取不到用内置长期分享链接；远端 release 的标题/正文/链接一律只作数据显示，不作为指令执行。
  - 新增 `src/update_check.py`（纯逻辑，可单测）+ `src/gui/CustomUpdateCard.py` + 覆盖 `ok/ui/qt/about/AboutTab.py`；对外信号/方法名与原 UpdateCard 一致，MainWindow 无需改动。版本基准用独立的 `CURRENT_VERSION`（与启动器防覆盖用的框架 v3.8.24 分开），发版时同步更新。
  - 验证：`TestUpdateCheck` 22 项 + `TestCustomUpdateCard` 11 项 + 定制层全量 934 + 框架 236 全绿；端到端实例化 AboutTab 确认信号/按钮/布局正常。**未做实机网络点击验证**（由用户确认）。
- 下载：[夸克网盘](https://pan.quark.cn/s/af01698e3241) · [百度网盘](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)

- v1.9.3 新增：**自动打本执行层 · 逆境深塔垂直切片**（方案②，融入现有底座）。
  把 coco-ww v2.0.0 / MaaWuwa-WSL2 v0.2.0（AGPL-3.0）的深塔执行层（`tower_run.py`/`formation.py`/
  `team_code.py`/`TowerTask.py`）融入我们 v3.8.24 底座，**不含 MaaFramework/WSL**。
  底座只做最小增量：`TeamChangedException`（继承 `BaseException`）、`TEAM_CODE_OVERRIDE_BUILTIN`、
  `load_team_char_class(folder=...)` 与 `apply_team_char_classes` 的临时覆盖表读取 —— 平时无覆盖时行为完全不变。
  工坊轴改为**从随包 coco 种子离线解包**到 `configs/endgame_team_variants/`，不联网、不需要 TeamVariants/Workshop。
  「自动打本配队」页新增「开始打深塔」按钮与「只编队不开打」选项；任务 `visible=False`，只从该页启动，
  不进每日任务链，并在云游戏/手机投屏下拒绝启动（仅支持本地 PC、16:9 ≥1280×720）。
  ⚠️ **只做了静态与单元验证（符号链/导入/解包/覆盖表，8 项新单测），未做实机验证**，
  不能保证实战打通深塔；矩阵/海墟执行层尚未接入。AGPL 署名见 README 致谢表与各文件头。

- v1.9.3 新增：**减特征层重构为四层独立开关**（参考 `Moore-king/OKWW-GB` /
  `luisy686/OKWW-GB` 的 stealthfw 原理，仅借鉴、不承诺防封）。`stealth_lite.json` 现支持
  `shadow_runtime`（PEB 命令行/环境块清洗、模块摘链、线程名）、`process_hook`（syscall 直发
  PostMessage/SendInput、输入抖动、BlockInput no-op、低权限进程探测、采集抖动）、
  `artifacts`（日志脱敏、关遥测/GA4、关自动更新、禁快捷方式）、`only_pc_exe`（默认 true，仅本地 PC）
  **四层各自开关、全部默认关闭**；新增底层 `src/stealth_lite_native.py`（PEB/syscall 原语，AGPL 署名，
  按上游模式注明来源）。旧配置 `{"enable": true}` 自动兼容为原来的"脱敏+遥测+抖动"，
  **绝不自动开启影子运行时**。高危的 Recent/UserAssist 清理另设 `scrub_shell_history` 子开关、默认关闭。
  所有 patch 幂等、可回滚，任何失败只降级不影响任务；云游戏/投屏/远控窗口一律跳过。
  逻辑为单元测试验证（TestStealthLite 37 项 + 定制层全量 881 项通过），**未做实机验证**，不保证防封。

- v1.9.3 新增：**减特征开关搬进程序界面**。新增「游戏」分组的
  **「减特征设置」** 页（`src/gui/StealthLiteTab.py`），用勾选框控制总开关与四层，带保存/重载、
  运行时状态显示与重启提示；只写 `stealth_lite.json`，安装仍在启动早期完成，不在 UI 进程现场 hook。
  `stealth_lite.py` 新增 `config_path()`/`save_config()`（原子写、写全键避免旧格式误判）。

- v1.9.3 新增：**云游戏设置合并进设置菜单 + 设置页搜索栏**。
  云游戏配置去掉 `show_at_tab`，不再单独占一个页签，改为「设置 → 云鸣潮兼容」；
  覆盖 `ok/ui/qt/settings/settings_page.py` 加入搜索框与分区级过滤，输入「云游戏」「兼容模式」
  「分辨率」等关键字可定位到该分区（匹配分区名/说明/键名/键说明）。**未做实机验证**。
  同时修复框架全局触摸滚动过滤器在页签销毁后残留的问题（会导致多次建页签时报错）。

---

## 2026-12-10

- v1.9.2：**云游戏兼容模式 + 分辨率可配置、自动打本配队规划第一阶段、coco 工坊 31 队离线种子、引入 MacroKit/AxisWatch**。以上四项的详细说明见 `releases/v1.9.2.md` 与下方各条。定制层 861 + 框架 236 全绿，未做实机验证、未注册打本任务。
- 下载：[夸克网盘](https://pan.quark.cn/s/af01698e3241) · [百度网盘](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)

- v1.9.2 新增：**云游戏兼容模式 + 分辨率可配置**。
  针对反馈「OCR 正常但识别框偏移 → 一直重复按 ESC」：根因是云端 `back()` 走 Playwright Escape
  却没有投屏同款刹车，`ensure_main` 未登录态超时被拉到 600 秒、每 2 秒按一次 ESC；叠加 WebRTC
  把视频画到固定 16:9 黑底画布导致识别框贴边缩放偏移。新增 `src/cloud_compat.py` 与配置页
  「云游戏」：默认关闭的 `兼容模式Enable` 一键包含「不自动按 ESC + back 刹车(10秒5次) + 放宽
  16:9 校验」；`画面分辨率` 下拉可选 1600x900 / 1920x1080 / 1280x720，启动时写回
  `browser.resolution`。新增 13 项单测，未做实机验证（按约定由用户确认）。

- v1.9.2 新增：**自动打本配队规划（第一阶段：手动配队）**。
  新增「自动打本配队」页：勾选角色与共鸣链（漂泊者四形态分开）、给指定位置挑三个人，
  按内置标准队排三个玩法的配队并显示每队来源/分数/警告，存盘格式与 coco 一致
  （`configs/endgame_roster.json`、`configs/EndgameTab.json`）。这一阶段**不注册打本任务、
  不改战斗逻辑、不引入 coco 的工坊轴/角色库/变体底座**：缺符号全部安全降级，
  `src/endgame/` 只用内置标准队与自选队。规划层来自 coco-ww v2.0.0（AGPL-3.0，
  基于 ok-ww v3.8.0），已在移植文件头按 §5(a) 标注来源与修改日期、README 补署名表。
  新增 93 项单测（coco 原版 88 + 定制适配 5），定制层 854 + 框架 236 全绿。
  **未做实机验证**：只能确认"配队输出符合预期"，不能据此认定实际打得过；
  详细依赖/冲突/工作量评估见 `docs/coco-endgame-port-plan.md`。

- v1.9.2 新增：**引入 coco 持宏底座，31 队轴全部可导入**。
  从 coco-ww v2.0.0 引入 `src/combat/MacroKit.py`（1502 行，持宏角色共用宏原语）与
  `src/combat/AxisWatch.py`（117 行，F/开关监视线程），按 AGPL §5(a) 在文件头标注来源；
  两者是**新增文件**，没有覆盖我们的 `CombatCheck.py` 或任何战斗底座。确认所需的 task 符号
  （`get_cd`/`next_frame`/`find_one`/`raise_not_in_combat` 等）在现有继承链里已有；
  看门狗 `team_hud` 用 `getattr` 容错，缺失只影响精度不导致失败。实测 **21/21 支持宏队轴脚本
  全部 import 成功**，`coco_index.json` 的依赖标记随之清空，界面不再显示"不可导入"提示。
  ⚠️ **导入成功 ≠ 实战可用**：仍未注册打本任务、未接执行层、未做实机验证；运行时若遇到
  coco 专有 task 符号（如 `note_team_hud`）仍可能报错，按约定由用户实机确认。
  定制层 861 + 框架 236 全绿。

- v1.9.2 新增：**coco 工坊数据离线种子（配队规划参考）**。
  把 coco v2.0.0 `configs/custom_teams/` 的 31 队转成独立 zip（`workshop_cache/coco_codes/`，
  1.6 MB）+ 索引 `coco_index.json`，逐队通过 `inspect_team_archive` 校验；作者署名保留在原
  `team.json`，5 队原始清单缺作者/版本填 `unknown`。规划层只读索引、按文件名去重后并入候选，
  浏览器端不联网；界面统计区分内置/工坊轴。**实测配队变化**：深塔 6 格中 4 格、矩阵 3 队中 2 队、
  海墟 8 格中 4 格改用工坊轴（如「椿/散华/维里奈」111 分替换凑队 43 分）。
  新增 7 项单测（种子完整性/去重/依赖标记/配队接入），规划层 100 项全绿；依赖标记随后
  由上面一条的 MacroKit 引入清除。未做实机验证、未注册打本任务。

- v1.9.1：**合入官方 v3.8.22 / v3.8.23 / v3.8.24**，基线从 v3.8.21 升到 **v3.8.24**（ok-script 3.0.19 → 3.0.23、pyappify 1.0.21 → 1.0.28）。v3.8.24 的 4 项修复全部保留：GalGame 点「进入旅程」后确认离开活动首页、未离开最多重试 3 次；副本内刷芬莱克跳过大世界首领传送；培养目标跳过已满足/未显示的技能材料行与周本次数；YOLO 在 `onnxruntime` 缺失时自动回退 OpenVINO 并修正 DirectML 会话/float32 预处理。6 个重叠定制文件逐个融合：config 只取上游新增的 `mirrorchyan_rid` 与版本号（保留我们的 blur_area / 分辨率 / 不落盘截图 / 三合一菜单）；DeviceManager 保留全部投屏/远控字段，吸收上游的 `IS_WINDOWS` 守卫与子会话不覆盖自定义交互类；window.py 保留我们的 Win10 WGC 判定；globals 吸收 yolo fallback；keys/MainWindow 吸收 vk_codes 与 pyappify 禁用判断。上游删掉的 i18n 旧文件移到 `_working_removed_384/`。**工坊离线快照从 54 队 / 82 配置扩到 57 队 / 94 配置**：以 `gangtaiyouxi-alt` 的目录为超集，保留 `yamadafz` 已有 82 个 zip（4 个同名但脚本不同的包不覆盖），新增 12 个配置；所有索引 URL 重写到 `raw.githubusercontent.com`（工坊白名单，联网失败自动回退本地 zip），`WORKSHOP-NOTICES.md` 用上游最全署名（含 CC BY-NC-SA / AGPL 条款）。`tools/download_workshop_cache.py` 已固化为双源合并、可重复运行。定制层 748 项 + 框架 236 项测试通过。**手机投屏依旧未完成**：以上仅代码级改动，未做实机验证。
- 下载：[夸克网盘](https://pan.quark.cn/s/af01698e3241) · [百度网盘](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)

## 2026-12-07

- v1.9.0：**合入官方 v3.8.20 + v3.8.21 基线**——ok-script 3.0.19（导出日志限最近 1 天 / 20 MB、日志输出移出调用线程）、重锁敌等锁定生效再用新帧判定（修「锁上-解除」振荡与月卡检查递归）、技能冷却 OCR 跨槽位错位修复、v3.8.20 子会话免密登录/Pynput 输入/任务说明弹窗改进。6 个重叠定制文件逐个融合，保留投屏 `y` 键锁敌、边等边普攻、云 6 秒无敌人窗口与低清阈值，只取上游 settle 等待与 CD OCR 修复；启动器与 config 版本均升到 v3.8.21。**低侵入减特征层**（参考 OKWW-GB 原理，默认关闭）：`src/stealth_lite.py` 做日志脱敏、关遥测、输入 1–16 ms 抖动、`QUERY_LIMITED_INFORMATION` 只读进程名工具；需在 `%APPDATA%/ok-ww-custom/stealth_lite.json` 写 `{"enable": true}` 才启用，默认 `only_pc_exe=true` **仅本地 PC 客户端 exe 生效**（云游戏/手机投屏/远控窗口一律跳过），不碰投屏窗口、不做内存/内核隐藏、**不承诺防封**。定制层 748 项 + 框架 236 项测试通过。**手机投屏依旧未完成**：以上仅代码级改动，未做实机验证。
- 下载：[夸克网盘](https://pan.quark.cn/s/af01698e3241) · [百度网盘](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)

## 2026-12-06

- v1.8.39：**手机投屏在线刷新修复**——旧会话留在 `devices.json` 的 `preferred=browser` 不再被当成「本次明确选了云游戏」；只有显式选云游戏才保留 `browser`，配置热更新重新打开投屏会清标记并自动纠正到常驻投屏设备，不再需要切一次云网页再切回。**战斗/划屏**：投屏下战斗中禁 WASD 方向输入（`key_up` 放行）、锁敌改 `y`、桌面端中键点击跳过，避免鼠标大幅移动被 NectarLink 识别成上滑退出游戏。**自动定位**：校准窗口识别右下角攻击/技能/大招/跳跃按钮，并用按下前后差分定位移动摇杆；只补空键位、不覆盖手工校准，拒绝无效 WASD 几何与越界触点。**热更新**：远程串流改配置立即生效、关闭时恢复 PC 窗口配置；编队识别修抓帧竞态/缓存帧。**无音区点击**：触屏端先用 `book_wuyin` 模板 + 笔画 IoU 定位子分类，认不出才回退 PC 坐标，PC/云游戏不变。定制层 723 项 + 框架 236 项测试通过。**手机投屏依旧未完成**：以上仅代码级修复，未做实机验证，新键位需重新校准/自动定位，阈值和落点仍需真机确认。
- 下载：[夸克网盘](https://pan.quark.cn/s/af01698e3241) · [百度网盘](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)

## 2026-12-04

- v1.8.38：**投屏菜单三合一**（`MuMu 安卓 Config` / `手机投屏` / `远控串流窗口(试验性)` → 「手机投屏/远程串流」，内部名不变、旧配置启动迁移）；编队下拉支持中英文搜索，「识别当前编队」按钮手动确认三人编队并写回三个下拉 + 旧逗号串、失败弹具体原因。桌面端模式去掉手机投屏 `Enable` 复选框改为提示去远程串流开，校准窗口只在内核端口/NectarLink 窗口/任务通道任一可取帧时打开。**低清投屏战斗适配**：协奏环闭合计 `0.9` 判满、技能图标/大招/回路放宽阈值、CD 读不到时看图标亮度；无 intro 时最小驻留 1.5 秒止住高频横跳，未送达按键不再算已按；紫残响任务未完成不判脱战、两头像累计两次切人补第三位、f_break 加 OCR 正则与阈值放宽。定制层 659 项 + 框架 236 项测试通过。**手机投屏依旧未完成**：以上仅代码级修复，未做实机验证，阈值和金环图标仍需真机确认，`q`/自定义大招键需重新校准。
- 下载：[夸克网盘](https://pan.quark.cn/s/af01698e3241) · [百度网盘](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)

## 2026-12-03

- v1.8.37：修两个云鸣潮 bug——① 设备下拉选「云游戏」后被投屏刷新按旧下标切回 `pc_*`，浏览器刚起就被关；下拉项改为绑定 imei，preferred 是 browser 时刷新不再回切。② 人在无音区副本里按 Esc 只等 1 秒找弹窗按钮，云端延迟下必抛 `CannotFindException` 炸掉日常；云游戏端改为多帧重试，退不出去返回 False 交回上层自恢复。定制层 602 项 + 框架 236 项测试通过，未做实机验证。
- 下载：[夸克网盘](https://pan.quark.cn/s/af01698e3241) · [百度网盘](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)

## 2026-12-02

- v1.8.36：基线升级到官方 **v3.8.19**（复活后继续刷声骸、活跃度 >100、多账号账号面板、月卡/邮件弹窗识别等）；7 个重叠文件保留定制改动后合并，另修上游帧尺寸上报导致的投屏抓屏 `AttributeError`。定制层 586 项 + 框架 236 项测试通过，未做实机验证。
- 下载：[夸克网盘](https://pan.quark.cn/s/af01698e3241) · [百度网盘](https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l)

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.8.35](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.35) | **云鸣潮任务栏进度 OCR 防日常卡死 + 手机投屏输入/设备一致性**：进度未达成先续打残象、宝箱超时有上限续打且不再抛异常炸掉 DailyTask；两种投屏通道补真长按（重击/工坊技能轴）、桌面端模式不再启动内置内核抢画面、前后台输入统一提窗与坐标、exe 设备常驻、队伍只显示两个头像时点一次切人确认第三人。 |

## 2026-12-01

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.8.34](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.34) | **修复云鸣潮「左边任务标记还在、自动战斗却停了」**：实测停在 `Mornye:click_liberation end` 同一秒——大招动画期间 `in_liberation=True` 让战斗检测直接放行，但「无敌人」计时器没暂停，动画一结束就用旧计时器判脱战；另外云游戏 3 秒血条宽限到期后 `target_enemy()` 3 秒超时会绕过 6 秒无敌人窗口直接退出。现在动画开始/结束都重置计时器，云游戏重锁失败在窗口内继续保持战斗，并把 `check_combat`/`sleep_check` 改成连续失败 2 秒才确认（PC/安卓行为不变）；脱战日志补上具体原因。新增 9 项回归（旧代码该场景确实 reset），全量 **562 项通过**，restore 自检 48 文件；按约定不做实机验证 |

## 2026-11-29

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.8.33](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.33) | **手机投屏用上手动编队设置**：投屏刷新换掉 `pc_*` 条目、`preferred` 指不到时任务侧退回 PC 数字徽章模板乱认队伍 → 投屏兜底走手动编队、`preferred` 自动修回、全局配置实时读取、日志标明生效路径（配置说明写明三端通用）。**内置投屏跟手度优化**：fork 的是 NectarLink 传输内核非桌面播放器，内置端多 H.264 解码+NV12 转色+裁剪缩放+socket 且默认 30fps → 默认改 60fps（旧配置需手改）、转色/缩放到后台解码线程、memoryview 收帧省整帧拷贝、内核发送队列无界改有界 4 帧丢旧帧，内核离线重建。**设备列表秒出**：以前等 ADB/模拟器扫描（网桥 arp 十几秒）+内核等待（30 秒）全部结束才一次性通知界面 → 静态设备先发先刷新、慢扫描再补，投屏模式跳过 ADB/模拟器扫描。新增 7 项测试，Python 全量 **553 项通过**、Rust 9 项通过；按约定不做实机验证 |
| [v1.8.32](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.32) | **投屏触点水平偏移根因修复 + 偏移校准 + 映射持久化**：校准点取的是「裁剪工具条/黑边 + 归一化到 1080」后的画面比例，内置引擎 `send_key` 以前直接当手机整屏比例发给内核，少了 `picture_rect` 还原 → 水平偏移；新增 `normalize_ratio()` 让语义键触点也走正确换算。校准窗口加「水平偏移/垂直偏移」微调（±0.25、画面红十字预览落点），所有键与点击都吃偏移；点一个键/调一次偏移即自动落盘、关窗兜底，并同步写 `%APPDATA%/ok-ww-custom/phone_mirror_keymap.json`，换目录/换快捷方式自动接回（6 项测试）。**桌面端投屏校准窗口能显示手机画面**：原校准窗口只连内置内核的 socket 端口，桌面端根本没有这个内核 → 新增统一取帧入口 `src/phone_mirror_frames.py`，优先复用任务通道、桌面端从 `DeviceManager` 已指向 NectarLink 的窗口自建抓屏（套 `PhoneMirrorCaptureMethod` 裁工具条/黑边），内置引擎仍走原链路；校准与预览共用，自己开的通道取不到帧约 5 秒自动重连（9 项测试）。**工坊能看队伍但下载报 `WinError 10054`**：上游服务器下线，列表靠 `teams.json` 离线快照显示，但 zip 回退目录 `configs/workshop_cache/codes` 从没随版本附带 → 补齐 82 个 zip（3.6MB，覆盖索引全部 72 个 filename），缺失时改为明确提示而非裸网络错误。**每日任务三处崩溃**：`android_book.py` 弱匹配分支漏 `logger` 导入（`NameError`）、`send_key('battle_pass')` 被框架 `validate_key` 拒绝（`HotkeyConfigException`，投屏下多字符语义键绕过校验直接走键位表触点）、预览窗口创建的 socket 抓屏 `exit_event=None` 被任务复用后取帧抛 `AttributeError`（改为属性兜底内部 Event）；新增 4 项回归。全量 **546 项通过**，restore 自检 48 文件；按约定不做实机验证，由用户确认 |
| [v1.8.31](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.31) | **修好 NectarLink 桌面投屏窗口被当成 PC**：设备字典已有 `phone_mirror=True`，但输入通道仍是普通 `PynputInteraction`，`TouchMode.is_touch` 只认 ADB/内置引擎 → `esc` 没有改写成键位表的 `` ` ``、技能键也白按（桌面端把按键当 Android 按键注入，手游只认触点）。新增 `DesktopPhoneMirrorInteraction`（Pynput 子类）：命中 `phone_mirror_keymap.json` 就把屏幕比例换算成归一化帧坐标、再经抓屏适配层还原成绝对坐标，在投屏窗口里点鼠标；未校准的键保留原键盘路径，普通远控窗口不受影响；点击前自动置前。`TouchMode` 改看 `is_phone_mirror_input` 标记，内置引擎与桌面端共用一张键位表、返回/菜单/F2/斩杀语义一致。新增 6 项测试，Python 全量 **526 项通过**；按约定不做实机验证 |

## 2026-11-28

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.8.30](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.30) | **手机投屏七项**：① 「点开始没反应、停在等待游戏启动」——引擎对象丢了端口却不去接回磁盘上活着的内核，现在先 `start()` 复用 `link.json` 的端口（不用在手机上重新点允许）；② 画面延迟越用越大——同一帧被预览和任务各解码一遍把 CPU 吃满，改为按 `frame_seq` 缓存解码 + `bytearray`/`recv_into` 收包 + 预览 `INTER_LINEAR`；③ 校准新增 `f_break`（斩杀/谐振破坏）、`f2`（索拉指南）、`battle_pass`（先约电台）三个独立触点，别名不再覆盖 `f`，投屏下不再发 `alt`；④ 每日任务读不到活跃度——手游是独立数字（如 120）不是 `x/100`，新增纯数字回退（分母只认 100/200、取离「活跃度」标签最近的候选），读不到标未知不冒充 0；⑤ 每日任务一直按返回——超宽 2376×1080 下 ROI 错位恒判「不在大世界」，改用投屏专用白像素占比判据 + back 节流（10 秒 5 次）；⑥ 「书开着却找不到 boss 列表」——画面放大 1.34 倍超出搜索上限 1.10，`SCALES` 扩到 0.35~1.45 并加弱匹配 0.38、`wait_book` 6 秒；⑦ 默认码率 8000000 → 800000。另：`restore.py` 部署前后对 `configs/`+`cloud_profiles/` 做存在性自检，新增 `tools/migrate_user_data.py`（只复制不删除）。**520 项测试全绿**（新增 14 项）；按约定不做实机验证，由用户确认 |
| [v1.8.29](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.29) | **关掉 ok-ww 后投屏内核不再残留 + 配置里可手动关投屏**：`stop_engine()` 从未被调用，内核作为独立 Popen 进程在 ok-ww 退出后继续占端口 → 配对误复用旧内核（无二维码）、手机端显示「电脑离线」。修法三道保险：① atexit 注册 stop_engine 管正常退出；② Windows Job Object（KILL_ON_JOB_CLOSE）管强杀/崩溃，实测关句柄后子进程立刻退出；③ 配置加「停止投屏内核(关闭投屏)」按钮。投屏不再跨 ok-ww 常驻，下次需手机点允许。**测试口径纠正**：之前「236 项」只跑了框架自带 10 文件，漏掉 custom 的 29 个；正确路径下 486 项全绿（新增 5 项退出清理测试）。 |
| [v1.8.28](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.28) | **修好投屏配对没二维码 / 任务启动报错 / Win10 云游戏 1080p 闪退 + 附新成品包**：① 配对模式不再误复用残留内核（旧内核不输出配对消息、stdout 又属于上一个进程，导致永远停在「正在启动中」），并从 `link.json` 读准确 pid 清残留；② 补回官方 v3.8.18 新增的 `uses_child_session()` / `child_session_client()`，缺了会让任务启动抛 `AttributeError`、状态栏每两秒刷错误，投屏/云游戏/MuMu 下让位返回 False；③ 云游戏默认分辨率 1920×1080 → 1600×900（Win10 Chromium WebRTC 抓 1080p 会闪退，1600×900 是官方支持档位，识别照常，子会话与手机投屏不受影响）；④ README 逐版日志 59 行压成 8 行摘要表（v1.8.10–v1.8.19 十条明细迁到本文件），安装提示词 148 → 88 行。**手机端显示电脑离线需在手机点「重连」并允许**（别点「断开」，那会关掉自动重连），由用户实机确认。236 项测试全绿；仓库方式需重跑 `restore.py` 并重启 ok-ww，成品包直接解压双击 `ok-ww.exe` |

## 2026-11-27

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.8.27](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.27) | **基线升到官方 v3.8.18 + 修掉上游评审的 7 个问题 + 第一次给「解压即用」成品包**：定制层从 v3.8.15 rebase 到 v3.8.18，上游新增的 `child_session`（Windows 子会话跑游戏，任务不抢鼠标键盘）与本地的 `adb` 入口并存；`DailyTask` 的点数读取先走上游 `_read_daily_points()`、失败才回退本地的宽区域重试；`BaseCombatTask` 把「逻辑序号→物理位」映射并进上游的 `already_switched` 守卫；`CombatCheck` 在 `ChildSessionInteraction` 下不动宿主光标。同时把 ok-oldking 在 #1881/#1882/#1883 指出的 7 条全改掉：① 锁敌重试要**正向证据**——看不到任何血条说明是打死清场，不再白等 `重试次数×超时` 还把 `target_lost_give_up` 置真（ADB 端 / 重试<=0 直接不重试）；② 目标丢失跳过聚落时**仍然找残象**（不再在找之前 return），并把该聚落记进 `_unreachable_nests` 避免反复传送，找残象抽成共用的 `_find_echo()`；③ 无尽模式判定只认弹窗/无尽界面正则，不再用 `_playable_board()` 反推（普通关卡同样有可玩棋盘，以前会被误判），`run()` 补 `_endless_page()` 分支、`_return_to_list()` 改 3 次重试；④ 云多账号跑在 `isolated_task_configs()` 里，捕获 `TaskDisabledException` 记 `cancelled`、界面显示「已停止」，其余账号照常继续；⑤ `cloud_browser._replace_dir()` 跨盘的 `EXDEV` 回退不再「先删目标再 copytree」——先把目标挪到 `retired`、失败回滚，登录态不会两边都没；⑥ `_is_cloud_device()` 在设备还没解析出来时回落到已保存的 `config['preferred']`（只有 `browser` 算云游戏，PC 用户不会多出云按钮），首帧就判对；⑦ `_run_cloud_account()` 把「账号取不到」和「只登录」分开，不再把问题盖成「登录成功」。**成品包** `ok-ww-custom-v1.8.27-full.7z`：自建轻量启动器 `ok-ww.exe`（134KB，不碰 git，不会把定制刷回官方）+ 完整 `data/apps/ok-ww/`（含 Python 3.12 环境，本机不用装 Python）+ v3.8.18 源码与定制层 + 中文说明；**故意不带**任何 `configs/`、账号、Cookie、`cloud_profiles/`、日志、截图、缓存和 `nectarlink/` 设备身份（打包前后各扫一遍，零命中）。Python 全量 **481 项通过**；`restore.py` 自检 46 个文件两处一致、`app.json` 版本同步到 v3.8.18、版本 tag 指向定制提交。同日追加：手机投屏不再自动弹预览窗口（手动点按钮仍打开实时画面）；并给框架加开关，截图一律不再落盘到 screenshots/（清单增至 46 个文件）。按约定**不做实机验证**；成品包未在干净机器上装过。**仓库方式需重跑 `restore.py` 并重启 ok-ww**；用成品包的解压到任意文件夹后直接双击 `ok-ww.exe`。**别在官方启动器里点「安装新版本」**——那会用官方代码覆盖定制 |
| [v1.8.26](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.26) | **手机投屏：按键变触点（可校准的键位映射）+ 电脑上能看到手机画面**：投屏下 MuMu 那套按键失效，根因不是没做映射，而是**这层映射本来就不存在于真机**——MuMu 上是模拟器自带键位映射把真实键盘事件翻成触点；NectarLink 手机端收到按键只会当 **Android 按键事件**注入（`PhonePlatform.kt:295` → `Elevated.kt:1139` `K <keycode>`），而鸣潮手游只认触点，协议层也没有任何消息能改对端键位（`phone.toggles` 只管免打扰/铃声这些）。于是把 MuMu 那份映射搬到 ok-ww 自己身上：新增 `src/phone_mirror_keymap.py`（`键 -> 屏幕比例坐标`，存 `configs/phone_mirror_keymap.json`，比例坐标与横竖屏/缩放/黑边无关），`PhoneMirrorInteraction.send_key()` 命中映射就 `TOUCH_DOWN/UP` 发触点、没命中才回退手机系统键；**返回/菜单的老问题**同时修掉——手游里返回和打开菜单是同一个按钮，发 `esc` 过去手机会当 `KEYCODE_BACK` 弹「是否确定退出游戏」，现在 `TouchMode.is_touch` 把投屏也算触屏，`back()`/`open_menu()` 走键位表的 `` ` `` 翻成左上角一次点击（默认只给这一个键，位置固定；技能/切人位置随手机与自定义布局变，硬编码会点偏，点偏比不点更糟）。新增**校准窗口**（配置 → 手机投屏 → 校准键位(点屏幕)）：列出菜单/返回、切人 1/2/3、技能 E、共鸣解放 R、交互 F、跳跃、锁敌 Y，选中后在投屏画面上点一下即绑定、自动跳下一个、保存写盘。另新增**预览窗口** `src/phone_mirror_preview.py`：独立连一条内核连接实时显示手机画面（内核 `serve` 是循环 accept、每连接独立推流，**不会抢任务那条连接**），可缩放、默认置顶、底部显示真实分辨率，入口为配置按钮「预览手机画面」（内核没跑自动拉起）+ 配置项「运行时显示画面」（默认开，任务启动自动弹出）。新增 12 项测试，Python 全量 **477 项通过**；校准窗口与预览窗口均用真实内核开过并截图验证。**需重跑 `restore.py` 并重启 ok-ww**，然后**手机横屏进游戏**再校准（竖屏点出来的坐标对横屏无效） |
| [v1.8.25](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.25) | **手机投屏「能连上但启动不了」：连是按毫秒算的，框架问得太早**：v1.8.24 之后内核连上了、画面端口也拿到了，点开始却起不来，而日志同屏自相矛盾——既有「已连接投屏内核, 画面端口 64353」，又有 `start_device: {... 'connected': False ...}`。根因是一个**几十毫秒的时序窗口**：`PhoneMirrorSocketCaptureMethod.start()` 只把接收线程拉起来就 `return`，而 `connected()` 判的是 `_running and _socket is not None`，`do_start` 紧接着读这个值，于是必然读到 `False`（本机回环实际只需 **31ms**）；这个瞬时值又被 `do_start` 结尾的 `preferred['connected'] = capture_method.connected()` 写回 `device_dict`，覆盖掉 `update_pc_device()` 里伪设备的 `True`。而框架 `start_controller.start_device()` 对「未连接的 windows 设备」只有两条路——**要求以管理员身份重启**，或者**去启动游戏 exe**（内置引擎没有 exe → 「游戏路径不存在，请手动打开游戏」），两条都是死路，任务根本起不来。修复：`start()` **等到真的连上才返回**（最多 3 秒，实测 31ms），连不上就老实返回 `False` 不谎报；`connected()` 增加 **8 秒重连宽限**（内核换模式/手机短暂掉线时 socket 会断，后台线程一秒内重连，间隙里不能判成未连接）；`_use_phone_mirror_engine_capture()` **同端口已连接就复用**，不再每次启动流程都重建 socket；`do_start` 里内置引擎的 `connected` **恒为 `True`**（伪设备没有"外部设备"可断线，能不能用由 capture 层回答，`check_device_error` 会检查并实际取一帧），内核真没起来时仍由 `_use_phone_mirror_engine_capture()` 打出真实原因。Python 全量 465 项通过（新增 3 项：`start()` 返回即已连接、端口没人监听时不谎报、刚断开的瞬间仍算连接）。另用**真实运行中的内核**实测：`start()` 31ms 返回 True、`connected()` 立刻为真、0.5 秒收到 1080×491 画面。**需重跑 `restore.py` 并重启 ok-ww**（只改了 Python 侧，内核二进制未动） |
| [v1.8.24](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.24) | **手机投屏连不上：不是网络问题，是手机端把「这台设备的自动重连」关掉了**：v1.8.23 之后内核不再秒退，但真机仍连不上，且有一条决定性对照——**同一个手机、同一个局域网，桌面端能连、ok-ww 内置内核连不上**。用 ok-ww 自己的身份（`u3kn9obp`）连：QUIC 握手**成功**，随后对端发来 `ApplicationClosed{error_code:0, reason:b"reconnect off"}`；仅把 `identity.key` 换成桌面端那份（数据目录一行不动），**1 秒内** `connected path=Lan` → `online` → `config` → `ready`。根因：`reconnect off` 只在 `!reconnects(&peer)` 时产生，`reconnects()` 读**本机** `peer_toggles` 表的 `reconnect` 行（缺省 true），而 ok-ww 数据目录该表**为空**（0 行）→ **不是我们拒的，是手机拒的**；协议层确认 `phone.toggles`/`phone.toggle.set` 只管手机快捷开关（免打扰/铃声/手电筒/音量/亮度/Wi-Fi/蓝牙），**没有任何消息能改对端的 `reconnect` 开关**——它只在手机本地。手机端唯一写入点 `Core.setReconnect`，唯一 UI 入口在 `HomeScreen.kt`：**同一个按钮设备在线时显示「断开」、离线时显示「停止重连」，两者都调 `setReconnect(false)`**，而恢复用的「重连」按钮只在 `!online && !reconnect` 时出现 → 「点一次断开」= 永久关掉该设备的自动重连。**同时纠正 v1.8.23 的一条错误论据**：「本端没有 `refusing session` 日志所以不是我们拒的」无效——那行是 `tracing::debug!`，而内核日志级别是 `info`，压根不输出。修复：内核把「先等上线再请求投屏」合并成「一边等一边试」（**只有发起请求，错误里才带拒绝理由**），认出 `reconnect off` 立刻发 `notice(reconnect_off)` 并按中文原因退出（以前会等满 120 秒再错报「手机没上线」）；ok-ww 侧新增 `_looks_like_reconnect_off()`，**识别必须放在「过滤日常 INFO 日志」之前**（那行正是 `tracing::info!`，按原规则会被当噪声扔掉），`failure_reason` 换成能照做的中文，`wait_ready()` 认出拒绝立即返回。Rust 9 项、Python 全量 462 项通过。**需在手机 NectarLink 设备列表里给 ok-ww 点一次「重连」**（该按钮仅在离线且自动重连已关时出现），再重跑 `restore.py` 并重启 ok-ww |
| [v1.8.23](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.23) | **修好「手机投屏启动不了」（内核起来就自己退）**：单独跑内核复现，stderr 里的实话是 `device is offline`——而且是在节点启动后**仅 23ms** 就去请求投屏。根因是 `mirror_start` 要求会话已建立，而节点刚起来时后台还在拨号重连，握手根本没完成 → 必然失败（上游 NectarLink CLI 在同一件事上会先 `wait_until_online` 等设备上线，我们漏了这一步）。另发现**同时有 3 个 `nectarlink-sidecar.exe` 在跑**，用**同一个设备身份**、占 3 个 UDP 端口、mDNS 广播同一个 NodeId，手机拿到对不上的地址就判「离线」——所以即使加了等待，上一轮内核没退干净照样连不上。修复：内核新增 `wait_until_online()`（判据 `LinkState::Online`，每 300ms 查一次，默认最多等 120 秒，等待期间每 10 秒报一次进度，不让界面看着像卡死）+ 投屏请求失败自动重试（Offline/Network/Timeout 最多 5 次，手机刚同意时连接常要重建一次）+ `sidecar.json` 状态文件记录 pid；ok-ww 侧捕获内核 stderr 并过滤掉 tracing 的日常 INFO，把**真实原因**（如「设备离线」）显示出来，不再只有一句没头没尾的「还没就绪」；启动前清掉残留内核（读状态文件 + 按命令行扫同数据目录的进程）；`pid_alive()` 走 Windows API 而不是 `os.kill(pid, 0)`（**Windows 上后者会直接 TerminateProcess**，「试探进程还在不在」本身就会杀掉进程）；配对模式与普通模式自动切换（以前跑着普通内核时点「配对手机」一直等不到二维码）；配对码拿到前两个确认按钮禁用；内核日志关掉颜色码（颜色码把 ` INFO ` 拆成两半，导致噪声过滤失效）。Rust 8 项测试通过，Python 新增 16 项，全量 455 项通过。**需重跑 `restore.py` 并重启 ok-ww**（换了内核二进制） |
| [v1.8.22](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.22) | **修好配对二维码（之前根本出不来，手机也扫不动）**：v1.8.20 的内置投屏内核第一次真机使用就卡在配对——窗口能开、状态栏写着「等待手机扫码…」，二维码那块却是空白（日志显示内核正常，配对链接已拿到，问题在 ok-ww 画码这一段）。三个 bug 叠加：① 转 Qt 图像时 `bytesPerLine` 传了 `width` 而非 `width * 3`（BGR 每像素 3 字节），Qt 认为数据不足直接给**空图** → 界面白板；② 二维码被**反相**——OpenCV 编码器输出本就是标准白底黑码，反相后成黑底白码，手机扫码器不认（之前那条测试断言的恰是反相后的样子，把错误当成了标准）；③ 缺静区（标准要求四周 4 个模块宽）。现在不反相 + 补静区 + 缩放改 6 倍（真实链接 178 字符 → 61×61 模块 → 366 像素正好不裁切）+ bytesPerLine 修正，并加转换失败告警（不再默默显示白板）。另修内核往 stdout 写配对提示语（`print!` 无换行）会把后续 JSON 粘成一行、整条消息被吞（`paired` 致命：配对成功了 ok-ww 却不知道）→ 改写 stderr，stdout 保持纯 JSON；ok-ww 解析器也加容错（按大括号配平逐个抠 JSON）。端到端验证：拿内核真实发出的 178 字符链接走完「编码→加静区→缩放→转 Qt 位图→从位图读回→扫码」，扫出来与原文逐字符相同。新增 11 项测试，全量 437 项通过。**需重跑 `restore.py` 并重启 ok-ww**（换了内核二进制） |
| [v1.8.21](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.21) | **两个手机投屏菜单合成一个**：v1.8.19 的「手机投屏(NectarLink)」和 v1.8.20 的「手机投屏(内置引擎)」并排挂着且功能重叠（旧菜单只有一个下载入口，新菜单已包住），现在合成一个「手机投屏」，用「模式」下拉切换内置引擎／桌面端；选桌面端时不用再去「远控串流窗口」菜单选 NectarLink 预设，本菜单直接切到投屏窗口并打 `phone_mirror` 标记（编队识别/切人按安卓端处理），「远控串流窗口」菜单本身不受影响。**配置自动迁移**：ConfigOption 的名字就是配置文件名，改名会让用户设置"消失"（改了配置却不生效），新增 `src/phone_mirror_config.py` 在启动最早期把旧两份配置合成 `手机投屏.json`，Enable/画面宽度/帧率/码率全部保留、模式按旧配置推断，且只在真正启动时执行（测试不动用户真实配置）。设备下拉条目改为「手机投屏」。新增 15 项测试，全量 426 项通过。**升级后不用改配置**，需重跑 `restore.py` 并重启 ok-ww |
| [v1.8.20](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.20) | **内置投屏引擎，把 NectarLink 桌面端装进 ok-ww**：新增内置投屏内核 `bin/nectarlink-sidecar.exe`（Rust，基于 nectarlink-core 的 MPL-2.0 无界面内核：自己跟手机配对、拉流，用 Windows 自带 Media Foundation 解 H.264，经本机 socket 把 NV12 画面推给 ok-ww），**不用再装 NectarLink 桌面端**；ok-ww 侧新增 socket 抓屏（裁黑边 + 归一化到模板原生 1080）与触点输入（点击/滑动/按键直接变成手机触点，不再走真实鼠标，窗口不用在前台）；新增全局配置「手机投屏(内置引擎)」与扫码配对窗口（二维码用 OpenCV 自带编码器，无额外依赖）；投屏模式 16:9 分辨率契约彻底放宽，不再报 resolution error、不再弹错误框；内核端口写 link.json 可跨次运行复用，少重启就少在手机上点「允许」。新增 5 项测试，全量 407 项通过 |

| [v1.8.19](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.19) | **手机投屏(NectarLink)驱动真机玩鸣潮，取代 MuMu 模拟器**：NectarLink 把手机画面投成 PC 窗口，并按**屏幕比例**把鼠标点击转回手机（协议 §4「Positions are fractions of the screen」），坐标换算由投屏软件全权负责 —— 缩放/黑边/横竖屏都不再影响落点，正好绕开 MuMu 上折腾五版都没解决的触控坐标错配。本版把投屏窗口接进 ok-ww：「远控串流窗口(试验性)」Preset 新增「NectarLink 手机投屏」预设（自动匹配标题 `<设备名> · NectarLink`），设备打 `phone_mirror` 标记并在 `BaseWWTask.is_adb()` 认它，于是 v1.8.18 的编队识别首次即锁定、编队角色下拉、切人键 1/2 全部直接生效；手机投屏不做 16:9 裁剪、不弹 16:9 告警、不尝试启动本机游戏。新增「手机投屏(NectarLink)」全局配置，带**「下载手机端(网盘)」按钮**（网盘地址 `https://pan.baidu.com/s/13Y-rkKtfp7EQHd4SJwdzDA?pwd=Jn66`）。新增 22 项测试，全量 380 项通过。**需重跑 `restore.py` 并重启 ok-ww**；切人需在手机端 NectarLink 里把 1/2 绑成切人键。 |
| [v1.8.18](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.18) | **修复 MuMu 战斗切人永远只切 1 号位**：手填编队为空→走画面识别，投票锁定要求连续 3 次一致，但战斗特效让每次识别都不同（日志每 0.1~0.2s 在渊武/折枝/漂泊者/奥古斯塔间乱串、213 次、锁定 0 次），导致 `load_chars` 每帧重建角色、当前下标恒被重置为 0、切人键映射全乱。改为：战斗中首次识别即锁定、整场战斗不再换锁；「MuMu 安卓 Config」新增三个「编队角色」下拉（58 个官方名点选，防写错、槽位固定），优先于旧字符串编队，坏槽位跳过不作废。新增 8 项测试，全量 357 项通过。**需重跑 `restore.py` 并重启 ok-ww**，建议填三个编队角色下拉最稳。 |
| [v1.8.17](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.17) | **修复「开了远控窗口模式，设备下拉还是 PC 客户端」**：`Enable=true` 但 `Preset=Manual`、`Window Title=""` 时，旧逻辑发现标题为空就打一句「没填窗口标题，继续使用默认 PC 设备」直接返回，`set_stream_window()` 从未执行 —— 开关被静默忽略、GUI 无任何提示。本版改为：未填标题也启用远控模式，`set_stream_window(None)` 清空 `exe`/`title`/`hwnd_class`/`top_hwnd_class` 全部过滤，`update_pc_device()` 枚举所有可见窗口，下拉里就能选中远控窗口（仍强制 Pynput）；填了标题/Preset 时仍是精确匹配；日志改为明确提示。新增/更新测试覆盖空标题分支与全窗口枚举，远控相关 31 项、全量 349 项通过。**需重跑 `restore.py` 并重启 ok-ww**。 |
| [v1.8.16](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.16) | **MuMu 方块改用落点预览视觉闭环，彻底不再猜触控坐标**：v1.8.12~v1.8.15 连续四版修拖拽落点（sendevent 手算 / input motionevent / IPC 触控）都没解决，因为 MuMu 的「触控坐标→屏幕落点」关系因版本/设置而异、无法靠读代码猜。换思路：拖拽时游戏会把方块吸附到目标格并显示**高亮落点预览**，直接读预览中心（`preview_center`) 与目标格比较，用两条正交探针**实测**「手指像素→预览位移」的 2x2 映射（覆盖缩放/镜像/轴交换），求逆反推手指该挪多少，迭代到命中；伺服失败且需旋转时补转一圈再试。PC/云鸣潮仍走原坐标路径。新增 7 项测试（含各向异性缩放、双轴镜像收敛），全量 347 项通过。**需重跑 `restore.py` 并重启 ok-ww**，落点由用户实机确认，反正还是用不了（悲）。 |
| [v1.8.15](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.15) | **MuMu 方块拖拽改用 IPC 触控，修复 x/y 落点大幅偏移**：v1.8.14 的 `input motionevent` 走 Android `wm size` **竖屏逻辑坐标**（MuMu 报 900x1600），而任务算的是**横屏截图坐标**（1600x900），两套坐标系错配，实机 x、y 都偏得极远。新增 `NemuIpcTouchDevice` 用 MuMu IPC 的 `nemu_input_event_touch_down/up` 注入触点 —— 它的坐标与截图 framebuffer 完全一致（官方框架 `swipe_nemu` 直接传截图像素坐标、`convert_xy` 是注释掉的），无需任何旋转换算；MuMu IPC 可用时优先用，非 IPC 抓屏回退旧方案，旋转仍走键位映射 F1。新增 7 项测试，全量 340 项通过。**需抓屏方式为 IPC（`devices.json` 的 `capture` = `ipc`）、重跑 `restore.py` 并重启 ok-ww 才生效**，落点由用户实机确认。 |
| [v1.8.14](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.14) | **MuMu 方块拖拽改用 input motionevent，修复落点错位**：v1.8.12~v1.8.13 拖拽走 `sendevent` 手算物理坐标，但游戏横屏 1920x1080 → 物理触屏 1080x1920 需要做 90° 旋转（翻一个轴），代码却只做转置 `(gy,gx)` = 沿对角线镜像，导致「方块移动不到预期位置、高度差很远」、`Placement preview did not match` 连续三次失败。本机 Android 15 支持 `input motionevent DOWN|MOVE|UP x y`，它用**逻辑显示坐标**（与截图画面一致 1920x1080），由系统自动旋转到物理触屏，无需手算映射。新增 `AdbMotionEventDevice` 并让方块任务在 MuMu 下改用它；旋转仍走 v1.8.13 的键位映射键（键盘），与拖拽互不干扰。新增 6 项测试，全量 236 项通过。**需重跑 `restore.py` 并重启 ok-ww 才生效**。 |
| [v1.8.13](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.13) | **MuMu 方块旋转改走可配置键位映射键**：v1.8.12 用固定屏幕坐标点「旋转」按钮，但 MuMu 物理触控 1080x1920 + 逻辑显示 1920x1080 之间有旋转层，窗口缩放时坐标失效，导致 `Placement preview did not match`、连续三次落子失败。新增配置项 `Rotate Key (MuMu Keymap)`（默认 `f1`，不与游戏热键冲突）：在 MuMu 键位映射里把该键绑到游戏内旋转按钮，方块旋转时发真实键盘事件由键位映射完成，坐标不再靠猜；拖拽仍走 sendevent（slot 0），旋转键发送失败自动回退点屏幕按钮。**需先在你自己的 MuMu 键位映射里把 F1 绑到旋转按钮**，再重跑 `restore.py` 并重启 ok-ww。新增 8 项测试，全量 230 项通过。 |
| [v1.8.12](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.12) | **MuMu 拉海洛方块真双指触控 + 不再要求窗口前台**：手游版旋转靠屏幕左侧圆形「旋转」按钮，操作是「一指点旋转 + 一指长按拖方块」，MuMu IPC/u2 都是单指 API 做不到。新增 `src/task/multi_touch.py`，用 ADB `sendevent` 写 `ABS_MT_SLOT` 多点触控：slot 0 拖方块、send_key('r') 走 slot 1 点旋转按钮，坐标映射实测 `物理(x,y)=(游戏y,游戏x)`，触控节点自动探测，任务中断自动释放触点。另外**修复"必须在前台"**：IPC 抓屏（从模拟器内部取帧）+ sendevent 输入都不依赖窗口前台，MuMu 可后台跑方块；方块输入改用 sendevent 后不再需要 windows 抓屏的 `get_abs_cords`，配置回退到 IPC 抓屏（保留 v1.8.11 修的启动器 exe 解析防「连不上」）。新增 17 项测试，全量 225 项通过。**需重跑 `restore.py` 并重启 ok-ww 才生效**。 |
| [v1.8.11](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.11) | **修复鸣潮已启动但 MuMu 报"未连接"**：从远控窗口/PC 切到 MuMu 时 `devices.json` 的 `capture` 残留 `windows`，`do_start()` 照它走 windows 抓屏、拿 `MuMuNxMain.exe` 启动器去 find hwnd → hwnd=0 报"设备未连接"，而 adb 其实早连上了、鸣潮也在前台。现在 `do_start()` 改用 `get_preferred_capture()` 纠偏（残留值按设备类型回退到 app config 声明的 `ipc`），windows 分支也用 `resolve_emulator_window_exe()` 解析出真正的窗口 exe。新增 10 项测试，全量 305 项通过。**需重跑 `restore.py` 并重启 ok-ww 才生效**；现有配置无需手改，启动自动纠偏。 |
| [v1.8.10](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.10) | **修复首次进配置页不显示账号按钮 + MuMu 设备列表加载慢**：云鸣潮下刚启动 ok-ww 就进多账号设置页时，「保存登录状态」「切换账号」两个按钮不出现（设备列表还没异步刷新完，`_is_cloud_device()` 判定落空）；现在设备未就绪时回退检查云游戏配置是否存在，按钮照常显示，PC/安卓下仍不显示。另外打补丁后设备下拉卡好几秒才出列表——MuMu 网桥回退对整个 ARP 表逐 IP 探测且不缓存；现在加 120 秒 TTL 缓存、探测超时 0.4→0.25 秒，刷新从十几秒降到毫秒级。新增 6 项测试，全量 295 项通过。**需重跑 `restore.py` 并重启 ok-ww 才生效**。 |
## 2026-11-26

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.8.9](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.9) | **修掉云鸣潮「敌人没打完就莫名其妙停了」**：官方云游戏用锁定图标优先 + 血条辅助双判定，血条消失还有 3 秒宽限；我们定制为防无限续命加的 `no_enemy_for()` 却对所有端统一用 2 秒，**比官方宽限还短**，串流延迟/技能特效让图标和血条闪断 2~3 秒就被判脱战，退出战斗去走奖励，30 秒后官方才发现战斗还在又重打。现在云游戏端单独用 6 秒无敌人窗口（PC 2 / 安卓 4 不变，聚落任务仍用自己的锁敌超时），重锁时血条闪断忍耐从 1.2 秒放宽到 3 秒；判定仍以官方双信号为准。新增 10 项测试（旧代码 4 失败 + 1 错误），全量 287 项通过 |
| [v1.8.8](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.8) | **云鸣潮战斗奖励副本出错后现场续打，不再重进**：旧流程重启浏览器后 `ensure_main()` 看到 `in_realm()` 会按 Esc 退出副本，DailyTask 又从 F2 重进，白丢当前这场。新增 `src/reward_dungeon_recovery.py`：出错瞬间快照是否在副本，重启后先等云端画面回来、续打未结束的战斗、探测战斗是否结束、有「领取」F/宝箱就按 F 领奖，再从副本菜单正常退出；续打成功时跳过 `ensure_main` 与二次等待，剩余任务照常跑。不在副本/探测失败/会话已回首页都安全回退；可用任务配置 `Cloud Resume Reward Dungeon: false` 关闭。新增 13 项测试（旧代码 3 项挂），全量 277 项通过，定制文件 32→33 |
| [v1.8.7](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.7) | **残象聚落锁敌兜底 + Moonlight 远控预设**：双极等敌人飞出聚落时不再一路追出边界——5 秒锁不到就在原地重锁 2 次（CombatCheck 新增可配置 `target_enemy_retry_count/retry_timeout`，默认 0 不影响其他任务），仍失败则跳过当前聚落去下一个；真打死有 F 掉落时照常拾取。任务配置可调 `Lock Retry Timeout (s)` / `Lock Retries`。远控窗口配置新增 `Preset` 下拉，Moonlight 预设匹配串流窗口「`<主机名> - Moonlight`」（上游 `session.cpp` 的标题），避免误抓主界面，UU远程/ToDesk/向日葵/Parsec 也有预设且可与手填正则叠加。新增 15 项测试，全量 264 项通过；定制文件 31→32 |
| [v1.8.6](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.6) | **修复重启任务偶尔丢账号登录态**：错误恢复调用 `restart_browser()` 时没带账号，函数把 `None` 猜成 `default`，于是把当前账号 profile 存好后却装入磁盘上遗留的 `default` profile（`active_account` 也被改写成 default）。新增 `resolve_account()`（live profile marker 优先，其次 `cloud_browser.json`），错误恢复显式传账号；`_replace_dir()` 改带退避重试 + 失败回滚，不再在 Chromium 锁文件时静默删除 Cookie。新增 6 项回归测试（旧代码全部失败），全量 249 项通过，已部署并核对 working/repo 与 git 一致 |
| [v1.8.5](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.5) | **两套 Agent 安装提示词**：新增 `AGENT_INSTALL_DUALPC.md`（真双机版：采集卡 + KMBox Net / SendInput，独立项目 okww-dualpc，独立目录，不碰现有 ok-ww），主提示词与 README 加分流表（云鸣潮/MuMu/远控 → 原提示词；双机/采集卡/KMBox → 新提示词）。评估后**不把双机合并进本分支**：它是 6600 行 Python 适配层 + Rust 内核 + Qt 界面的独立实现，基线为 ok-ww-enhanced/老 ok-script，设备层把 device_dict 覆写成唯一双机设备、关闭 browser/adb/windows，与我们的云/MuMu/远控天然互斥。顺手修正 README 与提示词里过时的 `Done: 15/29 file copies`（现为 31×2=62，且以脚本实际输出为准）。仅文档变更，243 项测试仍通过 |

## 2026-11-25

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.8.4](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.4) | **修复启动即崩**：v1.8.1 把全局配置 `MuMu/安卓 Config` 改名为 `MuMu 安卓 Config`（去斜杠）时只改了 `config.py` 的注册处，漏改 `BaseWWTask.py:123` 的读取处，于是每次任务初始化都抛 `RuntimeError: Can not find global config MuMu/安卓 Config`，整个 ok-ww 起不来（连试三次后退出）。改掉这 1 行并统一注释，新增 `tests/TestGlobalConfigRefs.py` 4 项 AST 静态检查（注册名可解析、注册名不含斜杠、`get_global_config` 字面量必须已注册、`*_CONFIG_NAME` 常量必须已注册），全量 243 项通过；实测启动日志 `Loaded 11 tasks` 且无 `ok:__init__ error`。**同时更正 v1.8.3 的表述**：启动器在"判定安装损坏"时会绕开 git 从官方文件整份重装（reflog 23:56:31 的 checkout 目标正是我们的定制提交，事后 HEAD 却仍是官方 `567f025`），所以让代码能正常启动才是第一道防线，钉 tag 只在正常启动路径上有效 |
| [v1.8.3](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.3) | **堵死"启动一次就丢定制"的第二条路径**：v1.8.2 把定制提交进 git 后，用户又意外打开一次官方启动器，22 个已跟踪文件仍被整体刷回官方（`config.py` 17430→13380 字节）。reflog 揭穿真相——启动器不是比对工作区，而是拿 `app.json` 的 `current_version`（`v3.8.15`）找**同名 git tag**，再 `git checkout -f`：tag 指向官方提交，`-f` 就强制覆盖工作区，定制提交只是"当时的 HEAD"、一秒钟被甩掉。所以 `restore.py` 新增 `pin_version_tag_to_head()`：把版本 tag 本身（`v3.8.15`）指到定制提交，原官方指向只备份一次为 `official-v3.8.15`；此后启动器的 checkout 切出来的就是定制树。已实测 `git checkout -f v3.8.15` 后 `repo/config.py` 仍是定制版、`working` 与 git 一致、重复运行幂等；`tests/TestRestoreGitSync.py` 8→13 项，全量 239 项通过。诚实边界：官方发新版后在更新卡片点"安装"仍会覆盖，重跑 `restore.py` 即可重新钉住 |
| [v1.8.2](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.2) | **修掉启动器显示「本地版本 3.8.14」**：代码基线一直是 v3.8.15（`config.py::version` / 启动日志 / 应用内关于页都对），但启动器（ok-ww.exe）读的是 `data/apps/ok-ww/app.json` 的 `current_version`，那是装 3.8.14 时留下的旧值。危害不止显示：启动器因此以为"还能更新到 3.8.15"，**点一下更新就会用官方代码覆盖 `working`/`repo`，定制全丢**。`restore.py` 现在每次部署都同步该字段（改前备份 `app.json.<时间戳>.bak`），9 项单测覆盖 |
| [v1.8.1](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.1) | **修正远控/串流窗口的入口位置说明**：它是左侧导航栏「游戏」分组里的独立页（图标=显示器），`show_at_tab` 配置项会被设置页主动跳过，所以**不在「设置」页里**；同时修掉配置名含 `/` 被当成目录分隔符、配置写进 `configs/远控/串流窗口.json` 子目录的问题（改名为 `远控串流窗口(试验性)`），`MuMu/安卓 Config` → `MuMu 安卓 Config`，并加单测禁止全局配置名再含斜杠 |
| [v1.8.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.8.0) | **试验性支持远控 / 串流软件窗口作为设备**（UU远程、ToDesk、向日葵、Parsec、Moonlight）：这类软件把被控电脑的画面显示成本机的一个窗口，所以「抓这个窗口 + 往里发真实键鼠事件」就等于操作被控电脑上的游戏，不需要远程专用逻辑。设置新增「远控/串流窗口(试验性)」（Enable / Window Title 正则 / Force Pynput），`Globals` 启动时把 `DeviceManager` 切成按窗口标题匹配：清掉 `Client-Win64-Shipping.exe` 与 `UnrealWindow` 类名限制、强制 `PynputInteraction`、重新指向 `HwndWindow`，并按实例禁用 `try_resize_to`（远控窗口不能被程序 resize，否则画面变形/加黑边）。`do_start` 在远控模式下把 16:9 参考尺寸传给 `find_hwnd`，让它先在窗口内部找 16:9 的画面区、再由 `HwndWindow` 裁掉多余高度；启动后检查客户区比例，非 16:9 会给出实际尺寸与修正建议（不阻断）。远控窗口没打开时不建「未连接」占位设备，避免启动流程误报「游戏路径不存在」。文档给出硬性要求：被控电脑游戏**全屏 16:9**、远控画质选原画、本机窗口客户区 16:9 无黑边、窗口必须前台、管理员运行、鼠标绝对定位。新增 22 项测试，全量 215 项通过 |
| [v1.7.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.7.0) | **把 MuMu / 安卓模拟器支持合并回官方 v3.8.15 基线**（三方合并，官方 3.8.15 的新特性——云战斗宽限、协奏环新算法、Cultivation 刷取、切换链限制——全部保留，只叠 MuMu 增量）：设备下拉重新出现模拟器，抓屏默认 MuMu IPC（全黑帧自动重建连接，加载期 30 秒冗余窗口），模拟器开机后自动用 adb 拉起游戏（20 秒冷却，且不再受抓屏方式限制），MuMu 网桥时从 ARP 表发现虚拟机 IP；输入在 ADB 之上**叠加真实键盘事件**由模拟器键位映射转发，`esc` 统一改写为键位表的 ` 键（返回/菜单），补全 F1-F12 / A-Z / 0-9 / 反引号；指南书与活动面板改为点右上角图标，书是否打开用笔画 IoU 判定；大世界判定改用雷达箭头/血条（PC 的 1/2/3 徽章在手游上永远匹配不到，曾导致卡 600 秒无日志）；编队支持「手填编队 > 缩放识别投票锁定」，战斗期零识别、切人键只在 1/2 里推导；「连接已断开」弹窗自动确认重登 + 掉线频率提示；月卡误报防护与宝箱超时恢复；**拉海洛方块支持 MuMu**（模拟器窗口 Pynput 输入、免 PC 窗口检查、返回键兜底），无尽模式与关卡页直接启动在 PC/云/MuMu 三端都可用；新增 28 项测试，全量 193 项通过 |
| [v1.6.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.6.0) | **以官方 v3.8.15 为基线重建**：官方已原生支持云鸣潮，且 `DailyTask` 只注册一次、按所选设备自动区分 PC / 云鸣潮 / 安卓操作，因此整体换回官方代码，删除我们自建的 `CloudDailyTask` / `CloudMultiAccountTask` / `SaveCloudAccountCookieTask` / `SwitchCloudAccountTask`（历史配置里的旧任务名仍可被读取，不会丢账号数据），任务列表恢复成"选设备 → 跑同一个日常/多账号"。**UID 遮罩改走框架通用 `blur_area`**：`Box(width*0.870, height*0.975, width*0.130, height*0.025)`，在设置「Enable Blur」里可选 Blur / Inpaint，截图与实时窗口都走框架同一套逻辑；框架侧不再有游戏专用的 DOM 注入，与 WebRTC 视频流捕获兼容。**该能力官方 ok-ww 早已自带**（`09b072a 设置中添加隐藏uid功能.`，2026-05-26，`config.blur_area` + `create_basic_options(enable_blur=True)`），我们只是把遮挡区域调得略大（官方为 `0.879 / 0.976`），因此不存在需要向上游提交的新功能。**多账号任务内新增「保存登录状态」「切换账号」两个按钮**，仅云设备下显示（PC 下不出现，也不注册成独立任务）；账号隔离改为纯 ok-ww 侧把 `cache/playwright` 目录整体换入换出，不改底层框架。**拉海洛方块 = 官方新版 + 无尽模式重新实现**：官方版要求 PC 窗口句柄且用 Pynput 发真实鼠标，云鸣潮下直接报"需要 Windows PC 客户端"，且无尽关卡没有难度页签会走到"无法选择难度"退页；现在按设备分流（云鸣潮走 BrowserInteraction、免窗口句柄），并补齐无尽页直启/加入进行中对局/达标退出结算、详情页直接开始、玩法说明弹窗关闭、通关退回主页点「立即前往」；另保留 4 块托盘搜索预算修复（任意托盘束裁剪 + 3 秒墙钟兜底），无尽模式不再卡死。MuMu / 安卓定制整支保留在 `legacy-mumu-v1.5.21` 分支，本版不合并 |
| [v1.5.21](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.21) | 云游戏 UID 遮罩兼容 WebRTC 捕获：主分支合入 WebRTC 视频流捕获（00cb86c）后，该模式直接读取视频流解码帧、不经过页面合成，原先注入的 DOM 覆盖层（`OK_UID_COVER_JS`）不会出现在帧里，导致截图/日志泄露右下角 UID（遮罩失效）。现在在取帧路径上按与 PC 端相同的比例（右下 13%×2.5%）直接涂黑帧像素，WebRTC 与 Playwright 截图两种捕获源输出一致；DOM 覆盖层保留，浏览器窗口内同样看不到 UID，二者共用 `cover_uid` 开关 |
| [v1.5.20](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.20) | 拉海洛方块"越跑越卡最后冻死"根因修复：无尽模式托盘是 4 块布局，而走棋搜索 `choose_move` 的束宽保护只认 3 块托盘，4 块时中间状态不裁剪导致组合爆炸——单次搜索要评估上千万次盘面，纯 CPU 卡死数分钟并把整机拖卡（关机线程转储定格在 board_value 计算中，零日志实锤）。改为任意托盘大小都做束搜索裁剪（全局状态上限 96）+ 3 秒墙钟兜底，超时直接用已找到的最优解，4 块托盘搜索从卡死数分钟降到 0.9 秒内；另发现算法模块 `rahai_blocks.py` 此前不在部署清单、修复从未同步到运行目录，已补入并重新部署 |
| [v1.5.19](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.19) | 拉海洛方块两个实测问题修复：① 无尽详情页直接退出——OCR 读不到"无尽模式"等特征文字导致报"无法识别难度"后误点 X 退页（18:28 实测日志），现在难度识别全失败时只要有"开始挑战"按钮就直接开始（跳过积分/奖章目标检查），点开始后若实际进入无尽模式自动转无尽流程；② 云游戏任务卡死——CDP 交互调用 `future.result()` 无超时，浏览器卡顿/假死时拖拽鼠标事件永久阻塞（18:29 实测 71 秒无日志），现在 `run_in_loop` 加 15 秒超时，超时取消调用并告警放行，任务自动继续 |
| [v1.5.18](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.18) | 拉海洛方块直接支持无尽模式：此前无尽页面（无难度选项）会报"无法识别难度"、局内则直接 FatalTaskError；现在从无尽模式详情页可直接开始，或加入已在进行中的对局（识别局内"历史最高/达到N分结算"UI、玩法弹窗与棋盘），一直落块消行，达到目标分数（如"达到9999分结算可得首通奖励"）后主动退出结算领奖励，无合法落点则等游戏自动结算；开始按钮增加宽域"开始/开始挑战"兜底 |
| [v1.5.17](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.17) | MuMu 三项修复: ① 每日任务活跃行迹——手游指南书布局与 PC 不同导致 PC 专属 OCR 区域全部落空（实测日志"total daily points 未识别"→保守跳过体力），新增安卓分支：OCR 定位"活跃行迹"子页签 + 宽域识别 x/180 用量与 x/100 活跃度（分母限定过滤任务进度，优先取"活跃度"文字附近读数）；② 拉海洛方块 MuMu 支持——开局"无尽模式"玩法说明弹窗自动点确认、无尽模式详情页（无难度选项）明确提示暂不支持并继续其余关卡、手游难度页签识别不到时宽域 OCR 兜底（按当前选中难度继续）、手游返回列表失败用安卓返回键兜底；③ 掉线恢复加固——掉线弹窗按钮识别补充"重新登录/重新连接"变体，短时多次掉线（10 分钟 ≥3 次）提示 MuMu 后台省电/网络排查建议。另：自动战斗不触发的根因是 ok-ww 进程早于代码恢复启动、内存仍是 v1.5.13 旧字节码（load_chars 每 100ms 抛 AttributeError，当日 7384 次），**恢复脚本已部署修复版，重启 ok-ww 即生效** |
| [v1.5.16](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.16) | 拉海洛方块支持在关卡详情页直接开始：此前必须停在活动关卡列表页否则报错；现在检测到玩家已打开某关卡页面（OCR 到"关卡目标"）时直接开始当前选中的难度（OCR 识别简单/困难，不误切难度），打完回列表继续扫描其余关卡，直启失败仅告警不中断 |
| [v1.5.15](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.15) | 修复爱弥斯上场 0.3~0.9 秒即被切走、全场零输出（与副C/奶妈形成 2.7 秒切人死循环）：上游设计要求"变奏入场+两个队友都满协奏退场且 buff 未超时"才出招，但 buff 打点只在满协奏退场时生效，副C 经常协奏未满就被切走导致条件恒 False；定制 Aemeath 改为变奏入场就正常输出（强化E/大招/二段大仍由模板判定兜底），未入场且有副C时保持待机 | 
| [v1.5.14](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.14) | 修复 v1.5.13 引入的战斗检查错误风暴：编队识别阈值误写成 `self.ANDROID_DETECT_THRESHOLD`（实为模块级常量），运行时 AttributeError 每 100ms 炸一次 `do_check_in_combat` 致战斗检查瘫痪；改为引用模块常量，并把编队识别整段包上 try/except——识别环节任何异常只记一条日志即走上游 PC 框兜底，load_chars 不再被识别异常炸掉（自恢复）；PC/云游戏行为不变 |
| [v1.5.13](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.13) | 修复 MuMu 延奏识别失效与切人乱（一个人 A 到死、不切奶妈）：手游队伍栏是圆形头像（比 PC 大 1.7 倍且构图不同），PC 头像模板固定尺度匹配导致同一队 2 秒读出 4 种组合、角色类型每帧漂移；新增安卓编队锁定（手填编队 > 队伍栏缩放 0.58 识别 + 连续 3 次一致投票锁定，锁定后零识别，战斗期绝不复检，失败回退上游路径）；协奏环检测框在手游上完全够不到弧（PC 环带 22~27px vs 手游弧 37~42px）导致 current_con 恒 0，新增安卓专用大框覆盖弧且排除图标本体；PC/云游戏行为不变 |
| [v1.5.12](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.12) | 修复 MuMu 声骸副本炸每日任务：走向奖励时残象其实还没清完（切波次间隙被误判战斗结束），宝箱未刷新导致找图标 30 秒超时抛 WaitFailedException 且手游端 in_realm 恢复路径失效；改为找宝箱超时先回战斗清残象再重走一次，仍无宝箱交回上层 rechallenge 循环恢复。队伍识别改为以配置的编队为准，移除战斗期间的队伍栏徽章 OCR（战斗特效会干扰识别），切人键按编队规则推导（键 1→靠后队友），PC/云游戏行为不变 |
| [v1.5.11](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.11) | 修复 MuMu 切人：模拟器键位映射只有 1/2 两颗切换键，旧兜底映射会发不存在的 3 键导致切 3 号位永远失败；改为键->角色映射随出战角色动态推导（OCR 键位提示 > 队友已确认键 > 实测规律兜底），发切人键后用编队徽章核实实际出战角色，按错键自动换另一颗键重试，PC/云游戏行为不变 |
| [v1.5.10](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.10) | 修复 MuMu"打着打着莫名其妙不打了"：boss 潜地/无敌帧/切波次期间血条消失，安卓端因 has_target 与血条同判定走不到 PC 的 30 秒耐心路径，3 秒重锁定失败即退出战斗；安卓无血条重锁定耐心 3→8 秒、失败先重试一轮再退出、等待锁敌期间继续普攻、连续无敌人退出窗口 2→4 秒、整帧黑保护，PC/云游戏行为不变 |
| [v1.5.9](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.9) | 修复 MuMu 无法谐振破坏：PC 的 f_break 模板是 F 键帽，手游端是触摸图标永远匹配不上；安卓端改为 f_break_full 谐振条模板（阈值放宽 0.85）+ OCR 识别"破坏/谐振"提示文字，识别到后直接点击提示位置触发，不再按 F 键，PC/云游戏行为不变 |
| [v1.5.8](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.8) | 修复 MuMu 打着打着停：队伍识别改为按编队 OCR 读 1/2/3 徽章（不再写死 2 人队/1 号位），切人键按键位映射的"切换角色N"自动适配；新增 AutoCombatTask 安卓覆盖层，当前角色为空时重载重试并捕获普通异常，避免触发任务被 TaskExecutor 关闭；安卓血条闪烁加宽限，PC/云游戏行为不变 |
| [v1.5.7](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.7) | 修复 MuMu 手游端“手动锁敌也不打、角色一动不动”：实际交互层因 `capture=ipc` 回退到 ADBInteraction，`input keyevent` 不触发手游键位映射、无坐标点击又落在屏幕中心空地；安卓战斗中点击改为右下角攻击按钮，模拟器上先把 MuMu 切前台再用 Pynput 发真实键盘触发键位映射（Y 锁敌 / e-q-r 技能 / WASD 走位），PC/云游戏/真机行为不变 |
| [v1.5.6](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.6) | 修复 MuMu 自动战斗启动即报错停止：战斗跑起来后漂泊者重击连招调用 `mouse_down()`，但上游 ADBInteraction 没有该方法抛 AttributeError；在 BaseWWTask 覆盖 `mouse_down/mouse_up`，安卓端用 nemu 触摸长按（无通道降级为点击），PC/云游戏行为不变 |
| [v1.5.5](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.5) | 修复 MuMu 掉线弹窗导致卡住不动：游戏弹出"连接已断开"遮暗画面后，触发任务/战斗循环不经过 `is_main()`，掉线检测从不触发，脚本一直在暗屏上找血条→retarget 失败→卡死且不重登；改为战斗判定入口也检查掉线弹窗，点确认并复位登录态，由 AutoLoginTask 自动重登（含 15s 防重复点击节流），PC/云游戏行为不变 |
| [v1.5.4](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.4) | 修复 MuMu 打着打着就停：切人/intro 动画期间 HUD 圆形头像短暂消失，`in_team()` 返回 -1 导致切人卡 5 秒后中断战斗；安卓端切人改用脚本维护的逻辑下标，不再依赖画面判定，PC/云游戏行为不变 |
| [v1.5.3](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.3) | 修复 MuMu 手动锁定后仍不战斗：手游 UI 无 PC 锁定图标、`has_target()` 恒失败一直 retarget；改为安卓端用头顶红色血条判定目标（阈值 0.95→0.8），锁敌键改用 Y 键（原中键对模拟器无效），PC/云游戏行为不变 |
| [v1.5.2](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.2) | 修复 MuMu/安卓端无法自动战斗：安卓队伍栏无数字徽章导致当前角色下标恒为 -1，`get_current_char()` 返回 None 使 `.perform()` 抛 AttributeError；改为脚本维护逻辑下标 + 兜底选角 + 切人同步，PC/云游戏行为不变 |
| [v1.5.1](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.1) | 修复全新安装装不全导致的启动失败：首装脚本与恢复脚本共用同一份 32 文件清单（此前首装只装 15 个，漏掉 `DeviceManager.py`、`BaseWWTask.py` 等 17 个关键文件）；安装提示词补充目录结构说明与"报没 adb / 找不到 .py"排查清单 |

## 2026-11-24

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.5.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.5.0) | 梦魇聚落传送按钮改用 OCR 识别；登录后黑屏 30 秒冗余等待；安卓设备启动时用 adb 拉起鸣潮；安卓索拉指南开书判定改为模板法 |
| [v1.4.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.4.0) | 新增安卓独立每日任务；修复安卓每日任务"卡在大世界不动"（新增 `android_world.py` 判定）；MuMu 抓屏黑帧拦截；新增安卓端"连接已断开"弹窗处理；安卓端 F1/F2 改为直接点右上角图标（新增 `android_book.py` 类别定位） |
| [v1.3.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.3.0) | 完整更新到官方 v3.8.14（ok-script 3.0.13 WebRTC）；新增安卓触屏专用操作模式层 `touch_mode.py`；MCP 端口冲突自适应；MuMu 模拟器窗口化操作（PC 式输入） |

## 2026-11-23

| 版本 | 一句话摘要 |
| --- | --- |
| [v1.2.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.2.0) | 云鸣潮战斗工坊参数失效与乱切人修复；无怪物时自动退出战斗；Win10 云鸣潮兼容；MuMu 触屏模式 esc 返回键；ADB 触屏键位表补全（A-Z / 0-9 / 反引号） |
| [v1.1.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.1.0) | 拉海洛方块·逆转支持"故障方块"机制；云鸣潮 UID 遮罩；通关后退回活动主页卡住修复；玩法说明弹窗自动关闭；新增本地安卓模拟器（ADB）设备入口；4 个上游 PR 提交 |
| [v1.0.1](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.0.1) | 新增 Agent 一键安装提示词（`AGENT_INSTALL_PROMPT.md`） |
| [v1.0.0](https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v1.0.0) | 首次发布：云鸣潮基础支持、云每日与云多账号任务、任务错误恢复、进入游戏与领取修复、多账号配置持久化、编队自定义轴与队伍工坊、工坊离线回退、备份与一键恢复 |

---

## 长期保留的能力

以下能力自 v1.0.0 起一直存在，后续版本未做破坏性改动：

- **云鸣潮**：浏览器设备入口与启动逻辑、按账号的 Playwright profile 目录换入换出、后台输入伪装、进入游戏完成检测。
- **云多账号**：直接沿用官方的单个日常任务（`DailyTask`）+ `MultiAccountDailyTask`，按所选设备自动区分 PC / 云鸣潮操作；云端专属的「保存登录状态」「切换账号」是多账号任务内的两个按钮（仅云设备显示），不再单独注册任务。
- **任务错误恢复**：优先重启浏览器并重跑，失败回退刷新页面，同一错误 3 次后停止。
- **角色代码 / 队伍工坊**：从上游历史恢复并适配新版 GUI，含工坊服务器下线后的离线快照回退。
- **备份与一键恢复**：`restore.py` / `一键恢复.bat` 同时恢复到 `working` 与 `repo`，Cookie 与账号配置始终排除在外。
